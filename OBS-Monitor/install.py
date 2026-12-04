#!/usr/bin/env python3
"""Render the monitor OBS instance's config into its own XDG config root.

The monitor runs as a *second* OBS (`run_monitor_obs.sh`: XDG_CONFIG_HOME=~/.config/obs-monitor,
`obs --multi`), so this never touches the everyday OBS config in ~/.config/obs-studio.

  python3 install.py --dry-run                  # render into a temp dir, print the files, change nothing
  python3 install.py                            # write ~/.config/obs-monitor/obs-studio/... and
                                                #   create ~/Videos/monitor/.obs-monitor-dir
  python3 install.py --force                    # overwrite an existing install (old files -> *.bak-<time>)

Window captures are keyed to the live window id + title + class, found with `xwininfo`.
If the camera GUI is restarted with a different title (the fps is in its title), re-pick the
window in the monitor OBS (Sources -> Camera -> Properties).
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

CANVAS = (1920, 1080)
CAMERA_SCALE = 0.75            # 1920x1057 GUI -> 1440x793, top-left
OVERLAY_Y = 800                # text block under the camera image
PUMP_CROP = dict(cut_left=500, cut_right=500, cut_top=500, cut_bot=150)  # as in the everyday scene


def find_windows():
    """{'camera': 'id\\r\\ntitle\\r\\nclass', 'pump': ...} from `xwininfo -root -tree`."""
    out = subprocess.run(["xwininfo", "-root", "-tree"], capture_output=True, text=True, timeout=10).stdout
    rx = re.compile(r'^\s*(0x[0-9a-f]+) "(.*)": \("([^"]*)" "([^"]*)"\)\s+(\d+)x(\d+)')
    found = {}
    for line in out.splitlines():
        m = rx.match(line)
        if not m:
            continue
        wid, title, inst, _cls, w, h = m.groups()
        spec = "{}\r\n{}\r\n{}".format(int(wid, 16), title, inst)
        if inst == "dualcam_fast.py" and title.startswith("Dual Camera") and int(w) > 400:
            found["camera"] = spec
        elif title.startswith("TURBOLAB WebControl"):
            found["pump"] = spec
    return found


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


def scene_collection(windows, record_dir, chunk_minutes=30):
    pump_w = 1920 - PUMP_CROP["cut_left"] - PUMP_CROP["cut_right"]       # 920 px
    pump_scale = (CANVAS[0] - CANVAS[0] * CAMERA_SCALE) / pump_w          # fit the 480 px right column
    sources = [
        _source("color_source", "Overlay background",
                {"color": 4278190080, "width": CANVAS[0], "height": CANVAS[1] - OVERLAY_Y + 7}),
        _source("xcomposite_input", "Camera",
                {"capture_window": windows.get("camera", ""), "show_cursor": False}),
        _source("xcomposite_input", "Pump",
                dict(capture_window=windows.get("pump", ""), show_cursor=False, **PUMP_CROP)),
        _source("text_ft2_source", "Status overlay",
                {"text": "starting...", "color1": 4294967295, "color2": 4294967295,
                 "outline": False, "drop_shadow": False,
                 "font": {"face": "DejaVu Sans Mono", "flags": 0, "size": 38, "style": "Book"}}),
    ]
    items = [_item(1, "Overlay background", 0, OVERLAY_Y - 7),
             _item(2, "Camera", 0, 0, CAMERA_SCALE),
             _item(3, "Pump", CANVAS[0] * CAMERA_SCALE, 0, pump_scale),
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
OutputCX=640
OutputCY=360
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
# camera image cannot blow the budget: <= 200 kbit/s ~ 2.2 GB/day before audio.
RECORD_ENCODER = {"rate_control": "VBR", "bitrate": 200, "crf": 30, "keyint_sec": 10,
                  "preset": "veryfast", "profile": "main", "tune": "", "x264opts": ""}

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


def render(root, record_dir, windows, chunk_minutes=30):
    """Return {path: text} for every file of the install."""
    obs_dir = os.path.join(root, "obs-studio")
    return {
        os.path.join(obs_dir, "global.ini"): GLOBAL_INI,
        os.path.join(obs_dir, "basic", "profiles", "Monitor", "basic.ini"): profile_ini(record_dir),
        os.path.join(obs_dir, "basic", "profiles", "Monitor", "recordEncoder.json"):
            json.dumps(RECORD_ENCODER, indent=4),
        os.path.join(obs_dir, "basic", "scenes", "Monitor.json"):
            json.dumps(scene_collection(windows, record_dir, chunk_minutes), indent=4),
    }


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
    ap.add_argument("--chunk-minutes", type=int, default=30, help="chunk length (the trial uses 5)")
    a = ap.parse_args(argv)

    root = os.path.abspath(os.path.expanduser(a.root))
    if os.path.realpath(os.path.join(root, "obs-studio")) == os.path.realpath(os.path.join(HOME, ".config", "obs-studio")):
        sys.exit("refusing: that is the everyday OBS config")
    windows = find_windows()
    for k in ("camera", "pump"):
        print("{:7s} window: {}".format(k, windows.get(k, "NOT FOUND (pick it in OBS later)").replace("\r\n", " | ")))
    if a.dry_run:
        root = tempfile.mkdtemp(prefix="obs-monitor-dryrun-")
    elif monitor_instance_running(root):
        sys.exit("refusing: the monitor OBS is running; quit it first (it rewrites its config on exit)")

    files = render(root, a.record_dir, windows, a.chunk_minutes)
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
