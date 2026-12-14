"""Claude Status never talks to the network: no telemetry, no update checks, no uploads.
This test fails if network code is ever added to the shipped files. get.sh (the optional
one-line installer) is the one exception: it only downloads the source with git."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHIPPED = ["core.py", "hook.py", "backend.py", "widget.py", "extension/extension.js",
           "install.sh", "uninstall.sh", "run-widget.sh", "tools/claude_hooks.py"]
FORBIDDEN = [
    r"\bimport\s+socket\b", r"\bfrom\s+socket\b", r"urllib\.request", r"\bhttp\.client\b", r"\brequests\b",
    r"\baiohttp\b", r"\burlopen\b", r"gi://Soup", r"\bSoup\b", r"\bfetch\(", r"XMLHttpRequest", r"WebSocket",
    r"\bcurl\b", r"\bwget\b", r"https?://(?!github\.com/jehanzaib084)",
]


class NoNetworkTest(unittest.TestCase):
    def test_shipped_files_have_no_network_code(self):
        problems = []
        for rel in SHIPPED:
            with open(os.path.join(ROOT, rel)) as f:
                for n, line in enumerate(f, 1):
                    for pat in FORBIDDEN:
                        if re.search(pat, line):
                            problems.append(f"{rel}:{n}: {line.strip()}")
        self.assertEqual(problems, [], "network code found:\n" + "\n".join(problems))


if __name__ == "__main__":
    unittest.main()
