import json
import os
import tempfile
import unittest

from core import capture
from tests.transcripts import Transcript


class CaptureTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, "p", "s.jsonl")

    def turns(self, transcript, **kw):
        return list(capture.read_turns(transcript.write(self.path), **kw))

    def test_a_turn(self):
        t = Transcript()
        t.prompt("update the changelog for 2.4.1")
        t.bash("git log --oneline | head -5")
        t.tool("Edit", file_path="/work/app/docs/log/CHANGELOG.md", old_string="SECRET", new_string="SECRET")
        t.bash("uv run pytest -k foo", error=True)
        t.reply("SECRET reply")
        [turn] = self.turns(t)
        self.assertEqual((turn.kind, turn.prompt, turn.session, turn.branch), ("request", "update the changelog for 2.4.1", "s1", "main"))
        self.assertEqual([i["t"] for i in turn.trace], ["git log", "head", "Edit", "pytest"])
        self.assertEqual([i.get("e") for i in turn.trace], [None, None, None, 1])
        self.assertEqual(turn.files, ["docs/**/*.md"])
        self.assertEqual(turn.repo, "/work/app")
        self.assertNotIn("SECRET", repr(turn))

    def test_what_nobody_typed_is_skipped(self):
        t = Transcript()
        t.prompt("<task-notification>x</task-notification>", origin={"kind": "task-notification"}, promptSource="system")
        t.prompt("run the nightly report", origin={"kind": "scheduled-trigger"}, promptSource="system")
        t.prompt("hello from a peer", origin={"kind": "peer"}, promptSource="system", isMeta=True)
        t.prompt("a skill's body", isMeta=True, origin=None, promptSource=None)
        t.prompt("do it in the subagent", isSidechain=True)
        t.prompt("This session is being continued from a previous conversation…", origin=None, promptSource=None)
        t.prompt("<system-reminder>x</system-reminder>", origin=None, promptSource=None)
        self.assertEqual(self.turns(t), [])
        t = Transcript(entrypoint="sdk-cli")
        t.prompt("scripted", origin=None, promptSource="sdk")
        self.assertEqual(self.turns(t), [])

    def test_older_records_without_an_origin(self):
        t = Transcript()
        t.prompt("fix the tests", origin=None, promptSource=None)
        self.assertEqual([x.prompt for x in self.turns(t)], ["fix the tests"])

    def test_commands_and_the_previous_command(self):
        t = Transcript()
        t.command("release", "1.2.3")
        t.bash("git tag v1.2.3")
        t.prompt("update the changelog")
        t.prompt("thanks, next one")
        release, changelog, after = self.turns(t)
        self.assertEqual((release.kind, release.command, release.prompt), ("command", "release", "1.2.3"))
        self.assertEqual([i["t"] for i in release.trace], ["git tag"])
        self.assertEqual((changelog.prev_command, after.prev_command), ("release", ""))

    def test_a_command_the_plugin_ran_for_the_person(self):
        t = Transcript()
        t.command("selfautomate-library:list-files")
        t.records[-1]["origin"] = {"kind": "plugin", "name": "selfautomate"}
        t.prompt("Base directory for this skill: /x", isMeta=True, origin={"kind": "plugin", "name": "selfautomate"}, promptSource=None)
        t.bash("ls -la")
        t.prompt("count the words")
        ran, after = self.turns(t)
        self.assertEqual((ran.kind, ran.command), ("command", "selfautomate-library:list-files"))
        self.assertEqual(after.prev_command, "selfautomate-library:list-files")

    def test_what_plugins_say_otherwise_is_skipped(self):
        t = Transcript()
        t.prompt("deploy the site", origin={"kind": "plugin", "name": "selfautomate"}, promptSource=None)
        t.command("deploy")
        t.records[-1]["origin"] = {"kind": "plugin", "name": "another"}
        self.assertEqual(self.turns(t), [])

    def test_a_call_is_judged_where_the_session_stood(self):
        root = os.path.join(self.dir.name, "r")
        os.makedirs(os.path.join(root, ".git"))
        t = Transcript(cwd=root)
        t.prompt("commit it")
        t.bash("git commit -m x")
        t.cwd = self.dir.name
        t.bash("git commit -m x")
        self.assertEqual([i["r"] for i in self.turns(t)[0].trace], ["R1", "R2"])

    def test_a_key_on_a_command_line_is_not_in_the_trace(self):
        t = Transcript()
        t.prompt("deploy it")
        for command in ("vercel --token Ab3dEfGh deploy", "kubectl --token abcdef get pods", "docker --password hunter login", "npm --otp abcdef publish",
                        "fly -t abcdef deploy", "heroku --api-key abcdef run", "sk-" + "ant-api03-" + "a1B2" * 9 + " x", "git push hunter", "gh secret set abcdef"):
            t.bash(command)
        for item in self.turns(t)[0].trace:
            for secret in ("Ab3dEfGh", "abcdef", "hunter", "a1B2"):
                self.assertNotIn(secret, item["t"])

    def test_corrections(self):
        for text, expected in {
            "no, use the other file": True, "that's wrong": True, "I meant the README": True, "undo that": True,
            "it still fails": False, "it's still broken": True, "you forgot the tests": True,
            "now update the docs": False, "no problem, go on": False, "note the version": False,
        }.items():
            with self.subTest(text):
                t = Transcript()
                t.prompt("do the thing")
                t.prompt(text)
                self.assertEqual(self.turns(t)[0].corrected, expected)

    def test_a_late_no_is_not_a_correction(self):
        t = Transcript()
        t.prompt("do the thing")
        t.prompt("no, use the other file", after=3 * 3600)
        self.assertFalse(self.turns(t)[0].corrected)

    def test_an_interrupt_corrects_and_is_no_turn(self):
        t = Transcript()
        t.prompt("do the thing")
        t.prompt([{"type": "text", "text": "[Request interrupted by user for tool use]"}], origin=None, promptSource=None)
        [turn] = self.turns(t)
        self.assertTrue(turn.corrected)

    def test_unknown_and_broken_lines_are_ignored(self):
        t = Transcript()
        t.prompt("one")
        t.records.append({"type": "some-new-kind", "user": 1})
        t.prompt("two")
        t.write(self.path)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write('{"type":"user", broken\n')
            f.write(json.dumps({"type": "user", "message": "odd"}) + "\n")
            f.write('{"type":"user","message":{"content":"half a li')
        self.assertEqual([x.prompt for x in capture.read_turns(self.path)], ["one", "two"])

    def test_resuming_from_the_last_turn_gives_the_same_turns(self):
        t = Transcript()
        t.command("release", "1")
        t.prompt("one")
        t.bash("make")
        whole = self.turns(t)
        last = whole[-1]
        again = list(capture.read_turns(self.path, offset=last.offset, prev_command=last.prev_command))
        self.assertEqual(again, [last])

    def test_a_work_tree_belongs_to_its_main_clone(self):
        main, tree = os.path.join(self.dir.name, "main"), os.path.join(self.dir.name, "tree")
        os.makedirs(os.path.join(main, ".git", "worktrees", "tree"))
        os.makedirs(os.path.join(tree, "src"))
        with open(os.path.join(tree, ".git"), "w", encoding="utf-8") as f:
            f.write(f"gitdir: {main}/.git/worktrees/tree\n")
        self.assertEqual(capture.repo_of(os.path.join(tree, "src")), main)
        t = Transcript(cwd=os.path.join(tree, "src"))
        t.prompt("edit it")
        t.tool("Write", file_path=os.path.join(tree, "src", "a", "b.py"), content="x")
        t.tool("Write", file_path="/etc/hosts", content="x")
        self.assertEqual(self.turns(t)[0].files, ["src/**/*.py", "<outside>"])


if __name__ == "__main__":
    unittest.main()
