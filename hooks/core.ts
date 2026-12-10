import { atom, read, update } from 'claude-code'
import type { EngineInterface, PluginOptions } from 'claude-code'

import type { Command, Draft, Prediction, Snapshot } from '../types'

export const SNAPSHOT = 1

const snapshot = atom({ plugin: 'selfautomate', key: 'snapshot' } as const, null, {
  shape: `snapshot-${SNAPSHOT}`,
})
const unfolded = atom({ plugin: 'selfautomate', key: 'unfolded' } as const, '')
const note = atom({ plugin: 'selfautomate', key: 'note' } as const, '')
const isBusy = atom({ plugin: 'selfautomate', key: 'isBusy' } as const, false)
const trouble = atom({ plugin: 'selfautomate', key: 'trouble' } as const, '')

// The state library takes an atom only in the file that declares it, so the other files read and write through these.
export async function view($: EngineInterface) {
  return {
    snapshot: await read($, snapshot),
    unfolded: await read($, unfolded),
    note: await read($, note),
    isBusy: await read($, isBusy),
    trouble: await read($, trouble),
  }
}

export async function fold($: EngineInterface, key: string): Promise<void> {
  await update($, unfolded, was => (was === key ? '' : key))
}

/** Holds the panel's buttons back while `work` runs, then shows what it came to. */
export async function busy($: EngineInterface, work: () => Promise<string>): Promise<string> {
  await update($, isBusy, () => true)
  await update($, note, () => '')
  let said = 'That did not work.'

  try {
    said = await work()
  } catch {
    // Said below.
  } finally {
    await update($, note, () => said)
    await update($, isBusy, () => false)
  }

  return said
}

const waved = atom({ plugin: 'selfautomate', key: 'waved' } as const, 0)
const seen = atom({ plugin: 'selfautomate', key: 'seen' } as const, [])
const countdown = atom({ plugin: 'selfautomate', key: 'countdown' } as const, null)
const SEEN = 'seen-drafts'

export async function readCountdown($: EngineInterface) {
  return read($, countdown)
}

export async function setCountdown($: EngineInterface, to: { prediction: number; left: number } | null): Promise<void> {
  await update($, countdown, () => to)
}

/** What the band shows: at most one prediction and one new draft. */
export async function bandItems($: EngineInterface): Promise<{ predicted?: { prediction: Prediction; command: Command }; draft?: Draft }> {
  const s = await read($, snapshot)
  const prediction = s?.predicted[0]
  const command = s?.library.find(c => c.id === prediction?.command)
  const known = await read($, seen)
  const isShown = prediction !== undefined && command !== undefined && prediction.id !== (await read($, waved))

  return {
    predicted: isShown ? { prediction, command } : undefined,
    draft: s?.drafts.find(d => !known.includes(d.cluster)),
  }
}

export async function wave($: EngineInterface, id: number): Promise<void> {
  await update($, waved, () => id)
}

/** Takes the prediction down: the person has gone on to something else. */
export async function clearPredicted($: EngineInterface): Promise<void> {
  await update($, snapshot, s => (s === null || s.predicted.length === 0 ? s : { ...s, predicted: [] }))
}

export async function loadSeen($: EngineInterface): Promise<void> {
  const kept = await $.store.get(SEEN)
  await update($, seen, () => (Array.isArray(kept) ? kept.filter(n => typeof n === 'number') : []))
}

export async function markSeen($: EngineInterface, cluster: number): Promise<void> {
  const now = await update($, seen, was => [...was.filter(n => n !== cluster), cluster].slice(-200))
  await $.store.set(SEEN, now)
}

export async function unfold($: EngineInterface, key: string): Promise<void> {
  await update($, unfolded, () => key)
}

export type Answer = { ok: true; result: any } | { ok: false; error: string }

/** Runs the core with these arguments; its output, or a reason it has none. Never rejects. */
export async function core(
  $: EngineInterface,
  options: PluginOptions,
  args: string[],
  timeoutMs = 30_000,
  stdin = '',
): Promise<{ out: string; error: string }> {
  try {
    const ran = await $.process.run(['python3', '-I', `${$.plugin.root}/core/cli.py`, ...args], {
      env: { SELFAUTOMATE_CONFIG: JSON.stringify(options ?? {}) },
      timeoutMs,
      stdin,
    })

    if (ran.stdout.trim() !== '') {
      return { out: ran.stdout, error: '' }
    }

    // A traceback's last line; never the whole, which could quote a prompt.
    return { out: '', error: ran.stderr.trim().split('\n').pop()?.slice(0, 200) || `exit ${ran.exitCode}` }
  } catch {
    return { out: '', error: 'python3 could not be run. selfautomate needs Python 3.9 or newer.' }
  }
}

// How many turns of the main conversation have begun. A call that runs a command can fail because the command is not
// there, or because the person interrupted it: only in the second case has a turn begun since.
let turns = 0

export function turnBegan(): void {
  turns += 1
}

/** Runs a command. False when there was none to run, and true when it ran, to its end or not. */
export async function runCommand($: EngineInterface, command: string, args = ''): Promise<boolean> {
  const before = turns

  try {
    await $.command.run({ command, args })

    return true
  } catch {
    return turns !== before
  }
}

/** Starts work the session does not wait for, once the hook that asks for it has answered. Its failure is its own. */
export function soon($: EngineInterface, work: () => Promise<unknown>): void {
  $.clock.after(0, async () => {
    try {
      await work()
    } catch {
      // Nothing to show and nobody waiting. The next turn tries again.
    }
  })
}

/** The repository the session is in, its main clone for a work tree; '' outside one. */
export async function repository($: EngineInterface): Promise<string> {
  return (await $.session.repo())?.root ?? ''
}

/**
 * Brings the snapshot up to date: after a turn, with its transcript and what the mod knows of it, or after an action.
 * `withNotices` asks for what the person should hear of; a turn always does.
 */
export async function refresh(
  $: EngineInterface,
  options: PluginOptions,
  transcript = '',
  withNotices = false,
  facts: string[] = [],
): Promise<Snapshot | null> {
  const repo = ['--repo', await repository($)]
  const { out, error } = await core($, options, transcript === '' ? ['snapshot', ...repo, ...(withNotices ? ['--notices'] : [])] : ['turn', '--transcript', transcript, ...repo, ...facts])
  const found = parse(out)

  // A core that fails must not look like a library with nothing in it.
  await update($, trouble, () => (found !== null ? '' : error !== '' ? error : 'its core answered in a form this panel does not know. Run /reload-plugins.'))

  if (found === null) {
    $.ui.status('sa: not working')
  } else {
    await update($, snapshot, () => found)
    $.ui.status(line(found))

    for (const notice of found.notices ?? []) {
      $.ui.toast(notice)
    }
  }

  return found
}

/** Puts the core's question to the model, and its answer to the core. Null when there is nothing to show for it. */
export async function breakTie($: EngineInterface, options: PluginOptions, s: Snapshot): Promise<Snapshot | null> {
  if (s.tie === null || s.tie === undefined) {
    return null
  }

  const reply = await $.model.fork({ prompt: s.tie.prompt })

  if (!reply.isAnswered) {
    return null
  }

  const { out } = await core($, options, ['tie', String(s.tie.prediction), '--repo', await repository($)], 30_000, reply.text.slice(0, 200))

  return parse(out)
}

export async function show($: EngineInterface, s: Snapshot): Promise<void> {
  await update($, snapshot, () => s)
}

export function parse(text: string): Snapshot | null {
  try {
    const found = JSON.parse(text)

    return found?.version === SNAPSHOT && Array.isArray(found.library) && Array.isArray(found.drafts) ? found : null
  } catch {
    return null
  }
}

export function line(s: Snapshot): string | undefined {
  if (s.drafts.length === 0 && s.library.length === 0) {
    return undefined
  }

  const off = s.armed > 0 && !(s.auto?.on && s.auto.here) ? ' (auto off)' : ''

  return `sa: ${s.drafts.length} ${s.drafts.length === 1 ? 'draft' : 'drafts'} · ${s.armed} armed${off}`
}

/** An action that answers `{ ok, result | error }`: runs it, says what it came to, and redraws. */
export async function act(
  $: EngineInterface,
  options: PluginOptions,
  args: string[],
  said: (result: any) => string,
  timeoutMs?: number,
): Promise<Answer> {
  let answer: Answer = { ok: false, error: 'The core gave no answer.' }

  await busy($, async () => {
    const { out, error } = await core($, options, args, timeoutMs)

    try {
      const given = JSON.parse(out)
      answer = given.ok === false ? given : { ok: true, result: given.result ?? given }
    } catch {
      answer = { ok: false, error: error || 'The core gave no answer.' }
    }

    return answer.ok ? said(answer.result) : answer.error
  })
  await refresh($, options)

  return answer
}
