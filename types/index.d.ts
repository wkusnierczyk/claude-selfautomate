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

export type Draft = Row & { cluster: number; source: 'template' | 'model'; text: string }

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
  /** The highest level this version can be set to, at most `cap`. */
  settable: number
  /** Seconds since the epoch until which it is not offered; 0 when it is. */
  snoozed_until: number
  opted_in: boolean
}

export type Prediction = {
  id: number
  command: number
  p: number
  reason: string
  layer: 1 | 2
  /** What the policy lets it do at an idle prompt. */
  action: 'suggest' | 'prefill'
}

export type Snapshot = {
  version: number
  at: number
  predicted: Prediction[]
  library: Command[]
  drafts: Draft[]
  retired: Command[]
  armed: number
  registered: boolean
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
      /** The prediction the person waved away, by id: the band leaves it out. */
      waved: number
      /** The drafts the band has shown and the person has answered, by cluster. Kept in the store as well. */
      seen: number[]
    }
  }
}
