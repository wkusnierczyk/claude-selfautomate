"""Finds what stays and what varies in a cluster's prompts, and reads the varying parts back out of a new one.

Works on telling words only: "please" or "the" neither belong to a template nor count as a difference.
"""
import re
from collections import Counter, namedtuple
from dataclasses import dataclass, field

from core.cluster import _FILLER_STEMS, stem
from core.normalise import _NOT_A_PATH, _VARYING, _WORD

# key: the word's stem, or `_path` and the like. kind: the placeholder's type, '' for a word.
Token = namedtuple("Token", "key kind raw start end")


def tokens(prompt):
    """The telling tokens of a (masked) prompt, in order."""
    out, at = [], 0

    def take_words(end):
        for m in _WORD.finditer(prompt, at, end):
            key = stem(m.group(0).lower())
            if key not in _FILLER_STEMS:
                out.append(Token(key, "", m.group(0), m.start(), m.end()))

    for m in _VARYING.finditer(prompt):
        if m.lastgroup == "path" and _NOT_A_PATH.match(m.group(0)):
            continue
        take_words(m.start())
        out.append(Token("_" + m.lastgroup, m.lastgroup, m.group(0), m.start(), m.end()))
        at = m.end()
    take_words(len(prompt))
    return out


def _align(a, b):
    """Pairs of indices of the longest common subsequence of two key lists."""
    n, m = len(a), len(b)
    best = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            best[i][j] = best[i + 1][j + 1] + 1 if a[i] == b[j] else max(best[i + 1][j], best[i][j + 1])
    pairs, i, j = [], 0, 0
    while i < n and j < m:
        if a[i] == b[j]:
            pairs.append((i, j))
            i, j = i + 1, j + 1
        elif best[i + 1][j] >= best[i][j + 1]:
            i += 1
        else:
            j += 1
    return pairs


@dataclass
class Template:
    """`parts` in order: {"key", "raw"} for what stays, {"param", "type"} for what varies. `text` has {name} in its place."""
    text: str
    parts: list
    params: list = field(default_factory=list)  # [{"name", "type", "examples"}]

    def fill(self, args):
        """The request with these arguments, in the order of `params`."""
        values = {p["name"]: a for p, a in zip(self.params, args)}
        return re.sub(r"\{(\w+)\}", lambda m: values.get(m.group(1), m.group(0)), self.text)

    def read(self, prompt):
        """(arguments, words the template does not cover) of a prompt, or None when something it needs is missing.

        Word order does not matter for what stays; typed parameters are taken in order.
        """
        found = tokens(prompt)
        used, where = set(), {}
        for n, part in enumerate(self.parts):
            if part.get("type") == "text":
                continue
            for i, token in enumerate(found):
                if i not in used and token.key == (part.get("key") or "_" + part["type"]) and (
                        "param" in part or token.kind in ("", "paste") or token.raw == part["raw"]):
                    used.add(i)
                    where[n] = i
                    break
            else:
                return None
        args = []
        for n, part in enumerate(self.parts):
            if "param" not in part:
                continue
            if part["type"] != "text":
                args.append(found[where[n]].raw)
                continue
            low = where.get(n - 1, -1)
            high = where.get(n + 1, len(found))
            span = [i for i in range(low + 1, high) if i not in used]
            if not span:
                return None
            used.update(span)
            args.append(prompt[found[span[0]].start:found[span[-1]].end])
        return args, [t.raw for i, t in enumerate(found) if i not in used]

    def as_dict(self):
        return {"text": self.text, "parts": self.parts, "params": self.params}

    @classmethod
    def from_dict(cls, d):
        return cls(d["text"], d["parts"], d["params"])


def learn(prompts):
    """The template most of these prompts share, or None when they have none.

    None is an answer, not a failure: "try that again" and "same for the other file" repeat an act, not a form.
    """
    samples = [(p, tokens(p)) for p in prompts]
    samples = [(p, t) for p, t in samples if t]
    if len(samples) < 2:
        return None
    keys = [[t.key for t in found] for _, found in samples]
    share = [[len(_align(a, b)) / max(len(a), len(b)) for b in keys] for a in keys]
    centre = max(range(len(samples)), key=lambda i: (sum(share[i]), -len(keys[i])))
    members = [i for i in range(len(samples)) if share[centre][i] >= 0.5]
    if len(members) < 2 or len(members) * 2 < len(prompts):
        return None
    common = keys[centre]
    for i in members:
        common = [common[a] for a, _ in _align(common, keys[i])]
    if not any(not k.startswith("_") for k in common):
        return None

    # Where each common key sits in each member, and what lies between.
    places = {i: [b for _, b in _align(common, keys[i])] for i in members}
    gaps = {i: [_between(places[i], g, len(keys[i])) for g in range(len(common) + 1)] for i in members}
    free = {g for g in range(len(common) + 1) if sum(1 for i in members if gaps[i][g]) * 2 > len(members)}

    # The text comes from the member with the fewest words of its own, the shortest of those.
    model = min((i for i in members if all(gaps[i][g] for g in free)), default=None,
                key=lambda i: (sum(len(gaps[i][g]) for g in range(len(common) + 1) if g not in free), len(samples[i][0])))
    if model is None:
        return None
    prompt, found = samples[model]
    parts, params, spans, names = [], [], [], Counter()

    def param(kind, values, start, end):
        names[kind] += 1
        name = kind if names[kind] == 1 else f"{kind}{names[kind]}"
        parts.append({"param": name, "type": kind})
        params.append({"name": name, "type": kind, "examples": list(dict.fromkeys(values))[:3]})
        spans.append((start, end, "{" + name + "}"))

    for g in range(len(common) + 1):
        if g in free:
            values = [samples[i][0][samples[i][1][gaps[i][g][0]].start:samples[i][1][gaps[i][g][-1]].end] for i in members if gaps[i][g]]
            param("text", values, found[gaps[model][g][0]].start, found[gaps[model][g][-1]].end)
        if g < len(common):
            token = found[places[model][g]]
            values = [samples[i][1][places[i][g]].raw for i in members]
            if token.kind and token.kind != "paste" and len(set(values)) > 1:
                param(token.kind, values, token.start, token.end)
            else:
                parts.append({"key": token.key, "raw": token.raw if token.kind != "paste" else ""})
                if token.kind == "paste":
                    spans.append((token.start, token.end, "(pasted text)"))
    text = prompt
    for start, end, name in reversed(spans):
        text = text[:start] + name + text[end:]
    return Template(" ".join(text.split()), parts, params)


def _between(places, g, n):
    low = places[g - 1] + 1 if g else 0
    high = places[g] if g < len(places) else n
    return list(range(low, high))
