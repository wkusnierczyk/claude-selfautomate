"""Which library command the person is about to need: layer 1, local, after every turn.

The choice is closed: one of the library's commands, or none. Everything here is computed again from the stored turns
each time, so there is no trained state to go stale or to be tampered with.
"""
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
