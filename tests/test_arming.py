import json
import unittest
from pathlib import Path

from core import library, policy, predict, snapshot
from core.library import Refused
from tests.test_predict import History


class ArmingTest(History):
    def setUp(self):
        super().setUp()
        self.store.run("UPDATE commands SET risk='R1' WHERE id=?", self.changelog)
        self.store.run("UPDATE commands SET risk='R0', level=4 WHERE id=?", self.deploy)
        # This file is about the opt-in; what this version can carry out is another matter.
        self.highest, policy.HIGHEST = policy.HIGHEST, policy.L4
        self.addCleanup(setattr, policy, "HIGHEST", self.highest)

    def earn(self, command, n=10, right=10, repo="/r", ts=None, p=0.8):
        for k in range(n):
            self.n += 1
            self.store.run("INSERT INTO predictions(ts, session, repo, turn_id, cmd_id, p, layer, shown_as, outcome) VALUES(?,?,?,?,?,?,1,'suggest',?)",
                           ts or self.now + k, "s", repo, f"p{self.n}", command, p, "accepted" if k < right else "ignored")

    def arm(self, command, level=3, repo="/r"):
        return library.arm(self.store, command, level, repo, self.config)

    def armed(self, repo="/r"):
        return [c["name"] for c in snapshot.snapshot(self.store, self.config, repo)["library"] if c["armed"]]

    def test_it_takes_the_record_and_the_opt_in(self):
        with self.assertRaisesRegex(Refused, "lacks 10 more predictions"):
            self.arm(self.changelog)
        self.earn(self.changelog)
        self.assertEqual(self.armed(), [])
        c = self.arm(self.changelog)
        self.assertEqual((c["level"], c["opted_in"]), (3, 1))
        self.assertEqual(self.armed(), ["update-changelog"])
        self.assertEqual(snapshot.snapshot(self.store, self.config, "/r")["armed"], 1)

    def test_a_level_in_the_store_arms_nothing_by_itself(self):
        self.earn(self.deploy)
        self.assertEqual(self.armed(), [])
        self.assertIn(library.standing(self.store, library.get(self.store, self.deploy), "/r", self.config)["record"], [(10, 10)])

    def test_a_record_counts_where_it_was_earned(self):
        self.earn(self.changelog)
        with self.assertRaisesRegex(Refused, "0 of 10"):
            self.arm(self.changelog, repo="/other")
        self.arm(self.changelog)
        self.assertEqual(self.armed("/other"), [])

    def test_a_poor_record_disarms_again(self):
        self.earn(self.changelog)
        self.arm(self.changelog)
        self.earn(self.changelog, n=2, right=0)
        self.assertEqual(self.armed(), [])

    def test_guesses_too_unlikely_to_show_earn_nothing(self):
        self.earn(self.changelog, p=0.4)
        with self.assertRaises(Refused):
            self.arm(self.changelog)

    def test_the_cap_holds(self):
        self.earn(self.changelog)
        with self.assertRaisesRegex(Refused, "at most countdown"):
            self.arm(self.changelog, 4)
        self.store.run("UPDATE commands SET risk='R2' WHERE id=?", self.changelog)
        with self.assertRaisesRegex(Refused, "never runs by itself"):
            self.arm(self.changelog, 3)
        for level in (0, 1, 2, 5):
            with self.assertRaises(Refused):
                self.arm(self.deploy, level)

    def test_an_edit_disarms_and_starts_the_record_over(self):
        self.earn(self.changelog, ts=1.0)
        self.arm(self.changelog)
        path = Path(library.get(self.store, self.changelog)["path"])
        path.write_text(path.read_text() + "\nThen push.\n")
        with self.assertRaisesRegex(Refused, "because of an edit"):
            self.arm(self.changelog)
        self.assertEqual(self.armed(), [])
        self.store.run("UPDATE commands SET risk='R1' WHERE id=?", self.changelog)
        with self.assertRaisesRegex(Refused, "0 of 10"):
            self.arm(self.changelog)

    def test_this_release_still_refuses(self):
        policy.HIGHEST = self.highest
        self.earn(self.changelog)
        if self.highest < 3:
            with self.assertRaisesRegex(Refused, "goes up to prefill"):
                self.arm(self.changelog)


class RiskFollowsRunsTest(History):
    def risk(self):
        library.review_risk(self.store, predict.events(self.store, library.active(self.store)))
        c = library.get(self.store, self.changelog)
        return c["risk"], c["risk_by"], c["opted_in"]

    def run_it(self, *trace):
        self.turn(command="update-changelog", trace=[{"t": t, "r": r} for t, r in trace])

    def test_a_worse_run_raises_the_class_and_disarms(self):
        self.store.run("UPDATE commands SET opted_in=1, level=3 WHERE id=?", self.changelog)
        self.run_it(("Edit", "R1"))
        self.assertEqual(self.risk(), ("R1", "Edit", 1))
        self.run_it(("Edit", "R1"), ("git push", "R2"))
        self.assertEqual(self.risk(), ("R2", "git push", 0))
        self.run_it(("git log", "R0"))
        self.assertEqual(self.risk()[0], "R2", "a better run does not lower it")
        [notice] = library.take_notices(self.store)
        self.assertIn("update-changelog is now R2, because a run used git push", notice)
        self.assertEqual(library.take_notices(self.store), [])

    def test_after_an_edit_the_first_runs_say_what_it_is(self):
        path = Path(library.get(self.store, self.changelog)["path"])
        path.write_text(path.read_text() + "\nOnly look.\n")
        library.sync(self.store, self.config)
        library.set_record(self.store, self.changelog, edited=self.now + 1)
        for _ in range(2):
            self.run_it(("git log", "R0"))
            self.assertEqual(self.risk()[0], "R2")
        self.run_it(("git log", "R0"))
        self.assertEqual(self.risk()[:2], ("R0", ""))
        self.run_it(("Edit", "R1"))
        self.assertEqual(self.risk()[0], "R1")


class NoticeTest(History):
    def test_they_do_not_pile_up(self):
        for n in range(30):
            library.notify(self.store, str(n))
        self.assertEqual(library.take_notices(self.store), [str(n) for n in range(20, 30)])
        self.assertEqual(json.dumps(library.take_notices(self.store)), "[]")


if __name__ == "__main__":
    unittest.main()
