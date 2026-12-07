# OBS-Monitor

Continuous, low-data OBS recording of the MAST-QG experiment (worker1): camera GUI + TurboLab
page, with a live EPICS overlay of vacuum, trap-laser and UV-laser state, cut into 30-min
chunks and pruned to a size cap and a free-disk floor.

## How it fits together

| Piece | What it does |
|---|---|
| `run_monitor_obs.sh` | Starts a **second, separate OBS instance**: `XDG_CONFIG_HOME=~/.config/obs-monitor obs --multi --profile Monitor --collection Monitor ` (window left visible: GNOME may have no tray to restore it from). The everyday OBS (`~/.config/obs-studio`) is untouched, so its replay buffer and hotkeys keep working. |
| `stop_monitor_obs.sh` | Stops the monitor without OBS 26's "Exit OBS?" prompt (which it always shows while recording): asks the script to stop recording via a stop file, waits for the recording to close, then closes OBS. |
| `install.py` | Writes that instance's config (profile, scene collection with the script attached, global.ini) and creates `~/Videos/monitor/` with the pruner marker `.obs-monitor-dir`. `--dry-run` renders to a temp dir. Refuses the everyday config dir, refuses to overwrite without `--force`, refuses while the monitor OBS runs. |
| `obs_monitor_script.py` | The OBS script. Overlay text from `obsmon.reader` once a second; recording driven by `obsmon.controller`. Buttons: *Pause monitor*, *Resume monitor now* (Tools → Scripts). |
| `obsmon/channels.py` | Channel list + overlay formatting + liveness rules (read its docstring). |
| `obsmon/reader.py` | Background thread, read-only `pyepics` gets every 2 s. Never writes a PV. |
| `obsmon/controller.py` | Chunking, disk-floor stop, yielding to ad hoc recordings, auto-resume. |
| `obsmon/adhoc.py` | Detects another OBS recording: an `obs-ffmpeg-mux` helper that neither descends from this OBS (it is started through `sh -c`) nor writes into the monitor's folder. |
| `obsmon/archive.py` | Archive mode (OBS script setting "Archive old chunks", on by default since 2026-12-07; CRF 42, delete-oldest): when live chunks reach `cap_gb` or free space drops below `floor_gb + archive_margin_gb`, the script starts this detached (nice 19, ionice idle). It re-encodes every closed chunk (libx264 CRF 42, video only) into `archive_<first start>_to_<last end>/` inside the monitor folder, verifies each copy by decoding every frame (no decode errors, frame count equal to the original packet count, duration within 1 s), then removes that original. `manifest.json` in the folder records the list and states, so an interrupted run resumes the same folder. Unreadable chunks, and chunks that fail twice, are moved in unchanged. Never deletes archives. `--dry-run`, `--now`; log `~/.config/obs-monitor/archive.log`. |
| `obsmon/prune.py` | Deletes oldest `monitor_YYYY-MM-DD_hh-mm-ss.mkv` only, only in a dir with the marker, never the newest or anything < 2 min old. `--dry-run`, `--self-test`. |

Overlay text from a live read-only sweep on 2026-12-04 (OBS not involved):

```
2026-12-04 17:08:17 EST  Vacuum
P chamber 4.0e-05  foreline 1.1e+00  inlet 1.0e+03 mbar
Laser X 0.012 mW (set 0.001)  servo ON
Laser Z 0.053 mW (set 0.020)  servo ON
UV OFF [UDF INVALID]  emitting OFF
```
Pump status (turbo/backing/system) is deliberately not on the overlay: the EPICS values disagreed with
the TurboLab page, so the TurboLab window crop in the band is the record for the pumps. A servo line gains
`RAILED` when the servo output is at its limit. `NOT TRACKING x<P/P_set>` exists but is off
(`SHOW_NOT_TRACKING` in `obsmon/channels.py`): the ISS loop is proportional-only, so a steady offset is normal.

Laser power = `Y1:DMD-LASER_PO{X,Z}_OUT16 / Y1:AUX-ISS_{X,Z}_CAL` (counts / counts-per-mW, as in
`scripts/engage_intensity_servo_x.sh`); `set` = `ISS_{X,Z}_SETPOINT_MW`. Flags that replace or follow
values: `n/c` (not connected), `STALE`, `VACUUM POLLER DOWN - values frozen`, `UV SERVICE STALE`,
`READER STALLED`, and EPICS alarms as `[STATUS SEVERITY]`.

## Defaults

| Setting | Value | Where |
|---|---|---|
| Output | 1920×1350 (camera GUI 1:1, band below for overlay + TurboLab), 2 fps, x264 "VBR" = CRF 30 capped at 800 kbit/s, tune zerolatency (`install.py --encoder compact` = threads=1: ~7 s gap, ~0.95 GB/day), keyframe 10 s, mkv | `install.py` (`profile_ini`, `RECORD_ENCODER`) |
| Audio | none captured; one mono 32 kbit/s silent track (OBS needs ≥1 track) | same |
| Chunk | 2 h (Alma, 2026-12-05) | script settings / `install.py --chunk-minutes` |
| Keep at most | 20 GB (1 GB = 1e9 B) of monitor chunks | script settings |
| Keep free on `/` | 15 GB; below that after pruning, the monitor **stops** (DISK_LOW) and re-checks every 10 min | script settings |
| Ad hoc | records straight through ad hoc clips (Alma, 2026-12-04). Optional setting "Stop while another OBS is recording": stops after ≥ 3 s, restarts 15 s after it ends | script settings |
| Manual stop | treated as a pause; auto-resume after 10 min (0 = never) | script settings |

Budget (superseded estimate): ≤ 200 + 32 kbit/s → ≤ 2.5 GB/day upper bound, so 20 GB ≈ 8+ days.

## Requirements

- worker1 with a logged-in X session on `:0` (window capture). Screen never idles (`idle-delay 0`).
- `dualcam_fast.py` window open and not minimized; the TurboLab page open in Firefox.
- conda env `obs-monitoring` (`environment.yml`, Python 3.9 to match OBS 26's libpython3.9).
- If the everyday OBS is started *after* the monitor, it asks "OBS is already running" → *Launch Anyway*.

## Tests

```
cd OBS-Monitor && ~/.conda/envs/obs-monitoring/bin/python -m pytest -q     # 39 tests; -m control selects the 19 negative controls
~/.conda/envs/obs-monitoring/bin/python -m obsmon.prune --self-test
~/.conda/envs/obs-monitoring/bin/python -m obsmon.archive --dir ~/Videos/monitor --dry-run
```

## Limitations

- No alerting: if the monitor stops (disk floor, crash, logged-out session) nothing notifies anyone;
  it shows only in the monitor OBS's Script Log and as a gap in `~/Videos/monitor/`.
- The installed scene collection points at the script by absolute path in this checkout; re-run
  `install.py --force` after moving or merging the code.
