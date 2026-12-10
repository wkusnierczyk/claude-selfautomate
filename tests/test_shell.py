import unittest

from core import shell


def names(command):
    parsed = shell.parse(command)
    return None if parsed is None else [shell.template(s.argv) for s in parsed if s.argv]


class ParseTest(unittest.TestCase):
    def test_templates(self):
        for command, expected in {
            "uv run pytest -k foo": ["pytest"],
            "FOO=1 BAR='a b' npm run test -- --watch": ["npm run test"],
            "python3 -m unittest discover": ["unittest"],
            "/usr/bin/git -C /tmp/x push origin main": ["git push"],
            "gh pr create -t 'a; b' -b \"x && y\"": ["gh pr create"],
            "gh -R o/r issue list": ["gh issue list"],
            "git add -A && git commit -m 'x' ; ls | head -3": ["git add", "git commit", "ls", "head"],
            "timeout 20 make -C sub test": ["make test"],
            "gh api repos/o/r/issues/1": ["gh api"],
            "sudo -u root rm -rf x": ["rm"],
            "npx -p a eslint .": ["eslint"],
            "./deploy.sh prod": ["deploy.sh"],
            "cat <<'E' > out.txt\nrm -rf /\nE\nls": ["cat", "ls"],
            "if true; then rm a; fi": ["true", "rm"],
            "for f in *.py; do wc -l $f; done": ["wc"],
            "echo hi # rm -rf /": ["echo"],
            "ls 2>&1 | tee log": ["ls", "tee"],
        }.items():
            with self.subTest(command):
                self.assertEqual(names(command), expected)

    def test_nested_commands_are_found(self):
        self.assertEqual(names('echo "$(git push)" $(rm x)'), ["git push", "rm", "echo"])
        self.assertEqual(names("(cd a && make) && ls"), ["cd", "make", "ls"])

    def test_a_quoted_operator_does_not_split(self):
        self.assertEqual(names("echo 'a && rm b'"), ["echo"])

    def test_redirections(self):
        parsed = shell.parse("make > out.log 2>&1 < in.txt")
        self.assertEqual(parsed[0].writes, ["out.log"])
        self.assertEqual(parsed[0].argv, ["make"])
        self.assertEqual(shell.parse("x &> all.log")[0].writes, ["all.log"])

    def test_expansions_are_marked(self):
        self.assertTrue(shell.parse("rm $X")[0].dynamic)
        self.assertFalse(shell.parse("rm '$X'")[0].dynamic)

    def test_what_cannot_be_followed_is_none(self):
        for command in ["echo 'open", 'echo "open', "echo $(ls", "cat <<E\nno end", "cat <<E\n$(rm x)\nE",
                        "function f { rm x; }", "f() { rm x; }", "echo `rm x`", "diff <(curl a) b", "echo $((1 + 1))", "echo $'x'", "x=(a b)", "echo {a,b}",
                        "{ ls; }", "[[ a == b ]]", "((x = 1))", "echo x >! y", "echo ${x:-y}", "case a in a) ls;; esac", "ls =(rm x)", "=ls", "if ls; fi fi",
                        "done", "for PATH in a; do ls; done", "echo $x[1]", "ls &! x", "ls\r", "echo <<E\nE x", "(ls) x", "exec ls", "ls >", "echo \\"]:
            with self.subTest(command):
                self.assertIsNone(shell.parse(command))

    def test_an_expanded_program_name_is_unknown(self):
        self.assertEqual(names("$(which rm) x"), ["which", "?"])


if __name__ == "__main__":
    unittest.main()
