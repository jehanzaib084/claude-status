import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOK = os.path.join(ROOT, "hook.py")


class HookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = os.path.join(self.tmp.name, "sessions")
        self.conf = os.path.join(self.tmp.name, "config.json")
        self.env = {**os.environ, "CLAUDE_STATUS_DIR": self.state, "CLAUDE_STATUS_CONFIG": self.conf}

    def tearDown(self):
        self.tmp.cleanup()

    def send(self, name, sid="s1", cwd="/work/app", **extra):
        ev = {"hook_event_name": name, "session_id": sid, "cwd": cwd, **extra}
        subprocess.run([sys.executable, "-S", HOOK], input=json.dumps(ev), text=True,
                       env=self.env, check=True, capture_output=True)

    def state_of(self, sid="s1"):
        path = os.path.join(self.state, sid + ".json")
        if not os.path.exists(path):
            return None
        with open(path) as f:
            return json.load(f)

    def test_lifecycle(self):
        self.send("SessionStart")
        self.assertEqual(self.state_of()["state"], "idle")
        self.send("UserPromptSubmit", prompt="Fix the login page button colour")
        s = self.state_of()
        self.assertEqual((s["state"], s["title"]), ("working", "Fix the login page button colour"))
        self.send("PreToolUse", tool_name="AskUserQuestion")
        self.assertEqual((self.state_of()["state"], self.state_of()["reason"]), ("needs_you", "has a question"))
        self.send("PermissionRequest", tool_name="Bash")
        self.assertEqual(self.state_of()["reason"], "permission: Bash")
        self.send("Stop")
        self.assertEqual(self.state_of()["state"], "done")
        self.send("StopFailure")
        self.assertEqual(self.state_of()["state"], "error")
        self.send("SessionEnd")
        self.assertIsNone(self.state_of())

    def test_system_prompts_do_not_become_titles(self):
        self.send("UserPromptSubmit", prompt="<system-reminder>internal</system-reminder>")
        self.assertNotIn("title", self.state_of())

    def test_ignore_paths(self):
        with open(self.conf, "w") as f:
            json.dump({"ignore_paths": ["/private/"]}, f)
        self.send("UserPromptSubmit", cwd="/home/me/private/repo", prompt="hello there friend")
        self.assertIsNone(self.state_of())
        self.send("UserPromptSubmit", cwd="/home/me/public/repo", prompt="hello there friend")
        self.assertEqual(self.state_of()["state"], "working")

    def test_bad_input_is_ignored(self):
        r = subprocess.run([sys.executable, "-S", HOOK], input="not json", text=True, env=self.env,
                           capture_output=True)
        self.assertEqual((r.returncode, r.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()
