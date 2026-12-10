/** What `core/snapshot.py` prints. Change `SNAPSHOT` in hooks/core.ts with `VERSION` there. */
export type Why = { runs: number; sessions: number; days: number; last_seen: number; samples: string[] }

export type Row = {
  name: string
  title: string
  summary: string
  why: Why
  params: string[]
  risk: 'R0' | 'R1' | 'R2'
  risk_by: string
  tools: string[]
  rules: string[]
  once: string[]
  files: string[]
}

export type Draft = Row & { cluster: number; source: 'template' | 'model'; text: string; verified: Verified | null }

/** What a trial run of a draft came to, against the past runs. */
export type Verified = { ok: boolean; missing: string[]; extra: string[]; worse: string[]; with: string }

export type Command = Row & {
  id: number
  scope: 'user' | 'project'
  repo: string
  version: number
  path: string
  invocation: string
  /** What a prompt must contain, in lower case, for this command to match it. */
  cues: string[]
  level: number
  cap: number
  /** The highest level this version can carry out for it, at most `cap`. */
  highest: number
  /** Predictions that came out in this repository, and how many were right. */
  record: [number, number]
  /** What it still lacks to run by itself here, as sentences; empty when the person may arm it. */
  lacks: string[]
  /** Seconds since the epoch until which it is not offered; 0 when it is. */
  snoozed_until: number
  /** Why the panel proposes to retire it; empty when it does not. */
  advice: string
  /** Whether it may run by itself in this repository. */
  armed: boolean
}

export type Side = ['draft' | 'command', number]

export type Prediction = {
  id: number
  command: number
  p: number
  reason: string
  layer: 1 | 2
  /** What the policy lets it do at an idle prompt. */
  action: 'suggest' | 'prefill' | 'countdown' | 'immediate'
}

export type Snapshot = {
  version: number
  at: number
  predicted: Prediction[]
  library: Command[]
  drafts: Draft[]
  retired: Command[]
  armed: number
  /** Pairs that may be one intent, the likeliest first. */
  overlaps: { a: Side; b: Side; likeness: number }[]
  /** Standing instructions the person keeps giving, better kept in CLAUDE.md than as a command. */
  rules: { cluster: number; text: string; runs: number; sessions: number }[]
  /** Commands that keep following each other. */
  macros: { first: string; second: string; times: number; share: number }[]
  registered: boolean
  /** Auto mode's switch, and whether this repository is on its list. */
  auto: { on: boolean; here: boolean }
  /** What the person should hear of, once. */
  notices: string[]
  /** A question to put to the model about the last turn, whose answer goes back to the core. */
  tie: { prediction: number; prompt: string } | null
}

declare module 'claude-code' {
  interface PluginState {
    selfautomate: {
      snapshot: Shaped<Snapshot | null>
      /** The row of the pane that is unfolded: `draft:<cluster>` or `command:<id>`. */
      unfolded: string
      /** What the last action came to, and whether one runs. */
      note: string
      isBusy: boolean
      /** Why the core gave no snapshot the last time it was asked; '' when it did. */
      trouble: string
      /** The prediction the person waved away, by id: the band leaves it out. */
      waved: number
      /** The prediction about to run by itself, and the seconds left. */
      countdown: { prediction: number; left: number } | null
      /** The drafts the band has shown and the person has answered, by cluster. Kept in the store as well. */
      seen: number[]
    }
  }
}
