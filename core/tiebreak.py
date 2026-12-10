"""Layer 2: when two commands are about equally likely, a forked model request may say which. It can suggest, never arm.

The core decides whether to ask and what the answer may be; the mod only carries the question. An answer counts only
for the question on record, only once, and only when it names one of the two.
"""
import re

from core import library, policy

FLOOR, MARGIN = 0.2, 0.15   # both at least this likely, and no further apart than this
SHARE, WINDOW = 0.1, 100    # asked on at most this share of the last so many predictions


def question(store, config, found):
    """{"prediction", "prompt"} to put to the model after this guess, or None. Asking is written down before it happens."""
    if config["tie_breaker"] is not True or config["predictions"] != "show" or not found or not found["others"]:
        return None
    first, (second, q) = found["p"], found["others"][0]
    if first >= config["show_at"] or q < FLOOR or first - q > MARGIN or first + q < config["show_at"]:
        return None
    asked = store.one("SELECT COUNT(*) AS n, COALESCE(SUM(shown_as='tie' OR layer=2),0) AS k FROM "
                      "(SELECT shown_as, layer FROM predictions ORDER BY id DESC LIMIT ?)", WINDOW)
    if asked["k"] + 1 > SHARE * asked["n"]:
        return None
    commands = [library.get(store, c) for c in (found["command"], second)]
    if any(library.level_now(c) < policy.L1 for c in commands):
        return None
    with store.write():
        store.run("UPDATE predictions SET shown_as='tie' WHERE id=?", found["id"])
        store.set_meta("tie", {"prediction": found["id"], "commands": [c["id"] for c in commands], "p": round(first + q, 3)})
    listed = "\n".join(f"{c['id']}: {c['name']}. {c['summary']}" for c in commands)
    return {"prediction": found["id"], "prompt": (
        "[selfautomate: a side question, not shown to the user. Use no tools and do not think it over.]\n"
        "Which of these commands of theirs is the user most likely to want next?\n\n"
        f"{listed}\n\nAnswer with its number alone, or with the word none.")}


def answer(store, config, prediction, text):
    """The suggestion the model's answer comes to, in the snapshot's shape, or None."""
    tie = store.get_meta("tie")
    if not tie or tie["prediction"] != prediction:
        return None
    store.set_meta("tie", None)  # one answer for each question
    m = re.fullmatch(r"\s*(\d{1,9})\s*\.?\s*", text)
    if not m or int(m.group(1)) not in tie["commands"]:
        return None
    command = library.get(store, int(m.group(1)))
    # What the two had together: were the model always right, that is how often one of them would come next.
    found = {"id": prediction, "command": command["id"], "p": tie["p"], "layer": 2, "reason": "the model's choice of two"}
    action = policy.decide(found, {**command, "level": library.level_now(command)}, policy.State(idle=True), policy.Rules.of(config))
    if action == policy.NONE or command["status"] != library.ACTIVE:
        return None
    store.run("UPDATE predictions SET cmd_id=?, p=?, layer=2, shown_as=?, reason=? WHERE id=? AND outcome=''",
              command["id"], tie["p"], action, found["reason"], prediction)
    return {**found, "action": action}
