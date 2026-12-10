# Hand check

What the tests cannot show: how the mod looks and feels in a live session. Start one with `claude --plugin-dir <this folder>`, in the terminal and again in the desktop app's Code tab. File what fails as an issue.

To try it on a throwaway store and library, set `SELFAUTOMATE_HOME` to an empty folder first, and the library's folder in `/config`.

## 0.2.0

- [ ] `/selfautomate` opens the panel beside the conversation, and it reads well at a narrow and at a wide size.
- [ ] `/selfautomate backfill` finishes, and the status line shows the drafts.
- [ ] A draft unfolds and folds. Its file can be read to the end.
- [ ] *Let the model word it* comes back within a minute, and the draft is better for it.
- [ ] *Accept*, then *Install the library*, then `/reload-plugins`: the command is in the typeahead and runs.
- [ ] *Accept for this repository* leaves the file where `git status` shows it, or says that git ignores it.
- [ ] *Run* on a command with parameters puts it in the prompt box with the cursor at the end.
- [ ] No turn feels slower than without the plugin.

## 0.3.0

- [ ] A request that a command covers brings up the question. *Run the command* runs it with its arguments, and the typed text is not also sent.
- [ ] *Send as typed*, Escape, and an answer of your own each send the request as typed.
- [ ] Other prompts start as fast as without the plugin.
- [ ] With *Run a matching read-only command without asking* on, a read-only command runs and the toast can be read in time.
- [ ] The same from a phone or a browser through Remote Control.

## 0.4.0

- [ ] After a day's use, `/selfautomate stats` has logged guesses, and nothing on the screen gave one away.

## 0.5.0

With *Predictions* set to `show`, and a habit of two requests that follow each other:

- [ ] The band appears after the first of the two, reads well at a narrow width, and can be reached and pressed from the keyboard.
- [ ] *Not now* takes it down. Typing something else takes it down.
- [ ] At level *prefill* the command is in the box, and Enter runs it. With text in the box, the text stays.
- [ ] A new draft is announced once.
- [ ] *Snooze*, *Retire* and *Restore* do what they say; after `/reload-plugins` a retired command is gone from the typeahead.
- [ ] With *Let the model break a tie* on, a tie ends in a suggestion that says so, and `/cost` shows what it cost.

## 0.6.0

Driven once through a pseudo-terminal on 2026-12-10, with Claude Code 2.1.332: the countdown, cancelling by typing, the run at its end, and that its Bash call still asks. To see for yourself:

- [ ] Arming asks its question, and the panel says what a command still lacks.
- [ ] The countdown can be read and cancelled in time, from the terminal, the desktop app and a phone.
- [ ] *Run now*, *Cancel*, Escape and interrupting the run do what you expect, and the notes say what happened.
- [ ] `/selfautomate auto off` works in the middle of a turn and during a countdown.
- [ ] Switching to bypassed permissions during a countdown stops the run.
- [ ] A week with one armed command: nothing ran that you did not want.

## 0.7.0

- [ ] *Try it out* on a worded draft comes back with a result you agree with, and the repository is as it was: no work tree, branch, tag or stash more or less.
- [ ] The pairs under *One intent?* are worth looking at, and merging two does what you expect.
- [ ] *Copy for CLAUDE.md* puts the rule on the clipboard, also from the desktop app.
- [ ] After some weeks, the commands marked for retiring are the right ones.

## 0.7.1

- [ ] With `store.sqlite3` replaced by a text file, the panel and the status line say that the plugin is not working, and why.
- [ ] *Try it out* leaves your stash, branches and tags as they were, and comes back within eight minutes whatever happens.
- [ ] After changing *Library folder* with commands in the library, a note says where the library stays, and retiring still works.
