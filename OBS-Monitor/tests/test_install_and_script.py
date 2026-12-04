"""Cross-module consistency + an import/wiring test of the OBS script against a fake obspython."""
import configparser
import json
import os
import sys
import time
import types

import pytest

import install
from obsmon import prune

WINDOWS = {"camera": "46137350\r\nDual Camera Fast (200 fps) — dualcam_fast\r\ndualcam_fast.py",
           "pump": "98566285\r\nTURBOLAB WebControl — Mozilla Firefox\r\nNavigator"}


def rendered(tmp_path):
    return install.render(str(tmp_path), "/home/controls/Videos/monitor", WINDOWS)


def test_profile_filename_matches_pruner_pattern(tmp_path):
    files = rendered(tmp_path)
    ini = [t for p, t in files.items() if p.endswith("basic.ini")][0]
    cp = configparser.ConfigParser(interpolation=None)
    cp.optionxform = str
    cp.read_string(ini)
    fmt = cp["Output"]["FilenameFormatting"]
    name = (fmt.replace("%CCYY", "2026").replace("%MM", "12").replace("%DD", "04")
               .replace("%hh", "11").replace("%mm", "30").replace("%ss", "05") + "." + cp["AdvOut"]["RecFormat"])
    assert prune.NAME_RE.match(name), name
    assert cp["AdvOut"]["RecFilePath"] == "/home/controls/Videos/monitor"
    assert cp["AdvOut"]["RecEncoder"] == "obs_x264" and cp["AdvOut"]["RecRB"] == "false"


def test_scene_collection_wires_script_and_overlay(tmp_path):
    files = rendered(tmp_path)
    scene = json.loads([t for p, t in files.items() if p.endswith("Monitor.json")][0])
    script = scene["modules"]["scripts-tool"][0]["path"]
    assert os.path.isfile(script) and script.endswith("obs_monitor_script.py")
    names = {s["name"] for s in scene["sources"]}
    assert {"Camera", "Pump", "Status overlay", "Monitor"} <= names
    items = [s for s in scene["sources"] if s["name"] == "Monitor"][0]["settings"]["items"]
    assert {i["name"] for i in items} == names - {"Monitor"}
    assert "DesktopAudioDevice1" not in scene             # no audio capture in the monitor
    enc = json.loads([t for p, t in files.items() if p.endswith("recordEncoder.json")][0])
    assert enc["rate_control"] == "VBR" and enc["bitrate"] <= 300


@pytest.mark.control
def test_installer_refuses_everyday_config():
    with pytest.raises(SystemExit) as e:
        install.main(["--root", os.path.expanduser("~/.config")])
    assert "everyday" in str(e.value)


@pytest.mark.control
def test_installer_refuses_overwrite(tmp_path):
    install.main(["--root", str(tmp_path), "--record-dir", str(tmp_path / "rec")])
    with pytest.raises(SystemExit):
        install.main(["--root", str(tmp_path), "--record-dir", str(tmp_path / "rec")])
    assert (tmp_path / "rec" / prune.MARKER).exists()


# ---------------------------------------------------------------- fake obspython
class FakeObsModule(types.ModuleType):
    OBS_TEXT_DEFAULT = 0
    OBS_FRONTEND_EVENT_FINISHED_LOADING, OBS_FRONTEND_EVENT_RECORDING_STARTED, \
        OBS_FRONTEND_EVENT_RECORDING_STOPPED, OBS_FRONTEND_EVENT_EXIT = range(4)

    def __init__(self):
        super().__init__("obspython")
        self.timers, self.events, self.text, self.recording, self.calls = [], [], None, False, []
        self.settings = {}

    # data / settings
    def obs_data_create(self): return {}
    def obs_data_release(self, d): pass
    def obs_data_set_string(self, d, k, v): d[k] = v
    def obs_data_set_default_bool(self, d, k, v): d.setdefault(k, v)
    obs_data_set_default_int = obs_data_set_default_string = obs_data_set_default_bool
    def obs_data_get_bool(self, d, k): return d[k]
    obs_data_get_int = obs_data_get_string = obs_data_get_bool
    # sources
    def obs_get_source_by_name(self, n): return n if n == "Status overlay" else None
    def obs_source_update(self, src, data): self.text = data["text"]
    def obs_source_release(self, s): pass
    # frontend
    def obs_frontend_add_event_callback(self, cb): self.events.append(cb)
    def obs_frontend_recording_active(self): return self.recording
    def obs_frontend_recording_start(self): self.calls.append("start")
    def obs_frontend_recording_stop(self): self.calls.append("stop")
    def timer_add(self, cb, ms): self.timers.append(cb)
    def timer_remove(self, cb): self.timers.remove(cb)
    # properties
    def obs_properties_create(self): return []
    def obs_properties_add_bool(self, p, *a): p.append(a[0])
    obs_properties_add_int = obs_properties_add_text = obs_properties_add_button = obs_properties_add_bool


def test_obs_script_wiring(tmp_path, monkeypatch):
    fake = FakeObsModule()
    monkeypatch.setitem(sys.modules, "obspython", fake)
    epics_stub = types.ModuleType("epics")
    epics_stub.__version__ = "stub"
    epics_stub.PV = lambda name, **kw: types.SimpleNamespace(connected=False, disconnect=lambda: None)
    epics_stub.ca = types.SimpleNamespace(use_initial_context=lambda: None)
    monkeypatch.setitem(sys.modules, "epics", epics_stub)
    sys.modules.pop("obs_monitor_script", None)
    import obs_monitor_script as s

    settings = {}
    s.script_defaults(settings)
    rec = tmp_path / "rec"
    rec.mkdir()
    (rec / prune.MARKER).touch()
    settings["record_dir"] = str(rec)
    settings["floor_gb"] = 1
    assert len(s.script_properties()) == 10
    s.script_load(settings)
    try:
        assert len(fake.timers) == 1 and len(fake.events) == 1
        fake.events[0](fake.OBS_FRONTEND_EVENT_FINISHED_LOADING)
        time.sleep(0.3)                     # let the reader thread do one sweep
        fake.timers[0]()
        assert fake.calls == ["start"]      # controller started the first chunk
        assert fake.text is not None and "chamber n/c" in fake.text
    finally:
        s.script_unload()
    assert fake.timers == [] and s._state["reader"] is None
