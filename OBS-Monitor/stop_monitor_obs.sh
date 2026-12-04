#!/bin/bash
# Stop the monitor OBS without its "Exit OBS?" prompt: ask the script to stop recording (stop file),
# wait for the recording helper to finish, then close OBS (SIGINT = normal window close).
set -euo pipefail
ROOT="${OBSMON_CONFIG_ROOT:-$HOME/.config/obs-monitor}"
HERE="$(cd "$(dirname "$0")" && pwd)"
PID=$(python3 -c "import sys; sys.path.insert(0, '$HERE'); import install; p = install.monitor_pid('$ROOT'); print(p or '')")
if [[ -z "$PID" ]]; then echo "monitor OBS not running"; exit 0; fi
touch "$ROOT/obsmon-stop"
trap 'rm -f "$ROOT/obsmon-stop"' EXIT
# Match only the helper itself (argv[0] ends in obs-ffmpeg-mux, argv[1] in the monitor folder), not any
# shell whose command line merely mentions it (a false positive seen in the 2026-12-04 test).
MUX='^[^ ]*/obs-ffmpeg-mux [^ ]*/Videos/monitor/'
for i in $(seq 1 90); do                       # recording stop takes ~15-20 s (measured)
    pgrep -f "$MUX" >/dev/null || break
    sleep 1
done
if pgrep -f "$MUX" >/dev/null; then
    echo "recording did not stop within 90 s; OBS left running (it will show its exit prompt if closed now)" >&2
    exit 1
fi
kill -INT "$PID"
for i in $(seq 1 30); do kill -0 "$PID" 2>/dev/null || { echo "monitor OBS stopped (pid $PID)"; exit 0; }; sleep 1; done
echo "OBS still running 30 s after SIGINT (pid $PID); check its window" >&2; exit 1
