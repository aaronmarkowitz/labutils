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

# geometry read live on worker1, 2026-12-04 (xwininfo absolute position, xrandr --listmonitors)
WINDOWS = {"camera": (0, 23, 1920, 1057, "46137350\r\nDual Camera Fast (200 fps) — dualcam_fast\r\ndualcam_fast.py"),
           "pump": (1920, 27, 1920, 1053, "98566285\r\nTURBOLAB WebControl — Mozilla Firefox\r\nNavigator")}
MONITORS = [(0, 1920, 0, 1920, 1080), (1, 0, 0, 1920, 1080)]   # 0: DP-2 right, 1: HDMI-1 left


def rendered(tmp_path):
    return install.render(str(tmp_path), "/home/controls/Videos/monitor", WINDOWS, MONITORS)


def test_screen_crops_match_window_geometry():
    cam = install.screen_crop(WINDOWS["camera"], MONITORS)
    assert cam == {"screen": 1, "cut_left": 0, "cut_top": 23, "cut_right": 0, "cut_bot": 0}
    pump = install.screen_crop(WINDOWS["pump"], MONITORS, install.PUMP_INNER)
    # same region as the everyday scene's window crop: x 500..1420 and y 527..930 on DP-2
    assert pump == {"screen": 0, "cut_left": 500, "cut_top": 527, "cut_right": 500, "cut_bot": 150}


def test_window_capture_mode_uses_xcomposite(tmp_path):
    scene = json.loads(install.render(str(tmp_path), "/r", WINDOWS, MONITORS, capture="window")[
        os.path.join(str(tmp_path), "obs-studio", "basic", "scenes", "Monitor.json")])
    cam = [x for x in scene["sources"] if x["name"] == "Camera"][0]
    assert cam["id"] == "xcomposite_input" and cam["settings"]["capture_window"].startswith("46137350\r\n")


@pytest.mark.control
def test_screen_crop_refuses_offscreen_window():
    with pytest.raises(ValueError):
        install.screen_crop((5000, 0, 100, 100), MONITORS)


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
    assert enc["rate_control"] == "VBR" and enc["bitrate"] <= 1000


def test_layout_records_camera_gui_one_to_one(tmp_path):
    files = rendered(tmp_path)
    ini = [t for p, t in files.items() if p.endswith("basic.ini")][0]
    assert "OutputCX=1920" in ini and "OutputCY=1350" in ini and "BaseCY=1350" in ini
    scene = json.loads([t for p, t in files.items() if p.endswith("Monitor.json")][0])
    items = {i["name"]: i for i in [x for x in scene["sources"] if x["name"] == "Monitor"][0]["settings"]["items"]}
    assert items["Camera"]["scale"] == {"x": 1.0, "y": 1.0}
    # TurboLab crop (920x403 px) fits the band under the GUI and stays on the canvas
    pump = items["Pump"]
    assert pump["pos"]["y"] + 403 * pump["scale"]["y"] <= 1350
    assert pump["pos"]["x"] + 920 * pump["scale"]["x"] <= 1920
    # overlay text (6 lines at 38 px, ~45 px each) ends inside the canvas
    assert items["Status overlay"]["pos"]["y"] + 6 * 45 <= 1350


@pytest.mark.control
def test_installer_refuses_everyday_config():
    with pytest.raises(SystemExit) as e:
        install.main(["--root", os.path.expanduser("~/.config")])
    assert "everyday" in str(e.value)


@pytest.mark.control
def test_installer_refuses_overwrite(tmp_path, monkeypatch):
    # fixed geometry: the test must not depend on which windows are open on worker1's screen
    monkeypatch.setattr(install, "find_windows", lambda: dict(WINDOWS))
    monkeypatch.setattr(install, "find_monitors", lambda: list(MONITORS))
    install.main(["--root", str(tmp_path), "--record-dir", str(tmp_path / "rec")])
    with pytest.raises(SystemExit) as e:
        install.main(["--root", str(tmp_path), "--record-dir", str(tmp_path / "rec")])
    assert "already installed" in str(e.value)
    assert (tmp_path / "rec" / prune.MARKER).exists()


@pytest.mark.control
def test_installer_refuses_when_a_window_is_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(install, "find_windows", lambda: {"camera": WINDOWS["camera"]})
    monkeypatch.setattr(install, "find_monitors", lambda: list(MONITORS))
    with pytest.raises(SystemExit) as e:
        install.main(["--root", str(tmp_path), "--record-dir", str(tmp_path / "rec")])
    assert "pump window not found" in str(e.value)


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
    def obs_source_get_id(self, s): return "text_ft2_source"
    def obs_source_get_settings(self, s): return {}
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
    assert len(s.script_properties()) == 15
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


def test_stop_file_stops_recording_and_holds(tmp_path, monkeypatch):
    fake = FakeObsModule()
    monkeypatch.setitem(sys.modules, "obspython", fake)
    epics_stub = types.ModuleType("epics")
    epics_stub.__version__ = "stub"
    epics_stub.PV = lambda name, **kw: types.SimpleNamespace(connected=False, disconnect=lambda: None)
    epics_stub.ca = types.SimpleNamespace(use_initial_context=lambda: None)
    monkeypatch.setitem(sys.modules, "epics", epics_stub)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    sys.modules.pop("obs_monitor_script", None)
    import obs_monitor_script as s
    settings = {}
    s.script_defaults(settings)
    rec = tmp_path / "rec"; rec.mkdir(); (rec / prune.MARKER).touch()
    settings.update(record_dir=str(rec), floor_gb=1, auto_resume_minutes=1)
    s.script_load(settings)
    try:
        fake.events[0](fake.OBS_FRONTEND_EVENT_FINISHED_LOADING)
        fake.timers[0]()
        assert fake.calls == ["start"]
        fake.recording = True
        fake.events[0](fake.OBS_FRONTEND_EVENT_RECORDING_STARTED)
        (tmp_path / "obsmon-stop").touch()
        fake.timers[0]()
        assert fake.calls[-1] == "stop" and s._state["ctl"].state == "PAUSED"
        fake.recording = False
        s._state["ctl"].paused_at = 0          # would auto-resume now if the hold were not applied
        fake.timers[0]()
        assert fake.calls.count("start") == 1  # held while the stop file exists
    finally:
        s.script_unload()


def test_archive_mode_launches_archiver_and_deletes_nothing(tmp_path, monkeypatch):
    fake = FakeObsModule()
    monkeypatch.setitem(sys.modules, "obspython", fake)
    epics_stub = types.ModuleType("epics")
    epics_stub.__version__ = "stub"
    epics_stub.PV = lambda name, **kw: types.SimpleNamespace(connected=False, disconnect=lambda: None)
    epics_stub.ca = types.SimpleNamespace(use_initial_context=lambda: None)
    monkeypatch.setitem(sys.modules, "epics", epics_stub)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    sys.modules.pop("obs_monitor_script", None)
    import obs_monitor_script as s
    from obsmon import archive
    launched = []
    monkeypatch.setattr(archive, "launch_detached", lambda *a, **kw: launched.append(a) or 4242)
    settings = {}
    s.script_defaults(settings)
    assert settings["archive_old"] is True and settings["archive_crf"] == 42   # Alma 2026-12-07
    rec = tmp_path / "rec"; rec.mkdir(); (rec / prune.MARKER).touch()
    for h in (1, 3, 5):
        (rec / "monitor_2026-12-07_0{}-00-00.mkv".format(h)).write_bytes(b"\0" * 2_000_000)
        t = time.time() - 3600 * (6 - h)
        os.utime(rec / "monitor_2026-12-07_0{}-00-00.mkv".format(h), (t, t))
    settings.update(record_dir=str(rec), floor_gb=1, archive_old=True, archive_margin_gb=0)
    s.script_load(settings)
    try:
        s._state["settings"]["cap_gb"] = 0.005         # 5 MB cap: 6 MB of chunks triggers
        assert s._Api().prune() is True
        assert len(launched) == 1 and launched[0][0] == str(rec)
        assert len([n for n in os.listdir(rec) if n.endswith(".mkv")]) == 3   # nothing deleted in-process
        s._state["settings"]["cap_gb"] = 1
        assert s._Api().prune() is True and len(launched) == 1                # below cap: no launch
    finally:
        s.script_unload()


def test_delete_oldest_policy_trims_before_archiving_and_keeps_recording(tmp_path, monkeypatch):
    fake = FakeObsModule()
    monkeypatch.setitem(sys.modules, "obspython", fake)
    epics_stub = types.ModuleType("epics")
    epics_stub.__version__ = "stub"
    epics_stub.PV = lambda name, **kw: types.SimpleNamespace(connected=False, disconnect=lambda: None)
    epics_stub.ca = types.SimpleNamespace(use_initial_context=lambda: None)
    monkeypatch.setitem(sys.modules, "epics", epics_stub)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    sys.modules.pop("obs_monitor_script", None)
    import shutil as _sh
    import obs_monitor_script as s
    from obsmon import archive
    launched = []
    monkeypatch.setattr(archive, "launch_detached", lambda *a, **kw: launched.append(a) or 4242)
    rec = tmp_path / "rec"; rec.mkdir(); (rec / prune.MARKER).touch()
    for name in ("archive_2026-11-01_0000_to_2026-11-02_0000", "archive_2026-11-03_0000_to_2026-11-04_0000"):
        (rec / name).mkdir()
        (rec / name / "monitor_x.mkv").write_bytes(b"\0" * 10)
        (rec / name / archive.MANIFEST).write_text(json.dumps(
            {"status": "complete", "chunks": {"monitor_x.mkv": {"state": "done"}}}))
    for h in (1, 3):                                     # one closed chunk, one being written
        n = rec / "monitor_2026-12-07_0{}-00-00.mkv".format(h)
        n.write_bytes(b"\0" * 1000)
        t = time.time() - 3600 * (4 - h)
        os.utime(n, (t, t))
    oldest = rec / "archive_2026-11-01_0000_to_2026-11-02_0000"
    Usage = type("U", (), {})
    def disk_usage(p):
        u = Usage(); u.free = 21e9 if not oldest.exists() else 14e9   # below the 15 GB floor until trimmed
        return u
    monkeypatch.setattr(_sh, "disk_usage", disk_usage)
    settings = {}
    s.script_defaults(settings)
    settings.update(record_dir=str(rec), floor_gb=15, archive_old=True, archive_margin_gb=5,
                    archive_full_policy="delete-oldest")
    s.script_load(settings)
    try:
        logs = []
        monkeypatch.setattr(s, "_log", logs.append)
        assert s._Api().prune() is True                  # keeps recording at this boundary
        assert not oldest.exists()
        assert (rec / "archive_2026-11-03_0000_to_2026-11-04_0000").is_dir()   # newest archive kept
        assert launched == []                            # 21 GB free, 1 kB closed: no tiny archive run
        assert len(list(rec.glob("monitor_*.mkv"))) == 2
    finally:
        s.script_unload()


@pytest.mark.control
def test_stop_policy_does_not_trim(tmp_path, monkeypatch):
    fake = FakeObsModule()
    monkeypatch.setitem(sys.modules, "obspython", fake)
    epics_stub = types.ModuleType("epics")
    epics_stub.__version__ = "stub"
    epics_stub.PV = lambda name, **kw: types.SimpleNamespace(connected=False, disconnect=lambda: None)
    epics_stub.ca = types.SimpleNamespace(use_initial_context=lambda: None)
    monkeypatch.setitem(sys.modules, "epics", epics_stub)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    sys.modules.pop("obs_monitor_script", None)
    import shutil as _sh
    import obs_monitor_script as s
    from obsmon import archive
    monkeypatch.setattr(archive, "launch_detached", lambda *a, **kw: 4242)
    rec = tmp_path / "rec"; rec.mkdir(); (rec / prune.MARKER).touch()
    for name in ("archive_2026-11-01_0000_to_2026-11-02_0000", "archive_2026-11-03_0000_to_2026-11-04_0000"):
        (rec / name).mkdir()
        (rec / name / archive.MANIFEST).write_text(json.dumps({"status": "complete", "chunks": {}}))
    Usage = type("U", (), {})
    def disk_usage(p):
        u = Usage(); u.free = 14e9
        return u
    monkeypatch.setattr(_sh, "disk_usage", disk_usage)
    settings = {}
    s.script_defaults(settings)
    settings.update(record_dir=str(rec), floor_gb=15, archive_old=True, archive_margin_gb=5, archive_full_policy="stop")
    s.script_load(settings)
    try:
        assert s._Api().prune() is False                 # policy "stop": floor not met -> DISK_LOW
        assert len(list(rec.glob("archive_*"))) == 2
    finally:
        s.script_unload()



def test_load_logs_effective_archive_settings(tmp_path, monkeypatch):
    fake = FakeObsModule()
    monkeypatch.setitem(sys.modules, "obspython", fake)
    epics_stub = types.ModuleType("epics")
    epics_stub.__version__ = "stub"
    epics_stub.PV = lambda name, **kw: types.SimpleNamespace(connected=False, disconnect=lambda: None)
    epics_stub.ca = types.SimpleNamespace(use_initial_context=lambda: None)
    monkeypatch.setitem(sys.modules, "epics", epics_stub)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    sys.modules.pop("obs_monitor_script", None)
    import obs_monitor_script as s
    logs = []
    monkeypatch.setattr(s, "_log", logs.append)
    settings = {}
    s.script_defaults(settings)
    s.script_load(settings)
    try:
        line = [l for l in logs if "old chunks:" in l]
        assert len(line) == 1 and "crf 42" in line[0] and "delete-oldest" in line[0]
        assert ("ARCHIVE" in line[0]) == settings["archive_old"]
    finally:
        s.script_unload()
