import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import claude_hooks  # noqa: E402

OTHER = {"type": "command", "command": "echo other"}


class ClaudeHooksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "settings.json")
        with open(self.path, "w") as f:
            json.dump({"model": "x", "hooks": {"Stop": [{"hooks": [OTHER]}]}}, f)

    def tearDown(self):
        self.tmp.cleanup()

    def read(self):
        with open(self.path) as f:
            return json.load(f)

    def ours(self, data):
        return [h for groups in data.get("hooks", {}).values() for g in groups for h in g["hooks"]
                if claude_hooks.is_ours(h)]

    def run_tool(self, *args):
        return claude_hooks.main([*args, "--settings", self.path])

    def test_install_is_idempotent_and_keeps_other_settings(self):
        hook = "/home/u/.local/share/claude-status/hook.py"
        self.assertEqual(self.run_tool("install", hook), 0)
        self.assertEqual(self.run_tool("install", hook), 0)
        data = self.read()
        self.assertEqual(len(self.ours(data)), len(claude_hooks.EVENTS))
        self.assertEqual(data["model"], "x")
        self.assertIn(OTHER, [h for g in data["hooks"]["Stop"] for h in g["hooks"]])
        backups = [n for n in os.listdir(self.tmp.name) if ".bak-claude-status-" in n]
        self.assertTrue(backups)

    def test_uninstall_removes_only_ours(self):
        self.run_tool("install", "/x/claude-status/hook.py")
        self.run_tool("uninstall")
        data = self.read()
        self.assertEqual(self.ours(data), [])
        self.assertEqual(data["hooks"], {"Stop": [{"hooks": [OTHER]}]})

    def test_old_install_path_is_replaced(self):
        self.run_tool("install", "/old/claude-status-widget/hook.py")
        self.run_tool("install", "/new/claude-status/hook.py")
        commands = {h["command"] for h in self.ours(self.read())}
        self.assertEqual(commands, {"python3 -S /new/claude-status/hook.py"})

    def test_bad_json_is_never_overwritten(self):
        with open(self.path, "w") as f:
            f.write("{ not json")
        self.assertEqual(self.run_tool("install", "/x/claude-status/hook.py"), 1)
        with open(self.path) as f:
            self.assertEqual(f.read(), "{ not json")

    def test_missing_file_is_created(self):
        os.remove(self.path)
        self.run_tool("install", "/x/claude-status/hook.py")
        self.assertEqual(len(self.ours(self.read())), len(claude_hooks.EVENTS))


if __name__ == "__main__":
    unittest.main()
