import json
import os
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core import config, draft, library, match
from core.capture import Turn
from core.cluster import DAY, Miner
from core.library import Refused
from core.store import Store


class LibraryTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.config = {**config.DEFAULTS, "library_dir": str(self.dir / "lib")}
        # Not the settings of whoever runs the tests: a global ignore of .claude/, say.
        patch = mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull, "XDG_CONFIG_HOME": str(self.dir / "none")})
        patch.start()
        self.addCleanup(patch.stop)
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        self.n = 0

    def cluster(self, what="changelog"):
        for day in range(3):
            self.n += 1
            found = Miner(self.store).add(Turn(id=f"t{self.n}", session=f"s{day}", ts=1.7e9 + day * DAY, kind="request", repo="/r",
                                               prompt=f"update the {what} for 2.{day}.0", trace=[{"t": "git log", "r": "R0"}, {"t": "Edit", "r": "R1"}]))
        return found

    def repo(self):
        repo = self.dir / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        return repo

    def accept(self, cluster, **kw):
        return library.accept(self.store, cluster, config=self.config, **kw)

    def log(self):
        return subprocess.run(["git", "log", "--format=%s"], cwd=self.dir / "lib", capture_output=True, text=True, check=True).stdout.splitlines()

    def test_accept_edit_remove_are_one_commit_each(self):
        c = self.accept(self.cluster())
        skill = self.dir / "lib/skills/update-changelog/SKILL.md"
        self.assertEqual((c["name"], c["risk"], c["level"], c["opted_in"], c["path"]), ("update-changelog", "R1", 1, 0, str(skill)))
        self.assertIn("update the changelog for $version", skill.read_text())
        self.assertNotIn("cluster", skill.read_text())
        skill.write_text(skill.read_text() + "\nAlso sort it.\n")
        self.assertEqual(library.sync(self.store, self.config), (["update-changelog"], []))
        self.assertEqual(library.sync(self.store, self.config), ([], []))
        self.assertEqual(library.get(self.store, c["id"])["version"], 2)
        library.remove(self.store, c["id"], self.config)
        self.assertFalse(skill.exists())
        self.assertEqual(self.log(), ["Remove update-changelog", "Edit update-changelog", "Add update-changelog", "Start the library"])
        self.assertEqual(library.active(self.store), [])
        with self.assertRaises(Refused):
            library.remove(self.store, c["id"], self.config)

    def test_the_library_is_a_valid_marketplace_and_plugin(self):
        self.accept(self.cluster())
        plugin = json.loads((self.dir / "lib/.claude-plugin/plugin.json").read_text())
        market = json.loads((self.dir / "lib/.claude-plugin/marketplace.json").read_text())
        self.assertEqual(plugin["name"], market["plugins"][0]["name"])

    def test_an_edit_by_hand_disarms(self):
        c = self.accept(self.cluster())
        self.store.run("UPDATE commands SET level=4, opted_in=1")
        path = Path(c["path"])
        path.write_text(path.read_text().replace("disable-model-invocation", "x") + "\nThen push.\n")
        library.sync(self.store, self.config)
        c = library.get(self.store, c["id"])
        self.assertEqual((c["level"], c["opted_in"], c["risk"], c["risk_by"]), (2, 0, "R2", "an edit"))

    def test_deleted_by_hand(self):
        c = self.accept(self.cluster())
        os.remove(c["path"])
        self.assertEqual(library.sync(self.store, self.config), ([], ["update-changelog"]))
        self.assertEqual(self.log()[0], "Remove update-changelog")

    def test_a_clash_is_refused_and_leaves_things_as_they_were(self):
        self.accept(self.cluster())
        other = self.cluster("readme")
        with self.assertRaisesRegex(Refused, "named update-changelog already"):
            self.accept(other, name="update-changelog")
        self.accept(other, name="update-readme")
        with self.assertRaisesRegex(Refused, "accepted already"):
            self.accept(other, name="again")
        self.assertEqual(len(self.log()), 3)

    def test_names_that_leave_the_library_are_refused(self):
        cluster = self.cluster()
        for name in ("../x", "a/b", "", ".", "A", "a b", "-a", "a" * 65, "a\n"):
            if name:
                with self.assertRaises(Refused, msg=name):
                    self.accept(cluster, name=name)
        self.assertEqual(library.active(self.store), [])

    def test_a_removed_name_can_be_used_again(self):
        c = self.accept(self.cluster())
        library.remove(self.store, c["id"], self.config)
        self.assertEqual(self.accept(self.cluster("readme"), name="update-changelog")["version"], 1)

    def test_project_scope_writes_and_leaves_the_commit_to_the_person(self):
        repo = self.repo()
        c = self.accept(self.cluster(), scope="project", repo=str(repo))
        self.assertFalse(c["ignored_by_git"])
        self.assertTrue((repo / ".claude/skills/update-changelog/SKILL.md").exists())
        status = subprocess.run(["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True, check=True).stdout
        self.assertEqual(status, "?? .claude/\n")
        self.assertFalse((self.dir / "lib").exists())
        self.assertEqual(library.invocation(c, ["2.4.1"]), "/update-changelog 2.4.1")
        with self.assertRaisesRegex(Refused, "belongs to the repository"):
            library.remove(self.store, c["id"], self.config)
        for kw in ({"repo": ""}, {"repo": str(self.dir)}, {"repo": str(repo), "name": "clear"}):
            with self.assertRaises(Refused):
                self.accept(self.cluster("readme"), scope="project", **kw)

    def test_project_scope_says_when_git_ignores_the_file(self):
        repo = self.repo()
        (repo / ".gitignore").write_text(".claude/\n")
        self.assertTrue(self.accept(self.cluster(), scope="project", repo=str(repo))["ignored_by_git"])

    def test_a_folder_that_is_something_else_is_left_alone(self):
        (self.dir / "lib").mkdir()
        (self.dir / "lib/precious.txt").write_text("x")
        with self.assertRaisesRegex(Refused, "not a selfautomate library"):
            self.accept(self.cluster())
        self.assertEqual(os.listdir(self.dir / "lib"), ["precious.txt"])

    def test_a_failed_commit_leaves_no_skill(self):
        self.accept(self.cluster())
        lock = self.dir / "lib/.git/index.lock"
        lock.write_text("")
        other = self.cluster("readme")
        with self.assertRaisesRegex(Refused, "git add failed"):
            self.accept(other)
        self.assertFalse((self.dir / "lib/skills/update-readme").exists())
        lock.unlink()
        self.accept(other)

    def test_arguments_come_back_as_they_went_in(self):
        c = {"name": "x", "scope": "project"}
        for args in (["2.4.1"], ["src/a b.py", "it's"], ['"; rm x'], ["$HOME `id` \\"], ["a\nb"], ["#12", "--flag"], [""]):
            line = library.invocation(c, args)
            self.assertNotIn("\n", line)
            self.assertEqual(shlex.split(line)[1:], [" ".join(a.split()) for a in args])
        self.assertEqual(library.invocation({"name": "x", "scope": "user"}), "/selfautomate-library:x")

    def test_levels_stay_under_the_cap(self):
        c = self.accept(self.cluster())
        self.assertEqual(library.set_level(self.store, c["id"], 2)["level"], 2)
        self.assertEqual(library.set_level(self.store, c["id"], 0)["level"], 0)
        with self.assertRaisesRegex(Refused, "R1, because of Edit: at most countdown"):
            library.set_level(self.store, c["id"], 4)
        for level in (-1, 5):
            with self.assertRaises(Refused):
                library.set_level(self.store, c["id"], level)
        with self.assertRaisesRegex(Refused, "opt-in of its own"):
            library.set_level(self.store, c["id"], 3)

    def test_a_change_of_level_withdraws_the_opt_in(self):
        c = self.accept(self.cluster())
        self.store.run("UPDATE commands SET opted_in=1")
        self.assertEqual(library.set_level(self.store, c["id"], 1)["opted_in"], 0)

    def test_snooze(self):
        c = library.snooze(self.store, self.accept(self.cluster())["id"], 7)
        self.assertEqual((library.level_now(c), library.level_now(c, c["snoozed_until"] + 1)), (0, 1))
        self.assertIsNone(match.find(self.store, "update the changelog for 9.0.0", "/r", self.config))
        self.assertEqual(library.level_now(library.set_level(self.store, c["id"], 1)), 1)
        for days in (0, -1, 400):
            with self.assertRaises(Refused):
                library.snooze(self.store, c["id"], days)

    def test_retire_and_restore_keep_the_text(self):
        c = self.accept(self.cluster())
        text = Path(c["path"]).read_text()
        self.store.run("UPDATE commands SET level=2, opted_in=1")
        r = library.retire(self.store, c["id"], self.config)
        self.assertEqual((r["status"], r["opted_in"], Path(r["path"]).read_text()), ("retired", 0, text))
        self.assertFalse(Path(c["path"]).exists())
        self.assertEqual(library.active(self.store), [])
        with self.assertRaises(Refused):
            library.set_level(self.store, c["id"], 2)
        with self.assertRaises(Refused):
            library.retire(self.store, c["id"], self.config)
        b = library.restore(self.store, c["id"], self.config)
        self.assertEqual((b["status"], b["level"], b["path"], Path(b["path"]).read_text()), ("active", 1, c["path"], text))
        self.assertEqual(library.sync(self.store, self.config), ([], []))
        self.assertEqual(self.log()[:2], ["Restore update-changelog", "Retire update-changelog"])

    def test_a_retired_command_can_be_removed(self):
        c = library.retire(self.store, self.accept(self.cluster())["id"], self.config)
        library.remove(self.store, c["id"], self.config)
        self.assertFalse(Path(c["path"]).exists())
        self.assertEqual(self.log()[0], "Remove update-changelog")

    def test_a_retired_command_keeps_its_name(self):
        c = library.retire(self.store, self.accept(self.cluster())["id"], self.config)
        other = self.cluster("readme")
        with self.assertRaisesRegex(Refused, "retired command named update-changelog"):
            self.accept(other, name="update-changelog")
        library.remove(self.store, c["id"], self.config)
        self.accept(other, name="update-changelog")

    def test_dismiss(self):
        cluster = self.cluster()
        draft.make(self.store, cluster, self.config, use_model=False)
        library.dismiss(self.store, cluster)
        self.assertIsNone(draft.stored(self.store, cluster))
        self.assertEqual(self.store.one("SELECT status FROM clusters")["status"], "dismissed")
        with self.assertRaises(Refused):
            library.dismiss(self.store, cluster)

    def test_a_changed_folder_setting_does_not_strand_the_commands(self):
        first = self.accept(self.cluster())
        self.store.set_meta("registered", str(self.dir / "lib"))
        self.config = {**self.config, "library_dir": str(self.dir / "elsewhere")}
        second = self.accept(self.cluster("homepage banner"))
        self.assertTrue(second["path"].startswith(str(self.dir / "lib") + os.sep))
        self.assertEqual(library.retire(self.store, first["id"], self.config)["status"], library.RETIRED)
        self.assertEqual(library.restore(self.store, first["id"], self.config)["status"], library.ACTIVE)
        library.remove(self.store, first["id"], self.config)
        self.assertFalse((self.dir / "elsewhere").exists())
        self.assertTrue(library.is_registered(self.store, self.config))
        told = library.take_notices(self.store)
        self.assertEqual(len(told), 1)
        self.assertRegex(told[0], "stays in .*lib, where its commands are")
        library.sync(self.store, self.config)
        self.assertEqual(library.take_notices(self.store), [])

    def test_a_folder_moved_by_hand_is_taken_up_and_installed_anew(self):
        c = self.accept(self.cluster())
        self.store.set_meta("registered", str(self.dir / "lib"))
        (self.dir / "lib").rename(self.dir / "moved")
        self.config = {**self.config, "library_dir": str(self.dir / "moved")}
        self.assertEqual(library.sync(self.store, self.config), ([], []))
        moved = library.get(self.store, c["id"])
        self.assertEqual((moved["status"], moved["path"]), (library.ACTIVE, str(self.dir / "moved/skills/update-changelog/SKILL.md")))
        self.assertFalse(library.is_registered(self.store, self.config))
        self.assertRegex(library.take_notices(self.store)[0], "now in .*moved")
        self.assertEqual(library.retire(self.store, c["id"], self.config)["status"], library.RETIRED)

    def test_an_empty_library_follows_the_setting(self):
        c = self.accept(self.cluster())
        library.remove(self.store, c["id"], self.config)
        self.config = {**self.config, "library_dir": str(self.dir / "new")}
        self.assertTrue(self.accept(self.cluster("homepage banner"))["path"].startswith(str(self.dir / "new") + os.sep))
        self.assertEqual(library.take_notices(self.store), [])

    def test_a_move_that_is_refused_leaves_nothing(self):
        c = self.accept(self.cluster())
        real = library._git

        def git(where, *args, **kw):
            if args[0] == "commit":
                raise Refused("git commit failed in the library")
            return real(where, *args, **kw)
        with mock.patch.object(library, "_git", git), self.assertRaises(Refused):
            library.retire(self.store, c["id"], self.config)
        self.assertFalse((self.dir / "lib/retired").exists())
        self.assertTrue((self.dir / "lib/skills/update-changelog/SKILL.md").exists())
        self.assertEqual(library.get(self.store, c["id"])["status"], library.ACTIVE)
        self.assertEqual(subprocess.run(["git", "status", "--porcelain"], cwd=self.dir / "lib", capture_output=True, text=True).stdout, "")
        self.assertEqual(library.retire(self.store, c["id"], self.config)["status"], library.RETIRED)

    def test_git_missing_or_hanging_is_said_in_words(self):
        cluster = self.cluster()
        with mock.patch.dict(os.environ, {"PATH": str(self.dir / "nowhere")}), self.assertRaisesRegex(Refused, "git is needed"):
            self.accept(cluster)
        with mock.patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("git", 30)), self.assertRaisesRegex(Refused, "took longer than half a minute"):
            self.accept(cluster)

    def test_register(self):
        calls = []

        def run(command, **_):
            calls.append(command[2:])
            return subprocess.CompletedProcess(command, 1 if "marketplace" in command else 0, "", "Marketplace is already added")

        library.register(self.config, run)
        self.assertEqual(calls, [["marketplace", "add", str(self.dir / "lib")], ["install", "selfautomate-library@selfautomate-library"]])
        with self.assertRaisesRegex(Refused, "failed: no network"):
            library.register(self.config, lambda c, **_: subprocess.CompletedProcess(c, 1, "", "no network"))


if __name__ == "__main__":
    unittest.main()
