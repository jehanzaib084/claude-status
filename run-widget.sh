#!/bin/sh
# Start the floating Claude Status window (for desktops without GNOME Shell).
# Uses X11 mode (XWayland on Wayland) so it can stay on top and move freely.
# At login the screen can still be starting, so: restart it if it crashes (up to
# 5 times). Closing it with its X button exits with code 0, and then it stays closed.
cd "$(dirname "$0")" || exit 1
LOG="${XDG_STATE_HOME:-$HOME/.local/state}/claude-status/widget.log"
mkdir -p "$(dirname "$LOG")"
echo "=== start $(date '+%F %T') ===" > "$LOG"

tries=0
while [ "$tries" -lt 5 ]; do
    GDK_BACKEND=x11 python3 widget.py "$@" 2>>"$LOG"
    code=$?
    [ "$code" -eq 0 ] && exit 0
    tries=$((tries + 1))
    echo "=== exited with code $code at $(date '+%F %T'), restart $tries of 5 ===" >> "$LOG"
    sleep 3
done
