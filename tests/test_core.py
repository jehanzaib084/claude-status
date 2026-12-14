import importlib
import json
import os
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


class CoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.state = os.path.join(t, "sessions")
        os.makedirs(self.state)
        os.environ.update({"CLAUDE_STATUS_DIR": self.state, "CLAUDE_STATUS_CONFIG": os.path.join(t, "config.json"),
                           "CLAUDE_CONFIG_DIR": os.path.join(t, "claude")})
        import core
        self.core = importlib.reload(core)  # paths are read at import time

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, sid, **fields):
        now = time.time()
        data = {"session_id": sid, "cwd": "/work/app", "state": "idle", "since": now, "updated": now, **fields}
        with open(os.path.join(self.state, sid + ".json"), "w") as f:
            json.dump(data, f)

    def test_order_most_urgent_first(self):
        self.write("a", state="done")
        self.write("b", state="needs_you")
        self.write("c", state="working")
        self.assertEqual([s["session_id"] for s in self.core.collect()], ["b", "c", "a"])

    def test_old_files_are_removed(self):
        self.write("old", updated=time.time() - 4 * 24 * 3600)
        self.assertEqual(self.core.collect(), [])
        self.assertFalse(os.path.exists(os.path.join(self.state, "old.json")))

    def test_hidden_projects_and_project_list(self):
        self.write("a", cwd="/work/one")
        self.write("b", cwd="/work/two")
        self.write("c", cwd="/other/one")
        self.core.set_project_shown("/work/two", False)
        conf = self.core.load_conf()
        everything = self.core.collect(conf)
        self.assertEqual({s["session_id"] for s in self.core.visible(everything, conf)}, {"a", "c"})
        names = {p["name"]: p["shown"] for p in self.core.project_list(everything, conf)}
        self.assertEqual(names, {"one (work)": True, "one (other)": True, "two": False})
        self.core.set_project_shown("/work/two", True)
        self.assertEqual(self.core.load_conf()["hidden_projects"], [])

    def test_worktree_maps_to_main_checkout(self):
        self.assertEqual(self.core.vscode_root("/repo/.claude/worktrees/feature-x"), "/repo")

    def test_ticket_pattern(self):
        conf = {"ticket_pattern": r"([A-Z]+-\d+)", "ticket_format": "{0}"}
        self.assertEqual(self.core.ticket_of(conf, "feat/ABC-123-login"), "ABC-123")
        self.assertEqual(self.core.ticket_of({"ticket_pattern": ""}, "feat/ABC-123"), "")
        self.assertEqual(self.core.ticket_of({"ticket_pattern": "(["}, "x"), "")  # bad regex is ignored

    def test_time_and_tokens(self):
        self.assertEqual(self.core.fmt_tokens(306_000), "306k")
        self.assertEqual(self.core.fmt_tokens(1_200_000), "1.2M")
        self.assertEqual(self.core.ago(30), "now")
        self.assertEqual(self.core.ago(3720), "1h 2m")
        self.assertRegex(self.core.fmt_time(0, {"time_format": "%H:%M"}), r"^\d\d:\d\d$")


if __name__ == "__main__":
    unittest.main()
