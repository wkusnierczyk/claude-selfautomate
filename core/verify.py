"""Runs a draft once, headless, in a throwaway copy of the repository, and compares what it did with what the past runs did.

It costs a model run and is done only when asked for. A draft of class R2 is never run: what it reaches outside the
work tree would be real.

Nobody watches the run, and what it reads can steer it. So it works in a clone that shares nothing with the repository,
not even a stash, and it may only read, and write files inside the clone. Every other action it takes is refused by
Claude Code, and still counts: the comparison is of what the draft set out to do.
"""
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path

from core import capture, draft, library, risk, slots
from core.cluster import action_similarity, signature
from core.library import Refused

ALIKE = 0.5          # least likeness of the actions for the draft to pass
TIMEOUT = 420        # seconds; well under the ten minutes the mod gives the core, which must be there to clean up
PREFIX = "selfautomate-"
STALE = 3600         # seconds after which a trial's folder is one that a killed trial left behind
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
    """The tools a verification may use without asking.

    Reading; writing files below the folder it runs in, if the past runs wrote in the tree; and of the programs they
    ran, those that can neither write nor run anything whatever they are handed. A rule covers every argument, so
    `sed`, `xargs`, `git log` (which can write a file) or a test runner (which runs the tree's own code) get none.
    """
    out = {"Read", "Grep", "Glob"}
    for trace in traces:
        for item in trace:
            if item["t"] in ("Edit", "Write", "NotebookEdit") and item.get("r") == risk.R1:
                out |= {"Edit(./**)", "Write(./**)"}
            if item.get("r") == risk.R0 and item["t"] in risk.PURE and re.fullmatch(r"[a-z][a-z0-9]*", item["t"]):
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
    try:
        return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=where, env=env, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Refused(f"git {args[0]} could not be run: {type(e).__name__}.") from None


def _run(command, timeout=None, **kw):
    """`subprocess.run` for a program with children of its own: when time is up, or this process is told to stop,
    the whole group goes, so that no model run outlives its trial."""
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True, **kw) as child:
        try:
            out, err = child.communicate(timeout=timeout)
        finally:
            if child.poll() is None:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except OSError:
                    child.kill()
    return subprocess.CompletedProcess(command, child.returncode, out, err)


def _stopped(*_):
    raise SystemExit(143)


def sweep(now=None):
    """Removes what a trial that was killed outright left in the temporary folder."""
    now = time.time() if now is None else now
    for folder in Path(tempfile.gettempdir()).glob(PREFIX + "*"):
        try:
            if folder.is_dir() and not folder.is_symlink() and now - folder.stat().st_mtime > STALE:
                shutil.rmtree(folder, ignore_errors=True)
        except OSError:
            pass


def verify(store, cluster_id, run=_run):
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
    sweep()
    base = Path(tempfile.mkdtemp(prefix=PREFIX))
    tree = base / "tree"
    # The mod ends a core that takes too long with SIGTERM, which would skip the clean-up below.
    try:
        before = signal.signal(signal.SIGTERM, _stopped)
    except ValueError:  # not the main thread
        before = None
    try:
        # A clone, not a work tree: a work tree shares its repository's stashes, branches and tags.
        made = _git(base, "clone", "--quiet", "--depth", "1", "--no-tags", Path(repo).resolve().as_uri(), str(tree))
        if made.returncode:
            raise Refused(f"No copy of {repo} could be made: {made.stderr.strip()[:200]}")
        _git(tree, "remote", "remove", "origin")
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
            done = run(command, cwd=tree, text=True, timeout=TIMEOUT, stdin=subprocess.DEVNULL,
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
        shutil.rmtree(base, ignore_errors=True)
        if before is not None:
            signal.signal(signal.SIGTERM, before)
    draft.save(store, cluster_id, {**kept, "verified": result})
    return result


def add_arguments(sub):
    p = sub.add_parser("verify", help="run a draft once in a throwaway copy of its repository and compare what it does with the past runs; costs a model run")
    p.add_argument("cluster", type=int)
    p.set_defaults(run=library.answering(lambda store, a: verify(store, a.cluster)))
