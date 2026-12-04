import pytest

from obsmon import controller as C


class FakeObs:
    """Simulates OBS: start/stop take effect on the next deliver(), like the queued UI calls."""

    def __init__(self):
        self.recording = False
        self.adhoc = False
        self.floor_ok = True
        self.calls = []
        self.pending = []
        self.logs = []

    def recording_active(self): return self.recording
    def adhoc_active(self): return self.adhoc
    def prune(self): self.calls.append("prune"); return self.floor_ok
    def start_recording(self): self.calls.append("start"); self.pending.append("start")
    def stop_recording(self): self.calls.append("stop"); self.pending.append("stop")
    def log(self, m): self.logs.append(m)

    def deliver(self, ctl, now):
        for p in self.pending:
            if p == "start" and not self.recording:
                self.recording = True
                ctl.on_recording_started(now)
            elif p == "stop" and self.recording:
                self.recording = False
                ctl.on_recording_stopped(now)
        self.pending = []


def run(ctl, obs, t0, t1, dt=1.0):
    t = t0
    while t < t1:
        ctl.tick(t)
        obs.deliver(ctl, t + 0.1)
        t += dt
    return t


def make(**cfg):
    obs = FakeObs()
    ctl = C.Controller(obs, C.Config(**cfg))
    ctl.on_loaded(0.0)
    return obs, ctl


def test_starts_and_splits_into_chunks():
    obs, ctl = make(chunk_s=60)
    run(ctl, obs, 0, 200)
    assert ctl.state == C.MONITORING
    assert obs.calls.count("start") == 4 and obs.calls.count("stop") == 3   # chunks at 0, ~61, ~122, ~183
    assert obs.calls.count("prune") == 4                                     # before every start


@pytest.mark.control
def test_disk_low_blocks_recording_until_floor_met():
    obs, ctl = make(disk_recheck_s=100)
    obs.floor_ok = False
    run(ctl, obs, 0, 50)
    assert ctl.state == C.DISK_LOW and "start" not in obs.calls
    obs.floor_ok = True
    run(ctl, obs, 50, 150)
    assert ctl.state == C.MONITORING


def test_yields_to_sustained_adhoc_and_resumes_after_grace():
    obs, ctl = make(adhoc_debounce_s=3, adhoc_grace_s=15)
    run(ctl, obs, 0, 10)
    obs.adhoc = True
    t = run(ctl, obs, 10, 20)
    assert ctl.state == C.YIELDING and not obs.recording
    obs.adhoc = False
    run(ctl, obs, t, t + 10)
    assert ctl.state == C.YIELDING            # inside the 15 s grace
    run(ctl, obs, t + 10, t + 30)
    assert ctl.state == C.MONITORING and obs.recording


@pytest.mark.control
def test_brief_adhoc_blip_does_not_yield():
    obs, ctl = make(adhoc_debounce_s=3)
    run(ctl, obs, 0, 10)
    obs.adhoc = True
    run(ctl, obs, 10, 12)                      # a replay-buffer save lasts ~1-2 s
    obs.adhoc = False
    run(ctl, obs, 12, 30)
    assert ctl.state == C.MONITORING and obs.calls.count("stop") == 0


def test_yield_disabled_keeps_recording():
    obs, ctl = make(yield_to_adhoc=False)
    obs.adhoc = True
    run(ctl, obs, 0, 60)
    assert ctl.state == C.MONITORING and obs.recording


def test_manual_stop_pauses_then_auto_resumes():
    obs, ctl = make(auto_resume_s=600)
    run(ctl, obs, 0, 10)
    obs.recording = False
    ctl.on_recording_stopped(10)               # user pressed Stop in the monitor OBS
    run(ctl, obs, 10, 500)
    assert ctl.state == C.PAUSED and not obs.recording
    run(ctl, obs, 500, 700)
    assert ctl.state == C.MONITORING and obs.recording


def test_pause_and_resume_buttons():
    obs, ctl = make(auto_resume_s=0)
    run(ctl, obs, 0, 10)
    ctl.request_pause(10)
    run(ctl, obs, 10, 5000)
    assert ctl.state == C.PAUSED and not obs.recording   # auto-resume disabled
    ctl.request_resume(5000)
    run(ctl, obs, 5000, 5010)
    assert ctl.state == C.MONITORING


@pytest.mark.control
def test_disabled_touches_nothing():
    obs = FakeObs()
    ctl = C.Controller(obs, C.Config(), enabled=False)
    ctl.on_loaded(0)
    run(ctl, obs, 0, 100)
    assert obs.calls == [] and ctl.state == C.IDLE


def test_lost_stop_event_recovers():
    obs, ctl = make(chunk_s=60, split_timeout_s=30)
    run(ctl, obs, 0, 10)
    obs.deliver = lambda c, now: (setattr(obs, "pending", []), setattr(obs, "recording", False))  # events lost
    t = run(ctl, obs, 10, 140)
    assert "no stopped event" in " ".join(obs.logs)
