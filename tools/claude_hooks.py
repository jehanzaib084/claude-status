#!/usr/bin/env python3
"""Add or remove the Claude Status hooks in Claude Code's settings.json.

  claude_hooks.py install /path/to/hook.py [--settings FILE]
  claude_hooks.py uninstall [--settings FILE]

Only entries whose command runs a hook.py from a "claude-status" folder are
touched; every other setting and hook is kept as it is. A backup is written next
to the file before any change. A settings file that is not valid JSON is never
overwritten.
"""
import argparse
import json
import os
import shlex
import shutil
import sys
import time

EVENTS = [
    ("SessionStart", None),
    ("SessionEnd", None),
    ("UserPromptSubmit", None),
    ("PreToolUse", "AskUserQuestion|ExitPlanMode"),
    ("PermissionRequest", "*"),
    ("PostToolUse", "*"),
    ("Notification", None),
    ("Stop", None),
    ("StopFailure", None),
]


def default_settings():
    return os.path.join(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"), "settings.json")


def is_ours(hook):
    cmd = hook.get("command", "") if isinstance(hook, dict) else ""
    return "claude-status" in cmd and "hook.py" in cmd


def strip_ours(settings):
    hooks = settings.get("hooks")
    if not isinstance(hooks, dict):
        return 0
    removed = 0
    for event in list(hooks):
        groups = hooks[event]
        if not isinstance(groups, list):
            continue
        kept_groups = []
        for g in groups:
            if not isinstance(g, dict) or not isinstance(g.get("hooks"), list):
                kept_groups.append(g)
                continue
            kept = [h for h in g["hooks"] if not is_ours(h)]
            removed += len(g["hooks"]) - len(kept)
            if kept:
                kept_groups.append({**g, "hooks": kept})
        if kept_groups:
            hooks[event] = kept_groups
        else:
            del hooks[event]
    if not hooks:
        del settings["hooks"]
    return removed


def add_ours(settings, hook_path):
    command = f"python3 -S {shlex.quote(hook_path)}"
    hooks = settings.setdefault("hooks", {})
    for event, matcher in EVENTS:
        group = {"hooks": [{"type": "command", "command": command, "timeout": 5, "async": True}]}
        if matcher:
            group = {"matcher": matcher, **group}
        hooks.setdefault(event, []).append(group)


def load(path):
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        text = f.read()
    if not text.strip():
        return {}
    data = json.loads(text)  # raises on bad JSON: we never overwrite a file we cannot read
    if not isinstance(data, dict):
        raise ValueError("settings.json is not a JSON object")
    return data


def save(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    if os.path.exists(path):
        backup = f"{path}.bak-claude-status-{time.strftime('%Y%m%d-%H%M%S')}"
        shutil.copy2(path, backup)
        print(f"  backup: {backup}")
    tmp = path + ".tmp-claude-status"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("action", choices=["install", "uninstall"])
    ap.add_argument("hook_path", nargs="?")
    ap.add_argument("--settings", default=default_settings())
    args = ap.parse_args(argv)
    if args.action == "install" and not args.hook_path:
        ap.error("install needs the path to hook.py")
    try:
        settings = load(args.settings)
    except (ValueError, OSError) as e:
        print(f"error: cannot read {args.settings}: {e}\nFix or move that file, then run again.", file=sys.stderr)
        return 1
    removed = strip_ours(settings)
    if args.action == "install":
        add_ours(settings, os.path.abspath(args.hook_path))
        save(args.settings, settings)
        print(f"  hooks: {len(EVENTS)} added to {args.settings}" + (f" (replaced {removed} old)" if removed else ""))
    elif removed:
        save(args.settings, settings)
        print(f"  hooks: {removed} removed from {args.settings}")
    else:
        print(f"  hooks: none found in {args.settings}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
