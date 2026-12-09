"""Splits a shell command line into its simple commands, and names each by a template.

Not a shell: just enough to say which programs a command runs, without keeping their arguments. What it
cannot follow it reports as unparsed (`None`), so that a caller judging risk can refuse rather than guess.
"""
import re
from collections import namedtuple

# argv: the words, quotes removed. writes: the targets of its output redirections. nested: it ran inside $(…) or `…`.
# dynamic: a word or target held an expansion, so its final text is unknown: QUOTED when each is still one word,
# SPLIT when it may become any number of words.
QUOTED, SPLIT = 1, 2
Simple = namedtuple("Simple", "argv writes nested dynamic")

_KEYWORDS = {"if", "then", "else", "elif", "while", "until", "do", "!", "{", "time", "coproc"}
_CLOSERS = {"fi", "done", "}", "esac"}
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\+?=")
_HEREDOC = re.compile(r"<<-?\s*(?:'([^'\n]+)'|\"([^\"\n]+)\"|\\?([A-Za-z_][\w.-]*))")


class _Unparsed(Exception):
    pass


def _closing_paren(text, start):
    """The index of the `)` that closes the `(` before `start`."""
    depth, i, quote = 1, start, ""
    while i < len(text):
        c = text[i]
        if quote:
            if c == "\\" and quote == '"':
                i += 1
            elif c == quote:
                quote = ""
        elif c in "'\"":
            quote = c
        elif c == "\\":
            i += 1
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise _Unparsed("unclosed (")


def _drop_heredocs(text):
    """The text without heredoc bodies, and whether any body is expanded by the shell."""
    out, pending, expands = [], [], False
    for line in text.split("\n"):
        if pending:
            if line.strip() == pending[0][0]:
                pending.pop(0)
            elif pending[0][1] and ("$(" in line or "`" in line):
                expands = True
            continue
        if "<<" in line and "<<<" not in line:
            for m in _HEREDOC.finditer(line):
                pending.append((m.group(1) or m.group(2) or m.group(3), m.group(3) is not None))
            line = _HEREDOC.sub(" ", line)
        out.append(line)
    if pending:
        raise _Unparsed("unclosed heredoc")
    return "\n".join(out), expands


def _scan(text, nested, found):
    argv, writes, word = [], [], None
    dynamic = 0
    target = None  # "write", "read" or "dup" while the next word is a redirection's target

    def end_word():
        nonlocal word, target
        if word is None:
            return
        if target == "write":
            writes.append(word)
        elif target is None:
            argv.append(word)
        word = target = None

    def end_command():
        nonlocal argv, writes, dynamic
        end_word()
        if argv or writes:
            found.append(Simple(argv, writes, nested, dynamic))
        argv, writes, dynamic = [], [], 0

    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "\\":
            if i + 1 < n and text[i + 1] != "\n":
                word = (word or "") + text[i + 1]
            i += 2
            continue
        if c == "'":
            end = text.find("'", i + 1)
            if end < 0:
                raise _Unparsed("unclosed quote")
            word = (word or "") + text[i + 1:end]
            i = end + 1
            continue
        if c == '"':
            word = word or ""
            i += 1
            while i < n and text[i] != '"':
                if text[i] == "\\" and i + 1 < n:
                    word += text[i + 1]
                    i += 2
                elif text.startswith("$(", i) and not text.startswith("$((", i):
                    end = _closing_paren(text, i + 2)
                    _scan(text[i + 2:end], True, found)
                    word, dynamic, i = word + "$()", max(dynamic, QUOTED), end + 1
                elif text[i] == "`":
                    end = text.find("`", i + 1)
                    if end < 0:
                        raise _Unparsed("unclosed backquote")
                    _scan(text[i + 1:end], True, found)
                    word, dynamic, i = word + "$()", max(dynamic, QUOTED), end + 1
                else:
                    if text[i] == "$":
                        dynamic = max(dynamic, QUOTED)
                    word += text[i]
                    i += 1
            if i >= n:
                raise _Unparsed("unclosed quote")
            i += 1
            continue
        if text.startswith("$((", i):
            end = text.find("))", i)
            if end < 0:
                raise _Unparsed("unclosed arithmetic")
            word, dynamic, i = (word or "") + "0", SPLIT, end + 2
            continue
        if text.startswith(("$(", "<(", ">("), i):
            end = _closing_paren(text, i + 2)
            _scan(text[i + 2:end], True, found)
            word, dynamic, i = (word or "") + "$()", SPLIT, end + 1
            continue
        if c == "`":
            end = text.find("`", i + 1)
            if end < 0:
                raise _Unparsed("unclosed backquote")
            _scan(text[i + 1:end], True, found)
            word, dynamic, i = (word or "") + "$()", SPLIT, end + 1
            continue
        if c == "$":
            dynamic = SPLIT
        if c == "#" and word is None:
            end = text.find("\n", i)
            i = n if end < 0 else end
            continue
        if c in "<>" or (c == "&" and text.startswith("&>", i)):
            if word is not None and word.isdigit():
                word = None  # the file descriptor, as in 2>
            end_word()
            m = re.compile(r"&>>?|>>|>\||>&|<>|<<<|<&|>|<").match(text, i)
            op = m.group(0)
            target = "write" if op in ("&>", "&>>", ">>", ">|", ">", "<>") else "dup" if op == ">&" else "read"
            i = m.end()
            if op == ">&":
                m = re.compile(r"\s*(\d+|-)").match(text, i)
                if m:
                    target, i = None, m.end()
                else:
                    target = "write"
            continue
        if c in ";&|\n()":
            end_command()
            i += 1
            continue
        if c in " \t\r":
            end_word()
            i += 1
            continue
        word = (word or "") + c
        i += 1
    end_command()


def parse(command):
    """The simple commands of a command line, in order; None when it cannot be followed."""
    found = []
    try:
        text, expands = _drop_heredocs(command)
        if expands:
            return None
        _scan(text, False, found)
    except (_Unparsed, RecursionError):
        return None
    out = []
    for simple in found:
        argv = list(simple.argv)
        while argv and argv[0] in _KEYWORDS:
            argv.pop(0)
        if argv and argv[0] in ("for", "case", "select", "function"):
            if argv[0] == "function":
                return None
            argv = []
        if argv and argv[0] in _CLOSERS:
            argv = []
        if argv or simple.writes:
            out.append(simple._replace(argv=argv))
    return out


# Programs that run another one: what to skip to reach it. Values are the options that take an argument.
_WRAPPERS = {
    "sudo": {"-u", "-g"}, "env": {"-u", "-C", "-S"}, "nohup": set(), "nice": {"-n"}, "command": set(),
    "exec": set(), "timeout": {"-s", "-k"}, "gtimeout": {"-s", "-k"}, "stdbuf": {"-o", "-e", "-i"},
    "caffeinate": {"-t", "-w"}, "npx": {"-p", "--package"}, "bunx": set(), "uvx": {"--from", "--with"},
}
_RUNNERS = {"uv": "run", "poetry": "run", "pipenv": "run", "pdm": "run", "hatch": "run", "bundle": "exec"}

# Programs whose first word names what they do, and their options that take an argument before it.
_VERBS = {
    "git": {"-C", "-c", "--git-dir", "--work-tree"}, "gh": {"-R", "--repo"}, "npm": {"--prefix", "-w"},
    "pnpm": {"-C", "--filter"}, "yarn": {"--cwd"}, "bun": set(), "docker": set(), "podman": set(),
    "kubectl": {"-n", "--namespace", "--context"}, "cargo": set(), "go": set(), "make": {"-C", "-f", "-j"},
    "just": set(), "brew": set(), "pip": set(), "pip3": set(), "uv": set(), "poetry": set(), "terraform": set(),
    "aws": {"--profile", "--region"}, "gcloud": {"--project"}, "systemctl": set(), "launchctl": set(),
    "claude": set(), "wrangler": set(), "gradle": set(), "gradlew": set(), "mvn": set(), "adb": {"-s"},
    "dotnet": set(), "swift": set(), "flutter": set(), "heroku": {"-a"}, "fly": set(), "vercel": set(),
}
_TWO_VERBS = {"gh", "aws", "gcloud"}
_THEN_NAME = {("npm", "run"), ("pnpm", "run"), ("yarn", "run"), ("bun", "run"), ("docker", "compose")}


def unwrap(argv):
    """The argv of the program that really runs: without assignments and wrappers such as `uv run`."""
    argv = list(argv)
    while argv:
        if _ASSIGNMENT.match(argv[0]):
            argv.pop(0)
            continue
        name = argv[0].rsplit("/", 1)[-1]
        if name in _WRAPPERS:
            takes = _WRAPPERS[name]
            rest = argv[1:]
            while rest and (rest[0].startswith("-") or _ASSIGNMENT.match(rest[0])):
                rest = rest[2:] if rest[0] in takes else rest[1:]
            if name in ("timeout", "gtimeout") and rest:
                rest = rest[1:]
            if not rest:
                return argv
            argv = rest
            continue
        if name in _RUNNERS and len(argv) > 2 and argv[1] == _RUNNERS[name]:
            rest = argv[2:]
            while rest and rest[0].startswith("-"):
                rest = rest[2:] if rest[0] in ("--with", "--extra", "--group", "-p", "--python") else rest[1:]
            if not rest:
                return argv
            argv = rest
            continue
        if re.match(r"^python[\d.]*$", name) and len(argv) > 2 and argv[1] == "-m":
            argv = argv[2:]
            continue
        return argv
    return argv


def template(argv):
    """A short name for what a simple command does: `uv run pytest -k foo` is `pytest`; '' for none."""
    argv = unwrap(argv)
    if not argv:
        return ""
    name = argv[0].rsplit("/", 1)[-1]
    if not re.match(r"^[\w.+@:-]+$", name) or "$()" in name:
        return "?"
    if re.match(r"^python[\d.]*$", name):
        name = "python"
    if name not in _VERBS:
        return name
    takes, words, rest = _VERBS[name], [name], argv[1:]
    want = 2 if name in _TWO_VERBS else 1
    while rest and len(words) <= want:
        if rest[0].startswith("-"):
            rest = rest[2:] if rest[0] in takes else rest[1:]
            continue
        if not re.match(r"^[\w.:-]+$", rest[0]):
            break  # a path or an expansion: an argument, not a verb
        words.append(rest[0])
        rest = rest[1:]
        if tuple(words) in _THEN_NAME:
            want = 2
    return " ".join(words)
