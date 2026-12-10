"""What a prediction may do. The part that matters most, so it is small, pure, and decides everything in one place.

Whatever is missing, unknown or out of range counts against running.
"""
from dataclasses import dataclass

L0, L1, L2, L3, L4 = range(5)
NONE, SUGGEST, PREFILL, COUNTDOWN, IMMEDIATE = "none", "suggest", "prefill", "countdown", "immediate"
ACTIONS = {L1: SUGGEST, L2: PREFILL, L3: COUNTDOWN, L4: IMMEDIATE}

CAP = {"R0": L4, "R1": L3, "R2": L2}   # the highest level each risk class allows
HIGHEST = L2                           # the highest level this release knows how to carry out


@dataclass(frozen=True)
class State:
    """The session as it is when the decision is made. Each default is the one that forbids."""
    idle: bool = False                  # the turn has ended and the prompt box is empty


def cap(risk):
    """The highest level a risk class allows; an unknown class allows nothing."""
    return CAP.get(risk, L0) if isinstance(risk, str) else L0


def decide(prediction, command, state, show_at):
    """One of the actions, for a prediction {"p", "layer"} of a command {"level", "risk", …}."""
    if not prediction or not command:
        return NONE
    p, level = prediction.get("p"), command.get("level")
    if type(p) not in (int, float) or not show_at <= p <= 1:  # `not a <= b` also turns away a NaN
        return NONE
    if type(level) is not int or not L0 <= level <= L4:
        return NONE
    level = min(level, cap(command.get("risk")), HIGHEST)
    if type(prediction.get("layer")) is not int or prediction["layer"] != 1:
        level = min(level, L1)  # a model's opinion can be steered by what it has read: it may suggest, no more
    if not state.idle:
        level = min(level, L1)  # nothing is put into a box somebody is typing in
    return ACTIONS.get(level, NONE)
