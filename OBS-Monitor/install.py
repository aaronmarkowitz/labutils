#!/usr/bin/env python3
"""Render the monitor OBS instance's config into its own XDG config root.

The monitor runs as a *second* OBS (`run_monitor_obs.sh`: XDG_CONFIG_HOME=~/.config/obs-monitor,
`obs --multi`), so this never touches the everyday OBS config in ~/.config/obs-studio.

  python3 install.py --dry-run                  # render into a temp dir, print the files, change nothing
  python3 install.py                            # write ~/.config/obs-monitor/obs-studio/... and
                                                #   create ~/Videos/monitor/.obs-monitor-dir
  python3 install.py --force                    # overwrite an existing install (old files -> *.bak-<time>)

Camera and Pump are *screen* captures (XSHM) cropped to where the camera GUI and the TurboLab
page sit right now (`xwininfo` window geometry + `xrandr --listmonitors`). Window capture
(XComposite) froze under this display's software OpenGL (llvmpipe) in the 2026-12-04 trial: the
camera area changed in 7 of 601 frames, while the everyday OBS's XSHM recording of 2026-12-02 changed
in 899 of 899. A screen capture records whatever is on top in that region, so keep the two windows
where they are and uncovered; if they move, re-run `install.py --force`.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.expanduser("~")
DEFAULT_ROOT = os.path.join(HOME, ".config", "obs-monitor")
DEFAULT_RECORD_DIR = os.path.join(HOME, "Videos", "monitor")
MARKER = ".obs-monitor-dir"
SCRIPT = os.path.join(HERE, "obs_monitor_script.py")

# Canvas = recorded size (no downscale), so the camera GUI is recorded pixel for pixel and its
# settings text stays readable (Alma 2026-12-04: at 640x360 the settings were unreadable).
CANVAS = (1920, 1350)
CAMERA_SCALE = 1.0             # 1920x1057 GUI, 1:1, top-left
BAND_Y = 1057                  # band under the GUI: overlay text left, TurboLab crop right
OVERLAY_Y = BAND_Y + 10
PUMP_SCALE = 0.68              # 920x403 crop -> 626x274, fits the 293 px band
PUMP_INNER = (500, 500, 500, 150)   # left, top, right, bottom crop inside the TurboLab page, as in the everyday scene


def find_windows():
    """{'camera': (x, y, w, h), 'pump': (...)} absolute screen geometry from `xwininfo -root -tree`."""
    out = subprocess.run(["xwininfo", "-root", "-tree"], capture_output=True, text=True, timeout=10).stdout
    rx = re.compile(r'^\s*0x[0-9a-f]+ "(.*)": \("([^"]*)" "([^"]*)"\)\s+(\d+)x(\d+)\+-?\d+\+-?\d+\s+\+(-?\d+)\+(-?\d+)')
    found = {}
    for line in out.splitlines():
        m = rx.match(line)
        if not m:
            continue
        title, inst, _cls, w, h, x, y = m.groups()
        wid = int(line.split()[0], 16)
        geom = (int(x), int(y), int(w), int(h), "{}\r\n{}\r\n{}".format(wid, title, inst))
        if inst == "dualcam_fast.py" and title.startswith("Dual Camera") and int(w) > 400:
            found["camera"] = geom
        elif title.startswith("TURBOLAB WebControl"):
            found["pump"] = geom
    return found


def find_monitors():
    """[(index, x, y, w, h)] from `xrandr --listmonitors`; the index is OBS's XSHM 'screen' number
    (the everyday scene's screen 1 is HDMI-1 at +0+0, the camera monitor, consistent with this)."""
    out = subprocess.run(["xrandr", "--listmonitors"], capture_output=True, text=True, timeout=10).stdout
    mons = []
    for line in out.splitlines():
        m = re.match(r"^\s*(\d+): \S+ (\d+)/\d+x(\d+)/\d+\+(\d+)\+(\d+)", line)
        if m:
            i, w, h, x, y = map(int, m.groups())
            mons.append((i, x, y, w, h))
    return mons


def screen_crop(geom, monitors, inner=(0, 0, 0, 0)):
    """XSHM settings capturing window `geom` (x, y, w, h), further cropped by
    inner = (left, top, right, bottom) px inside the window."""
    x, y, w, h = geom[:4]
    for i, mx, my, mw, mh in monitors:
        if mx <= x < mx + mw and my <= y < my + mh:
            l, t, r, b = inner
            return {"screen": i,
                    "cut_left": max(0, x - mx + l), "cut_top": max(0, y - my + t),
                    "cut_right": max(0, (mx + mw) - (x + w) + r), "cut_bot": max(0, (my + mh) - (y + h) + b)}
    raise ValueError("window at {} is on no monitor {}".format(geom, monitors))


def _source(sid, name, settings):
    return {"balance": 0.5, "deinterlace_field_order": 0, "deinterlace_mode": 0, "enabled": True,
            "flags": 0, "hotkeys": {}, "id": sid, "mixers": 0, "monitoring_type": 0, "muted": False,
            "name": name, "prev_ver": 436273154, "private_settings": {}, "push-to-mute": False,
            "push-to-mute-delay": 0, "push-to-talk": False, "push-to-talk-delay": 0,
            "settings": settings, "sync": 0, "versioned_id": sid, "volume": 1.0}


def _item(i, name, x, y, sx=1.0, sy=None):
    return {"align": 5, "bounds": {"x": 0.0, "y": 0.0}, "bounds_align": 0, "bounds_type": 0,
            "crop_bottom": 0, "crop_left": 0, "crop_right": 0, "crop_top": 0,
            "group_item_backup": False, "id": i, "locked": True, "name": name,
            "pos": {"x": float(x), "y": float(y)}, "private_settings": {}, "rot": 0.0,
            "scale": {"x": sx, "y": sy if sy is not None else sx}, "scale_filter": "disable", "visible": True}


def scene_collection(windows, monitors, record_dir, chunk_minutes=120, capture="screen"):
    cam = screen_crop(windows["camera"], monitors)
    pump = screen_crop(windows["pump"], monitors, PUMP_INNER)
    pump_w = windows["pump"][2] - PUMP_INNER[0] - PUMP_INNER[2]          # 920 px
    pump_x = CANVAS[0] - pump_w * PUMP_SCALE - 10
    sources = [
        _source("color_source", "Overlay background",
                {"color": 4278190080, "width": CANVAS[0], "height": CANVAS[1] - BAND_Y}),
        _source("xshm_input", "Camera", dict(show_cursor=False, **cam)) if capture == "screen" else
        _source("xcomposite_input", "Camera", {"capture_window": windows["camera"][4], "show_cursor": False}),
        _source("xshm_input", "Pump", dict(show_cursor=False, **pump)) if capture == "screen" else
        _source("xcomposite_input", "Pump", dict(capture_window=windows["pump"][4], show_cursor=False,
                                                 cut_left=PUMP_INNER[0], cut_top=PUMP_INNER[1],
                                                 cut_right=PUMP_INNER[2], cut_bot=PUMP_INNER[3])),
        _source("text_ft2_source", "Status overlay",
                {"text": "starting...", "color1": 4294967295, "color2": 4294967295,
                 "outline": False, "drop_shadow": False,
                 "font": {"face": "DejaVu Sans Mono", "flags": 0, "size": 34, "style": "Book"}}),
    ]
    items = [_item(1, "Overlay background", 0, BAND_Y),
             _item(2, "Camera", 0, 0, CAMERA_SCALE),
             _item(3, "Pump", pump_x, BAND_Y + 10, PUMP_SCALE),
             _item(4, "Status overlay", 20, OVERLAY_Y)]
    sources.append(_source("scene", "Monitor", {"custom_size": False, "id_counter": len(items), "items": items}))
    return {
        "current_program_scene": "Monitor", "current_scene": "Monitor", "current_transition": "Cut",
        "groups": [], "name": "Monitor", "preview_locked": True, "quick_transitions": [],
        "saved_projectors": [], "scaling_enabled": False, "scaling_level": 0,
        "scaling_off_x": 0.0, "scaling_off_y": 0.0, "scene_order": [{"name": "Monitor"}],
        "sources": sources, "transition_duration": 300, "transitions": [],
        "modules": {"scripts-tool": [{"path": SCRIPT, "settings": {"record_dir": record_dir, "yield_to_adhoc": False,
                                                                  "chunk_minutes": chunk_minutes}}],
                    "output-timer": {}, "auto-scene-switcher": {"active": False, "switches": []}},
    }


def profile_ini(record_dir):
    return """[General]
Name=Monitor

[Video]
BaseCX={cx}
BaseCY={cy}
OutputCX={cx}
OutputCY={cy}
FPSType=1
FPSInt=2
ScaleType=bicubic
ColorFormat=NV12

[Audio]
SampleRate=48000
ChannelSetup=Mono

[Output]
Mode=Advanced
FilenameFormatting=monitor_%CCYY-%MM-%DD_%hh-%mm-%ss
OverwriteIfExists=false

[AdvOut]
RecType=Standard
RecFilePath={rec}
RecFormat=mkv
RecEncoder=obs_x264
RecTracks=1
RecRB=false
Track1Bitrate=32
""".format(cx=CANVAS[0], cy=CANVAS[1], rec=record_dir)


# x264 "VBR" in obs-x264 = CRF capped by a VBV max rate of `bitrate` kbit/s, so a noisy
# camera image cannot blow the budget: <= 800 kbit/s ~ 8.6 GB/day worst case. Measured at
# 640x360 with a 200 cap: ~22 kbit/s (0.24 GB/day); the full-size rate is measured in the trial.
# Encoder variants, measured 2026-12-05 on the same scene with 2-min test chunks (gap = frames lost at
# each split; size per minute of recording):
#   default x264 (tune "", all threads):  gap ~21 s,  0.59 MB/min (~0.85 GB/day)
#   "zerolatency" (Alma's choice):         gap ~2 s,   2.17 MB/min (~3.1 GB/day)
#   "compact" (tune "", threads=1):        gap ~7 s,   0.66 MB/min (~0.95 GB/day)
_BASE_ENCODER = {"rate_control": "VBR", "bitrate": 800, "crf": 30, "keyint_sec": 10,
                 "preset": "veryfast", "profile": "main"}
ENCODERS = {
    "zerolatency": dict(_BASE_ENCODER, tune="zerolatency", x264opts=""),
    "compact": dict(_BASE_ENCODER, tune="", x264opts="threads=1"),
}
RECORD_ENCODER = ENCODERS["zerolatency"]

GLOBAL_INI = """[General]
Pre19Defaults=false
Pre21Defaults=false
Pre23Defaults=false
Pre24.1Defaults=false
FirstRun=true
LastVersion=436273154

[Basic]
Profile=Monitor
ProfileDir=Monitor
SceneCollection=Monitor
SceneCollectionFile=Monitor

[BasicWindow]
SysTrayEnabled=true
PreviewEnabled=false
"""


def render(root, record_dir, windows, monitors, chunk_minutes=120, capture="screen", encoder="zerolatency"):
    """Return {path: text} for every file of the install."""
    obs_dir = os.path.join(root, "obs-studio")
    return {
        os.path.join(obs_dir, "global.ini"): GLOBAL_INI,
        os.path.join(obs_dir, "basic", "profiles", "Monitor", "basic.ini"): profile_ini(record_dir),
        os.path.join(obs_dir, "basic", "profiles", "Monitor", "recordEncoder.json"):
            json.dumps(ENCODERS[encoder], indent=4),
        os.path.join(obs_dir, "basic", "scenes", "Monitor.json"):
            json.dumps(scene_collection(windows, monitors, record_dir, chunk_minutes, capture), indent=4),
    }


def monitor_pid(root):
    """pid of the obs process whose XDG_CONFIG_HOME is `root`, else None."""
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open("/proc/{}/cmdline".format(pid), "rb") as f:
                if os.path.basename(f.read().split(b"\0")[0]) != b"obs":
                    continue
            with open("/proc/{}/environ".format(pid), "rb") as f:
                if ("XDG_CONFIG_HOME=" + root).encode() in f.read().split(b"\0"):
                    return int(pid)
        except OSError:
            continue
    return None


def monitor_instance_running(root):
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open("/proc/{}/cmdline".format(pid), "rb") as f:
                if os.path.basename(f.read().split(b"\0")[0]) != b"obs":
                    continue
            with open("/proc/{}/environ".format(pid), "rb") as f:
                if ("XDG_CONFIG_HOME=" + root).encode() in f.read().split(b"\0"):
                    return True
        except OSError:
            continue
    return False


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=DEFAULT_ROOT, help="XDG_CONFIG_HOME of the monitor OBS")
    ap.add_argument("--record-dir", default=DEFAULT_RECORD_DIR)
    ap.add_argument("--dry-run", action="store_true", help="render into a temp dir only")
    ap.add_argument("--force", action="store_true", help="overwrite (backing up) an existing install")
    ap.add_argument("--chunk-minutes", type=int, default=120, help="chunk length (Alma 2026-12-05: 2 h)")
    ap.add_argument("--encoder", choices=sorted(ENCODERS), default="zerolatency",
                    help="zerolatency: ~2 s gap per split, ~3.1 GB/day; compact: ~7 s gap, ~0.95 GB/day")
    ap.add_argument("--capture", choices=("screen", "window"), default="screen",
                    help="screen = cropped XSHM (windows must stay uncovered); window = XComposite "
                         "re-read every second by the script (windows may be covered, not minimised)")
    a = ap.parse_args(argv)

    root = os.path.abspath(os.path.expanduser(a.root))
    if os.path.realpath(os.path.join(root, "obs-studio")) == os.path.realpath(os.path.join(HOME, ".config", "obs-studio")):
        sys.exit("refusing: that is the everyday OBS config")
    windows, monitors = find_windows(), find_monitors()
    for k in ("camera", "pump"):
        if k not in windows:
            sys.exit("refusing: {} window not found on screen (open it, then re-run)".format(k))
        print("{:7s} window at x,y,w,h = {} -> {}".format(k, windows[k][:4], screen_crop(windows[k], monitors,
              PUMP_INNER if k == "pump" else (0, 0, 0, 0))))
    if a.dry_run:
        root = tempfile.mkdtemp(prefix="obs-monitor-dryrun-")
    elif monitor_instance_running(root):
        sys.exit("refusing: the monitor OBS is running; quit it first (it rewrites its config on exit)")

    files = render(root, a.record_dir, windows, monitors, a.chunk_minutes, a.capture, a.encoder)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    clashes = [p for p in files if os.path.exists(p)]
    if clashes and not a.force:
        sys.exit("refusing: already installed ({}); use --force".format(clashes[0]))
    for path, text in files.items():
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.exists(path):
            shutil.copy2(path, path + ".bak-" + stamp)
        with open(path, "w") as f:
            f.write(text)
        print("wrote", path)
    if a.dry_run:
        print("dry run: nothing outside", root, "was changed")
        return 0
    os.makedirs(a.record_dir, exist_ok=True)
    marker = os.path.join(a.record_dir, MARKER)
    if not os.path.exists(marker):
        with open(marker, "w") as f:
            f.write("OBS-Monitor recordings. obsmon.prune deletes old monitor_*.mkv here.\n")
    print("record dir", a.record_dir, "(marker present)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
