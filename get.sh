#!/usr/bin/env bash
# One-line installer: download Claude Status from GitHub, then run install.sh.
#
#   curl -fsSL https://raw.githubusercontent.com/jehanzaib084/claude-status/main/get.sh | bash
#   curl -fsSL .../get.sh | bash -s -- --widget-autostart     # pass install.sh options
#
# This is the only script in the project that uses the network, and only to download
# (or update) the source with git. The app itself never connects anywhere.
set -euo pipefail
REPO_URL="https://github.com/jehanzaib084/claude-status.git"
SRC="${XDG_DATA_HOME:-$HOME/.local/share}/claude-status-src"

command -v git >/dev/null || { echo "error: git is required (sudo apt install git)." >&2; exit 1; }
if [ -d "$SRC/.git" ]; then
    echo "Updating $SRC"
    git -C "$SRC" pull --ff-only --quiet
else
    echo "Downloading Claude Status to $SRC"
    git clone --depth 1 --quiet "$REPO_URL" "$SRC"
fi
exec "$SRC/install.sh" "$@"
