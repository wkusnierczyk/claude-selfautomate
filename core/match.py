"""Whether a typed request is one a library command covers, and with which arguments.

Offering the wrong command costs trust, missing one costs nothing, so every doubt is a no: a word the command does not
cover, a word that turns the request round, a question where the command's own requests were none.
"""
import json
import sys

from core import config as settings
from core import library, risk, slots
from core.cluster import cosine, stem, vector
from core.normalise import mask, normalise, words

OFFER = 0.7        # least similarity to the command's own wording
UNASKED = 0.9      # and least similarity to run a read-only command without asking, where the person turned that on
LONGEST = 500      # characters; a longer prompt says more than a command covers
# Words that change what is asked. One of them counts as covered only where the command's own requests use it.
_TURNS = frozenset(stem(w) for w in """
no not never none dont don't doesn't didn't can't cannot won't shouldn't without except unless instead stop wait hold cancel abort undo
if when whenever while until before after later soon tomorrow once but how why what who which where whether did was were should could
would again only also first then
""".split())


def cues(template):
    """What a prompt must contain, in lower case, for the template to read it: the mod's test before it asks the core."""
    return [p["key"] if not p["key"].startswith("_") else p["raw"].lower() for p in template["parts"] if "key" in p and (p["raw"] or not p["key"].startswith("_"))]


def find(store, prompt, repo="", config=None):
    """The best command for a typed prompt: {"id", "name", "invocation", "args", "score", "risk", "unasked"}, or None."""
    config = config or settings.load()
    if not prompt.strip() or len(prompt) > LONGEST or prompt.lstrip().startswith(("/", "!", "#", "@")) or mask(prompt) != prompt:
        return None
    normal = normalise(prompt)
    if "<paste>" in normal.text:
        return None
    turned = {stem(w) for w in words(normal.text)} & _TURNS
    asks = prompt.rstrip().endswith("?")
    best = None
    for command in library.active(store):
        if not command["template"] or library.level_now(command) < 1 or command["scope"] == library.PROJECT and command["repo"] != repo:
            continue
        template = slots.Template.from_dict(command["template"])
        read = template.read(prompt)
        if not read or read[1]:
            continue
        args, own = read[0], command["samples"]
        if turned - {stem(w) for s in own for w in words(normalise(s).text)} or asks and not any(s.rstrip().endswith("?") for s in own):
            continue
        # Against the command's own form with these same arguments, so that what is compared is the wording alone.
        score = cosine(vector(normal.text), vector(normalise(template.fill(args)).text))
        if score >= OFFER and (best is None or (score, len(args)) > (best["score"], len(best["args"]))):
            best = {"id": command["id"], "name": command["name"], "risk": command["risk"], "args": args, "score": round(score, 3),
                    "invocation": library.invocation(command, args),
                    # An edited command is no longer what its runs were, so nothing says that it only reads.
                    "unasked": config["replace_unasked"] is True and command["risk"] == risk.R0 and score >= UNASKED and not command.get("edited")}
    return best


def add_arguments(sub):
    p = sub.add_parser("match", help="read {prompt, repo} from standard input, and print the command that covers the prompt, or null")
    p.set_defaults(run=_run)


def _run(_):
    from core.store import Store
    given = json.load(sys.stdin)
    with Store() as store:
        print(json.dumps(find(store, str(given.get("prompt", "")), str(given.get("repo", ""))), ensure_ascii=False))
    return 0
