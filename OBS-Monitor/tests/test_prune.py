import os

import pytest

from obsmon import prune

NOW = 1_000_000.0
MB = 1_000_000


def mk(d, name, size_mb, age_s):
    p = d / name
    p.write_bytes(b"\0" * int(size_mb * MB))
    os.utime(p, (NOW - age_s, NOW - age_s))


def chunks(d, n=5):
    names = ["monitor_2026-12-0{}_00-00-00.mkv".format(i) for i in range(1, n + 1)]
    for i, name in enumerate(names):
        mk(d, name, 1, 3600 * (n - i))
    return names


def test_self_test_passes():
    assert prune.self_test() == 0


def test_cap_deletes_oldest_first(tmp_path):
    (tmp_path / prune.MARKER).touch()
    names = chunks(tmp_path)
    plan = prune.plan_prune(str(tmp_path), 2.5 * MB, 0, now=NOW, disk_free=lambda _: 10**12)
    assert plan.delete == names[:3] and plan.cap_met


def test_floor_deletes_until_free(tmp_path):
    (tmp_path / prune.MARKER).touch()
    names = chunks(tmp_path)
    plan = prune.plan_prune(str(tmp_path), 1e12, 101.5 * MB, now=NOW, disk_free=lambda _: 100 * MB)
    assert plan.delete == names[:2] and plan.floor_met


@pytest.mark.control
def test_floor_unmeetable_reports_not_met_and_spares_newest(tmp_path):
    (tmp_path / prune.MARKER).touch()
    names = chunks(tmp_path)
    plan = prune.plan_prune(str(tmp_path), 1e12, 1e12, now=NOW, disk_free=lambda _: 0)
    assert names[-1] not in plan.delete and not plan.floor_met


@pytest.mark.control
def test_recent_file_is_protected(tmp_path):
    (tmp_path / prune.MARKER).touch()
    mk(tmp_path, "monitor_2026-12-01_00-00-00.mkv", 1, 30)    # being written by a 2nd output
    mk(tmp_path, "monitor_2026-12-02_00-00-00.mkv", 1, 10)
    plan = prune.plan_prune(str(tmp_path), 0, 0, now=NOW, disk_free=lambda _: 10**12)
    assert plan.delete == []


@pytest.mark.control
def test_refuses_without_marker(tmp_path):
    chunks(tmp_path)
    with pytest.raises(prune.PruneRefused):
        prune.plan_prune(str(tmp_path), 0, 0, now=NOW)


@pytest.mark.control
def test_never_selects_foreign_files(tmp_path):
    (tmp_path / prune.MARKER).touch()
    mk(tmp_path, "2026-11-04 15-52-48.mkv", 5, 10**6)          # an everyday OBS recording
    mk(tmp_path, "monitor_2026-12-01_00-00-00.mkv.part", 5, 10**6)
    mk(tmp_path, "notes.txt", 5, 10**6)
    chunks(tmp_path, 2)
    plan = prune.plan_prune(str(tmp_path), 0, 0, now=NOW, disk_free=lambda _: 10**12)
    assert plan.delete == ["monitor_2026-12-01_00-00-00.mkv"]


@pytest.mark.control
def test_refuses_symlinked_dir(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    (real / prune.MARKER).touch()
    os.symlink(str(real), str(tmp_path / "link"))
    with pytest.raises(prune.PruneRefused):
        prune.plan_prune(str(tmp_path / "link"), 0, 0, now=NOW)


@pytest.mark.control
def test_execute_rejects_handbuilt_plan(tmp_path):
    (tmp_path / "keep.txt").touch()
    with pytest.raises(prune.PruneRefused):
        prune.execute(prune.Plan(directory=str(tmp_path), delete=["keep.txt"]), log=lambda s: None)
    assert (tmp_path / "keep.txt").exists()
