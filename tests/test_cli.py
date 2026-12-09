import contextlib
import io
import json
import unittest
from pathlib import Path

from core import cli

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
