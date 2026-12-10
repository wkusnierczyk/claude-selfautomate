"""What a prediction may do. The part that matters most, so it is small, pure, and decides everything in one place.

Whatever is missing, unknown or out of range counts against running.
"""
from dataclasses import dataclass

L0, L1, L2, L3, L4 = range(5)
NONE, SUGGEST, PREFILL, COUNTDOWN, IMMEDIATE = "none", "suggest", "prefill", "countdown", "immediate"
ACTIONS = {L1: SUGGEST, L2: PREFILL, L3: COUNTDOWN, L4: IMMEDIATE}

CAP = {"R0": L4, "R1": L3, "R2": L2}   # the highest level each risk class allows
HIGHEST = L4                           # the highest level this release knows how to carry out


@dataclass(frozen=True)
class Rules:
    """What auto mode asks of a command. The opt-in is not among them: it is no setting."""
    show_at: float
    min_predictions: int
    min_precision: float

    @classmethod
    def of(cls, config):
        return cls(config["show_at"], config["min_predictions"], config["min_precision"])


def unearned(command, rules):
    """What a command still lacks for auto mode, as sentences for the person; empty when it lacks nothing.

    `command`: {"risk", "record": (predictions, right), …}.
    """
    out = []
    if cap(command.get("risk")) < L3:
        by = f", because of {command['risk_by']}" if command.get("risk_by") else ""
        return [f"it is {command.get('risk')}{by}, and that class never runs by itself"]
    n, right = command.get("record") or (0, 0)
    if n < rules.min_predictions:
        out.append(f"{rules.min_predictions - n} more predictions in this repository ({n} of {rules.min_predictions} so far)")
    if n and not right >= rules.min_precision * n:
        out.append(f"a precision of {rules.min_precision:g} ({right} of {n} right so far)")
    return out


def is_armed(command, rules):
    """Whether the person has let this command run by itself, and it has earned that and still has it.

    A level above the class's cap is a state `arm` never writes, so it arms nothing rather than being cut down to size.
    """
    level = command.get("level")
    return (command.get("opted_in") in (1, True) and level in (L3, L4) and level <= cap(command.get("risk"))
            and not unearned(command, rules))


@dataclass(frozen=True)
class State:
    """The session as it is when the decision is made. Each default is the one that forbids."""
    idle: bool = False                  # the turn has ended and the prompt box is empty
    auto_on: bool = False               # the kill switch is not thrown
    repo_allowed: bool = False          # this repository is on the person's list
    permissions_bypassed: bool = True   # nothing would ask before the command acts
    auto_ran_this_turn: bool = True     # one run by itself is the most a turn gets
    turn_was_auto: bool = True          # no chains: what ran by itself does not start another

    def lets_run(self):
        return (self.idle is True and self.auto_on is True and self.repo_allowed is True and self.permissions_bypassed is False
                and self.auto_ran_this_turn is False and self.turn_was_auto is False)


def cap(risk):
    """The highest level a risk class allows; an unknown class allows nothing."""
    return CAP.get(risk, L0) if isinstance(risk, str) else L0


def decide(prediction, command, state, rules):
    """One of the actions, for a prediction {"p", "layer"} of a command {"level", "risk", …}."""
    if not prediction or not command:
        return NONE
    p, level = prediction.get("p"), command.get("level")
    if type(p) not in (int, float) or not rules.show_at <= p <= 1:  # `not a <= b` also turns away a NaN
        return NONE
    if type(level) is not int or not L0 <= level <= L4:
        return NONE
    level = min(level, cap(command.get("risk")), HIGHEST)
    if level >= L3 and not (state.lets_run() and is_armed(command, rules)):
        level = L2
    if type(prediction.get("layer")) is not int or prediction["layer"] != 1:
        level = min(level, L1)  # a model's opinion can be steered by what it has read: it may suggest, no more
    if not state.idle:
        level = min(level, L1)  # nothing is put into a box somebody is typing in
    return ACTIONS.get(level, NONE)
