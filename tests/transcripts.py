"""Builds transcripts in the shape Claude Code writes them, for the tests."""
import datetime
import json
import os
import uuid


class Transcript:
    def __init__(self, session="s1", cwd="/work/app", start="2026-11-01T10:00:00+00:00", entrypoint="cli"):
        self.session, self.cwd, self.entrypoint = session, cwd, entrypoint
        self.now = datetime.datetime.fromisoformat(start)
        self.records = []

    def _add(self, kind, content, **extra):
        self.now += datetime.timedelta(seconds=extra.pop("after", 5))
        record = {
            "type": kind, "uuid": str(uuid.uuid4()), "sessionId": self.session, "cwd": self.cwd, "gitBranch": "main",
            "timestamp": self.now.isoformat().replace("+00:00", "Z"), "isSidechain": False, "entrypoint": self.entrypoint,
            "message": {"role": kind, "content": content}, **extra}
        self.records.append(record)
        return record

    def prompt(self, text, **extra):
        extra.setdefault("origin", {"kind": "human"})
        extra.setdefault("promptSource", "typed")
        return self._add("user", text, **extra)

    def command(self, name, args=""):
        text = f"<command-name>/{name}</command-name>\n<command-message>{name}</command-message>\n<command-args>{args}</command-args>"
        return self._add("user", text)

    def tool(self, name, error=False, **tool_input):
        call = f"toolu_{uuid.uuid4().hex}"
        self._add("assistant", [{"type": "tool_use", "id": call, "name": name, "input": tool_input}])
        result = {"type": "tool_result", "tool_use_id": call, "content": "SECRET OUTPUT"}
        if error:
            result["is_error"] = True
        self._add("user", [result])
        return self

    def bash(self, command, error=False):
        return self.tool("Bash", error=error, command=command)

    def reply(self, text="Done."):
        return self._add("assistant", [{"type": "text", "text": text}])

    def write(self, path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            for record in self.records:
                f.write(json.dumps(record, separators=(",", ":")) + "\n")
        return path
