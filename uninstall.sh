#!/usr/bin/env bash
# Remove Claude Status for the current user.
#
#   ./uninstall.sh          remove the hooks, the panel extension, the app files and the autostart entry
#   ./uninstall.sh --purge  also remove your settings and the session state files
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
APP_DIR="$DATA_HOME/claude-status"
EXT_UUID="claude-status@jehanzaib084.github.io"
EXT_DIR="$DATA_HOME/gnome-shell/extensions/$EXT_UUID"
SETTINGS="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/settings.json"
AUTOSTART="${XDG_CONFIG_HOME:-$HOME/.config}/autostart/claude-status-widget.desktop"
CONF_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/claude-status"
STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/claude-status"

PURGE=0
for arg in "$@"; do
    case "$arg" in
        --purge) PURGE=1 ;;
        -h|--help) sed -n '2,5p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "Unknown option: $arg (see --help)" >&2; exit 2 ;;
    esac
done

python3 "$REPO/tools/claude_hooks.py" uninstall --settings "$SETTINGS"

if command -v gnome-extensions >/dev/null; then
    gnome-extensions disable "$EXT_UUID" 2>/dev/null || true
fi
if [ -e "$EXT_DIR" ] || [ -L "$EXT_DIR" ]; then
    rm -rf "$EXT_DIR"
    echo "  panel: removed $EXT_DIR"
fi

if [ -L "$APP_DIR" ]; then
    rm "$APP_DIR"
    echo "  app:   removed link $APP_DIR"
elif [ -f "$APP_DIR/VERSION" ]; then
    rm -rf "$APP_DIR"
    echo "  app:   removed $APP_DIR"
fi

if [ -f "$AUTOSTART" ]; then
    rm "$AUTOSTART"
    echo "  autostart: removed"
fi

if [ "$PURGE" = 1 ]; then
    rm -rf "$CONF_DIR" "$STATE_DIR"
    echo "  purge: removed $CONF_DIR and $STATE_DIR"
fi

echo "Done. If the panel button is still showing, log out and back in."
