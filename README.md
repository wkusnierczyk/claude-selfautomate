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
| 0.6.0 | 5. Auto mode | Countdown and immediate runs, with every safety rule | next |
| 0.7.0 | 6. Upkeep | Replay verification, retiring, merging | planned |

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
  - *Accept* puts it into your library. *Accept for this repository* writes it to `.claude/skills` and leaves the commit to you.
- **Library** holds the commands you accepted. The first time, *Install the library* registers it with Claude Code. After that, `/reload-plugins` loads what you add.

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

*Let the model break a tie*, off by default, asks the session's model when two commands are about equally likely, on at most one prediction in ten. Its choice is only ever suggested.

In the panel you can also snooze a command for a week, retire one you no longer use, and restore it.

### The library

It is a git repository of its own, `~/.claude/selfautomate-library`, and a plugin of its own, so nothing generated goes into this one. Each change is a commit. Edit a command's file as you like: the change is picked up and committed. An edited command loses its opt-in to auto mode, because what was known about it described the old text.

### Risk

| Class | What the runs did |
|:-|:-|
| R0 | Only read |
| R1 | Wrote inside the work tree, in ways git can undo |
| R2 | Anything else: the network, deletions, other folders, your own scripts, whatever is unknown |

The worst action of all runs sets the class. Only R0 commands may be started by Claude itself. A command asks for permission just as the typed request would: only reading is ever pre-approved.

### Settings

In `/config`: days to keep prompts, predictions and their least probability, the tie-breaker, folders to ignore, the model for drafts, the library's folder, and *Run a matching read-only command without asking*, which is off. With it on, a close match to a command that only reads runs at once and a toast says so.

## Privacy

- Everything runs on your machine, with two exceptions, both through your own Claude Code login. *Let the model word it* sends one cluster's prompts, action names and corrections. The tie-breaker, if you turn it on, sends two commands' names and summaries with the conversation you are in.
- Of each turn it keeps your prompt, the *names* of the actions that followed (`git commit`, `Edit`, `pytest`), the kinds of files written (`src/**/*.py`), the repository and the branch. Never tool output, file contents or Claude's replies.
- It is kept in `~/.claude/selfautomate/`, readable by you only, for 90 days. Counts and the commands you accepted stay. Deleting the folder forgets everything. Uninstalling the plugin does not delete it.
- Secrets are masked before anything is written. Masking knows the shapes of common keys and tokens, and values after words such as `password`. It cannot recognise a secret that looks like an ordinary word.

## Development

```sh
make check    # the core's tests, the plugin's manifest, the mod's tests
```

The core (`core/`) is plain Python with no dependencies and knows nothing about Claude Code's interface. Work goes through an issue, a branch and a pull request into the open `dev-<version>` branch; `main` moves only by a release.
