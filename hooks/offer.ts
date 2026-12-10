import type { EngineInterface, PluginOptions, PromptSubmitInput } from 'claude-code'

import { core, repository, runCommand, soon, view } from './core'

const RUN = 'Run the command'
const SEND = 'Send as typed'
/** How long a prompt may wait for the core before it goes through as typed. */
const PATIENCE_MS = 600

export type Match = { id: number; name: string; invocation: string; args: string[]; score: number; risk: string; unasked: boolean }

/** Whether a submitted prompt is the person's own request at an idle prompt: nothing else is ever held. */
export function isRequest(e: PromptSubmitInput): boolean {
  return (
    (e.origin.kind === 'composer' || e.origin.kind === 'bridge') &&
    e.command === undefined &&
    e.isMeta === undefined &&
    e.turnId === undefined &&
    (e.attachments ?? []).length === 0 &&
    e.text.length <= 500 &&
    !/^\s*[/!#@]/.test(e.text)
  )
}

/** The library command that covers this prompt, or null. Most prompts are settled here, without asking the core. */
export async function find($: EngineInterface, options: PluginOptions, text: string): Promise<Match | null> {
  const { snapshot } = await view($)
  const lower = text.toLowerCase()
  const couldMatch = (snapshot?.library ?? []).some(
    c => c.level > 0 && (c.cues ?? []).length > 0 && c.cues.every(cue => lower.includes(cue)),
  )

  if (!couldMatch) {
    return null
  }

  const repo = await repository($)
  const { out } = await core($, options, ['match'], PATIENCE_MS, JSON.stringify({ prompt: text, repo }))

  try {
    const found = JSON.parse(out)

    return typeof found?.invocation === 'string' && found.invocation.startsWith('/') ? found : null
  } catch {
    return null
  }
}

/** Whether the person asked for such a match to run without a question. The core and the mod must both say so. */
export function isUnasked(options: PluginOptions, found: Match): boolean {
  return options['replace_unasked'] === true && found.unasked === true && found.risk === 'R0'
}

/** Asks whether to run the command in the prompt's place. Anything but a clear yes sends the prompt as typed. */
export async function isWanted($: EngineInterface, found: Match): Promise<boolean> {
  try {
    const answer = await $.ui.ask(`Your command ${found.invocation} does this. Run it instead?`, {
      header: 'Command',
      options: [RUN, SEND],
    })

    return answer === RUN
  } catch {
    return false
  }
}

/** The engine puts a dropped prompt back into the box. Once its command runs it has no business there. */
async function takeBack($: EngineInterface, typed: string): Promise<void> {
  if ((await $.prompt.read()).text.trim() === typed.trim()) {
    await $.prompt.fill({ text: '' })
  }
}

/** Runs an invocation once the prompt it stands for has been dropped. When it cannot run, the person gets their text back. */
export function runInPlaceOf($: EngineInterface, invocation: string, typed: string): void {
  const [, command = '', args = ''] = /^\/(\S+)\s*([\s\S]*)$/.exec(invocation) ?? []

  // After this hook has answered: a command waits for the session to be idle, and the session waits for the hook.
  soon($, async () => {
    if (await runCommand($, command, args)) {
      await takeBack($, typed)
    } else {
      const box = await $.prompt.read()

      if (!box.text.includes(typed.trim())) {
        await $.prompt.fill({ text: typed, mode: box.text === '' ? 'replace' : 'append' })
      }

      $.ui.toast(`/${command} is not loaded, so nothing ran. Run /reload-plugins, or press Enter to send your request.`)
    }
  })
}
