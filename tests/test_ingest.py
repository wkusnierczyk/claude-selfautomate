import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from core import cli, config, ingest
from core.replay import replay
from core.store import Store
from tests.transcripts import Transcript

ROOT = Path(__file__).resolve().parent.parent
COLUMNS = "id, session, repo, kind, cmd, prompt, prompt_norm, slots_json, trace_json, files_json, prev_cmd, corrected"


class IngestTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = d.name
        self.path = os.path.join(d.name, "projects", "p", "s.jsonl")
        self.home = os.path.join(d.name, "home")
        patch = mock.patch.dict(os.environ, {"SELFAUTOMATE_HOME": self.home})
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("SELFAUTOMATE_DISABLED", None)

    def session(self):
        t = Transcript()
        t.command("release", "1.2")
        t.bash("git tag v1.2")
        t.prompt("update the changelog for 1.2.0")
        t.bash("git log")
        t.tool("Edit", file_path="/work/app/CHANGELOG.md")
        t.prompt("no, for 1.2.1")
        t.bash("git commit -m x")
        t.prompt("publish the docs")
        t.bash("mkdocs build")
        return t

    def rows(self, store):
        return [tuple(r) for r in store.all(f"SELECT {COLUMNS} FROM turns ORDER BY ts")]

    def test_record_by_record_gives_what_one_reading_gives(self):
        t = self.session()
        with Store(":memory:") as live, Store(":memory:") as once:
            records, t.records = t.records, []
            for record in records:
                t.records.append(record)
                t.write(self.path)
                ingest.ingest(live, self.path)
            ingest.ingest(once, self.path)
            self.assertEqual(self.rows(live), self.rows(once))
            self.assertEqual([r[-1] for r in self.rows(live)], [0, 1, 0, 0])
            support = "SELECT support, trace_json, value FROM clusters ORDER BY first_seen"
            self.assertEqual([tuple(r) for r in live.all(support)], [tuple(r) for r in once.all(support)])

    def test_it_resumes_rather_than_reads_again(self):
        self.session().write(self.path)
        with Store(":memory:") as store:
            self.assertEqual(len(ingest.ingest(store, self.path)), 4)
            self.assertEqual(len(ingest.ingest(store, self.path)), 1)

    def test_a_transcript_that_shrank_is_read_from_the_start(self):
        self.session().write(self.path)
        with Store(":memory:") as store:
            ingest.ingest(store, self.path)
            t = Transcript(session="s2")
            t.prompt("something new")
            t.write(self.path)
            self.assertEqual([x.prompt for x in ingest.ingest(store, self.path)], ["something new"])

    def test_the_same_clusters_as_the_replay(self):
        paths = []
        for day in (1, 2, 3):
            t = Transcript(session=f"s{day}", start=f"2026-11-0{day}T10:00:00+00:00")
            t.prompt(f"update the changelog for 1.{day}.0")
            t.bash("git log")
            t.bash("git commit -m x")
            paths.append(t.write(os.path.join(self.dir, "projects", "p", f"s{day}.jsonl")))
        with Store(":memory:") as store:
            for p in paths:
                ingest.ingest(store, p)
            self.assertEqual(store.one("SELECT COUNT(*) FROM clusters WHERE status='candidate'")[0], len(replay(paths)["candidates"]))

    def odd(self):
        """A session with a NUL and half an emoji in a prompt, a path and a command, and an ordinary turn after them."""
        t = self.session()
        t.prompt("look at \ud83d this \0 file")
        t.tool("Edit", file_path="/work/app/a\0b\ud83d.md")
        t.bash("cat \ud83d\0")
        t.prompt("rename the settings module")
        return t

    def test_odd_characters_stop_nothing(self):
        self.odd().write(self.path)
        with Store(":memory:") as store:
            self.assertEqual(len(ingest.ingest(store, self.path)), 6)
            self.assertEqual(store.one("SELECT COUNT(*) FROM turns")[0], 6)

    def test_one_bad_transcript_does_not_cost_the_backfill(self):
        self.session().write(self.path)
        bad = Path(self.dir, "projects", "p", "bad.jsonl")
        bad.write_text("x")
        real, out = ingest.ingest, io.StringIO()

        def failing(store, path, *a, **kw):
            if str(path).endswith("bad.jsonl"):
                raise RuntimeError("SECRET")
            return real(store, path, *a, **kw)

        with mock.patch.object(ingest, "ingest", failing), mock.patch.object(sys, "stdout", out):
            self.assertEqual(cli.main(["backfill", "--projects", os.path.join(self.dir, "projects")]), 0)
        self.assertIn("1 transcripts could not be read", out.getvalue())

    def test_an_ignored_folder_leaves_nothing(self):
        self.session().write(self.path)
        with Store(":memory:") as store:
            ingest.ingest(store, self.path, {**config.DEFAULTS, "ignore_repos": "/other, /work"})
            self.assertEqual(self.rows(store), [])

    def test_the_hook_returns_at_once_and_captures_in_the_background(self):
        self.session().write(self.path)
        done = subprocess.run([sys.executable, "-I", str(ROOT / "core/cli.py"), "capture", "--hook"], input=json.dumps({"transcript_path": self.path}),
                              text=True, capture_output=True, timeout=20)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))
        until, n = time.monotonic() + 15, 0
        while time.monotonic() < until and n < 4:
            time.sleep(0.05)
            if os.path.exists(os.path.join(self.home, "store.sqlite3")):
                with Store() as store:
                    n = store.one("SELECT COUNT(*) FROM turns")[0]
        self.assertEqual(n, 4)

    def test_a_failure_stays_out_of_the_session(self):
        with mock.patch.object(sys, "stdin", io.StringIO("not json")):
            self.assertEqual(cli.main(["capture", "--hook"]), 0)
        self.assertEqual(cli.main(["capture", "--transcript", "/nowhere/SECRET prompt.jsonl"]), 0)
        log = Path(self.home, "errors.log").read_text(encoding="utf-8")
        self.assertIn("FileNotFoundError at", log)
        self.assertNotIn("SECRET", log)

    def test_it_does_not_watch_its_own_sessions(self):
        self.session().write(self.path)
        with mock.patch.dict(os.environ, {"SELFAUTOMATE_DISABLED": "1"}):
            cli.main(["capture", "--transcript", self.path])
        self.assertFalse(os.path.exists(self.home))


class ConfigTest(unittest.TestCase):
    def test_the_manifest_and_the_core_agree(self):
        manifest = json.loads((ROOT / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
        self.assertEqual({k: f["default"] for k, f in manifest["userConfig"].items()}, config.DEFAULTS)

    def test_the_bounds_are_the_manifests_and_are_held(self):
        fields = json.loads((ROOT / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))["userConfig"]
        self.assertEqual({k: (f["min"], f["max"]) for k, f in fields.items() if f["type"] == "number"}, config.LIMITS)
        for value in (0, 1, 4, 1000, "-inf", "nan"):
            self.assertEqual(config.load({"SELFAUTOMATE_CONFIG": json.dumps({"min_predictions": value})})["min_predictions"], 10, value)
        self.assertEqual(config.load({"SELFAUTOMATE_CONFIG": '{"min_precision": 0.1}'})["min_precision"], 0.9)

    def test_where_values_come_from(self):
        env = {"CLAUDE_PLUGIN_OPTION_KEEP_DAYS": "30", "SELFAUTOMATE_CONFIG": '{"ignore_repos": "~/x", "unknown": 1}'}
        self.assertEqual(config.load(env), {**config.DEFAULTS, "keep_days": 30, "ignore_repos": "~/x"})

    def test_broken_values_fall_back(self):
        for value in ('{"keep_days": "x"}', '{"keep_days": -1}', '{"keep_days": true}', "[1]", "{", '{"ignore_repos": 3}'):
            self.assertEqual(config.load({"SELFAUTOMATE_CONFIG": value}), config.DEFAULTS, value)

    def test_ignored_folders(self):
        c = {**config.DEFAULTS, "ignore_repos": "/a/b, ~/c/"}
        self.assertTrue(config.is_ignored("/a/b", c))
        self.assertTrue(config.is_ignored(os.path.expanduser("~/c/d"), c))
        self.assertFalse(config.is_ignored("/a/bc", c))
        self.assertFalse(config.is_ignored("/a/b", config.DEFAULTS))


if __name__ == "__main__":
    unittest.main()
