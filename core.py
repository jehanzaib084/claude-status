"""Shared data code for Claude Status.

Reads the state files that hook.py writes and Claude Code's own list of running
sessions, and builds the session list. No GUI here: widget.py (floating window)
and backend.py (feeds the GNOME Shell extension) both use it.
"""
import json
import os
import re
import subprocess
import time
from datetime import datetime

HOME = os.path.expanduser("~")
_STATE_HOME = os.environ.get("XDG_STATE_HOME") or f"{HOME}/.local/state"
_CONFIG_HOME = os.environ.get("XDG_CONFIG_HOME") or f"{HOME}/.config"
STATE_DIR = os.environ.get("CLAUDE_STATUS_DIR") or f"{_STATE_HOME}/claude-status/sessions"
CONF_PATH = os.environ.get("CLAUDE_STATUS_CONFIG") or f"{_CONFIG_HOME}/claude-status/config.json"
CLAUDE_DIR = os.environ.get("CLAUDE_CONFIG_DIR") or f"{HOME}/.claude"
HIDE_AFTER = 12 * 3600
DELETE_AFTER = 3 * 24 * 3600

ORDER = {"needs_you": 0, "error": 1, "working": 2, "done": 3, "idle": 4}
STATE_TEXT = {"needs_you": "Needs you", "error": "Error", "working": "Working", "done": "Done", "idle": "Ready"}

DEFAULT_CONF = {
    # alerts (the panel and the floating window change these from their menus)
    "muted": False, "glow": True, "notify_needs_you": True, "sound_needs_you": False, "sound_done": False,
    # GNOME panel: "panel" = taskbar button (default), "floating" = movable card
    "mode": "panel", "card_x": None, "card_y": None, "card_collapsed": False,
    # floating window (widget.py, for desktops without GNOME Shell)
    "x": None, "y": None, "collapsed": False,
    # what the list shows (edit by hand, see README)
    "hidden_projects": [],         # project folders switched off in the panel's Projects menu
    "ignore_paths": [],            # sessions whose folder contains one of these strings are never recorded
    "quiet_folders": [],           # project names not repeated on each row (e.g. your main repo)
    "time_format": "%H:%M",        # strftime format, e.g. "%-I:%M %p" for 12-hour time
    "context_warn_tokens": 300000,  # show "hand off" when a chat's context passes this
    "ticket_pattern": "",          # regex found in the branch or chat title, e.g. "([A-Z]+-[0-9]+)"
    "ticket_format": "{0}",        # how to show it; {0} is the first regex group
}


def load_conf():
    saved = load_json(CONF_PATH, {})
    return {**DEFAULT_CONF, **(saved if isinstance(saved, dict) else {})}


def load_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def ago(seconds):
    seconds = max(0, int(seconds))
    if seconds < 60:
        return "now"
    m = seconds // 60
    if m < 60:
        return f"{m}m"
    h, m = divmod(m, 60)
    return f"{h}h {m}m" if h < 24 else f"{h // 24}d"


def fmt_time(ts, conf):
    try:
        return datetime.fromtimestamp(ts).strftime(conf.get("time_format") or "%H:%M")
    except (ValueError, OSError):
        return datetime.fromtimestamp(ts).strftime("%H:%M")


def hidden_folder(cwd, conf):
    return any(p and p in (cwd or "") for p in conf.get("ignore_paths") or [])


def find_git(cwd):
    d = cwd
    while d and d != "/":
        g = os.path.join(d, ".git")
        if os.path.exists(g):
            return d, g
        d = os.path.dirname(d)
    return None, None


def git_branch(cwd):
    _, g = find_git(cwd)
    if not g:
        return ""
    try:
        if os.path.isfile(g):
            with open(g) as f:
                line = f.read().strip()
            if line.startswith("gitdir:"):
                gd = line.split(":", 1)[1].strip()
                g = gd if os.path.isabs(gd) else os.path.join(os.path.dirname(g), gd)
        with open(os.path.join(g, "HEAD")) as f:
            head = f.read().strip()
        if head.startswith("ref:"):
            return head.split("refs/heads/", 1)[-1]
        return head[:8]
    except Exception:
        return ""


def ticket_of(conf, *texts):
    pattern = conf.get("ticket_pattern")
    if not pattern:
        return ""
    try:
        rx = re.compile(pattern)
    except re.error:
        return ""
    for text in texts:
        m = rx.search(text or "")
        if m:
            groups = m.groups() or (m.group(0),)
            try:
                return (conf.get("ticket_format") or "{0}").format(*groups)
            except (IndexError, KeyError, ValueError):
                return m.group(0)
    return ""


def vscode_root(cwd):
    if "/.claude/worktrees/" in cwd:
        return cwd.split("/.claude/worktrees/")[0]
    root, _ = find_git(cwd)
    return root or cwd


REGISTRY_DIR = f"{CLAUDE_DIR}/sessions"


def proc_start(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            data = f.read()
        return data.rsplit(")", 1)[1].split()[19]
    except Exception:
        return None


def read_registry():
    """Claude Code's own list of running sessions. Returns (live by session id, every known id)."""
    live, known = {}, set()
    try:
        names = os.listdir(REGISTRY_DIR)
    except OSError:
        return live, known
    for name in names:
        if not name.endswith(".json"):
            continue
        r = load_json(os.path.join(REGISTRY_DIR, name), None)
        if not isinstance(r, dict) or not r.get("sessionId") or not r.get("pid"):
            continue
        sid = r["sessionId"]
        known.add(sid)
        if r.get("kind") not in (None, "interactive"):
            continue
        if str(r.get("procStart")) != str(proc_start(r["pid"])):
            continue
        status_at = (r.get("statusUpdatedAt") or r.get("updatedAt") or r.get("startedAt") or 0) / 1000
        old = live.get(sid)
        if old and old["started"] > (r.get("startedAt") or 0):
            continue
        live[sid] = {"cwd": r.get("cwd", ""), "status": r.get("status"), "status_at": status_at,
                     "name": r.get("name") if r.get("nameSource") not in (None, "derived") else "",
                     "started": r.get("startedAt") or 0}
    return live, known


def transcript_path(cwd, sid):
    return f"{CLAUDE_DIR}/projects/{re.sub(r'[^A-Za-z0-9]', '-', cwd)}/{sid}.jsonl"


class Transcript:
    """Reads only the bytes added since the last look: the tab title and the context size."""

    def __init__(self, path):
        self.path = path
        self.offset = 0
        self.title = ""
        self.custom = ""
        self.tokens = None

    def update(self):
        try:
            size = os.path.getsize(self.path)
        except OSError:
            return
        if size < self.offset:
            self.__init__(self.path)
        if size == self.offset:
            return
        try:
            with open(self.path, "rb") as f:
                f.seek(self.offset)
                data = f.read(size - self.offset)
        except OSError:
            return
        cut = data.rfind(b"\n")
        if cut < 0:
            return
        self.offset += cut + 1
        for raw in data[:cut].split(b"\n"):
            if b'"ai-title"' in raw or b'"custom-title"' in raw:
                try:
                    obj = json.loads(raw)
                except Exception:
                    continue
                if obj.get("type") == "custom-title" and obj.get("customTitle"):
                    self.custom = obj["customTitle"]
                elif obj.get("type") == "ai-title" and obj.get("aiTitle"):
                    self.title = obj["aiTitle"]
            elif b'"usage"' in raw and b'"assistant"' in raw and b'"isSidechain":true' not in raw:
                try:
                    obj = json.loads(raw)
                except Exception:
                    continue
                if obj.get("type") != "assistant":
                    continue
                u = (obj.get("message") or {}).get("usage") or {}
                total = (u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0)
                         + u.get("cache_read_input_tokens", 0))
                if total:
                    self.tokens = total


_transcripts = {}


def transcript_info(path):
    if not path:
        return "", None
    t = _transcripts.get(path)
    if t is None:
        t = _transcripts[path] = Transcript(path)
    t.update()
    return t.custom or t.title, t.tokens


def fmt_tokens(n):
    return f"{n / 1_000_000:.1f}M" if n >= 1_000_000 else f"{round(n / 1000)}k"


def run_quiet(argv, env=None):
    try:
        subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL, env=env, start_new_session=True)
    except Exception:
        pass


def clean_env():
    drop = ("GDK_BACKEND", "ELECTRON_RUN_AS_NODE")
    return {k: v for k, v in os.environ.items() if not k.startswith("VSCODE_") and k not in drop}


def collect(conf=None):
    """Merge the hook files with Claude Code's live registry. Returns sessions, most urgent first.
    Also removes state files of closed chats and files older than DELETE_AFTER."""
    conf = conf or load_conf()
    now = time.time()
    live, known = read_registry()
    hooks = {}
    try:
        names = os.listdir(STATE_DIR)
    except OSError:
        names = []
    for name in names:
        if not name.endswith(".json"):
            continue
        path = os.path.join(STATE_DIR, name)
        h = load_json(path, None)
        if not isinstance(h, dict) or not h.get("session_id"):
            continue
        sid = h["session_id"]
        closed = sid in known and sid not in live
        if closed or now - h.get("updated", 0) > DELETE_AFTER:
            try:
                os.remove(path)
            except OSError:
                pass
            continue
        hooks[sid] = h

    merged = {}
    for sid, r in live.items():
        h = hooks.pop(sid, None)
        if h:
            s = h
            busy = r["status"] == "busy"
            if busy and s.get("state") in ("done", "idle") and r["status_at"] > s.get("since", 0) + 1:
                s["state"], s["reason"], s["since"] = "working", "working", r["status_at"]
            elif not busy and s.get("state") == "working" and r["status_at"] > s.get("since", 0) + 1:
                s["state"], s["reason"], s["since"] = "done", "finished", r["status_at"]
        else:
            s = {"session_id": sid, "cwd": r["cwd"], "since": r["status_at"],
                 "state": "working" if r["status"] == "busy" else "idle",
                 "reason": "working" if r["status"] == "busy" else ""}
        s["cwd"] = s.get("cwd") or r["cwd"]
        s["reg_name"] = r["name"]
        merged[sid] = s
    for sid, h in hooks.items():
        if now - h.get("updated", 0) <= HIDE_AFTER:
            merged[sid] = h

    sessions = []
    for sid, s in merged.items():
        cwd = s.get("cwd", "")
        if hidden_folder(cwd, conf):
            continue
        tpath = s.get("transcript") or transcript_path(cwd, sid)
        tab_title, tokens = transcript_info(tpath)
        s["tab_title"] = tab_title
        s["ctx"] = tokens
        s["branch"] = git_branch(cwd)
        s["ticket"] = ticket_of(conf, s["branch"], tab_title, s.get("title"))
        s["root"] = vscode_root(cwd)
        s["folder"] = os.path.basename(s["root"].rstrip("/"))
        sessions.append(s)
    sessions.sort(key=lambda s: (ORDER.get(s.get("state"), 9),
                                 s.get("since", 0) if s.get("state") == "needs_you" else -s.get("since", 0)))
    return sessions


def display_name(s):
    return (s.get("reg_name") or s.get("tab_title") or s.get("title")
            or s.get("last_prompt") or "New chat")


def visible(sessions, conf):
    """Sessions of projects that are switched on (all of them unless some are hidden)."""
    hidden = set(conf.get("hidden_projects") or [])
    return [s for s in sessions if s.get("root") not in hidden]


def project_list(sessions, conf):
    """Every project with a session now, plus every hidden one, for the Projects menu.
    Names are the folder name; two projects with the same name also show their parent folder."""
    hidden = set(conf.get("hidden_projects") or [])
    counts = {}
    for s in sessions:
        counts[s.get("root", "")] = counts.get(s.get("root", ""), 0) + 1
    roots = sorted(set(counts) | hidden, key=lambda r: os.path.basename(r.rstrip("/")).lower())
    base = [os.path.basename(r.rstrip("/")) or r for r in roots]
    out = []
    for root, name in zip(roots, base):
        if base.count(name) > 1:
            name = f"{name} ({os.path.basename(os.path.dirname(root.rstrip('/')))})"
        out.append({"root": root, "name": name, "shown": root not in hidden, "count": counts.get(root, 0)})
    return out


def set_project_shown(root, shown):
    """Switch a project on or off in config.json (keeps every other key)."""
    conf = load_json(CONF_PATH, {})
    conf = conf if isinstance(conf, dict) else {}
    hidden = [r for r in conf.get("hidden_projects") or [] if r != root]
    if not shown:
        hidden.append(root)
    conf["hidden_projects"] = hidden
    os.makedirs(os.path.dirname(CONF_PATH), exist_ok=True)
    tmp = CONF_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(conf, f, indent=2)
    os.replace(tmp, CONF_PATH)
