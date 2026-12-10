import os
import tempfile
import time
import unittest
from unittest import mock

from core import config, library, match, slots
from core.capture import Turn
from core.cluster import DAY, Miner
from core.store import Store


class MatchTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        patch = mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull})
        patch.start()
        self.addCleanup(patch.stop)
        self.config = {**config.DEFAULTS, "library_dir": os.path.join(d.name, "lib")}
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        self.n = 0
        self.changelog = self.command(["update the changelog for 2.4.1", "please update the changelog for 2.5.0", "update changelog for 2.6.0"])
        self.deploy = self.command(["deploy", "deploy.", "ok deploy"], trace=("npm test", "wrangler deploy"), risk="R2")
        self.polish = self.command(["translate the strings to polish", "translate the strings to german", "translate the strings to czech"], trace=("Write",))

    def command(self, prompts, trace=("git log", "Edit"), risk="R1", **kw):
        for day, prompt in enumerate(prompts):
            self.n += 1
            cluster = Miner(self.store).add(Turn(id=f"t{self.n}", session=f"s{day}", ts=1.7e9 + day * DAY, kind="request", repo="/r",
                                                 prompt=prompt, trace=[{"t": t, "r": risk} for t in trace]))
        return library.accept(self.store, cluster, config=self.config, **kw)

    def find(self, prompt, repo="/r"):
        return match.find(self.store, prompt, repo)

    def test_a_rephrased_request_with_its_arguments(self):
        for prompt, version in {"update the changelog for 3.1.0": "3.1.0", "could you please update our changelog for v4?": None,
                                "Please update the CHANGELOG for 3.2.0, thanks": "3.2.0", "updating the changelog for 3.1.0": "3.1.0"}.items():
            found = self.find(prompt)
            if version:
                self.assertEqual((found["id"], found["args"]), (self.changelog["id"], [version]), prompt)
                self.assertEqual(found["invocation"], f"/selfautomate-library:update-changelog {version}")
            else:
                self.assertIsNone(found, "a question, where the command's own requests were none")
        self.assertEqual(self.find("deploy!")["id"], self.deploy["id"])
        self.assertEqual(self.find("translate the strings to brazilian portuguese")["args"], ["brazilian portuguese"])

    def test_a_request_always_typed_the_same_way(self):
        backup = self.command(["back up the photos"] * 3, trace=("rsync",), risk="R2")
        self.assertEqual(self.find("back up the photos")["id"], backup["id"])

    def test_what_is_not_the_same_request(self):
        for prompt in [
                "update the changelog for 3.1.0 and email the team", "update the changelog", "update the readme for 3.1.0",
                "don't update the changelog for 3.1.0", "do not update the changelog for 3.1.0", "wait with updating the changelog for 3.1.0",
                "why did you update the changelog for 3.1.0", "how do I update the changelog for 3.1.0?", "never deploy", "deploy?", "no deploy",
                "stop the deploy", "deploy later", "deploy if the tests pass", "should I deploy", "undo the deploy", "deploy without tests",
                "when did you deploy", "deploy again?", "", "  ", "/deploy", "!deploy", "#deploy", "@deploy",
                "deploy\n```\nsome log\n```", "deploy " + "x " * 300, "update the changelog for 3.1.0 but only the fixes"]:
            with self.subTest(prompt):
                self.assertIsNone(self.find(prompt))

    def test_a_prompt_with_a_secret_is_left_alone(self):
        self.assertIsNone(self.find("translate the strings to ghp_" + "a1B2" * 9))

    def test_a_command_that_is_off_is_not_offered(self):
        self.store.run("UPDATE commands SET level=0 WHERE id=?", self.deploy["id"])
        self.assertIsNone(self.find("deploy"))

    def test_unasked_is_off_by_default_and_for_reading_only(self):
        pulls = self.command(["list my open pulls", "list my open pulls please", "list my open pulls"], trace=("gh pr list",), risk="R0")
        on = {**self.config, "replace_unasked": True}

        def unasked(prompt, config):
            return match.find(self.store, prompt, "/r", config)["unasked"]

        self.assertFalse(unasked("list my open pulls", self.config))
        self.assertTrue(unasked("list my open pulls", on))
        self.assertFalse(unasked("pulls that are open: list my", on), "covered, but not close")
        self.assertFalse(unasked("update the changelog for 3.1.0", on), "R1")
        self.assertFalse(unasked("deploy", on), "R2")
        for value in (1, "true", None):
            self.assertFalse(unasked("list my open pulls", {**on, "replace_unasked": value}))
        with open(pulls["path"], "a", encoding="utf-8") as f:
            f.write("\nThen push.\n")
        library.sync(self.store, self.config)
        self.assertFalse(unasked("list my open pulls", on), "edited since")

    def test_a_removed_command_is_not_offered(self):
        library.remove(self.store, self.deploy["id"], self.config)
        self.assertIsNone(self.find("deploy"))

    def test_a_project_command_only_in_its_repository(self):
        self.store.run("UPDATE commands SET scope='project', repo='/r' WHERE id=?", self.deploy["id"])
        self.assertEqual(self.find("deploy")["invocation"], "/deploy")
        self.assertIsNone(self.find("deploy", repo="/other"))

    def test_it_still_matches_when_the_prompts_have_expired(self):
        self.store.expire(now=1.7e9 + 400 * DAY)
        self.store.run("DELETE FROM clusters")
        self.assertEqual(self.find("deploy")["id"], self.deploy["id"])

    def test_whatever_the_core_would_match_passes_the_mods_first_test(self):
        for prompt in ["update the changelog for 3.1.0", "Updating the CHANGELOG for 3.1.0", "Deploy.", "translate strings to french"]:
            found = self.find(prompt)
            template = next(c for c in library.active(self.store) if c["id"] == found["id"])["template"]
            self.assertTrue(all(cue in prompt.lower() for cue in match.cues(template)), prompt)
        fixed = slots.learn(["sort tests/Data.json", "please sort tests/Data.json"]).as_dict()
        self.assertEqual(match.cues(fixed), ["sort", "tests/data.json"])

    def test_the_budget(self):
        for n in range(20):
            self.command([f"refresh module{n} snapshot{n}"] * 3, trace=(f"tool{n}",))
        times = []
        for _ in range(20):
            start = time.perf_counter()
            self.assertIsNotNone(self.find("update the changelog for 3.1.0"))
            times.append(time.perf_counter() - start)
        self.assertLess(sorted(times)[len(times) // 2], 0.05)


if __name__ == "__main__":
    unittest.main()
