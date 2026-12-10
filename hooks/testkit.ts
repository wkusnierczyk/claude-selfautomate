// What the mod's tests share: rows as the core sends them, and stand-ins for the engine and the core. Not shipped.
import { mock } from 'claude-code/testing'

export const WHY = { runs: 5, sessions: 3, days: 3, last_seen: 1790000000, samples: ['update the changelog for 2.4.1'] }
export const ROW = {
  name: 'update-changelog', title: 'Update the changelog', summary: 'Adds an entry', why: WHY, params: ['version'], risk: 'R1',
  risk_by: 'Edit', tools: ['git log', 'Edit'], rules: [], once: ['git push'], files: ['*.md'],
}
export const DRAFT = { ...ROW, cluster: 7, source: 'template', verified: null, text: '---\ndescription: "x"\n---\n' }
export const COMMAND = {
  ...ROW, id: 3, name: 'list-pulls', params: [], risk: 'R0', advice: '', risk_by: '', scope: 'user', repo: '', version: 2, path: '/lib/x/SKILL.md',
  invocation: '/selfautomate-library:list-pulls', level: 1, cap: 4, highest: 2, snoozed_until: 0, armed: false, record: [4, 3], lacks: ['6 more predictions'], cues: ['list', 'pull'],
}
export const EMPTY = { version: 1, at: 0, predicted: [], library: [], drafts: [], retired: [], armed: 0, overlaps: [], rules: [], macros: [], registered: true, tie: null, notices: [], auto: { on: false, here: false } }
export const FULL = { ...EMPTY, drafts: [DRAFT], library: [COMMAND], retired: [{ ...COMMAND, id: 4, name: 'old-one' }] }

export const PANE = {
  plugin: 'selfautomate', component: 'Pane', requestId: 'selfautomate',
  props: { title: 'Selfautomate', isFocused: false, bodyColumns: 60, placement: 'dock', scroll: { offset: 0, bodyRows: 40 }, view: {} },
} as const

/** Stands for the engine and the core: `answers` by the core's verb. Returns what was asked of them. */
export function engine(on: any, answers: Record<string, any> = {}) {
  const clock = mock.clock(on)
  const asked = { clock, core: [] as string[][], status: [] as unknown[], ran: [] as unknown[], filled: [] as string[], toasts: [] as string[], env: [] as any[], stdin: [] as string[], asks: [] as any[], sent: [] as string[], forks: [] as string[] }
  on('command.register', () => ({ value: { command: 'selfautomate' } }))
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }))
  on('session.info', () => ({ value: { transcriptPath: '/t/s.jsonl' } }))
  on('session.repo', () => ({ value: { root: '/work/app', remote: null, internal: false, name: null } }))
  on('turn.complete', () => ({ text: '' }))
  on('classic.Stop', () => ({}))
  on('session.cwd', () => ({ value: '/work/app/src' }))
  on('tool.check', { tool: 'Bash' }, () => { answers.onVerdict?.(); return { decision: answers.verdict ?? 'ask' } })
  on('classic.UserPromptSubmit', () => ({}))
  on('prompt.edit', (_: any, e: any) => ({ text: e.text + e.inputText, cursor: e.cursor + e.inputText.length }))
  on('prompt.change', (_: any, e: any) => ({ text: e.text }))
  on('turn.start', (_: any, e: any) => ({ turnId: e.turnId }))
  mock.store(on, { 'seen-drafts': answers.seen ?? [] })
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('ui.status', (_: any, e: any) => { asked.status.push(e.text); return { value: undefined } })
  on('ui.toast', (_: any, e: any) => { asked.toasts.push(e.text); return { value: undefined } })
  on('model.fork', (_: any, e: any) => { asked.forks.push(e.prompt); return { value: answers.fork ?? { isAnswered: false, reason: 'nothing-to-fork' } } })
  on('prompt.read', () => ({ value: { text: answers.box ?? '', cursor: 0 } }))
  on('prompt.fill', (_: any, e: any) => { asked.filled.push(e.text); return { isFilled: true } })
  on('command.run', async (_: any, e: any) => {
    asked.ran.push([e.command, e.args])
    await answers.running?.()
    if (answers.notLoaded) throw new Error('unknown command')
    return { text: '' }
  })
  on('prompt.submit', (_: any, e: any) => { asked.sent.push(e.text); return answers.drops ? { drop: 'no' } : { text: e.text } })
  on('tool.call', { tool: 'AskUserQuestion' }, (_: any, e: any) => {
    asked.asks.push(e.questions[0])
    if (answers.choose === undefined) return { deny: 'dismissed' }
    return { result: { questions: e.questions, answers: { [e.questions[0].question]: answers.choose } } }
  })
  on('process.run', async (_: any, e: any) => {
    await answers.held
    const args = e.argv.slice(3)
    asked.core.push(args)
    await answers.during?.(args[0])
    asked.env.push(e.init?.env)
    asked.stdin.push(e.init?.stdin ?? '')
    if (answers[`fail:${args[0]}`]) throw new Error('timed out')
    const verb = args[0] === 'turn' ? 'snapshot' : args[0]
    const given = answers[verb] ?? (verb === 'snapshot' ? FULL : { ok: true, result: {} })
    const stdout = typeof given === 'string' ? given : JSON.stringify(given)
    return { value: { exitCode: 0, stdout, stderr: answers.stderr ?? '', isStdoutTruncated: false, isStderrTruncated: false } }
  })

  return asked
}
