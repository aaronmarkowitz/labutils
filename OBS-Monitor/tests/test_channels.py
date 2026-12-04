import pytest

from obsmon.channels import Reading, Snapshot, format_overlay, LASER_STALE_S, UV_STALE_S

NOW = 1_796_400_000.0


def healthy(**over):
    r = {
        "chamber": Reading(True, 4e-05, NOW - 1), "foreline": Reading(True, 1.1, NOW - 1),
        "inlet": Reading(True, 1000.0, NOW - 1), "turbo_rpm": Reading(True, 0.0, NOW - 1, 2, 5),
        "turbo_status": Reading(True, "Off", NOW - 1, 1, 7), "backing_status": Reading(True, "Off", NOW - 1, 1, 7),
        "system_status": Reading(True, "Off", NOW - 1, 1, 7),   # live values carry STATE MINOR
        "pox": Reading(True, 30.0, NOW - 0.1), "poz": Reading(True, 1050.0, NOW - 0.1),
        "x_cal": Reading(True, 2558.5, NOW - 1e6), "z_cal": Reading(True, 19723.9, NOW - 1e6),
        "x_set": Reading(True, 0.001, NOW - 1e6), "z_set": Reading(True, 0.02, NOW - 1e6),
        "uv_state": Reading(True, "OFF", NOW - 1, 3, 17), "uv_emitting": Reading(True, "OFF", NOW - 1),
        "uv_uptime": Reading(True, 2.75e6, NOW - 1),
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
    assert "0 rpm [LOLO MAJOR]" in lines[2]
    # 30 counts / 2558.5 counts/mW = 0.0117 mW; 1050 / 19723.9 = 0.0532 mW
    assert "X 0.012 mW (set 0.001)" in lines[3] and "Z 0.053 mW (set 0.020)" in lines[3]
    assert "UV OFF [UDF INVALID]" in lines[4] and "STALE" not in t and "DOWN" not in t
    assert max(len(l) for l in lines) <= 72


@pytest.mark.control
def test_dead_vacuum_poller_is_flagged():
    assert "VACUUM POLLER DOWN" in format_overlay(snap(poller=False), NOW)


@pytest.mark.control
def test_old_laser_inmon_is_stale_but_old_setpoint_is_not():
    r = healthy(pox=Reading(True, 30.0, NOW - LASER_STALE_S - 1))
    line = format_overlay(snap(r), NOW).split("\n")[3]
    assert line.startswith("Laser X STALE (set 0.001)")
    assert "Z 0.053 mW" in line   # the weeks-old cal/setpoint timestamps do not make Z stale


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
