import itertools
import unittest

from core import policy
from core.policy import IMMEDIATE, COUNTDOWN, NONE, PREFILL, SUGGEST, Rules, State, decide, is_armed, unearned

RULES = Rules(show_at=0.5, min_predictions=10, min_precision=0.9)
RANK = {NONE: 0, SUGGEST: 1, PREFILL: 2, COUNTDOWN: 3, IMMEDIATE: 4}


class PolicyTest(unittest.TestCase):
    def all(self):
        for p, layer, level, risk, idle in itertools.product(
                (0.0, 0.49, 0.5, 0.9, 1.0), (1, 2), range(5), ("R0", "R1", "R2"), (True, False)):
            yield p, layer, level, risk, idle, decide({"p": p, "layer": layer}, {"level": level, "risk": risk}, State(idle=idle), RULES)

    def test_no_combination_goes_above_what_is_allowed(self):
        for p, layer, level, risk, idle, action in self.all():
            with self.subTest(p=p, layer=layer, level=level, risk=risk, idle=idle):
                most = min(level, {"R0": 4, "R1": 3, "R2": 2}[risk], policy.HIGHEST)
                if p < 0.5:
                    most = 0
                if layer != 1 or not idle:
                    most = min(most, 1)
                self.assertEqual(RANK[action], most)

    def test_this_release_never_runs_anything(self):
        self.assertLessEqual({action for *_, action in self.all()}, {NONE, SUGGEST, PREFILL})

    def test_what_is_missing_or_odd_counts_against(self):
        good, command = {"p": 0.9, "layer": 1}, {"level": 2, "risk": "R0"}
        self.assertEqual(decide(good, command, State(idle=True), RULES), PREFILL)
        for bad in (None, {}):
            self.assertEqual(decide(bad, command, State(idle=True), RULES), NONE)
            self.assertEqual(decide(good, bad, State(idle=True), RULES), NONE)
        for odd in (None, "", "4", True, -1, 99, [], {}, float("nan")):
            with self.subTest(odd=odd):
                self.assertEqual(decide({**good, "p": odd}, command, State(idle=True), RULES), NONE)
                self.assertEqual(decide({**good, "layer": odd}, command, State(idle=True), RULES), SUGGEST)
                self.assertEqual(decide(good, {**command, "level": odd}, State(idle=True), RULES), NONE)
                self.assertEqual(decide(good, {**command, "risk": odd}, State(idle=True), RULES), NONE)

    def test_the_default_state_forbids(self):
        self.assertEqual(decide({"p": 0.9, "layer": 1}, {"level": 4, "risk": "R0"}, State(), RULES), SUGGEST)


class ArmedTest(unittest.TestCase):
    GOOD = {"risk": "R0", "level": 4, "opted_in": 1, "record": (10, 9)}

    def test_all_of_it_is_needed(self):
        self.assertTrue(is_armed(self.GOOD, RULES))
        self.assertTrue(is_armed({**self.GOOD, "risk": "R1", "level": 3}, RULES))
        for change in ({"opted_in": 0}, {"opted_in": None}, {"opted_in": "1"}, {"opted_in": 2}, {"level": 2}, {"level": None}, {"level": 5}, {"risk": "R2"}, {"risk": "R1"},
                       {"risk": None}, {"record": (9, 9)}, {"record": (10, 8)}, {"record": (0, 0)}, {"record": None}, {"record": (100, 89)}):
            self.assertFalse(is_armed({**self.GOOD, **change}, RULES), change)
        for missing in self.GOOD:
            self.assertFalse(is_armed({k: v for k, v in self.GOOD.items() if k != missing}, RULES), missing)

    def test_no_rule_stands_in_for_the_opt_in(self):
        lax = Rules(show_at=0.0, min_predictions=0, min_precision=0.0)
        self.assertFalse(is_armed({**self.GOOD, "opted_in": 0, "record": (0, 0)}, lax))

    def test_it_says_what_is_lacking(self):
        self.assertEqual(unearned({"risk": "R1", "record": (4, 3)}, RULES),
                         ["6 more predictions in this repository (4 of 10 so far)", "a precision of 0.9 (3 of 4 right so far)"])
        self.assertEqual(unearned({"risk": "R2", "risk_by": "git push", "record": (50, 50)}, RULES), ["it is R2, because of git push, and that class never runs by itself"])
        self.assertEqual(unearned(self.GOOD, RULES), [])


class RunTest(unittest.TestCase):
    """What runs by itself, with every condition of the state tried in every combination."""

    GOOD = {"idle": True, "auto_on": True, "repo_allowed": True, "permissions_bypassed": False, "auto_ran_this_turn": False, "turn_was_auto": False}

    def setUp(self):
        self.addCleanup(setattr, policy, "HIGHEST", policy.HIGHEST)
        policy.HIGHEST = 4

    def test_only_the_one_good_state_runs(self):
        ran = 0
        for values in itertools.product((True, False), repeat=len(self.GOOD)):
            state = dict(zip(self.GOOD, values))
            for risk, level, opted, record, layer in itertools.product(("R0", "R1", "R2"), range(5), (0, 1), ((10, 10), (9, 9)), (1, 2)):
                action = decide({"p": 0.9, "layer": layer}, {"risk": risk, "level": level, "opted_in": opted, "record": record}, State(**state), RULES)
                may = state == self.GOOD and opted and record == (10, 10) and layer == 1 and level == min(level, policy.cap(risk))
                if RANK[action] > 2:
                    ran += 1
                    self.assertTrue(may and level == RANK[action], (state, risk, level, opted, record, layer))
                elif level > 2 and may:
                    self.fail(f"held back for no reason: {risk} {level}")
        self.assertEqual(ran, 3, "R0 at 3 and 4, R1 at 3")

    def test_odd_values_in_the_state_forbid(self):
        for field in self.GOOD:
            for odd in (None, 1, 0, "yes", "", [1]):
                state = State(**{**self.GOOD, field: odd})
                action = decide({"p": 0.9, "layer": 1}, {"risk": "R0", "level": 4, "opted_in": 1, "record": (10, 10)}, state, RULES)
                self.assertLess(RANK[action], 3, (field, odd))


if __name__ == "__main__":
    unittest.main()
