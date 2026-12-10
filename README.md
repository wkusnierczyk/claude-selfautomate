# claude-selfautomate

A Claude Code plugin that notices the requests you keep repeating, drafts a command for each, and predicts when you are about to need one. It runs a command by itself only where you have armed that command.

Detecting repeats and drafting skills from them already exists in several tools. What this one adds is the trust layer: predictions come only from your own commands and carry a calibrated probability, auto mode is earned and opted into per command, and a panel says why each command exists and what it would do. The reasoning, the prior art and the rules are in [DESIGN.md](DESIGN.md).

## Status

| Release | Phase | What it adds | State |
|:-|:-|:-|:-|
| 0.1.0 | 0. Replay | Reads past sessions and lists the commands they would have produced | built |
| 0.2.0 | 1. Detection, drafts, pane | Live capture, drafts, the library, the panel | built |
| 0.3.0 | 2. Interception | Offers the command when you type a request it covers | built |
| 0.4.0 | 3. Shadow mode | Predicts and logs, shows nothing | built |
| 0.5.0 | 4. Suggest and prefill | The band above the prompt, prefill, the model tie-breaker | built |
| 0.6.0 | 5. Auto mode | Countdown and immediate runs, with every safety rule | built |
| 0.7.0 | 6. Upkeep | Replay verification, retiring, merging | built |
| 0.7.1 | | Fixes from a review of the whole code base; the first release to use | built |

## Is it worth it for you?

Run the replay over your own history before installing anything:

```sh
git clone https://github.com/wkusnierczyk/claude-selfautomate.git
python3 claude-selfautomate/core/cli.py replay
```

It lists the clusters of repeated requests it would have promoted, the most valuable first, and ends with a verdict. Below about five worthwhile clusters the plugin will not pay for itself. Read the list as well as the number: one intent can split over several clusters.

The replay reads `~/.claude/projects`, writes nothing and calls no model. Its output quotes your prompts, with recognised secrets masked, so look before you share it.

## Install

You need Python 3.9 or newer as `python3`, git, and Claude Code 2.1.287 or newer, in the terminal or the desktop app's Code tab.

```
/plugin install selfautomate --marketplace wkusnierczyk/claude-selfautomate
```

Then `/selfautomate backfill` once, so that it starts from your past sessions rather than from nothing.

## Use

`/selfautomate` opens the panel.

- **Drafts** are requests you repeated at least three times, in two sessions, on two days within 30 days. Unfold one to see the prompts it came from, what the runs did, and the whole file it would become.
  - *Let the model word it* sends that one cluster to a small model, which writes the title, the description and the steps. Without it the draft is made of your prompts alone.
  - *Try it out* runs a worded draft once, in a throwaway copy of the repository with the arguments of a past run, and compares what it did with what the past runs did. A draft that did something else cannot be accepted until it is worded again. It costs a model run, and a draft of class R2 is never tried. Nobody watches a trial, so it may only read, and write files inside the copy. A command it wants to run, such as `git commit` or your tests, is refused there and still counted, so the comparison is of what the draft set out to do.
  - *Accept* puts it into your library. *Accept for this repository* writes it to `.claude/skills` and leaves the commit to you.
- **Library** holds the commands you accepted. The first time, *Install the library* registers it with Claude Code. After that, `/reload-plugins` loads what you add.

- **Upkeep.** The panel marks a command unused for a month, and over 25 commands those that save you least. It shows pairs worded alike that may be one intent, to merge with one button. An instruction you keep giving ("always use uv") it offers to copy for your CLAUDE.md, where it belongs. Nothing is retired, merged or written without you.

`/selfautomate status` prints the same as text, and `/selfautomate replay` runs the replay.

### When you type a request a command covers

Type "update the changelog for 2.4.1" when you have such a command, and you are asked whether to run it instead, with its arguments filled in. Say no, dismiss the question or type something else, and your request goes out as you typed it. The same happens if anything fails.

A request is offered its command only when the command covers all of it. "Update the changelog and email the team", "don't update the changelog" and "why did you update the changelog" are left alone.

### Predictions

After each turn the plugin guesses which of your commands you will need next, from what you did before in this repository and from the state the turn left behind: a commit just made, tests failing, the branch.

At first it only writes the guess down. `/selfautomate stats` says how good the guesses are: those logged, and those it would have made after each of your past turns. If one of your commands rarely comes next, or nothing in particular comes before it, no model will predict it. Then leave predictions off: the panel and the offer as you type are what the plugin is worth to you.

Set *Predictions* to `show` in `/config` to have a likely command offered above the prompt, with its probability and the reason, and *Run*, *Not now* and *Why*. What happens is up to each command's level, which you set in the panel:

| Level | When the command is predicted |
|:-|:-|
| off | Nothing. It still runs by name. |
| suggest | It is shown above the prompt. A new command starts here. |
| prefill | It is also put into the prompt box, if that is empty. Enter sends it. |
| countdown | It runs by itself after a countdown. Typing anything cancels it. Needs auto mode. |
| immediate | It runs by itself at once, and a note says so. Needs auto mode. |

*Let the model break a tie*, off by default, asks the session's model when two commands are about equally likely, on at most one prediction in ten. Its choice is only ever suggested.

In the panel you can also snooze a command for a week, retire one you no longer use, and restore it.

### Auto mode

No command runs by itself unless every one of these holds:

1. You turned auto mode on, and allowed it in this repository: `/selfautomate auto on`.
2. You armed this command, in a question of its own.
3. It has earned it: at least ten of its predictions came out in this repository, nine in ten of them right. Its own runs do not count.
4. Its risk class allows it: R0 up to *immediate*, R1 up to *countdown*, R2 never.
5. Something would still ask before a command it has not been allowed: not with permissions bypassed, nor where a rule allows every command.
6. The turn that just ended was one you asked for. Nothing chains, and no notification, schedule or other session can set a run off.
7. The session is idle and the prompt box is empty.
8. The command's file is the one you accepted, and it takes no parameters.

All of it is checked again in the moment before the run. The run itself asks for permission as any request of yours would.

**To stop it:** `/selfautomate auto off` stops everything, everywhere, at once. Cancelling a countdown, interrupting a run or correcting what it did puts that command back to *prefill*, and it has to earn auto mode again.

A command that only reads is rare among what people repeat. Most repeated work commits, pushes or deploys, which is R2, so do not be surprised when nothing of yours can be armed.

What auto mode cannot protect you from: a program that already runs as you can change this plugin's store, as it can change anything else of yours.

### The library

It is a git repository of its own, `~/.claude/selfautomate-library`, and a plugin of its own, so nothing generated goes into this one. Each change is a commit. The *Library folder* setting says where a new library is made. Once it holds commands it stays where it is: to have it elsewhere, move the folder yourself, set the new place, and install the library again from the panel. Edit a command's file as you like: the change is picked up and committed. An edited command counts as R2 until it has run three times, and loses its place in auto mode, because what was known about it described the old text.

### Risk

| Class | What the runs did |
|:-|:-|
| R0 | Only read |
| R1 | Wrote inside the work tree, in ways git can undo |
| R2 | Anything else: the network, deletions, other folders, your own scripts, whatever is unknown |

The class follows a list of what is known to be harmless, so a command can be R2 only because nobody has vouched for it. The worst action of all runs sets it, and a later run that does worse raises it. Only R0 commands may be started by Claude itself. A command asks for permission just as the typed request would: only reading is ever pre-approved.

### Settings

In `/config`: days to keep prompts, the number of commands to keep, predictions and their least probability, the tie-breaker, the countdown's length and what auto mode asks of a command, folders to ignore, the model for drafts, the library's folder, and *Run a matching read-only command without asking*, which is off. With it on, a close match to a command that only reads runs at once and a toast says so.

## Privacy

- Everything runs on your machine, with three exceptions, all through your own Claude Code login. *Try it out* is a run of Claude like any other. *Let the model word it* sends one cluster's prompts, action names and corrections. The tie-breaker, if you turn it on, sends two commands' names and summaries with the conversation you are in.
- Of each turn it keeps your prompt, the *names* of the actions that followed (`git commit`, `Edit`, `pytest`), the kinds of files written (`src/**/*.py`), the repository and the branch. Never tool output, file contents or Claude's replies.
- It is kept in `~/.claude/selfautomate/`, readable by you only, for 90 days. Counts and the commands you accepted stay. Deleting the folder forgets everything. Uninstalling the plugin does not delete it.
- Secrets are masked before anything is written. Masking knows the shapes of common keys and tokens, and values after words such as `password`. It cannot recognise a secret that looks like an ordinary word.

## When something is wrong

The panel and the status line say so (`sa: not working`), with the reason in one line. Each failure is also written to `~/.claude/selfautomate/errors.log`: the time, the version, what was being done, the kind of error and the place in the code. Never a prompt, and not the error's own text, which could quote one.

## Development

```sh
make check    # the core's tests, the plugin's manifest, the mod's tests
```

The core (`core/`) is plain Python with no dependencies and knows nothing about Claude Code's interface. Work goes through an issue, a branch and a pull request into the open `dev-<version>` branch; `main` moves only by a release.
