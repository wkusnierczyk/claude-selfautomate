"""Which library command the person is about to need: layer 1, local, after every turn.

The choice is closed: one of the library's commands, or none. Everything here is computed again from the stored turns
each time, so there is no trained state to go stale or to be tampered with.
"""
import json
import math
import re
from collections import Counter, defaultdict, namedtuple

from core import library

NONE = 0                  # "none of them": no command has this id
START, OTHER = "start", "other"
HISTORY = 4000            # turns looked at, the most recent
SMOOTHING = 2.0           # how many observations the next shorter context is worth

# symbol: what the turn was, as the models see it: a command's id, "k<cluster>", or OTHER.
Event = namedtuple("Event", "id session repo ts symbol turn")


def command_of(turn, commands):
    """The id of the library command a turn ran or asked for in other words, or NONE."""
    for c in commands:
        if c["scope"] == library.PROJECT and c["repo"] != turn["repo"]:
            continue
        if turn["cmd"] and turn["cmd"] in (c["name"], f"{library.PLUGIN}:{c['name']}"):
            return c["id"]
        if not turn["cmd"] and turn["cluster_id"] is not None and turn["cluster_id"] == c["cluster_id"]:
            return c["id"]
    return NONE


def events(store, commands, limit=HISTORY):
    """The stored turns in order, each with its symbol. A request made once is OTHER: nothing can be learnt from it."""
    repeated = {r["id"] for r in store.all("SELECT id FROM clusters WHERE support>1")}
    rows = store.all("SELECT * FROM (SELECT rowid AS n, * FROM turns ORDER BY ts DESC, rowid DESC LIMIT ?) ORDER BY ts, n", limit)
    out = []
    for r in rows:
        symbol = command_of(r, commands) or (f"k{r['cluster_id']}" if r["cluster_id"] in repeated else OTHER)
        out.append(Event(r["id"], r["session"], r["repo"], r["ts"], symbol, r))
    return out


def steps(found):
    """(event, the symbol before it, the event after it or None) for each event, within its session."""
    last, out = {}, []
    for e in found:
        before = last.get(e.session)
        if before is not None:
            out[before][2] = e
        out.append([e, out[before][0].symbol if before is not None else START, None])
        last[e.session] = len(out) - 1
    return [tuple(s) for s in out]


class Sequence:
    """P(next | the last two symbols, repository), from the longest context seen, smoothed by the shorter ones."""

    def __init__(self, commands):
        self.outcomes = [NONE, *commands]
        self.counts = defaultdict(Counter)

    @staticmethod
    def contexts(repo, before, symbol):
        """From the shortest to the longest: everywhere first, then this repository."""
        return [("all",), ("all", symbol), ("repo", repo, symbol), ("repo", repo, before, symbol)]

    def learn(self, repo, before, symbol, outcome):
        for context in self.contexts(repo, before, symbol):
            self.counts[context][outcome] += 1

    def probabilities(self, repo, before, symbol):
        """{outcome: probability} over "none" and every command; the values sum to one."""
        # Before anything was seen, "none" is as likely as all commands together and more.
        p = {o: 0.9 if o == NONE else 0.1 / max(1, len(self.outcomes) - 1) for o in self.outcomes}
        if len(self.outcomes) == 1:
            p[NONE] = 1.0
        for context in self.contexts(repo, before, symbol):
            seen = self.counts.get(context)
            if seen:
                n = sum(seen.values())
                p = {o: (seen[o] + SMOOTHING * p[o]) / (n + SMOOTHING) for o in self.outcomes}
        return p


def pairs(store, least=3, share=0.6):
    """Recurring pairs: [(first, second, times, share of the first)], each a symbol. The raw material of a macro."""
    follows, firsts, sessions = Counter(), Counter(), defaultdict(set)
    for e, _, after in steps(events(store, library.active(store))):
        if e.symbol == OTHER or after is None:
            continue
        firsts[e.symbol] += 1
        if after.symbol not in (OTHER, e.symbol):
            follows[e.symbol, after.symbol] += 1
            sessions[e.symbol, after.symbol].add(e.session)
    return [(a, b, n, round(n / firsts[a], 2)) for (a, b), n in follows.most_common()
            if n >= least and n / firsts[a] >= share and len(sessions[a, b]) > 1]


_TEST_RUNNERS = re.compile(r"^(pytest|unittest|jest|vitest|tox|nox|.* (test|check|clippy|vet)(:.*)?)$")


def triggers(turn, session_began):
    """What the state a turn left behind says, as short phrases a person can read: they are also the reason shown."""
    out = [f"after {t}" for t in json.loads(turn["trace_sig"])[-8:]]
    if any(i.get("e") and _TEST_RUNNERS.match(i["t"]) for i in json.loads(turn["trace_json"])):
        out.append("after failing tests")
    if turn["branch"]:
        out.append("on a branch like " + re.sub(r"\d+", "N", re.split(r"(?<=\d)-", turn["branch"])[0]))
    kinds = {f.rsplit("/", 1)[-1] for f in json.loads(turn["files_json"])}
    out += [f"after writing {k}" for k in sorted(kinds)[:3]]
    minutes = (turn["ts"] - session_began) / 60
    out.append("early in a session" if minutes < 10 else "well into a session" if minutes < 120 else "late in a long session")
    return out


class Model:
    """The sequence and the triggers, combined in one multinomial logistic model over "none" and every command.

    Three weights are shared by all commands, because no single command is run often enough to learn its own. They are
    fitted in one pass in time order, each turn judged with what was known before it, so the model cannot learn from
    the answer it is asked for.
    """

    PRIOR = (0.0, 1.0, 0.5)   # a bias, the sequence's log odds, the triggers' evidence
    RATE, PULL = 0.08, 0.005

    def __init__(self, commands):
        self.commands = list(commands)
        self.sequence = Sequence(self.commands)
        self.weights = list(self.PRIOR)
        self.turns = 0
        self.with_trigger, self.with_outcome, self.with_both = Counter(), Counter(), Counter()

    def _evidence(self, trigger, outcome):
        """How much more often this trigger is there before this outcome than before any: a log ratio, bounded."""
        usual = (self.with_trigger[trigger] + 1) / (self.turns + 2)
        here = (self.with_both[trigger, outcome] + 2 * usual) / (self.with_outcome[outcome] + 2)
        return max(-2.0, min(2.0, math.log(here / usual)))

    def _features(self, repo, before, symbol, found):
        p = self.sequence.probabilities(repo, before, symbol)
        n = math.sqrt(len(found)) or 1
        against = sum(self._evidence(t, NONE) for t in found) / n
        return {c: (1.0, math.log(p[c] / p[NONE]), sum(self._evidence(t, c) for t in found) / n - against) for c in self.commands}

    def _probabilities(self, features):
        odds = {c: math.exp(max(-20.0, min(20.0, sum(w * x for w, x in zip(self.weights, f))))) for c, f in features.items()}
        total = 1 + sum(odds.values())
        return {NONE: 1 / total, **{c: o / total for c, o in odds.items()}}

    def learn(self, repo, before, symbol, found, outcome):
        features = self._features(repo, before, symbol, found)
        p = self._probabilities(features)
        for i in range(len(self.weights)):
            slope = sum(((c == outcome) - p[c]) * f[i] for c, f in features.items())
            self.weights[i] += self.RATE * slope - self.PULL * (self.weights[i] - self.PRIOR[i])
        self.sequence.learn(repo, before, symbol, outcome)
        self.turns += 1
        self.with_outcome[outcome] += 1
        for t in found:
            self.with_trigger[t] += 1
            self.with_both[t, outcome] += 1

    def rank(self, repo, before, symbol, found):
        """[(command, probability, reason)], the likeliest first."""
        p = self._probabilities(self._features(repo, before, symbol, found))
        out = []
        for c in self.commands:
            best = max(found, key=lambda t: self._evidence(t, c), default=None)
            reason = best if best is not None and self._evidence(best, c) > 0.2 else "from what you usually ask next"
            out.append((c, p[c], reason))
        return sorted(out, key=lambda x: (-x[1], x[0]))


def fit(commands, found):
    """(the model after every finished step, {session: (event, symbol before)} of each session's last turn)."""
    model, began, last = Model(commands), {}, {}
    known = set(commands)
    for e, before, after in steps(found):
        began.setdefault(e.session, e.ts)
        if after is None:
            last[e.session] = (e, before, began[e.session])
        else:
            model.learn(e.repo, before, e.symbol, triggers(e.turn, began[e.session]), after.symbol if after.symbol in known else NONE)
    return model, last


def calibration(pairs):
    """Platt scaling from (probability given, whether it came true): returns a function from raw to calibrated.

    With few outcomes it stays near the identity, which is the prior; with none it is the identity.
    """
    data = [(_logit(p), 1.0 if right else 0.0) for p, right in pairs]
    slope, shift, pull = 1.0, 0.0, 4.0
    for _ in range(25):
        g0, g1 = pull * (shift - 0.0), pull * (slope - 1.0)
        h00, h01, h11 = pull, 0.0, pull
        for x, y in data:
            p = _sigmoid(slope * x + shift)
            w = p * (1 - p)
            g0, g1 = g0 + p - y, g1 + (p - y) * x
            h00, h01, h11 = h00 + w, h01 + w * x, h11 + w * x * x
        det = h00 * h11 - h01 * h01
        step0, step1 = (h11 * g0 - h01 * g1) / det, (h00 * g1 - h01 * g0) / det
        shift, slope = shift - step0, slope - step1
        if abs(step0) + abs(step1) < 1e-6:
            break
    slope = max(0.0, slope)  # a likelier guess is never made less likely than another
    return lambda p: _sigmoid(slope * _logit(p) + shift)


def _logit(p):
    p = min(1 - 1e-6, max(1e-6, p))
    return math.log(p / (1 - p))


def _sigmoid(x):
    return 1 / (1 + math.exp(-max(-30.0, min(30.0, x))))
