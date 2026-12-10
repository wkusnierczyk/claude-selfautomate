"""Keeps the library small and its commands distinct: what to retire, what to merge, and what is no command at all.

It only ever proposes. Nothing is retired, merged or written without the person.
"""
import json
import re
import time

from core import draft, library, policy, predict, risk, slots
from core.cluster import Miner, cosine, vector
from core.library import Refused
from core.normalise import normalise, words

DAY = 86400
UNUSED_DAYS = 30
OVERLAP = 0.8        # likeness of the wording alone from which two are worth looking at together

# How a standing instruction sounds. Asked for again and again, it belongs in CLAUDE.md and not in a command.
_RULE = re.compile(r"\b(always|never|from now on|every time|whenever|make sure|remember( to)?|prefer|in (the )?future|don'?t ever|stop (using|adding|writing)"
                   r"|(do not|don'?t) (use|add|write|create|commit|push|ask|touch|change))\b", re.I)


def last_used(command, found):
    """When a command was last run or asked for; when it was accepted or brought back, if never since."""
    uses = [e.ts for e in found if e.symbol == command["id"]]
    return max([command.get("accepted", 0), command.get("restored", 0), *uses])


def to_retire(store, config, now=None, found=None):
    """{command id: why}: the commands unused for a month, and, over the library's cap, those that save least."""
    now = time.time() if now is None else now
    commands = library.active(store)
    found = predict.events(store, commands) if found is None else found
    out = {}
    for c in commands:
        days = int((now - last_used(c, found)) / DAY)
        if days >= UNUSED_DAYS:
            out[c["id"]] = f"unused for {days} days"
    over = len(commands) - len(out) - int(config["library_cap"])
    if over > 0:
        def worth(c):
            uses = [e for e in found if e.symbol == c["id"] and e.ts > now - UNUSED_DAYS * DAY]
            return sum(1 + len(json.loads(e.turn["trace_json"])) for e in uses)
        for c in sorted((c for c in commands if c["id"] not in out), key=lambda c: (worth(c), c["id"]))[:over]:
            out[c["id"]] = f"the library holds {len(commands)} commands, more than {int(config['library_cap'])}, and this one saves least"
    return out


def _centre(store, cluster_id, samples):
    row = store.one("SELECT centroid_json FROM clusters WHERE id=?", cluster_id)
    if row:
        return json.loads(row["centroid_json"])
    total = {}
    for s in samples:
        for k, x in vector(normalise(s).text).items():
            total[k] = total.get(k, 0) + x
    return total


def overlaps(store, drafts, commands):
    """[{"a", "b", "likeness"}]: pairs that may be one intent, each side `["draft", cluster]` or `["command", id]`.

    The clusters keep apart what is worded alike but done differently, because that can be two things. Whether it is,
    only the person knows.
    """
    centres = [("draft", d["cluster"], _centre(store, d["cluster"], d["why"]["samples"])) for d in drafts]
    centres += [("command", c["id"], _centre(store, c["cluster_id"], c["samples"])) for c in commands]
    out = []
    where = {c["id"]: (c["scope"], c["repo"]) for c in commands}
    for i, (kind, a, u) in enumerate(centres):
        for other, b, v in centres[i + 1:]:
            if kind == other == "command" and where[a] != where[b]:
                continue
            likeness = cosine(u, v)
            if likeness >= OVERLAP:
                out.append({"a": [kind, a], "b": [other, b], "likeness": round(likeness, 2)})
    return sorted(out, key=lambda o: -o["likeness"])


def _move_turns(store, source, target):
    store.run("UPDATE turns SET cluster_id=? WHERE cluster_id=?", target, source)
    row = store.one("SELECT expired, first_seen FROM clusters WHERE id=?", source)
    if row:
        store.run("UPDATE clusters SET expired=expired+?, first_seen=MIN(first_seen, ?) WHERE id=?", row["expired"], row["first_seen"], target)
    store.run("DELETE FROM clusters WHERE id=?", source)
    store.run("UPDATE clusters SET by_wording=1 WHERE id=?", target)
    store.run("DELETE FROM drafts WHERE cluster_id IN (?,?)", source, target)
    Miner(store)._refresh(target)


def merge_drafts(store, source, target):
    """One draft of two: the second cluster takes in the first one's runs. Any wording by the model is dropped."""
    with store.write():
        for c in (source, target):
            if not store.one("SELECT 1 FROM clusters WHERE id=? AND status='candidate'", c):
                raise Refused(f"There is no draft {c}.")
        if source == target:
            raise Refused("A draft cannot be merged with itself.")
        _move_turns(store, source, target)
    return {"cluster": target}


def merge_into(store, command_id, source_cluster=None, source_command=None, config=None):
    """A command takes in a draft's runs, or another command's, which is then retired.

    The text stays the target's. It gets the samples of both, the higher risk class, the lower level and no opt-in:
    it now stands for requests whose runs nobody has watched under its name.
    """
    library.sync(store, config)
    target = library.get(store, command_id)
    if target["status"] != library.ACTIVE:
        raise Refused(f"{target['name']} is not in the library.")
    if source_command is not None:
        source = library.get(store, source_command)
        if source["status"] != library.ACTIVE or source_command == command_id:
            raise Refused("Two different commands of the library are needed.")
        if (source["scope"], source["repo"]) != (target["scope"], target["repo"]):
            raise Refused("The two are kept in different places.")
        cluster, worse, by, level = source["cluster_id"], source["risk"], source["risk_by"], source["level"]
        samples, traces = source["samples"], []
    else:
        row = store.one("SELECT status FROM clusters WHERE id=?", source_cluster)
        if not row or row["status"] != "candidate":
            raise Refused(f"There is no draft {source_cluster}.")
        found = draft.evidence(store, source_cluster)
        cluster, level, samples, traces = source_cluster, policy.L4, found["samples"][:3], found["traces"]
        worse, by = risk.of_runs(traces)
    if source_command is not None:
        library.retire(store, source_command, config)
    with store.write():
        if store.one("SELECT 1 FROM clusters WHERE id=?", cluster) and cluster != target["cluster_id"]:
            if not store.one("SELECT 1 FROM clusters WHERE id=?", target["cluster_id"]):
                store.run("UPDATE clusters SET status='accepted' WHERE id=?", cluster)
                store.run("UPDATE commands SET cluster_id=? WHERE id=?", cluster, command_id)
            else:
                _move_turns(store, cluster, target["cluster_id"])
        target = library.get(store, command_id)
        if risk.ORDER.get(worse, 2) > risk.ORDER.get(target["risk"], 2):
            store.run("UPDATE commands SET risk=? WHERE id=?", worse, command_id)
            library.set_record(store, command_id, risk_by=by)
        store.run("UPDATE commands SET level=MIN(level, ?), opted_in=0 WHERE id=?", level, command_id)
        all_samples = list(dict.fromkeys([*target["samples"], *samples]))
        prompts = [r["prompt"] for r in store.all("SELECT prompt FROM turns WHERE cluster_id=? ORDER BY ts DESC LIMIT 20", target["cluster_id"])]
        template = slots.learn(prompts or all_samples)
        names = [p["name"] for p in (target["template"] or {}).get("params", [])]
        # The file's parameters are fixed by its text, so a template with others would fill them wrongly.
        if template and [p["name"] for p in template.params] == names:
            library.set_record(store, command_id, template=template.as_dict())
        library.set_record(store, command_id, samples=all_samples[:6], demoted=time.time())
    return library.get(store, command_id)


def rules(store, limit=5):
    """Standing instructions the person keeps giving: [{"cluster", "text", "runs", "sessions"}]."""
    out = []
    for row in store.all("SELECT id, support, sessions, days FROM clusters WHERE status IN ('open','candidate') AND support>=3 AND sessions>=2 AND days>=2 "
                         "ORDER BY support DESC, id"):
        prompt = store.one("SELECT prompt FROM turns WHERE cluster_id=? ORDER BY LENGTH(prompt), ts LIMIT 1", row["id"])
        if prompt and _RULE.search(prompt["prompt"]) and len(words(prompt["prompt"])) <= 40:
            out.append({"cluster": row["id"], "text": " ".join(prompt["prompt"].split())[:300], "runs": row["support"], "sessions": row["sessions"]})
    return out[:limit]


def macros(store, limit=3):
    """Commands that keep following each other: [{"first", "second", "times", "share"}] with their names."""
    names = {c["id"]: c["name"] for c in library.active(store)}
    return [{"first": names[a], "second": names[b], "times": n, "share": share} for a, b, n, share in predict.pairs(store) if a in names and b in names][:limit]


def add_arguments(sub):
    p = sub.add_parser("merge", help="make one of two that mean the same: draft into draft, draft into command, or command into command")
    p.add_argument("source", help="draft:<cluster> or command:<id>")
    p.add_argument("target", help="draft:<cluster> or command:<id>")
    p.set_defaults(run=library.answering(_merge))


def _merge(store, args):
    sides = [re.fullmatch(r"(draft|command):(\d+)", side) for side in (args.source, args.target)]
    if not all(sides):
        raise Refused("Name each side as draft:<cluster> or command:<id>.")
    (source, a), (target, b) = ((m.group(1), int(m.group(2))) for m in sides)
    if target == "draft":
        if source == "command":
            raise Refused("A command cannot become part of a draft. Merge the draft into the command.")
        return merge_drafts(store, a, b)
    return merge_into(store, b, **{"source_cluster" if source == "draft" else "source_command": a})
