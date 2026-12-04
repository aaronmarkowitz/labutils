"""Detect an ad hoc recording made by *another* OBS instance.

OBS 26 writes Standard-mode recordings through a child helper process,
`obs-ffmpeg-mux <file> ...`, so the recording file is open in that child, not in
`obs`. OBS starts the helper via popen(), i.e. through `/bin/sh -c`, so its direct parent may
be a shell: ownership is decided by walking the ancestors, and a helper whose output
path lies inside the monitor's own record folder is also treated as the monitor's.
A recording is "ad hoc" when a helper exists that is not the monitor's, or when
another `obs` process itself holds a video file open (Custom-FFmpeg output mode).
Read-only /proc scan; ~1 ms per call.
"""
import os

VIDEO_EXT = (".mkv", ".mp4", ".flv", ".mov", ".ts", ".m3u8")


def _argv0(proc_root: str, pid: str) -> str:
    with open(os.path.join(proc_root, pid, "cmdline"), "rb") as f:
        return os.path.basename(f.read().split(b"\0")[0]).decode(errors="replace")


def _ppid(proc_root: str, pid: str) -> int:
    with open(os.path.join(proc_root, pid, "status")) as f:
        for line in f:
            if line.startswith("PPid:"):
                return int(line.split()[1])
    return -1


def _holds_video_file(proc_root: str, pid: str) -> bool:
    fd_dir = os.path.join(proc_root, pid, "fd")
    for fd in os.listdir(fd_dir):
        try:
            target = os.readlink(os.path.join(fd_dir, fd))
        except OSError:
            continue
        if target.lower().endswith(VIDEO_EXT):
            return True
    return False


def _descends_from(proc_root: str, pid: str, ancestor: int, max_depth: int = 16) -> bool:
    cur = pid
    for _ in range(max_depth):
        try:
            parent = _ppid(proc_root, cur)
        except (OSError, ValueError):
            return False
        if parent == ancestor:
            return True
        if parent <= 1:
            return False
        cur = str(parent)
    return False


def _writes_into(proc_root: str, pid: str, directory: str) -> bool:
    if not directory:
        return False
    prefix = os.path.realpath(directory).rstrip("/") + "/"
    with open(os.path.join(proc_root, pid, "cmdline"), "rb") as f:
        args = [a.decode(errors="replace") for a in f.read().split(b"\0")[1:] if a]
    return any(os.path.realpath(a).startswith(prefix) for a in args if a.startswith("/"))


def other_obs_recording(self_pid: int, proc_root: str = "/proc", own_record_dir: str = "") -> bool:
    try:
        pids = [d for d in os.listdir(proc_root) if d.isdigit()]
    except OSError:
        return False
    for pid in pids:
        if int(pid) == self_pid:
            continue
        try:
            name = _argv0(proc_root, pid)
            if name == "obs-ffmpeg-mux":
                if not (_descends_from(proc_root, pid, self_pid) or _writes_into(proc_root, pid, own_record_dir)):
                    return True
            if name == "obs" and _holds_video_file(proc_root, pid):
                return True
        except (OSError, ValueError, IndexError):
            continue   # process vanished mid-scan
    return False
