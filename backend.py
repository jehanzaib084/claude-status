#!/usr/bin/env python3
"""Claude Status backend for the GNOME taskbar extension (extension/).

No window. The extension starts it and reads one JSON line from stdout each time
the view changes. It reads commands from stdin, one JSON object per line:
  {"cmd": "open", "sid": "..."}    bring that chat forward in VS Code
  {"cmd": "seen", "sid": "..."}    mark a finished chat as seen
  {"cmd": "remove", "sid": "..."}  drop a chat from the list
  {"cmd": "set", "key": "glow", "value": true}   change a setting (alerts, mode, card position)
  {"cmd": "project", "root": "/path", "show": false}   follow or stop following a project
  {"cmd": "refresh"}
It exits when stdin closes, so it never outlives the extension.
Alerts (desktop popup, sounds) run here; the edge glow is drawn by the extension
from the "flash" list.
"""
import fcntl
import json
import os
import sys
import time
from urllib.parse import quote

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

from core import (CONF_PATH, DEFAULT_CONF, REGISTRY_DIR, STATE_DIR, ago, clean_env, collect,  # noqa: E402
                  display_name, fmt_time, fmt_tokens, load_conf, load_json, project_list, run_quiet,
                  set_project_shown, visible, vscode_root)

LOCK_PATH = os.path.join(os.path.dirname(STATE_DIR), "backend.lock")
FLAGS = ("muted", "glow", "notify_needs_you", "sound_needs_you", "sound_done", "card_collapsed")


def _int_or_none(v):
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


VALUES = {"mode": lambda v: v if v in ("panel", "floating") else "panel",
          "card_x": _int_or_none, "card_y": _int_or_none}


class Backend:
    def __init__(self, loop):
        self.loop = loop
        self.conf = load_conf()
        self.sessions = []
        self.projects = []
        self.prev = None
        self.seen = set()
        self.flash = []
        self.inbuf = b""
        self._reload_id = 0
        os.makedirs(STATE_DIR, exist_ok=True)
        self.monitors = []
        for d in (STATE_DIR, REGISTRY_DIR):
            if os.path.isdir(d):
                m = Gio.File.new_for_path(d).monitor_directory(Gio.FileMonitorFlags.NONE, None)
                m.connect("changed", self.on_dir_changed)
                self.monitors.append(m)
        GLib.timeout_add_seconds(30, self.tick)
        GLib.io_add_watch(sys.stdin.fileno(), GLib.PRIORITY_DEFAULT,
                          GLib.IOCondition.IN | GLib.IOCondition.HUP | GLib.IOCondition.ERR, self.on_stdin)
        self.reload()

    # ---------- input ----------
    def on_stdin(self, fd, cond):
        try:
            data = os.read(fd, 65536)
        except OSError:
            data = b""
        if not data:
            self.loop.quit()
            return False
        self.inbuf += data
        while b"\n" in self.inbuf:
            line, self.inbuf = self.inbuf.split(b"\n", 1)
            try:
                self.handle(json.loads(line))
            except Exception as e:
                print(f"bad command {line[:200]!r}: {e}", file=sys.stderr)
        return True

    def handle(self, c):
        cmd = c.get("cmd")
        s = next((x for x in self.sessions if x["session_id"] == c.get("sid")), None)
        if cmd == "open" and s:
            self.seen.add((s["session_id"], s.get("since")))
            env = clean_env()
            run_quiet(["code", vscode_root(s.get("cwd", ""))], env=env)
            url = "vscode://anthropic.claude-code/open?session=" + quote(s["session_id"])
            GLib.timeout_add(700, lambda: (run_quiet(["code", "--open-url", url], env=env), False)[1])
            self.emit()
        elif cmd == "seen" and s:
            self.seen.add((s["session_id"], s.get("since")))
            self.emit()
        elif cmd == "remove" and s:
            try:
                os.remove(os.path.join(STATE_DIR, s["session_id"] + ".json"))
            except OSError:
                pass
            self.sessions = [x for x in self.sessions if x is not s]
            self.emit()
        elif cmd == "set" and c.get("key") in FLAGS:
            self.conf[c["key"]] = bool(c.get("value"))
            self.save_conf()
            self.emit()
        elif cmd == "set" and c.get("key") in VALUES:
            self.conf[c["key"]] = VALUES[c["key"]](c.get("value"))
            self.save_conf()
            if c["key"] == "mode":
                self.emit()
        elif cmd == "project" and c.get("root"):
            set_project_shown(c["root"], bool(c.get("show")))
            self.reload(quiet=True)
        elif cmd == "refresh":
            self.reload()

    def save_conf(self):
        os.makedirs(os.path.dirname(CONF_PATH), exist_ok=True)
        current = {**DEFAULT_CONF, **load_json(CONF_PATH, {})}
        for k in (*FLAGS, *VALUES):
            current[k] = self.conf[k]
        tmp = CONF_PATH + ".tmp"
        with open(tmp, "w") as f:
            json.dump(current, f, indent=2)
        os.replace(tmp, CONF_PATH)

    # ---------- data ----------
    def on_dir_changed(self, *_):
        if not self._reload_id:
            self._reload_id = GLib.timeout_add(150, self._debounced_reload)

    def _debounced_reload(self):
        self._reload_id = 0
        self.reload()
        return False

    def tick(self):
        self.reload()
        return True

    def reload(self, quiet=False):
        self.conf = load_conf()  # hand edits to config.json apply on the next refresh
        everything = collect(self.conf)
        self.projects = project_list(everything, self.conf)
        sessions = visible(everything, self.conf)
        if quiet:  # a project was just switched on: its current states are not news
            self.prev = {s["session_id"]: s.get("state") for s in sessions}
        self.alert(sessions)
        self.sessions = sessions
        self.emit()

    def alert(self, sessions):
        current = {s["session_id"]: s for s in sessions}
        prev, self.prev = self.prev, {k: v.get("state") for k, v in current.items()}
        if prev is None:
            return
        loud = not self.conf["muted"]
        for sid, s in current.items():
            before, state = prev.get(sid), s.get("state")
            if before == state:
                continue
            name = display_name(s)
            if state == "needs_you":
                self.flash.append("needs_you")
                if loud and self.conf["notify_needs_you"]:
                    reason = s.get("reason") or ""
                    run_quiet(["notify-send", "-a", "Claude", "-i", "dialog-question",
                               f"Claude needs you: {name}", reason[:1].upper() + reason[1:]])
                if loud and self.conf["sound_needs_you"]:
                    run_quiet(["canberra-gtk-play", "-i", "message-new-instant"])
            elif state == "done" and before == "working":
                self.flash.append("done")
                if loud and self.conf["sound_done"]:
                    run_quiet(["canberra-gtk-play", "-i", "complete"])
            elif state == "error":
                self.flash.append("error")
                if loud:
                    run_quiet(["notify-send", "-a", "Claude", "-i", "dialog-error",
                               f"Claude stopped with an error: {name}", ""])

    # ---------- output ----------
    def shown_state(self, s):
        st = s.get("state", "idle")
        if st == "done" and (s["session_id"], s.get("since")) in self.seen:
            return "seen"
        return st

    def view(self, s, now):
        state = s.get("state", "idle")
        shown = self.shown_state(s)
        name = display_name(s)
        if state == "needs_you":
            reason = s.get("reason") or "waiting for you"
            bits = [reason[:1].upper() + reason[1:]]
        elif state == "error":
            bits = ["Stopped with an error"]
        elif state == "working":
            bits = ["Working"]
        elif state == "done":
            bits = ["Done" if shown == "seen" else "Finished, take a look"]
        else:
            bits = ["Open, idle"]
        if s.get("ticket") and s["ticket"] not in name:
            bits.append(s["ticket"])
        if s.get("folder") and s["folder"] not in (self.conf.get("quiet_folders") or []):
            bits.append(s["folder"])
        tokens = s.get("ctx")
        warn_at = self.conf.get("context_warn_tokens") or DEFAULT_CONF["context_warn_tokens"]
        tip = [f"since {fmt_time(s.get('since', now), self.conf)}"]
        if s.get("branch"):
            tip.append(s["branch"])
        return {
            "sid": s["session_id"], "state": state, "shown": shown, "name": name,
            "sub": "  ·  ".join(bits),
            "warn": f"{fmt_tokens(tokens)} hand off" if tokens and tokens >= warn_at else "",
            "time": ago(now - s.get("since", now)),
            "tok": fmt_tokens(tokens) if tokens and tokens < warn_at else "",
            "detail": "  ·  ".join(tip),
        }

    def emit(self):
        now = time.time()
        counts = {}
        for s in self.sessions:
            st = self.shown_state(s)
            counts[st] = counts.get(st, 0) + 1
        out = {"sessions": [self.view(s, now) for s in self.sessions], "counts": counts,
               "conf": {**{k: bool(self.conf[k]) for k in FLAGS}, **{k: VALUES[k](self.conf.get(k)) for k in VALUES}}, "projects": self.projects, "flash": self.flash}
        self.flash = []
        try:
            sys.stdout.write(json.dumps(out) + "\n")
            sys.stdout.flush()
        except (BrokenPipeError, OSError):
            self.loop.quit()


def main():
    os.makedirs(os.path.dirname(LOCK_PATH), exist_ok=True)
    lock = open(LOCK_PATH, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("Claude Status backend is already running.", file=sys.stderr)
        sys.exit(3)
    loop = GLib.MainLoop()
    Backend(loop)
    loop.run()


if __name__ == "__main__":
    main()
