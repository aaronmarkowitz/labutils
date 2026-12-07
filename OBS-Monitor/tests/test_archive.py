"""obsmon.archive on small real mkv files made with the env's ffmpeg (lavfi test pattern).
Planted truth: 4 chunks, the newest is never touched, 3 are re-encoded, verified, and removed.
Controls: a truncated encode is caught and the original kept; no marker / held lock refuse."""
import datetime as dt
import json
import os
import shutil
import subprocess

import pytest

from obsmon import archive

NOW = dt.datetime(2026, 12, 7, 12, 0, 0).timestamp()
NAMES = ["monitor_2026-12-07_0{}-00-00.mkv".format(h) for h in (2, 4, 6, 8)]
pytestmark = pytest.mark.skipif(not os.path.exists(archive.FFMPEG), reason="env ffmpeg missing")


@pytest.fixture(scope="session")
def template(tmp_path_factory):
    p = tmp_path_factory.mktemp("tpl") / "t.mkv"
    subprocess.run([archive.FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=2",
                    "-t", "30", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "10", str(p)], check=True)
    return p


@pytest.fixture
def mon(tmp_path, template):
    (tmp_path / archive.MARKER).touch()
    for i, n in enumerate(NAMES):
        shutil.copy(template, tmp_path / n)
        t = NOW - 3600 * (len(NAMES) - 1 - i) - 600      # chunk i closed at 0{2h+2}:... style times
        os.utime(tmp_path / n, (t, t))
    return tmp_path


def manifest(folder):
    return json.load(open(os.path.join(folder, archive.MANIFEST)))


def test_planted_batch(mon):
    m = archive.run(str(mon), now=NOW, log=lambda s: None)
    assert m["status"] == "complete"
    folders = [n for n in os.listdir(mon) if n.startswith("archive_")]
    end = dt.datetime.fromtimestamp(NOW - 3600 - 600).strftime("%Y-%m-%d_%H%M")
    assert folders == ["archive_2026-12-07_0200_to_{}".format(end)]
    folder = mon / folders[0]
    assert sorted(m["chunks"]) == NAMES[:3]
    for n in NAMES[:3]:
        assert not (mon / n).exists() and (folder / n).exists()
        assert archive.probe(str(folder / n))["packets"] == m["chunks"][n]["packets"] == 60
    assert (mon / NAMES[3]).exists()                      # newest untouched
    assert not [f for f in os.listdir(folder) if f.endswith(".part.mkv")]
    assert not (mon / archive.LOCK).exists()


def test_second_run_starts_new_batch_only_with_new_closed_chunks(mon):
    archive.run(str(mon), now=NOW, log=lambda s: None)
    assert archive.run(str(mon), now=NOW, log=lambda s: None) == {}   # only the newest is left


def _truncating_encoder(src, dst):
    rc = archive.encode(src, dst)
    data = open(dst, "rb").read()
    open(dst, "wb").write(data[: len(data) // 3])
    return rc


@pytest.mark.control
def test_truncated_output_is_caught_and_original_kept(mon):
    before = (mon / NAMES[0]).read_bytes()
    m = archive.run(str(mon), now=NOW, log=lambda s: None, encoder=_truncating_encoder)
    assert m["status"] == "failed"
    c = m["chunks"][NAMES[0]]
    assert c["state"] == "failed" and ("packets" in c["reason"] or "unreadable" in c["reason"])
    assert (mon / NAMES[0]).read_bytes() == before        # original intact
    folder = [n for n in os.listdir(mon) if n.startswith("archive_")][0]
    assert os.listdir(mon / folder) == [archive.MANIFEST]  # no .part left behind
    assert (mon / NAMES[1]).exists()                       # run stopped before the next chunk


@pytest.mark.control
def test_nonzero_encoder_exit_is_a_failure(mon):
    m = archive.run(str(mon), now=NOW, log=lambda s: None, encoder=lambda s, d: 1)
    assert m["chunks"][NAMES[0]]["reason"] == "encoder exit 1"
    assert (mon / NAMES[0]).exists()


def test_failed_twice_moves_unchanged_then_resumes_same_folder(mon):
    before = (mon / NAMES[0]).read_bytes()
    archive.run(str(mon), now=NOW, log=lambda s: None, encoder=_truncating_encoder)
    folder = [n for n in os.listdir(mon) if n.startswith("archive_")]
    calls = []

    def enc(src, dst):
        calls.append(os.path.basename(src))
        return (_truncating_encoder if len(calls) == 1 else archive.encode)(src, dst)
    m = archive.run(str(mon), now=NOW + 7200, log=lambda s: None, encoder=enc)
    assert [n for n in os.listdir(mon) if n.startswith("archive_")] == folder   # same folder, same list
    assert m["status"] == "complete" and sorted(m["chunks"]) == NAMES[:3]
    assert m["chunks"][NAMES[0]]["state"] == "moved_after_failed_encode"
    assert (mon / folder[0] / NAMES[0]).read_bytes() == before
    assert m["chunks"][NAMES[1]]["state"] == "done"


def test_unreadable_zero_byte_moved_unchanged(mon):
    (mon / NAMES[1]).write_bytes(b"")
    os.utime(mon / NAMES[1], (NOW - 9000, NOW - 9000))
    m = archive.run(str(mon), now=NOW, log=lambda s: None)
    assert m["chunks"][NAMES[1]]["state"] == "moved_unreadable"
    assert m["status"] == "complete"


def test_resume_after_crash_mid_batch(mon):
    archive.run(str(mon), now=NOW, log=lambda s: None)
    folder = mon / [n for n in os.listdir(mon) if n.startswith("archive_")][0]
    m = manifest(folder)                                     # pretend the run died after chunk 1
    m["status"] = "in_progress"
    m["chunks"][NAMES[2]] = {"state": "pending"}
    shutil.move(str(folder / NAMES[2]), str(mon / NAMES[2]))
    archive._write_manifest(str(folder), m)
    m2 = archive.run(str(mon), now=NOW, log=lambda s: None)
    assert m2["status"] == "complete" and m2["chunks"][NAMES[2]]["state"] == "done"
    assert not (mon / NAMES[2]).exists()


@pytest.mark.control
def test_refuses_without_marker(mon):
    (mon / archive.MARKER).unlink()
    with pytest.raises(archive.PruneRefused):
        archive.run(str(mon), now=NOW, log=lambda s: None)
    assert sorted(n for n in os.listdir(mon)) == NAMES


@pytest.mark.control
def test_refuses_while_lock_held_by_live_process(mon):
    (mon / archive.LOCK).write_text(str(os.getpid()))
    with pytest.raises(archive.PruneRefused):
        archive.run(str(mon), now=NOW, log=lambda s: None)
    assert all((mon / n).exists() for n in NAMES)


def test_stale_lock_is_replaced(mon):
    (mon / archive.LOCK).write_text("999999999")
    assert archive.run(str(mon), now=NOW, log=lambda s: None)["status"] == "complete"


def test_recent_chunk_is_not_archived(mon):
    os.utime(mon / NAMES[2], (NOW - 30, NOW - 30))
    assert archive.closed_chunks(str(mon), NOW) == NAMES[:2]


def test_trigger_cap_and_disk(mon):
    size = sum(os.path.getsize(mon / n) for n in NAMES)
    big = lambda p: 10 ** 12
    assert archive.should_archive(str(mon), size + 1, 0, 0, disk_free=big) is None
    assert archive.should_archive(str(mon), size, 0, 0, disk_free=big).startswith("cap")
    assert archive.should_archive(str(mon), 10 ** 12, 15e9, 5e9, disk_free=lambda p: 19e9).startswith("disk")
    assert archive.should_archive(str(mon), 10 ** 12, 15e9, 5e9, disk_free=lambda p: 21e9) is None
