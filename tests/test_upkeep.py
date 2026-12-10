import json
import unittest
from pathlib import Path

from core import draft, library, predict, snapshot, upkeep
from core.cluster import DAY, Miner
from core.library import Refused
from tests.test_predict import History

NOW = 1.8e9


class RetireTest(History):
    def advice(self, now=None, **config):
        return upkeep.to_retire(self.store, {**self.config, **config}, now or self.now)

    def test_unused_for_a_month(self):
        self.assertEqual(self.advice(), {})
        later = self.now + 31 * DAY
        self.assertEqual(self.advice(later)[self.changelog], "unused for 34 days")
        self.now = later - DAY
        self.turn(command="selfautomate-library:update-changelog")
        self.assertEqual(set(self.advice(later)), {self.deploy})

    def test_a_new_or_restored_command_gets_its_month(self):
        later = self.now + 60 * DAY
        library.set_record(self.store, self.changelog, accepted=later - 5 * DAY)
        library.set_record(self.store, self.deploy, restored=later - 5 * DAY)
        self.assertEqual(self.advice(later), {})

    def test_over_the_cap_the_ones_that_save_least(self):
        for n in range(4):
            self.turn("deploy the site", ["wrangler deploy", "curl"], session=f"u{n}")
        self.assertEqual(self.advice(library_cap=2), {})
        [(which, why)] = self.advice(library_cap=1).items()
        self.assertEqual(which, self.changelog)
        self.assertIn("more than 1", why)

    def test_nothing_is_retired_by_itself(self):
        s = snapshot.snapshot(self.store, {**self.config, "library_cap": 1}, "/r")
        self.assertEqual(sum(c["advice"] != "" for c in s["library"]), 1 if not upkeep.to_retire(self.store, self.config) else 2)
        self.assertEqual(len(library.active(self.store)), 2)


class MergeTest(History):
    def draft(self, prompt, *trace, risk="R1", session="d"):
        for day in range(3):
            cluster = self.turn(prompt, [{"t": t, "r": risk} for t in trace], session=f"{session}{prompt}{trace}{day}", later=DAY)[1]
        return cluster

    def names(self):
        return [d["cluster"] for d in snapshot.drafts(self.store)]

    def test_one_intent_done_in_two_ways_is_proposed_and_merged(self):
        a, b = self.draft("archive the logs", "tar", risk="R2"), self.draft("archive the logs", "gzip", "mv")
        self.assertNotEqual(a, b)
        s = snapshot.snapshot(self.store, self.config, "/r")
        self.assertEqual([(o["a"], o["b"]) for o in s["overlaps"]], [(["draft", x], ["draft", y]) for x, y in [tuple(self.names())]])
        upkeep.merge_drafts(self.store, a, b)
        self.assertEqual(self.names(), [b])
        d = snapshot.drafts(self.store)[0]
        self.assertEqual((d["why"]["runs"], d["risk"]), (6, "R2"))
        _, again = self.turn("please archive the logs", ["zip"], session="later")
        self.assertEqual(again, b, "what the person called one stays one, whatever the next run does")
        _, other = self.turn("archive the photos of last summer", ["zip"], session="later")
        self.assertNotEqual(other, b)

    def test_a_draft_into_a_command(self):
        self.store.run("UPDATE commands SET level=4, opted_in=1, risk='R0' WHERE id=?", self.deploy)
        c = self.draft("deploy the site", "rsync", risk="R2")
        self.assertIn((["draft", c], ["command", self.deploy]), [(o["a"], o["b"]) for o in snapshot.snapshot(self.store, self.config, "/r")["overlaps"]])
        text = Path(library.get(self.store, self.deploy)["path"]).read_text()
        got = upkeep.merge_into(self.store, self.deploy, source_cluster=c, config=self.config)
        self.assertEqual((got["risk"], got["risk_by"], got["opted_in"], got["level"]), ("R2", "rsync", 0, 4))
        self.assertEqual(Path(got["path"]).read_text(), text)
        self.assertEqual(self.names(), [])
        self.assertEqual(library.get(self.store, self.deploy)["template"]["text"], "deploy the site")

    def test_a_command_into_another(self):
        self.store.run("UPDATE commands SET level=2 WHERE id=?", self.deploy)
        self.store.run("UPDATE commands SET level=1, risk='R2' WHERE id=?", self.changelog)
        got = upkeep.merge_into(self.store, self.deploy, source_command=self.changelog, config=self.config)
        self.assertEqual((got["level"], got["risk"], got["opted_in"]), (1, "R2", 0))
        self.assertEqual(got["samples"], ["deploy the site", "update the changelog"])
        self.assertEqual(library.get(self.store, self.changelog)["status"], "retired")
        self.assertEqual([c["id"] for c in library.active(self.store)], [self.deploy])

    def test_the_track_record_starts_over(self):
        self.store.run("INSERT INTO predictions(ts, session, repo, turn_id, cmd_id, p, layer, shown_as, outcome) VALUES(1,'s','/r','x',?,0.9,1,'suggest','accepted')", self.deploy)
        c = self.draft("deploy the site", "rsync")
        before = library.standing(self.store, library.get(self.store, self.deploy), "/r", self.config)["record"]
        got = upkeep.merge_into(self.store, self.deploy, source_cluster=c, config=self.config)
        self.assertEqual((before, library.standing(self.store, got, "/r", self.config)["record"]), ((1, 1), (0, 0)))

    def test_merging_never_lowers_a_class_or_raises_a_level(self):
        for target_risk, target_level in (("R2", 2), ("R1", 1), ("R0", 0)):
            for source_risk, source_level in (("R0", 2), ("R2", 0)):
                with self.subTest(target=(target_risk, target_level), source=(source_risk, source_level)):
                    self.store.run("UPDATE commands SET status='active', risk=?, level=? WHERE id=?", target_risk, target_level, self.deploy)
                    if library.get(self.store, self.changelog)["path"].find("/retired/") > 0:
                        self.store.run("UPDATE commands SET status='retired' WHERE id=?", self.changelog)
                        library.restore(self.store, self.changelog, self.config)
                    self.store.run("UPDATE commands SET risk=?, level=? WHERE id=?", source_risk, source_level, self.changelog)
                    got = upkeep.merge_into(self.store, self.deploy, source_command=self.changelog, config=self.config)
                    self.assertEqual((got["risk"], got["level"]), (max(target_risk, source_risk), min(target_level, source_level)))

    def test_what_cannot_be_merged(self):
        c = self.draft("archive the logs", "tar")
        for act in (lambda: upkeep.merge_drafts(self.store, c, c), lambda: upkeep.merge_drafts(self.store, c, 999),
                    lambda: upkeep.merge_into(self.store, self.deploy, source_command=self.deploy, config=self.config),
                    lambda: upkeep.merge_into(self.store, self.deploy, source_cluster=999, config=self.config)):
            with self.assertRaises(Refused):
                act()
        self.store.run("UPDATE commands SET scope='project', repo='/r' WHERE id=?", self.changelog)
        with self.assertRaisesRegex(Refused, "different places"):
            upkeep.merge_into(self.store, self.deploy, source_command=self.changelog, config=self.config)


class AdviceTest(History):
    def ask(self, prompt, *trace, times=3):
        for n in range(times):
            cluster = self.turn(prompt, trace, session=f"{prompt}{n}", later=DAY)[1]
        return cluster

    def test_a_standing_instruction_is_a_rule(self):
        for prompt in ("always use uv instead of pip", "don't add comments to the code", "from now on answer in short sentences"):
            self.ask(prompt)
        self.ask("update the readme file", "Edit")
        self.ask("never mind the weather", times=2)
        self.assertEqual({r["text"] for r in upkeep.rules(self.store)},
                         {"always use uv instead of pip", "don't add comments to the code", "from now on answer in short sentences"})

    def test_a_dismissed_rule_is_not_proposed_again(self):
        cluster = self.ask("always use uv instead of pip")
        library.dismiss(self.store, cluster)
        self.assertEqual(upkeep.rules(self.store), [])

    def test_commands_that_follow_each_other(self):
        for n in range(4):
            self.turn("update the changelog", ["Edit"], session=f"m{n}")
            self.turn("deploy the site", ["wrangler deploy"], session=f"m{n}")
        [m] = upkeep.macros(self.store)
        self.assertEqual((m["first"], m["second"], m["times"]), ("update-changelog", "deploy-site", 4))

    def test_nothing_is_written(self):
        before = sorted(str(p) for p in Path(self.config["library_dir"]).rglob("*") if ".git/" not in str(p))
        self.ask("always use uv instead of pip")
        snapshot.snapshot(self.store, self.config, "/r")
        self.assertEqual(sorted(str(p) for p in Path(self.config["library_dir"]).rglob("*") if ".git/" not in str(p)), before)


if __name__ == "__main__":
    unittest.main()
