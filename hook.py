#!/usr/bin/env python3
"""Claude Code hook: records each session's state in one small JSON file.

Runs async from the hooks in ~/.claude/settings.json (install.sh adds them).
Prints nothing, so it adds nothing to the chat context. Standard library only and
no import of core.py, so it starts fast. The panel watches the sessions folder.
"""
import json
import os
import sys
import time

HOME = os.path.expanduser("~")
STATE_DIR = os.environ.get("CLAUDE_STATUS_DIR") or os.path.join(
    os.environ.get("XDG_STATE_HOME") or f"{HOME}/.local/state", "claude-status", "sessions")
CONF_PATH = os.environ.get("CLAUDE_STATUS_CONFIG") or os.path.join(
    os.environ.get("XDG_CONFIG_HOME") or f"{HOME}/.config", "claude-status", "config.json")


def load(path):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return {}


def save(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def short(text, n=70):
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def main():
    try:
        ev = json.load(sys.stdin)
    except Exception:
        return
    sid = ev.get("session_id")
    name = ev.get("hook_event_name", "")
    if not sid:
        return
    cwd = ev.get("cwd") or ""
    ignore = load(CONF_PATH).get("ignore_paths") or []
    if any(p and p in cwd for p in ignore):
        return
    os.makedirs(STATE_DIR, exist_ok=True)
    path = os.path.join(STATE_DIR, sid + ".json")

    if name == "SessionEnd":
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        return

    now = time.time()
    s = load(path)
    old_state = s.get("state")
    old_reason = s.get("reason")
    new_state, reason = old_state, old_reason

    if name == "SessionStart":
        new_state = old_state or "idle"
        if old_state is None:
            reason = "ready"
    elif name == "UserPromptSubmit":
        new_state, reason = "working", "working"
        prompt = ev.get("prompt") or ""
        if not prompt.lstrip().startswith("<"):
            s["last_prompt"] = short(prompt)
            if not s.get("title") and len(prompt.strip()) >= 12:
                s["title"] = short(prompt)
    elif name == "PreToolUse":
        tool = ev.get("tool_name", "")
        if tool == "AskUserQuestion":
            new_state, reason = "needs_you", "has a question"
        elif tool == "ExitPlanMode":
            new_state, reason = "needs_you", "plan ready"
    elif name == "PermissionRequest":
        new_state, reason = "needs_you", "permission: " + (ev.get("tool_name") or "tool")
    elif name == "Notification":
        ntype = (ev.get("notification_type") or "").lower()
        msg = (ev.get("message") or "").lower()
        if "permission" in ntype or "permission" in msg or "elicitation" in ntype:
            new_state = "needs_you"
            if old_state != "needs_you":
                reason = "permission"
    elif name == "PostToolUse":
        if old_state != "working":
            new_state, reason = "working", "working"
    elif name == "Stop":
        new_state, reason = "done", "finished"
    elif name == "StopFailure":
        new_state, reason = "error", "stopped with an error"
    else:
        return

    changed = new_state != old_state or reason != old_reason
    if not changed and name == "PostToolUse" and now - s.get("updated", 0) < 60:
        return

    s["session_id"] = sid
    s["cwd"] = ev.get("cwd") or s.get("cwd", "")
    s["transcript"] = ev.get("transcript_path") or s.get("transcript", "")
    s.setdefault("started", now)
    if changed:
        s["since"] = now
    s.setdefault("since", now)
    s["state"] = new_state
    s["reason"] = reason
    s["updated"] = now
    save(path, s)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
