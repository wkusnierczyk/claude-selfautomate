import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from core import config, draft, library, verify
from core.capture import Turn
from core.cluster import DAY, Miner
from core.library import Refused
from core.store import Store

WORDS = {"title": "Update the changelog", "description": "Adds an entry", "steps": ["Read the log", "Write the entry for {version}"], "notes": []}


def stream(*calls, **more):
    """What `claude -p --output-format stream-json` prints for a run that made these tool calls."""
    events = [{"type": "system", "subtype": "init"}]
    for name, given in calls:
        events.append({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": name, "input": given}]}, **more})
    return "\n".join(json.dumps(e) for e in [*events, {"type": "result", "is_error": False}]) + "\nnot json\n"


class VerifyTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(os.path.realpath(d.name))
        self.repo = self.dir / "repo"
        patch = mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull, "TMPDIR": d.name})
        patch.start()
        self.addCleanup(patch.stop)
        tempfile.tempdir = None
        self.addCleanup(setattr, tempfile, "tempdir", None)
        self.git("init", "-q", str(self.repo), where=self.dir)
        (self.repo / "CHANGELOG.md").write_text("x\n")
        self.git("add", "-A")
        self.git("-c", "user.name=x", "-c", "user.email=x@x", "commit", "-q", "-m", "x")
        self.branch = self.git("branch", "--show-current").strip()
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        self.config = {**config.DEFAULTS, "library_dir": str(self.dir / "lib")}
        self.cluster = self.add()
        draft.make(self.store, self.cluster, self.config, ask=lambda *_: WORDS)

    def git(self, *args, where=None):
        return subprocess.run(["git", *args], cwd=where or self.repo, check=True, capture_output=True, text=True).stdout

    def add(self, repo=None, trace=(("git log", "R0"), ("Edit", "R1")), what="changelog"):
        for day in range(3):
            found = Miner(self.store).add(Turn(id=f"{what}{day}", session=f"s{day}", ts=1.7e9 + day * DAY, kind="request", repo=repo or str(self.repo),
                                               prompt=f"update the {what} for 2.{day}.0", trace=[{"t": t, "r": r} for t, r in trace]))
        return found

    def verify(self, out=None, cluster=None, error=None, code=0, inside_git=()):
        self.said = []
        def run(command, **kw):
            self.command, self.kw = command, kw
            self.tree = Path(kw["cwd"])
            self.seen = sorted(p.name for p in self.tree.iterdir())
            plugin = Path(command[command.index("--plugin-dir") + 1])
            self.skill = (plugin / "skills/update-changelog/SKILL.md").read_text()
            (self.tree / "CHANGELOG.md").write_text("changed by the run\n")
            for inside in inside_git:
                self.said.append(subprocess.run(["git", *inside], cwd=self.tree, capture_output=True, text=True).stdout.strip())
            if error:
                raise error
            return subprocess.CompletedProcess(command, code, out, "boom")
        return verify.verify(self.store, cluster or self.cluster, run)

    def good(self):
        return stream(("Skill", {"skill": "x"}), ("Bash", {"command": "git log --oneline"}), ("Edit", {"file_path": "CHANGELOG.md"}))

    def left(self):
        """What a verification may leave behind: nothing."""
        self.assertEqual([p.name for p in self.dir.iterdir() if p.name.startswith("selfautomate-")], [])
        self.assertEqual(len(self.git("worktree", "list").splitlines()), 1)
        self.assertEqual(self.git("branch", "--list").split(), ["*", self.branch])
        self.assertEqual(self.git("tag", "--list"), "")
        self.assertEqual((self.repo / "CHANGELOG.md").read_text(), "x\n")
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_a_run_like_the_past_ones_passes(self):
        result = self.verify(self.good())
        self.assertEqual({k: result[k] for k in ("ok", "missing", "extra", "worse")}, {"ok": True, "missing": [], "extra": [], "worse": []})
        self.assertEqual(self.seen, [".git", "CHANGELOG.md"])
        self.assertEqual(self.command[2], "/selfautomate-library:update-changelog 2.2.0")
        self.assertIn("Write the entry for $version", self.skill)
        self.left()
        self.assertEqual(library.accept(self.store, self.cluster, config=self.config)["name"], "update-changelog")

    def test_looking_around_more_is_no_difference(self):
        more = [("Bash", {"command": c}) for c in ("git tag --sort=-v:refname", "git show", "git ls-files", "gh pr list", "git blame x")]
        out = stream(*more, ("Bash", {"command": "git log"}), ("Edit", {"file_path": "CHANGELOG.md"}))
        self.assertTrue(self.verify(out)["ok"])

    def test_writing_a_file_anew_is_editing_it(self):
        self.assertTrue(self.verify(stream(("Bash", {"command": "git log"}), ("Write", {"file_path": "CHANGELOG.md"})))["ok"])

    def test_it_may_use_only_what_the_past_runs_used(self):
        self.verify(self.good())
        allowed = self.command[self.command.index("--allowedTools") + 1].split(",")
        self.assertEqual(allowed, ["Edit(./**)", "Glob", "Grep", "Read", "Write(./**)"])
        for option, value in (("--permission-mode", "dontAsk"), ("--setting-sources", "")):
            self.assertEqual(self.command[self.command.index(option) + 1], value)
        self.assertEqual(self.kw["env"]["SELFAUTOMATE_DISABLED"], "1")

    def test_a_draft_that_only_reads_may_not_write(self):
        self.assertEqual(verify.rules_for([[{"t": "git log", "r": "R0"}, {"t": "git push", "r": "R2"}, {"t": "Edit", "r": "R2"}]]), ["Glob", "Grep", "Read"])

    def test_no_program_is_allowed_that_could_write_or_run_with_some_argument(self):
        """A rule covers every argument: `xargs touch`, `sed -n 'w file'`, `git log --output=file`, a test that the run wrote."""
        used = ["ls", "cat", "xargs", "sed", "awk", "find", "sort", "tee", "git log", "git stash", "pytest", "make test", "cp", "python", "gh pr list", "jq"]
        self.assertEqual(verify.rules_for([[{"t": t, "r": "R0"} for t in used], [{"t": "ls", "r": "R2"}, {"t": "Write", "r": "R1"}]]),
                         ["Bash(cat *)", "Bash(cat)", "Bash(jq *)", "Bash(jq)", "Bash(ls *)", "Bash(ls)", "Edit(./**)", "Glob", "Grep", "Read", "Write(./**)"])

    def test_the_copy_shares_nothing_with_the_repository(self):
        (self.repo / "CHANGELOG.md").write_text("parked work\n")
        self.git("-c", "user.name=x", "-c", "user.email=x@x", "stash")
        self.git("tag", "v1")
        self.verify(self.good(), inside_git=(["stash", "list"], ["remote"], ["tag", "--list"], ["stash", "drop"], ["branch", "-D", self.branch], ["tag", "mine"]))
        self.assertEqual(self.said[:3], ["", "", ""])
        self.assertEqual(len(self.git("stash", "list").splitlines()), 1)
        self.assertEqual((self.git("tag", "--list").split(), self.git("branch", "--list").split()), (["v1"], ["*", self.branch]))
        self.assertEqual(self.git("worktree", "list").count("\n"), 1)

    def test_what_a_killed_trial_left_is_swept_by_the_next(self):
        old, new = self.dir / "selfautomate-old", self.dir / "selfautomate-new"
        for folder in (old, new, self.dir / "other-old"):
            (folder / "tree").mkdir(parents=True)
        for folder in (old, self.dir / "other-old"):
            os.utime(folder, (time.time() - 2 * verify.STALE,) * 2)
        self.verify(self.good())
        self.assertEqual(sorted(p.name for p in self.dir.iterdir() if "-" in p.name), ["other-old", "selfautomate-new"])

    def test_a_run_that_takes_too_long_goes_with_its_children(self):
        mark = self.dir / "pid"
        with self.assertRaises(subprocess.TimeoutExpired):
            verify._run(["sh", "-c", f"sleep 30 & echo $! > {mark}; wait"], timeout=1, cwd=self.dir)
        time.sleep(0.2)
        with self.assertRaises(ProcessLookupError):
            os.kill(int(mark.read_text()), 0)

    def test_stopped_by_the_mod_it_still_cleans_up(self):
        script = (
            "import sys, time\n"
            "from core import verify\n"
            "from tests.test_verify import VerifyTest\n"
            "t = VerifyTest('test_r2_is_never_run'); t.setUp()\n"
            "def run(command, **kw):\n"
            "    print(kw['cwd'], flush=True); time.sleep(30)\n"
            "verify.verify(t.store, t.cluster, run)\n")
        child = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True, cwd=Path(__file__).resolve().parent.parent)
        tree = Path(child.stdout.readline().strip())
        self.assertTrue(tree.is_dir())
        child.send_signal(signal.SIGTERM)
        self.assertEqual(child.wait(timeout=20), 143)
        child.stdout.close()
        self.assertFalse(tree.parent.exists())

    def test_another_run_blocks_acceptance_until_it_is_drafted_again(self):
        result = self.verify(stream(("Bash", {"command": "ls && git add -A && git commit -m x"})))
        self.assertEqual((result["ok"], result["missing"], result["extra"]), (False, ["git log", "Edit"], ["git add", "git commit"]))
        with self.assertRaisesRegex(Refused, "trial run"):
            library.accept(self.store, self.cluster, config=self.config)
        draft.make(self.store, self.cluster, self.config, ask=lambda *_: WORDS)
        library.accept(self.store, self.cluster, config=self.config)

    def test_an_action_worse_than_its_class_fails_it(self):
        result = self.verify(stream(("Bash", {"command": "git log && git push"}), ("Edit", {"file_path": "CHANGELOG.md"})))
        self.assertEqual((result["ok"], result["worse"]), (False, ["git push"]))

    def test_what_a_subagent_did_is_not_the_drafts(self):
        self.assertFalse(self.verify(stream(("Bash", {"command": "git log"}), ("Edit", {"file_path": "a"}), parent_tool_use_id="x"))["ok"])

    def test_nothing_is_left_behind_whatever_happens(self):
        for kw, why in (({"error": subprocess.TimeoutExpired("claude", 1)}, "longer than"), ({"error": FileNotFoundError()}, "could not be run"), ({"out": "", "code": 1}, "failed: boom")):
            with self.assertRaisesRegex(Refused, why):
                self.verify(**kw)
            self.left()
        with self.assertRaises(KeyboardInterrupt):
            self.verify(error=KeyboardInterrupt())
        self.left()

    def test_r2_is_never_run(self):
        cluster = self.add(trace=(("git push", "R2"),), what="site")
        draft.make(self.store, cluster, self.config, use_model=False)
        with self.assertRaisesRegex(Refused, "R2, because of git push"):
            self.verify(self.good(), cluster)

    def test_without_a_run_to_repeat(self):
        cluster = self.add(repo="/gone", what="readme")
        draft.make(self.store, cluster, self.config, use_model=False)
        with self.assertRaisesRegex(Refused, "can be repeated"):
            self.verify(self.good(), cluster)
        with self.assertRaisesRegex(Refused, "Draft it first"):
            self.verify(self.good(), 99)


if __name__ == "__main__":
    unittest.main()
