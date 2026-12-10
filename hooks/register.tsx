import type { Register } from 'claude-code'

import { act, configure, dropped, ended, facts, isLate, sawMode, started, submitted, touched } from './autopilot'
import { drawBand, prefill } from './band'
import { breakTie, clearPredicted, core, loadSeen, refresh, repository, show, soon } from './core'
import { find, isRequest, isUnasked, isWanted, runInPlaceOf } from './offer'
import { backfill, drawPane, PANE } from './pane'

const USAGE = 'Usage: /selfautomate [auto on|off|forbid|status | status | stats | backfill | replay]. Without a word it opens the panel.'

export const register: Register = (on, options) => {
  configure(options)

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

  // The settings hooks' events carry the permission mode, which nothing else tells a mod.
  on('classic.UserPromptSubmit', ($, e, next) => {
    sawMode(e.permission_mode)

    return next(e)
  })

  on('classic.Stop', ($, e, next) => {
    sawMode(e.permission_mode)

    return next(e)
  })

  on('prompt.edit', ($, e, next) => {
    touched($)

    return next(e)
  })

  on('prompt.change', ($, e, next) => {
    if (e.text !== '') {
      touched($)
    }

    return next(e)
  })

  on('turn.start', ($, e, next) => {
    if (e.agentId === undefined) {
      started($, e.turnId, e.text)
      soon($, () => clearPredicted($))
    }

    return next(e)
  })

  on('turn.complete', async ($, e, next) => {
    if (e.agentId === undefined) {
      ended($, e.isAborted)
      soon($, async () => {
        const { transcriptPath } = await $.session.info()
        const s = await refresh($, options, transcriptPath, true, await facts($))

        if (isLate(e.turnId)) {
          await clearPredicted($)
        } else if (s !== null) {
          await prefill($, s)
          await act($, e.turnId, s)
          const settled = await breakTie($, options, s)

          // Shown in the band, and there alone: only the local model's own guess may fill the prompt box.
          if (settled !== null && !isLate(e.turnId)) {
            await show($, settled)
          }
        }
      })
    }

    return next(e)
  })

  // A hook that fails here is skipped, and the prompt goes through as typed.
  on('prompt.submit', async ($, e, next) => {
    submitted($, e)
    const found = isRequest(e) ? await find($, options, e.text) : null

    const pass = async () => {
      const answer = await next(e)

      if (answer.drop !== undefined) {
        dropped()
      }

      return answer
    }

    if (found === null) {
      return pass()
    }

    if (isUnasked(options, found)) {
      $.ui.toast(`Ran ${found.invocation} for “${e.text.trim().slice(0, 60)}”`)
    } else if (!(await isWanted($, found))) {
      return pass()
    }

    dropped()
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
