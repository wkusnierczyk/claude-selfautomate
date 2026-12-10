"""The go or no-go: which commands would real history have produced? Reads local transcripts, writes nothing."""
import datetime
import json
import os
from pathlib import Path

from core.capture import REQUEST, read_turns
from core.cluster import DAY, Miner
from core.store import Store

GATE = 5  # worthwhile clusters below which the plugin does not pay for itself


def transcripts(folder=None):
    """Every session transcript under a projects folder. Subagents' transcripts lie deeper and are left out."""
    folder = Path(folder or Path(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude").expanduser() / "projects")
    return sorted(folder.glob("*/*.jsonl"))


def replay(paths, since=0.0):
    """Runs the detection over transcripts in a store of its own. Returns the report as plain data."""
    turns, unreadable = [], 0
    for path in paths:
        try:
            turns.extend(t for t in read_turns(path) if t.ts >= since)
        except OSError:
            unreadable += 1
    # In time order, as they happened; a forked session repeats its parent's turns under the same ids.
    turns.sort(key=lambda t: t.ts)
    with Store(":memory:") as store:
        miner = Miner(store)
        for turn in turns:
            miner.add(turn)
        found = [_describe(store, row) for row in store.all("SELECT * FROM clusters WHERE status='candidate' ORDER BY value DESC, id")]
        requests, clusters = (store.one(q)[0] for q in (
            f"SELECT COUNT(*) FROM turns WHERE kind='{REQUEST}'", "SELECT COUNT(*) FROM clusters"))
    return {
        "transcripts": len(paths), "unreadable": unreadable, "turns": len(turns), "requests": requests, "clusters": clusters,
        "from": turns[0].ts if turns else None, "to": turns[-1].ts if turns else None,
        "candidates": found, "gate": GATE, "passed": len(found) >= GATE}


def _describe(store, row):
    members = store.all("SELECT prompt, repo, corrected FROM turns WHERE cluster_id=? ORDER BY ts DESC", row["id"])
    return {
        "id": row["id"], "value": row["value"], "runs": row["support"], "sessions": row["sessions"], "days": row["days"],
        "corrected": sum(m["corrected"] for m in members), "repos": sorted({m["repo"] for m in members}),
        "first_seen": row["first_seen"], "last_seen": row["last_seen"], "actions": json.loads(row["trace_json"]),
        "samples": list(dict.fromkeys(m["prompt"] for m in members))[:3]}


def _day(ts):
    return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d") if ts else "-"


def _short(text, width):
    text = " ".join(text.split())
    return text if len(text) <= width else text[:width - 1] + "…"


def render(report, top=20):
    out = [f"{report['requests']} requests in {report['transcripts']} transcripts, {_day(report['from'])} to {_day(report['to'])}, "
           f"fell into {report['clusters']} clusters.", ""]
    if report["unreadable"]:
        out.insert(1, f"{report['unreadable']} transcripts could not be read.")
    for n, c in enumerate(report["candidates"][:top], 1):
        where = os.path.basename(c["repos"][0]) if len(c["repos"]) == 1 else f"{len(c['repos'])} repositories"
        out.append(f"{n:>3}. value {c['value']:g}: {c['runs']} runs in {c['sessions']} sessions on {c['days']} days, "
                   f"{c['corrected']} corrected, {where}")
        out += [f"     “{_short(s, 100)}”" for s in c["samples"]]
        out += [f"     does: {_short(', '.join(c['actions']), 100)}", ""]
    if len(report["candidates"]) > top:
        out += [f"…and {len(report['candidates']) - top} more.", ""]
    n = len(report["candidates"])
    out.append(f"Gate: {n} clusters would have been promoted, at least {report['gate']} wanted: {'go' if report['passed'] else 'no go'}.")
    return "\n".join(out)


def add_arguments(sub):
    p = sub.add_parser("replay", help="list the commands your past sessions would have produced; writes nothing")
    p.add_argument("--projects", metavar="DIR", help="the transcripts' folder (default: ~/.claude/projects)")
    p.add_argument("--days", type=int, help="only the last DAYS days")
    p.add_argument("--top", type=int, default=20, help="how many to list (default 20)")
    p.add_argument("--json", action="store_true", help="the whole report as JSON")
    p.set_defaults(run=_run)


def _run(args):
    since = datetime.datetime.now().timestamp() - args.days * DAY if args.days else 0.0
    report = replay(transcripts(args.projects), since)
    print(json.dumps(report, indent=2, ensure_ascii=False) if args.json else render(report, args.top))
    return 0
