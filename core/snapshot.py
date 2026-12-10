"""What the mod draws: one JSON object with everything the pane, the band and the status line show."""
import json
import sys
import time

from core import auto, draft, ingest, library, match, policy, predict, tiebreak, upkeep
from core import config as settings
from core.store import Store

VERSION = 1
MAX_DRAFTS = 10


def _why(e, samples):
    return {"runs": e["support"], "sessions": e["sessions"], "days": e["days"], "last_seen": e["last_seen"], "samples": samples}


def drafts(store):
    """The candidates, most valuable first, each with its draft: the one kept, or one from its template alone."""
    out = []
    for row in store.all("SELECT id FROM clusters WHERE status='candidate' ORDER BY value DESC, id LIMIT ?", MAX_DRAFTS):
        kept = draft.stored(store, row["id"])
        found = draft.evidence(store, row["id"])
        if not kept and not found["turns"]:
            continue
        try:
            d = kept or draft.build(found)
        except draft.Live as e:
            ingest.log_failure(e, "draft")
            continue  # one draft that cannot be made must not cost the others
        out.append({
            "cluster": row["id"], "name": d["name"], "title": d["title"], "summary": d["summary"], "source": d["source"],
            "why": _why(found, d["samples"]), "params": [p["name"] for p in (d["template"] or {}).get("params", [])],
            "risk": d["risk"], "risk_by": d["risk_by"], "tools": d["tools"], "rules": d["rules"], "once": d["once"],
            "files": d["evidence"]["files"], "text": d["text"], "verified": d.get("verified")})
    return out


def commands(store, status, repo, config):
    rules = policy.Rules.of(config)
    out = []
    for row in store.all("SELECT id FROM commands WHERE status=? ORDER BY name, id", status):
        c = library.standing(store, library.get(store, row["id"]), repo, config)
        out.append({
            "id": c["id"], "name": c["name"], "scope": c["scope"], "repo": c["repo"], "version": c["version"], "path": c["path"],
            "invocation": library.invocation(c), "title": c["title"], "summary": c["summary"], "why": _why(c["evidence"], c["samples"]),
            "params": [p["name"] for p in (c["template"] or {}).get("params", [])], "risk": c["risk"], "risk_by": c["risk_by"],
            "cues": match.cues(c["template"]) if c["template"] else [],
            "tools": c["tools"], "rules": c["rules"], "once": c["once"], "files": c["evidence"]["files"],
            "level": min(c["level"], policy.cap(c["risk"])), "snoozed_until": c.get("snoozed_until", 0), "cap": policy.cap(c["risk"]),
            "highest": min(policy.cap(c["risk"]), policy.HIGHEST), "record": list(c["record"]), "lacks": policy.unearned(c, rules),
            "armed": policy.is_armed(c, rules)})
    return out


def snapshot(store, config, repo="", predicted=(), tie=None, notices=()):
    """`repo`: where the session is. The track records shown are that repository's, and so is what counts as armed."""
    found, active = drafts(store), commands(store, library.ACTIVE, repo, config)
    armed = sum(c["armed"] for c in active)
    advice = upkeep.to_retire(store, config)
    for c in active:
        c["advice"] = advice.get(c["id"], "")
    return {"version": VERSION, "at": time.time(), "predicted": list(predicted), "library": active, "drafts": found,
            "retired": commands(store, library.RETIRED, repo, config), "armed": armed, "registered": library.is_registered(store, config),
            "overlaps": upkeep.overlaps(store, found, library.active(store))[:5], "rules": upkeep.rules(store), "macros": upkeep.macros(store),
            "tie": tie, "notices": list(notices),
            "auto": {"on": auto.switch(store)["on"], "here": bool(repo) and repo in auto.switch(store)["repos"]}}


def status_line(s):
    off = " (auto off)" if s["armed"] and not (s["auto"]["on"] and s["auto"]["here"]) else ""
    return f"sa: {len(s['drafts'])} draft{'' if len(s['drafts']) == 1 else 's'} · {s['armed']} armed{off}"


def describe(s):
    """The snapshot as text, for `/selfautomate status`."""
    out = [status_line(s)]
    for title, rows in (("Library", s["library"]), ("Drafts", s["drafts"])):
        if rows:
            out += ["", f"{title}:"]
            for r in rows:
                name = r.get("invocation") or f"{r['name']} (draft {r['cluster']})"
                out.append(f"  {name}  {r['risk']}, {r['why']['runs']} runs in {r['why']['sessions']} sessions: {r['summary']}")
    if not s["library"] and not s["drafts"]:
        out.append("Nothing repeated often enough yet. `/selfautomate backfill` reads your past sessions.")
    return "\n".join(out)


def add_arguments(sub):
    p = sub.add_parser("turn", help="after a turn: capture it, and print the snapshot")
    p.add_argument("--transcript", default="", metavar="FILE")
    p.add_argument("--repo", default="")
    p.add_argument("--mode", default="", help="the session's permission mode")
    p.add_argument("--by", default="", help="who started the turn: person or auto")
    p.set_defaults(run=_turn)
    p = sub.add_parser("tie", help="the model's answer, on standard input, to the question about a prediction")
    p.add_argument("prediction", type=int)
    p.add_argument("--repo", default="")
    p.set_defaults(run=_tie)
    p = sub.add_parser("snapshot", help="print what the mod draws, as JSON")
    p.add_argument("--repo", default="")
    p.add_argument("--notices", action="store_true", help="with what the person should hear of, once")
    p.set_defaults(run=lambda args: _print(lambda store, config: snapshot(
        store, config, args.repo, notices=library.take_notices(store) if args.notices else ())))
    p = sub.add_parser("status", help="print the library and the drafts")
    p.add_argument("--repo", default="")
    p.set_defaults(run=_status)


def _predict(store, config, session, repo, mode, by):
    """([the guess after a turn, with what the policy lets it do], the question to the model or None).

    Neither in shadow mode, where the guess is only logged.
    """
    found = predict.after_turn(store, session, "shadow")
    if not found or config["predictions"] != "show":
        return [], None
    tie = tiebreak.question(store, config, found)
    if tie:
        return [], tie
    command = library.standing(store, library.get(store, found["command"]), repo, config)
    # The core says what may be done at an idle prompt; whether the prompt is idle, the mod knows when it acts.
    action = policy.decide(found, command, auto.state(store, repo, mode, by), policy.Rules.of(config))
    if action == policy.NONE:
        return [], None
    store.run("UPDATE predictions SET shown_as=?, shown=? WHERE id=?", action, time.time(), found["id"])
    return [{"id": found["id"], "command": found["command"], "p": found["p"], "reason": found["reason"], "layer": found["layer"], "action": action}], None


def _turn(args):
    def act(store, config):
        predicted, tie, repo = [], None, args.repo
        if args.transcript and not ingest.is_off():
            try:
                turns = ingest.ingest(store, args.transcript, config)
                ingest.tidy(store, config)
                library.sync(store, config)
                if turns:
                    repo = turns[-1].repo
                    predicted, tie = _predict(store, config, turns[-1].session, repo, args.mode, args.by)
            except Exception as e:  # noqa: BLE001, what is already known is still worth showing
                ingest.log_failure(e, "turn")
        return snapshot(store, config, repo, predicted, tie, library.take_notices(store))
    return _print(act)


def _tie(args):
    text = sys.stdin.read(200)

    def act(store, config):
        found = tiebreak.answer(store, config, args.prediction, text)
        return snapshot(store, config, args.repo, [found] if found else [])
    return _print(act)


def _print(act):
    with Store() as store:
        json.dump(act(store, settings.load()), sys.stdout, ensure_ascii=False)
    return 0


def _status(args):
    with Store() as store:
        print(describe(snapshot(store, settings.load(), args.repo)))
    return 0
