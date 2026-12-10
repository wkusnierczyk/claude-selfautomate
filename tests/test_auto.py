import contextlib
import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from core import auto, cli, library, policy, predict
from core.library import Refused
from core.store import Store
from tests.test_predict import History


class SwitchTest(History):
    def test_it_is_off_until_turned_on_and_allows_one_repository(self):
        self.assertEqual(auto.switch(self.store), {"on": False, "repos": []})
        self.assertEqual(auto.turn_on(self.store, "/r"), {"on": True, "repos": ["/r"]})
        auto.turn_on(self.store, "/q")
        self.assertEqual(auto.forbid(self.store, "/r"), {"on": True, "repos": ["/q"]})
        self.assertEqual(auto.turn_off(self.store), {"on": False, "repos": ["/q"]})
        with self.assertRaises(Refused):
            auto.turn_on(self.store, "")

    def test_a_broken_value_is_off(self):
        for value in (None, True, [], {"on": True}, {"on": "yes", "repos": ["/r"]}, {"on": 1, "repos": []}, {"on": True, "repos": "/r"}):
            self.store.set_meta("auto", value)
            self.assertFalse(auto.switch(self.store)["on"], value)

    def test_the_state_forbids_what_it_is_not_told(self):
        auto.turn_on(self.store, "/r")
        self.assertTrue(auto.state(self.store, "/r", "default", "person").lets_run())
        for repo, mode, by in [("", "default", "person"), ("/q", "default", "person"), ("/r", "", "person"), ("/r", "bypassPermissions", "person"),
                               ("/r", "someNewMode", "person"), ("/r", None, "person"), ("/r", "default", ""), ("/r", "default", "auto"), ("/r", "default", None)]:
            self.assertFalse(auto.state(self.store, repo, mode, by).lets_run(), (repo, mode, by))


class Armed(History):
    """`deploy` is armed at once in /r, and has just been predicted there."""

    def setUp(self):
        super().setUp()
        self.addCleanup(setattr, policy, "HIGHEST", policy.HIGHEST)
        policy.HIGHEST = 4
        for k in range(10):
            self.predict("accepted", session="past")
        self.store.run("UPDATE commands SET risk='R0', level=4, opted_in=1 WHERE id=?", self.deploy)
        self.store.run("UPDATE turns SET trace_json=REPLACE(trace_json, 'R1', 'R0')")  # the class follows the runs
        auto.turn_on(self.store, "/r")
        self.id = self.predict()

    def predict(self, outcome="", shown_as="immediate", session="s", repo="/r", p=0.9, layer=1, shown=None):
        self.n += 1
        return self.store.run(
            "INSERT INTO predictions(ts, session, repo, turn_id, cmd_id, p, layer, shown_as, outcome, shown) VALUES(?,?,?,?,?,?,?,?,?,?)",
            self.n, session, repo, f"p{self.n}", self.deploy, p, layer, shown_as, outcome, time.time() if shown is None else shown).lastrowid

    def confirm(self, prediction=None, repo="/r", mode="default", by="person"):
        return auto.confirm(self.store, prediction or self.id, repo, mode, by, self.config)

    def refused(self, why, **kw):
        with self.assertRaisesRegex(Refused, why):
            self.confirm(**kw)


class ConfirmTest(Armed):
    def test_yes_once(self):
        self.assertEqual(self.confirm(), {"name": "deploy-site", "invocation": "/selfautomate-library:deploy-site"})
        self.refused("settled")

    def test_the_switch_thrown_after_the_prediction_stops_it(self):
        auto.turn_off(self.store)
        self.refused("may not run")

    def test_everything_is_looked_at_again(self):
        for why, kw in [("may not run", {"mode": "bypassPermissions"}), ("may not run", {"mode": ""}), ("may not run", {"by": "auto"}), ("out of date", {"repo": "/q"}),
                        ("settled", {"prediction": 999})]:
            self.refused(why, **kw)
        for change, why in [("opted_in=0", "may not run"), ("level=2", "may not run"), ("risk='R2'", "may not run"), ("risk='R1', level=4", "may not run"), ("level=3", "needs its countdown"),
                            ("status='retired'", "not in the library"), ("scope='project', repo='/q'", "not in the library")]:
            before = dict(self.store.one("SELECT * FROM commands WHERE id=?", self.deploy))
            self.store.run(f"UPDATE commands SET {change} WHERE id=?", self.deploy)
            self.refused(why)
            self.store.run("UPDATE commands SET opted_in=?, level=?, risk=?, status=?, scope=?, repo=? WHERE id=?",
                           *(before[k] for k in ("opted_in", "level", "risk", "status", "scope", "repo")), self.deploy)
        self.confirm()

    def test_a_file_changed_since_stops_it(self):
        path = Path(library.get(self.store, self.deploy)["path"])
        path.write_text(path.read_text() + "\nAnd push.\n")
        self.refused("may not run")

    def test_only_the_newest_fresh_unsettled_prediction(self):
        self.predict()
        self.refused("out of date")
        for shown in (time.time() - 3600, time.time() + 3600, 0):
            self.refused("out of date", prediction=self.predict(shown=shown))
        for shown_as in ("shadow", "suggest", "prefill", "tie"):
            self.refused("settled", prediction=self.predict(shown_as=shown_as))
        self.refused("settled", prediction=self.predict(outcome="ignored"))
        self.refused("may not run", prediction=self.predict(layer=2))
        self.refused("may not run", prediction=self.predict(p=0.3))

    def test_a_project_command_must_be_the_same_file_in_this_work_tree(self):
        with tempfile.TemporaryDirectory() as d:
            text = Path(library.get(self.store, self.deploy)["path"]).read_text()
            for tree, content in (("main", text), ("same", text), ("other", text + "\nAnd push.\n"), ("none", None)):
                if content is not None:
                    skill = Path(d, tree, ".claude/skills/deploy-site/SKILL.md")
                    skill.parent.mkdir(parents=True)
                    skill.write_text(content)
            self.store.run("UPDATE commands SET scope='project', repo='/r', path=? WHERE id=?", d + "/main/.claude/skills/deploy-site/SKILL.md", self.deploy)
            for tree in ("other", "none", ""):
                with self.assertRaisesRegex(Refused, "another file in this work tree"):
                    auto.confirm(self.store, self.id, "/r", "default", "person", self.config, os.path.join(d, tree) if tree else "")
            self.assertEqual(auto.confirm(self.store, self.id, "/r", "default", "person", self.config, d + "/same")["invocation"], "/deploy-site")

    def test_a_command_with_parameters_is_left_to_the_person(self):
        library.set_record(self.store, self.deploy, template={"text": "deploy {text}", "parts": [], "params": [{"name": "text"}]})
        self.refused("needs its parameters")


class EndToEndTest(Armed):
    def test_the_turn_verb_lets_an_armed_command_run_only_when_all_is_well(self):
        from core import snapshot
        config = {**self.config, "predictions": "show"}
        for n in range(12):
            self.turn("update the changelog", ["Edit"], session=f"h{n}")
            self.turn("deploy the site", ["wrangler deploy"], session=f"h{n}")
        self.store.run("UPDATE turns SET trace_json=REPLACE(trace_json, 'R1', 'R0')")

        def action(mode="default", by="person"):
            self.turn("update the changelog", [{"t": "Edit", "r": "R0"}], session=f"now{self.n}")
            [p], tie = snapshot._predict(self.store, config, f"now{self.n - 1}", "/r", mode, by)
            return p["action"], p["command"]

        self.assertEqual(action(), ("immediate", self.deploy))
        for kw in ({"mode": "bypassPermissions"}, {"mode": ""}, {"by": "auto"}, {"by": "other"}):
            self.assertEqual(action(**kw)[0], "prefill", kw)
        auto.turn_off(self.store)
        self.assertEqual(action()[0], "prefill")


class DemotionTest(Armed):
    """Each way of turning a run down ends auto mode for the command."""

    def standing(self):
        c = library.standing(self.store, library.get(self.store, self.deploy), "/r", self.config)
        return c["level"], c["opted_in"], c["record"]

    def outcome(self):
        return self.store.one("SELECT outcome FROM predictions WHERE id=?", self.id)[0]

    def demoted(self, why):
        self.assertEqual(self.standing(), (2, 0, (0, 0)))
        [notice] = library.take_notices(self.store)
        self.assertIn(why, notice)
        with self.assertRaisesRegex(Refused, "0 of 10"):
            library.arm(self.store, self.deploy, 3, "/r", self.config)

    def test_a_cancelled_countdown(self):
        self.assertTrue(predict.reject(self.store, self.id, "you cancelled it"))
        self.demoted("you cancelled it")
        self.refused("settled")
        self.assertFalse(predict.reject(self.store, self.id, "again"))
        self.assertEqual(library.take_notices(self.store), [])

    def session(self, corrected):
        """A turn, the run it led to, and what the person said next."""
        self.turn("look at the parser", ["Edit"], session="live")
        self.id = self.predict(session="live")
        self.store.run("UPDATE predictions SET turn_id=? WHERE id=?", f"t{self.n - 1}", self.id)
        self.confirm()
        self.turn(command="selfautomate-library:deploy-site", trace=[{"t": "gh run list", "r": "R0"}], session="live", corrected=corrected)

    def test_a_corrected_run(self):
        self.session(corrected=True)
        predict.after_turn(self.store, "live")
        self.assertEqual(self.outcome(), "rejected")
        self.demoted("you corrected what it did")

    def test_a_correction_that_comes_a_turn_later(self):
        self.session(corrected=False)
        predict.after_turn(self.store, "live")
        self.assertEqual((self.outcome(), self.standing()[:2]), ("ran", (4, 1)))
        self.store.run("UPDATE turns SET corrected=1 WHERE id=?", f"t{self.n}")
        predict.after_turn(self.store, "live")
        self.demoted("you corrected what it did")

    def test_a_run_that_stands_proves_nothing(self):
        before = self.standing()[2]
        shown = predict.stats(self.store, 0.5)["logged"]
        self.session(corrected=False)
        predict.after_turn(self.store, "live")
        self.assertEqual(self.standing()[2], before)
        s = predict.stats(self.store, 0.5)
        self.assertEqual((s["logged"], s["ran_by_itself"], s["rejected"]), (shown, 1, 0))
        self.assertIn("Runs by itself", predict.describe(s))

    def test_the_model_does_not_learn_from_its_own_runs(self):
        for n in range(8):
            self.turn("look at the parser", ["Edit"], session=f"a{n}")
            here = f"t{self.n}"
            self.store.run("UPDATE predictions SET ran=1, turn_id=? WHERE id=?", here, self.predict(outcome="ran", session=f"a{n}"))
            self.turn(command="selfautomate-library:deploy-site", session=f"a{n}")
        commands = [c["id"] for c in library.active(self.store)]
        found = predict.events(self.store, library.active(self.store))
        naive, honest = predict.fit(commands, found)[0], predict.fit(commands, found, predict.own_runs(self.store))[0]
        self.assertEqual(naive.turns - honest.turns, 8)
        self.assertLess(honest.sequence.probabilities("/r", "start", "k3")[self.deploy], naive.sequence.probabilities("/r", "start", "k3")[self.deploy])

    def test_a_suggestion_turned_down_costs_nothing(self):
        other = self.predict(shown_as="suggest")
        self.assertFalse(predict.reject(self.store, other, "x"))
        self.assertEqual(self.standing()[:2], (4, 1))


class CliTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        patch = mock.patch.dict(os.environ, {"SELFAUTOMATE_HOME": d.name})
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("CLAUDECODE", None)

    def run_cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(list(argv))
        return code, out.getvalue()

    def test_the_switch(self):
        self.assertIn("is off", self.run_cli("auto", "status")[1])
        self.assertIn("allowed in this repository", self.run_cli("auto", "on", "--repo", "/r")[1])
        self.assertIn("not allowed in this repository", self.run_cli("auto", "status", "--repo", "/q")[1])
        self.assertIn("is off", self.run_cli("auto", "off")[1])

    def test_from_a_sessions_own_tools_it_can_only_be_turned_off(self):
        with Store() as store:
            auto.turn_on(store, "/q")
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            code, out = self.run_cli("auto", "on", "--repo", "/r")
            self.assertEqual((code, "Only a person" in out), (1, True))
            answer = json.loads(self.run_cli("arm", "1", "3", "--repo", "/r")[1])
            self.assertIn("Only a person", answer["error"])
            self.assertIn("is off", self.run_cli("auto", "off")[1])

    def test_confirm_answers_as_the_mod_expects(self):
        self.assertFalse(json.loads(self.run_cli("confirm", "1")[1])["ok"])


if __name__ == "__main__":
    unittest.main()
