import contextlib
import io
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core import cli, config, draft, library, snapshot
from core.capture import Turn
from core.cluster import DAY, Miner
from core.store import Store
from tests.transcripts import Transcript

ROOT = Path(__file__).resolve().parent.parent


class SnapshotTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = d.name
        self.config = {**config.DEFAULTS, "library_dir": os.path.join(d.name, "lib")}
        env = {"SELFAUTOMATE_HOME": os.path.join(d.name, "home"), "SELFAUTOMATE_CONFIG": json.dumps(self.config), "GIT_CONFIG_GLOBAL": os.devnull}
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)

    def fill(self, store, what="changelog", risk="R1", runs=3):
        for day in range(runs):
            found = Miner(store).add(Turn(id=f"{what}{day}", session=f"s{day}", ts=1.7e9 + day * DAY, kind="request", repo="/r",
                                          prompt=f"update the {what} for 2.{day}.0", files=["*.md"], trace=[{"t": "Edit", "r": risk}]))
        return found

    def run_cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(list(argv))
        return code, out.getvalue()

    def test_drafts_and_library(self):
        with Store() as store:
            first = self.fill(store)
            self.fill(store, "readme", runs=5)
            s = snapshot.snapshot(store, self.config)
            self.assertEqual([d["name"] for d in s["drafts"]], ["update-readme", "update-changelog"])
            d = s["drafts"][1]
            self.assertEqual((d["cluster"], d["params"], d["risk"], d["risk_by"], d["files"], d["why"]["runs"]), (first, ["version"], "R1", "Edit", ["*.md"], 3))
            library.accept(store, first, config=self.config)
            s = snapshot.snapshot(store, self.config)
            self.assertEqual([d["name"] for d in s["drafts"]], ["update-readme"])
            c = s["library"][0]
            self.assertEqual((c["name"], c["level"], c["cap"], c["armed"], c["params"], c["record"]), ("update-changelog", 1, 3, False, ["version"], [0, 0]))
            self.assertEqual(snapshot.status_line(s), "sa: 1 draft · 0 armed")

    def test_a_stored_level_above_the_cap_is_never_shown(self):
        with Store() as store:
            library.accept(store, self.fill(store, risk="R2"), config=self.config)
            store.run("UPDATE commands SET level=4, opted_in=1")
            s = snapshot.snapshot(store, self.config)
            self.assertEqual((s["library"][0]["level"], s["armed"]), (2, 0))
            store.run("UPDATE commands SET risk='R9'")
            self.assertEqual(snapshot.snapshot(store, self.config)["library"][0]["level"], 0)

    def test_one_draft_that_cannot_be_made_does_not_cost_the_others(self):
        with Store() as store:
            self.fill(store)
            for day in range(3):
                Miner(store).add(Turn(id=f"w{day}", session=f"s{day}", ts=1.7e9 + day * DAY, kind="request", repo="/r", prompt="`make lint` fails, fix it!",
                                      trace=[{"t": "Edit", "r": "R1"}]))
            self.assertEqual(len(snapshot.snapshot(store, self.config)["drafts"]), 2, "an exclamation mark and a backquote lines apart are harmless")
            real = draft.build
            with mock.patch.object(draft, "build", lambda found, words=None: real(found, words) if "changelog" in found["samples"][0] else (_ for _ in ()).throw(draft.Live("x"))):
                self.assertEqual([d["name"] for d in snapshot.snapshot(store, self.config)["drafts"]], ["update-changelog"])

    def test_a_kept_draft_is_shown_rather_than_a_new_one(self):
        with Store() as store:
            cluster = self.fill(store)
            draft.make(store, cluster, self.config, ask=lambda *_: {"title": "T", "description": "D", "steps": ["s"], "notes": []})
            d = snapshot.snapshot(store, self.config)["drafts"][0]
            self.assertEqual((d["title"], d["source"]), ("T", "model"))

    def test_after_a_turn(self):
        t = Transcript()
        t.prompt("update the changelog")
        t.bash("git log")
        path = t.write(os.path.join(self.dir, "p", "s.jsonl"))
        code, out = self.run_cli("turn", "--transcript", path)
        self.assertEqual((code, json.loads(out)["version"]), (0, snapshot.VERSION))
        with Store() as store:
            self.assertEqual(store.one("SELECT COUNT(*) FROM turns")[0], 1)
        self.assertEqual(json.loads(self.run_cli("turn", "--transcript", "/nowhere")[1])["drafts"], [])

    def habit(self, risk="R1"):
        """Transcripts in which a readme follows each changelog, and the last one ends after the changelog."""
        with Store() as store:
            for what in ("changelog", "readme"):
                library.accept(store, self.fill(store, what, risk), config=self.config)
        paths = []
        for n in range(8):
            t = Transcript(session=f"live{n}", start=f"2026-11-{n + 1:02}T10:00:00+00:00", cwd="/r")
            for what in ("changelog", "readme") if n < 7 else ("changelog",):
                t.prompt(f"update the {what} for 3.{n}.0")
                t.tool("Edit", file_path="/r/x.md")
            paths.append(t.write(os.path.join(self.dir, "p", f"{n}.jsonl")))
        return paths

    def test_in_shadow_mode_a_guess_is_logged_and_shown_nowhere(self):
        for path in self.habit():
            out = json.loads(self.run_cli("turn", "--transcript", path)[1])
            self.assertEqual(out["predicted"], [])
            self.assertEqual({k for k in out if "predict" in k or "guess" in k or k == "tie" and out[k]}, {"predicted"})
        with Store() as store:
            [(name, p, shown)] = [tuple(r) for r in store.all(
                "SELECT c.name, p, shown_as FROM predictions JOIN commands c ON c.id=cmd_id ORDER BY ts DESC LIMIT 1")]
        self.assertEqual((name, shown), ("update-readme", "shadow"))
        self.assertGreater(p, 0.5)
        self.assertNotIn("update-readme is next", self.run_cli("status")[1])

    def test_when_shown_a_guess_does_what_the_policy_says(self):
        show = {**self.config, "predictions": "show"}
        paths = self.habit()
        for level, action in ((0, None), (1, "suggest"), (2, "prefill"), (4, "prefill")):
            with Store() as store:
                store.run("UPDATE commands SET level=?, opted_in=1", level)
            with mock.patch.dict(os.environ, {"SELFAUTOMATE_CONFIG": json.dumps(show)}):
                for path in paths:
                    found = json.loads(self.run_cli("turn", "--transcript", path)[1])["predicted"]
            self.assertEqual([p["action"] for p in found], [action] if action else [], level)
            with Store() as store:
                shown = store.one("SELECT shown_as FROM predictions ORDER BY ts DESC LIMIT 1")[0]
            self.assertEqual(shown, action or "shadow")

    def test_status_is_text(self):
        self.assertIn("backfill", self.run_cli("status")[1])
        with Store() as store:
            self.fill(store)
        self.assertIn("update-changelog (draft", self.run_cli("status")[1])

    def test_the_mod_knows_this_version(self):
        self.assertEqual(int(re.search(r"SNAPSHOT = (\d+)", (ROOT / "hooks/core.ts").read_text(encoding="utf-8")).group(1)), snapshot.VERSION)


if __name__ == "__main__":
    unittest.main()
