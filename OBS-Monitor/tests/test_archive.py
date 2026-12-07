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
    assert c["state"] == "failed" and ("frames" in c["reason"] or "unreadable" in c["reason"])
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
    closed = sum(os.path.getsize(mon / n) for n in NAMES[:3])
    big = lambda p: 10 ** 12
    sa = lambda cap, free, min_batch=0: archive.should_archive(
        str(mon), cap, 15e9, 5e9, min_batch, now=NOW, disk_free=lambda p: free)
    assert sa(size + 1, 1e12) is None
    assert sa(size, 1e12).startswith("cap")
    assert sa(1e12, 19e9).startswith("disk")
    assert sa(1e12, 21e9) is None
    assert sa(1e12, 19e9, min_batch=closed + 1) is None        # below the margin, batch too small
    assert sa(1e12, 14e9, min_batch=closed + 1).startswith("floor")   # below the floor: archive anyway


@pytest.mark.control
def test_disk_trigger_does_not_repeat_once_archives_pin_free_space(mon):
    """Free space pinned between floor and floor+margin (archives fill the disk): after one archive
    run only the newest chunk is live, so no further one-chunk archive folders are made."""
    pinned = lambda p: 18e9
    assert archive.should_archive(str(mon), 1e12, 15e9, 5e9, 0, now=NOW, disk_free=pinned)
    archive.run(str(mon), now=NOW, log=lambda s: None)
    t = NOW + 7200                                             # next 2-h boundary: one new closed chunk
    os.utime(mon / NAMES[3], (t - 7300, t - 7300))
    shutil.copy(mon / NAMES[3], mon / "monitor_2026-12-07_10-00-00.mkv")
    assert archive.should_archive(str(mon), 1e12, 15e9, 5e9, 3e9, now=t, disk_free=pinned) is None


def test_resume_removes_original_left_after_done(mon):
    archive.run(str(mon), now=NOW, log=lambda s: None)
    folder = mon / [n for n in os.listdir(mon) if n.startswith("archive_")][0]
    m = manifest(folder)
    m["status"] = "in_progress"
    archive._write_manifest(str(folder), m)
    shutil.copy(folder / NAMES[0], mon / NAMES[0])           # died after rename, before removal
    archive.run(str(mon), now=NOW, log=lambda s: None)
    assert not (mon / NAMES[0]).exists() and (folder / NAMES[0]).exists()


def _two_archives(mon, template):
    archive.run(str(mon), now=NOW, log=lambda s: None)
    for h in ("10", "12"):
        n = "monitor_2026-12-07_{}-00-00.mkv".format(h)
        shutil.copy(template, mon / n)
        os.utime(mon / n, (NOW + 3600 * (int(h) - 9), NOW + 3600 * (int(h) - 9)))
    archive.run(str(mon), now=NOW + 5 * 3600, log=lambda s: None)
    return sorted(n for n in os.listdir(mon) if n.startswith("archive_"))


def test_trim_removes_oldest_archive_only(mon, template):
    folders = _two_archives(mon, template)
    assert len(folders) == 2
    free = iter([0, 10 ** 12])
    removed = archive.trim_archives(str(mon), 1, log=lambda s: None, disk_free=lambda p: next(free))
    assert removed == folders[:1] and (mon / folders[1]).is_dir() and not (mon / folders[0]).exists()
    assert archive.trim_archives(str(mon), 1e18, log=lambda s: None, disk_free=lambda p: 0) == []  # newest kept


@pytest.mark.control
def test_trim_skips_folder_with_unlisted_files(mon, template):
    folders = _two_archives(mon, template)
    (mon / folders[0] / "notes.txt").write_text("someone put this here")
    assert archive.trim_archives(str(mon), 1e18, log=lambda s: None, disk_free=lambda p: 0) == []
    assert (mon / folders[0] / "notes.txt").exists()


def test_crf_reaches_the_command_line(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(archive.subprocess, "Popen", lambda cmd, **kw: seen.append(cmd) or type("P", (), {"pid": 1})())
    monkeypatch.setattr(archive, "running_pid", lambda d: None)
    archive.launch_detached(str(tmp_path), 20, 15, 5, str(tmp_path / "log"), crf=38)
    assert seen[0][-2:] == ["--crf", "38"] and "LD_PRELOAD" not in str(seen)


def test_cli_crf_sets_encoder(monkeypatch, tmp_path):
    (tmp_path / archive.MARKER).touch()
    monkeypatch.setitem(archive.ENCODE, "crf", 30)
    archive.main(["--dir", str(tmp_path), "--crf", "40", "--dry-run"])
    assert archive.ENCODE["crf"] == 40


def test_resume_uses_the_folder_crf(mon, monkeypatch):
    monkeypatch.setitem(archive.ENCODE, "crf", 42)
    archive.run(str(mon), now=NOW, log=lambda s: None, encoder=lambda s, d: 1)   # fails: folder started at 42
    monkeypatch.setitem(archive.ENCODE, "crf", 30)                              # setting changed meanwhile
    seen = []

    def enc(src, dst):
        seen.append(archive.ENCODE["crf"])
        return archive.encode(src, dst)
    m = archive.run(str(mon), now=NOW, log=lambda s: None, encoder=enc)
    assert m["status"] == "complete" and m["encode"]["crf"] == 42 and set(seen) == {42}



@pytest.mark.control
def test_decode_check_catches_corrupt_payload_with_intact_packet_count(mon, tmp_path):
    """Damage the middle of the largest packet's payload: the container and the packet count stay
    intact (the old packets-only check passes), so only decoding can catch it."""
    src = mon / NAMES[0]
    good = tmp_path / "good.mkv"
    archive.encode(str(src), str(good))
    info = archive.probe(str(src))
    assert archive.verify(info, str(good)) is None
    pk = json.loads(subprocess.run([archive.FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries",
                                    "packet=pos,size", "-of", "json", str(good)],
                                   capture_output=True, text=True).stdout)["packets"]
    big = max(pk, key=lambda p: int(p["size"]))
    pos, size = int(big["pos"]), int(big["size"])
    data = bytearray(good.read_bytes())
    for k in range(pos + size // 4, pos + size * 3 // 4):
        data[k] ^= 0x55
    bad = tmp_path / "bad.mkv"
    bad.write_bytes(bytes(data))
    assert archive.probe(str(bad)) == info                  # packet count and duration unchanged
    assert archive.verify(info, str(bad)) is not None       # decoding catches it
