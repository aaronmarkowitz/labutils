import os
import time

import pytest

from obsmon import reader


class FakePV:
    values = {}

    def __init__(self, name, **kw):
        self.name, self.connected = name, name in FakePV.values

    def get_with_metadata(self, form=None, as_string=False, timeout=None):
        v, ts, sev, st = FakePV.values[self.name]
        return {"value": v, "timestamp": ts, "severity": sev, "status": st}

    def disconnect(self):
        self.connected = False


class FakeCA:
    @staticmethod
    def use_initial_context():
        pass


class FakeEpics:
    PV = FakePV
    ca = FakeCA


CH = {"chamber": ("A:P", False), "uv_uptime": ("A:UP", False), "gone": ("A:NONE", False)}


def test_sweep_reads_and_tracks_uptime(tmp_path):
    FakePV.values = {"A:P": (4e-5, 100.0, 0, 0), "A:UP": (10.0, 100.0, 0, 0)}
    clock = iter([1000.0, 1001.0, 1002.0, 1003.0]).__next__
    r = reader.ChannelReader(FakeEpics, CH, proc_root=str(tmp_path), clock=clock)
    r.sweep_once()
    s = r.snapshot()
    assert s.readings["chamber"].value == 4e-5 and not s.readings["gone"].connected
    assert s.uv_uptime_changed_at is None and s.vac_poller_alive is False
    FakePV.values["A:UP"] = (12.0, 102.0, 0, 0)
    r.sweep_once()
    assert r.snapshot().uv_uptime_changed_at == 1002.0


def test_thread_starts_and_stops_promptly():
    # regression: an attribute named _stop shadows Thread._stop and breaks join() on 3.9
    FakePV.values = {"A:P": (1.0, 1.0, 0, 0)}
    r = reader.ChannelReader(FakeEpics, CH, period_s=0.05)
    r.start()
    time.sleep(0.2)
    t0 = time.time()
    r.stop(timeout=2.0)
    assert not r.is_alive() and time.time() - t0 < 1.0
    assert r.snapshot().sampled_at > 0


def _proc(root, pid, argv):
    d = root / str(pid)
    d.mkdir()
    (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")


def test_process_running_matches_python_script(tmp_path):
    _proc(tmp_path, 10, ["python", "/home/controls/labutils/epics/run_leybold_turbolab.py"])
    assert reader.process_running("run_leybold_turbolab.py", str(tmp_path))


@pytest.mark.control
def test_process_running_ignores_shell_mentioning_the_name(tmp_path):
    _proc(tmp_path, 11, ["/bin/bash", "-c", "pgrep -af run_leybold_turbolab.py"])
    _proc(tmp_path, 12, ["python", "other.py", "run_leybold_turbolab.py"])
    assert not reader.process_running("run_leybold_turbolab.py", str(tmp_path))
