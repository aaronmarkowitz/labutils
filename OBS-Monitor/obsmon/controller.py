"""Pure state machine: chunked monitor recording, yielding to ad hoc recordings.

The monitor is its own OBS instance (own XDG_CONFIG_HOME, `--multi`), so it never
switches profile; the only OBS actions it takes are start/stop recording, which OBS
26 queues onto its UI thread and which are therefore safe from a script timer
(script timers run on OBS's video thread).

No OBS import. The OBS script gives it an `api` object with:
    recording_active() -> bool
    start_recording() stop_recording()
    prune() -> bool         # run the pruner; True if the free-space floor is met
    adhoc_active() -> bool  # another OBS instance is recording to a file
    log(msg)
and calls tick(now) once a second plus on_recording_started/stopped(now) from OBS
frontend events.

States
  IDLE        script disabled; touches nothing
  STARTING    waiting to (re)start the next chunk
  MONITORING  recording a chunk
  SPLITTING   stop requested at the chunk boundary; restart after the stopped event
  DISK_LOW    free-space floor not met after pruning; not recording, re-checks periodically
  YIELDING    an ad hoc recording is running in another OBS; monitor stopped until it ends
  PAUSED      stopped by hand (OBS Stop button or the script's Pause button);
              auto-resumes after `auto_resume_s` (0 = never)
"""
from dataclasses import dataclass
from typing import Optional

IDLE, STARTING, MONITORING, SPLITTING, DISK_LOW, YIELDING, PAUSED = (
    "IDLE", "STARTING", "MONITORING", "SPLITTING", "DISK_LOW", "YIELDING", "PAUSED")
_ACTIVE = (STARTING, MONITORING, SPLITTING, DISK_LOW)


@dataclass
class Config:
    chunk_s: float = 30 * 60
    auto_resume_s: float = 10 * 60
    yield_to_adhoc: bool = True
    adhoc_debounce_s: float = 3.0   # ad hoc must persist this long (a replay-buffer save is ~1 s)
    adhoc_grace_s: float = 15.0     # ad hoc must be gone this long before the monitor restarts
    retry_s: float = 30.0           # re-try a start that produced no "started" event
    disk_recheck_s: float = 10 * 60
    split_timeout_s: float = 60.0   # SPLITTING with no stopped event and nothing recording


class Controller:
    def __init__(self, api, config: Config = None, enabled: bool = True):
        self.api = api
        self.cfg = config or Config()
        self.enabled = enabled
        self.state = IDLE
        self.chunk_start = 0.0
        self.next_start_at = 0.0
        self.next_disk_check = 0.0
        self.split_requested_at = 0.0
        self.paused_at = 0.0
        self.adhoc_since: Optional[float] = None   # first tick ad hoc was seen (current run)
        self.adhoc_clear_since: Optional[float] = None

    def _to(self, state: str, why: str = "") -> None:
        if state != self.state:
            self.api.log("[obsmon] {} -> {}{}".format(self.state, state, (": " + why) if why else ""))
        self.state = state

    # ---------------------------------------------------------------- lifecycle
    def on_loaded(self, now: float) -> None:
        if not self.enabled:
            self._to(IDLE, "disabled")
        elif self.api.recording_active():
            self.chunk_start = now
            self._to(MONITORING, "already recording at load")
        else:
            self.next_start_at = now
            self._to(STARTING, "loaded")

    def set_enabled(self, flag: bool, now: float) -> None:
        if flag == self.enabled:
            return
        self.enabled = flag
        if flag:
            self.on_loaded(now)
        else:
            if self.api.recording_active():
                self.api.stop_recording()
            self._to(IDLE, "disabled in script settings")

    # ---------------------------------------------------------------- buttons
    def request_pause(self, now: float) -> bool:
        if self.state in _ACTIVE + (YIELDING,):
            self.paused_at = now
            self._to(PAUSED, "pause button")
            if self.api.recording_active():
                self.api.stop_recording()
            return True
        return False

    def request_resume(self, now: float) -> bool:
        if self.state in (PAUSED, DISK_LOW, YIELDING):
            self.next_start_at = now
            self.next_disk_check = now
            self.adhoc_since = None
            self._to(STARTING, "resume button")
            return True
        return False

    # ---------------------------------------------------------------- OBS events
    def on_recording_started(self, now: float) -> None:
        if self.state != IDLE:
            self.chunk_start = now
            self._to(MONITORING, "chunk started")

    def on_recording_stopped(self, now: float) -> None:
        if self.state == SPLITTING:
            self.next_start_at = now
            self._to(STARTING, "chunk closed")
        elif self.state == MONITORING:
            self.paused_at = now
            self._to(PAUSED, "recording stopped outside the script (Stop button or output error); "
                     "auto-resume in {:.0f} min".format(self.cfg.auto_resume_s / 60))

    # ---------------------------------------------------------------- periodic
    def _adhoc_sustained(self, now: float) -> bool:
        if not self.cfg.yield_to_adhoc:
            self.adhoc_since = self.adhoc_clear_since = None
            return False
        if self.api.adhoc_active():
            self.adhoc_clear_since = None
            if self.adhoc_since is None:
                self.adhoc_since = now
        else:
            self.adhoc_since = None
            if self.adhoc_clear_since is None:
                self.adhoc_clear_since = now
        return self.adhoc_since is not None and now - self.adhoc_since >= self.cfg.adhoc_debounce_s

    def tick(self, now: float) -> None:
        a, c = self.api, self.cfg
        if self.state == IDLE:
            return
        adhoc = self._adhoc_sustained(now)

        if self.state in _ACTIVE and adhoc:
            self._to(YIELDING, "ad hoc recording running in another OBS")
            if a.recording_active():
                a.stop_recording()
            return

        if self.state == STARTING:
            if a.recording_active():
                self.on_recording_started(now)
            elif now >= self.next_start_at:
                if not a.prune():
                    self.next_disk_check = now + c.disk_recheck_s
                    self._to(DISK_LOW, "free-space floor not met after pruning; not recording")
                    return
                a.start_recording()
                self.next_start_at = now + c.retry_s

        elif self.state == MONITORING:
            if now - self.chunk_start >= c.chunk_s:
                self.split_requested_at = now
                self._to(SPLITTING, "chunk boundary")
                a.stop_recording()

        elif self.state == SPLITTING:
            if not a.recording_active() and now - self.split_requested_at > c.split_timeout_s:
                self.next_start_at = now
                self._to(STARTING, "no stopped event after split; restarting")

        elif self.state == DISK_LOW:
            if now >= self.next_disk_check:
                if a.prune():
                    self.next_start_at = now
                    self._to(STARTING, "free-space floor met again")
                else:
                    self.next_disk_check = now + c.disk_recheck_s

        elif self.state == YIELDING:
            if not c.yield_to_adhoc or (self.adhoc_clear_since is not None
                                        and now - self.adhoc_clear_since >= c.adhoc_grace_s):
                self.next_start_at = now
                self._to(STARTING, "ad hoc recording ended")

        elif self.state == PAUSED:
            if c.auto_resume_s > 0 and now - self.paused_at >= c.auto_resume_s:
                self.next_start_at = now
                self._to(STARTING, "auto-resume after {:.0f} min".format(c.auto_resume_s / 60))
