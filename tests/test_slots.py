import json
import unittest

from core.slots import Template, learn, tokens


def keys(text):
    return [t.key for t in tokens(text)]


class LearnTest(unittest.TestCase):
    def check(self, prompts, text, params):
        template = learn(prompts)
        self.assertIsNotNone(template)
        self.assertEqual(template.text, text)
        self.assertEqual([(p["name"], p["type"]) for p in template.params], params)
        return template

    def rebuilds(self, template, prompts):
        """Filled with a prompt's own arguments, the template says what the prompt said."""
        for p in prompts:
            args, extra = template.read(p)
            self.assertEqual(extra, [], p)
            self.assertEqual(keys(template.fill(args)), keys(p), p)

    def test_a_typed_parameter(self):
        prompts = ["update the changelog for 2.4.1", "please update the changelog for 2.5.0", "Update changelog for v3.0.0, thanks"]
        t = self.check(prompts, "update the changelog for {version}", [("version", "version")])
        self.assertEqual(t.params[0]["examples"], ["2.4.1", "2.5.0", "v3.0.0"])
        self.rebuilds(t, prompts)

    def test_two_of_a_type_are_numbered(self):
        prompts = ["move src/a.py to lib/b.py", "move src/c.py to lib/d.py", "move x/e.py to y/f.py"]
        self.rebuilds(self.check(prompts, "move {path} to {path2}", [("path", "path"), ("path2", "path")]), prompts)

    def test_a_free_parameter(self):
        prompts = ["translate the strings to polish", "translate the strings to german", "translate the strings to brazilian portuguese"]
        t = self.check(prompts, "translate the strings to {text}", [("text", "text")])
        self.rebuilds(t, prompts)
        self.assertEqual(t.read(prompts[2])[0], ["brazilian portuguese"])

    def test_a_value_that_never_varies_is_part_of_the_template(self):
        t = self.check(["sort tests/data.json", "please sort tests/data.json"], "sort tests/data.json", [])
        self.assertIsNone(t.read("sort other.json"))

    def test_one_odd_member_does_not_spoil_it(self):
        self.check(["deploy the site", "deploy the site", "deploy the site to staging and tell bob"], "deploy the site", [])

    def test_no_common_template(self):
        for prompts in (["fix the login bug", "rename all the files", "what does this do"], ["yes", "go on"], ["#12", "#13"], ["deploy"], []):
            self.assertIsNone(learn(prompts), prompts)

    def test_pasted_text_is_no_parameter(self):
        t = self.check(["why does this fail?\n```\nerror a\n```", "why does this fail ```error b```"], "why does this fail (pasted text)", [])
        self.assertNotIn("error", json.dumps(t.as_dict()))

    def test_it_survives_json(self):
        t = learn(["update the changelog for 2.4.1", "update the changelog for 2.5.0"])
        again = Template.from_dict(json.loads(json.dumps(t.as_dict())))
        self.assertEqual(again.read("update the changelog for 9.9.9"), (["9.9.9"], []))


class ReadTest(unittest.TestCase):
    def setUp(self):
        self.t = learn(["update the changelog for 2.4.1", "update the changelog for 2.5.0"])

    def test_reading(self):
        self.assertEqual(self.t.read("could you update our changelog for 3.1.0?"), (["3.1.0"], []))
        self.assertEqual(self.t.read("for 3.1.0 the changelog: updating"), (["3.1.0"], []))

    def test_what_it_does_not_cover_is_returned(self):
        args, extra = self.t.read("update the changelog for 3.1.0 and email the team")
        self.assertEqual((args, extra), (["3.1.0"], ["email", "team"]))
        self.assertEqual(self.t.read("update the changelog for 3.1.0 and 3.2.0")[1], ["3.2.0"])

    def test_what_is_missing_is_no_match(self):
        for text in ("update the changelog", "update the readme for 3.1.0", "3.1.0", ""):
            self.assertIsNone(self.t.read(text), text)


if __name__ == "__main__":
    unittest.main()
