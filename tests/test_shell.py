import random
import shutil
import subprocess
import tempfile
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

    def test_a_backslash_in_double_quotes_is_read_as_the_shells_read_it(self):
        for command, expected in {
            'find . "\\\n-delete"': ["find", ".", "-delete"],
            'awk "BEGIN{sys\\\ntem(1)}"': ["awk", "BEGIN{system(1)}"],
            'sed "s|A\\|B|;s|e;1e id #|x|" f': ["sed", "s|A\\|B|;s|e;1e id #|x|", "f"],
            'grep "a\\.b" f': ["grep", "a\\.b", "f"],
            'echo "\\$x \\"y\\" \\\\ \\`"': ["echo", '$x "y" \\ `'],
        }.items():
            with self.subTest(command):
                self.assertEqual(shell.parse(command)[0].argv, expected)

    def test_an_equals_sign_after_nothing_is_still_first(self):
        for command in ['ls ""=x', "ls ''=x", "ls \\\n=x"]:
            with self.subTest(command):
                self.assertIsNone(shell.parse(command))

    def test_a_quoted_word_is_no_assignment(self):
        for command in ["'a=x/run.sh'", "a'='x/run.sh", '"a"=x/run.sh', "\\a=x/run.sh", "LANG=C 'a=x/run.sh'", "if 'a=b'; then ls; fi"]:
            with self.subTest(command):
                self.assertIsNone(shell.parse(command))
        for command in ["a='x y' ls", 'TZ="UTC" date', "a=b\\ c ls", "env 'a=b' ls", "ls 'a=b'"]:
            with self.subTest(command):
                self.assertIsNotNone(shell.parse(command))

    def test_words_are_split_as_the_shells_split_them(self):
        """Generated lines of quoted and escaped pieces, through the parser and through each shell there is."""
        rng = random.Random(7)
        bare, single = ["a", "b", "-", "-o", "a=b", "="], ["a", " ", "=", "\\", '"', "\n", "$", "-", "\\\n"]
        double = ["a", " ", "=", "'", "-", "\\\\", '\\"', "\\$", "\\`", "\\\n", "\\a", "\\ ", "\\-", "\\'", "\n"]
        escaped = ["\\a", "\\ ", "\\=", "\\-", "\\\\", "\\'", '\\"', "\\$", "\\\n"]

        def word():
            pieces, solid = [], False   # whether the word has a character yet, so that no = can come first
            for _ in range(rng.randint(1, 4)):
                kind = rng.randrange(4)
                if kind == 0:
                    pieces.append(rng.choice(bare if solid else bare[:3]))  # zsh takes a word that begins with = for a program's path
                    solid = True
                elif kind == 1:
                    pieces.append("'" + "".join(rng.choice(single) for _ in range(rng.randint(0, 4))) + "'")
                elif kind == 2:
                    pieces.append('"' + "".join(rng.choice(double) for _ in range(rng.randint(0, 5))) + '"')
                else:
                    pieces.append(rng.choice(escaped))
                    solid = solid or pieces[-1] != "\\\n"
            return "".join(pieces)

        lines = [" ".join(word() for _ in range(rng.randint(1, 4))) for _ in range(400)]
        ours = [shell.parse("printf x " + line) for line in lines]
        self.assertGreater(sum(p is not None for p in ours), 300)
        script = "".join(f"printf '%s\\0' x {line}\nprintf '\\1'\n" for line in lines)
        ran = 0
        for program in (["bash"], ["zsh", "-f"], ["sh"]):
            if not shutil.which(program[0]):
                continue
            ran += 1
            done = subprocess.run([*program, "-c", script], capture_output=True, cwd=tempfile.gettempdir(), check=False)
            theirs = done.stdout.split(b"\1")
            self.assertEqual(len(theirs), len(lines) + 1, done.stderr[:300])
            for line, parsed, out in zip(lines, ours, theirs):
                if parsed is not None:
                    with self.subTest(shell=program[0], line=line):
                        self.assertEqual([a.encode() for a in parsed[0].argv[1:]], out.split(b"\0")[:-1], line)
        self.assertTrue(ran, "no shell to compare with")

    def test_an_expanded_program_name_is_unknown(self):
        self.assertEqual(names("$(which rm) x"), ["which", "?"])


if __name__ == "__main__":
    unittest.main()
