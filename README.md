<div align="center">

<img src="docs/logo.svg" width="96" alt="Claude Status logo">

# Claude Status

**Never miss a Claude Code session that's waiting on you.**

A live indicator for your Linux desktop that shows every Claude Code chat:<br>
which ones are **working**, which **need you**, and which are **done**. Click one to jump straight back.

[![CI](https://github.com/jehanzaib084/claude-status/actions/workflows/ci.yml/badge.svg)](https://github.com/jehanzaib084/claude-status/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
[![GNOME 46–50](https://img.shields.io/badge/GNOME-46%E2%80%9350-4a86cf?logo=gnome&logoColor=white)](#-platform-support)
[![No telemetry](https://img.shields.io/badge/telemetry-none-2ea44f)](#-privacy)

[**Quick start**](#-quick-start) · [**Features**](#-features) · [**How it works**](#-how-it-works) · [**FAQ**](#-faq) · [**Contributing**](CONTRIBUTING.md)

<img src="docs/tour.gif" width="960" alt="Tour: Claude Code asks a question in one VS Code window while you work in another. Claude Status glows, you click the chat in the top bar, VS Code jumps to it and you answer. Then: finished chats, choosing projects, alert settings and the floating card.">


</div>

---

## 🤔 Why

You start a few Claude Code chats, switch to something else, and come back twenty minutes later to find one has been sitting on *"Do you want to allow this command?"* the whole time.

Claude Status fixes that. It sits in your top bar (or floats over your windows), tracks every session through Claude Code's own hooks, and nudges you the moment one needs you.

## ⚡ Quick start

```bash
curl -fsSL https://raw.githubusercontent.com/jehanzaib084/claude-status/main/get.sh | bash
```

Then **log out and back in once**. That's it: no `sudo`, no build step, nothing to configure.

<details>
<summary><b>Prefer to clone it yourself?</b></summary>

```bash
git clone https://github.com/jehanzaib084/claude-status.git
cd claude-status
./install.sh
```

| Option | What it does |
|---|---|
| `--dev` | link to the cloned folder instead of copying (for hacking on it) |
| `--widget-autostart` | start the floating window at login (KDE, Xfce, other desktops) |
| `--no-hooks` | don't touch `~/.claude/settings.json` |
| `--no-extension` | skip the GNOME Shell extension |

</details>

**Update:** run the same command again. **Uninstall:** `~/.local/share/claude-status-src/uninstall.sh` (or `./uninstall.sh` in your clone; add `--purge` to remove settings too).

## ✨ Features

<table>
<tr>
<td width="50%" valign="top">

**🚦 Live state for every chat**<br>
*Needs you* (question, plan to approve, permission prompt), *Working*, *Done*, *Error* and *Idle*, each with a timer.

**🖱️ One click back**<br>
Click a chat to bring its VS Code window forward and open that exact Claude Code tab.

**🪟 Two views**<br>
A taskbar button with a drop-down, or a floating card you can drag anywhere. The card stays on screen and remembers its spot.

</td>
<td width="50%" valign="top">

**📁 Follow only what matters**<br>
Turn projects on and off from the *Projects* menu. Hidden projects don't show, don't count and don't alert.

**🔔 Alerts you control**<br>
A soft screen-edge glow, a desktop popup when a chat needs you, optional sounds, and one-click mute.

**🧠 Context warning**<br>
A "hand off" hint when a chat's context gets big, so you can start fresh before quality drops.

</td>
</tr>
</table>

| Taskbar button (default) | Floating card |
|:---:|:---:|
| <img src="docs/screenshots/panel.png" width="400" alt="Taskbar button with the drop-down open"> | <img src="docs/screenshots/floating.png" width="400" alt="Floating card"> |

## 🧩 Platform support

| Platform | Status |
|---|---|
| **GNOME 46–50** (Ubuntu, Fedora, Debian, Arch, ...): taskbar button + floating card | ✅ Supported (tested on GNOME 50) |
| **KDE Plasma, Xfce, Cinnamon, MATE** (X11 / XWayland): floating window | ✅ Supported |
| Tray icon for KDE, Xfce, Cinnamon, Budgie | 🚧 Planned |
| macOS menu bar · Windows system tray | 🚧 Planned ([ideas welcome](https://github.com/jehanzaib084/claude-status/issues)) |

Works with the Claude Code CLI and the VS Code extension. Needs Python 3.10+ with PyGObject (`python3-gi`), which most GNOME desktops already ship.

## 🔧 How it works

<img src="docs/architecture.svg" width="100%" alt="Architecture: Claude Code hooks feed hook.py, which writes one state file per chat. backend.py merges them with Claude Code's session list and drives the GNOME extension (taskbar button, floating card, edge glow) or the standalone window. Everything is local.">

- **`hook.py`** runs on Claude Code hook events (prompt sent, question asked, permission requested, stopped, ...). It is async, prints nothing and adds **nothing** to your chat context.
- **`backend.py`** merges those files with Claude Code's own list of running sessions and reads each chat's title and context size, only the new bytes since the last read. It is event-driven, with no busy polling.
- **`extension/`** draws the UI and sends your clicks back. **`widget.py`** is the standalone window for non-GNOME desktops.

## 🔒 Privacy

- ✅ **Zero network access.** No telemetry, no analytics, no update checks. [A test](tests/test_no_network.py) fails the build if network code is ever added.
- ✅ **Reads only** what Claude Code already writes on your machine: hook events, `~/.claude/sessions` and transcript titles and token counts.
- ✅ **Writes only** to `~/.local/state/claude-status/` and `~/.config/claude-status/`. The installer edits `~/.claude/settings.json` once, **with a backup**, and leaves your other settings alone.
- ✅ **Runs only** `code` (when you click a chat), `notify-send` and `canberra-gtk-play`.

`get.sh` is the one exception to "zero network": it downloads the source with `git`, and that's all it does.

## ⚙️ Configuration

The common things are in the menus. Everything else is in `~/.config/claude-status/config.json`, and changes apply within 30 seconds.

<details>
<summary><b>All settings</b></summary>

| Key | Default | Meaning |
|---|---|---|
| `mode` | `"panel"` | `"panel"` (taskbar button) or `"floating"` (card) |
| `hidden_projects` | `[]` | projects switched off in the *Projects* menu |
| `quiet_folders` | `[]` | project names not repeated on every row (e.g. your main repo) |
| `ignore_paths` | `[]` | sessions whose folder contains one of these strings are never recorded |
| `time_format` | `"%H:%M"` | [strftime](https://strftime.org/) format; `"%-I:%M %p"` for 12-hour time |
| `context_warn_tokens` | `300000` | show the "hand off" hint above this many context tokens |
| `ticket_pattern` | `""` | regex that finds a ticket id in the branch or chat title, e.g. `"([A-Z]+-[0-9]+)"` |
| `ticket_format` | `"{0}"` | how to show it; `{0}` is the first regex group |
| `muted` · `glow` · `notify_needs_you` · `sound_needs_you` · `sound_done` | | alert switches (also in the menu) |

</details>

## ❓ FAQ

<details>
<summary><b>Does it slow down Claude Code or use tokens?</b></summary>

No. The hook runs async, writes a tiny file and prints nothing, so it never enters the conversation.
</details>

<details>
<summary><b>I installed it but don't see the ✻.</b></summary>

Log out and back in (GNOME loads new extensions at login). Then `gnome-extensions info claude-status@jehanzaib084.github.io` should say `State: ACTIVE`. If the menu says the backend is not running, check `~/.local/state/claude-status/backend.log`; it's usually missing PyGObject (`sudo apt install python3-gi`).
</details>

<details>
<summary><b>A chat doesn't show up.</b></summary>

Restart that Claude Code session: hooks load when a session starts. Also check that the project isn't switched off under *Projects*.
</details>

<details>
<summary><b>Clicking a chat does nothing.</b></summary>

VS Code's `code` command must be on your `PATH`. Chats started in a terminal open their project folder in VS Code.
</details>

<details>
<summary><b>Can I keep using it without GNOME?</b></summary>

Yes: `./install.sh --widget-autostart` gives you the floating window on KDE, Xfce, Cinnamon, MATE and other X11 / XWayland desktops.
</details>

## 🤝 Contributing

PRs and ideas are welcome, especially the **tray icon** and **macOS / Windows** ports. [CONTRIBUTING.md](CONTRIBUTING.md) covers the dev setup, the tests, and how to run the extension in a nested GNOME Shell without logging out.

---

<div align="center">

If Claude Status saved you from a forgotten prompt, a ⭐ helps other people find it.

<sub>An independent community project, not affiliated with or endorsed by Anthropic. "Claude" and "Claude Code" are trademarks of Anthropic, PBC.<br>
MIT © 2026 <a href="https://github.com/jehanzaib084">Muhammad Jehanzaib</a></sub>

</div>
