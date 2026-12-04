# OBS-Monitor — HANDOFF

## §0 Current state (2026-12-04)

**Branch** `feat/obs-monitor` (pushed) (worktree `/home/controls/Documents/labutils-obs-monitor`, code in
`OBS-Monitor/`). Not merged. Nothing installed: `~/.config/obs-monitor`, `~/Videos/monitor`,
autostart are all absent; the everyday OBS config `~/.config/obs-studio` was never written.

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
