import os
import tempfile
import unittest
from unittest import mock

from core import config, library, predict
from core.capture import Turn
from core.cluster import DAY, Miner
from core.predict import NONE, OTHER, START, Sequence
from core.store import Store


class History(unittest.TestCase):
    """A store with two commands, `changelog` and `deploy`, and a way to add turns."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        patch = mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull})
        patch.start()
        self.addCleanup(patch.stop)
        self.config = {**config.DEFAULTS, "library_dir": os.path.join(d.name, "lib")}
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        self.n, self.now = 0, 1.7e9
        self.changelog = self.command("update the changelog", "Edit")
        self.deploy = self.command("deploy the site", "wrangler deploy")

    def turn(self, prompt="", trace=(), session="s", command="", repo="/r", later=60, **kw):
        self.n += 1
        self.now += later
        turn = Turn(id=f"t{self.n}", session=session, ts=self.now, kind="command" if command else "request", prompt=prompt, command=command,
                    repo=repo, trace=[t if isinstance(t, dict) else {"t": t, "r": "R1"} for t in trace], **kw)
        return turn, Miner(self.store).add(turn)

    def command(self, prompt, *trace):
        for day in range(3):
            cluster = self.turn(prompt, trace, session=f"{prompt}, day {day}", later=DAY)[1]
        return library.accept(self.store, cluster, config=self.config)["id"]


class SymbolTest(History):
    def symbol(self, *a, **kw):
        turn, _ = self.turn(*a, **kw)
        return next(e.symbol for e in predict.events(self.store, library.active(self.store)) if e.id == turn.id)

    def test_a_command_and_its_request_in_other_words_are_one(self):
        self.assertEqual(self.symbol(command="update-changelog"), self.changelog)
        self.assertEqual(self.symbol(command="selfautomate-library:update-changelog"), self.changelog)
        self.assertEqual(self.symbol("please update the changelog", ["Edit"]), self.changelog)

    def test_the_rest(self):
        self.assertEqual(self.symbol(command="clear"), OTHER)
        self.assertEqual(self.symbol("something nobody asked before", ["Edit"]), OTHER)
        self.symbol("rename the module", ["Write"])
        self.assertRegex(str(self.symbol("rename the module", ["Write"])), r"^k\d+$")

    def test_a_project_command_counts_in_its_repository_only(self):
        self.store.run("UPDATE commands SET scope='project', repo='/r' WHERE id=?", self.deploy)
        self.assertEqual(self.symbol(command="deploy-site"), self.deploy)
        self.assertEqual(self.symbol(command="deploy-site", repo="/other"), OTHER)

    def test_steps_stay_within_a_session(self):
        for session, prompt in (("a", "update the changelog"), ("b", "deploy the site"), ("a", "deploy the site")):
            self.turn(prompt, ["Edit"] if "log" in prompt else ["wrangler deploy"], session=session)
        found = {(e.session, e.symbol): (before, after and after.symbol) for e, before, after in predict.steps(predict.events(self.store, library.active(self.store)))}
        self.assertEqual(found["a", self.changelog], (START, self.deploy))
        self.assertEqual(found["b", self.deploy], (START, None))
        self.assertEqual(found["a", self.deploy], (self.changelog, None))


class SequenceTest(unittest.TestCase):
    def setUp(self):
        self.s = Sequence([1, 2])

    def test_it_sums_to_one(self):
        for _ in range(5):
            self.s.learn("/r", START, "k1", 1)
        for args in (("/r", START, "k1"), ("/other", 2, "k9"), ("/r", 1, 2)):
            p = self.s.probabilities(*args)
            self.assertAlmostEqual(sum(p.values()), 1)
            self.assertEqual(set(p), {NONE, 1, 2})
        self.assertEqual(Sequence([]).probabilities("/r", START, OTHER), {NONE: 1.0})

    def test_before_anything_was_seen_none_is_likely(self):
        self.assertGreater(self.s.probabilities("/r", START, OTHER)[NONE], 0.8)

    def test_it_learns_what_follows_what(self):
        for _ in range(8):
            self.s.learn("/r", START, "k1", 1)
            self.s.learn("/r", START, "k2", NONE)
        self.assertGreater(self.s.probabilities("/r", START, "k1")[1], 0.8)
        self.assertLess(self.s.probabilities("/r", START, "k2")[1], 0.3)

    def test_a_new_repository_falls_back_to_all_of_them(self):
        for _ in range(8):
            self.s.learn("/r", START, "k1", 1)
        self.assertGreater(self.s.probabilities("/new", START, "k1")[1], 0.5)

    def test_a_repository_of_its_own_mind_is_believed(self):
        for _ in range(8):
            self.s.learn("/r", START, "k1", 1)
            self.s.learn("/q", START, "k1", 2)
        self.assertGreater(self.s.probabilities("/q", START, "k1")[2], 0.8)


class PairsTest(History):
    def test_recurring_pairs(self):
        for n in range(4):
            self.turn("update the changelog", ["Edit"], session=f"p{n}")
            self.turn("deploy the site", ["wrangler deploy"], session=f"p{n}")
        [(first, second, times, share)] = predict.pairs(self.store)
        self.assertEqual((first, second, times), (self.changelog, self.deploy, 4))
        self.assertEqual(share, 1.0)

    def test_not_from_one_session_alone(self):
        for _ in range(4):
            self.turn("update the changelog", ["Edit"], session="one")
            self.turn("deploy the site", ["wrangler deploy"], session="one")
        self.assertEqual([p[:2] for p in predict.pairs(self.store)], [])


if __name__ == "__main__":
    unittest.main()
