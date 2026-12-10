"""Reads turns from Claude Code's session transcripts: what the person asked, and which actions followed.

The same reader serves the replay over old transcripts and the live capture. It keeps the prompt and, of each
tool call, only a template of it: never a tool's output, a file's contents or Claude's replies.
"""
import datetime
import json
import os
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from core import risk

REQUEST, COMMAND = "request", "command"

# Text the interface writes as a user record, which nobody typed.
_NOT_TYPED = re.compile(
    r"^\s*(<(task-notification|system-reminder|local-command-[a-z]+|bash-(input|stdout|stderr)|teammate-message"
    r"|user-memory-input)\b|Caveat: |This session is being continued from a previous conversation)")
_INTERRUPTED = re.compile(r"^\s*\[Request interrupted by user")
_COMMAND_NAME = re.compile(r"<command-name>\s*/?([^<\s]+)\s*</command-name>")
_COMMAND_ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.S)
_COMMAND_MESSAGE = re.compile(r"^\s*<command-(name|message)>")

# The person's own turns. A record with no origin is judged by its text alone (older versions wrote none).
_HUMAN = {"human", "composer", "bridge"}

_CORRECTION = re.compile(
    r"^\W*(no\b(?! (problem|worries|rush|need))|nope\b|wrong\b|not (that|this|what|like|there|yet|quite|the)\b"
    r"|that'?s (not|wrong)|this is (not|wrong)|it'?s (not|still|wrong)|(it|that|this) (still )?(does ?n.?t|did ?n.?t|is ?n.?t)"
    r"|don'?t\b|do not\b|stop\b|undo\b|revert (that|this|it|your)|i (said|meant|asked|told you)|you (forgot|missed|broke"
    r"|should(n'?t| not| have)|did(n'?t| not))|why did you|actually\b|instead\b|still (not|fails|failing|broken|wrong))", re.I)
_CORRECTION_WINDOW = 30 * 60  # seconds between a turn and the next one for it to read as a correction

# Shell words that say nothing about what a run did.
_NOISE = {"", risk.VARIABLE, "cd", "echo", "printf", "export", "set", "true", "false", ":", "sleep", "wait", "pwd", "source", ".",
          "test", "[", "[[", "unset", "exit", "return", "local", "trap", "shift", "read", "eval"}


@dataclass
class Turn:
    id: str
    session: str
    ts: float
    kind: str
    prompt: str
    cwd: str = ""
    repo: str = ""
    branch: str = ""
    command: str = ""      # the slash command a COMMAND turn ran, without its slash
    prev_command: str = ""
    corrected: bool = False
    attachments: bool = False
    files: list = field(default_factory=list)   # globs of the files it wrote
    trace: list = field(default_factory=list)   # [{"t": template, "r": risk, "e": 1 when it failed}, …]
    offset: int = 0        # where the turn's record starts in the transcript


def timestamp(text):
    try:
        return datetime.datetime.fromisoformat((text or "").replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def repo_of(cwd, _cache={}):
    """The repository a directory belongs to: the main clone's root for a work tree; else the directory."""
    if cwd not in _cache:
        _cache[cwd] = _repo_of(cwd)
    return _cache[cwd]


def _repo_of(cwd):
    if not cwd:
        return ""
    for folder in [Path(cwd), *Path(cwd).parents]:
        git = folder / ".git"
        try:
            if git.is_dir():
                return str(folder)
            if git.is_file():
                line = git.read_text(encoding="utf-8", errors="replace").strip()
                m = re.match(r"gitdir: (.*)/\.git/worktrees/", line)
                return m.group(1) if m else str(folder)
        except OSError:
            break
    return cwd


def file_glob(path, root):
    """`src/a/b.py` in the repository is `src/**/*.py`; a file outside it is `<outside>`."""
    if not os.path.isabs(path):
        path = os.path.join(root, path)
    rel = os.path.relpath(path, root) if root else path
    if rel.startswith(".."):
        return "<outside>"
    parts = rel.split(os.sep)
    suffix = os.path.splitext(parts[-1])[1]
    name = "*" + suffix if suffix else parts[-1]
    return name if len(parts) == 1 else f"{parts[0]}/{name}" if len(parts) == 2 else f"{parts[0]}/**/{name}"


def trace_of(tool, tool_input, cwd="", root=""):
    """What one tool call adds to a turn's trace: the template and the risk of each action."""
    items = [{"t": t, "r": r} for t, r in risk.classify(tool, tool_input, cwd, root)]
    return [i for i in items if i["t"] not in _NOISE or i["r"] != risk.R0]


def _text(content):
    """(text, has tool results, has attachments) of a user record's content."""
    if isinstance(content, str):
        return content, False, False
    if not isinstance(content, list):
        return "", False, False
    blocks = [b for b in content if isinstance(b, dict)]
    text = "\n".join(b.get("text") or "" for b in blocks if b.get("type") == "text")
    kinds = {b.get("type") for b in blocks}
    return text, "tool_result" in kinds, bool(kinds - {"text", "tool_result"})


def _clean(value):
    """The same without what no file name or database takes: a NUL, and half of a character that was cut in two."""
    if isinstance(value, str):
        return value.replace("\0", "").encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, list):
        return [_clean(v) for v in value]
    if isinstance(value, dict):
        return {_clean(k): _clean(v) for k, v in value.items()}
    return value


def is_correction(text):
    return bool(_CORRECTION.match(text[:200]))


class Reader:
    """Turns of one transcript. `offset` and `prev_command` resume where an earlier read stopped."""

    def __init__(self, path, offset=0, prev_command=""):
        self.path, self.offset, self.prev_command = path, offset, prev_command

    def __iter__(self):
        turn, seen, calls = None, set(), {}
        last_command = self.prev_command
        with open(self.path, "rb") as f:
            f.seek(self.offset)
            at = self.offset
            for line in f:
                start, at = at, at + len(line)
                if not line.endswith(b"\n"):
                    break  # still being written
                if b'"user"' not in line and b'"assistant"' not in line:
                    continue
                failed = b'"is_error":true' in line
                if b'"tool_result"' in line and not failed and b'"assistant"' not in line:
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if b"\\u" in line:
                    record = _clean(record)
                if not isinstance(record, dict) or record.get("isSidechain"):
                    continue
                message = record.get("message")
                if not isinstance(message, dict):
                    continue
                if record.get("type") == "assistant":
                    if turn is not None:
                        self._add_calls(turn, message.get("content"), seen, calls, record.get("cwd") or turn.cwd)
                    continue
                if record.get("type") != "user":
                    continue
                if failed:
                    for block in message.get("content") or []:
                        if isinstance(block, dict) and block.get("is_error"):
                            for item in calls.get(block.get("tool_use_id"), ()):
                                item["e"] = 1
                new = self._turn(record, message, start)
                if new == "interrupted":
                    if turn is not None:
                        turn.corrected = True
                    continue
                if new is None:
                    continue
                if turn is not None:
                    if new.kind == REQUEST and new.ts - turn.ts < _CORRECTION_WINDOW and is_correction(new.prompt):
                        turn.corrected = True
                    yield turn
                new.prev_command = last_command
                last_command = new.command
                turn, calls = new, {}
        if turn is not None:
            yield turn

    @staticmethod
    def _turn(record, message, start):
        text, is_result, attachments = _text(message.get("content"))
        if _INTERRUPTED.match(text):
            return "interrupted"
        if is_result or record.get("isMeta") or record.get("isCompactSummary"):
            return None
        origin = record.get("origin")
        kind = origin.get("kind") if isinstance(origin, dict) else None
        # A library command that this plugin ran for the person, from the panel, an offer or by itself.
        is_own = kind == "plugin" and origin.get("name") == "selfautomate" and bool(_COMMAND_MESSAGE.match(text))
        if kind is not None and kind not in _HUMAN and not is_own:
            return None
        if record.get("promptSource") in ("system", "sdk") or str(record.get("entrypoint", "")).startswith("sdk"):
            return None
        if not text.strip() or _NOT_TYPED.match(text):
            return None
        command = ""
        # The interface writes a command's record itself, with no source. The same text typed or pasted is only text.
        if _COMMAND_MESSAGE.match(text) and record.get("promptSource") is None:
            name = _COMMAND_NAME.search(text)
            if not name:
                return None
            args = _COMMAND_ARGS.search(text)
            command, text = name.group(1), args.group(1).strip() if args else ""
        cwd = record.get("cwd") or ""
        return Turn(
            id=str(record.get("uuid") or f"{record.get('sessionId')}:{start}"),
            session=str(record.get("sessionId") or ""), ts=timestamp(record.get("timestamp")),
            kind=COMMAND if command else REQUEST, prompt=text, command=command, cwd=cwd, repo=repo_of(cwd),
            branch=record.get("gitBranch") or "", attachments=attachments, offset=start)

    @staticmethod
    def _add_calls(turn, content, seen, calls, cwd):
        """`cwd`: where the session stood at this call. An earlier one may have left the work tree for good."""
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict) or block.get("type") != "tool_use" or block.get("id") in seen:
                continue
            seen.add(block.get("id"))
            tool, tool_input = str(block.get("name") or ""), block.get("input")
            tool_input = tool_input if isinstance(tool_input, dict) else {}
            root = tree_root(turn.cwd, turn.repo)
            items = trace_of(tool, tool_input, cwd, root)
            calls[block.get("id")] = items
            turn.trace.extend(items)
            path = tool_input.get("file_path") or tool_input.get("notebook_path")
            if tool in ("Edit", "Write", "NotebookEdit") and isinstance(path, str):
                glob = file_glob(path, root)
                if glob not in turn.files:
                    turn.files.append(glob)


@lru_cache(maxsize=1024)
def tree_root(cwd, repo):
    """The root of the tree the session stands in: the work tree's own, not the main clone's."""
    for folder in [Path(cwd), *Path(cwd).parents]:
        if (folder / ".git").exists():
            return str(folder)
    return repo or cwd


def read_turns(path, offset=0, prev_command=""):
    return iter(Reader(path, offset, prev_command))
