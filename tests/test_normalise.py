import time
import unittest

from core.normalise import is_filler, mask, normalise, words

# Built from parts, so that no scanner takes this file for a leak.
SECRETS = {
    "anthropic": "sk-" + "ant-api03-" + "Ab1" * 12,
    "openai": "sk-" + "proj-" + "Zz9" * 10,
    "stripe": "sk_" + "live_" + "a1B2" * 6,
    "github": "ghp_" + "a1B2" * 9,
    "github fine": "github_" + "pat_" + "a1B2_" * 8,
    "gitlab": "glpat-" + "a1B2" * 5,
    "slack": "xoxb-" + "123456789012-" + "abcDEF" * 3,
    "aws id": "AKIA" + "ABCDEFGH12345678",
    "google": "AIza" + "Sy0_" * 9,
    "npm": "npm_" + "a1B2" * 9,
    "jwt": "eyJ" + "hbGciOiJI" + "." + "eyJzdWIiOiIx" + "." + "c2lnbmF0dXJl",
    "random": "Qm9" + "xK2pLw8Zr4TnVb7YcHd3" + "JfGs5AeUi6",
}
IN_CONTEXT = {
    "password=hunter22": "hunter22", "the password is hunter22": "hunter22", 'DB_PASSWORD: "hunter22"': "hunter22",
    "curl --token hunter22 x": "hunter22", "Authorization: Bearer abcdef123456789": "abcdef123456789",
    "postgres://bob:hunter22@db.local/x": "hunter22", "https://x.org/a?access_token=hunter22&b=1": "hunter22",
    "PGPASSWORD=hunter22 psql": "hunter22", 'password="correct horse battery"': "horse", "passphrase: 'correct horse battery'": "horse",
    "OPENAI_KEY=0123456789abcdef0123456789abcdef": "0123456789abcdef", "ENCRYPTION_KEY: 0123456789abcdef": "0123456789abcdef",
    "Authorization: token 0123456789abcdef0123456789abcdef01234567": "0123456789abcdef", "curl -u admin:hunter22 x.org": "hunter22",
    "curl -s --user admin:hunter22 x.org": "hunter22", "mysql -uroot -phunter22 db": "hunter22", "sshpass -p hunter22 ssh x": "hunter22",
    "use the password hunter22 for it": "hunter22", "the api key abc123def": "abc123def", "x --api-key hunter22": "hunter22", "x --otp 123456": "123456",
    "set AWS_SECRET_ACCESS_KEY=hunter22": "hunter22", "dbpass = hunter22": "hunter22",
    "https://x.org/r#k=hunter22": "hunter22", "MY_API_KEY_PROD = hunter22": "hunter22",
}


class MaskTest(unittest.TestCase):
    def test_no_known_secret_survives(self):
        for name, secret in SECRETS.items():
            for around in ("use {} now", "key={}", "'{}'", "({})", "https://x.org/?t={}", "a\n{}\nb"):
                with self.subTest(name=name, around=around):
                    normal = normalise(around.format(secret))
                    for out in (normal.text, normal.masked, repr(normal.slots)):
                        self.assertNotIn(secret[8:24].lower(), out.lower())

    def test_a_private_key_goes_whole_even_when_cut_off(self):
        body = "MIIEpAIBAAKCAQEA" + "x" * 40
        for end in ("\n-----END RSA " + "PRIVATE KEY-----", ""):
            out = mask("-----BEGIN RSA " + "PRIVATE KEY-----\n" + body + end)
            self.assertEqual(out, "<secret>")

    def test_secrets_known_by_their_context(self):
        for text, secret in IN_CONTEXT.items():
            with self.subTest(text):
                normal = normalise(text)
                self.assertNotIn(secret, normal.masked + normal.text + repr(normal.slots))

    def test_its_time_grows_with_the_text_and_no_faster(self):
        for text in ("a-" * 4000, "--" + "a-" * 4000, "1234-5678-" * 1000, "key " * 3000, "curl " * 3000, "pass" * 4000, "a=" * 5000, "is " * 4000, "token " * 3000,
                     "mysql -" * 2000, "_key" * 4000, "http://" * 2000, "-----BEGIN PRIVATE KEY" * 500):
            start = time.process_time()  # not the clock on the wall, which a busy machine stretches
            normalise(text)
            self.assertLess(time.process_time() - start, 1.5, text[:20])

    def test_a_value_is_found_behind_another_name(self):
        for text in ("x=password=hunter22", "a: b: token: hunter22", "x password=hunter22,token=hunter22", "key=value password is hunter22"):
            self.assertNotIn("hunter22", mask(text), text)

    def test_ordinary_text_is_left_alone(self):
        for text in ["update the password page", "the token count is high", "the token is expired", "add a primary key to the table", "press any key to go on",
                     "the password field is too small", "fix the token refresh", "curl the page and save it", "ssh -p 2222 host", "the key: look at the log", "run pytest -k foo",
                     "0123456789abcdef0123456789abcdef01234567", "src/components/very-long-directory-name/AnotherLongName1.tsx",
                     "123e4567-e89b-12d3-a456-426614174000"]:
            with self.subTest(text):
                self.assertEqual(mask(text), text)


class NormaliseTest(unittest.TestCase):
    def test_placeholders(self):
        for text, expected in {
            "Update the CHANGELOG for 2.4.1": "update the changelog for <version>",
            "fix #12 and o/r#7, then ABC-42": "fix <issue> and <issue>, then <issue>",
            "look at src/a/b.py and ./x.sh": "look at <path> and <path>",
            "open https://x.org/a?b=1 please": "open <url> please",
            "revert 3f9c2ab": "revert <hash>",
            "wait 30 seconds, 2 times": "wait <int> seconds, <int> times",
            "since 2026-11-02": "since <date>",
            "read README.md": "read <path>",
            "add and/or drop CI/CD": "add and/or drop ci/cd",
            "a  b\n\tc": "a b c",
            "this failed:\n```\nmake: *** [x] Error 2\n```\nwhy?": "this failed: <paste> why?",
        }.items():
            with self.subTest(text):
                self.assertEqual(normalise(text).text, expected)

    def test_slots_keep_the_values_in_order(self):
        self.assertEqual(normalise("move src/a.py to lib/ for #7").slots,
                         [("path", "src/a.py"), ("path", "lib/"), ("issue", "#7")])

    def test_only_the_head_of_a_long_prompt_counts(self):
        self.assertLessEqual(len(normalise("word " * 10000).masked), 2000)

    def test_a_secret_cut_by_the_limit_is_still_masked(self):
        text = "x " * 990 + SECRETS["github"]
        self.assertNotIn("ghp_", normalise(text).masked)

    def test_filler(self):
        for text in ["yes", "ok, go on", "Thanks!", "yes please continue", "try again", "2", "#12", "go"]:
            self.assertTrue(is_filler(normalise(text).text), text)
        for text in ["run tests", "merge #12", "commit"]:
            self.assertFalse(is_filler(normalise(text).text), text)

    def test_words(self):
        self.assertEqual(words("fix <path>, don't stop_now"), ["fix", "<path>", "don't", "stop", "now"])


if __name__ == "__main__":
    unittest.main()
