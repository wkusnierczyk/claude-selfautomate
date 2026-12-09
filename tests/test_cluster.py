import json
import unittest

from core import cluster
from core.capture import Turn
from core.cluster import DAY, Miner, signature, stem, vector
from core.store import Store


class MinerTest(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        self.miner = Miner(self.store)
        self.n = 0

    def add(self, prompt, *trace, day=0, session=None, corrected=False, id=None, repo="/r"):
        self.n += 1
        return self.miner.add(Turn(
            id=id or f"t{self.n}", session=session or f"s{day}", ts=1.7e9 + day * DAY + self.n, kind="request",
            prompt=prompt, repo=repo, trace=[{"t": t} for t in trace], corrected=corrected))

    def status(self, cluster_id):
        return self.store.one("SELECT status FROM clusters WHERE id=?", cluster_id)["status"]

    def fill(self):
        """Unrelated turns, so that rarity means something."""
        for i, (text, act) in enumerate([
                ("deploy the site to staging", "wrangler deploy"), ("explain how the parser works", "git show"),
                ("rename the settings module", "Edit"), ("why is the login page slow", "curl"),
                ("add a dark theme to the menu", "Edit"), ("bump the android sdk", "gradle build")]):
            self.add(text, act, day=i)

    def test_rephrasings_with_the_same_actions_join(self):
        self.fill()
        a = self.add("update the changelog for 2.4.1", "git log", "Edit")
        for text in ["please update the changelog for 2.5.0", "Update CHANGELOG for v3", "can you update the changelog, for 2.6.0?"]:
            self.assertEqual(self.add(text, "git log", "Edit"), a, text)

    def test_the_same_wording_with_other_actions_stays_apart(self):
        self.fill()
        a = self.add("fix the tests", "pytest", "Edit", "git commit")
        b = self.add("fix the tests", "npm test", "Write", "git push")
        self.assertNotEqual(a, b)

    def test_the_same_actions_with_other_wording_stay_apart(self):
        self.fill()
        a = self.add("update the changelog", "git log", "Edit")
        b = self.add("translate the strings to polish", "git log", "Edit")
        self.assertNotEqual(a, b)

    def test_a_different_object_stays_apart(self):
        self.fill()
        a = self.add("update the changelog", "git log", "Edit")
        b = self.add("update the dependencies", "npm update", "Edit", "npm test")
        self.assertNotEqual(a, b)

    def test_filler_commands_and_attachments_are_not_clustered(self):
        self.assertIsNone(self.add("yes, go on", "Edit"))
        turn = Turn(id="c", session="s", ts=1, kind="command", prompt="1.2", command="release")
        self.assertIsNone(self.miner.add(turn))
        self.assertIsNone(self.miner.add(Turn(id="a", session="s", ts=1, kind="request", prompt="what is this", attachments=True)))

    def test_promotion(self):
        a = self.add("update the changelog", "git log", "Edit", day=0)
        self.add("update the changelog", "git log", "Edit", day=0)
        self.assertEqual(self.status(a), "open")
        self.add("update the changelog", "git log", "Edit", day=0)
        self.assertEqual(self.status(a), "open", "three times, but one session on one day")
        self.add("update the changelog", "git log", "Edit", day=1)
        self.assertEqual(self.status(a), "candidate")

    def test_no_promotion_when_spread_too_thin_or_trivial(self):
        for day in (0, 20, 40):
            a = self.add("update the changelog", "git log", "Edit", day=day)
        self.assertEqual(self.status(a), "open")
        for day in (0, 1, 2, 3):
            b = self.add("what is in the readme", "Read", "git status", day=day)
        self.assertEqual(self.status(b), "open")

    def test_corrected_repeats_rank_above_uncorrected_ones(self):
        for day in range(3):
            a = self.add("update the changelog", "git log", "Edit", day=day)
            b = self.add("publish the docs", "mkdocs build", "git push", day=day, corrected=True)
        ranked = [r["id"] for r in self.store.all("SELECT id FROM clusters ORDER BY value DESC")]
        self.assertEqual(ranked, [b, a])

    def test_a_turn_read_again_counts_once_and_may_move(self):
        self.fill()
        a = self.add("fix the tests", "pytest", "Edit", id="x")
        self.assertEqual(self.add("fix the tests", "pytest", "Edit", id="x"), a)
        self.assertEqual(self.store.one("SELECT support FROM clusters WHERE id=?", a)["support"], 1)
        other = self.add("fix the tests", "npm test", "Write", id="y")
        self.add("fix the tests", "pytest", "Edit", id="z")
        self.assertEqual(self.add("fix the tests", "npm test", "Write", id="z"), other)
        self.assertEqual(self.store.one("SELECT support FROM clusters WHERE id=?", a)["support"], 1)

    def test_a_late_correction_reaches_the_cluster(self):
        a = self.add("update the changelog", "Edit", id="x")
        before = self.store.one("SELECT value FROM clusters WHERE id=?", a)["value"]
        self.add("update the changelog", "Edit", id="x", corrected=True)
        self.assertEqual(self.store.one("SELECT value FROM clusters WHERE id=?", a)["value"], before * 2)

    def test_usual_actions_are_those_of_most_runs(self):
        for extra in ([], [], ["git push"]):
            a = self.add("update the changelog", "git log", "Edit", *extra)
        self.assertEqual(json.loads(self.store.one("SELECT trace_json FROM clusters WHERE id=?", a)["trace_json"]), ["git log", "Edit"])


class FeatureTest(unittest.TestCase):
    def test_stem(self):
        for group in (["update", "updates", "updated", "updating"], ["test", "tests"], ["fix", "fixes", "fixed"], ["move", "moves", "moving"], ["entry", "entries"]):
            stems = {stem(w) for w in group}
            self.assertLessEqual(len(stems), 2 if "entry" in group else 1, (group, stems))

    def test_signature_drops_the_trivial_and_repeats(self):
        self.assertEqual(signature([{"t": t} for t in ["Read", "Edit", "grep", "Edit", "git commit"]]), ["Edit", "git commit"])

    def test_cosine(self):
        v = vector("update the changelog")
        self.assertAlmostEqual(cluster.cosine(v, v), 1.0)
        self.assertEqual(cluster.cosine(v, {}), 0.0)


if __name__ == "__main__":
    unittest.main()
