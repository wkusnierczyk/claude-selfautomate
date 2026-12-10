# selfautomate. Repeated Requests into Commands, Predicted and Optionally Auto-run

Status: Draft v0.1, built as releases 0.1.0 to 0.7.0. What was built differently is in [Changes since the draft](#changes-since-the-draft)  
Date: 2026-12-08  
Owner: Wacek  
Companion docs: README.md  
Working name: selfautomate (Claude Code plugin, invoked as /selfautomate)

## Table of Contents

- [Summary](#summary)
- [Requirements](#requirements)
- [Prior art](#prior-art)
- [Gap](#gap)
- [Architecture](#architecture)
- [Detection](#detection)
- [Command synthesis](#command-synthesis)
- [Prediction](#prediction)
- [Autonomy and auto-execution](#autonomy-and-auto-execution)
- [The panel](#the-panel)
- [Storage, privacy and cost](#storage-privacy-and-cost)
- [Implementation](#implementation)
  - [Repository layout](#repository-layout)
  - [Data model](#data-model)
  - [Policy](#policy)
  - [Mod sketch](#mod-sketch)
- [Phases](#phases)
- [Risks](#risks)
- [Open questions](#open-questions)
- [Changes since the draft](#changes-since-the-draft)
- [Sources](#sources)

<sub>**Navigation:** ↑↑ table of contents · ↑ parent section · ← previous at this level · ↓ subsection · next at this level →</sub>

## Summary
<sub>[↑↑ TOC](#table-of-contents) · [Requirements →](#requirements)</sub>


selfautomate is a Claude Code plugin that watches the conversation for repeated request patterns, drafts a command (a skill) for each, predicts when one of those commands is about to be needed, and, only where the user has opted in per command, runs it automatically. A panel lists every command with why it exists, what it would do, and whether it is armed for auto mode.

No single existing tool does all of this, but about two thirds of it already exists across at least ten projects. Detection of repeated requests and drafting of skills from them is a crowded space: one built-in command and at least seven community plugins. Next-prompt prediction exists too, both built in and as plugins, and one plugin can auto-send its prediction.

What nobody ships is the trust layer: prediction restricted to the user's own mined commands with a calibrated probability, auto-execution opted into per command and earned by a track record, and a panel that explains each command. That layer is the reason to build selfautomate. Detection is not, so its mechanics are borrowed rather than invented.

Before building, use skill-spotter plus next-steps (both installable today) for a week and run the replay step of Phase 0 over real history. If fewer than about five real clusters show up, the plugin will not pay for itself.

The code in this document is a design sketch and has not been run. Mods (Claude Code plugins that draw UI) run only in Claude Code in the terminal and in the Code tab of the Claude Desktop app.

## Requirements
<sub>[↑↑ TOC](#table-of-contents) · [← Summary](#summary) · [Prior art →](#prior-art)</sub>


1. Start a task that monitors the conversation for repeated request patterns.
2. For every repeated pattern, generate a draft skill or command and suggest adding it to the plugin.
3. Let the user run the repeated task through the command instead of typing the request.
4. Predict a forthcoming repeated request and suggest the command for it.
5. Let the user opt in to auto-execution of predicted requests.
6. List proposed commands in a panel showing, for each, why it is relevant, what running it would do, and whether it runs in auto mode.

## Prior art
<sub>[↑↑ TOC](#table-of-contents) · [← Requirements](#requirements) · [Gap →](#gap)</sub>


Each existing tool covers one or two of the requested capabilities. Columns follow the requirements: detect repeats, draft a command, predict the next request, auto-execute, panel.

| Tool | Detect | Draft | Predict | Auto-run | Panel | How it works |
| --- | --- | --- | --- | --- | --- | --- |
| [/insights](https://www.ssw.com.au/rules/use-claude-insights) (built in) | Yes, batch | Yes | No | No | HTML report | Reads the last 30 days of sessions, names repeated workflows, suggests skills, hooks and CLAUDE.md lines. On demand, not continuous. |
| [Prompt suggestions](https://wmedia.es/en/tips/claude-code-prompt-suggestions-turn-off) (built in) | No | No | Yes, free text | No | Ghost text | One extra request to the session model after every reply guesses the next prompt; Tab accepts. Not tied to commands. |
| [skill-spotter (ykisana)](https://github.com/ykisana/skill-spotter) | Yes, live | Yes | No | No | Band | Compares each turn with earlier ones on wording and on tool actions. Suggests after 3 repeats in 2+ sessions within 30 days. Band above the prompt with Create and Not now. Risky skills run only when typed. |
| [skill-spotter (iliailmer)](https://github.com/iliailmer/skill-spotter) | Yes, live | Yes | No | No | Message | SQLite full-text index of past prompts; about 4% of prompts pass a local gate, then one background Haiku call drafts a skill, CLAUDE.md rule, hook idea or shell alias. |
| [skill-fog](https://github.com/pabang0620/skill-fog) | Yes, live | Yes | No | No | Session start | Stop hook normalises and hashes each message; SessionStart injects the top 2 pending patterns. Exact-hash matching misses rephrasings. |
| [auto-skill (joey114132)](https://github.com/joey114132/auto-skill) | Yes, batch | Yes | No | No | No | Groups prompts repeated in different sessions on different days, skips scheduled runs and forked sessions, reads one transcript for steps and corrections. |
| [AutoSkill_Claude](https://github.com/CatVinci-Studio/AutoSkill_Claude) | Yes, batch | Yes | No | No | No | SessionEnd scan feeds a queue; also proposes improvements to skills already in use. |
| [auto-skill (MaTriXy)](https://www.claudepluginhub.com/plugins/matrixy-auto-skill) | Yes, live | Yes | Partly | No | No | Mines repeated tool sequences (3+), loads new skills mid-session, and recommends community skills. |
| [continuous-learning-v2](https://www.skills.sh/affaan-m/everything-claude-code/continuous-learning-v2) (everything-claude-code) | Yes, live | Yes | No | No | No | Hooks log all tool use; a Haiku observer turns patterns into scored instincts, then clusters them into skills or commands. |
| [Claudeception](https://skills.sh/blader/Claudeception/claudeception) | No | Yes | No | No | No | Extracts non-obvious knowledge (a fix, a workaround) into skills. Targets discoveries, not repetition. |
| [next-steps](https://claudemodhub.com/en/mods/next-steps) (Anthropic community marketplace) | No | No | Yes, incl. commands | No | Band | Forks the model after each turn, gives it the session's skills and slash commands, shows up to three next prompts; unknown commands are dropped. |
| [next-steps-autopilot](https://github.com/varunmoka7/next-steps-autopilot) | No | No | Yes | Yes, global | Band | /auto sends suggestion 1 after a 10 s countdown. Version 0.4.0 removed /auto after it merged code nobody approved; 0.6.0 brought it back. |
| [command-advisor](https://github.com/OsamaA140/command-advisor) | No | No | Rule-based | Asks first | Question card | Offers an installed command at workflow moments such as a failing build or an upcoming commit. |
| [Warp Active AI](https://docs.warp.dev/agent-platform/local-agents/active-ai) (outside Claude Code) | No | No | Yes | Click | Chips | Next-command prediction from shell history plus prompt suggestion chips; the closest analogue for the prediction half. |

The three repos opened in full for this review (both skill-spotters and skill-fog) show 0 stars and 3 to 44 commits. Treat them as reference designs, not dependencies.

## Gap
<sub>[↑↑ TOC](#table-of-contents) · [← Prior art](#prior-art) · [Architecture →](#architecture)</sub>


Four things are missing everywhere, and all four are about trust rather than detection.

1. **Prediction over the user's own library.** Built-in suggestions and next-steps predict free text with an LLM on every turn. None learns which commands tend to follow which, or in which repo state, and none outputs a probability that can be thresholded.
2. **Per-command autonomy.** The only auto-run in the field (next-steps-autopilot) is one global switch for whatever the model suggests first, and it has already merged unapproved code once. skill-spotter decides invocability once, at draft time, and never revisits it.
3. **Explanation.** No tool shows, per command, the evidence that created it, what running it will touch, and whether it is armed for auto mode.
4. **A closed loop.** Library usage never flows back: unused commands are not retired, rejected predictions do not demote anything, and a rephrased request that matches an existing command is not caught.

One requested capability is already native. Typing a request that matches a model-invocable skill's description lets Claude load that skill on its own. Intercepting the request and offering the command explicitly adds determinism and saves the model's routing step, not a new capability.

## Architecture
<sub>[↑↑ TOC](#table-of-contents) · [← Gap](#gap) · [Detection →](#detection)</sub>


Only the local predictor and policy can arm an auto-run.

```text
session   Mod UI ---run---> Executor ---------> Capture hooks
            ^                                         |
            | decision                                | every turn
            |                                         v
core      Policy <-------- Predictor <---------- Event store
                               ^                      |
                               | closed set           |
                               | of commands          v
library   Library -------------+    Drafter <------ Miner
            ^                          |
            +--------------------------+
```

- The top row runs inside the Claude Code session (mod and hooks). The middle and bottom rows are the local core and the library.
- Capture feeds the store, mining and drafting fill the library, and the predictor chooses only among library commands.
- The policy alone decides whether a prediction is shown, prefilled or run.
- The model is called only by the drafter and by the gated tie-breaker, which can suggest but never arm a run.

## Detection
<sub>[↑↑ TOC](#table-of-contents) · [← Architecture](#architecture) · [Command synthesis →](#command-synthesis)</sub>


A request counts as repeated when its wording and its actions both match earlier turns, because each signal alone fails in a known way. Wording alone merges "fix the tests" in two unrelated repos; actions alone merge different intents that happen to run the same tools. skill-spotter (ykisana) already uses both signals, so this design inherits the idea.

1. **Capture, per turn.** Sanitised prompt, a tool-trace signature (each tool call reduced to a template, so `uv run pytest -k foo` becomes `pytest`), repo id, branch, files-touched globs, timestamp, session id, the previous command id, and whether the user corrected Claude in the next turn. Skip slash commands, scheduled runs and forked sessions, as auto-skill does. Never store tool output or file contents.
2. **Normalise.** Mask secrets, then replace paths, numbers, hashes, URLs and issue ids with typed placeholders (`<path>`, `<int>`, `<issue>`). Keep the unmasked values locally, because slot extraction needs them.
3. **Retrieve candidates cheaply.** SQLite FTS5 over normalised prompts plus MinHash over trace shingles. Most turns stop here with no model call, which is the gate that keeps iliailmer's skill-spotter at about 4% pass-through.
4. **Score similarity.** sim = α·cos(prompt embedding) + (1 − α)·Jaccard(trace shingles), α ≈ 0.6, with a small local embedding model. Assign the turn to the nearest cluster above a threshold, or open a new one (leader clustering, online).
5. **Promote.** A cluster becomes a candidate at 3 occurrences in 2+ sessions on 2+ days within 30 days, and never when its trace is trivial (only reads or `git status`).
6. **Rank candidates by value, not count.** value = occurrences × (prompt length + steps per run) × (1 + corrections per run). Repeats where the user keeps correcting Claude rank highest, because a skill freezes the correction.
7. **Mine sequences too.** Count transitions between clusters and commands. A pair that recurs (command A, then nearly always request B) becomes a macro candidate, and the same counts feed prediction.

## Command synthesis
<sub>[↑↑ TOC](#table-of-contents) · [← Detection](#detection) · [Prediction →](#prediction)</sub>


A draft command is built from the cluster's own data first and the model second, so its parameters and permissions come from evidence rather than from the model's guess.

1. **Extract slots.** Align the cluster's raw prompts token by token. Spans that stay constant form the template; spans that vary become parameters, typed by their placeholder (`<path>`, `<issue>`, `<branch>`). These map to `$ARGUMENTS` in the skill.
2. **Derive least-privilege tools.** The union of tool templates seen across the cluster's runs becomes the proposed `allowed-tools`. A run that needed a tool the others did not is flagged, not silently granted.
3. **Classify risk** from those templates (see [Autonomy and auto-execution](#autonomy-and-auto-execution)): read-only, local and reversible, or external side effects.
4. **Draft with the model.** One call (`claude -p` with a small model, or `$.model.fork` inside a mod) receives the template, the slots, two or three tool traces and every correction the user made in those runs. It returns a SKILL.md whose description reuses the user's actual trigger wording, so model routing also works.
5. **Set invocation by risk.** Anything above read-only is drafted with model invocation disabled, so it runs only when typed or chosen in the panel. Check the exact frontmatter keys against the current skills docs before implementing.
6. **Keep provenance outside the skill.** A sidecar record holds cluster id, evidence prompt ids, risk class, autonomy level, version and acceptance stats. The SKILL.md stays clean and portable.
7. **Verify by replay (optional, costs a run).** Run the draft headless in a scratch git worktree with arguments from a past instance and compare the resulting tool trace with the original. A trace mismatch blocks acceptance; skill-spotter's `verify` tests only whether the description triggers.

**Where accepted commands live.** Not inside selfautomate itself: an installed plugin is managed code, and writing into it couples the library to the engine's updates. Use two plugins instead. The engine (selfautomate) observes, predicts and draws UI. The library (for example `~/.claude/selfautomate-library`, a git repo registered as a local marketplace) holds the generated skills, and project-specific ones go to the repo's `.claude/skills` as a reviewable diff. "Add it to the plugin" then means a commit to the library.

## Prediction
<sub>[↑↑ TOC](#table-of-contents) · [← Command synthesis](#command-synthesis) · [Autonomy and auto-execution →](#autonomy-and-auto-execution)</sub>


Prediction picks from a closed set (the library plus "none"), so a cheap local model can do most of the work and an LLM is only a tie-breaker. That is the main difference from built-in prompt suggestions, which spend one model request after every reply on open-ended text.

**Layer 1, local, every turn.** P(next = c | context) for each command c, from two parts combined in a logistic model:

- Sequence: a smoothed n-gram over command and cluster ids (what the user ran or asked last, and the one before), per repo with backoff to global.
- Triggers: features of the state the turn left behind, such as a commit just made, tests failing, a branch name pattern, file types touched, time since session start.

Trained online from the event store; each shown prediction and its outcome is a labelled example. Output is calibrated (Platt scaling), so 0.8 means right about 8 times in 10.

**Layer 2, model, gated.** Only when the top two candidates are within a margin and both above a floor, `$.model.fork` gets the candidate list and must answer with one id or "none". Target: under 10% of turns.

**Interception, on submit.** When a typed prompt matches a library command above a high similarity threshold, the band offers "Run /update-changelog 2.4.1 instead?" with the slots already filled. An opt-in setting rewrites the prompt into the invocation directly.

**Measurement.** Log every prediction with its outcome: accepted, ignored, or ignored but then typed as an equivalent request (a miss of the UI, not the model). Track precision at 1, coverage, and Brier score per command; these numbers drive the autonomy ladder.

Built-in suggestions stay on. The band shows command predictions; the ghost text keeps doing open-ended next prompts.

## Autonomy and auto-execution
<sub>[↑↑ TOC](#table-of-contents) · [← Prediction](#prediction) · [The panel →](#the-panel)</sub>


Each command has its own autonomy level, capped by its risk class, raised only by the user, and lowered automatically by a single rejection. Auto mode is therefore a list of individually armed commands, never one global switch.

| Level | What happens when the command is predicted | Allowed for risk classes |
| --- | --- | --- |
| L0 Off | Never offered proactively; still runnable by name | All |
| L1 Suggest | Shown in the band and the pane | All |
| L2 Prefill | Invocation placed in the prompt box; Enter sends it | All |
| L3 Countdown | Sent after a countdown (default 8 s); any key cancels | R0, R1 |
| L4 Immediate | Sent at once, with a toast saying what ran | R0 only |

| Risk class | Derived from the command's tool templates | Examples |
| --- | --- | --- |
| R0 Read-only | Read, search, status and log commands, no writes | Summarise today's diff, list open TODOs |
| R1 Local, reversible | Writes inside the git worktree only | Update the changelog, regenerate fixtures |
| R2 External | Network writes, pushes, PRs, deploys, publishes, deletes outside git, MCP tools that send | Open a PR, post to Slack, release |

**Promotion rule.** L3 and L4 need the user's explicit opt-in per command, plus a record of at least 10 predictions with precision at least 0.9 in the same repo. Both thresholds are settings; the opt-in is not.

**Hard invariants.**

- Auto-run never changes the permission mode: every permission prompt still appears.
- No auto-run above L2 while the session runs with permissions bypassed.
- Only Layer 1 can arm an auto-run. The model tie-breaker can suggest but never trigger one, because model output can be steered by injected text in files or tool results. The [self-command](https://www.claudepluginhub.com/plugins/kilimcininkoroglu-self-command-plugins-self-command) plugin warns about exactly this path.
- At most one auto-run per turn and no chains: an auto-run turn cannot trigger another auto-run.
- One cancel or a rejected result drops the command to L2 and notifies the user; a global kill switch (`/selfautomate auto off`) and a per-repo allowlist sit above everything.
- Runs start only when the session is idle and the prompt box is empty.

## The panel
<sub>[↑↑ TOC](#table-of-contents) · [← Autonomy and auto-execution](#autonomy-and-auto-execution) · [Storage, privacy and cost →](#storage-privacy-and-cost)</sub>


The UI uses three mod surfaces, each for a different moment: the band for now, the pane for review, the status line for a glance.

- **Band above the prompt.** The top prediction if it clears the threshold, for example `/update-changelog 2.4.1 · 0.86 · after a release commit [Run] [Not now] [Why]`, or one new draft waiting for review. Never more than two items.
- **Pane beside the conversation** (`/selfautomate`). Four groups: Predicted now, Library, Drafts, Retired.
- **Status line.** For example `sa: 2 drafts · 3 armed`, where armed means L3 or L4. A toast reports every auto-run.

Each row in the pane carries the requested fields:

| Field | Shows | Comes from |
| --- | --- | --- |
| Command | Name, scope (user or project), version | Library |
| Why relevant | Occurrences, sessions, last seen; expandable sample prompts; current prediction probability and the trigger that fired | Cluster record, Layer 1 |
| What it does | Two-line summary, parameters, tools it may use, paths it writes | SKILL.md, sidecar |
| Risk | R0, R1 or R2 and the tool that set it | Risk classifier |
| Auto mode | Current level, cap, track record ("14 of 15 accepted") | Sidecar, prediction log |
| Actions | Run, edit, set level, snooze, retire | Pane controls |

Drafts carry two more actions: accept (commit to the library) and merge into an existing command when the cluster overlaps one.

## Storage, privacy and cost
<sub>[↑↑ TOC](#table-of-contents) · [← The panel](#the-panel) · [Implementation →](#implementation)</sub>


Everything runs locally except drafting, optional replay verification and the gated tie-breaker, and those use the existing Claude Code login.

- **Store.** One SQLite file in the plugin's data directory with four tables: turns, clusters, commands, predictions. Raw turns expire after 90 days; cluster summaries and prediction stats stay.
- **Not stored.** Tool output, file contents, Claude's replies, secrets (masked before write).
- **Leaves the machine.** Only the prompts and traces of one cluster, at drafting time, and the candidate list at tie-break time.
- **Latency budget.** The synchronous path on prompt submit (interception) under 50 ms; capture, clustering and model training run asynchronously.
- **Model cost.** Drafting: one small-model call per accepted candidate. Tie-break: one forked request, on under 10% of turns. For scale, built-in prompt suggestions already spend one request on every reply.

## Implementation
<sub>[↑↑ TOC](#table-of-contents) · [← Storage, privacy and cost](#storage-privacy-and-cost) · [↓ Repository layout](#repository-layout) · [Phases →](#phases)</sub>


Split the work into a plain core that knows nothing about Claude Code's UI, and a thin mod that draws and acts. The core can then be tested offline against real history, and it survives changes to the mod API, which is recent (mods need Claude Code 2.1.287 or newer).

### Repository layout
<sub>[↑↑ TOC](#table-of-contents) · [↑ Implementation](#implementation) · [Data model →](#data-model)</sub>


```text
selfautomate/
├── .claude-plugin/plugin.json   # name, version, userConfig: thresholds, countdown, kill switch
├── hooks/
│   ├── hooks.json               # UserPromptSubmit, Stop, SessionEnd -> core capture (async)
│   └── register.mjs             # mod: band, pane, status, toasts, interception, auto-run
├── skills/selfautomate/SKILL.md # /selfautomate status | review | auto on|off | replay
├── core/                        # Python, no Claude Code dependency
│   ├── capture.py  normalise.py  cluster.py  slots.py
│   ├── risk.py  draft.py  verify.py  predict.py  policy.py
│   └── cli.py                   # replay | mine | draft | predict | stats | snapshot
└── tests/                       # golden transcripts, replay fixtures, injection cases
```

The core writes a JSON snapshot after each turn (top prediction, drafts, armed commands, pane rows). The mod reads it and shells out to the core only for actions such as accept or set level.

### Data model
<sub>[↑↑ TOC](#table-of-contents) · [↑ Implementation](#implementation) · [← Repository layout](#repository-layout) · [Policy →](#policy)</sub>


```sql
turns(id, session, repo, ts, prompt_norm, slots_json, trace_sig, prev_cmd, corrected)
clusters(id, centroid, support, sessions, days, first_seen, last_seen, value, status)
commands(id, name, scope, cluster_id, path, risk, level, opted_in, version)
predictions(id, ts, session, cmd_id, p, layer, shown_as, outcome)
```

### Policy
<sub>[↑↑ TOC](#table-of-contents) · [↑ Implementation](#implementation) · [← Data model](#data-model) · [Mod sketch →](#mod-sketch)</sub>


The policy is the part that matters most.

```python
CAP = {"R0": L4, "R1": L3, "R2": L2}

def decide(pred, cmd, s):
    if pred is None or pred.layer != 1 or pred.p < cmd.threshold:
        return NONE
    level = min(cmd.level, CAP[cmd.risk])
    if s.permissions_bypassed or s.auto_ran_this_turn or s.turn_was_auto \
            or not s.repo_allowed or not s.idle:
        level = min(level, L2)
    if level >= L3 and not (cmd.opted_in and cmd.n_pred >= 10 and cmd.precision >= 0.9):
        level = L2
    return {L1: SUGGEST, L2: PREFILL, L3: COUNTDOWN, L4: IMMEDIATE}.get(level, NONE)
```

### Mod sketch
<sub>[↑↑ TOC](#table-of-contents) · [↑ Implementation](#implementation) · [← Policy](#policy)</sub>


The calls below appear in published mods; the turn-end event name and the band and pane element format are not confirmed and must be checked against the mods reference.

```js
// hooks/register.mjs (sketch, not run)
import { atom, read, update } from 'claude-code'
import { loadSnapshot, bandFor, paneFor, act } from '../lib/ui.mjs'

const snap = atom({ plugin: 'selfautomate', key: 'snap' }, null)

export function register(on) {
  on('session.start', async ($, e, next) => { update(snap, await loadSnapshot($)); return next(e) })
  on('ui.render', { component: 'AbovePrompt' }, () => bandFor(read(snap)))
  on('ui.render', { component: 'Pane' }, () => paneFor(read(snap)))

  on('turn.end', async ($, e, next) => {              // event name: verify
    const s = await loadSnapshot($); update(snap, s)
    $.ui.status(`sa: ${s.drafts.length} drafts · ${s.armed.length} armed`)
    if (s.decision === 'IMMEDIATE') { await $.command.run(s.top.invocation); $.ui.toast(`ran ${s.top.name}`) }
    if (s.decision === 'COUNTDOWN') act.countdown($, s.top, s.countdown)  // cancels on any key
    return next(e)
  })
}
```

## Phases
<sub>[↑↑ TOC](#table-of-contents) · [← Implementation](#implementation) · [Risks →](#risks)</sub>


Each phase ends at a gate with measurable output. Work on phase N+1 does not start until phase N's gate passes.

1. **Phase 0. Replay, the go or no-go.** `selfautomate replay` over `~/.claude/projects/*/*.jsonl` lists the clusters that would have been promoted, with their value scores. Gate: at least about five worthwhile clusters. Otherwise stop and keep using skill-spotter.
2. **Phase 1. Detection, drafts, pane.** Live capture, clustering, slot extraction, drafting, accept into the library. No prediction yet.
3. **Phase 2. Interception.** Offer the matching command when the user types a request it covers.
4. **Phase 3. Prediction in shadow mode.** Layer 1 predicts and logs but shows nothing, for about two weeks, to measure precision on real use before any UI exists.
5. **Phase 4. Suggest and prefill.** Band and L2, plus the gated model tie-breaker.
6. **Phase 5. Auto mode.** L3 and L4 with every invariant, and a test suite of injection cases (files and tool results that try to steer a prediction).
7. **Phase 6. Upkeep.** Replay verification, retiring unused commands, merging overlapping ones.

Try each phase with `claude --plugin-dir ./selfautomate` in the terminal or the Code tab of Claude Desktop.

## Risks
<sub>[↑↑ TOC](#table-of-contents) · [← Phases](#phases) · [Open questions →](#open-questions)</sub>


The biggest risk is not technical: built-in /insights and prompt suggestions are already halfway to this, and Anthropic may close the gap first.

- **Skill sprawl.** Many model-invocable skills with overlapping descriptions blur routing and fill context. Mitigation: cap the library size, merge overlapping clusters, retire after 30 days unused.
- **Freezing bad habits.** A repeated request can be a workaround for something that should be fixed instead. Drafts are reviewed, never auto-accepted, and iliailmer's approach of also offering a CLAUDE.md rule, hook or alias is worth copying.
- **Prompt injection into auto mode.** Covered by the invariant that only the local Layer 1 can arm a run; keep the injection test suite in CI.
- **Mod API churn.** Mods are new; keeping the core separate limits the blast radius.
- **Cold start.** Prediction needs weeks of logged outcomes per command, so auto mode will be empty at first by design.

## Open questions
<sub>[↑↑ TOC](#table-of-contents) · [← Risks](#risks) · [Changes since the draft →](#changes-since-the-draft)</sub>


1. Default scope for new commands: the user library, or the current repo's `.claude/skills`?
2. Should interception ever rewrite a typed prompt without asking, even for R0 commands?
3. Sync the library across machines through its git remote, or keep it per machine?
4. Support other agents (Codex, Cursor) through the core, or stay Claude Code only?

## Changes since the draft
<sub>[↑↑ TOC](#table-of-contents) · [← Open questions](#open-questions) · [Sources →](#sources)</sub>


The sections above are the draft as it was. This is what was built differently, and why.

**Detection**

- *No embedding model, no MinHash.* Wording is compared with a lexical vector of stems, word pairs and letter triples, weighted by rarity. Every pair above the threshold then shares a word, so the full-text index alone finds all candidates. The price: a rephrasing that shares no telling word opens a cluster of its own.
- *"Trivial" is narrower.* Only looking around (`ls`, `grep`, `git status`) is trivial. The draft's wording would have ruled out the read-only commands that R0 exists for.
- *One hook, not three.* The mod captures after each turn, and a `SessionEnd` hook covers what is left. The snapshot comes back on the core's output rather than through a file.
- *The store* is in `~/.claude/selfautomate/`, because the plugin's data directory changes with the way it was installed.

**Commands**

- *`allowed-tools` grants only reading.* Claude Code skips the permission prompt for what a skill lists there, and the first invariant is that every prompt still appears.
- *The model words, the core decides.* Name, parameters, tools and invocation come from the runs. Text from prompts and from the model is made inert, because a skill's body can run a command as it loads.
- *The model is asked only when the person asks*, not for every candidate.
- *Risk classes are an allow-list*, judged per call while the transcript is read. An adversarial review of the first version, a list of what is dangerous, found some fifty harmful command lines classed as harmless. A command's class also follows its later runs, and an edited command counts as R2 until its own runs show otherwise.
- *A trial run* may look around more than the past runs did. Only writing with something else, doing less, or doing worse counts as a mismatch.
- *A trial run works in a clone, not a work tree*, and may only read and write files inside it. A work tree shares stashes, branches and tags with its repository, and a rule that allows a program allows it with every argument. What the run is refused still counts in the comparison.

**Interception** uses a dialog, not the band: the prompt is already on its way and has to be held. A request is matched only when the command covers all of it, and every doubt is a no.

**Prediction**

- *Three shared weights, not one model per command*, because no single command is run often enough to learn its own.
- *Calibrated on past turns*, not on the prediction log, which is empty for weeks. A backtest over the stored turns answers the question of phase 3 without waiting.
- *The plugin's own runs are left out* of the track record, the statistics and what the model learns. Otherwise a command would prove itself right by running.

**Auto mode**

- *More has to hold than the draft asks:* the turn must be one the person asked for, the command's file the one they accepted, and the engine itself must answer that it would still ask about a command nobody has allowed. All of it is checked again in the moment before the run.
- *Commands with parameters never run by themselves.* Nothing says what the arguments should be.
- *A layer 2 prediction suggests*, as the text says, where the policy sketch returned nothing.

**What the draft got wrong about people.** On the first real history, nearly every repeated request ended in a commit, a push or a deploy. That is R2, which never runs by itself. Guesses sure enough to show were rare. The drafts, the offer as you type and the trust layer around them carry the plugin, and auto mode will stay empty for many.

## Sources
<sub>[↑↑ TOC](#table-of-contents) · [← Changes since the draft](#changes-since-the-draft)</sub>


- [skill-spotter (ykisana)](https://github.com/ykisana/skill-spotter), [skill-spotter (iliailmer)](https://github.com/iliailmer/skill-spotter), [skill-fog](https://github.com/pabang0620/skill-fog): read in full
- [auto-skill (joey114132)](https://github.com/joey114132/auto-skill), [AutoSkill_Claude](https://github.com/CatVinci-Studio/AutoSkill_Claude), [auto-skill (MaTriXy)](https://www.claudepluginhub.com/plugins/matrixy-auto-skill)
- [continuous-learning-v2](https://www.skills.sh/affaan-m/everything-claude-code/continuous-learning-v2), [Claudeception](https://skills.sh/blader/Claudeception/claudeception)
- [/insights overview (SSW)](https://www.ssw.com.au/rules/use-claude-insights), [/insights report location](https://prosperinai.substack.com/p/claude-code-insights-command)
- [Prompt suggestions cost and setting](https://wmedia.es/en/tips/claude-code-prompt-suggestions-turn-off)
- [next-steps](https://claudemodhub.com/en/mods/next-steps), [next-steps-autopilot](https://github.com/varunmoka7/next-steps-autopilot), [command-advisor](https://github.com/OsamaA140/command-advisor), [prompt-queue](https://github.com/qurakchin/claude-code-prompt-queue), [self-command](https://www.claudepluginhub.com/plugins/kilimcininkoroglu-self-command-plugins-self-command)
- [Claude Code mods field guide](https://gist.github.com/ruvnet/a485e930b148185197fc53fd38b429ea), [OneWave mods examples](https://github.com/OneWave-AI/claude-code-mods)
- [Warp Active AI](https://docs.warp.dev/agent-platform/local-agents/active-ai)
- Working doc: [selfautomate. Prior art and design](https://claude.ai/artifact/997u4bMyANAWhoyCBr3J5p)
