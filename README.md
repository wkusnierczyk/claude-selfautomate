# claude-selfautomate

A Claude Code plugin that notices the requests you keep repeating, drafts a command for each, and predicts when you are about to need one. It runs a command by itself only where you have armed that command.

Detecting repeats and drafting skills from them already exists in several tools. What this one adds is the trust layer: predictions come only from your own commands and carry a calibrated probability, auto mode is earned and opted into per command, and a panel says why each command exists and what it would do. The reasoning, the prior art and the rules are in [DESIGN.md](DESIGN.md).

## Status

| Release | Phase | What it adds | State |
|:-|:-|:-|:-|
| 0.1.0 | 0. Replay | Reads past sessions and lists the commands they would have produced | built |
| 0.2.0 | 1. Detection, drafts, pane | Live capture, drafts, the library, the panel | next |
| 0.3.0 | 2. Interception | Offers the command when you type a request it covers | planned |
| 0.4.0 | 3. Shadow mode | Predicts and logs, shows nothing | planned |
| 0.5.0 | 4. Suggest and prefill | The band above the prompt, prefill, the model tie-breaker | planned |
| 0.6.0 | 5. Auto mode | Countdown and immediate runs, with every safety rule | planned |
| 0.7.0 | 6. Upkeep | Replay verification, retiring, merging | planned |

## Is it worth it for you?

Run the replay over your own history before installing anything:

```sh
git clone https://github.com/wkusnierczyk/claude-selfautomate.git
python3 claude-selfautomate/core/cli.py replay
```

It lists the clusters of repeated requests it would have promoted, the most valuable first, and ends with a verdict. Below about five worthwhile clusters the plugin will not pay for itself. Read the list as well as the number: one intent can split over several clusters.

The replay needs Python 3.9 or newer and nothing else. It reads `~/.claude/projects`, writes nothing and calls no model. Its output quotes your prompts, with recognised secrets masked, so look before you share it.

## Privacy

- Everything runs on your machine. Version 0.1.0 sends nothing anywhere.
- Of each turn it uses your prompt and the *names* of the actions that followed (`git commit`, `Edit`, `pytest`). It drops tool output, file contents and Claude's replies.
- Secrets are masked before anything else happens to a prompt. Masking knows the shapes of common keys and tokens, and values after words such as `password`. It cannot recognise a secret that looks like an ordinary word.

## Development

```sh
make check    # the core's tests, the plugin's manifest, the mod's tests
```

The core (`core/`) is plain Python with no dependencies and knows nothing about Claude Code's interface. Work goes through an issue, a branch and a pull request into the open `dev-<version>` branch; `main` moves only by a release.
