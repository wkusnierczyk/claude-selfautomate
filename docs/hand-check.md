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
