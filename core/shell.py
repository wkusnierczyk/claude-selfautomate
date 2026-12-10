"""Splits a shell command line into its simple commands, and names each by a template.

Not a shell, and strict on purpose: what it returns is used to judge harm, so anything it does not follow with
certainty, in bash and in zsh alike, makes the whole line unparsed (`None`). A form left out here costs a command its
low risk class. A form followed wrongly would hide what a line does.
"""
import re
from collections import namedtuple

from core.normalise import mask

# How far the text of a simple command is known: all of it; a glob, which becomes names of files; an expansion in
# quotes, which stays one word; an expansion that can become any number of words.
KNOWN, GLOB, QUOTED, SPLIT = range(4)

# argv: the words, quotes removed. writes: the targets of its output redirections. nested: it ran inside $(…).
Simple = namedtuple("Simple", "argv writes nested dynamic")


class _Unparsed(Exception):
    pass


# Words that open a construct not followed here, at the start of a command.
_REFUSED = {"case", "esac", "select", "function", "coproc", "always", "[[", "((", "repeat", "foreach", "end", "{", "}", "in",
            "nocorrect", "noglob", "builtin", "exec", "eval", "."}
_LOOP_NAME = re.compile(r"^(?:[a-z]|file|name|dir|line|item|branch|issue|num|url|repo|word|key|page|sha|tag|pr|id)$")
_VARIABLE = re.compile(r"[A-Za-z_]\w*|[?!#@*$0-9-]")


class _Parser:
    def __init__(self, text):
        self.text, self.at, self.found, self.heredocs = text, 0, [], []
        self.last = False    # whether the construct being read has to be the last thing on the line

    def peek(self, n=1):
        return self.text[self.at:self.at + n]

    def list(self, closer, nested, depth=0):
        """Reads commands up to `closer`, `)` or the end of the text."""
        if depth > 20:
            raise _Unparsed("too deep")
        if self.heredocs:
            raise _Unparsed("a list inside a heredoc's line")  # whose text comes first is not the same in every shell
        argv, quoted, writes, dynamic = [], [], [], KNOWN
        word, is_quoted, target, after_group = None, False, None, False
        early, name_quoted = [], False   # for each word, whether a quote came before any `=` in it
        opened = []          # the constructs this list is inside: "if", "loop", "for"

        def end_word():
            nonlocal word, is_quoted, target, name_quoted
            if word is None:
                if target is not None:
                    raise _Unparsed("a redirection without a target")
                return
            if target == "read" and "$" in word:
                raise _Unparsed("input from a name not known")
            if target == "write":
                writes.append(word)
            elif target is None:
                if after_group:
                    raise _Unparsed("words after a group")
                argv.append(word)
                quoted.append(is_quoted)
                early.append(name_quoted)
            word, is_quoted, target, name_quoted = None, False, None, False

        def end_command():
            nonlocal argv, quoted, writes, dynamic, after_group
            end_word()
            rest = self.keywords(argv, quoted, opened)
            # `'a=b'` and `a'='b` look like assignments once the quotes are gone, and the shell runs them as programs.
            for n in range(len(argv) - len(rest), len(argv)) if rest else ():
                if not _ASSIGNMENT.match(argv[n]):
                    break
                if early[n]:
                    raise _Unparsed("a quoted word that looks like an assignment")
            if rest or writes:
                self.found.append(Simple(rest, writes, nested, dynamic))
            argv, quoted, writes, dynamic, after_group = [], [], [], KNOWN, False
            del early[:]

        while True:
            c = self.peek()
            if c == "":
                if closer:
                    raise _Unparsed(f"no {closer}")
                end_command()
                break
            if c == "\\":
                name_quoted = name_quoted or "=" not in (word or "")
                if self.peek(2) != "\\\n":
                    if len(self.peek(2)) < 2:
                        raise _Unparsed("a backslash at the end")
                    word, is_quoted = (word or "") + self.text[self.at + 1], True
                self.at += 2
            elif c == "'":
                name_quoted = name_quoted or "=" not in (word or "")
                end = self.text.find("'", self.at + 1)
                if end < 0:
                    raise _Unparsed("no closing quote")
                word, is_quoted, self.at = (word or "") + self.text[self.at + 1:end], True, end + 1
            elif c == '"':
                name_quoted = name_quoted or "=" not in (word or "")
                text, known = self.double_quoted(depth)
                word, is_quoted, dynamic = (word or "") + text, True, max(dynamic, known)
            elif c == "$":
                name_quoted = name_quoted or "=" not in (word or "")
                text, known = self.dollar(depth, False)
                word, dynamic = (word or "") + text, max(dynamic, known)
            elif c == "#" and word is None:
                end = self.text.find("\n", self.at)
                self.at = len(self.text) if end < 0 else end
            elif c in "<>" or self.peek(2) == "&>":
                if word is not None and word.isdigit() and not is_quoted:
                    word = None  # the file descriptor, as in 2>
                end_word()
                target = self.redirection()
            elif c == "\n":
                end_command()
                self.at += 1
                self.read_heredocs(depth)
            elif c in ";&|":
                if self.peek(2) in (";;", ";&", ";|", "&|", "&!"):
                    raise _Unparsed(self.peek(2))
                end_command()
                self.at += 2 if self.peek(2) in ("&&", "||", "|&") else 1
            elif c == "(":
                if word is not None or argv or writes or target or after_group or self.peek(2) == "((":
                    raise _Unparsed("a parenthesis inside a command")
                self.at += 1
                self.list(")", nested, depth + 1)
                after_group = True
            elif c == ")":
                if closer != ")":
                    raise _Unparsed("a stray )")
                end_command()
                self.at += 1
                break
            elif c in "{}":
                if self.peek(2) != "{}":
                    raise _Unparsed("a brace")  # a group, or an expansion into other words
                word, self.at = (word or "") + "{}", self.at + 2
            elif c in " \t":
                if word is not None:
                    end_word()
                self.at += 1
            elif c == "=" and not word and not re.match(r"={1,2}(\s|$)", self.text[self.at:self.at + 3]):
                raise _Unparsed("=command")  # zsh puts the program's path there, also after an empty pair of quotes
            elif c == "`" or ord(c) < 32 or ord(c) == 127:
                raise _Unparsed("a backquote or a control character")
            else:
                if c in "*?[" and not (c == "[" and word is None and self.text[self.at + 1:self.at + 2] in (" ", "")):
                    dynamic = max(dynamic, GLOB)
                word, self.at = (word or "") + c, self.at + 1
        if opened:
            raise _Unparsed(f"{opened[-1]} without its end")
        if self.heredocs:
            raise _Unparsed("a heredoc without its text")

    def keywords(self, argv, quoted, opened):
        """The words of a command without the shell's own around it."""
        argv, quoted = list(argv), list(quoted)
        while argv and not quoted[0]:
            first = argv[0]
            if first in _REFUSED:
                raise _Unparsed(first)
            if first in ("if", "while", "until"):
                opened.append("if" if first == "if" else "loop")
            elif first in ("then", "elif", "else"):
                if opened[-1:] != ["if"]:
                    raise _Unparsed(first)
            elif first == "do":
                if opened[-1:] not in (["loop"], ["for"]):
                    raise _Unparsed(first)
            elif first in ("fi", "done"):
                if opened[-1:] not in ((["if"],) if first == "fi" else (["loop"], ["for"])) or len(argv) > 1:
                    raise _Unparsed(first)
                opened.pop()
                return []
            elif first == "for":
                if len(argv) < 2 or not _LOOP_NAME.match(argv[1]) or (len(argv) > 2 and argv[2] != "in"):
                    raise _Unparsed(first)
                opened.append("for")
                return []
            elif first not in ("!", "time"):
                break
            argv.pop(0)
            quoted.pop(0)
        return argv

    def redirection(self):
        """Reads an operator. Returns what its word is: "write", "read", or None when it has none."""
        m = re.compile(r"&>>|&>|<<<|<<-|<<|<>|<&|<|>>|>\||>&|>").match(self.text, self.at)
        op, self.at = m.group(0), m.end()
        if self.peek() in ("(", "!", "|", "&", "<", ">"):
            raise _Unparsed(op + self.peek())  # <(…), >!, and what else a shell reads into it
        if op in ("<<", "<<-"):
            m = re.compile(r"[ \t]*(?:'([\w.-]+)'|\"([\w.-]+)\"|([\w.-]+))(?=[\s;|&)<>]|$)").match(self.text, self.at)
            if not m:
                raise _Unparsed("a heredoc's end word")
            self.heredocs.append((m.group(1) or m.group(2) or m.group(3), op == "<<-", m.group(3) is not None))
            self.at = m.end()
            return None
        if op in (">&", "<&"):
            m = re.compile(r"(\d+|-)(?=[\s;|&)<>]|$)").match(self.text, self.at)
            if m:
                self.at = m.end()
                return None
            if op == "<&":
                raise _Unparsed(op)
            return "write"
        return "read" if op in ("<", "<<<") else "write"

    def read_heredocs(self, depth):
        pending, self.heredocs = self.heredocs, []
        begin = self.at
        for word, tabs, expands in pending:
            while True:
                if self.at >= len(self.text):
                    raise _Unparsed("a heredoc without its end")
                end = self.text.find("\n", self.at)
                end = len(self.text) if end < 0 else end
                line = self.text[self.at:end]
                if (line.lstrip("\t") if tabs else line) == word:
                    self.at = end  # the newline stays, to end the command the shell ends there
                    break
                if expands and re.search(r"\$[({\[]|`|\\$", line):
                    raise _Unparsed("a heredoc that runs something, or joins its lines")
                self.at = end + 1
        if pending and depth:
            # The bash that macOS ships looks for the end of $(…) inside the text as well. A `)` too many ends it there,
            # and an odd quote runs on into what follows, so then nothing may follow.
            text, level = self.text[begin:self.at], 0
            for c in re.sub(r"[^()]", "", text):
                level += 1 if c == "(" else -1
                if level < 0:
                    raise _Unparsed("a heredoc that closes what it is in")
            if text.count("'") % 2 or text.count('"') % 2 or level:
                self.last = True

    def double_quoted(self, depth):
        out, known = "", KNOWN
        self.at += 1
        while True:
            c = self.peek()
            if c == "":
                raise _Unparsed("no closing quote")
            if c == '"':
                self.at += 1
                return out, known
            if c == "\\":
                # In double quotes a backslash goes only before these four, and with a newline; elsewhere it stays.
                after = self.text[self.at + 1:self.at + 2]
                out, self.at = out + ("" if after == "\n" else after if after in '$`"\\' else "\\" + after), self.at + 2
            elif c == "$":
                text, how = self.dollar(depth, True)
                out, known = out + text, max(known, how)
            elif c == "`":
                raise _Unparsed("a backquote")
            else:
                out, self.at = out + c, self.at + 1

    def dollar(self, depth, in_quotes):
        """Reads an expansion. Its text stays as it was written, `$()` for a command's output."""
        known = QUOTED if in_quotes else SPLIT
        after = self.text[self.at + 1:self.at + 2]
        if after == "(":
            if self.peek(3) == "$((":
                raise _Unparsed("arithmetic")
            self.at += 2
            self.list(")", True, depth + 1)
            if self.last and self.text[self.at:].strip(" \t\n\"") != "":
                raise _Unparsed("something after a heredoc with an odd quote")
            return "$()", known
        if after == "{":
            m = re.compile(r"\$\{([A-Za-z_]\w*)\}").match(self.text, self.at)
            if not m:
                raise _Unparsed("an expansion with something in it")
            self.at = m.end()
            return f"${m.group(1)}", known
        m = _VARIABLE.match(self.text, self.at + 1)
        if m:
            self.at = m.end()
            if self.peek() == "[":
                raise _Unparsed("a subscript")
            return "$" + m.group(0), known
        if after and after not in " \t\n/.,;:)\"" or after == '"' and not in_quotes:
            raise _Unparsed("$" + after)
        self.at += 1
        return "$", KNOWN


def parse(command):
    """The simple commands of a command line, in order; None when it cannot be followed with certainty."""
    if re.search(r"/dev/(tcp|udp)\b", command):
        return None  # bash opens a connection for such a name, however it gets to a redirection
    parser = _Parser(command)
    try:
        parser.list("", False)
    except (_Unparsed, RecursionError):
        return None
    return parser.found


_ASSIGNMENT = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\+?=")

# Programs that run another one, for the name of what ran. `risk` has its own, shorter list of those it trusts.
# Each with its options that take an argument.
_WRAPPERS = {"sudo": {"-u", "-g"}, "env": {"-u"}, "nohup": set(), "nice": {"-n"}, "command": set(), "timeout": {"-s", "-k"}, "gtimeout": {"-s", "-k"},
             "npx": {"-p", "--package"}, "bunx": set(), "uvx": {"--from", "--with"}}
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
_VERB = re.compile(r"^[a-z][a-z:_-]{0,30}\d?$")  # a word of a program's own, not a name, a number or a key


def name_of(program):
    return program.rsplit("/", 1)[-1]


def _ran(argv):
    """The argv of the program that really ran, as far as its name goes."""
    argv = list(argv)
    while argv:
        name = name_of(argv[0])
        if _ASSIGNMENT.match(argv[0]):
            argv.pop(0)
        elif name in _WRAPPERS and len(argv) > 1:
            rest = argv[1:]
            while rest and (rest[0] in _WRAPPERS[name] or _ASSIGNMENT.match(rest[0]) or re.match(r"^\d+[smhd]?$", rest[0])):
                rest = rest[2:] if rest[0] in _WRAPPERS[name] else rest[1:]
            if not rest or rest[0].startswith("-"):
                return argv[:1]
            argv = rest
        elif name in _RUNNERS and len(argv) > 2 and argv[1] == _RUNNERS[name] and not argv[2].startswith("-"):
            argv = argv[2:]
        elif re.match(r"^python[\d.]*$", name) and len(argv) > 2 and argv[1] == "-m":
            argv = argv[2:]
        else:
            return argv
    return argv


def template(argv):
    """A short name for what a simple command does: `uv run pytest -k foo` is `pytest`; '' for none.

    It is kept and shown, so it holds only words a program itself defines. After an option whose argument is not known
    the next word could be anything, a key included, and the name ends there.
    """
    argv = _ran(argv)
    if not argv:
        return ""
    name = name_of(argv[0])
    if not re.match(r"^[\w.+@:\[-]{1,40}$", name) or mask(name) != name:
        return "?"
    if re.match(r"^python[\d.]*$", name):
        name = "python"
    if name not in _VERBS:
        return name
    takes, words, rest = _VERBS[name], [name], argv[1:]
    want = 2 if name in _TWO_VERBS else 1
    while rest and len(words) <= want:
        if rest[0] in takes and len(rest) > 1:
            rest = rest[2:]
            continue
        if not _VERB.match(rest[0]):
            break
        words.append(rest[0])
        rest = rest[1:]
        if tuple(words) in _THEN_NAME:
            want = 2
    return " ".join(words)
