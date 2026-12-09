import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from core import cli
from core.replay import replay, transcripts
from tests.transcripts import Transcript

ROOT = Path(__file__).resolve().parent.parent
REQUESTS = [
    ("update the changelog for {}", ["git log", "git commit -m x"]), ("publish the docs", ["mkdocs build", "git push"]),
    ("list my open pull requests", ["gh pr list"]), ("regenerate the fixtures in tests/", ["make fixtures"]),
    ("bump the version to {}", ["npm version patch", "git tag x"]), ("run the benchmarks and compare", ["cargo bench"]),
]


class ReplayTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def history(self, requests=REQUESTS, secret=""):
        for day in range(1, 4):
            t = Transcript(session=f"s{day}", start=f"2026-11-0{day}T10:00:00+00:00")
            for text, commands in requests:
                t.prompt(text.format(f"1.{day}.0") + secret)
                for command in commands:
                    t.bash(command)
            t.write(os.path.join(self.dir.name, "p", f"s{day}.jsonl"))
        return transcripts(self.dir.name)

    def run_cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["replay", "--projects", self.dir.name, *argv])
        return code, out.getvalue()

    def test_the_gate_passes_on_enough_repeats(self):
        report = replay(self.history())
        self.assertTrue(report["passed"])
        self.assertEqual(len(report["candidates"]), len(REQUESTS))
        first = report["candidates"][0]
        self.assertEqual((first["runs"], first["sessions"], first["days"]), (3, 3, 3))

    def test_and_not_on_too_few(self):
        self.assertFalse(replay(self.history(REQUESTS[:2]))["passed"])

    def test_an_empty_history(self):
        code, out = self.run_cli()
        self.assertEqual(code, 0)
        self.assertIn("no go", out)

    def test_no_secret_reaches_the_report(self):
        token = "ghp_" + "a1B2" * 9
        self.history(secret=f" with {token}")
        for argv in ([], ["--json"]):
            _, out = self.run_cli(*argv)
            self.assertIn("<secret>", out)
            self.assertNotIn(token, out)

    def test_subagent_transcripts_are_left_out(self):
        self.history()
        t = Transcript(session="sub")
        t.prompt("x")
        t.write(os.path.join(self.dir.name, "p", "s1", "subagents", "a.jsonl"))
        self.assertEqual(len(transcripts(self.dir.name)), 3)

    def test_json(self):
        self.history()
        self.assertEqual(json.loads(self.run_cli("--json")[1])["requests"], 18)

    def test_as_a_program_from_anywhere_it_writes_nothing(self):
        self.history()
        home = os.path.join(self.dir.name, "home")
        done = subprocess.run([sys.executable, "-I", str(ROOT / "core" / "cli.py"), "replay", "--projects", self.dir.name],
                              cwd="/", env={"SELFAUTOMATE_HOME": home, "PYTHONDONTWRITEBYTECODE": "1"}, capture_output=True, text=True, check=True)
        self.assertIn(": go.", done.stdout)
        self.assertFalse(os.path.exists(home))


if __name__ == "__main__":
    unittest.main()
