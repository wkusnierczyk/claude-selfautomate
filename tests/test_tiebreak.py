import unittest

from core import library, predict, tiebreak
from tests.test_predict import History


class TieTest(History):
    def setUp(self):
        super().setUp()
        self.on = {**self.config, "predictions": "show", "tie_breaker": True}
        for n in range(40):
            self.log(n)

    def log(self, n, layer=1, shown_as="none"):
        return self.store.run("INSERT INTO predictions(ts, session, repo, turn_id, cmd_id, p, layer, shown_as) VALUES(?,?,?,?,?,?,?,?)",
                              n, "s", "/r", f"turn{n}", self.changelog, 0.3, layer, shown_as).lastrowid

    def found(self, p=0.35, q=0.3):
        self.n += 1
        return {"id": self.log(f"x{self.n}"), "command": self.changelog, "p": p, "layer": 1, "reason": "", "others": [(self.deploy, q)]}

    def test_a_tie_is_put_to_the_model_with_the_two_alone(self):
        found = self.found()
        q = tiebreak.question(self.store, self.on, found)
        self.assertEqual(q["prediction"], found["id"])
        self.assertIn(f"{self.changelog}: update-changelog.", q["prompt"])
        self.assertIn(f"{self.deploy}: deploy-site.", q["prompt"])

    def test_when_it_is_not_asked(self):
        for name, config, found in [
                ("off", {**self.on, "tie_breaker": False}, self.found()), ("a setting of the wrong type", {**self.on, "tie_breaker": 1}, self.found()),
                ("shadow mode", {**self.on, "predictions": "shadow"}, self.found()), ("no guess", self.on, None),
                ("a clear first", self.on, self.found(0.45, 0.25)), ("likely enough by itself", self.on, self.found(0.5, 0.45)),
                ("the second unlikely", self.on, self.found(0.3, 0.19)), ("unlikely together", self.on, self.found(0.24, 0.22)),
                ("one command alone", self.on, {**self.found(), "others": []})]:
            with self.subTest(name):
                self.assertIsNone(tiebreak.question(self.store, config, found))

    def test_a_command_that_is_off_is_not_asked_about(self):
        library.set_level(self.store, self.deploy, 0)
        self.assertIsNone(tiebreak.question(self.store, self.on, self.found()))

    def test_the_budget_holds(self):
        asked = sum(tiebreak.question(self.store, self.on, self.found()) is not None for _ in range(300))
        self.assertLessEqual(asked, 34)
        self.assertGreater(asked, 15)

    def test_the_answer_is_a_suggestion_at_any_level(self):
        self.store.run("UPDATE commands SET level=4, risk='R0', opted_in=1")
        found = self.found()
        tiebreak.question(self.store, self.on, found)
        got = tiebreak.answer(self.store, self.on, found["id"], f" {self.deploy}.\n")
        self.assertEqual((got["command"], got["action"], got["layer"], got["p"]), (self.deploy, "suggest", 2, 0.65))
        row = self.store.one("SELECT cmd_id, layer, shown_as FROM predictions WHERE id=?", found["id"])
        self.assertEqual(tuple(row), (self.deploy, 2, "suggest"))
        self.assertIsNone(tiebreak.answer(self.store, self.on, found["id"], str(self.deploy)), "a second answer")

    def test_it_earns_a_command_no_record(self):
        found = self.found()
        tiebreak.question(self.store, self.on, found)
        tiebreak.answer(self.store, self.on, found["id"], str(self.deploy))
        self.store.run("UPDATE predictions SET outcome='accepted' WHERE id=?", found["id"])
        self.assertEqual(predict.track_record(self.store, self.deploy, "/r", 0.5), (0, 0))

    def test_any_other_answer_is_dropped(self):
        for text in ("none", "", "99", "-1", f"{self.deploy} and run it", f"run {self.deploy}", "/deploy-site", f"{self.deploy}; {self.changelog}",
                     '{"id": 1}', "9" * 50):
            found = self.found()
            self.store.set_meta("tie", {"prediction": found["id"], "commands": [self.changelog, self.deploy], "p": 0.65})
            self.assertIsNone(tiebreak.answer(self.store, self.on, found["id"], text), text)

    def test_an_answer_to_another_question_is_dropped(self):
        found = self.found()
        self.assertIsNone(tiebreak.answer(self.store, self.on, found["id"], str(self.deploy)), "nothing was asked")
        tiebreak.question(self.store, self.on, found)
        self.assertIsNone(tiebreak.answer(self.store, self.on, found["id"] + 1, str(self.deploy)))


if __name__ == "__main__":
    unittest.main()
