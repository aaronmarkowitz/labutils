# OBS-Monitor — HANDOFF

## §0a Archiver (2026-12-07, branch feat/obs-monitor @ 71f8c93) — built, OFF, waiting on Alma
Ask (Alma): "when the 20GB cap is reached, the existing videos are compressed and archived in a single
folder titled by its date range and left in the monitor folder."
- `obsmon/archive.py`: compresses closed chunks into `~/Videos/monitor/archive_<start>_to_<end>/`
  (libx264 CRF 30 medium, video only), verifies each by decoding, then removes the original.
  Trigger: live >= cap_gb, or free < floor+margin with >= 3 GB closed, or free < floor.
  69 tests pass; end-to-end detached launch checked on temp copies. Never run on real chunks.
- Measured: real 2-h chunk 256 -> 74 MB, SSIM 0.998, ~4.4 min encode, no live frame gaps during it.
- Review page (2 decisions: quality, disk-full policy): https://claude.ai/artifact/8btSsBdh9sUPmijmaqARVY
  Answered 16:38: compress harder; delete-oldest (applied, 612e682). Next page, CRF 34/38/42 samples
  (v2, adds busiest-hour sample; recommend 38: 10-12 MB per 2 h, ~80-97 days): https://claude.ai/artifact/HUh32ewyoSgHx18HYg8Cu4
  Arm via code defaults (archive_old True, archive_crf N) + test update, not a Monitor.json edit (install.py --force would undo it);
  confirm the 'old chunks: ARCHIVE' line in the OBS log; manual first run needs --crf N.
  Rehearsal on 69 copied early chunks: all archived and verified, none failed (31 min, contended).
  (spec `../review/2026-12-07-obs-archive.spec.json`). Read answers: ArtifactData get review/answers.
- DEADLINE: today's pruner starts deleting the oldest live chunks around 2026-12-10 early morning
  (23.05 GB free on 12-07 11:20, floor 15, 3.1 GB/day).
- To arm after approval: `stop_monitor_obs.sh`; set `archive_old: true`, `archive_crf: <her choice>`
  (policy default is delete-oldest) in the Monitor scene collection's script settings
  (~/.config/obs-monitor/obs-studio/basic/scenes/Monitor.json, `modules["scripts-tool"][0]["settings"]`,
  edit only after OBS has exited because OBS rewrites the file on exit); `run_monitor_obs.sh` (detached); then
  `python -m obsmon.archive --dir ~/Videos/monitor --dry-run` and watch ~/.config/obs-monitor/archive.log.
- Noted, not acted on: the OBS log grows ~30 MB/day (xcompcap re-apply lines).

## §0 Current state (2026-12-04)

**Running now (since 2026-12-05 10:52:10, unattended):** monitor OBS with window capture re-read every
1 s, 1920x1350, x264 zerolatency, 2-h chunks into `~/Videos/monitor/`; `memory_watchdog.sh` logs RSS to
`~/.config/obs-monitor/memory.log` and stops the monitor cleanly above 4000 MB.
Stop: `./stop_monitor_obs.sh` (no exit prompt). Start: `./run_monitor_obs.sh &` then `./memory_watchdog.sh &`.
Memory settled: 16.5 h overnight (987 samples) plateaued at 1.29-1.42 GB - no leak.
Split gap: zerolatency ~2 s, 2.17 MB/min (~3.1 GB/day; 20 GB cap ~6 days). `--encoder compact`
(threads=1): ~7 s, 0.66 MB/min. Old default: ~21 s, 0.59 MB/min.

**Next**
1. Alma may switch to `--encoder compact` if ~6 days of retention at 20 GB is too short.
2. Alma's calls: autostart on login (`~/.config/autostart/obs-monitor.desktop` -> run_monitor_obs.sh +
   watchdog); merge `feat/obs-monitor` to main, then `install.py --force --capture window` from the
   merged path (the scene points at the script by absolute path in this worktree).
3. Step summary `summaries/<date>-obs-monitor-trial.html` from the trial log below.

**Branch** `feat/obs-monitor` (pushed) (worktree `/home/controls/Documents/labutils-obs-monitor`, code in
`OBS-Monitor/`). Not merged. Installed for the trial: `~/.config/obs-monitor` (monitor OBS config, `--capture window
--chunk-minutes 5`), `~/Videos/monitor/` (+ marker). No autostart. The everyday OBS config
`~/.config/obs-studio` was never written.

**Done and verified (offline / read-only)**
- conda env `obs-monitoring` (py 3.9.23, pyepics 3.5.8, numpy 2.0.2). Loaded into `/usr/bin/python3`
  (system libpython3.9, the one OBS 26 embeds) under the running OBS's environment: reads Y1:AUX and Y1:DMD.
- `pytest -q`: 39 passed; `pytest -m control`: 19 passed. 11 planted mutations (no marker check, newest
  unprotected, loose filename match, no ad hoc debounce, ignored disk floor, poller flag off, laser
  stale off, own mux counted as ad hoc, direct-parent-only ownership, loose poller match,
  Thread._stop shadow): every one caught.
- `python -m obsmon.prune --self-test`: PASSED. `python3 install.py --dry-run`: renders 4 files to /tmp,
  finds the camera and TurboLab windows.
- `python -m obsmon.preview`: 16/16 channels connected, vacuum poller detected.

**Design decisions (and why)**
- Monitor = second OBS instance (own `XDG_CONFIG_HOME`, `--multi`), not a profile switch in the
  everyday OBS: OBS 26 script timers run on the video thread (verified: `python_tick` registered via
  `obs_add_tick_callback` in libobs-scripting), and a profile switch resets video → unsafe there.
  That start/stop recording are queued to the UI thread (so safe from a timer) is INFERRED from
  recall of OBS 26 `api-interface.cpp`, not verified here — trial item 3.
- Liveness: vacuum records are SCAN 1 s soft records (timestamp refreshes even if the poller died) →
  check the `run_leybold_turbolab.py` process; UV → `UVD_UPTIME` changes every 60 s (measured) → stale
  after 150 s; trap-laser INMON → record age > 30 s.
- Encoder: x264 VBR (CRF 30, cap 200 kbit/s) because camera noise makes pure CRF unbounded. The old
  everyday profile recorded 5 fps at CBR 2500 kbit/s + 160 kbit/s audio ≈ 29 GB/day.

**Unproven until the trial (each needs OBS running)**
1. pyepics/numpy import inside the OBS process (script log line "EPICS reader started").
2. Overlay leaves "connecting" and updates once a second.
3. `obs_frontend_recording_start/stop` from the script timer work; chunks split every N min.
4. Chunk filenames match `monitor_YYYY-MM-DD_hh-mm-ss.mkv` (else the pruner ignores them).
5. x264 "VBR" honoured (OBS log `rate_control: VBR`, `fps_num: 2`); measured GB/day.
6. Ad hoc detector fires when the everyday OBS records; monitor resumes 15 s after.
7. Both OBS instances capture the same windows; capture survives the camera window being covered.
8. Monitor OBS starts without a first-run wizard (global.ini seeded with FirstRun=true).

## Trial log (2026-12-04, Alma's go-ahead via review page; monitor running since 16:28 with restarts)
Measured (each from a tool result this session):
- EPICS reader inside OBS needs `LD_PRELOAD` of libpython (OBS 26 dlopens it RTLD_LOCAL; without it
  `_ctypes ... undefined symbol: PyFloat_Type`). Fixed in `run_monitor_obs.sh`.
- Chunking: controller splits on time, prunes, restarts; split gap 14-20 s (stop latency).
  Chunk names match the pruner pattern. x264 log: VBR, crf 30, fps 2.
- Window capture (XComposite) froze under llvmpipe (no hardware GL: Mesa 20.3.5 does not know the
  Raptor Lake GPU 0xa782; Xorg "Refusing to try glamor on llvmpipe"): camera area changed in 7/601
  frames. Screen capture (XSHM): 113/601 and 122/601. Window capture + script re-applying the source
  settings every 1 s: 281/601 and 276/601, works with the window covered (Alma: windows will normally
  be covered on the same workspace). Windows' own images verified live with `xwd -id`.
- Data rate: 640x360 cap 200: 843 KB and 822 KB per 5 min (~22 kbit/s, 0.24 GB/day).
  1920x1350 cap 800, window capture: 3.25 MB and 3.23 MB per 5 min (~87 kbit/s, 0.94 GB/day).
  Camera settings text readable at 1920x1350 (Exp 0.10 ms, FPS 30 set / 18.1 measured, ROI).
- Memory (monitor OBS RSS): refresh ON 1169 -> 1315 MB over 90-901 s (fit +870 MB/h, still rising);
  refresh OFF 832 -> ~1240 MB in 8 min then flat (fit -77 MB/h after 90 s); Xorg flat at 557 MB.
  Inconclusive at 12 min. 60-min refresh-ON run started 17:32:36 (`mem_refresh_60m.txt` in the session
  scratch). If it keeps rising: replace OBS window capture with the script grabbing each window
  (XGetImage, as `xwd -id` showed live) into /dev/shm and an OBS image source; or a size watchdog.
- 60-min collector (16:29-17:30): 32 chunk files, no errors, OBS CPU ~31% of one core.
- Pump status removed from the overlay (Alma); TurboLab window is the pump record. Laser power now
  from POX/POZ_OUT16 (servo input). Alma will recalibrate ISS_X_CAL (scale + dark offset).
- Two monitors ran at once for ~1 min (SIGINT mid-split was ignored, then relaunch); fixed with a
  single-instance guard in `run_monitor_obs.sh`.
- Servo flags RAILED / NOT TRACKING added (no EPICS channel reports trap-laser controller power).
  Live: X (off per Alma) NOT TRACKING x12, Z (on) x2.7. CTL output = gain x error within 1% on both
  axes (Isat filter ~unit DC gain here): low DC loop gain, modulation not acting, or calibration -
  undetermined (Alma suspects calibration).
- TurboLab page shows turbo 1200 Hz / 19.2 W while EPICS says Turbo Off 0 rpm: poller mapping suspect.

## Next (trial — needs Alma's go)
```
cd /home/controls/Documents/labutils-obs-monitor/OBS-Monitor
python3 install.py                          # writes ~/.config/obs-monitor + ~/Videos/monitor/.obs-monitor-dir
./run_monitor_obs.sh &                      # second OBS window (left visible for the trial)
# Tools -> Scripts -> obs_monitor_script.py: set Chunk length 5 min for the trial; read Script Log
# after 60 min:
ls -l --time-style=full-iso ~/Videos/monitor/
grep -E 'rate_control|fps_num|bitrate' "$(ls -t ~/.config/obs-monitor/obs-studio/logs/*.txt | head -1)"
# ad hoc: record 30 s in the everyday OBS -> monitor Script Log shows MONITORING -> YIELDING -> MONITORING
```
Then: step summary `summaries/<date>-obs-monitor-trial.html`, set chunk back to 30 min, optional
autostart (`~/.config/autostart/obs-monitor.desktop` → `run_monitor_obs.sh`), merge to main.
