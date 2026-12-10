"""The library: accepted commands, as skills in a plugin of their own, or in a repository's `.claude/skills`.

The library is a git repository registered as a local marketplace, so it shares nothing with this plugin's code or
its updates. Each change to it is one commit. What a command came from is kept in the store, not in its SKILL.md.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from core import draft as drafts
from core import policy, risk
from core.config import load as load_config

PLUGIN = risk.LIBRARY
USER, PROJECT = "user", "project"
ACTIVE, RETIRED, REMOVED = "active", "retired", "removed"
L1, L2 = policy.L1, policy.L2
DAY = 86400
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
# A project skill has no prefix, so it must not take the name of something people type.
_TAKEN = set("""add-dir agents bug clear compact config context cost doctor exit export fast help hooks ide init install-github-app
login logout loop mcp memory model output-style permissions plan plugin pr-comments quit release-notes reload-plugins remote-control
rename resume review rewind sandbox schedule security-review selfautomate simplify skills stats status statusline tasks terminal-setup
theme todos upgrade usage vim""".split())

_README = """# Your selfautomate library

The commands you accepted, one folder each under `skills/`. Yours to edit: selfautomate commits what it changes, and
picks up what you change. `git log` has the history, and `git revert` takes a change back.
"""


class Refused(Exception):
    """Something the person asked for cannot be done; the message says why, for them to read."""


def folder(config=None):
    """The library's folder as the settings name it. Where the commands really are, `home` knows."""
    return Path((config or load_config())["library_dir"]).expanduser()


def home(store, config=None):
    """The library's folder: the one its commands are in for as long as it holds any, else the one in the settings.

    A command's file is where it was accepted, and so is the plugin Claude Code loads it from. A changed setting alone
    moves neither. A folder the person moved to the new place themselves is taken up there.
    """
    wanted, kept = folder(config), store.get_meta("library")
    if not kept or kept == str(wanted) or not store.one("SELECT 1 FROM commands WHERE scope=? AND status IN (?,?)", USER, ACTIVE, RETIRED):
        return wanted
    if not Path(kept).exists() and (wanted / ".git").exists() and (wanted / ".claude-plugin" / "plugin.json").exists():
        with store.write():
            for row in store.all("SELECT id, path FROM commands WHERE scope=?", USER):
                if row["path"].startswith(kept + os.sep):
                    store.run("UPDATE commands SET path=? WHERE id=?", str(wanted) + row["path"][len(kept):], row["id"])
            store.set_meta("library", str(wanted))
            notify(store, f"Your library is now in {wanted}. Install it from the panel, then run /reload-plugins.")
        return wanted
    if store.get_meta("library_told") != str(wanted):
        with store.write():
            store.set_meta("library_told", str(wanted))
            notify(store, f"Your library stays in {kept}, where its commands are. To have it in {wanted}, move that folder there yourself.")
    return Path(kept)


def is_registered(store, config=None):
    """Whether the folder the library is in now is the one that was installed in Claude Code."""
    return store.get_meta("registered") in (True, str(home(store, config)))


def _git(where, *args, check=True):
    # The library's commits are the plugin's own housekeeping: no signing prompt and no hook of the person's may hold them up.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") or k.startswith("GIT_CONFIG_")}
    env["GIT_TERMINAL_PROMPT"] = "0"
    options = ["-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null"]
    try:
        if not subprocess.run(["git", "config", "user.email"], cwd=where, env=env, capture_output=True, text=True, timeout=30).stdout.strip():
            options += ["-c", "user.name=selfautomate", "-c", "user.email=selfautomate@localhost"]
        return subprocess.run(["git", *options, *args], cwd=where, env=env, capture_output=True, text=True, check=check, timeout=30).stdout
    except FileNotFoundError:
        raise Refused("git is needed to keep the library, and was not found.") from None
    except subprocess.TimeoutExpired:
        raise Refused(f"git {args[0]} took longer than half a minute in the library and was stopped.") from None
    except subprocess.CalledProcessError as e:
        raise Refused(f"git {args[0]} failed in the library: {(e.stderr or e.stdout).strip()[:300]}") from None


def ensure(where):
    """Creates the library the first time."""
    if (where / ".git").exists() and (where / ".claude-plugin" / "plugin.json").exists():
        return
    if where.exists() and any(where.iterdir()) and not (where / ".claude-plugin" / "plugin.json").exists():
        raise Refused(f"{where} exists and is not a selfautomate library. Choose another folder in the settings.")
    (where / ".claude-plugin").mkdir(parents=True, exist_ok=True)
    about = "Commands made from your own repeated requests, kept by selfautomate."
    _write(where / ".claude-plugin" / "plugin.json", json.dumps({"name": PLUGIN, "description": about}, indent=2) + "\n")
    _write(where / ".claude-plugin" / "marketplace.json", json.dumps(
        {"name": PLUGIN, "owner": {"name": "you"}, "description": about, "plugins": [{"name": PLUGIN, "source": "./", "description": about}]}, indent=2) + "\n")
    _write(where / "README.md", _README)
    if not (where / ".git").exists():
        _git(where, "init", "-q")
    _git(where, "add", "-A")
    _git(where, "commit", "-q", "-m", "Start the library")


def _write(path, text):
    """Whole or not at all, so that nobody reads half a skill."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)


def _digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def is_same_in(command, tree):
    """Whether the session in this work tree would load the very text that was judged.

    A project command is a file of the repository, and each work tree and branch has its own.
    """
    if command["scope"] == USER:
        return True
    try:
        return bool(tree) and _digest((Path(tree) / ".claude" / "skills" / command["name"] / "SKILL.md").read_text(encoding="utf-8")) == command["digest"]
    except (OSError, UnicodeDecodeError):
        return False


def invocation(command, args=()):
    """The line that runs a command: `/selfautomate-library:update-changelog 2.4.1`."""
    name = command["name"] if command["scope"] == PROJECT else f"{PLUGIN}:{command['name']}"
    return " ".join(["/" + name, *(_quoted(a) for a in args)])


def _quoted(arg):
    """One argument, as the shell-style quoting of a skill's arguments reads it back. A command is one line."""
    arg = " ".join(str(arg).split())
    return arg if re.fullmatch(r"[\w./:@#%+=,~^-]+", arg) else "'" + arg.replace("'", "'\"'\"'") + "'"


def accept(store, cluster_id, scope=USER, repo="", name=None, config=None):
    """Puts a cluster's draft into the library, or into the repository for the person to review and commit."""
    draft = drafts.stored(store, cluster_id)
    if not draft:
        try:
            draft = drafts.make(store, cluster_id, config, use_model=False)[0]
        except drafts.Live as e:
            raise Refused(f"No draft was made: {e}.") from None
    if not draft:
        raise Refused(f"There is no draft {cluster_id}.")
    name = name or draft["name"]
    if not NAME.fullmatch(name):
        raise Refused(f"“{name}” cannot be a command's name: use a to z, digits and hyphens, at most 64.")
    if scope == PROJECT:
        if not repo or not (Path(repo) / ".git").exists():
            raise Refused("A project command needs a git repository.")
        if name in _TAKEN:
            raise Refused(f"/{name} is already a command of Claude Code. Choose another name.")
        skill = Path(repo) / ".claude" / "skills" / name / "SKILL.md"
    elif scope == USER:
        repo, where = "", home(store, config)
        ensure(where)
        skill = where / "skills" / name / "SKILL.md"
    else:
        raise Refused(f"There is no scope “{scope}”: user or project.")
    if draft.get("verified") and not draft["verified"]["ok"]:
        raise Refused("Its trial run did something else than the past runs. Let the model word it again, or dismiss it.")
    with store.write():
        if store.one("SELECT 1 FROM commands WHERE cluster_id=? AND status=?", cluster_id, ACTIVE):
            raise Refused("This draft was accepted already.")
        if skill.parent.exists() or store.one("SELECT 1 FROM commands WHERE name=? AND scope=? AND repo=? AND status=?", name, scope, repo, ACTIVE):
            raise Refused(f"There is a command named {name} already. Choose another name.")
        if store.one("SELECT 1 FROM commands WHERE name=? AND scope=? AND repo=? AND status=?", name, scope, repo, RETIRED):
            raise Refused(f"There is a retired command named {name}. Restore or remove it, or choose another name.")
        _write(skill, draft["text"])
        try:
            if scope == USER:
                store.set_meta("library", str(where))
                _git(where, "add", "--", str(skill.relative_to(where)))
                _git(where, "commit", "-q", "-m", f"Add {name}\n\nFrom {draft['evidence']['support']} runs in {draft['evidence']['sessions']} sessions.",
                     "--", str(skill.relative_to(where)))
        except Refused:
            shutil.rmtree(skill.parent, ignore_errors=True)
            _git(where, "reset", "-q", check=False)
            raise
        record = {**{k: draft[k] for k in ("title", "summary", "template", "risk_by", "rules", "once", "tools", "evidence", "samples", "source")},
                  "digest": _digest(draft["text"]), "accepted": time.time()}
        store.run("DELETE FROM commands WHERE name=? AND scope=? AND repo=? AND status=?", name, scope, repo, REMOVED)
        row = store.run(
            "INSERT INTO commands(name, scope, repo, cluster_id, path, risk, level, opted_in, version, status, sidecar_json) VALUES(?,?,?,?,?,?,?,0,1,?,?)",
            name, scope, repo, cluster_id, str(skill), draft["risk"], L1, ACTIVE, json.dumps(record))
        # The store gives a removed command's number out again. Nothing that was predicted under it is this one's.
        store.run("DELETE FROM predictions WHERE cmd_id=?", row.lastrowid)
        store.run("UPDATE clusters SET status='accepted' WHERE id=?", cluster_id)
        store.run("DELETE FROM drafts WHERE cluster_id=?", cluster_id)
    command = get(store, row.lastrowid)
    if scope == PROJECT:
        # Many people ignore `.claude/` everywhere, and would look for the new file in `git status` in vain.
        command["ignored_by_git"] = bool(_git(Path(repo), "check-ignore", "--", str(skill), check=False).strip())
    return command


def get(store, command_id):
    row = store.one("SELECT * FROM commands WHERE id=?", command_id)
    if not row:
        raise Refused(f"There is no command {command_id}.")
    return _unpack(row)


def _unpack(row):
    return {**{k: row[k] for k in row.keys() if k != "sidecar_json"}, **json.loads(row["sidecar_json"])}


def active(store):
    return [_unpack(r) for r in store.all("SELECT * FROM commands WHERE status=? ORDER BY name, id", ACTIVE)]


def set_record(store, command_id, **changes):
    """Changes fields of a command's sidecar record."""
    with store.write():
        record = json.loads(store.one("SELECT sidecar_json FROM commands WHERE id=?", command_id)["sidecar_json"])
        record.update(changes)
        store.run("UPDATE commands SET sidecar_json=? WHERE id=?", json.dumps(record), command_id)


def sync(store, config=None):
    """Picks up what the person changed by hand. Returns the names of the commands that changed, and of those now gone.

    The evidence, and so the risk class, described the text as it was. An edited command may do anything, so it counts
    as R2 until its first runs show otherwise, and loses its opt-in to auto mode and its track record.
    """
    changed, gone, where = [], [], home(store, config)
    for command in active(store):
        path = Path(command["path"])
        try:
            text = path.read_text(encoding="utf-8")
            digest = _digest(text)
        except (OSError, UnicodeDecodeError):
            text, digest = "", None
        if digest == command["digest"]:
            continue
        with store.write():
            if digest is None:
                store.run("UPDATE commands SET status=?, opted_in=0 WHERE id=?", REMOVED, command["id"])
                gone.append(command["name"])
            else:
                store.run("UPDATE commands SET version=version+1, opted_in=0, risk='R2', level=MIN(level, ?) WHERE id=?", L2, command["id"])
                set_record(store, command["id"], digest=digest, edited=time.time(), risk_by="an edit", unproven=True,
                           unseen=acts_unseen(text, command["rules"]))
                changed.append(command["name"])
            if command["scope"] == USER and (where / ".git").exists():
                verb = "Remove" if digest is None else "Edit"
                relative = os.path.relpath(path.parent, where)
                _git(where, "add", "-A", "--", relative, check=False)
                if _git(where, "diff", "--cached", "--name-only", "--", relative, check=False).strip():
                    _git(where, "commit", "-q", "-m", f"{verb} {command['name']}", "--", relative)
    return changed, gone


def remove(store, command_id, config=None):
    """Takes a command out of the library. Its text stays in the library's history."""
    command, where = get(store, command_id), home(store, config)
    if command["status"] not in (ACTIVE, RETIRED):
        raise Refused(f"{command['name']} is not in the library.")
    sync(store, config)
    skill = Path(command["path"])
    if command["scope"] == PROJECT and skill.exists():
        # There the text may not be in any history: that is for the person to delete.
        raise Refused(f"Delete {skill.parent} yourself: it belongs to the repository.")
    with store.write():
        if skill.exists():
            relative = os.path.relpath(skill.parent, where)
            _git(where, "rm", "-rq", "--", relative)
            _git(where, "commit", "-q", "-m", f"Remove {command['name']}", "--", relative)
        store.run("UPDATE commands SET status=?, opted_in=0 WHERE id=?", REMOVED, command_id)
    return command


def level_now(command, now=None):
    """The level in force: a snoozed command is off until its time is up."""
    return policy.L0 if command.get("snoozed_until", 0) > (time.time() if now is None else now) else command["level"]


LEVEL_NAMES = ("off", "suggest", "prefill", "countdown", "immediate")


def set_level(store, command_id, level):
    """Sets what may happen when the command is predicted, within its risk class."""
    command = get(store, command_id)
    if command["status"] != ACTIVE:
        raise Refused(f"{command['name']} is not in the library.")
    if level not in range(len(LEVEL_NAMES)):
        raise Refused(f"There is no level {level}: 0 to 4.")
    if level > policy.cap(command["risk"]):
        by = f", because of {command['risk_by']}" if command["risk_by"] else ""
        raise Refused(f"{command['name']} is {command['risk']}{by}: at most {LEVEL_NAMES[policy.cap(command['risk'])]}.")
    if level > policy.L2:
        raise Refused("To let a command run by itself takes an opt-in of its own: the arm command.")
    with store.write():
        # Any change of level by hand is a new decision: an opt-in to auto mode given for another level does not carry over.
        store.run("UPDATE commands SET level=?, opted_in=0 WHERE id=?", level, command_id)
        set_record(store, command_id, snoozed_until=0)
    return get(store, command_id)


def arm(store, command_id, level, repo, config=None):
    """The person's opt-in: from now on this command may run by itself when it is predicted. Only here is it ever set."""
    config = config or load_config()
    sync(store, config)
    command = standing(store, get(store, command_id), repo, config)
    if command["status"] != ACTIVE or level not in (policy.L3, policy.L4):
        raise Refused("Only a command in the library can run by itself, with a countdown (3) or at once (4).")
    lacking = policy.unearned(command, policy.Rules.of(config))
    if lacking:
        raise Refused(f"{command['name']} cannot run by itself yet. It lacks {' and '.join(lacking)}.")
    if level > policy.cap(command["risk"]):
        raise Refused(f"{command['name']} is {command['risk']}: at most {LEVEL_NAMES[policy.cap(command['risk'])]}.")
    if level > policy.HIGHEST:
        raise Refused(f"This version goes up to {LEVEL_NAMES[policy.HIGHEST]}.")
    with store.write():
        store.run("UPDATE commands SET level=?, opted_in=1 WHERE id=?", level, command_id)
        set_record(store, command_id, snoozed_until=0, armed=time.time())
    return get(store, command_id)


def standing(store, command, repo, config):
    """The command with its track record in this repository, counted from its last edit or demotion."""
    from core.predict import track_record  # it imports this module
    since = max(command.get("accepted", 0), command.get("edited", 0), command.get("demoted", 0))
    return {**command, "level": level_now(command), "record": track_record(store, command["id"], repo, config["show_at"], since)}


RUNS_AFTER_EDIT = 3


# What the front matter of a skill written by `draft` holds. `context`, `hooks` and others make a skill act where no
# trace shows it.
_OWN_KEYS = {"description", "argument-hint", "arguments", "allowed-tools", "disable-model-invocation"}


def acts_unseen(text, rules):
    """Whether an edited skill can do something that leaves no tool call to judge it by."""
    if re.search(r"!\s*`|^\s*(`{3,}|~{3,})\s*!", text, re.M):
        return True  # a command that runs as the skill loads
    m = re.match(r"---\n(.*?)\n---(\n|$)", text, re.S)
    if not m:
        return text.lstrip().startswith("---")
    for line in m.group(1).split("\n"):
        key = re.match(r"([\w-]+):", line)
        if not key or key.group(1) not in _OWN_KEYS:
            return True
        if key.group(1) == "allowed-tools" and line != f"allowed-tools: {json.dumps(rules, ensure_ascii=False)}":
            return True
    return False


def review_risk(store, found):
    """Lets a command's class follow what its runs really do. `found`: the stored turns as `predict.events` gives them.

    A worse run raises the class at once and withdraws the opt-in. Only an edit can ever lower it: the edit itself
    makes the command R2, since nothing is known of the new text, and its first runs then say what it is. Only runs of
    the command itself say that. The same request made in other words shows what Claude does without it.
    """
    from core.predict import is_run_of  # it imports this module
    for command in active(store):
        since = command.get("edited", 0)
        own = [e for e in found if e.ts > since and is_run_of(e.turn, command)]
        seen = own if command.get("unproven") else own + [e for e in found if e.ts > since and e.symbol == command["id"]]
        # A run that was cut off or corrected shows only a part of what the command does.
        whole = [e for e in seen if not (command.get("unproven") and e.turn["corrected"])]
        runs = [r for r in (json.loads(e.turn["trace_json"]) for e in whole) if r]
        if not runs:
            continue
        worst, by = risk.of_runs(runs)
        if command.get("unproven"):
            if len(runs) >= RUNS_AFTER_EDIT and not command.get("unseen"):
                with store.write():
                    store.run("UPDATE commands SET risk=? WHERE id=?", worst, command["id"])
                    set_record(store, command["id"], risk_by=by, unproven=False)
        elif risk.ORDER[worst] > risk.ORDER.get(command["risk"], 2):
            with store.write():
                store.run("UPDATE commands SET risk=?, opted_in=0 WHERE id=?", worst, command["id"])
                set_record(store, command["id"], risk_by=by)
                notify(store, f"{command['name']} is now {worst}, because a run used {by}.")


def demote(store, command_id, why):
    """Ends auto mode for a command: prefill at most, no opt-in, and a track record that starts over. Tells the person."""
    command = get(store, command_id)
    with store.write():
        store.run("UPDATE commands SET level=MIN(level, ?), opted_in=0 WHERE id=?", L2, command_id)
        set_record(store, command_id, demoted=time.time())
        notify(store, f"{command['name']} is back at prefill: {why}.")


def notify(store, text):
    """Something the person should hear of, kept until the next turn can show it."""
    with store.write():
        store.set_meta("notices", (store.get_meta("notices") or [])[-9:] + [text])


def take_notices(store):
    with store.write():
        found = store.get_meta("notices") or []
        if found:
            store.set_meta("notices", [])
    return found


def snooze(store, command_id, days=7):
    """Neither predicted nor offered for some days. It still runs by name."""
    command = get(store, command_id)
    if command["status"] != ACTIVE or not 0 < days <= 365:
        raise Refused("Only a command in the library can be snoozed, for 1 to 365 days.")
    set_record(store, command_id, snoozed_until=time.time() + days * DAY)
    return get(store, command_id)


def retire(store, command_id, config=None):
    """Takes a command out of use but keeps it in the library, where `restore` finds it."""
    return _move(store, command_id, ACTIVE, RETIRED, "Retire", config)


def restore(store, command_id, config=None):
    """Brings a retired command back, as a suggestion and no more."""
    return _move(store, command_id, RETIRED, ACTIVE, "Restore", config)


def _move(store, command_id, status, to, verb, config):
    sync(store, config)
    command, where = get(store, command_id), home(store, config)
    if command["status"] != status:
        raise Refused(f"{command['name']} is not {status}.")
    if command["scope"] == PROJECT:
        raise Refused(f"{command['name']} belongs to its repository: delete {Path(command['path']).parent} there instead.")
    old = where / ("skills" if status == ACTIVE else "retired") / command["name"]
    new = where / ("retired" if status == ACTIVE else "skills") / command["name"]
    if new.exists():
        raise Refused(f"There is another {command['name']} at {new}.")
    with store.write():
        made = not new.parent.exists()
        new.parent.mkdir(parents=True, exist_ok=True)
        try:
            _git(where, "mv", "--", str(old.relative_to(where)), str(new.relative_to(where)))
            _git(where, "commit", "-q", "-m", f"{verb} {command['name']}", "--", str(old.relative_to(where)), str(new.relative_to(where)))
        except Refused:
            # Nothing of a move that did not happen may stay: an empty folder here would not be a library to `ensure`.
            if new.exists() and not old.exists():
                _git(where, "mv", "--", str(new.relative_to(where)), str(old.relative_to(where)), check=False)
            _git(where, "reset", "-q", check=False)
            if made:
                try:
                    new.parent.rmdir()
                except OSError:
                    pass
            raise
        store.run("UPDATE commands SET status=?, path=?, level=?, opted_in=0 WHERE id=?", to, str(new / "SKILL.md"), L1, command_id)
        set_record(store, command_id, snoozed_until=0, **({"restored": time.time()} if to == ACTIVE else {}))
    return get(store, command_id)


def register(config=None, run=subprocess.run, where=None):
    """Installs the library as a plugin of Claude Code, once for each folder it is in, through its own command line."""
    where = where or folder(config)
    ensure(where)
    for step in (["marketplace", "add", str(where)], ["install", f"{PLUGIN}@{PLUGIN}"]):
        try:
            done = run(["claude", "plugin", *step], capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.SubprocessError) as e:
            raise Refused(f"Claude Code's command line could not be run: {type(e).__name__}.") from None
        if done.returncode and "already" not in (done.stdout + done.stderr).lower():
            raise Refused(f"claude plugin {' '.join(step)} failed: {(done.stderr or done.stdout).strip()[:300]}")
    return where


def add_arguments(sub):
    p = sub.add_parser("accept", help="put a draft into the library")
    p.add_argument("cluster", type=int)
    p.add_argument("--name")
    p.add_argument("--scope", choices=(USER, PROJECT), default=USER)
    p.add_argument("--repo", default="", help="the repository, for --scope project")
    p.set_defaults(run=answering(lambda store, a: accept(store, a.cluster, a.scope, a.repo, a.name)))
    p = sub.add_parser("dismiss", help="stop offering a cluster")
    p.add_argument("cluster", type=int)
    p.set_defaults(run=answering(lambda store, a: dismiss(store, a.cluster)))
    p = sub.add_parser("remove", help="take a command out of the library")
    p.add_argument("command", type=int)
    p.set_defaults(run=answering(lambda store, a: remove(store, a.command)))
    p = sub.add_parser("level", help="what may happen when the command is predicted: " + ", ".join(f"{n} {name}" for n, name in enumerate(LEVEL_NAMES)))
    p.add_argument("command", type=int)
    p.add_argument("level", type=int)
    p.set_defaults(run=answering(lambda store, a: set_level(store, a.command, a.level)))
    p = sub.add_parser("arm", help="let a command run by itself when predicted: level 3 with a countdown, 4 at once")
    p.add_argument("command", type=int)
    p.add_argument("level", type=int)
    p.add_argument("--repo", default="", help="the repository whose track record counts")
    p.set_defaults(run=answering(_arm))
    p = sub.add_parser("snooze", help="do not offer a command for some days")
    p.add_argument("command", type=int)
    p.add_argument("--days", type=int, default=7)
    p.set_defaults(run=answering(lambda store, a: snooze(store, a.command, a.days)))
    for name, act, about in (("retire", retire, "take a command out of use, and keep it"), ("restore", restore, "bring a retired command back")):
        p = sub.add_parser(name, help=about)
        p.add_argument("command", type=int)
        p.set_defaults(run=answering(lambda store, a, act=act: act(store, a.command)))
    p = sub.add_parser("register", help="install the library as a plugin, once")
    p.set_defaults(run=answering(_register))


def _arm(store, args):
    from core.auto import only_a_person  # it imports this module
    only_a_person()
    return arm(store, args.command, args.level, args.repo)


def _register(store, _):
    where = register(where=home(store))
    store.set_meta("registered", str(where))
    return {"library": str(where)}


def dismiss(store, cluster_id):
    with store.write():
        if not store.run("UPDATE clusters SET status='dismissed' WHERE id=? AND status IN ('candidate','open')", cluster_id).rowcount:
            raise Refused(f"There is no draft {cluster_id}.")
        store.run("DELETE FROM drafts WHERE cluster_id=?", cluster_id)
    return {"dismissed": cluster_id}


def answering(act):
    """Runs a verb and prints `{ok, result}`, or `{ok, error}` when it is refused."""
    def run(args):
        from core.store import Store
        with Store() as store:
            try:
                print(json.dumps({"ok": True, "result": act(store, args)}, ensure_ascii=False))
                return 0
            except Refused as e:
                print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
                return 1
    return run
