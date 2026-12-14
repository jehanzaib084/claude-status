# Contributing

Thanks for helping. Small focused pull requests are easiest to review.

## Dev setup

```bash
git clone https://github.com/jehanzaib084/claude-status.git
cd claude-status
./install.sh --dev        # links ~/.local/share/claude-status and the extension to this folder
```

With `--dev`, edits to the Python files take effect the next time the backend starts (switch the extension off and on, or log out and in). On Wayland, GNOME only reloads `extension.js` at login, so use a nested shell (below) while you iterate.

## Layout

| File | Role |
|---|---|
| `hook.py` | Claude Code hook: one JSON state file per session. Standard library only; keep it fast. |
| `core.py` | Shared data code: merge state files with Claude Code's session list, settings, projects. |
| `backend.py` | Headless process started by the extension: JSON lines out, commands in. |
| `extension/` | GNOME Shell extension (panel view, floating card, glow). |
| `widget.py` | Standalone GTK 3 floating window for non-GNOME desktops. |
| `tools/claude_hooks.py` | Adds and removes our entries in `~/.claude/settings.json`. |

## Tests

```bash
python3 -m unittest discover -s tests
```

CI runs the same tests on every push, plus `shellcheck` and a syntax check of `extension.js`.

**No network code, ever.** `tests/test_no_network.py` fails if a shipped file gains network access. That is a promise to users, not a style rule.

## Run the extension without logging out

A headless nested GNOME Shell (GNOME 49+; use `--nested` on 48 and earlier) with its own D-Bus session and in-memory settings, so your desktop is untouched:

```bash
mkdir -p /tmp/cs/gnome-shell/extensions
ln -sfn "$PWD/extension" /tmp/cs/gnome-shell/extensions/claude-status@jehanzaib084.github.io
dbus-run-session -- bash -c '
  export XDG_DATA_HOME=/tmp/cs GSETTINGS_BACKEND=memory CLAUDE_STATUS_SHOT=/tmp/cs/shot.png \
         CLAUDE_STATUS_APP_DIR="'"$PWD"'"
  gnome-shell --headless --wayland --no-x11 --virtual-monitor 1600x1000 & sleep 6
  gnome-extensions enable claude-status@jehanzaib084.github.io; sleep 6; kill %1'
```

`CLAUDE_STATUS_SHOT` makes the extension open its view once and save a screenshot. To test with fake sessions, point `CLAUDE_STATUS_DIR` at a folder of state files. Never use real sessions for public images.

## Style

- Python: standard library plus PyGObject; no new dependencies without a good reason.
- JavaScript: GNOME Shell ESM, 4-space indent; keep GNOME 46–50 working (see `vbox()` in `extension.js`).
- User-visible text: short and plain.
