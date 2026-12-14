#!/usr/bin/env bash
# Install Claude Status for the current user. No sudo needed.
#
#   ./install.sh                     install (copies files)
#   ./install.sh --dev               link to this folder instead of copying (for development)
#   ./install.sh --widget-autostart  also start the floating window at login (non-GNOME desktops)
#   ./install.sh --no-hooks          do not touch Claude Code's settings.json
#   ./install.sh --no-extension      do not install the GNOME Shell extension
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
APP_DIR="$DATA_HOME/claude-status"
EXT_UUID="claude-status@jehanzaib084.github.io"
EXT_DIR="$DATA_HOME/gnome-shell/extensions/$EXT_UUID"
SETTINGS="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/settings.json"
AUTOSTART="${XDG_CONFIG_HOME:-$HOME/.config}/autostart/claude-status-widget.desktop"
APP_FILES=(core.py hook.py backend.py widget.py run-widget.sh icon.svg VERSION)

DEV=0 HOOKS=1 EXTENSION=1 WIDGET_AUTOSTART=0
for arg in "$@"; do
    case "$arg" in
        --dev) DEV=1 ;;
        --no-hooks) HOOKS=0 ;;
        --no-extension) EXTENSION=0 ;;
        --widget-autostart) WIDGET_AUTOSTART=1 ;;
        -h|--help) sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "Unknown option: $arg (see --help)" >&2; exit 2 ;;
    esac
done

say() { printf '%s\n' "$*"; }
warn() { printf 'warning: %s\n' "$*" >&2; }

# ---------- checks ----------
command -v python3 >/dev/null || { echo "error: python3 is required." >&2; exit 1; }
python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' || { echo "error: Python 3.9 or newer is required." >&2; exit 1; }
if ! python3 -c 'import gi; gi.require_version("Gio", "2.0")' 2>/dev/null; then
    warn "PyGObject is missing. The panel needs it. Install it, then run this again:"
    warn "  Debian/Ubuntu: sudo apt install python3-gi gir1.2-gtk-3.0"
    warn "  Fedora:        sudo dnf install python3-gobject gtk3"
    warn "  Arch:          sudo pacman -S python-gobject gtk3"
fi
command -v notify-send >/dev/null || warn "notify-send not found: no desktop popups (package libnotify-bin / libnotify)."

say "Installing Claude Status $(cat "$REPO/VERSION")"

# ---------- app files ----------
mkdir -p "$DATA_HOME"
if [ -L "$APP_DIR" ]; then
    rm "$APP_DIR"
elif [ -d "$APP_DIR" ] && [ ! -f "$APP_DIR/VERSION" ]; then
    echo "error: $APP_DIR exists and is not a Claude Status install. Move it away first." >&2
    exit 1
fi
if [ "$DEV" = 1 ]; then
    [ -d "$APP_DIR" ] && rm -r "$APP_DIR"
    ln -s "$REPO" "$APP_DIR"
    say "  app:   $APP_DIR -> $REPO (dev link)"
else
    mkdir -p "$APP_DIR"
    for f in "${APP_FILES[@]}"; do cp "$REPO/$f" "$APP_DIR/$f"; done
    chmod +x "$APP_DIR/run-widget.sh"
    rm -rf "$APP_DIR/__pycache__"
    say "  app:   $APP_DIR"
fi

# ---------- Claude Code hooks ----------
if [ "$HOOKS" = 1 ]; then
    python3 "$REPO/tools/claude_hooks.py" install "$APP_DIR/hook.py" --settings "$SETTINGS"
else
    say "  hooks: skipped (--no-hooks)"
fi

# ---------- GNOME Shell extension ----------
RELOGIN=0
if [ "$EXTENSION" = 1 ] && command -v gnome-shell >/dev/null; then
    mkdir -p "$(dirname "$EXT_DIR")"
    rm -rf "$EXT_DIR"
    if [ "$DEV" = 1 ]; then
        ln -s "$REPO/extension" "$EXT_DIR"
    else
        cp -r "$REPO/extension" "$EXT_DIR"
    fi
    say "  panel: $EXT_DIR"
    gnome-extensions enable "$EXT_UUID" >/dev/null 2>&1 || true  # exits 0 even when it fails
    if gnome-extensions info "$EXT_UUID" 2>/dev/null | grep -q "State: ACTIVE"; then
        say "  panel: enabled and running"
    else
        # The running shell does not know a brand-new extension yet: make sure it is in the
        # enabled list so it starts at the next login.
        python3 - "$EXT_UUID" <<'PY' || warn "could not enable the extension; run: gnome-extensions enable $EXT_UUID"
import ast, subprocess, sys
uuid = sys.argv[1]
out = subprocess.run(["gsettings", "get", "org.gnome.shell", "enabled-extensions"],
                     capture_output=True, text=True, check=True).stdout.strip()
current = [] if out in ("@as []", "[]") else ast.literal_eval(out.replace("@as ", ""))
if uuid not in current:
    subprocess.run(["gsettings", "set", "org.gnome.shell", "enabled-extensions", str(current + [uuid])], check=True)
PY
        RELOGIN=1
    fi
elif [ "$EXTENSION" = 1 ]; then
    say "  panel: GNOME Shell not found, extension skipped. Use the floating window:"
    say "         $APP_DIR/run-widget.sh   (or install again with --widget-autostart)"
fi

# ---------- floating window autostart ----------
if [ "$WIDGET_AUTOSTART" = 1 ]; then
    mkdir -p "$(dirname "$AUTOSTART")"
    cat > "$AUTOSTART" <<EOF
[Desktop Entry]
Type=Application
Name=Claude Status
Comment=Claude Code sessions at a glance
Exec=$APP_DIR/run-widget.sh
Icon=$APP_DIR/icon.svg
X-GNOME-Autostart-enabled=true
EOF
    say "  autostart: $AUTOSTART"
fi

say ""
say "Done."
say "- New Claude Code sessions report their state right away. Already-open sessions"
say "  pick up the hooks after a restart of that session."
if [ "$RELOGIN" = 1 ]; then
    say "- Log out and back in once to show the panel button (GNOME loads new extensions at login)."
fi
say "- Settings: ${XDG_CONFIG_HOME:-$HOME/.config}/claude-status/config.json (see README)."
