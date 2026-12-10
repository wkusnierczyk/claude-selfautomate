"""Auto mode's switch, its list of repositories, and the last check before a command runs by itself.

The switch is off until the person turns it on, and turning it off stops every run at once, in every session: each
run asks here first, and what is read here is never cached.
"""
import os
import time

from core import config as settings
from core import capture, library, policy, predict
from core.library import Refused
from core.store import Store

# Modes in which something still stands between a command and what it does: the person, a rule or the classifier.
# Any other, and any unknown one, counts as bypassed.
GUARDED_MODES = frozenset({"default", "manual", "plan", "acceptEdits", "auto", "dontAsk"})
PERSON = "person"
WHY = {"cancelled": "you cancelled it", "interrupted": "you interrupted it"}
STALE = 15 * 60  # seconds after which a prediction says nothing about now


def switch(store):
    found = store.get_meta("auto")
    if not isinstance(found, dict) or not isinstance(found.get("repos"), list):
        return {"on": False, "repos": []}
    return {"on": found.get("on") is True, "repos": [r for r in found["repos"] if isinstance(r, str) and r]}


def turn_on(store, repo):
    """Turns auto mode on, and allows it in this repository."""
    if not repo:
        raise Refused("Auto mode is allowed one repository at a time, and this folder is in none.")
    with store.write():
        found = switch(store)
        store.set_meta("auto", {"on": True, "repos": sorted({*found["repos"], repo})})
    return switch(store)


def turn_off(store):
    """The kill switch. The repositories stay on the list for when it is turned on again."""
    with store.write():
        store.set_meta("auto", {**switch(store), "on": False})
    return switch(store)


def forbid(store, repo):
    with store.write():
        found = switch(store)
        store.set_meta("auto", {**found, "repos": [r for r in found["repos"] if r != repo]})
    return switch(store)


def state(store, repo, mode, by, ran=False, idle=True):
    """The session as the policy sees it. What the mod left out forbids."""
    found = switch(store)
    return policy.State(idle=idle, auto_on=found["on"], repo_allowed=bool(repo) and repo in found["repos"],
                        permissions_bypassed=mode not in GUARDED_MODES, auto_ran_this_turn=bool(ran), turn_was_auto=by != PERSON)


def confirm(store, prediction, repo, mode, by, config, tree=""):
    """The command to run for a prediction, decided anew from what holds now; refuses otherwise. Says yes once.

    `tree`: the root of the work tree the session is in, which for a project command holds the file it would load.
    """
    library.sync(store, config)  # a file changed since the prediction disarms its command here
    with store.write():
        row = store.one("SELECT * FROM predictions WHERE id=?", prediction)
        if not row or row["ran"] or row["outcome"] or row["shown_as"] not in (policy.COUNTDOWN, policy.IMMEDIATE):
            raise Refused("That prediction is settled.")
        newest = store.one("SELECT MAX(id) FROM predictions WHERE session=?", row["session"])[0]
        if newest != row["id"] or not 0 <= time.time() - row["shown"] <= STALE or row["repo"] != repo:
            raise Refused("That prediction is out of date.")
        command = library.standing(store, library.get(store, row["cmd_id"]), repo, config)
        if command["status"] != library.ACTIVE or command["scope"] == library.PROJECT and command["repo"] != repo:
            raise Refused(f"{command['name']} is not in the library here.")
        if not library.is_same_in(command, tree):
            raise Refused(f"{command['name']} is another file in this work tree than the one you accepted.")
        action = policy.decide({"p": row["p"], "layer": row["layer"]}, command, state(store, repo, mode, by), policy.Rules.of(config))
        if action not in (policy.COUNTDOWN, policy.IMMEDIATE):
            raise Refused(f"{command['name']} may not run by itself now.")
        if action == policy.COUNTDOWN and row["shown_as"] == policy.IMMEDIATE:
            raise Refused(f"{command['name']} needs its countdown.")
        if (command["template"] or {}).get("params"):
            raise Refused(f"{command['name']} needs its parameters from you.")
        store.run("UPDATE predictions SET ran=? WHERE id=?", time.time(), prediction)
    return {"name": command["name"], "invocation": library.invocation(command)}


def only_a_person(environ=None):
    """Refuses a call made from inside a session's own tools, where a model types the commands.

    A hurdle, not a wall: whoever can run any program as this person can also write to the store.
    """
    if (os.environ if environ is None else environ).get("CLAUDECODE"):
        raise Refused("Only a person can allow this: use /selfautomate in the session.")


def describe(store, repo):
    found = switch(store)
    if not found["on"]:
        return "Auto mode is off. Nothing runs by itself."
    here = "It is allowed in this repository." if repo in found["repos"] else "It is not allowed in this repository."
    return f"Auto mode is on. {here} Allowed in: {', '.join(found['repos']) or 'none'}."


def add_arguments(sub):
    p = sub.add_parser("auto", help="auto mode: on (and allow this repository), off (everywhere, at once), forbid (this repository), status")
    p.add_argument("word", choices=("on", "off", "forbid", "status"))
    p.add_argument("--repo", default="")
    p.set_defaults(run=_auto)
    p = sub.add_parser("confirm", help="the last check before a command runs by itself")
    p.add_argument("prediction", type=int)
    p.add_argument("--repo", default="")
    p.add_argument("--mode", default="", help="the session's permission mode")
    p.add_argument("--by", default="", help="who started the turn that led here: person or auto")
    p.add_argument("--cwd", default="", help="where the session is")
    p.set_defaults(run=library.answering(lambda store, a: confirm(
        store, a.prediction, a.repo, a.mode, a.by, settings.load(), capture.tree_root(a.cwd, "") if a.cwd else "")))
    p = sub.add_parser("reject", help="the person turned down a run by itself: its command goes back to prefill")
    p.add_argument("prediction", type=int)
    p.add_argument("why", choices=tuple(WHY))
    p.set_defaults(run=library.answering(lambda store, a: {"demoted": predict.reject(store, a.prediction, WHY[a.why])}))


def _auto(args):
    with Store() as store:
        try:
            if args.word == "on":
                only_a_person()
                turn_on(store, args.repo)
            elif args.word == "off":
                turn_off(store)
            elif args.word == "forbid":
                forbid(store, args.repo)
        except Refused as e:
            print(e)
            return 1
        print(describe(store, args.repo))
    return 0
