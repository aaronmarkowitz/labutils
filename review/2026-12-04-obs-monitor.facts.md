# Verified facts for the OBS-Monitor review page (all from tool results in the building session, 2026-12-04, worker1)

Repo aaronmarkowitz/labutils (PUBLIC), branch feat/obs-monitor, sha 7a2f0aa (full 7a2f0aaf954ed35088300053b0985e3992365336), pushed.
Code: /home/controls/Documents/labutils-obs-monitor/OBS-Monitor (a git worktree; Alma's empty folder /home/controls/labutils/OBS-Monitor is untouched, the code lands there on merge).
GitHub base for links: https://github.com/aaronmarkowitz/labutils/blob/7a2f0aaf954ed35088300053b0985e3992365336/OBS-Monitor/<file>
Files: README.md, HANDOFF.md, obs_monitor_script.py, install.py, run_monitor_obs.sh, obsmon/{channels,reader,controller,prune,adhoc,preview}.py, tests/.

## What Alma asked (her words, 2026-12-04)
"create a new conda environment obs-monitoring. Start building using pyepics for the vacuum information and your defaults otherwise. Do not record a vacuum csv. Display the laser and uv state as an overlay as well. Allow ad hoc recordings to pause the monitor. Do not run the trial until permission is given."

## Built and checked [measured]
- conda env obs-monitoring: Python 3.9.23, pyepics 3.5.8, numpy 2.0.2.
- The env's pyepics loads inside /usr/bin/python3 (system libpython3.9, the interpreter OBS 26.1 embeds) run with a copy of the running OBS's environment; it read Y1:AUX-CHAMBER_PRESSURE and Y1:DMD-LASER_POX_INMON.
- Tests: `pytest -q` 39 passed; `pytest -m control` 19 passed (negative controls). 11 planted bugs (e.g. pruner without its folder check, newest file unprotected, no ad hoc debounce, ignored disk floor, vacuum-poller flag disabled, own recording helper counted as ad hoc) were each caught by a failing test.
- `python -m obsmon.prune --self-test`: PASSED. `python3 install.py --dry-run`: rendered 4 config files into /tmp only; found the camera window (Dual Camera Fast, dualcam_fast.py) and the TurboLab Firefox window.
- Live read-only overlay (python -m obsmon.preview), 16/16 channels connected, vacuum poller process detected:
```
2026-12-04 11:29:26 EST  Vacuum
P chamber 4.0e-05  foreline 1.1e+00  inlet 1.0e+03 mbar
Turbo Off 0 rpm [LOLO MAJOR]  Backing Off  System Off
Laser X 0.012 mW (set 0.001)  Z 0.054 mW (set 0.020)
UV OFF [UDF INVALID]  emitting OFF
```
- No vacuum CSV is written anywhere (as asked).
- Nothing installed, no OBS started, no recording made. ~/.config/obs-studio (everyday OBS config) never written.

## Design decisions Claude made (each reversible)
1. Monitor = a SECOND OBS instance with its own config folder (XDG_CONFIG_HOME=~/.config/obs-monitor, `obs --multi`), not a profile switch inside the everyday OBS. Reason [measured, read in OBS 26 libraries]: OBS 26 runs script timers on its video thread (python_tick registered with obs_add_tick_callback); switching profile resets video, which is unsafe from there. Consequence: everyday OBS, its replay buffer (Ctrl+F save) and its settings are untouched. Reverse: run the script inside the everyday OBS (would need the profile switching that was judged unsafe).
2. "Pause for ad hoc" implemented as: monitor stops its recording while another OBS records for >= 3 s, restarts 15 s after that recording ends (a 1-2 s replay-buffer save does not trigger it). Detector looks for OBS's recording helper process obs-ffmpeg-mux not descended from the monitor and not writing into the monitor folder. Setting "Stop while another OBS is recording", default ON as Alma asked.
3. Liveness per channel group: vacuum records are refreshed by the IOC every second even if the pump poller died [read in source: epics/leybold_turbolab.db SCAN "1 second"], so the overlay checks the poller process run_leybold_turbolab.py and shows "VACUUM POLLER DOWN - values frozen". UV: UVD_UPTIME advances by 60 every 60 s [measured over 130 s] -> "UV SERVICE STALE" after 150 s. Trap-laser photodiode records: STALE if older than 30 s. Setpoints/calibrations: connection only. Disconnected -> "n/c".
4. Recording settings: 640x360, 2 fps, x264 with quality target CRF 30 capped at 200 kbit/s (cap because camera noise makes a pure quality target unbounded), keyframe every 10 s, mkv, no audio capture (one silent mono 32 kbit/s track because OBS requires one). Upper bound ~2.5 GB/day [inferred from the caps; not measured]. For comparison the everyday profile recorded 5 fps at fixed 2500 kbit/s + 160 kbit/s audio [measured from OBS log and file sizes] ~ 29 GB/day.
5. Chunks of 30 min; before each chunk the pruner keeps monitor recordings <= 20 GB and free disk on / >= 15 GB (1 GB = 1e9 bytes); if 15 GB free cannot be reached the monitor stops and re-checks every 10 min. Pruner deletes only files named monitor_YYYY-MM-DD_hh-mm-ss.mkv, only in a folder holding the marker file .obs-monitor-dir, never the newest or anything < 2 min old. Runs inside OBS before each chunk, so no extra systemd timer.
6. Manual Stop in the monitor OBS = pause; auto-resume after 10 min (setting; 0 = never). Buttons "Pause monitor" / "Resume monitor now" under Tools > Scripts.
7. Monitor window left visible (no --minimize-to-tray): GNOME may have no tray to restore it from.
8. Code lives on branch feat/obs-monitor in a separate worktree because ~/labutils is on feat/loader-small-particle with uncommitted changes.

## Corrections to what Claude told Alma earlier today
- Said "only one OBS can run at a time" -> wrong for this setup: OBS 26 runs a second instance with --multi. Consequence: the monitor does NOT take over the everyday OBS or its replay buffer, and installing needs NO restart of the everyday OBS.
- Said past recordings were 30 fps -> they were 5 fps at a fixed 2500 kbit/s; the size came from the fixed bitrate, not the frame rate.
- If the everyday OBS is opened after the monitor is running, it shows "OBS is already running" -> click "Launch Anyway" (or start it with `obs --multi`).

## Observations for Alma (not acted on)
- Pumping station reads System Off, Turbo Off 0 rpm (LOLO MAJOR alarm), Backing Off, inlet 1000 mbar, while chamber reads 4.0e-05 mbar [measured caget].
- Y1:AUX-UVD_LASER_STATE carries alarm UDF/INVALID (record value undefined) [measured].
- Disk /: 467 GB, 33 GB free (93% used) [measured df]. ~/Videos holds 8 old everyday-OBS recordings, 30.5 GB, Nov 4 - Dec 2 (largest 21.7 GB) [measured ls]; candidates for Alma to move/delete; Claude deleted nothing.
- The labutils repo is public; feature branch pushed there (code only: channel names, paths; no addresses or credentials).

## Decisions for Alma (one card each)
A. Trial go-ahead. What the trial does: Claude runs `python3 install.py` (writes ~/.config/obs-monitor/ and creates ~/Videos/monitor/ with the marker), starts the monitor OBS (a second OBS window on worker1's screen) with 5-min chunks, leaves it 60 min, then reports measured GB/day, the OBS log's encoder lines, a short sample clip, chunk names vs the pruner pattern, and whether the overlay updates. Ad hoc check needs a person to press Record in the everyday OBS for ~30 s (Claude cannot press it: OBS 26 has no remote control). Options: run now (rec) / run at a time she names in the note / not yet.
B. Keep the monitor recording during ad hoc clips? Her instruction "allow ad hoc recordings to pause the monitor" was given when Claude had said only one OBS could run. Now both can record at once. Options: keep the pause as asked (default in code), or record through ad hoc clips (no gap in the continuous record; cost: one extra 640x360 2 fps encoder while she records, small CPU, and the monitor's ~2.5 GB/day budget is unchanged). Claude's recommendation: record through (no gaps) — flips if worker1 CPU is tight while dualcam_fast acquires at 200 fps (not measured). It is one checkbox either way.
C. What "laser state" means on the overlay. Claude read it as the two trap-laser powers: X and Z in mW = photodiode counts (Y1:DMD-LASER_POX_INMON, POZ_INMON) / calibration in counts per mW (Y1:AUX-ISS_X_CAL, ISS_Z_CAL), the same conversion scripts/engage_intensity_servo_x.sh uses, plus the intensity-servo setpoint ISS_X/Z_SETPOINT_MW. "UV state" = UV laser state + emitting (Y1:AUX-UVD_LASER_STATE, UVD_EMITTING). Not shown: whether the intensity servo is engaged (would need a rule from the filter-module switch state). Options: keep (rec) / also show servo engaged (Claude defines the rule from engage_intensity_servo_x.sh, shows it next time) / different meaning (note).

## Not checked (each needs OBS running = the trial)
pyepics import inside the OBS process; overlay updating in OBS; start/stop recording from the script timer (that these are queued to OBS's UI thread is inferred from recall of OBS 26 source, not verified); chunk filenames; encoder honouring the cap and real GB/day; ad hoc detector firing on a real recording; both OBS instances capturing the same windows; no first-run wizard; behaviour after reboot/logout (no autostart installed; nothing alerts anyone if the monitor stops).
