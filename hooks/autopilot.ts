import type { EngineInterface, PluginOptions, PromptSubmitInput } from 'claude-code'

import type { Command, Prediction, Snapshot } from '../types'
import { clearPredicted, core, refresh, repository, runCommand, setCountdown, soon, turnBegan } from './core'

/**
 * Runs an armed command, after a countdown or at once, and stops for anything the person does.
 *
 * It decides nothing. The core's policy says in the snapshot what may be done, and says it again, from scratch, in
 * the moment before the run. What is kept here is only what the core cannot see: whose turn this is, whether one
 * runs, the permission mode, and the prompt box. Each starts out as the value that forbids.
 */
let options: PluginOptions = {}
let seconds = 8
let mode = ''
let turn = ''
let isRunning = true
let by: 'person' | 'auto' | 'other' = 'other'
let next: 'person' | 'auto' | 'other' = 'other'
/** The prediction being counted down, and the one that last ran by itself; 0 for none. */
let counting = 0
let ran = 0
/** The text of the person's last prompt, or its command's record, by which its turn is known, and whether they touched the box during a run's checks. */
let asked = ''
let wasTouched = false

export function configure(given: PluginOptions): void {
  options = given
  seconds = Math.min(60, Math.max(3, Number(given['countdown_seconds']) || 8))
}

export function isLate(since: string): boolean {
  return isRunning || turn !== since
}

async function isBoxEmpty($: EngineInterface): Promise<boolean> {
  return (await $.prompt.read()).text === ''
}

async function stop($: EngineInterface): Promise<void> {
  counting = 0
  await setCountdown($, null)
}

/** The person turned it down: the core demotes the command, and its notice says so. */
async function reject($: EngineInterface, prediction: number, why: 'cancelled' | 'interrupted'): Promise<void> {
  await core($, options, ['reject', String(prediction), why])
  await clearPredicted($)
  await refresh($, options, '', true)
}

export async function cancel($: EngineInterface): Promise<void> {
  const prediction = counting

  if (prediction !== 0) {
    await stop($)
    await reject($, prediction, 'cancelled')
  }
}

async function run($: EngineInterface, since: string, prediction: Prediction): Promise<void> {
  if (isLate(since) || !(await isBoxEmpty($))) {
    return
  }

  wasTouched = false
  const repo = await repository($)
  const where = ['--repo', repo, '--cwd', await $.session.cwd()]
  const { out, error } = await core($, options, ['confirm', String(prediction.id), ...where, ...(await facts($))])
  let answer: { ok?: boolean; error?: string; result?: { name: string; invocation: string } } = {}

  try {
    answer = JSON.parse(out)
  } catch {
    // Refused below.
  }

  const command = /^\/([\w:-]+)$/.exec(answer.result?.invocation ?? '')?.[1]

  if (answer.ok !== true || command === undefined) {
    $.ui.toast(answer.error ?? `Nothing ran: ${error || 'the core gave no answer'}`)

    return
  }

  // The check took a moment. Whatever the person did in it comes first, and counts as a no like any key before it.
  // The box is read last, and nothing is waited for between the answer and the run: `touched` notes what comes meanwhile.
  const isStillGuarded = await isGuarded($)
  const isEmpty = await isBoxEmpty($)

  if (wasTouched || !isEmpty) {
    await reject($, prediction.id, 'cancelled')

    return
  }

  if (isLate(since) || !isStillGuarded) {
    return
  }

  next = 'auto'
  ran = prediction.id

  $.ui.toast(`Running /${answer.result?.name} by itself: ${prediction.p.toFixed(2)}, ${prediction.reason}`)

  if (!(await runCommand($, command))) {
    next = 'other'
    ran = 0
    $.ui.toast(`/${command} is not loaded, so nothing ran. Run /reload-plugins.`)
  }
}

function count($: EngineInterface, since: string, prediction: Prediction, left: number): void {
  $.clock.after(1000, async () => {
    if (counting !== prediction.id) {
      return
    }

    if (isLate(since)) {
      await stop($)
    } else if (left > 1) {
      await setCountdown($, { prediction: prediction.id, left: left - 1 })
      count($, since, prediction, left - 1)
    } else {
      await stop($)
      await clearPredicted($)
      await run($, since, prediction)
    }
  })
}

/** What to tell the core of the turn that just ended. */
export async function facts($: EngineInterface): Promise<string[]> {
  return ['--mode', (await isGuarded($)) ? mode : 'bypassPermissions', '--by', by]
}

/**
 * Whether a command nobody has allowed would still be asked about, now. The mode is only told with a prompt or at a
 * turn's end and can change in between. The engine's own verdict cannot be out of date, and it also shows where every
 * command is allowed by a rule. Nothing runs and nothing is drawn.
 */
async function isGuarded($: EngineInterface): Promise<boolean> {
  try {
    const verdict = await $.tool.check({ tool: 'Bash', input: { command: 'selfautomate-probe --would-anything-ask' } })

    return verdict.decision === 'ask' || verdict.decision === 'deny'
  } catch {
    return false
  }
}

export function sawMode(value: unknown): void {
  mode = typeof value === 'string' ? value : ''
}

/** A prompt was submitted. Only the person's own, at an idle prompt, lets the turn it starts lead to a run. */
export function submitted($: EngineInterface, e: PromptSubmitInput): void {
  const isPerson = e.origin.kind === 'composer' || e.origin.kind === 'bridge'

  if (isPerson) {
    next = e.turnId === undefined ? 'person' : 'other'
    asked = e.command === undefined ? e.text.trim() : `<command-name>/${e.command.name}</command-name>`
  } else if (!(next === 'auto' && e.origin.kind === 'plugin' && e.origin.name === $.plugin.name)) {
    next = 'other'
  }

  if (counting !== 0) {
    soon($, () => (isPerson ? cancel($) : stop($)))
  }
}

/** Whether a turn with this text is the one the person's last prompt asked for. A command's turn begins with its record. */
function isOf(text: string): boolean {
  return asked.startsWith('<command-name>') ? text.includes(asked) : text.trim() === asked
}

/** The prompt was dropped: no turn of it will come, and the next one is somebody else's. */
export function dropped(): void {
  next = 'other'
}

export function started($: EngineInterface, id: string, text: string): void {
  turn = id
  isRunning = true
  turnBegan()
  by = next === 'person' && !isOf(text) ? 'other' : next
  next = 'other'

  if (by !== 'auto') {
    ran = 0
  }

  if (counting !== 0) {
    soon($, () => stop($))
  }
}

export function ended($: EngineInterface, isAborted: boolean): void {
  isRunning = false

  if (isAborted && by === 'auto' && ran !== 0) {
    const prediction = ran
    ran = 0
    soon($, () => reject($, prediction, 'interrupted'))
  }
}

/** The person touched the prompt box. */
export function touched($: EngineInterface): void {
  wasTouched = true

  if (counting !== 0) {
    soon($, () => cancel($))
  }
}


/** Cuts the countdown short, at the person's word. */
export async function now($: EngineInterface, prediction: Prediction): Promise<void> {
  if (counting === prediction.id) {
    await stop($)
    await clearPredicted($)
    await run($, turn, prediction)
  }
}

/** Carries out what the policy allows of a fresh prediction. */
export async function act($: EngineInterface, since: string, s: Snapshot): Promise<void> {
  const [prediction] = s.predicted
  const command: Command | undefined = s.library.find(c => c.id === prediction?.command)

  // The core has weighed all of this. It is asked again here because these three are the mod's own to know.
  if (by !== 'person' || prediction?.layer !== 1 || command === undefined || isLate(since) || !(await isBoxEmpty($))) {
    return
  }

  if (prediction.action === 'immediate') {
    await clearPredicted($)
    await run($, since, prediction)
  } else if (prediction.action === 'countdown') {
    counting = prediction.id
    await setCountdown($, { prediction: prediction.id, left: seconds })
    count($, since, prediction, seconds)
  }
}

