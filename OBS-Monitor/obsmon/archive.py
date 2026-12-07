"""Compress closed monitor chunks into one dated archive folder inside the monitor folder.

Trigger (`should_archive`): live chunks (top-level monitor_*.mkv) reach the size cap, OR free disk
space falls below floor + margin. The second case matters on worker1: with 26 GB free and a 15 GB
floor (2026-12-07) the 20 GB cap is never reached before the floor.

What a run does
  1. Fix the batch: every closed chunk (never the newest file, never anything < 2 min old) in a folder
     holding the pruner marker. Folder name from the batch's date range:
     archive_<first start YYYY-MM-DD_hhmm>_to_<last end YYYY-MM-DD_hhmm>. The list, settings and status
     go into <folder>/manifest.json first, so a resumed run continues the same folder.
  2. Per chunk: re-encode (libx264, same resolution and frame rate, video only) to <name>.part.mkv,
     verify by decoding every frame (no errors; frames = original packets; duration within 1 s), rename, record sizes
     in the manifest, then delete the original. A failed verify keeps the original, deletes only the
     .part file it made, marks the chunk "failed" and stops the run.
  3. A chunk ffprobe cannot read (e.g. 0-byte leftovers) is moved into the folder unchanged; so is a
     chunk whose encode failed verification on MAX_ATTEMPTS separate runs (each failure stops that run).
This module is the only code that removes live chunks. Archives are never deleted by anything here.

CLI (obs-monitoring env):
  python -m obsmon.archive --dir ~/Videos/monitor --dry-run      # what would be archived, and why
  python -m obsmon.archive --dir ~/Videos/monitor --now          # archive now regardless of trigger
  python -m obsmon.archive --dir ~/Videos/monitor                # archive only if the trigger fires
"""
import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import time
from typing import Callable, List, Optional

from .prune import GB, MARKER, NAME_RE, PruneRefused

MANIFEST = "manifest.json"
LOCK = ".archive.lock"
ENV_BIN = os.path.expanduser("~/.conda/envs/obs-monitoring/bin")
BIN = os.environ.get("OBSMON_BIN") or (os.path.dirname(sys.executable)
                                       if os.path.exists(os.path.join(os.path.dirname(sys.executable), "ffmpeg"))
                                       else ENV_BIN)
FFMPEG = os.path.join(BIN, "ffmpeg")
FFPROBE = os.path.join(BIN, "ffprobe")
PYTHON = os.path.join(ENV_BIN, "python")
MAX_ATTEMPTS = 2   # a chunk that fails to encode twice is moved into the archive unchanged
# 2026-12-07 on a real 2-h chunk (256 MB incl. 29 MB of silent audio): medium -> 74 MB in ~4.4 min
# (single job), SSIM 0.998 over every 600th frame. x264's default keyframe spacing (125 s) is kept:
# -g 20 (10 s, as recorded) made files 67 % larger; an exact seek still takes 0.28 s (0.22 s original).
# The audio track is dropped: the monitor records digital silence (-91 dB).
# Alma chose CRF 42 on 2026-12-07 (6.7-7.4 MB per 2-h chunk, still and busiest samples).
ENCODE = {"preset": "medium", "crf": 42, "threads": 2}


# ------------------------------------------------------------------ selection and trigger
def _check_dir(d: str) -> None:
    if os.path.islink(d) or not os.path.isdir(d):
        raise PruneRefused("not a real directory: {}".format(d))
    if not os.path.isfile(os.path.join(d, MARKER)):
        raise PruneRefused("marker {} missing in {}".format(MARKER, d))


def live_chunks(d: str) -> List[str]:
    names = [n for n in os.listdir(d) if NAME_RE.match(n) and os.path.isfile(os.path.join(d, n))
             and not os.path.islink(os.path.join(d, n))]
    return sorted(names)                                     # names encode the start time


def closed_chunks(d: str, now: float, min_age_s: float = 120.0) -> List[str]:
    names = live_chunks(d)
    if names:
        names = names[:-1]                                   # latest start = possibly being written
    return [n for n in names if now - os.stat(os.path.join(d, n)).st_mtime >= min_age_s]


def should_archive(d: str, cap_bytes: float, floor_bytes: float, margin_bytes: float,
                   min_batch_bytes: float = 3 * GB, now: float = None,
                   disk_free: Callable[[str], int] = lambda p: shutil.disk_usage(p).free) -> Optional[str]:
    """Why an archive run is due, or None.
    The disk case needs at least min_batch_bytes of closed chunks (about a day at 3.1 GB/day):
    archives are kept, so once they fill the disk free space stays near floor + margin, and
    without the minimum every 2-h boundary would start a new one-chunk archive folder.
    Below the floor itself any closed chunk is archived."""
    now = time.time() if now is None else now
    total = sum(os.path.getsize(os.path.join(d, n)) for n in live_chunks(d))
    closed = sum(os.path.getsize(os.path.join(d, n)) for n in closed_chunks(d, now))
    free = disk_free(d)
    if total >= cap_bytes and closed > 0:
        return "cap: live chunks {:.2f} GB >= {:.2f} GB".format(total / GB, cap_bytes / GB)
    if free < floor_bytes and closed > 0:
        return "floor: free {:.2f} GB < {:.2f} GB".format(free / GB, floor_bytes / GB)
    if free < floor_bytes + margin_bytes and closed >= min_batch_bytes:
        return "disk: free {:.2f} GB < floor {:.2f} + margin {:.2f} GB, {:.2f} GB closed".format(
            free / GB, floor_bytes / GB, margin_bytes / GB, closed / GB)
    return None


def _start_of(name: str) -> dt.datetime:
    return dt.datetime.strptime(name[len("monitor_"):-len(".mkv")], "%Y-%m-%d_%H-%M-%S")


def archive_name(d: str, names: List[str]) -> str:
    first = _start_of(names[0])
    last_end = dt.datetime.fromtimestamp(os.stat(os.path.join(d, names[-1])).st_mtime)
    return "archive_{}_to_{}".format(first.strftime("%Y-%m-%d_%H%M"), last_end.strftime("%Y-%m-%d_%H%M"))


# ------------------------------------------------------------------ probing and encoding
def probe(path: str, decode: bool = False) -> Optional[dict]:
    """{'packets': int, 'duration': float} of the first video stream, or None if unreadable.
    decode=True counts frames by decoding every one (-count_frames) and also requires ffprobe to
    report no decode errors; 'packets' then holds the decoded frame count."""
    key = "nb_read_frames" if decode else "nb_read_packets"
    try:
        out = subprocess.run([FFPROBE, "-v", "error", "-threads", "1", "-select_streams", "v:0",
                              "-count_frames" if decode else "-count_packets",
                              "-show_entries", "stream={}:format=duration".format(key), "-of", "json", path],
                             capture_output=True, text=True, timeout=1800)
        if decode and out.stderr.strip():
            return None
        j = json.loads(out.stdout or "{}")
        return {"packets": int(j["streams"][0][key]), "duration": float(j["format"]["duration"])}
    except (KeyError, IndexError, ValueError, TypeError, subprocess.SubprocessError, OSError):
        return None


def encode(src: str, dst: str) -> int:
    cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-threads", "1", "-i", src, "-map", "0:v",
           "-c:v", "libx264", "-preset", ENCODE["preset"], "-crf", str(ENCODE["crf"]),
           "-threads", str(ENCODE["threads"]), dst]
    return subprocess.run(cmd, timeout=6 * 3600).returncode


def verify(src_info: dict, dst: str) -> Optional[str]:
    """The archive copy must decode cleanly to as many frames as the original has packets."""
    info = probe(dst, decode=True)
    if info is None:
        return "output unreadable"
    if info["packets"] != src_info["packets"]:
        return "decoded frames {} != original packets {}".format(info["packets"], src_info["packets"])
    if abs(info["duration"] - src_info["duration"]) > 1.0:
        return "duration {:.1f} s != original {:.1f} s".format(info["duration"], src_info["duration"])
    return None


# ------------------------------------------------------------------ lock and manifest
def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def acquire_lock(d: str) -> bool:
    p = os.path.join(d, LOCK)
    if os.path.exists(p):
        try:
            pid = int(open(p).read().strip() or 0)
        except ValueError:
            pid = 0
        if pid and _pid_alive(pid):
            return False
        os.remove(p)                                         # stale lock from a dead run
    with open(p, "w") as f:
        f.write(str(os.getpid()))
    return True


def release_lock(d: str) -> None:
    try:
        os.remove(os.path.join(d, LOCK))
    except OSError:
        pass


def _write_manifest(folder: str, m: dict) -> None:
    tmp = os.path.join(folder, MANIFEST + ".tmp")
    with open(tmp, "w") as f:
        json.dump(m, f, indent=1)
    os.replace(tmp, os.path.join(folder, MANIFEST))


def unfinished_archive(d: str) -> Optional[str]:
    for n in sorted(os.listdir(d)):
        mp = os.path.join(d, n, MANIFEST)
        if n.startswith("archive_") and os.path.isfile(mp):
            if json.load(open(mp)).get("status") != "complete":
                return n
    return None


# ------------------------------------------------------------------ the run
def run(d: str, now: float = None, log: Callable[[str], None] = print,
        encoder: Callable[[str, str], int] = None) -> dict:
    """Archive the batch (resuming an unfinished one first). Returns the manifest."""
    now = time.time() if now is None else now
    encoder = encoder or encode
    _check_dir(d)
    if not acquire_lock(d):
        raise PruneRefused("another archive run holds {}".format(os.path.join(d, LOCK)))
    try:
        name = unfinished_archive(d)
        if name:
            folder = os.path.join(d, name)
            m = json.load(open(os.path.join(folder, MANIFEST)))
            log("[obsmon.archive] resuming {}".format(name))
            if "crf" in m.get("encode", {}):
                ENCODE["crf"] = int(m["encode"]["crf"])      # finish a folder at the level it started with
        else:
            batch = closed_chunks(d, now)
            if not batch:
                log("[obsmon.archive] nothing closed to archive")
                return {}
            name = archive_name(d, batch)
            folder = os.path.join(d, name)
            os.makedirs(folder, exist_ok=False)
            m = {"status": "in_progress", "created": dt.datetime.now().isoformat(timespec="seconds"),
                 "encode": dict(ENCODE, codec="libx264", audio="dropped"),
                 "chunks": {n: {"state": "pending"} for n in batch}}
            _write_manifest(folder, m)
            log("[obsmon.archive] {}: {} chunk(s)".format(name, len(batch)))
        for n, c in m["chunks"].items():
            src, final = os.path.join(d, n), os.path.join(folder, n)
            if c["state"] == "done" and os.path.exists(src) and os.path.exists(final):
                info = probe(final)                          # run died between rename and removal
                if info and info["packets"] == c.get("packets"):
                    os.remove(src)
                    log("[obsmon.archive] {}: removed original left by an interrupted run".format(n))
                continue
            if c["state"] in ("done", "moved_unreadable", "moved_after_failed_encode", "missing"):
                continue
            part = os.path.join(folder, n[:-4] + ".part.mkv")
            if not os.path.exists(src):
                c["state"] = "missing"
                _write_manifest(folder, m)
                continue
            info = probe(src) if os.path.getsize(src) > 0 else None
            if info is None:
                shutil.move(src, final)
                c.update(state="moved_unreadable", bytes=os.path.getsize(final))
                _write_manifest(folder, m)
                log("[obsmon.archive] {} unreadable: moved unchanged".format(n))
                continue
            rc = encoder(src, part)
            why = "encoder exit {}".format(rc) if rc != 0 else verify(info, part)
            if why:
                if os.path.exists(part):
                    os.remove(part)                          # our own temp file
                c["attempts"] = c.get("attempts", 0) + 1
                c["reason"] = why
                if c["attempts"] >= MAX_ATTEMPTS:
                    shutil.move(src, final)
                    c.update(state="moved_after_failed_encode", bytes=os.path.getsize(final))
                    _write_manifest(folder, m)
                    log("[obsmon.archive] {} failed again ({}): moved unchanged".format(n, why))
                    continue
                c["state"] = "failed"
                m["status"] = "failed"
                _write_manifest(folder, m)
                log("[obsmon.archive] {} FAILED ({}); original kept, run stopped".format(n, why))
                return m
            os.replace(part, final)
            c.update(state="done", orig_bytes=os.path.getsize(src), bytes=os.path.getsize(final),
                     packets=info["packets"], duration_s=round(info["duration"], 2))
            _write_manifest(folder, m)
            os.remove(src)                                   # only after a verified, renamed archive copy
            log("[obsmon.archive] {}: {:.1f} -> {:.1f} MB".format(n, c["orig_bytes"] / 1e6, c["bytes"] / 1e6))
        m["status"] = "complete"
        m["archive_bytes"] = sum(os.path.getsize(os.path.join(folder, f)) for f in os.listdir(folder))
        m["completed"] = dt.datetime.now().isoformat(timespec="seconds")
        _write_manifest(folder, m)
        log("[obsmon.archive] {} complete".format(name))
        return m
    finally:
        release_lock(d)


def trim_archives(d: str, target_free_bytes: float, log: Callable[[str], None] = print,
                  disk_free: Callable[[str], int] = lambda p: shutil.disk_usage(p).free) -> List[str]:
    """Disk-full policy "delete oldest archive": remove whole complete archive folders, oldest first,
    until free space reaches target_free_bytes. Never the newest archive, never an unfinished one.
    Only files the manifest lists (plus the manifest) are removed; a folder holding anything else
    is left in place and skipped."""
    _check_dir(d)
    done = []
    for n in sorted(os.listdir(d)):
        mp = os.path.join(d, n, MANIFEST)
        if n.startswith("archive_") and os.path.isfile(mp) and not os.path.islink(os.path.join(d, n)):
            if json.load(open(mp)).get("status") == "complete":
                done.append(n)
    removed = []
    for n in done[:-1]:
        if disk_free(d) >= target_free_bytes:
            break
        folder = os.path.join(d, n)
        listed = set(json.load(open(os.path.join(folder, MANIFEST)))["chunks"]) | {MANIFEST}
        extra = set(os.listdir(folder)) - listed
        if extra:
            log("[obsmon.archive] {} holds unlisted files {}; not removed".format(n, sorted(extra)))
            continue
        for f in sorted(listed - {MANIFEST}):
            if os.path.isfile(os.path.join(folder, f)):
                os.remove(os.path.join(folder, f))
        os.remove(os.path.join(folder, MANIFEST))
        os.rmdir(folder)
        removed.append(n)
        log("[obsmon.archive] removed oldest archive {} (disk-full policy)".format(n))
    return removed


def running_pid(d: str) -> Optional[int]:
    try:
        pid = int(open(os.path.join(d, LOCK)).read().strip() or 0)
    except (OSError, ValueError):
        return None
    return pid if pid and _pid_alive(pid) else None


def launch_detached(d: str, cap_gb: float, floor_gb: float, margin_gb: float, log_path: str,
                    crf: int = None) -> Optional[int]:
    """Start `python -m obsmon.archive` as its own low-priority session (called from OBS).
    LD_PRELOAD (set by run_monitor_obs.sh for OBS's embedded Python) is removed from its environment."""
    if running_pid(d):
        return None
    env = {k: v for k, v in os.environ.items() if k not in ("LD_PRELOAD", "PYTHONHOME", "PYTHONPATH")}
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cmd = ["nice", "-n", "19", "ionice", "-c3", PYTHON, "-u", "-m", "obsmon.archive", "--dir", d,
           "--cap-gb", str(cap_gb), "--floor-gb", str(floor_gb), "--margin-gb", str(margin_gb)]
    if crf is not None:
        cmd += ["--crf", str(int(crf))]
    with open(log_path, "a") as lf:
        p = subprocess.Popen(cmd, cwd=here, env=env, stdin=subprocess.DEVNULL, stdout=lf, stderr=lf,
                             start_new_session=True, close_fds=True)
    return p.pid


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", default=os.path.expanduser("~/Videos/monitor"))
    ap.add_argument("--cap-gb", type=float, default=20.0)
    ap.add_argument("--floor-gb", type=float, default=15.0)
    ap.add_argument("--margin-gb", type=float, default=5.0)
    ap.add_argument("--min-batch-gb", type=float, default=3.0)
    ap.add_argument("--crf", type=int, default=None, help="x264 quality (higher = smaller); default %d" % ENCODE["crf"])
    ap.add_argument("--now", action="store_true", help="archive regardless of the trigger")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    if a.crf is not None:
        ENCODE["crf"] = a.crf
    try:
        _check_dir(a.dir)
    except PruneRefused as e:
        print("REFUSED:", e)
        return 2
    why = should_archive(a.dir, a.cap_gb * GB, a.floor_gb * GB, a.margin_gb * GB, a.min_batch_gb * GB)
    batch = closed_chunks(a.dir, time.time())
    print("trigger:", why or "not reached", "| closed chunks:", len(batch),
          "| unfinished archive:", unfinished_archive(a.dir))
    if a.dry_run:
        if batch:
            print("would create", archive_name(a.dir, batch), "from", batch[0], "...", batch[-1])
        return 0
    if not (why or a.now or unfinished_archive(a.dir)):
        return 0
    try:
        m = run(a.dir)
    except PruneRefused as e:
        print("REFUSED:", e)
        return 2
    return 0 if m.get("status") in (None, "complete") else 1


if __name__ == "__main__":
    sys.exit(main())
