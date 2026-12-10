"""Groups repeated requests: the same wording and the same actions, because each alone fails in a known way.

Online leader clustering. A turn joins the nearest cluster when both signals agree, or opens a new one.
Wording is compared with a local lexical vector (word stems, pairs of them, and letter triples of the telling
words, weighted by rarity), so nothing leaves the machine and nothing has to be installed.
"""
import json
import math
import statistics
from collections import Counter
from functools import lru_cache

from core.normalise import FILLER, PLACEHOLDER, is_filler, normalise, words

ALPHA = 0.6           # weight of the wording; the rest is the actions'
JOIN = 0.62           # least combined similarity to join a cluster
TEXT_FLOOR = 0.5      # and least similarity of each signal alone
TRACE_FLOOR = 0.2
SAME_WORDING = 0.8    # likeness of the wording that is enough by itself in a cluster the person has merged
MIN_SUPPORT, MIN_SESSIONS, MIN_DAYS, WINDOW_DAYS = 3, 2, 2, 30
MEMBERS = 30          # the most recent members a cluster's centre is made of
DAY = 86400

# Looking around, text filters and housekeeping: in nearly every run, so they neither tell two requests apart nor
# make one worth a command. `git diff` or `gh pr list` are not here: a read-only command can be worth having.
TRIVIAL = frozenset("""
Read Grep Glob LS NotebookRead TodoWrite TodoRead TaskCreate TaskUpdate TaskList TaskGet TaskOutput TaskStop ToolSearch
AskUserQuestion EnterPlanMode ExitPlanMode ListMcpResourcesTool ReadMcpResourceTool BashOutput KillShell SendMessage Monitor
cat head tail less more ls grep egrep rg sed awk cut sort uniq wc tr find xargs tee jq file stat which type basename dirname
realpath date diff cmp column nl seq env id whoami uname ps kill pkill mkdir touch echo printf cd eval source ?
""".split()) | {"git status", "git rev-parse", "git branch", "git remote", "git config", "git fetch", "git stash", "a variable set"}


def stem(word):
    if len(word) > 4:
        for suffix in ("ings", "ing", "ies", "es", "ed", "s"):
            if word.endswith(suffix) and not word.endswith("ss") and len(word) - len(suffix) >= 3:
                word = word[:-len(suffix)]
                break
    return word[:-1] if len(word) > 3 and word[-1] in "ey" else word


def stems(normal_text):
    """The words of a normalised prompt as the index and the vectors see them; `<path>` becomes `_path`."""
    return ["_" + w[1:-1] if PLACEHOLDER.fullmatch(w) else stem(w) for w in words(normal_text)]


_FILLER_STEMS = frozenset(stem(w) for w in FILLER)


@lru_cache(maxsize=4096)
def vector(normal_text):
    """Features of a prompt with their weights, before rarity. Shared by its callers: read it, do not change it."""
    v, found = Counter(), stems(normal_text)
    telling = [s for s in found if s not in _FILLER_STEMS]
    for s in found:
        v[s] += 0.4 if s.startswith("_") else 0.2 if s in _FILLER_STEMS else 1.0
    for a, b in zip(telling, telling[1:]):
        v[f"{a} {b}"] += 0.4
    for s in telling:
        if not s.startswith("_") and len(s) > 3:
            padded = f"^{s}$"
            for i in range(len(padded) - 2):
                v["~" + padded[i:i + 3]] += 0.12
    return {k: 1 + math.log(n) if n > 1 else n for k, n in v.items()}


def rarity(features, counts, total):
    """A weight for each word by how many turns hold it. Pairs and triples weigh as their vector says."""
    return {f: math.log((total + 2) / (counts.get(f, 0) + 1)) / math.log(total + 2) * 0.8 + 0.2
            for f in features if f[0] != "~" and " " not in f}


def cosine(a, b, weight=None):
    weight = weight or {}
    if len(b) < len(a):
        a, b = b, a
    dot = sum(x * b[k] * weight.get(k, 1) ** 2 for k, x in a.items() if k in b)
    if not dot:
        return 0.0
    norm = math.sqrt(sum((x * weight.get(k, 1)) ** 2 for k, x in a.items()) * sum((x * weight.get(k, 1)) ** 2 for k, x in b.items()))
    return dot / norm


def signature(trace):
    """The telling actions of a run, in order, without repeats: what the actions are compared by."""
    return list(dict.fromkeys(item["t"] for item in trace if item["t"] not in TRIVIAL))


def action_similarity(sig, core):
    """How alike a run's actions and a cluster's usual ones are. No telling action on either side is a match."""
    a, b = set(sig), set(core)
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


class Miner:
    """Puts turns into the store and into clusters."""

    def __init__(self, store):
        self.store = store

    def add(self, turn):
        """Stores one turn, and clusters it when it is a request. Returns its cluster id or None."""
        normal = normalise(turn.prompt)
        sig = signature(turn.trace)
        with self.store.write():
            state = self.store.put_turn(turn, normal, json.dumps(sig), stems(normal.text))
            if turn.kind != "request" or is_filler(normal.text) or turn.attachments:
                return None
            old = self.store.one("SELECT cluster_id FROM turns WHERE id=?", turn.id)["cluster_id"]
            if state == "same" and old is not None:
                self._refresh(old)  # a correction may have arrived
                return old
            if old is not None:
                self.store.run("UPDATE turns SET cluster_id=NULL WHERE id=?", turn.id)
                self._refresh(old)
            best = self.nearest(normal.text, sig)
            cluster = best[0] if best else self._open(turn)
            self.store.run("UPDATE turns SET cluster_id=? WHERE id=?", cluster, turn.id)
            self._refresh(cluster)
            return cluster

    def nearest(self, normal_text, sig):
        """(cluster id, similarity) of the cluster this request repeats, or None."""
        # A wording above TEXT_FLOOR shares a word, so the full-text index misses no cluster worth scoring.
        rows = self.store.similar_turns([s for s in stems(normal_text) if s not in _FILLER_STEMS])
        best = None
        for cluster, text in self.score_wording(normal_text, {r["cluster_id"] for r in rows}):
            if text < TEXT_FLOOR:
                continue
            row = self.store.one("SELECT trace_json, by_wording FROM clusters WHERE id=?", cluster)
            # Where the person said that two clusters are one intent, the actions no longer tell them apart.
            actions = 1.0 if row["by_wording"] and text >= SAME_WORDING else action_similarity(sig, json.loads(row["trace_json"]))
            score = ALPHA * text + (1 - ALPHA) * actions
            if actions >= TRACE_FLOOR and score >= JOIN and (best is None or score > best[1]):
                best = (cluster, score)
        return best

    def score_wording(self, normal_text, clusters):
        """[(cluster id, wording similarity)] for the given clusters."""
        v = vector(normal_text)
        centres = {}
        for cluster in clusters:
            row = self.store.one("SELECT centroid_json FROM clusters WHERE id=?", cluster)
            if row:
                centres[cluster] = json.loads(row["centroid_json"])
        features = set(v).union(*centres.values()) if centres else set(v)
        counts, total = self.store.document_counts(f for f in features if f[0] != "~" and " " not in f)
        weight = rarity(features, counts, total)
        return [(cluster, cosine(v, centre, weight)) for cluster, centre in centres.items()]

    def _open(self, turn):
        return self.store.run(
            "INSERT INTO clusters(centroid_json, trace_json, support, sessions, days, first_seen, last_seen, value, status) "
            "VALUES('{}','[]',0,0,0,?,?,0,'open')", turn.ts, turn.ts).lastrowid

    def _refresh(self, cluster):
        rows = self.store.all("SELECT prompt_norm, trace_json, trace_sig, session, ts, corrected FROM turns WHERE cluster_id=? ORDER BY ts DESC", cluster)
        old = self.store.one("SELECT expired, first_seen, status FROM clusters WHERE id=?", cluster)
        if not rows:
            if not old["expired"]:
                self.store.run("DELETE FROM clusters WHERE id=?", cluster)
            return
        total = Counter()
        for row in rows[:MEMBERS]:
            total.update(vector(row["prompt_norm"]))
        n = min(len(rows), MEMBERS)
        centre = {k: round(x / n, 3) for k, x in total.most_common(200)}
        used = Counter(t for row in rows[:MEMBERS] for t in json.loads(row["trace_sig"]))
        core = [t for t, k in used.most_common() if k * 2 >= n]
        status = old["status"]
        if status == "open" and is_promoted(rows, core):
            status = "candidate"
        self.store.run(
            "UPDATE clusters SET centroid_json=?, trace_json=?, support=?, sessions=?, days=?, first_seen=?, last_seen=?, value=?, status=? WHERE id=?",
            json.dumps(centre), json.dumps(core), len(rows) + old["expired"], len({r["session"] for r in rows}),
            len({int(r["ts"] // DAY) for r in rows}), min(old["first_seen"], rows[-1]["ts"]), rows[0]["ts"], value(rows), status, cluster)


def is_promoted(rows, core):
    """Enough repeats, in enough sessions, on enough days, within one window, doing something that is not trivial."""
    if not core:
        return False
    rows = sorted(rows, key=lambda r: r["ts"])
    start = 0
    for end in range(len(rows)):
        while rows[end]["ts"] - rows[start]["ts"] > WINDOW_DAYS * DAY:
            start += 1
        window = rows[start:end + 1]
        if (len(window) >= MIN_SUPPORT and len({r["session"] for r in window}) >= MIN_SESSIONS
                and len({int(r["ts"] // DAY) for r in window}) >= MIN_DAYS):
            return True
    return False


def value(rows):
    """What a command would save: runs x (words typed + steps taken) x (1 + corrections per run)."""
    if not rows:
        return 0.0
    typed = statistics.median(len(words(r["prompt_norm"])) for r in rows)
    steps = statistics.median(len(json.loads(r["trace_json"])) for r in rows)
    return round(len(rows) * (typed + steps) * (1 + sum(r["corrected"] for r in rows) / len(rows)), 1)
