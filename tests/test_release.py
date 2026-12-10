import importlib.util
import itertools
import json
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("release", ROOT / "tools" / "release.py")
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        (self.root / ".claude-plugin").mkdir()
        (self.root / ".claude-plugin" / "plugin.json").write_text(json.dumps({"version": "1.2.3"}))
        (self.root / "release-notes").mkdir()

    def notes(self, text):
        (self.root / "release-notes" / "1.2.3.md").write_text(text)

    def test_a_good_release(self):
        self.notes("# 1.2.3\n")
        self.assertEqual(release.problems("v1.2.3", self.root), [])

    def test_what_stops_one(self):
        self.assertIn("missing", release.problems("v1.2.3", self.root)[0])
        self.notes(" \n")
        self.assertIn("empty", release.problems("v1.2.3", self.root)[0])
        self.notes("x")
        self.assertIn("the tag says 1.2.4", release.problems("v1.2.4", self.root)[0])
        for tag in ("1.2.3", "v1.2", "v1.2.3-rc1", "v1.2.3\nv1.2.3"):
            self.assertIn("is not v", release.problems(tag, self.root)[0])

    def test_the_package(self):
        with tempfile.TemporaryDirectory() as d:
            with zipfile.ZipFile(release.pack(d)) as z:
                names = z.namelist()
        self.assertIn("selfautomate/.claude-plugin/plugin.json", names)
        self.assertIn("selfautomate/core/cli.py", names)
        self.assertEqual([n for n in names if "test" in n or n.startswith("selfautomate/tools")], [])


class GateTest(unittest.TestCase):
    def test_only_the_good_combinations_pass(self):
        results = ("success", "failure", "cancelled", "skipped", "")
        good = {("push", "success", "success", "success"), ("pull_request", "success", "success", "success"),
                ("pull_request", "success", "success", "skipped")}
        for case in itertools.product(("push", "pull_request"), results, results, results):
            code = subprocess.run([str(ROOT / "tools" / "ci-gate.sh"), *case]).returncode
            self.assertEqual(code == 0, case in good, case)


if __name__ == "__main__":
    unittest.main()
