"""Which library command the person is about to need: layer 1, local, after every turn.

The choice is closed: one of the library's commands, or none. Everything here is computed again from the stored turns
each time, so there is no trained state to go stale or to be tampered with. What is logged is the outcome.
"""
import json
import math
import re
from collections import Counter, defaultdict, namedtuple

from core import config as settings
from core import library, match, policy
from core.store import Store

NONE = 0                  # "none of them": no command has this id
START, OTHER = "start", "other"
HISTORY = 4000            # turns looked at, the most recent
SMOOTHING = 2.0           # how many observations the next shorter context is worth

# symbol: what the turn was, as the models see it: a command's id, "k<cluster>", or OTHER.
Event = namedtuple("Event", "id session repo ts symbol turn")


def command_of(turn, commands):
    """The id of the library command a turn ran or asked for in other words, or NONE.

    That Claude took a command by itself does not count: what it reads could make it, and so make up a habit.
    """
    for c in commands:
        if c["scope"] == library.PROJECT and c["repo"] != turn["repo"]:
            continue
        if turn["cmd"] and turn["cmd"] == called(c):
            return c["id"]
        if not turn["cmd"] and turn["cluster_id"] is not None and turn["cluster_id"] == c["cluster_id"]:
            return c["id"]
    return NONE


def called(command):
    """The name a command is recorded under when it runs. A bare name from elsewhere is not the library's."""
    return command["name"] if command["scope"] == library.PROJECT else f"{library.PLUGIN}:{command['name']}"


def is_run_of(turn, command):
    """Whether the command itself ran in this turn: by name, or because Claude took it. A request in other words is not."""
    if command["scope"] == library.PROJECT and command["repo"] != turn["repo"]:
        return False
    return turn["cmd"] == called(command) or f'"Skill:{called(command)}"' in turn["trace_sig"]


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
        self.guesses, self.calibrated = [], lambda p: p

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


def fit(commands, found, not_habits=frozenset()):
    """(the model after every finished step, {session: (event, symbol before, session's start)} of each last turn).

    On the way each turn's best guess is kept with whether it came true. They calibrate the model: past turns are
    outcomes too, so its numbers are honest from the first day rather than after weeks of logging.
    `not_habits`: turns whose next one the plugin itself brought about, from which nothing is learnt.
    """
    model, began, last, guesses = Model(commands), {}, {}, []
    known = set(commands)
    for e, before, after in steps(found):
        began.setdefault(e.session, e.ts)
        if after is None:
            last[e.session] = (e, before, began[e.session])
            continue
        if e.id in not_habits:
            continue
        noticed, outcome = triggers(e.turn, began[e.session]), after.symbol if after.symbol in known else NONE
        if commands:
            top = model.rank(e.repo, before, e.symbol, noticed)[0]
            guesses.append((e, top[0], top[1], outcome))
        model.learn(e.repo, before, e.symbol, noticed, outcome)
    model.guesses = guesses
    model.calibrated = calibration([(p, c == outcome) for _, c, p, outcome in guesses[-1000:]])
    return model, last


def calibration(pairs):
    """Platt scaling from (probability given, whether it came true): returns a function from raw to calibrated.

    With few outcomes it stays near the identity, which is the prior. However sure the model is, the result is never
    surer than its successes so far allow: after k of them at most (k + 1) / (k + 2), the rule of succession.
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
    successes = sum(y for _, y in data)
    most = (successes + 1) / (successes + 2)
    return lambda p: min(most, _sigmoid(slope * _logit(p) + shift))


def _logit(p):
    p = min(1 - 1e-6, max(1e-6, p))
    return math.log(p / (1 - p))


def _sigmoid(x):
    return 1 / (1 + math.exp(-max(-30.0, min(30.0, x))))


# How a prediction came out. The first two were right: in the second the person typed the request in other words, so
# what failed was the showing, not the model.
ACCEPTED, TYPED, IGNORED = "accepted", "typed", "ignored"
RIGHT = (ACCEPTED, TYPED)
# Of one that ran by itself: whether the person let the result stand. Neither counts for or against the model, which
# would otherwise prove itself right by acting.
RAN, REJECTED = "ran", "rejected"


def resolve(store, commands, found):
    """Gives every open prediction whose session went on its outcome."""
    waiting = {r["turn_id"]: r for r in store.all("SELECT id, turn_id, cmd_id FROM predictions WHERE outcome='' AND ran=0")}
    if not waiting:
        return
    for e, _, after in steps(found):
        row = waiting.get(e.id)
        if row is None or after is None:
            continue
        outcome = IGNORED
        if after.symbol == row["cmd_id"]:
            outcome = ACCEPTED if after.turn["cmd"] else TYPED
        elif not after.turn["cmd"]:
            # The cluster decides by wording and actions; the command's own template may know the request all the same.
            same = match.find(store, after.turn["prompt"], after.repo)
            if same and same["id"] == row["cmd_id"]:
                outcome = TYPED
        store.run("UPDATE predictions SET outcome=? WHERE id=?", outcome, row["id"])


def judge_runs(store, found):
    """Demotes a command whose run by itself the person interrupted or corrected in the next turn."""
    waiting = {r["turn_id"]: r for r in store.all("SELECT id, turn_id, cmd_id, outcome FROM predictions WHERE ran>0 AND outcome IN ('',?)", RAN)}
    for e, _, after in steps(found) if waiting else ():
        row = waiting.get(e.id)
        if row is None or after is None:
            continue
        if after.symbol == row["cmd_id"] and after.turn["corrected"]:
            reject(store, row["id"], "you corrected what it did")
        elif not row["outcome"]:
            store.run("UPDATE predictions SET outcome=? WHERE id=?", RAN, row["id"])


def reject(store, prediction, why):
    """The person turned down a run, before it began or after. One is enough to demote the command."""
    with store.write():
        row = store.one("SELECT * FROM predictions WHERE id=?", prediction)
        if not row or row["outcome"] not in ("", RAN) or row["shown_as"] not in (policy.COUNTDOWN, policy.IMMEDIATE):
            return False
        store.run("UPDATE predictions SET outcome=? WHERE id=?", REJECTED, prediction)
        library.demote(store, row["cmd_id"], why)
    return True


def own_runs(store):
    """The turns after which a command ran by itself: what came next there was the plugin's doing, not a habit."""
    return {r["turn_id"] for r in store.all("SELECT turn_id FROM predictions WHERE ran>0")}


def after_turn(store, session, shown_as="shadow"):
    """Resolves what can be, predicts from the session's last turn, and logs it. Returns the prediction or None."""
    commands = library.active(store)
    if not commands:
        return None
    found = events(store, commands)
    with store.write():
        resolve(store, commands, found)
        judge_runs(store, found)
    library.review_risk(store, found)
    model, last = fit([c["id"] for c in commands], found, own_runs(store))  # the slow part, with the store free for other sessions
    if session not in last:
        return None
    e, before, began = last[session]
    here = {c["id"] for c in commands if c["scope"] != library.PROJECT or c["repo"] == e.repo}
    ranked = [(c, model.calibrated(p), why) for c, p, why in model.rank(e.repo, before, e.symbol, triggers(e.turn, began)) if c in here]
    if not ranked:
        return None
    command, p, why = ranked[0]
    with store.write():
        # A turn read again while it was still going is predicted from again; one already resolved is left as it is.
        store.run("DELETE FROM predictions WHERE turn_id=? AND outcome=''", e.id)
        if store.one("SELECT 1 FROM predictions WHERE turn_id=?", e.id):
            return None
        row = store.run("INSERT INTO predictions(ts, session, repo, turn_id, cmd_id, p, layer, shown_as, reason) VALUES(?,?,?,?,?,?,1,?,?)",
                        e.ts, session, e.repo, e.id, command, p, shown_as, why)
    return {"id": row.lastrowid, "command": command, "p": round(p, 3), "reason": why, "layer": 1, "turn": e.id,
            "others": [(c, round(q, 3)) for c, q, _ in ranked[1:4]]}


def track_record(store, command_id, repo, show_at, since=0.0):
    """(predictions that were likely enough to show, how many came true) of a command in one repository.

    `since`: an edit or a demotion starts the record over.
    """
    row = store.one("SELECT COUNT(*) AS n, COALESCE(SUM(outcome IN (?,?)),0) AS k FROM predictions "
                    "WHERE cmd_id=? AND repo=? AND layer=1 AND outcome<>'' AND ran=0 AND outcome<>'rejected' AND p>=? AND ts>=?", *RIGHT, command_id, repo, show_at, since)
    return row["n"], row["k"]


def measure(rows, show_at):
    """Precision of what would be shown, how often anything would be, and the Brier score of every guess.

    `rows`: (probability, came true).
    """
    shown = [right for p, right in rows if p >= show_at]
    return {"predictions": len(rows), "shown": len(shown), "right": sum(shown),
            "precision": round(sum(shown) / len(shown), 3) if shown else None,
            "coverage": round(len(shown) / len(rows), 3) if rows else None,
            "brier": round(sum((p - right) ** 2 for p, right in rows) / len(rows), 4) if rows else None}


def backtest(store, commands):
    """[(event, command, probability, outcome)]: what layer 1 would have said after each past turn.

    Each guess is calibrated with the guesses before it only, so this is what a person would have seen at the time.
    """
    model, _ = fit([c["id"] for c in commands], events(store, commands), own_runs(store))
    out, fixed = [], calibration([])
    for n, (e, c, p, outcome) in enumerate(model.guesses):
        if n % 100 == 0:
            fixed = calibration([(q, d == o) for _, d, q, o in model.guesses[max(0, n - 1000):n]])
        out.append((e, c, fixed(p), outcome))
    return out


def stats(store, show_at):
    commands = library.active(store)
    names = {c["id"]: c["name"] for c in commands}
    logged = store.all("SELECT * FROM predictions WHERE outcome<>'' AND layer=1 AND ran=0 AND outcome<>'rejected' ORDER BY ts")
    by = defaultdict(list)
    for r in logged:
        by[r["cmd_id"], r["repo"]].append((r["p"], r["outcome"] in RIGHT))
    past = backtest(store, commands) if commands else []
    own = {r["outcome"]: r["n"] for r in store.all("SELECT outcome, COUNT(*) AS n FROM predictions WHERE ran>0 OR outcome='rejected' GROUP BY outcome")}
    return {
        "ran_by_itself": sum(own.values()), "rejected": own.get(REJECTED, 0),
        "show_at": show_at, "logged": measure([(r["p"], r["outcome"] in RIGHT) for r in logged], show_at),
        "missed_by_showing": sum(r["outcome"] == TYPED and r["p"] >= show_at for r in logged),
        "commands": [{"command": names.get(c, f"removed ({c})"), "repo": repo, **measure(rows, show_at)} for (c, repo), rows in sorted(by.items(), key=str)],
        "backtest": {**measure([(p, c == o) for _, c, p, o in past], show_at), "next_was_a_command": sum(o != NONE for *_, o in past)}}


def describe(s):
    def line(m):
        if not m["predictions"]:
            return "nothing yet"
        if not m["shown"]:
            return f"{m['predictions']} guesses, none likely enough to show; Brier score {m['brier']}"
        return f"{m['shown']} of {m['predictions']} guesses likely enough to show, {m['right']} right (precision {m['precision']:.2f}); Brier score {m['brier']}"

    out = [f"Predictions of at least {s['show_at']:g} count as shown.", "", f"Logged: {line(s['logged'])}"]
    if s["missed_by_showing"]:
        out.append(f"  {s['missed_by_showing']} of them you typed in other words.")
    out += [f"  {c['command']} in {c['repo'].rsplit('/', 1)[-1]}: {line(c)}" for c in s["commands"]]
    if s["ran_by_itself"]:
        out += ["", f"Runs by itself, cancelled ones included: {s['ran_by_itself']}, of which you turned down {s['rejected']}."]
    b = s["backtest"]
    out += ["", f"On your past turns it would have made: {line(b)}"]
    if b["predictions"]:
        out.append(f"  One of your commands came next after {b['next_was_a_command']} of those {b['predictions']} turns.")
    return "\n".join(out)


def add_arguments(sub):
    p = sub.add_parser("stats", help="how good the predictions are: those logged, and those it would have made on past turns")
    p.add_argument("--json", action="store_true")
    p.set_defaults(run=_run)


def _run(args):
    with Store() as store:
        s = stats(store, settings.load()["show_at"])
    print(json.dumps(s, indent=2) if args.json else describe(s))
    return 0
