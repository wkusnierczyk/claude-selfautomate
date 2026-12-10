"""Masks secrets, then replaces what varies in a prompt with typed placeholders.

`normalise` is the only way a prompt gets into the store. Masking comes first and covers the slot values too,
so a secret is gone before anything is written.
"""
import re
from dataclasses import dataclass, field

SECRET = "<secret>"

# Known token shapes. Each whole match becomes <secret>.
_TOKENS = re.compile("|".join([
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----|\Z)",
    r"\bsk-(?:ant-|proj-|live-|test-)?[A-Za-z0-9_-]{16,}",
    r"\b(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{10,}",
    r"\bgh[pousr]_[A-Za-z0-9]{20,}", r"\bgithub_pat_[A-Za-z0-9_]{20,}", r"\bglpat-[A-Za-z0-9_-]{16,}",
    r"\bxox[abeoprs]-[A-Za-z0-9-]{10,}", r"\bxapp-[A-Za-z0-9-]{10,}", r"hooks\.slack\.com/services/[A-Za-z0-9/]+",
    r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b", r"\bAIza[A-Za-z0-9_-]{30,}", r"\bya29\.[A-Za-z0-9_-]{20,}",
    r"\bnpm_[A-Za-z0-9]{30,}", r"\bpypi-[A-Za-z0-9_-]{30,}", r"\bhf_[A-Za-z0-9]{20,}", r"\bdop_v1_[a-f0-9]{40,}",
    r"\bSG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}", r"\bAGE-SECRET-KEY-[A-Z0-9]+",
    r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}(?:\.[A-Za-z0-9_-]*)?",
]), re.S)

# `name: value`, where the name says the value is secret. Only the value is masked.
_VALUE = r"""(?:"[^"\n]{4,}"|'[^'\n]{4,}'|[^\s"',;]{4,})"""
_AT_VALUE = re.compile(_VALUE)
_NAMED = re.compile(r"""(?<![A-Za-z0-9_-])([A-Za-z0-9_-]{1,200})["']?(?:\s{0,3}[=:]\s{0,3}|\s{1,3}is\s{1,3}(?=["']|\S{0,200}?\d))""")
_FLAG = re.compile(r"(?<![A-Za-z0-9_-])--?([A-Za-z][A-Za-z0-9_-]{0,60})(?:=|\s{1,3})")


def _is_telling(name, alone=()):
    """Whether a name says that its value is a secret: `DB_PASSWORD`, `PGPASSWORD`, `OPENAI_KEY`, but not `key` or `monkey`."""
    parts = [p for p in re.split(r"[_-]+", name.lower()) if p]
    return any(p.endswith(("password", "passwd", "passphrase", "passcode", "pass")) or p in ("pwd", "secret", "secrets", "token", "apikey", "credential", "credentials", "auth")
               or p in alone or p == "key" and n for n, p in enumerate(parts))


def _mask_named(text, pattern, alone=()):
    """Masks each value whose name tells. Walks from name to name, so its time grows with the text and no faster."""
    out, at = [], 0
    while True:
        m = pattern.search(text, at)
        if not m:
            return "".join(out) + text[at:]
        value = _AT_VALUE.match(text, m.end()) if _is_telling(m.group(1), alone) else None
        out.append(text[at:m.end()] + (SECRET if value else ""))
        at = value.end() if value else m.end()


# The same with no sign between them, where the value looks like one: "the password hunter2".
_BESIDE = re.compile(r"""(\b(?:password|passphrase|passwd|secret|token|api[ _-]?key)\s+)(?=["']?\S*\d)(?=["']?\S*[A-Za-z])""" + _VALUE, re.I)
# Programs that take a login or a password right after a short option.
_LOGIN = re.compile(r"(\b(?:curl|wget|http|https)\b[^\n|;]{0,300}?\s(?:-u|--user|-a)[ =]?)" + _VALUE, re.I)
_SHORT = re.compile(r"(\b(?:mysql|mysqldump|mariadb|mongosh?|psql|redis-cli|sshpass)\b[^\n|;]{0,300}?\s-[pa] ?)(?!\d+\b)" + _VALUE, re.I)
_BEARER = re.compile(r"(\b(?:bearer|basic|authorization:(?:\s*[a-z]+)?)\s+)([A-Za-z0-9+/._~=-]{12,})", re.I)
_URL_LOGIN = re.compile(r"(\b[a-z][a-z0-9+.-]*://)([^\s/@:]*:[^\s/@]+)@", re.I)
_URL_SECRET = re.compile(r"([?&#](?:[\w-]*(?:token|key|secret|sig|signature|password|auth|code)|k)=)([^\s&#]{4,})", re.I)
_BLOB = re.compile(r"(?<![A-Za-z0-9+/_-])[A-Za-z0-9+/_-]{32,}={0,2}(?![A-Za-z0-9+/_=-])")


def _random_looking(text):
    """A long run with upper and lower case and several digits, as keys have; not a path, a slug or a hex digest."""
    if re.fullmatch(r"[0-9a-fA-F]+", text) or re.fullmatch(r"[0-9a-f-]{36}", text):
        return False
    digits = sum(c.isdigit() for c in text)
    words = re.split(r"[/_-]", text)
    if max(len(w) for w in words) < 16:
        return False
    return digits >= 3 and any(c.islower() for c in text) and any(c.isupper() for c in text)


def mask(text):
    """The text with every secret it recognises replaced by <secret>."""
    text = _TOKENS.sub(SECRET, text)
    text = _URL_LOGIN.sub(lambda m: f"{m.group(1)}{SECRET}@", text)
    text = _URL_SECRET.sub(lambda m: m.group(1) + SECRET, text)
    text = _BEARER.sub(lambda m: m.group(1) + SECRET, text)
    for pattern in (_LOGIN, _SHORT):
        text = pattern.sub(lambda m: m.group(1) + SECRET, text)
    text = _mask_named(_mask_named(text, _FLAG, alone=("key", "otp")), _NAMED)
    text = _BESIDE.sub(lambda m: m.group(1) + SECRET, text)
    return _BLOB.sub(lambda m: SECRET if _random_looking(m.group(0)) else m.group(0), text)


# In order: an earlier one wins where two start at the same place.
_PLACEHOLDERS = [
    ("paste", r"```.*?(?:```|\Z)"),
    ("secret", r"<secret>"),
    ("url", r"\b(?:https?|ssh|git|ftp)://[^\s<>\"')\]]+|\bgit@[\w.-]+:[\w./-]+"),
    ("email", r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"),
    ("uuid", r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b"),
    ("issue", r"\b[\w.-]+/[\w.-]+#\d+\b|(?<![\w&])#\d+\b|\b[A-Z][A-Z0-9]+-\d+\b"),
    ("date", r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?)?\b"),
    ("version", r"\bv?\d+\.\d+(?:\.\d+)+(?:[-+][\w.]+)?\b|\bv\d+(?:\.\d+)*\b"),
    ("hash", r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,64}\b"),
    ("path", r"(?:~|\.{1,2})?/(?:[\w.@+-]+/)*[\w.@+*-]+/?|\b[\w.@+-]+(?:/[\w.@+*-]+)+/?|\b[\w.-]+/(?![^\s,;:)])"
             r"|\b[\w-]+\.(?:py|js|mjs|ts|tsx|jsx|json|ya?ml|toml|md|txt|csv|html?|css|sh|zsh|sql|go|rs|java|kts?|swift|c|h|cpp"
             r"|rb|php|xml|svg|png|jpe?g|pdf|docx|xlsx|lock|cfg|ini|conf|log|mc|jungle)\b"),
    ("int", r"(?<![\w.])\d+(?:[.,]\d+)?(?![\w])"),
]
_VARYING = re.compile("|".join(f"(?P<{name}>{pattern})" for name, pattern in _PLACEHOLDERS), re.S)
PLACEHOLDER = re.compile(r"<(?:" + "|".join(name for name, _ in _PLACEHOLDERS) + r")>")

# Words with a slash that are not paths.
_NOT_A_PATH = re.compile(r"^(?:and/or|either/or|he/she|s/he|yes/no|y/n|ci/cd|i/o|n/a|w/o|a/b|on/off|tcp/ip|read/write|input/output)$", re.I)


@dataclass
class Normal:
    text: str                                   # normalised, lower case, spaces folded
    masked: str                                 # as typed, with the secrets masked
    slots: list = field(default_factory=list)   # [(type, value), …] in order of appearance


def normalise(prompt, limit=2000):
    """The normal form of a prompt. Only its first `limit` characters count: the rest is usually pasted."""
    masked = mask(prompt[:4 * limit])[:limit]  # the cut comes far behind what is kept, so it leaves no half a secret there
    slots = []

    def replace(m):
        kind, value = m.lastgroup, m.group(0)
        if kind == "path" and _NOT_A_PATH.match(value):
            return value
        if kind != "paste":  # a fenced block is something to look at, not an argument
            slots.append((kind, value))
        return f"<{kind}>"

    text = _VARYING.sub(replace, masked)
    return Normal(re.sub(r"\s+", " ", text).strip().lower(), masked.strip(), slots)


_WORD = re.compile(r"<[a-z]+>|[^\W_]+(?:['’][^\W_]+)?")


def words(normal_text):
    return _WORD.findall(normal_text)


# Words that carry no request of their own. A prompt of nothing else answers Claude ("yes, go on") and asks for nothing.
FILLER = frozenset("""
a an and are as at be been but by can could did do does for from go had has have he her hers him his how i if in into is it
its just let me my now of on or our out please she should so some than that the their them then there these they this those to up
us was we were what when where which who why will with would you your yes no ok okay yep yeah sure thanks thank great good nice
try retry ping continue proceed ahead done next right fine lg lgtm cool perfect also again still too very really well hey hi hello stop wait
""".split())


def is_filler(normal_text):
    found = words(normal_text)
    return not any(w not in FILLER and not PLACEHOLDER.fullmatch(w) and not w.isdigit() and len(w) > 1 for w in found)
