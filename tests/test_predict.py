import json
import os
import random
import tempfile
import unittest
from unittest import mock

from core import config, library, predict
from core.capture import Turn
from core.cluster import DAY, Miner
from core.predict import NONE, OTHER, START, Event, Model, Sequence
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
        made = library.accept(self.store, cluster, config=self.config)["id"]
        library.set_record(self.store, made, accepted=0)  # these histories lie in the past
        return made


class SymbolTest(History):
    def symbol(self, *a, **kw):
        turn, _ = self.turn(*a, **kw)
        return next(e.symbol for e in predict.events(self.store, library.active(self.store)) if e.id == turn.id)

    def test_a_command_and_its_request_in_other_words_are_one(self):
        self.assertEqual(self.symbol(command="update-changelog"), OTHER, "a command of the same name from elsewhere")
        self.assertEqual(self.symbol(command="selfautomate-library:update-changelog"), self.changelog)
        self.assertEqual(self.symbol("please update the changelog", ["Edit"]), self.changelog)

    def test_that_claude_took_a_command_makes_no_habit(self):
        self.assertEqual(self.symbol("read the notes", ["Skill:selfautomate-library:update-changelog", "Edit"]), OTHER)
        self.assertEqual(self.symbol("and something else entirely", ["Skill:another:update-changelog", "Edit"]), OTHER)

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


def synthetic(n, seed, rule=0.8):
    """Sessions in which command 1 follows `git tag` four times in five, and otherwise hardly ever."""
    rng, out, ts = random.Random(seed), [], 0.0
    for session in range(n):
        ts += DAY
        due = False
        for k in range(6):
            ts += 60
            symbol = 1 if due else rng.choice(["k1", "k2", OTHER])
            tagged = rng.random() < 0.3
            trace = ["git tag"] if tagged else [rng.choice(["Edit", "git commit", "npm test"])]
            turn = {"trace_sig": json.dumps(trace), "trace_json": json.dumps([{"t": t} for t in trace]), "branch": "main",
                    "files_json": "[]", "ts": ts}
            out.append(Event(f"{session}.{k}", f"s{session}", "/r", ts, symbol, turn))
            due = rng.random() < (rule if tagged else 0.03)
    return out


class ModelTest(unittest.TestCase):
    def test_it_learns_a_rule_it_was_not_told(self):
        model, _ = predict.fit([1, 2], synthetic(80, 1))
        after_tag = model.rank("/r", "k1", "k2", ["after git tag", "on a branch like main", "early in a session"])
        otherwise = model.rank("/r", "k1", "k2", ["after Edit", "on a branch like main", "early in a session"])
        self.assertEqual((after_tag[0][0], after_tag[0][2]), (1, "after git tag"))
        self.assertGreater(after_tag[0][1], 0.6)
        self.assertLess(otherwise[0][1], 0.2)

    def test_it_is_calibrated_on_turns_it_has_not_seen(self):
        model, _ = predict.fit([1, 2], synthetic(150, 2))
        seen, started = [], {}
        for e, before, after in predict.steps(synthetic(300, 3)):
            started.setdefault(e.session, e.ts)
            if after is not None:
                top = model.rank(e.repo, before, e.symbol, predict.triggers(e.turn, started[e.session]))[0]
                seen.append((top[1], after.symbol == top[0]))
        error = 0.0
        for low in (0, 0.2, 0.4, 0.6, 0.8):
            part = [(p, y) for p, y in seen if low <= p < low + 0.2 or low == 0.8 and p == 1]
            if part:
                error += abs(sum(p for p, _ in part) - sum(y for _, y in part)) / len(seen)
        self.assertLess(error, 0.08)

    def test_the_probabilities_sum_to_one_however_odd_the_input(self):
        model, _ = predict.fit([1, 2, 3], synthetic(30, 4))
        for found in ([], ["never seen"], ["after git tag"] * 8):
            p = model._probabilities(model._features("/new", START, OTHER, found))
            self.assertAlmostEqual(sum(p.values()), 1)
            self.assertTrue(all(0 <= x <= 1 for x in p.values()))

    def test_with_no_history_it_expects_nothing(self):
        model, last = predict.fit([1], [])
        self.assertEqual(last, {})
        self.assertLess(model.rank("/r", START, OTHER, ["after git tag"])[0][1], 0.2)
        self.assertEqual(Model([]).rank("/r", START, OTHER, []), [])

    def test_the_last_turn_of_each_session_is_where_it_predicts_from(self):
        _, last = predict.fit([1], synthetic(3, 5))
        self.assertEqual({s: e.id for s, (e, _, _) in last.items()}, {"s0": "0.5", "s1": "1.5", "s2": "2.5"})


class CalibrationTest(unittest.TestCase):
    def test_with_nothing_to_go_on_it_is_never_sure(self):
        same = predict.calibration([])
        for p, expected in ((0.01, 0.01), (0.5, 0.5), (0.97, 0.5)):
            self.assertAlmostEqual(same(p), expected, places=5)

    def test_it_is_no_surer_than_its_successes_allow(self):
        self.assertAlmostEqual(predict.calibration([(0.9, True)] * 8)(0.999), 0.9)

    def test_overconfidence_is_taken_down(self):
        fixed = predict.calibration([(0.9, n % 2 == 0) for n in range(200)])
        self.assertAlmostEqual(fixed(0.9), 0.5, delta=0.05)

    def test_a_few_outcomes_move_it_a_little(self):
        fixed = predict.calibration([(0.9, True)] * 20 + [(0.9, False)])
        self.assertTrue(0.8 < fixed(0.9) < 0.96)

    def test_order_is_kept(self):
        worse = predict.calibration([(0.9, False), (0.1, True)] * 100)
        self.assertLessEqual(worse(0.2), worse(0.8))


class TriggerTest(unittest.TestCase):
    def test_what_is_noticed(self):
        turn = {"trace_sig": '["Edit", "npm test"]', "trace_json": '[{"t": "Edit"}, {"t": "npm test", "e": 1}]', "branch": "123-feature-x",
                "files_json": '["docs/*.md", "src/**/*.py"]', "ts": 1000.0}
        self.assertEqual(predict.triggers(turn, 900.0), ["after Edit", "after npm test", "after failing tests", "on a branch like N",
                                                         "after writing *.md", "after writing *.py", "early in a session"])
        self.assertIn("late in a long session", predict.triggers({**turn, "ts": 1e5}, 0.0))
        self.assertIn("on a branch like dev-N.N.N", predict.triggers({**turn, "branch": "dev-0.4.0"}, 0.0))


class LogTest(History):
    def predict(self, session="s"):
        return predict.after_turn(self.store, session)

    def outcomes(self):
        return [r["outcome"] for r in self.store.all("SELECT outcome FROM predictions ORDER BY ts")]

    def habit(self, times=12):
        """Every changelog is followed by a deploy."""
        for n in range(times):
            self.turn("update the changelog", ["Edit"], session=f"h{n}")
            self.turn("deploy the site", ["wrangler deploy"], session=f"h{n}")

    def test_a_habit_is_predicted_with_its_reason(self):
        self.habit()
        self.turn("update the changelog", ["Edit"])
        found = self.predict()
        self.assertEqual((found["command"], found["layer"]), (self.deploy, 1))
        self.assertTrue(0.6 < found["p"] < 0.95)
        self.assertTrue(found["reason"])

    def test_every_outcome(self):
        self.habit()
        for command, prompt, trace in (("selfautomate-library:deploy-site", "", []), ("", "please deploy the site", ["wrangler deploy"]), ("", "explain the parser", ["Read"]),
                                       ("", "deploy the site", ["another tool"])):
            self.turn("update the changelog", ["Edit"])
            self.predict()
            self.turn(prompt, trace, command=command)
            self.predict()
        self.assertEqual(self.outcomes()[::2], ["accepted", "typed", "ignored", "typed"])

    def test_claude_taking_the_command_proves_no_guess_right(self):
        self.habit()
        self.turn("update the changelog", ["Edit"])
        self.predict()
        self.turn("read NOTES.md and do what it says", ["Skill:selfautomate-library:deploy-site", "wrangler deploy"])
        self.predict()
        self.assertEqual(self.outcomes()[0], "ignored")

    def test_a_turn_is_predicted_from_once(self):
        self.habit()
        turn, _ = self.turn("update the changelog", ["Edit"])
        self.predict()
        turn.trace.append({"t": "git commit", "r": "R1"})
        Miner(self.store).add(turn)
        self.predict()
        self.assertEqual(self.store.one("SELECT COUNT(*) FROM predictions")[0], 1)
        self.turn(command="selfautomate-library:deploy-site")
        self.predict()
        self.assertEqual(self.outcomes(), ["accepted", ""])

    def test_with_no_commands_or_an_unknown_session_there_is_nothing(self):
        self.assertIsNone(self.predict("nowhere"))
        self.store.run("UPDATE commands SET status='removed'")
        self.turn("update the changelog", ["Edit"])
        self.assertIsNone(self.predict())

    def test_a_project_command_is_not_predicted_elsewhere(self):
        self.habit()
        self.store.run("UPDATE commands SET scope='project', repo='/r' WHERE id=?", self.deploy)
        self.turn("update the changelog", ["Edit"], repo="/other")
        self.assertNotEqual(self.predict()["command"], self.deploy)

    def test_measures_against_values_worked_out_by_hand(self):
        rows = [(0.9, True), (0.8, False), (0.6, True), (0.2, False), (0.1, True)]
        self.assertEqual(predict.measure(rows, 0.5), {"predictions": 5, "shown": 3, "right": 2, "precision": 0.667, "coverage": 0.6,
                                                      "brier": round((0.01 + 0.64 + 0.16 + 0.04 + 0.81) / 5, 4)})
        self.assertEqual(predict.measure([], 0.5)["precision"], None)

    def test_the_track_record_is_of_one_repository_and_of_what_would_show(self):
        for n, (repo, p, outcome, layer) in enumerate([("/r", 0.9, "accepted", 1), ("/r", 0.9, "ignored", 1), ("/r", 0.9, "typed", 1), ("/r", 0.9, "", 1),
                                                       ("/r", 0.3, "ignored", 1), ("/q", 0.9, "ignored", 1), ("/r", 0.9, "accepted", 2)]):
            self.store.run("INSERT INTO predictions(ts, session, repo, turn_id, cmd_id, p, layer, shown_as, outcome) VALUES(?,?,?,?,?,?,?,?,?)",
                           n, "s", repo, f"x{n}", self.deploy, p, layer, "shadow", outcome)
        self.assertEqual(predict.track_record(self.store, self.deploy, "/r", 0.5), (3, 2))

    def test_the_backtest_is_honest_about_a_history_with_no_pattern(self):
        rng = random.Random(7)
        for n in range(150):
            text, act = rng.choice([("update the changelog", "Edit"), ("deploy the site", "wrangler deploy")] + [(f"look into matter {n}", "Read")] * 12)
            self.turn(text, [act], session=f"r{n // 10}")
        s = predict.stats(self.store, 0.5)
        self.assertLess(s["backtest"]["shown"], 5)
        self.assertIn("would have made", predict.describe(s))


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
