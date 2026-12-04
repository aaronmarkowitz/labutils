"""Detect an ad hoc recording made by *another* OBS instance.

OBS 26 writes Standard-mode recordings through a child helper process,
`obs-ffmpeg-mux <file> ...`, so the recording file is open in that child, not in
`obs`. A recording is "ad hoc" when such a helper exists whose parent is not this
OBS process, or when another `obs` process itself holds a video file open
(Custom-FFmpeg output mode). Read-only /proc scan; ~1 ms per call.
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


def other_obs_recording(self_pid: int, proc_root: str = "/proc") -> bool:
    try:
        pids = [d for d in os.listdir(proc_root) if d.isdigit()]
    except OSError:
        return False
    for pid in pids:
        if int(pid) == self_pid:
            continue
        try:
            name = _argv0(proc_root, pid)
            if name == "obs-ffmpeg-mux" and _ppid(proc_root, pid) != self_pid:
                return True
            if name == "obs" and _holds_video_file(proc_root, pid):
                return True
        except (OSError, ValueError, IndexError):
            continue   # process vanished mid-scan
    return False
