import contextlib
import io
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core import cli, ingest

ROOT = Path(__file__).resolve().parent.parent


class CliTest(unittest.TestCase):
    def test_version_is_the_manifests(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as stop:
            cli.main(["--version"])
        self.assertEqual(stop.exception.code, 0)
        manifest = json.loads((ROOT / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(out.getvalue().strip(), manifest["version"])

    def test_no_verb_prints_help_and_fails(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main([]), 2)
        self.assertIn("usage", out.getvalue())


class FailureTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.home = Path(d.name)
        patch = mock.patch.dict(os.environ, {"SELFAUTOMATE_HOME": d.name})
        patch.start()
        self.addCleanup(patch.stop)

    def run_core(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_a_store_that_cannot_be_read_is_said_and_logged(self):
        (self.home / "store.sqlite3").write_text("SECRET prompt, and no database " * 200)
        for verb in (["snapshot"], ["turn", "--transcript", os.devnull], ["status"], ["accept", "1"]):
            with self.subTest(verb[0]):
                code, out, err = self.run_core(*verb)
                self.assertEqual((code, out), (1, ""))
                self.assertRegex(err.strip().splitlines()[-1], rf"^selfautomate {verb[0]} failed: the store in .* cannot be read \(DatabaseError\)")
        log = (self.home / "errors.log").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(log), 4)
        self.assertRegex(log[0], rf"^\S+ {re.escape(cli.version())} snapshot DatabaseError at store\.py:\d+$")
        self.assertNotIn("SECRET", "".join(log))

    def test_an_error_says_its_kind_and_never_its_text(self):
        with mock.patch.object(cli.snapshot, "_status", side_effect=ValueError("SECRET prompt")):
            code, out, err = self.run_core("status")
        self.assertEqual((code, out), (1, ""))
        self.assertRegex(err, r"^selfautomate status failed: ValueError\. errors\.log in ")
        self.assertNotIn("SECRET", err + (self.home / "errors.log").read_text(encoding="utf-8"))

    def test_the_log_keeps_its_newer_half(self):
        log = self.home / "errors.log"
        log.write_text("".join(f"line {n}\n" for n in range(30000)), encoding="utf-8")
        ingest.log_failure(ValueError("x"), "turn")
        lines = log.read_text(encoding="utf-8").splitlines()
        self.assertLess(log.stat().st_size, 110_000)
        self.assertEqual((lines[0][:5], lines[-2]), ("line ", "line 29999"))
        self.assertIn(" turn ValueError at ", lines[-1])


class LayoutTest(unittest.TestCase):
    def test_the_core_imports_only_the_standard_library(self):
        import ast
        import sys

        stdlib = getattr(sys, "stdlib_module_names", None)
        if stdlib is None:
            self.skipTest("needs Python 3.10 for the list of standard modules")
        for path in (ROOT / "core").glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    names = [node.module]
                for name in names:
                    top = name.split(".")[0]
                    self.assertTrue(top == "core" or top in stdlib, f"{path.name} imports {name}")


if __name__ == "__main__":
    unittest.main()
