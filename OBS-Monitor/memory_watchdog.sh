#!/bin/bash
# Log the monitor OBS's memory once a minute; stop it cleanly (stop_monitor_obs.sh) if it exceeds
# LIMIT_MB. Exits when the monitor is no longer running. Added 2026-12-04 while it is still open
# whether the 1 s window-capture refresh leaks (12-16 min samples were inconclusive).
#   setsid nohup ./memory_watchdog.sh >/dev/null 2>&1 &
ROOT="${OBSMON_CONFIG_ROOT:-$HOME/.config/obs-monitor}"
LIMIT_MB="${LIMIT_MB:-4000}"
LOG="$ROOT/memory.log"
HERE="$(cd "$(dirname "$0")" && pwd)"
pid() { python3 -c "import sys; sys.path.insert(0, '$HERE'); import install; p = install.monitor_pid('$ROOT'); print(p or '')"; }
P=$(pid); [[ -z "$P" ]] && { echo "$(date -Is) monitor not running; watchdog not started" >> "$LOG"; exit 0; }
echo "$(date -Is) watchdog start pid=$P limit=${LIMIT_MB}MB" >> "$LOG"
while kill -0 "$P" 2>/dev/null; do
    RSS=$(( $(ps -o rss= -p "$P" 2>/dev/null || echo 0) / 1024 ))
    echo "$(date -Is) rss_mb=$RSS" >> "$LOG"
    if (( RSS > LIMIT_MB )); then
        echo "$(date -Is) over limit: stopping monitor" >> "$LOG"
        "$HERE/stop_monitor_obs.sh" >> "$LOG" 2>&1
        exit 0
    fi
    sleep 60
done
echo "$(date -Is) monitor pid $P gone; watchdog exit" >> "$LOG"
