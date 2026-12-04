import os

import pytest

from obsmon.adhoc import other_obs_recording

SELF = 500


def _proc(root, pid, argv, ppid=1, fds=()):
    d = root / str(pid)
    (d / "fd").mkdir(parents=True)
    (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")
    (d / "status").write_text("Name:\t{}\nPPid:\t{}\n".format(os.path.basename(argv[0]), ppid))
    for i, target in enumerate(fds):
        os.symlink(target, str(d / "fd" / str(i)))


def test_mux_child_of_other_obs_is_adhoc(tmp_path):
    _proc(tmp_path, SELF, ["obs"])
    _proc(tmp_path, 600, ["obs"])
    _proc(tmp_path, 601, ["/usr/bin/obs-ffmpeg-mux", "/home/controls/Videos/a.mkv"], ppid=600)
    assert other_obs_recording(SELF, str(tmp_path))


@pytest.mark.control
def test_own_mux_child_is_not_adhoc(tmp_path):
    _proc(tmp_path, SELF, ["obs"], fds=["/home/controls/Videos/monitor/monitor_x.mkv"])
    _proc(tmp_path, 501, ["/usr/bin/obs-ffmpeg-mux", "/home/controls/Videos/monitor/m.mkv"], ppid=SELF)
    _proc(tmp_path, 600, ["obs"], fds=["/usr/share/icons/x.cache"])
    assert not other_obs_recording(SELF, str(tmp_path))


def test_other_obs_holding_video_file_is_adhoc(tmp_path):
    _proc(tmp_path, SELF, ["obs"])
    _proc(tmp_path, 600, ["/usr/bin/obs", "--multi"], fds=["/home/controls/Videos/2026-12-04 11-00-00.mkv"])
    assert other_obs_recording(SELF, str(tmp_path))
