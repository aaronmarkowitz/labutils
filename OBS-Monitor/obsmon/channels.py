"""EPICS channels shown on the OBS overlay, and pure formatting of a snapshot.

Nothing here talks to EPICS or OBS, so the formatting and the staleness rules are
unit-tested offline (tests/test_channels.py).

Liveness rules (why they differ per group)
------------------------------------------
* Vacuum (Y1:AUX-*PRESSURE, pump status): the records are SCAN "1 second" soft
  channels, so their EPICS timestamp refreshes even if the pump poller
  (epics/run_leybold_turbolab.py) has died and the values are frozen. The record
  timestamp therefore proves nothing; liveness = "the poller process is running".
* UV laser (Y1:AUX-UVD_*): run_teem_laser.py writes UVD_UPTIME (service uptime, s);
  measured 2026-12-04 it advances by 60 every 60 s. Liveness = UVD_UPTIME changed
  within UV_STALE_S.
* Trap lasers (Y1:DMD-LASER_PO{X,Z}_INMON): rtcds front-end records, timestamped by
  the front end itself, so record age is a real freshness test (LASER_STALE_S).
* Setpoints and calibrations (ISS_*_SETPOINT_MW, ISS_*_CAL) change only on write;
  their timestamps can be weeks old. They are judged by connection only.

Laser power is shown as PO{X,Z}_INMON / ISS_{X,Z}_CAL, the same conversion
scripts/engage_intensity_servo_x.sh uses (cal factor in counts per mW).

Intensity-servo state (rule taken from scripts/{engage,disengage}_intensity_servo_{x,z}.sh):
  ON       SWITCH<a>_1_1 == 1 (CTL<a> output routed to IMOD<a>), CTL<a>_GAIN != 0,
           CTL<a>_LIMIT > 0, and CTL<a>_SWSTR shows both IN and OT (input, output on)
  OFF      SWITCH<a>_1_1 == 0 (modulator back on the particle path; disengage step 3)
  RAMPING  0 < SWITCH<a>_1_1 < 1 (the SWITCH matrix is mid-ramp)
  PARTIAL  switch routed but another condition fails; the failing ones are named
"""
from dataclasses import dataclass
from typing import Dict, Optional
import time

AUX = "Y1:AUX-"
DMD = "Y1:DMD-"

# key -> (PV name, read as string?)
CHANNELS: Dict[str, tuple] = {
    "chamber":        (AUX + "CHAMBER_PRESSURE", False),
    "foreline":       (AUX + "FORELINE_PRESSURE", False),
    "inlet":          (AUX + "INLET_PRESSURE", False),
    "turbo_rpm":      (AUX + "TURBO_PUMP_SPEED", False),
    "turbo_status":   (AUX + "TURBO_PUMP_STATUS", True),
    "backing_status": (AUX + "BACKING_PUMP_STATUS", True),
    "system_status":  (AUX + "SYSTEM_STATUS", True),
    "pox":            (DMD + "LASER_POX_INMON", False),
    "poz":            (DMD + "LASER_POZ_INMON", False),
    "x_cal":          (AUX + "ISS_X_CAL", False),
    "z_cal":          (AUX + "ISS_Z_CAL", False),
    "x_set":          (AUX + "ISS_X_SETPOINT_MW", False),
    "z_set":          (AUX + "ISS_Z_SETPOINT_MW", False),
    "uv_state":       (AUX + "UVD_LASER_STATE", True),
    "uv_emitting":    (AUX + "UVD_EMITTING", True),
    "uv_uptime":      (AUX + "UVD_UPTIME", False),
}
for _a in ("x", "z"):
    _A = _a.upper()
    CHANNELS[_a + "_switch"] = (DMD + "LASER_SWITCH{}_1_1".format(_A), False)
    CHANNELS[_a + "_gain"] = (DMD + "LASER_CTL{}_GAIN".format(_A), False)
    CHANNELS[_a + "_limit"] = (DMD + "LASER_CTL{}_LIMIT".format(_A), False)
    CHANNELS[_a + "_swstr"] = (DMD + "LASER_CTL{}_SWSTR".format(_A), True)

VAC_POLLER_SCRIPT = "run_leybold_turbolab.py"   # matched against argv[1] of a python process
UV_STALE_S = 150.0      # UVD_UPTIME is rewritten every 60 s (measured); 2.5 periods = stale
LASER_STALE_S = 30.0    # front-end INMON records update at 16 Hz

SEVERITY = {0: "", 1: "MINOR", 2: "MAJOR", 3: "INVALID"}
# EPICS alarm status codes (epicsAlarmCondition)
STATUS = {0: "", 1: "READ", 2: "WRITE", 3: "HIHI", 4: "HIGH", 5: "LOLO", 6: "LOW",
          7: "STATE", 8: "COS", 9: "COMM", 10: "TIMEOUT", 11: "HWLIMIT", 12: "CALC",
          13: "SCAN", 14: "LINK", 15: "SOFT", 16: "BAD_SUB", 17: "UDF", 18: "DISABLE",
          19: "SIMM", 20: "READ_ACCESS", 21: "WRITE_ACCESS"}


@dataclass
class Reading:
    connected: bool = False
    value: object = None
    timestamp: float = 0.0      # EPICS record timestamp (POSIX s)
    severity: int = 0
    status: int = 0


@dataclass
class Snapshot:
    readings: Dict[str, Reading]
    vac_poller_alive: Optional[bool]       # None = not checked yet
    uv_uptime_changed_at: Optional[float]  # wall time the UVD_UPTIME value last changed
    reader_started_at: float
    sampled_at: float                      # wall time of the last completed sweep (0 = none yet)


def alarm_tag(r: Reading) -> str:
    if not r.connected or r.severity == 0:
        return ""
    parts = [p for p in (STATUS.get(r.status, str(r.status)), SEVERITY.get(r.severity, str(r.severity))) if p]
    return " [" + " ".join(parts) + "]"


def _get(snap: Snapshot, key: str) -> Reading:
    return snap.readings.get(key) or Reading()


def fmt(snap: Snapshot, key: str, spec: str = "{}", unit: str = "", alarms: bool = True) -> str:
    r = _get(snap, key)
    if not r.connected or r.value is None:
        return "n/c"
    try:
        s = spec.format(r.value)
    except (ValueError, TypeError):
        s = str(r.value)
    return s + unit + (alarm_tag(r) if alarms else "")


def laser_power(snap: Snapshot, axis: str, now: float) -> str:
    """'0.012 mW (set 0.001)' from PO<axis>_INMON / ISS_<axis>_CAL."""
    pd, cal, sp = _get(snap, "po" + axis), _get(snap, axis + "_cal"), _get(snap, axis + "_set")
    if not (pd.connected and cal.connected) or pd.value is None or cal.value is None:
        p = "n/c"
    elif float(cal.value) == 0.0:
        p = "cal=0"
    elif now - pd.timestamp > LASER_STALE_S:
        p = "STALE"
    else:
        p = "{:.3f} mW".format(float(pd.value) / float(cal.value)) + alarm_tag(pd)
    s = "set {:.3f}".format(float(sp.value)) if sp.connected and sp.value is not None else "set n/c"
    return "{} ({})".format(p, s)


def servo_state(snap: Snapshot, axis: str) -> str:
    sw, g, lim, st = (_get(snap, axis + k) for k in ("_switch", "_gain", "_limit", "_swstr"))
    if not all(r.connected and r.value is not None for r in (sw, g, lim, st)):
        return "servo n/c"
    try:
        swv, gv, limv = float(sw.value), float(g.value), float(lim.value)
    except (TypeError, ValueError):
        return "servo ?"
    if swv == 0.0:
        return "servo OFF"
    if 0.0 < swv < 1.0:
        return "servo RAMPING"
    tokens = {t.strip() for t in str(st.value).split(",")}
    fails = []
    if swv != 1.0:
        fails.append("switch {:g}".format(swv))
    if gv == 0.0:
        fails.append("gain 0")
    if limv <= 0.0:
        fails.append("limit 0")
    if not {"IN", "OT"} <= tokens:
        fails.append("in/out off")
    return "servo ON" if not fails else "servo PARTIAL: " + ", ".join(fails)


def format_overlay(snap: Snapshot, now: Optional[float] = None) -> str:
    """Six lines, each <= ~70 characters so they stay legible at 640x360 output."""
    now = time.time() if now is None else now
    clock = time.strftime("%Y-%m-%d %H:%M:%S %Z", time.localtime(now))
    if snap.sampled_at == 0:
        return clock + "\nEPICS: connecting..."
    if now - snap.sampled_at > 30:
        # the reader thread itself stalled: every number below is old
        clock += "  READER STALLED {:.0f} s".format(now - snap.sampled_at)

    if snap.vac_poller_alive is False:
        vac_head = "VACUUM POLLER DOWN - values frozen"
    else:
        vac_head = "Vacuum"
    line1 = "{}  {}".format(clock, vac_head)
    line2 = "P chamber {}  foreline {}  inlet {} mbar".format(
        fmt(snap, "chamber", "{:.1e}"), fmt(snap, "foreline", "{:.1e}"), fmt(snap, "inlet", "{:.1e}"))
    line3 = "Turbo {} {}  Backing {}  System {}".format(
        # pump status enums carry a STATE alarm whenever a pump is off; the word says it already
        fmt(snap, "turbo_status", alarms=False), fmt(snap, "turbo_rpm", "{:.0f}", " rpm"),
        fmt(snap, "backing_status", alarms=False), fmt(snap, "system_status", alarms=False))
    line4x = "Laser X {}  {}".format(laser_power(snap, "x", now), servo_state(snap, "x"))
    line4z = "Laser Z {}  {}".format(laser_power(snap, "z", now), servo_state(snap, "z"))

    uv_ref = snap.uv_uptime_changed_at or snap.reader_started_at
    uv_stale = now - uv_ref > UV_STALE_S
    line5 = "UV {}  emitting {}".format(fmt(snap, "uv_state"), fmt(snap, "uv_emitting"))
    if uv_stale:
        line5 += "  UV SERVICE STALE"
    return "\n".join([line1, line2, line3, line4x, line4z, line5])
