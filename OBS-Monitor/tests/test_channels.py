import pytest

from obsmon.channels import Reading, Snapshot, format_overlay, LASER_STALE_S, UV_STALE_S

NOW = 1_796_400_000.0


def healthy(**over):
    r = {
        "chamber": Reading(True, 4e-05, NOW - 1), "foreline": Reading(True, 1.1, NOW - 1),
        "inlet": Reading(True, 1000.0, NOW - 1),
        "pox": Reading(True, 30.0, NOW - 0.1), "poz": Reading(True, 1050.0, NOW - 0.1),
        "x_cal": Reading(True, 2558.5, NOW - 1e6), "z_cal": Reading(True, 19723.9, NOW - 1e6),
        "x_set": Reading(True, 0.001, NOW - 1e6), "z_set": Reading(True, 0.02, NOW - 1e6),
        "uv_state": Reading(True, "OFF", NOW - 1, 3, 17), "uv_emitting": Reading(True, "OFF", NOW - 1),
        "uv_uptime": Reading(True, 2.75e6, NOW - 1),
        # values read live 2026-12-04: both servos engaged
        "x_switch": Reading(True, 1.0, NOW), "x_gain": Reading(True, -10.0, NOW),
        "x_limit": Reading(True, 3000.0, NOW), "x_swstr": Reading(True, "IN,OF,1,6,LT,OT,DC", NOW),
        "z_switch": Reading(True, 1.0, NOW), "z_gain": Reading(True, -10.0, NOW),
        "z_limit": Reading(True, 10000.0, NOW), "z_swstr": Reading(True, "IN,OF,1,6,LT,OT,DC", NOW),
        "x_output": Reading(True, -277.4, NOW), "z_output": Reading(True, -6578.4, NOW),
    }
    r.update(over)
    return r


def snap(readings=None, poller=True, uv_changed=NOW - 5):
    return Snapshot(readings=readings or healthy(), vac_poller_alive=poller,
                    uv_uptime_changed_at=uv_changed, reader_started_at=NOW - 3600, sampled_at=NOW - 1)


def test_healthy_text_values_and_width():
    t = format_overlay(snap(), NOW)
    lines = t.split("\n")
    assert len(lines) == 5
    assert "chamber 4.0e-05" in lines[1] and "foreline 1.1e+00" in lines[1]
    assert not any(w in t for w in ("Turbo", "Backing", "System", "rpm"))   # pump status removed
    # 30 counts / 2558.5 counts/mW = 0.0117 mW; 1050 / 19723.9 = 0.0532 mW
    assert lines[2] == "Laser X 0.012 mW (set 0.001)"
    assert lines[3] == "Laser Z 0.053 mW (set 0.020)"
    assert "UV OFF [UDF INVALID]" in lines[4] and "STALE" not in t and "DOWN" not in t
    assert max(len(l) for l in lines) <= 58


@pytest.mark.control
def test_dead_vacuum_poller_is_flagged():
    assert "VACUUM POLLER DOWN" in format_overlay(snap(poller=False), NOW)


@pytest.mark.control
def test_old_laser_inmon_is_stale_but_old_setpoint_is_not():
    r = healthy(pox=Reading(True, 30.0, NOW - LASER_STALE_S - 1))
    lines = format_overlay(snap(r), NOW).split("\n")
    assert lines[2].startswith("Laser X STALE (set 0.001)")
    assert "Z 0.053 mW" in lines[3]   # the weeks-old cal/setpoint timestamps do not make Z stale


@pytest.mark.control
def test_uv_service_stale_when_uptime_frozen():
    assert "UV SERVICE STALE" in format_overlay(snap(uv_changed=NOW - UV_STALE_S - 1), NOW)
    assert "UV SERVICE STALE" not in format_overlay(snap(uv_changed=NOW - 5), NOW)


def test_disconnected_and_zero_cal():
    r = healthy(chamber=Reading(False), x_cal=Reading(True, 0.0, NOW))
    t = format_overlay(snap(r), NOW)
    assert "chamber n/c" in t and "X cal=0" in t


@pytest.mark.control
def test_reader_stall_and_connecting():
    s = snap()
    s.sampled_at = NOW - 120
    assert "READER STALLED 120 s" in format_overlay(s, NOW)
    s.sampled_at = 0
    assert "connecting" in format_overlay(s, NOW)


def _servo(**kw):
    from obsmon.channels import servo_state
    r = healthy(**{k: Reading(True, v, NOW) for k, v in kw.items()})
    return servo_state(snap(r), "x")


def test_servo_states_follow_engage_and_disengage_scripts():
    assert _servo() == "servo ON"
    assert _servo(x_switch=0.0, x_gain=0.0, x_limit=0.0) == "servo OFF"     # after disengage script
    assert _servo(x_switch=0.4) == "servo RAMPING"


@pytest.mark.control
def test_servo_partial_names_each_failing_condition():
    assert _servo(x_gain=0.0) == "servo PARTIAL: gain 0"
    assert _servo(x_limit=0.0, x_swstr="IN,OF,1,6,LT,DC") == "servo PARTIAL: limit 0, in/out off"
    r = healthy(x_gain=Reading(False))
    from obsmon.channels import servo_state
    assert servo_state(snap(r), "x") == "servo n/c"


# ---- servo health flags. Live 2026-12-04: X laser OFF (PD 30 counts = 0.012 mW vs set 0.001),
# Z laser ON (PD 1050 counts = 0.053 mW vs set 0.020); outputs -277 / 3000 and -6578 / 10000.
from obsmon.channels import TRACK_HOLD_S, servo_flags, tracking_ratio


def _flag_snap(since, **over):
    s = snap(healthy(**over))
    s.off_setpoint_since = since
    return s


def test_not_tracking_is_off_by_default():
    s = _flag_snap({"x": NOW - 100, "z": NOW - 100})
    assert "NOT TRACKING" not in format_overlay(s, NOW)


def test_live_state_flags_both_axes_after_hold_time(monkeypatch):
    import obsmon.channels as ch
    monkeypatch.setattr(ch, "SHOW_NOT_TRACKING", True)
    s = _flag_snap({"x": NOW - TRACK_HOLD_S - 1, "z": NOW - TRACK_HOLD_S - 1})
    lines = format_overlay(s, NOW).split("\n")
    assert lines[2] == "Laser X 0.012 mW (set 0.001)  NOT TRACKING x12"
    assert lines[3] == "Laser Z 0.053 mW (set 0.020)  NOT TRACKING x2.7"
    assert max(len(l) for l in lines) <= 58


@pytest.mark.control
def test_no_flag_before_hold_time_or_when_on_setpoint(monkeypatch):
    import obsmon.channels as ch
    monkeypatch.setattr(ch, "SHOW_NOT_TRACKING", True)
    assert servo_flags(_flag_snap({"x": NOW - 2}), "x", NOW) == ""                 # bad for only 2 s
    on = _flag_snap({"x": NOW - 100}, pox=Reading(True, 2.6, NOW))               # 2.6 counts = 0.0010 mW
    assert tracking_ratio(on.readings, "x") is None and servo_flags(on, "x", NOW) == ""


@pytest.mark.control
def test_railed_and_servo_off_are_handled():
    assert "RAILED" in servo_flags(_flag_snap({}, x_output=Reading(True, -2995.0, NOW)), "x", NOW)
    off = healthy(x_switch=Reading(True, 0.0, NOW))
    assert tracking_ratio(off, "x") is None          # a disengaged servo is not judged


@pytest.mark.control
def test_long_servo_state_is_cut_before_the_turbolab_crop():
    from obsmon.channels import MAX_CHARS
    r = healthy(x_gain=Reading(True, 0.0, NOW), x_limit=Reading(True, 0.0, NOW),
                x_swstr=Reading(True, "IN,OF,DC", NOW), x_output=Reading(True, -2999.0, NOW))
    s = snap(r)
    s.off_setpoint_since = {}
    lines = format_overlay(s, NOW).split("\n")
    assert lines[2].startswith("Laser X 0.012 mW (set 0.001)  servo PARTIAL")
    assert all(len(l) <= MAX_CHARS for l in lines) and lines[2].endswith("~")
    assert "servo ON" not in format_overlay(snap(), NOW)
