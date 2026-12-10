"""How much harm a command could do, from the actions its runs took. The cap on auto mode rests on this.

R0 reads. R1 writes, inside the work tree, what git can bring back. R2 is everything else: the network, deletions,
other folders, other people. What is unknown, or cannot be followed, is R2; nothing is below R2 by omission.

Calls are judged while the transcript is read, with their whole arguments at hand, and only the verdict is kept.
"""
import os
import re
from collections import Counter

from core import shell

R0, R1, R2 = "R0", "R1", "R2"
ORDER = {R0: 0, R1: 1, R2: 2}
LIBRARY = "selfautomate-library"   # the plugin the accepted commands are in

_READ_TOOLS = {"Read", "Grep", "Glob", "LS", "NotebookRead", "TodoRead", "TodoWrite", "TaskCreate", "TaskUpdate", "TaskList",
               "TaskGet", "TaskOutput", "BashOutput", "ToolSearch", "WebSearch", "WebFetch", "AskUserQuestion", "EnterPlanMode",
               "ExitPlanMode", "ListMcpResourcesTool"}
_WRITE_TOOLS = {"Edit": "file_path", "MultiEdit": "file_path", "Write": "file_path", "NotebookEdit": "notebook_path"}

# Programs that only read, whatever their arguments.
_READERS = set("""
ls cat head tail wc grep egrep fgrep echo printf pwd true false : test [ [[ cd sleep basename dirname realpath readlink stat
file which whoami id uname ps df du cut tr uniq column nl seq comm cmp diff md5 md5sum shasum sha256sum cksum jq tac rev fold
export unset local return exit wait shift break continue shellcheck date
""".split())
# Programs that read unless one of these options turns up.
_READERS_BUT = {
    "sort": r"-[a-zA-Z]*o|--output|--compress-program", "tree": r"-o|--output", "rg": r"--pre|--hostname-bin|-z|--search-zip",
    "find": r"-(exec|execdir|ok|okdir|delete|fprint\w*|fls)$", "type": r"^$",
}
# Programs that write caches, reports or formatted sources where they are run.
_TREE_WRITERS = set("""
pytest unittest ruff black isort mypy pyright flake8 pylint eslint prettier tsc jest vitest tox nox gofmt rustfmt swiftlint
swiftformat ktlint stylelint
""".split())
_SAFE_SCRIPT = re.compile(r"^(test|tests|lint|build|format|fmt|typecheck|type-check|check|tsc|coverage|unit|compile|assemble|assembleDebug"
                          r"|bench|docs)(:(?!.*(deploy|publish|push|release))[\w:-]+)?$")
_SCRIPT_RUNNERS = {"npm", "pnpm", "yarn", "bun"}
_BUILDERS = {
    "cargo": {"check", "build", "test", "clippy", "fmt", "bench", "doc"}, "go": {"build", "test", "vet", "fmt"},
    "swift": {"build", "test"}, "dotnet": {"build", "test", "format"}, "flutter": {"analyze", "test"},
}
_LISTERS = {
    "cargo": {"tree", "metadata"}, "go": {"list", "version", "env"}, "npm": {"ls", "list", "outdated", "view", "why"},
    "docker": {"ps", "images", "logs", "inspect", "version"}, "brew": {"list", "info", "outdated"},
    "pip": {"list", "show", "freeze"}, "pip3": {"list", "show", "freeze"},
}
_GH_READS = {
    "pr": {"list", "view", "diff", "checks", "status"}, "issue": {"list", "view", "status"}, "run": {"list", "view", "watch"},
    "repo": {"list", "view"}, "release": {"list", "view"}, "workflow": {"list", "view"}, "label": {"list"},
    "project": {"list", "view", "item-list", "field-list"}, "search": {"issues", "prs", "code", "commits", "repos"},
}
_GIT_READS = set("""
log diff show status blame shortlog describe rev-parse rev-list ls-files ls-tree cat-file merge-base grep name-rev for-each-ref
show-ref count-objects check-ignore ls-remote diff-tree whatchanged version
""".split())
_GIT_WRITES = {"add", "commit", "mv", "merge", "cherry-pick", "revert", "fetch", "pull"}
_GIT_RUNS_PROGRAMS = re.compile(r"^(--output|--ext-diff|--textconv|--open-files-in-pager|-O|--upload-pack|--exec)")
_HARMLESS_VARIABLES = {"LC_ALL", "LANG", "TZ", "NO_COLOR", "FORCE_COLOR", "CI", "COLUMNS", "PYTHONDONTWRITEBYTECODE"}
_SYSTEM_FOLDERS = ("/bin/", "/usr/bin/", "/usr/local/bin/", "/opt/homebrew/bin/")
# Inside the work tree, but what they hold runs or steers programs.
_GUARDED = {".git", ".claude", ".mcp.json", ".husky", ".githooks", ".vscode", ".envrc"}


def worst(*risks):
    return max(risks, key=ORDER.__getitem__, default=R0)


class _Place:
    """Where relative paths point while a command line runs."""

    def __init__(self, cwd, root):
        self.root = os.path.realpath(root) if root else ""
        self.here = os.path.realpath(cwd) if cwd else ""
        self.moved = False

    def cd(self, argv, dynamic):
        target = [a for a in argv[1:] if a not in ("-P", "-L", "--")]
        if dynamic or len(target) != 1 or target[0].startswith(("~", "-")) or not self.here:
            self.here = ""
        else:
            self.here = os.path.realpath(os.path.join(self.here, target[0]))
        self.moved = True

    def holds(self, path):
        """Whether a path certainly lies in the work tree, and outside what steers git and Claude Code."""
        if not path or not self.root or not self.here or path.startswith("~") or "$" in path:
            return False
        # A subshell's `cd` ends with it, which the parser does not tell: going up from there is anyone's guess.
        if self.moved and ".." in path.split("/"):
            return False
        full = os.path.realpath(os.path.join(self.here, path))
        if full != self.root and not full.startswith(self.root + os.sep):
            return False
        return not _GUARDED.intersection(os.path.relpath(full, self.root).split(os.sep))


def classify(tool, tool_input, cwd, root):
    """[(template, risk)] for one tool call: one for a tool, one for each simple command of a command line."""
    if tool == "Bash":
        command = tool_input.get("command")
        simple = shell.parse(command) if isinstance(command, str) else None
        if simple is None:
            return [("?", R2)]
        place, out = _Place(cwd, root), []
        for s in simple:
            out.append((shell.template(s.argv), worst(_program(s, place), *(_write(t, s.dynamic, place) for t in s.writes))))
        return out
    if tool == "Skill":
        # Loading a skill only puts its text before the model. What it then does follows in the same trace and is judged
        # there. That holds for the library's own skills; another's may run elsewhere, as a fork does.
        name = str(tool_input.get("skill", "")).lstrip("/")
        return [(f"Skill:{name}", R0 if name.startswith(LIBRARY + ":") else R2)]
    if tool in _READ_TOOLS:
        return [(tool, R0)]
    if tool in _WRITE_TOOLS:
        path = tool_input.get(_WRITE_TOOLS[tool])
        return [(tool, R1 if isinstance(path, str) and _Place(cwd, root).holds(path) else R2)]
    return [(tool, R2)]


def _write(target, dynamic, place):
    if target in ("/dev/null", "/dev/stdout", "/dev/stderr"):
        return R0
    return R1 if not dynamic and place.holds(target) else R2


def _options(args):
    return [a for a in args if a.startswith("-") and a != "-"]


def _words(args):
    return [a for a in args if not a.startswith("-")]


def _program(simple, place):
    argv, dynamic = list(simple.argv), simple.dynamic
    while argv and shell._ASSIGNMENT.match(argv[0]):
        name = argv.pop(0).split("=", 1)[0].rstrip("+")
        if argv and name not in _HARMLESS_VARIABLES:
            return R2
    if not argv:
        return R0
    if argv[0].rsplit("/", 1)[-1] in ("sudo", "doas"):
        return R2
    if argv[0] == "env" and any(shell._ASSIGNMENT.match(a) and a.split("=", 1)[0] not in _HARMLESS_VARIABLES for a in argv[1:]):
        return R2
    argv = shell.unwrap(argv)
    program, args = argv[0], argv[1:]
    if "/" in program:
        if program in ("./gradlew", "./mvnw"):
            return _scripts(args, dynamic) if _stays(args, place) else R2
        if not program.startswith(_SYSTEM_FOLDERS):
            return R2
        program = program.rsplit("/", 1)[-1]
    if program == "cd":
        place.cd(argv, dynamic)
        return R0
    if program == "git":
        return _git(args, dynamic, place)
    if program == "gh":
        return _gh(args, dynamic)
    if program in _READERS:
        return R0
    if program in _READERS_BUT:
        return R2 if dynamic or any(re.match(_READERS_BUT[program], a) for a in args) else R0
    if program == "set":
        return R0
    if program == "sed":
        return _sed(args, dynamic, place)
    if program == "awk":
        return R2 if dynamic or any(re.search(r"system|getline|[|>]|-f|-i", a) for a in args) else R0
    if program == "xargs":
        return _xargs(args, place)
    if program == "tee":
        return worst(R0, *(_write(a, dynamic, place) for a in _words(args)))
    if program in ("mkdir", "touch"):
        return R1 if not dynamic and all(place.holds(a) for a in _words(args)) else R2
    if program in ("cp", "mv"):
        paths = _words(args)
        writes = paths if program == "mv" else paths[-1:]
        return R1 if not dynamic and len(paths) > 1 and not any(a.startswith(("-t", "--target")) for a in args) and all(
            place.holds(a) for a in writes) else R2
    if dynamic:
        return R2
    if program in _TREE_WRITERS:
        return R1 if _stays(args, place) else R2
    if program in _SCRIPT_RUNNERS:
        words = _words(args)
        if words[:1] == ["run"]:
            words = words[1:]
        elif words[:1] and words[0] in _LISTERS.get(program, ()):
            return R0
        elif words[:1] not in (["test"], ["t"]) and program in ("npm", "bun"):
            return R2
        return R1 if words and (words[0] == "t" or _SAFE_SCRIPT.match(words[0])) and _stays(args, place) else R2
    if program in ("make", "just", "gradle", "mvn"):
        return _scripts(args, dynamic) if _stays(args, place) else R2
    verb = (_words(args) or [""])[0]
    if verb in _LISTERS.get(program, ()):
        return R0
    if verb in _BUILDERS.get(program, ()):
        return R1 if _stays(args, place) else R2
    return R2


def _stays(args, place):
    """No argument, nor an option's value, names a place outside the work tree."""
    for a in args:
        value = a.split("=", 1)[-1] if a.startswith("-") else a
        if (value.startswith(("/", "~")) or ".." in value.split("/")) and not place.holds(value):
            return False
    return place.holds(".")


def _scripts(args, dynamic):
    """A build tool's targets: known names only. One with a folder or file of its own (-C, -f) is unknown."""
    words = _words(args)
    if dynamic or not words or any(not re.match(r"^(-[jksSinq]\d*|--\w[\w-]*)$", o) for o in _options(args)):
        return R2
    return R1 if all(_SAFE_SCRIPT.match(w) for w in words) else R2


def _sed(args, dynamic, place):
    options, words = _options(args), _words(args)
    if dynamic or any(not re.match(r"^-(n|E|r|e|i|nE|En|ne|s)$|^-i\.\w+$", o) for o in options):
        return R2
    # -i on macOS takes the suffix as a word of its own, often ''.
    in_place = any(o.startswith("-i") for o in options)
    words = [w for w in words if w != ""]
    if not words:
        return R2
    script, files = words[0], words[1:]
    # Only addresses with p, d and q, and substitutions without the flags that write or execute.
    step = r"(?:[\d$]+(?:,[\d$+]+)?|/[^/]*/(?:,/[^/]*/)?)?\s*(?:[pdq]|s(?P<d{n}>[/|#,@])(?:(?!(?P=d{n})).)*(?P=d{n})(?:(?!(?P=d{n})).)*(?P=d{n})[gpIi\d]*)"
    steps = script.split(";")
    if not all(re.fullmatch(step.replace("{n}", str(n)), s.strip()) for n, s in enumerate(steps) if s.strip()):
        return R2
    if not in_place:
        return R0
    return R1 if files and all(place.holds(f) for f in files) else R2


def _xargs(args, place):
    rest = list(args)
    while rest and rest[0].startswith("-"):
        rest = rest[2:] if rest[0] in ("-n", "-I", "-P", "-L", "-d", "-s", "-J") else rest[1:]
    if not rest:
        return R0
    # What it is given is unknown: only a program that reads whatever it is given stays R0.
    return R0 if _program(shell.Simple(rest, [], False, True), place) == R0 else R2


def _git(args, dynamic, place):
    args, elsewhere = list(args), False
    while args and args[0].startswith("-"):
        if args[0] == "-C" and len(args) > 1:
            elsewhere = elsewhere or not place.holds(args[1])
            args = args[2:]
        elif args[0] in ("--no-pager", "-P", "--no-optional-locks", "--version"):
            args = args[1:]
        else:
            return R2  # -c can name a program to run; --git-dir and --work-tree point elsewhere
    if not args:
        return R0
    verb, args = args[0], args[1:]
    options, words = _options(args), _words(args)
    if any(_GIT_RUNS_PROGRAMS.match(o) for o in options):
        return R2
    lists = {
        "branch": not words and all(re.match(r"^(--list|-l|-a|-r|-v|-vv|--all|--remotes|--show-current|--format.*|--sort.*)$", o) for o in options)
        or any(o in ("--list", "-l", "--contains", "--merged", "--no-merged") for o in options) and not any(re.match(r"^-[dDmMcCf]", o) for o in options),
        "tag": not args or any(o in ("-l", "--list") for o in options) and "-d" not in options,
        "remote": not words and all(o == "-v" for o in options) or words[:1] in (["show"], ["get-url"]),
        "config": any(o in ("--get", "--list", "-l", "--get-all") for o in options),
        "stash": words[:1] in (["list"], ["show"]),
        "worktree": words[:1] == ["list"],
        "reflog": not words or words[0] == "show",
    }
    if verb in _GIT_READS or lists.get(verb):
        return R0 if not dynamic or verb in ("rev-parse", "merge-base", "cat-file", "status") else R2
    if verb == "commit" and dynamic == shell.QUOTED:
        # The usual `git commit -m "$(cat <<…)"`: a quoted message is one word, so it cannot turn into an option.
        dynamic = any("$" in a and (n == 0 or args[n - 1] not in ("-m", "--message")) for n, a in enumerate(args))
    if dynamic or elsewhere or not place.holds("."):
        return R2
    if verb == "commit" and any(o.startswith(("--no-verify", "-n")) for o in options):
        return R2  # skips the repository's own checks
    if verb in _GIT_WRITES:
        return R1
    local = {
        "branch": len(words) in (1, 2) and not options,
        "tag": bool(words) and not any(re.match(r"^(-d|--delete|-f|--force)", o) for o in options),
        "stash": not words or words[0] in ("push", "save", "pop", "apply"),
        "switch": not any(re.match(r"^(-C|-f|--force|--discard-changes|--force-create)", o) for o in options),
        "checkout": options == ["-b"] and len(words) in (1, 2),
        "restore": options == ["--staged"],
        "reset": not any(re.match(r"^--(hard|merge|keep)", o) for o in options),
    }
    return R1 if local.get(verb) else R2


def _gh(args, dynamic):
    words = []
    rest = list(args)
    while rest and len(words) < 2:
        if rest[0] in ("-R", "--repo"):
            rest = rest[2:]
        elif rest[0].startswith("-"):
            rest = rest[1:]
        else:
            words.append(rest.pop(0))
    group, verb = (words + ["", ""])[:2]
    if verb in _GH_READS.get(group, ()):
        return R0  # its options only choose and format
    if group == "api" and verb != "graphql" and not dynamic:
        # Any field makes it a POST, and --method says so outright.
        changes = [a for a in args if re.match(r"^(-X|--method|-f|-F|--field|--raw-field|--input)", a)]
        return R2 if changes else R0
    return R2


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
        elif re.fullmatch(r"gh [a-z]+ [a-z-]+", t) and not t.startswith("gh api"):
            rules.append(f"Bash({t} *)")
    return rules, once
