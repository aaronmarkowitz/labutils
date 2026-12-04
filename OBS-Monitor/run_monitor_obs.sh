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
# One monitor at a time: a second one would record the same chunks twice (seen 2026-12-04).
if python3 -c "import sys; sys.path.insert(0, '$(dirname "$0")'); import install; sys.exit(0 if install.monitor_instance_running('$XDG_CONFIG_HOME') else 1)"; then
    echo "refusing: a monitor OBS (XDG_CONFIG_HOME=$XDG_CONFIG_HOME) is already running" >&2; exit 1
fi
# OBS 26 dlopens libpython privately (RTLD_LOCAL), so compiled extension modules imported by
# the script (ctypes, which pyepics needs; numpy) fail with "undefined symbol: PyFloat_Type".
# Preloading the same libpython makes its symbols global. Seen and fixed in the 2026-12-04 trial.
LIBPY=$(ldd /usr/lib/x86_64-linux-gnu/obs-scripting/_obspython.so | awk '/libpython3/{print $3; exit}')
if [[ -n "$LIBPY" ]]; then
    export LD_PRELOAD="$LIBPY${LD_PRELOAD:+:$LD_PRELOAD}"
fi
exec obs --multi --profile Monitor --collection Monitor "$@"
