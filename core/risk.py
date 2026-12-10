"""How much harm a command could do, from the actions its runs took. The cap on auto mode rests on this.

R0 reads. R1 writes, inside the work tree, what git can bring back. R2 is everything else: the network, deletions,
other folders, other people, programs of one's own.

Everything here is a list of what is known to be harmless: the programs, for each its options, and the shapes its
other words may have. Whatever is on no list is R2. A class too high costs a question, one too low costs work, so a
form is added here only when it is certain, never because it is common.

Calls are judged while the transcript is read, with their whole arguments at hand, and only the verdict is kept.
"""
import os
import re
from collections import Counter

from core import shell
from core.shell import GLOB, KNOWN, QUOTED

R0, R1, R2 = "R0", "R1", "R2"
ORDER = {R0: 0, R1: 1, R2: 2}
VARIABLE = "a variable set"        # the name of a command that only assigns
LIBRARY = "selfautomate-library"   # the plugin the accepted commands are in

_NAME = re.compile(r"[\w:.-]{1,80}")  # what the name of a tool or a skill may look like
_READ_TOOLS = {"Read", "Grep", "Glob", "LS", "NotebookRead", "TodoRead", "TodoWrite", "TaskCreate", "TaskUpdate", "TaskList",
               "TaskGet", "TaskOutput", "BashOutput", "ToolSearch", "WebSearch", "WebFetch", "AskUserQuestion", "EnterPlanMode",
               "ExitPlanMode", "ListMcpResourcesTool"}
_WRITE_TOOLS = {"Edit": "file_path", "MultiEdit": "file_path", "Write": "file_path", "NotebookEdit": "notebook_path"}

# Programs that cannot write, run or send anything, whatever they are given.
_PURE = frozenset("""
ls cat head tail wc grep egrep fgrep echo pwd true false : sleep basename dirname realpath readlink stat whoami id uname df du cut
tr nl comm cmp diff md5 md5sum shasum sha256sum cksum jq tac rev fold seq which type column
""".split())
# The ones that may be handed arguments nobody saw, by xargs.
_PURE_FED = frozenset("cat head tail wc grep egrep fgrep ls stat basename dirname md5 md5sum shasum sha256sum cksum du echo".split())

_HARMLESS_VARIABLES = {"LC_ALL", "LANG", "TZ", "NO_COLOR", "FORCE_COLOR", "CI", "COLUMNS", "PYTHONDONTWRITEBYTECODE"}
_SYSTEM_FOLDERS = ("/bin/", "/usr/bin/", "/usr/local/bin/", "/opt/homebrew/bin/")
# Inside the work tree, but what they hold runs or steers programs. Compared without case, as some file systems do.
_GUARDED = {".git", ".claude", ".claude-plugin", ".mcp.json", ".husky", ".githooks", ".vscode", ".envrc", ".github", ".npmrc", ".gitattributes",
            ".gitmodules", ".gitconfig", ".pre-commit-config.yaml", ".ripgreprc", "claude.md", "claude.local.md", "agents.md"}

_SAFE_SCRIPT = re.compile(r"^(tests?|lint|build|format|fmt|typecheck|type-check|check|tsc|coverage|unit|compile|assemble|bench)"
                          r"(:(unit|e2e|integration|ci|fix|check|types|ts|js|css|all|coverage|watch))?$")


def worst(*risks):
    return max(risks, key=ORDER.__getitem__, default=R0)


class _Place:
    """Where relative paths point while a command line runs.

    Every folder the shell could be in is kept: a `cd` may fail, be skipped, or end with its subshell. What is said of a
    path has to hold from each of them.
    """

    def __init__(self, cwd, root):
        self.root = os.path.realpath(root) if root else ""
        self.places = {os.path.realpath(cwd)} if cwd else set()

    def cd(self, argv, dynamic):
        target = argv[1:]
        if dynamic or len(target) != 1 or target[0].startswith(("~", "-")) or len(self.places) > 20:
            self.places = set()  # anywhere
        else:
            self.places |= {os.path.realpath(os.path.join(p, target[0])) for p in self.places}

    def inside(self, folder):
        """The same, seen from a folder below."""
        there = _Place("", self.root)
        there.places = {os.path.realpath(os.path.join(p, folder)) for p in self.places}
        return there

    def holds(self, path):
        """Whether a path certainly lies in the work tree, and outside what steers git and Claude Code."""
        if not path or not self.root or not self.places or path.startswith("~") or re.search(r"[$*?\[\n\0]", path):
            return False
        for place in self.places:
            for full in (os.path.normpath(os.path.join(place, path)), os.path.realpath(os.path.join(place, path))):
                if full != self.root and not full.startswith(self.root + os.sep):
                    return False
                if _GUARDED.intersection(part.casefold() for part in os.path.relpath(full, self.root).split(os.sep)):
                    return False
        return True

    def is_own_repository(self):
        """Whether git here means the work tree's repository, and not one that lies inside it with settings of its own."""
        if not self.holds("."):
            return False
        for place in self.places:
            while place != self.root:
                if os.path.lexists(os.path.join(place, ".git")) or all(os.path.lexists(os.path.join(place, f)) for f in ("HEAD", "objects")):
                    return False
                place = os.path.dirname(place)
        return True


def classify(tool, tool_input, cwd, root):
    """[(template, risk)] for one tool call: one for a tool, one for each simple command of a command line."""
    if tool == "Bash":
        command = tool_input.get("command")
        simple = shell.parse(command) if isinstance(command, str) else None
        if simple is None:
            return [("?", R2)]
        place, out = _Place(cwd, root), []
        for s in simple:
            out.append((shell.template(s.argv) or VARIABLE, worst(_command(s, place), *(_write(t, s.dynamic, place) for t in s.writes if "\0" not in t))))
        return out
    if tool == "Skill":
        # Loading a skill only puts its text before the model. What it then does follows in the same trace and is judged
        # there. That holds for the library's own skills; another's may run elsewhere, as a fork does.
        # The name is text from a transcript and ends up in drafts: only what a name can be is kept.
        name = str(tool_input.get("skill", "")).lstrip("/")
        if re.fullmatch(LIBRARY + r":[a-z0-9][a-z0-9-]{0,63}", name):
            return [(f"Skill:{name}", R0)]
        return [(f"Skill:{name}" if _NAME.fullmatch(name) else "Skill", R2)]
    if tool in _READ_TOOLS:
        return [(tool, R0)]
    if tool in _WRITE_TOOLS:
        path = tool_input.get(_WRITE_TOOLS[tool])
        try:
            return [(tool, R1 if isinstance(path, str) and _Place(cwd, root).holds(path) else R2)]
        except ValueError:
            return [(tool, R2)]
    return [(tool if _NAME.fullmatch(tool) else "?", R2)]


def _write(target, dynamic, place):
    if target in ("/dev/null", "/dev/stdout", "/dev/stderr"):
        return R0
    return R1 if dynamic == KNOWN and place.holds(target) else R2


def _command(simple, place):
    """The class of a simple command; R2 where a path cannot even be looked at."""
    try:
        return _judge(simple, place)
    except ValueError:
        return R2


def _judge(simple, place):
    """The class of a simple command: past harmless assignments and wrappers to the program, and its own rule."""
    argv, dynamic = list(simple.argv), simple.dynamic
    while argv:
        m = shell._ASSIGNMENT.match(argv[0])
        if not m:
            break
        # One letter is a loop's or a script's own; a longer name can be one that a program or the shell obeys.
        if m.group(1) not in _HARMLESS_VARIABLES and not re.fullmatch("[a-z]", m.group(1)):
            return R2
        if re.search(r"\$\((?!\))|`|\[", argv[0]):
            return R2  # text that would run if something worked it out later
        argv.pop(0)
    if not argv:
        return R0
    program, args = argv[0], argv[1:]
    if program == "export":
        return R0 if args and all(a.split("=", 1)[0] in _HARMLESS_VARIABLES for a in args) else R2
    if program in ("./gradlew", "./mvnw"):
        return _targets(args, dynamic, place)
    if "/" in program:
        if not program.startswith(_SYSTEM_FOLDERS) or program.count("/") != _folder_of(program).count("/"):
            return R2
        program = shell.name_of(program)
    inner = _unwrapped(program, args)
    if inner is not None:
        # A `cd` in a program of its own leads nowhere, and what would be an assignment to the shell is a program to it.
        return _judge(simple._replace(argv=inner), place) if inner and inner[0] != "cd" and not shell._ASSIGNMENT.match(inner[0]) else R2
    if program == "cd":
        place.cd(argv, dynamic)
        return R0
    if program in _PURE:
        return R0
    rule = _RULES.get(program)
    if rule is None:
        return R2
    if dynamic >= GLOB and any(a[:1] in ("*", "?", "[") for a in (args[:args.index("--")] if "--" in args else args)) and program != "[":
        return R2  # a file can be named like an option, and the repository names its files
    return rule(args, dynamic, place)


def _folder_of(program):
    return next(f for f in _SYSTEM_FOLDERS if program.startswith(f))


def _unwrapped(program, args):
    """What a wrapper runs: None when the program is no wrapper, [] when it is one used in a way not known here."""
    if program in ("timeout", "gtimeout"):
        return args[1:] if len(args) > 1 and re.fullmatch(r"\d+[smh]?", args[0]) else []
    if program in ("nohup", "command"):
        return args if args and not args[0].startswith("-") else [] if program == "nohup" or args[:1] != ["-v"] else ["which", *args[1:]]
    if program == "nice":
        return args[2:] if args[:1] == ["-n"] and len(args) > 2 and re.fullmatch(r"\d+", args[1]) else args if args and not args[0].startswith("-") else []
    if program in ("uv", "poetry", "pipenv") and args[:1] == ["run"] or program == "bundle" and args[:1] == ["exec"]:
        return args[1:] if len(args) > 1 and args[1] in _TREE_TOOLS else []
    if re.fullmatch(r"python[\d.]*", program) and args[:1] == ["-m"]:
        return args[1:] if len(args) > 1 and args[1] in _TREE_TOOLS else []
    return None


# --- what the rules are made of

def _options_ok(args, allowed):
    """Whether every word that starts with a dash is one of the allowed options, spelled in full."""
    return all(re.fullmatch(allowed, a) for a in args if a.startswith("-") and a != "-")


def _stays(args, place):
    """No word, nor a value inside one, names a place outside the work tree or one that steers it."""
    for a in args:
        for part in re.split(r"[=,:]", a):
            if (part.startswith(("/", "~", ".")) or "/" in part) and part != "./..." and not place.holds(part):
                return False
    return place.holds(".")


def _reader(allowed, operands=None):
    """A program that reads when given only these options, and at most so many other words."""
    def rule(args, dynamic, place):
        others = [a for a in args if a == "-" or not a.startswith("-")]
        return R0 if dynamic <= GLOB and _options_ok(args, allowed) and (operands is None or len(others) <= operands and dynamic == KNOWN) else R2
    return rule


def _tree_tool(allowed):
    """A program that writes caches, reports or formatted sources in the tree, with only these options."""
    def rule(args, dynamic, place):
        return R1 if dynamic <= GLOB and _options_ok(args, allowed) and _stays([a for a in args if not re.search(r"[*?\[]", a)], place) else R2
    return rule


# --- programs with a rule of their own

_FIND = re.compile(r"-(name|iname|path|ipath|wholename|regex|iregex|type|maxdepth|mindepth|[mac]time|[mac]min|newer|size|empty|not|o|a|or|and|print|print0"
                   r"|prune|perm|user|group|depth|quit|L|H|P|E|x|xdev|mount|links|inum|\d+[smhdwckMG]?)")


def _find(args, dynamic, place):
    return R0 if dynamic <= GLOB and _options_ok(args, _FIND.pattern) and not any(a.startswith(",") for a in args) else R2


_ATOM = r"(?:[^{d}\\\n\[\]]|\\[^\n]|\[\^?[\w .-]+\])"
_ADDRESS = r"(?:\d+|\$|/" + _ATOM.replace("{d}", "/") + r"*/)"
_SED_STEP = re.compile(
    r"\s*(?:" + _ADDRESS + r"(?:,(?:\+\d+|" + _ADDRESS + r"))?)?\s*!?(?:[pdq=]|"
    + "|".join("s" + d + _ATOM.replace("{d}", d) + "+" + d + r"(?:[^" + d + r"\\\n]|\\[^\n])*" + d + r"[gpIi\d]*" for d in ("/", r"\|", "#", ",", "@"))
    + r")\s*(?:[;\n]|$)")


def _sed_script(script):
    """Whether a script only prints, deletes lines and substitutes. Any command that reads, writes or runs is not."""
    at = 0
    while at < len(script):
        m = _SED_STEP.match(script, at)
        if not m or m.end() == at:
            return False
        at = m.end()
    return bool(script)


def _sed(args, dynamic, place):
    scripts, files, in_place, rest = [], [], False, list(args)
    while rest:
        a = rest.pop(0)
        if a == "-i" and rest[:1] == [""] or re.fullmatch(r"-i\.\w+", a):
            in_place = True
            if a == "-i":
                rest.pop(0)
        elif a == "-i":
            return R2  # macOS takes the next word, the script, for the backup's suffix, and the first file for the script
        elif a in ("-e", "-ne", "-Ee", "-nEe"):
            if not rest:
                return R2
            scripts.append(rest.pop(0))
        elif a.startswith("-"):
            if not re.fullmatch(r"-[nEr]+", a):
                return R2
        else:
            files.append(a)
    if not scripts:
        if not files:
            return R2
        scripts.append(files.pop(0))
    if dynamic > GLOB or not all(map(_sed_script, scripts)):
        return R2
    if not in_place:
        return R0
    return R1 if files and dynamic == KNOWN and all(map(place.holds, files)) else R2


def _awk(args, dynamic, place):
    rest = list(args)
    while rest and rest[0].startswith("-"):
        if rest[0] in ("-F", "-v") and len(rest) > 1:
            if rest[0] == "-v" and not re.fullmatch(r"[a-z]\w*=[\w .,:/-]*", rest[1]):
                return R2
            rest = rest[2:]
        elif re.fullmatch(r"-F\S+", rest[0]):
            rest = rest[1:]
        else:
            return R2
    # Output to a file or a program takes one of > |, or a word below; gawk's calls by name and its libraries take @.
    if not rest or dynamic > GLOB or re.search(r"[>|@`]|system|getline|close|fflush|ENVIRON|PROCINFO", rest[0]) or any(a.startswith("-") for a in rest[1:]):
        return R2
    return R0


def _xargs(args, dynamic, place):
    rest = list(args)
    while rest and rest[0].startswith("-"):
        if rest[0] in ("-n", "-P", "-L", "-I") and len(rest) > 1:
            rest = rest[2:]
        elif re.fullmatch(r"-0|-r|-n\d+|-P\d+|-L\d+|-I\{\}", rest[0]):
            rest = rest[1:]
        else:
            return R2
    return R0 if not rest or rest[0] in _PURE_FED else R2


def _tee(args, dynamic, place):
    files = [a for a in args if a != "-a"]
    if dynamic != KNOWN or any(a.startswith("-") for a in files):
        return R2
    return worst(R0, *(_write(f, dynamic, place) for f in files))


def _make_files(args, dynamic, place):
    files = [a for a in args if a not in ("-p", "-v")]
    return R1 if dynamic == KNOWN and files and not any(a.startswith("-") for a in files) and all(map(place.holds, files)) else R2


def _copy(args, dynamic, place):
    """Plain files only: a folder can bring along a `.claude` nobody named."""
    files = [a for a in args if a not in ("-p", "-v", "-n")]
    if dynamic != KNOWN or len(files) < 2 or any(a.startswith("-") for a in files):
        return R2
    # Into a folder it lands under its own name, which may be one that steers something, or a link to elsewhere.
    lands = [files[-1], *(os.path.join(files[-1], os.path.basename(f)) for f in files[:-1])]
    return R1 if all("." in os.path.basename(f)[1:] for f in files[:-1]) and all(map(place.holds, lands)) else R2


def _move(args, dynamic, place):
    files = [a for a in args if a not in ("-v", "-n")]
    return R1 if _copy(args, dynamic, place) == R1 and all(map(place.holds, files)) else R2


def _test(args, dynamic, place):
    # Not the comparisons of numbers, nor -v: a shell works those out as arithmetic, and runs a command in a subscript.
    if dynamic > QUOTED:
        return R2  # an expansion that splits can bring its own -v
    return R0 if all(re.fullmatch(r"-([nzfdesrwxLh]|nt|ot)|={1,2}|!=?|\]|[\w./:][\w./:-]*|\$\w+|\$\(\)|", a) for a in args) else R2


def _date(args, dynamic, place):
    return R0 if dynamic <= GLOB and all(re.fullmatch(r"\+.*|-[uR]|-I\w*|--utc|--iso-8601(=\w+)?", a) for a in args) else R2


def _number(args, dynamic, place):
    """`exit`, `return` and their like: zsh takes a word that is no number for arithmetic."""
    return R0 if not args or len(args) == 1 and re.fullmatch(r"\d+|\$\?", args[0]) else R2


def _set(args, dynamic, place):
    return R0 if args in (["-e"], ["-u"], ["-eu"], ["-x"], ["-ex"], ["-euo", "pipefail"], ["-eo", "pipefail"], ["-o", "pipefail"]) else R2


_GIT_READ_LONG = re.compile(
    r"--(oneline|stat|shortstat|numstat|name-only|name-status|graph|all|decorate|no-decorate|(pretty|format|since|until|after|before|author|grep|max-count"
    r"|diff-filter|abbrev|unified|date|contains|points-at|sort|color|word-diff|path-format|untracked-files|find-renames|exclude|jobs|count|skip)(=.*)?"
    r"|cached|staged|porcelain(=v[12])?|short(=\d+)?|branch|abbrev-ref|abbrev-commit|show-toplevel|git-dir|git-common-dir|absolute-git-dir|is-ancestor|merged"
    r"|no-merged|reverse|first-parent|no-merges|merges|follow|no-color|summary|patch|no-patch|quiet|verify|tags|heads|refs|others|exclude-standard|modified"
    r"|deleted|stage|ignored|left-right|show-current|symbolic-full-name|is-inside-work-tree|always|dirty|ignore-all-space|ignore-space-change|show-prefix"
    r"|show-cdup|error-unmatch|no-renames|minimal|histogram|patience|date-order|topo-order|source|list|remotes|line-number|ignore-case|fixed-strings"
    r"|extended-regexp|word-regexp|files-with-matches|full-name|get-regexp|exit-code|check|text-only|batch-check|no-index)")
_GIT_READS = {v: r"-[a-zA-Z0-9]\S*" for v in """log diff show status blame shortlog describe rev-parse rev-list ls-files ls-tree cat-file merge-base name-rev
                                              for-each-ref show-ref count-objects check-ignore diff-tree whatchanged""".split()}
_GIT_READS["grep"] = r"-[nilLcowvsIhHEFGPpWqe0-9]+|-[ABCm]\d*"
_GIT_WRITES = {
    # verb: (options that stand alone, options that take a word)
    "add": (r"-[Aufvn]|--all|--update|--force|--verbose|--dry-run|--intent-to-add|-N|--", ()),
    "commit": (r"-[aqsv]|--all|--quiet|--signoff|--amend|--no-edit|--allow-empty|--message=.*", ("-m", "-am", "--message", "-qm", "-sm")),
    "merge": (r"--ff-only|--no-ff|--no-edit|--squash|--abort|--quiet|-q", ("-m",)),
    "cherry-pick": (r"-x|--abort|--continue|--no-edit", ()),
    "revert": (r"--no-edit|--abort|--continue", ()),
    "fetch": (r"--prune|-p|--all|--tags|--quiet|-q|--verbose|-v", ()),
    "pull": (r"--ff-only|--rebase|--no-rebase|--prune|--quiet|-q|--tags", ()),
    "switch": (r"--quiet|-q|-", ("-c", "--create")),
}


def _git(args, dynamic, place):
    args = list(args)
    while args and args[0].startswith("-"):
        if args[0] == "-C" and len(args) > 1:
            place, args = place.inside(args[1]), args[2:]
        elif args[0] in ("--no-pager", "-P", "--no-optional-locks"):
            args = args[1:]
        else:
            return R2  # -c can name a program to run; --git-dir and --work-tree point elsewhere
    if not args or args == ["version"]:
        return R0 if args else R2
    verb, args = args[0], args[1:]
    words = [a for a in args if not a.startswith("-")]
    options = [a for a in args if a.startswith("-") and a != "--"]

    def only(allowed):
        return all(re.fullmatch(allowed, o) for o in options)

    if not place.is_own_repository():
        return R2  # another repository's settings can name programs for git to run, even to show a difference
    if verb in _GIT_READS:
        ok = all(_GIT_READ_LONG.fullmatch(o) if o.startswith("--") else re.fullmatch(_GIT_READS[verb], o) for o in options)
        return R0 if ok and dynamic <= GLOB else R2
    if dynamic <= GLOB and (
            verb == "branch" and (not words and only(r"-a|-r|-v|-vv|--all|--remotes|--show-current|--list|--format=.*|--sort=.*")
                                  or options[:1] in (["--list"], ["--contains"], ["--merged"], ["--no-merged"]) and only(r"--(list|contains|merged|no-merged|all|remotes)|-a|-r"))
            or verb == "tag" and (not words or options[:1] in (["-l"], ["--list"])) and (only(r"-l|--list|--sort=.*|-n\d*"))
            or verb == "remote" and (args in ([], ["-v"]) or words[:1] in (["get-url"], ["show"]) and not options)
            or verb == "config" and options[:1] in (["--get"], ["--list"], ["-l"], ["--get-all"]) and only(r"--get|--list|-l|--get-all|--global|--local|--show-origin")
            or verb == "stash" and (words[:1] == ["list"] or words[:1] == ["show"]) and only(r"-p|--stat|--oneline")
            or verb == "worktree" and words == ["list"] and only(r"--porcelain")
            or verb == "reflog" and words[:1] in ([], ["show"]) and only(r"-\d+|--oneline")
            or verb == "ls-remote" and only(r"-h|-t|-q|--heads|--tags|--quiet") and (not words or re.fullmatch(r"[\w-]+", words[0]))):
        return R0
    if verb == "commit" and dynamic == QUOTED:
        # The usual `git commit -m "$(cat <<…)"`: a quoted message is one word, so it cannot turn into an option.
        unknown = [n for n, a in enumerate(args) if "$" in a]
        dynamic = KNOWN if all(n and args[n - 1] in ("-m", "--message", "-am") for n in unknown) else dynamic
    if dynamic > (GLOB if verb == "add" else KNOWN):
        return R2
    if verb in _GIT_WRITES:
        alone, with_word = _GIT_WRITES[verb]
        rest, others = list(args), []
        while rest:
            a = rest.pop(0)
            if a in with_word:
                if not rest:
                    return R2
                rest.pop(0)
            elif a.startswith("-"):
                if not re.fullmatch(alone, a):
                    return R2
            else:
                others.append(a)
        # A remote is named, never spelled out: an address can be one that runs a program.
        return R1 if verb not in ("fetch", "pull") or all(re.fullmatch(r"[\w./-]+", o) and not o.startswith((".", "/")) for o in others) else R2
    local = (
        verb == "mv" and not options and len(words) > 1 and all(map(place.holds, words))
        and all(place.holds(os.path.join(words[-1], os.path.basename(w))) for w in words[:-1])
        or verb == "branch" and len(words) in (1, 2) and not options
        or verb == "tag" and len(words) == 1 and not options
        or verb == "stash" and (args == [] or words[:1] in (["push"], ["pop"], ["apply"]) and len(words) == 1 and only(r"-u|--include-untracked|-q|--quiet"))
        or verb == "checkout" and args[:1] == ["-b"] and options == ["-b"] and len(words) in (1, 2)
        or verb == "restore" and options == ["--staged"] and args[:1] == ["--staged"]
        or verb == "reset" and not options and len(words) < 2
        or verb == "reset" and options in (["--soft"], ["--mixed"]) and len(words) < 2)
    return R1 if local else R2


_GH_READS = {
    "pr": {"list", "view", "diff", "checks", "status"}, "issue": {"list", "view", "status"}, "run": {"list", "view", "watch"},
    "repo": {"list", "view"}, "release": {"list", "view"}, "workflow": {"list", "view"}, "label": {"list"},
    "project": {"list", "view", "item-list", "field-list"}, "search": {"issues", "prs", "code", "commits", "repos"},
}


def _gh(args, dynamic, place):
    rest = list(args)
    if rest[:1] in (["-R"], ["--repo"]):
        rest = rest[2:]
    group, verb = (rest + ["", ""])[:2]
    if verb in _GH_READS.get(group, ()):
        return R0  # the options of these only choose and format
    if group != "api" or dynamic > GLOB:
        return R2
    rest, paths = rest[1:], []
    while rest:
        a = rest.pop(0)
        if a in ("--jq", "-q", "--template", "-t", "--cache") and rest or a in ("-X", "--method") and rest[:1] == ["GET"]:
            rest.pop(0)
        elif a.startswith("-"):
            if not re.fullmatch(r"--paginate|--slurp|--include|-i|--jq=.*|--method=GET", a):
                return R2
        else:
            paths.append(a)
    return R0 if len(paths) == 1 and re.fullmatch(r"/?(?!graphql)[\w.-]+(/[\w.%@+-]+)*(\?[\w.=&%:+-]*)?", paths[0]) else R2


def _scripts(program):
    listing = {"npm": r"ls|list|outdated|view", "pnpm": r"ls|list|outdated", "yarn": r"list", "bun": r"(?!)"}[program]

    def rule(args, dynamic, place):
        if dynamic != KNOWN or not args:
            return R2
        if re.fullmatch(listing, args[0]):
            return R0 if _options_ok(args, r"--depth=\d+|--json|-g|--all|--long") else R2
        script, rest = args[0], args[1:]
        if script == "run" and rest:
            script, rest = rest[0], rest[1:]
        elif script == "t" and program in ("npm", "pnpm"):
            script = "test"
        elif program in ("npm", "bun") and script != "test":
            return R2
        if not _SAFE_SCRIPT.match(script) or rest and rest[0] != "--":
            return R2  # an option before the script would be the program's own, and one can name another shell
        return R1 if _options_ok(rest, r"--|--(watch=false|run|coverage|ci|silent|verbose|bail)|-[ut]") and _stays(rest[1:], place) else R2
    return rule


def _targets(args, dynamic, place):
    """A build tool's targets: known names only, and no option that points it elsewhere."""
    rest, targets = list(args), []
    while rest:
        a = rest.pop(0)
        if a == "-j" and rest[:1] and rest[0].isdigit():
            rest.pop(0)
        elif a.startswith("-"):
            if not re.fullmatch(r"-j\d*|-[ksnB]|--quiet|--offline|--console=plain", a):
                return R2
        else:
            targets.append(a)
    return R1 if dynamic == KNOWN and targets and all(_SAFE_SCRIPT.match(t) for t in targets) and place.holds(".") else R2


def _verbs(reads, builds):
    """A program whose first word says what it does: {verb: its options} for what reads and for what builds in the tree."""
    def rule(args, dynamic, place):
        if not args or dynamic > GLOB:
            return R2
        verb, rest = args[0], args[1:]
        if verb in reads:
            return R0 if _options_ok(rest, reads[verb]) else R2
        return R1 if verb in builds and _options_ok(rest, builds[verb]) and _stays(rest, place) else R2
    return rule


_CARGO = r"--release|--all|--workspace|--all-targets|--all-features|--quiet|-q|--lib|--no-run|--locked|--offline|--check|--"
_GO = r"-v|-race|-short|-count=\d+|-run=\S+|-run"
_NONE = r"(?!)"
_TREE_TOOLS = {
    "pytest": r"-[xvqsl]+|-[kmn]|-r\w+|--lf|--ff|--tb=\w+|--maxfail=\d+|--co|--collect-only|--durations=\d+|--no-header|--no-cov|-n\d+",
    "unittest": r"-[vqfbc]|-s|-t|-p|-k|--verbose|--quiet|--failfast",
    "ruff": r"--fix|--check|--diff|--quiet|-q|--select=[\w,]+|--ignore=[\w,]+", "black": r"--check|--diff|--quiet|-q|--line-length=\d+",
    "isort": r"--check|--check-only|--diff|--quiet|-q", "mypy": r"--strict|--ignore-missing-imports|--pretty", "pyright": r"--stats",
    "flake8": r"--max-line-length=\d+|--statistics|--count", "eslint": r"--fix|--quiet|--cache|--max-warnings=\d+|--ext=[\w.,]+",
    "prettier": r"--write|--check|-w|-c|--list-different|-l", "tsc": r"--noEmit|--pretty|--strict|-b|--build|--watch=false",
    "jest": r"--ci|--coverage|--silent|--verbose|--bail|-u|-t|--runInBand|-i", "vitest": r"--run|--coverage|--silent|-u|-t",
    "gofmt": r"-[lwds]", "swiftformat": r"--lint|--quiet", "ktlint": r"-F|--format", "stylelint": r"--fix|--quiet",
}

_RULES = {
    "sort": _reader(r"-[bdfgiMhnRrVcCmsuz]+|-[bdfgiMhnRrVcCmsuz]*[kt]\S*|--(numeric-sort|reverse|unique|version-sort|human-numeric-sort)|--key=\S+"),
    "uniq": _reader(r"-[cdui]+|--(count|repeated|unique|ignore-case)", operands=1),
    "tree": _reader(r"-[adfipsugDFLPIQNhCrtvU0-9]+|--(dirsfirst|prune|gitignore|noreport)"),
    "file": _reader(r"-[bLhikI]+|--(brief|mime|mime-type|mime-encoding)"),
    "rg": _reader(r"-[nilLcowvsSFUPNHIuxeAgBtTmCjpa0-9]+|--(files|hidden|no-ignore|glob|iglob|type|type-not|context|after-context|before-context|line-number"
                  r"|count|files-with-matches|ignore-case|fixed-strings|max-count|json|no-heading|color|multiline|sort|stats|only-matching|word-regexp)(=.*)?"),
    "find": _find, "sed": _sed, "awk": _awk, "xargs": _xargs, "tee": _tee, "mkdir": _make_files, "touch": _make_files, "cp": _copy, "mv": _move,
    "test": _test, "[": _test, "set": _set, "date": _date, **{p: _number for p in ("exit", "return", "wait", "break", "continue")}, "git": _git, "gh": _gh, "make": _targets, "just": _targets, "gradle": _targets, "mvn": _targets,
    "shellcheck": _reader(r"-[xfsSeoa]\S*"),
    **{p: _scripts(p) for p in ("npm", "pnpm", "yarn", "bun")},
    **{p: _tree_tool(allowed) for p, allowed in _TREE_TOOLS.items()},
    "cargo": _verbs({"tree": r"--depth=\d+"}, {v: _CARGO for v in ("check", "build", "test", "clippy", "fmt", "bench", "doc")}),
    "go": _verbs({"list": r"-m|-json", "version": _NONE}, {"build": r"-v|-race", "test": _GO, "vet": _NONE, "fmt": _NONE}),
    "swift": _verbs({}, {"build": _NONE, "test": _NONE}), "dotnet": _verbs({}, {"build": _NONE, "test": _NONE, "format": _NONE}),
    "flutter": _verbs({}, {"analyze": _NONE, "test": _NONE}),
    "docker": _verbs({"ps": r"-a|-q|--all", "images": r"-a|-q", "logs": r"--tail=\d+|-t", "version": _NONE}, {}),
    "brew": _verbs({"list": r"--versions|--cask", "info": r"--json=v2", "outdated": _NONE}, {}),
    **{p: _verbs({"list": r"--outdated|--format=\w+", "show": _NONE, "freeze": _NONE}, {}) for p in ("pip", "pip3")},
}


def of_runs(traces):
    """(risk, the action that set it) over every run's trace; an action with no verdict counts as R2."""
    found = {}
    for trace in traces:
        for item in trace:
            found[item["t"]] = worst(found.get(item["t"], R0), item.get("r") if item.get("r") in ORDER else R2)
    if not found:
        return R0, ""
    count = Counter(item["t"] for trace in traces for item in trace)
    by = max(found, key=lambda t: (ORDER[found[t]], count[t]))
    return found[by], by if found[by] != R0 else ""


def grants(traces):
    """(`allowed-tools` rules, actions seen in one run only).

    A rule skips the permission prompt, so only what reads is ever granted, and of that only what Claude Code would
    ask about. What one run alone needed is reported, not granted.
    """
    runs = len(traces)
    seen, risk = Counter(), {}
    for trace in traces:
        for t in {item["t"] for item in trace}:
            seen[t] += 1
        for item in trace:
            risk[item["t"]] = worst(risk.get(item["t"], R0), item.get("r") if item.get("r") in ORDER else R2)
    once = sorted(t for t, n in seen.items() if n == 1 and runs > 2)
    rules = []
    for t in sorted(seen):
        if risk[t] != R0 or t in once:
            continue
        if t == "WebSearch":
            rules.append(t)
        elif re.fullmatch(r"gh [a-z]+ [a-z-]+", t) and tuple(t.split()[1:]) in {(g, v) for g, vs in _GH_READS.items() for v in vs}:
            rules.append(f"Bash({t} *)")
    return rules, once
