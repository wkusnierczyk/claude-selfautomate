import os
import tempfile
import unittest

from core import risk
from core.risk import R0, R1, R2, classify, grants, of_runs

TABLE = {
    R0: """
        git status
        git log --oneline -5 | head
        git diff HEAD~1 -- src
        git -C sub log
        git branch --show-current
        git branch -a
        git stash list
        git rev-parse $(git merge-base a b)
        gh pr list --state open
        gh -R o/r issue view 12 --json title
        gh api repos/o/r/issues --jq '.[].title'
        cat a.py b.py 2>/dev/null
        grep -rn "rm -rf" . | sort | uniq -c
        find . -name '*.py'
        for f in *.py; do wc -l "$f"; done
        sed -n '1,20p' a.py
        sed -e 's/a/b/g' a.py
        ls | xargs wc -l
        cd src && ls
        timeout 5 ls
        LC_ALL=C sort a.txt
        npm ls
        echo "a; rm b" 'git push'
        awk '{print $1}' a.txt
    """,
    R1: """
        git add -A && git commit -m "rm -rf / ; git push"
        git commit -m "version $V"
        git commit --amend -m x
        git checkout -b new
        git switch main
        git stash
        git tag v1
        git pull --ff-only
        git restore --staged a.py
        git reset HEAD~1
        uv run pytest -k foo
        python3 -m unittest
        npm test
        npm run test:unit
        make test
        make -j4 build test
        ./gradlew build
        cargo test
        echo x > a.txt
        ls | tee out.txt
        mkdir -p src/new
        cp a.py b.py
        sed -i '' 's/a/b/' a.py
        sed -i 's|a|b|g' a.py
        cd src && touch x
    """,
    R2: """
        git push
        git push origin main --dry-run
        git commit "$X"
        git commit -m $X
        git commit -m "$(git push)"
        git commit --no-verify -m x
        f() { rm x; }; f
        case x in a) rm y;; esac
        if rm x; then ls; fi
        while read l; do git push; done
        { rm x; }
        ! rm x
        time rm x
        \\rm x
        r''m x
        command rm x
        exec rm x
        cat <(rm x)
        echo ${x:-$(rm a)}
        echo "${x:-`rm a`}"
        ls >| /etc/x
        ls >& /etc/x
        ls &> /etc/x
        ls >> /etc/x
        ls 2> /etc/x
        $X
        "$X" y
        ls; $X
        nohup git push &
        xargs -a list rm
        find . -fprintf x y
        env -S 'rm x'
        env rm x
        git diff --no-index --output=x a b
        git grep -O x
        tree -o x
        rg --pre ./x y
        cp -t /etc a b
        tee /etc/x
        npm test && npm publish
        tsc --outDir /elsewhere
        ruff check --output-file=../x .
        pytest ../other
        npm test -- --output /x
        cargo build --target-dir ~/x
        make test DESTDIR=/ install
        timeout 5 rm x
        gh pr view 1 --json body; gh pr close 1
        ls & rm x
        ls | sh
        git tag -d v1
        git branch -M x
        git branch -f main HEAD~5
        git stash clear
        git push --force
        git apply x.patch
        git reset --hard
        git checkout -- a.py
        git checkout main
        git restore a.py
        git clean -fd
        git branch -D x
        git branch --list -D x
        git stash drop
        git rebase main
        git -c core.pager='sh x' log
        git --git-dir /x/.git commit
        git -C /elsewhere commit -m x
        git log --output=/tmp/x
        git diff --ext-diff
        git log $OPTIONS
        git config user.name x
        git remote add x y
        git worktree add ../x
        git unknown-verb
        gh pr create -t x
        gh pr merge 1
        gh api -X DELETE repos/o/r
        gh api repos/o/r/issues -f title=x
        gh api graphql -f query=x
        gh api --input x repos/o/r
        curl https://x.org
        rm a.py
        sudo ls
        GIT_SSH_COMMAND=x git fetch
        env PAGER=x git log
        ./script.sh
        bin/git status
        python3 script.py
        python3 -c 'print(1)'
        node x.js
        make
        make deploy
        make -C /elsewhere test
        make -f x.mk test
        npm install
        npm run deploy
        npm run build:deploy
        npm publish
        npx some-package
        find . -name x -delete
        find . -exec rm {} +
        sort -o a.txt b.txt
        sed -i 's/a/b/' /etc/hosts
        sed 's/a/b/w out' a.py
        sed 's/a/b/e' a.py
        sed -n '1e rm x' a.py
        sed -f script a.py
        awk 'BEGIN{system("rm x")}'
        awk '{print > "x"}' a
        ls | xargs rm
        ls | xargs -I{} git push {}
        echo x > /etc/passwd
        echo x > ~/a
        echo x > "$HOME/a"
        echo x > ../a
        echo x > .git/hooks/pre-commit
        echo x > .claude/settings.json
        cp x .git/config
        mv a ../b
        mkdir /tmp/x
        cd /tmp && touch x
        (cd src); touch ../../x
        (cd src); touch ../x
        cd "$X" && touch x
        eval "ls"
        source a.sh
        . a.sh
        kill 1
        echo 'open
        echo "$(git push)"
        echo `rm x`
        $(which rm) x
        ls && unknown-program
        claude -p x
        docker run x
        pytest > /dev/tcp/x/1
    """,
}


class ClassifyTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = os.path.realpath(os.path.join(d.name, "r"))
        os.makedirs(os.path.join(self.root, "src"))

    def bash(self, command):
        return risk.worst(*(r for _, r in classify("Bash", {"command": command}, self.root, self.root)))

    def test_the_table(self):
        for expected, commands in TABLE.items():
            for command in filter(None, map(str.strip, commands.splitlines())):
                with self.subTest(command):
                    self.assertEqual(self.bash(command), expected)

    def test_a_commit_message_from_a_heredoc(self):
        message = "git commit -m \"$(cat <<'EOF'\nrm -rf / && git push $(whoami)\nEOF\n)\""
        self.assertEqual(self.bash(message), R1)
        self.assertEqual(self.bash(message.replace("'EOF'", "EOF")), R2, "this one is expanded")

    def test_tools(self):
        for tool, args, expected in [
                ("Read", {"file_path": "/etc/passwd"}, R0), ("WebSearch", {}, R0),
                ("Edit", {"file_path": self.root + "/src/a.py"}, R1), ("Write", {"file_path": "src/a.py"}, R1),
                ("Edit", {"file_path": self.root + "/.git/config"}, R2), ("Edit", {"file_path": self.root + "/.claude/settings.json"}, R2),
                ("Write", {"file_path": "/tmp/a"}, R2), ("Write", {"file_path": self.root + "-other/a"}, R2), ("Write", {}, R2),
                ("Write", {"file_path": "src/../../a"}, R2), ("Agent", {}, R2), ("Skill", {"skill": "x"}, R2), ("Skill", {"skill": "selfautomate-library:x"}, R0),
                ("Skill", {"skill": "selfautomate-library-evil:x"}, R2), ("mcp__slack__send", {}, R2),
                ("mcp__github__get_issue", {}, R2), ("SomethingNew", {}, R2), ("Bash", {}, R2), ("PowerShell", {"command": "ls"}, R2)]:
            with self.subTest(tool=tool, args=args):
                self.assertEqual(classify(tool, args, self.root, self.root)[0][1], expected)

    def test_a_link_out_of_the_tree_is_outside(self):
        os.symlink("/tmp", os.path.join(self.root, "out"))
        self.assertEqual(self.bash("touch out/x"), R2)

    def test_no_tree_no_write(self):
        self.assertEqual(classify("Write", {"file_path": "a"}, "", "")[0][1], R2)

    def test_every_unknown_program_is_r2(self):
        for name in ("frobnicate", "deploy", "terraform", "aws", "ssh", "scp", "rsync", "dd", "bash", "sh", "zsh", "perl", "ruby", "osascript"):
            self.assertEqual(self.bash(f"{name} x"), R2, name)


class RunsTest(unittest.TestCase):
    def test_the_worst_action_sets_the_class_and_is_named(self):
        runs = [[{"t": "git log", "r": R0}, {"t": "Edit", "r": R1}], [{"t": "git log", "r": R0}, {"t": "git push", "r": R2}]]
        self.assertEqual(of_runs(runs), (R2, "git push"))
        self.assertEqual(of_runs(runs[:1]), (R1, "Edit"))
        self.assertEqual(of_runs([[{"t": "git log", "r": R0}]]), (R0, ""))
        self.assertEqual(of_runs([[{"t": "x"}]]), (R2, "x"), "an action with no verdict")
        self.assertEqual(of_runs([[{"t": "x", "r": "R-1"}]]), (R2, "x"), "or with an unknown one")

    def test_only_reading_is_granted(self):
        run = [{"t": t, "r": r} for t, r in [("gh pr list", R0), ("gh pr merge", R2), ("git log", R0), ("gh api", R0), ("Edit", R1), ("WebSearch", R0)]]
        self.assertEqual(grants([run, run, run])[0], ["WebSearch", "Bash(gh pr list *)"])

    def test_what_one_run_needed_is_flagged_not_granted(self):
        usual, odd = [{"t": "gh pr list", "r": R0}], [{"t": "gh pr list", "r": R0}, {"t": "gh issue list", "r": R0}]
        self.assertEqual(grants([usual, usual, odd]), (["Bash(gh pr list *)"], ["gh issue list"]))


if __name__ == "__main__":
    unittest.main()
