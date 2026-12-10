"""Runs a draft once, headless, in a throwaway work tree, and compares what it did with what the past runs did.

It costs a model run and is done only when asked for. A draft of class R2 is never run: what it reaches outside the
work tree would be real.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from core import capture, draft, library, risk, slots
from core.cluster import action_similarity, signature
from core.library import Refused

ALIKE = 0.5          # least likeness of the actions for the draft to pass
TIMEOUT = 600        # seconds
BUDGET = "1"         # dollars, where the plan counts them


def past_run(found):
    """(prompt, arguments, repository) of the newest past run the draft's template can repeat; None when none can."""
    template = slots.learn(found["prompts"][:20])
    for prompt, repo in zip(found["prompts"], found["repo_of"]):
        read = template.read(prompt) if template else ([], [])
        if read and not read[1] and (Path(repo) / ".git").exists() and "<secret>" not in prompt:
            return prompt, read[0], repo
    return None


def rules_for(traces):
    """The tools a verification may use without asking: what the past runs used, if it only reads or writes the tree."""
    out = {"Read", "Grep", "Glob"}
    for trace in traces:
        for item in trace:
            if item["t"] in ("Edit", "Write", "NotebookEdit") and item.get("r") == risk.R1:
                out |= {"Edit", "Write"}
            if item.get("r") in (risk.R0, risk.R1) and re.fullmatch(r"[a-z][\w.+-]*( [a-z][\w:.-]*)*", item["t"]):
                out.add(f"Bash({item['t']} *)")
                out.add(f"Bash({item['t']})")
    return sorted(out)


def trace_of(stream, cwd):
    """The trace of a run, from Claude Code's stream of events."""
    trace = []
    for line in stream.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict) or event.get("type") != "assistant" or event.get("parent_tool_use_id"):
            continue
        for block in (event.get("message") or {}).get("content") or []:
            if isinstance(block, dict) and block.get("type") == "tool_use" and block.get("name") != "Skill":
                given = block.get("input")
                trace += capture.trace_of(str(block.get("name") or ""), given if isinstance(given, dict) else {}, cwd, cwd)
    return trace


def compare(trace, usual, allowed_risk):
    """{"ok", "missing", "extra", "worse"}: the run's actions against the usual ones of the past.

    Looking around more than they did is no difference worth stopping for, so only what writes counts as extra.
    """
    # Changing a file and writing it anew are two ways to one end, and Claude takes now one and now the other.
    as_edit = {"Write": "Edit", "MultiEdit": "Edit", "NotebookEdit": "Edit"}
    usual = list(dict.fromkeys(as_edit.get(t, t) for t in usual))
    reads = {i["t"] for i in trace if i.get("r") == risk.R0}
    did = list(dict.fromkeys(as_edit.get(t, t) for t in signature(trace) if t in usual or t not in reads))
    worse = sorted({i["t"] for i in trace if risk.ORDER.get(i.get("r"), 2) > risk.ORDER[allowed_risk]})
    return {"ok": action_similarity(did, usual) >= ALIKE and not worse,
            "missing": [t for t in usual if t not in did], "extra": [t for t in did if t not in usual], "worse": worse}


def _git(where, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") or k.startswith("GIT_CONFIG_")}
    return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=where, env=env, capture_output=True, text=True, timeout=120)


def verify(store, cluster_id, run=subprocess.run):
    """Runs the kept draft of a cluster and keeps the result with it. Returns the result."""
    kept, found = draft.stored(store, cluster_id), draft.evidence(store, cluster_id)
    if not kept or not found:
        raise Refused("Draft it first: only a draft that is kept can be verified.")
    if kept["risk"] not in (risk.R0, risk.R1):
        raise Refused(f"{kept['name']} is {kept['risk']}, because of {kept['risk_by']}: running it to try it out would be running it.")
    past = past_run(found)
    if not past:
        raise Refused("None of its past runs can be repeated: their repository is gone, or their request has no common form.")
    prompt, args, repo = past
    base = Path(tempfile.mkdtemp(prefix="selfautomate-"))
    tree = base / "tree"
    try:
        made = _git(repo, "worktree", "add", "--detach", "--quiet", str(tree), "HEAD")
        if made.returncode:
            raise Refused(f"No work tree could be made in {repo}: {made.stderr.strip()[:200]}")
        plugin = base / "plugin"
        (plugin / ".claude-plugin").mkdir(parents=True)
        (plugin / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": library.PLUGIN, "description": "A draft being verified."}))
        (plugin / "skills" / kept["name"]).mkdir(parents=True)
        (plugin / "skills" / kept["name"] / "SKILL.md").write_text(kept["text"], encoding="utf-8")
        line = library.invocation({"name": kept["name"], "scope": library.USER}, args)
        command = ["claude", "-p", line, "--plugin-dir", str(plugin), "--setting-sources", "", "--strict-mcp-config", "--no-session-persistence",
                   "--permission-mode", "dontAsk", "--allowedTools", ",".join(rules_for(found["traces"])), "--max-budget-usd", BUDGET,
                   "--output-format", "stream-json", "--verbose"]
        try:
            done = run(command, cwd=tree, capture_output=True, text=True, timeout=TIMEOUT, stdin=subprocess.DEVNULL,
                       env={**os.environ, "SELFAUTOMATE_DISABLED": "1"})
        except subprocess.TimeoutExpired:
            raise Refused(f"The run took longer than {TIMEOUT // 60} minutes and was stopped.") from None
        except OSError as e:
            raise Refused(f"Claude Code could not be run: {type(e).__name__}.") from None
        trace = trace_of(done.stdout, str(tree))
        if done.returncode and not trace:
            raise Refused(f"The run failed: {(done.stderr or done.stdout).strip()[-200:]}")
        result = {**compare(trace, found["usual"], kept["risk"]), "at": time.time(), "with": prompt[:200]}
    finally:
        _git(repo, "worktree", "remove", "--force", str(tree))
        shutil.rmtree(base, ignore_errors=True)
        _git(repo, "worktree", "prune")
    draft.save(store, cluster_id, {**kept, "verified": result})
    return result


def add_arguments(sub):
    p = sub.add_parser("verify", help="run a draft once in a throwaway work tree and compare what it does with the past runs; costs a model run")
    p.add_argument("cluster", type=int)
    p.set_defaults(run=library.answering(lambda store, a: verify(store, a.cluster)))
