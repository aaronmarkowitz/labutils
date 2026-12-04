#!/bin/bash
# Launch the monitor OBS instance: its own config root, alongside the everyday OBS.
#   --multi            no "OBS is already running" prompt for this instance
# The window stays visible (GNOME may have no system tray to restore it from); the
# script starts recording once OBS has loaded. Minimise it by hand if wanted.
# The everyday OBS, if started *after* this one, shows "OBS is already running" ->
# click "Launch Anyway" (or start it with `obs --multi`).
set -euo pipefail
export XDG_CONFIG_HOME="${OBSMON_CONFIG_ROOT:-$HOME/.config/obs-monitor}"
if [[ ! -f "$XDG_CONFIG_HOME/obs-studio/basic/scenes/Monitor.json" ]]; then
    echo "not installed: run python3 $(dirname "$0")/install.py first" >&2; exit 1
fi
exec obs --multi --profile Monitor --collection Monitor "$@"
