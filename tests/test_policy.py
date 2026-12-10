import itertools
import unittest

from core import policy
from core.policy import IMMEDIATE, COUNTDOWN, NONE, PREFILL, SUGGEST, State, decide

RANK = {NONE: 0, SUGGEST: 1, PREFILL: 2, COUNTDOWN: 3, IMMEDIATE: 4}


class PolicyTest(unittest.TestCase):
    def all(self):
        for p, layer, level, risk, idle in itertools.product(
                (0.0, 0.49, 0.5, 0.9, 1.0), (1, 2), range(5), ("R0", "R1", "R2"), (True, False)):
            yield p, layer, level, risk, idle, decide({"p": p, "layer": layer}, {"level": level, "risk": risk}, State(idle=idle), 0.5)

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
        self.assertEqual(decide(good, command, State(idle=True), 0.5), PREFILL)
        for bad in (None, {}):
            self.assertEqual(decide(bad, command, State(idle=True), 0.5), NONE)
            self.assertEqual(decide(good, bad, State(idle=True), 0.5), NONE)
        for odd in (None, "", "4", True, -1, 99, [], {}, float("nan")):
            with self.subTest(odd=odd):
                self.assertEqual(decide({**good, "p": odd}, command, State(idle=True), 0.5), NONE)
                self.assertEqual(decide({**good, "layer": odd}, command, State(idle=True), 0.5), SUGGEST)
                self.assertEqual(decide(good, {**command, "level": odd}, State(idle=True), 0.5), NONE)
                self.assertEqual(decide(good, {**command, "risk": odd}, State(idle=True), 0.5), NONE)

    def test_the_default_state_forbids(self):
        self.assertEqual(decide({"p": 0.9, "layer": 1}, {"level": 4, "risk": "R0"}, State(), 0.5), SUGGEST)


if __name__ == "__main__":
    unittest.main()
