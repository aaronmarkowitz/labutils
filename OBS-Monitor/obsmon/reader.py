"""Background, read-only EPICS poller for the overlay.

Runs in its own thread so a slow or disconnected IOC can never block OBS: the OBS
timer only ever reads the cached Snapshot. Uses PV.get_with_metadata (a fresh CA get
each sweep), not monitors, because monitors post only on value change and a steady
pressure would then look stale. Never writes to a channel.
"""
import copy
import os
import threading
import time
from typing import Dict, Optional

from .channels import CHANNELS, VAC_POLLER_SCRIPT, Reading, Snapshot, tracking_ratio


def process_running(script_name: str, proc_root: str = "/proc") -> bool:
    """True if some process is `python* .../<script_name> ...`."""
    try:
        pids = [d for d in os.listdir(proc_root) if d.isdigit()]
    except OSError:
        return False
    for pid in pids:
        try:
            with open(os.path.join(proc_root, pid, "cmdline"), "rb") as f:
                argv = f.read().split(b"\0")
        except OSError:
            continue
        if len(argv) >= 2 and os.path.basename(argv[0]).startswith(b"python") \
                and argv[1].endswith(script_name.encode()):
            return True
    return False


class ChannelReader(threading.Thread):
    def __init__(self, epics_module, channels: Dict[str, tuple] = CHANNELS,
                 period_s: float = 2.0, proc_root: str = "/proc", clock=time.time):
        super().__init__(name="obsmon-epics-reader", daemon=True)
        self._epics = epics_module
        self._channels = channels
        self._period = period_s
        self._proc_root = proc_root
        self._clock = clock
        self._halt = threading.Event()
        self._lock = threading.Lock()
        self._pvs = {}
        self._last_uptime = None
        self._off_since = {"x": None, "z": None}
        self._snap = Snapshot(readings={}, vac_poller_alive=None, uv_uptime_changed_at=None,
                              reader_started_at=clock(), sampled_at=0.0)

    # -- called from OBS's thread ------------------------------------------------
    def snapshot(self) -> Snapshot:
        with self._lock:
            return copy.deepcopy(self._snap)

    def stop(self, timeout: float = 5.0) -> None:
        self._halt.set()
        self.join(timeout)

    # -- reader thread -----------------------------------------------------------
    def sweep_once(self) -> None:
        readings = {}
        for key, (name, as_string) in self._channels.items():
            if self._halt.is_set():
                return
            pv = self._pvs.get(key)
            if pv is None:
                pv = self._pvs[key] = self._epics.PV(name, auto_monitor=False, connection_timeout=2.0)
            if not pv.connected:
                readings[key] = Reading(connected=False)
                continue
            md = pv.get_with_metadata(form="time", as_string=as_string, timeout=1.0)
            if md is None:
                readings[key] = Reading(connected=False)
                continue
            readings[key] = Reading(connected=True, value=md.get("value"),
                                    timestamp=float(md.get("timestamp") or 0.0),
                                    severity=int(md.get("severity") or 0),
                                    status=int(md.get("status") or 0))
        now = self._clock()
        up = readings.get("uv_uptime")
        changed_at = self._snap.uv_uptime_changed_at
        if up is not None and up.connected and up.value is not None:
            if self._last_uptime is not None and up.value != self._last_uptime:
                changed_at = now
            self._last_uptime = up.value
        for axis in self._off_since:
            if tracking_ratio(readings, axis) is None:
                self._off_since[axis] = None
            elif self._off_since[axis] is None:
                self._off_since[axis] = now
        alive = process_running(VAC_POLLER_SCRIPT, self._proc_root)
        with self._lock:
            self._snap = Snapshot(readings=readings, vac_poller_alive=alive,
                                  uv_uptime_changed_at=changed_at,
                                  off_setpoint_since=dict(self._off_since),
                                  reader_started_at=self._snap.reader_started_at,
                                  sampled_at=now)

    def run(self) -> None:
        try:
            self._epics.ca.use_initial_context()
        except Exception:
            pass
        while not self._halt.is_set():
            try:
                self.sweep_once()
            except Exception as exc:  # keep polling; the overlay shows READER STALLED if this persists
                print("[obsmon] reader sweep failed: {!r}".format(exc))
            self._halt.wait(self._period)
        for pv in self._pvs.values():
            try:
                pv.disconnect()
            except Exception:
                pass
