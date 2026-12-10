import type { Register } from 'claude-code'

import { drawBand, prefill } from './band'
import { breakTie, clearPredicted, core, loadSeen, refresh, repository, show, soon } from './core'
import { find, isRequest, isUnasked, isWanted, runInPlaceOf } from './offer'
import { backfill, drawPane, PANE } from './pane'

const USAGE = 'Usage: /selfautomate [auto on|off|forbid|status | status | stats | backfill | replay]. Without a word it opens the panel.'

export const register: Register = (on, options) => {
  on('session.start', async ($, e, next) => {
    await $.command.register({
      name: 'selfautomate',
      description: 'Commands made from your repeated requests: open the panel',
      // `auto off` must not wait for a turn to end.
      immediate: true,
      argumentHint: '[auto on|off | status | stats | backfill | replay]',
    })
    // The first prompt need not wait for it.
    soon($, async () => {
      await loadSeen($)
      await refresh($, options)
    })

    return next(e)
  })

  // Which turn of the main conversation runs, or last ran: an answer that comes after the next one began is too late.
  let turn = ''
  let isRunning = false

  on('turn.start', ($, e, next) => {
    if (e.agentId === undefined) {
      turn = e.turnId
      isRunning = true
      soon($, () => clearPredicted($))
    }

    return next(e)
  })

  on('turn.complete', async ($, e, next) => {
    if (e.agentId === undefined) {
      isRunning = false
      soon($, async () => {
        const { transcriptPath } = await $.session.info()
        const isLate = () => isRunning || turn !== e.turnId
        const s = await refresh($, options, transcriptPath)

        if (isLate()) {
          await clearPredicted($)
        } else if (s !== null) {
          await prefill($, s)
          const settled = await breakTie($, options, s)

          // Shown in the band, and there alone: only the local model's own guess may fill the prompt box.
          if (settled !== null && !isLate()) {
            await show($, settled)
          }
        }
      })
    }

    return next(e)
  })

  // A hook that fails here is skipped, and the prompt goes through as typed.
  on('prompt.submit', async ($, e, next) => {
    const found = isRequest(e) ? await find($, options, e.text) : null

    if (found === null) {
      return next(e)
    }

    if (isUnasked(options, found)) {
      $.ui.toast(`Ran ${found.invocation} for “${e.text.trim().slice(0, 60)}”`)
    } else if (!(await isWanted($, found))) {
      return next(e)
    }

    runInPlaceOf($, found.invocation, e.text)

    return { drop: `Running ${found.invocation} instead.` }
  })

  on('command.run', { command: 'selfautomate' }, async ($, e) => {
    const word = e.args.trim()

    if (word === '') {
      await refresh($, options)
      await $.ui.open({ id: PANE, title: 'Selfautomate' })

      return { text: 'The panel is open.' }
    }

    if (word === 'backfill') {
      return { text: await backfill($, options), isTextDisplayOnly: true }
    }

    if (word === 'status' || word === 'replay' || word === 'stats') {
      // For the person alone: both quote prompts of other sessions, which this conversation has no need of.
      const { out, error } = await core($, options, [word], 600_000)

      return { text: out.trim() || error, isTextDisplayOnly: true }
    }

    const auto = /^auto(?:\s+(on|off|forbid|status))?$/.exec(word)

    if (auto !== null) {
      const { out, error } = await core($, options, ['auto', auto[1] ?? 'status', '--repo', await repository($)])
      await refresh($, options)

      return { text: out.trim() || error, isTextDisplayOnly: true }
    }

    return { text: USAGE }
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => (await drawBand($, e)) ?? next(e))
  on('ui.render', { component: 'Pane', requestId: PANE }, ($, e) => drawPane($, e, options))
}
