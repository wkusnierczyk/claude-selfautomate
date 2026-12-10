import { expect, test } from 'claude-code/testing'

const WHY = { runs: 5, sessions: 3, days: 3, last_seen: 1790000000, samples: ['update the changelog for 2.4.1'] }
const ROW = {
  name: 'update-changelog', title: 'Update the changelog', summary: 'Adds an entry', why: WHY, params: ['version'], risk: 'R1',
  risk_by: 'Edit', tools: ['git log', 'Edit'], rules: [], once: ['git push'], files: ['*.md'],
}
const DRAFT = { ...ROW, cluster: 7, source: 'template', text: '---\ndescription: "x"\n---\n' }
const COMMAND = {
  ...ROW, id: 3, name: 'list-pulls', params: [], risk: 'R0', risk_by: '', scope: 'user', repo: '', version: 2, path: '/lib/x/SKILL.md',
  invocation: '/selfautomate-library:list-pulls', level: 1, cap: 4, opted_in: false,
}
const EMPTY = { version: 1, at: 0, predicted: [], library: [], drafts: [], retired: [], armed: 0, registered: true }
const FULL = { ...EMPTY, drafts: [DRAFT], library: [COMMAND], retired: [{ ...COMMAND, id: 4, name: 'old-one' }] }

const PANE = {
  plugin: 'selfautomate', component: 'Pane', requestId: 'selfautomate',
  props: { title: 'Selfautomate', isFocused: false, bodyColumns: 60, placement: 'dock', scroll: { offset: 0, bodyRows: 40 }, view: {} },
} as const

/** Stands for the engine and the core: `answers` by the core's verb. Returns what was asked of them. */
function engine(on: any, answers: Record<string, unknown> = {}) {
  const asked = { core: [] as string[][], status: [] as unknown[], ran: [] as unknown[], filled: [] as string[], toasts: [] as string[], env: [] as any[] }
  on('command.register', () => ({ value: { command: 'selfautomate' } }))
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }))
  on('session.info', () => ({ value: { transcriptPath: '/t/s.jsonl' } }))
  on('session.repo', () => ({ value: { root: '/work/app', remote: null, internal: false, name: null } }))
  on('turn.complete', () => ({ text: '' }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('ui.status', (_: any, e: any) => { asked.status.push(e.text); return { value: undefined } })
  on('ui.toast', (_: any, e: any) => { asked.toasts.push(e.text); return { value: undefined } })
  on('prompt.read', () => ({ value: { text: answers.box ?? '', cursor: 0 } }))
  on('prompt.fill', (_: any, e: any) => { asked.filled.push(e.text); return { isFilled: true } })
  on('command.run', (_: any, e: any) => { asked.ran.push([e.command, e.args]); return { text: '' } })
  on('process.run', (_: any, e: any) => {
    const args = e.argv.slice(3)
    asked.core.push(args)
    asked.env.push(e.init?.env)
    const verb = args[0] === 'turn' ? 'snapshot' : args[0]
    const given = answers[verb] ?? (verb === 'snapshot' ? FULL : { ok: true, result: {} })
    const stdout = typeof given === 'string' ? given : JSON.stringify(given)
    return { value: { exitCode: 0, stdout, stderr: answers.stderr ?? '', isStdoutTruncated: false, isStderrTruncated: false } }
  })

  return asked
}

const start = ($: any) => $.session.start({ cwd: '/work/app', surface: 'terminal', isInteractive: true })
const open = ($: any, args = '') =>
  $.command.run({ command: 'selfautomate', args, origin: { kind: 'composer' }, presentation: { isFullscreen: true, columns: 160 } })
const texts = async (ui: any) => (await ui.findAll({})).map((x: any) => x.text).join('\n')

test('a turn is captured, and the status line says what is there', async ($, on) => {
  const asked = engine(on)
  await start($)
  await $.turn.complete({ answer: '', durationMs: 1, isAborted: false, turnId: 't', reason: 'answered' } as any)
  expect(asked.core).toContainEqual(['turn', '--transcript', '/t/s.jsonl'])
  expect(asked.status.at(-1)).toBe('sa: 1 draft · 0 armed')
})

test("a subagent's turn is not captured", async ($, on) => {
  const asked = engine(on)
  await $.turn.complete({ answer: '', durationMs: 1, isAborted: false, turnId: 't', reason: 'answered', agentId: 'a' } as any)
  expect(asked.core).toEqual([])
})

test('the panel shows every group, on every surface', async ($, on) => {
  engine(on)
  await open($)
  for (const surface of ['terminal', 'desktop', 'vscode', 'mobile'] as const) {
    const ui = await $.ui.mount({ ...PANE, surface } as any)
    const all = await texts(ui)
    for (const word of ['Library', 'list-pulls', 'Drafts', 'update-changelog', 'Retired', 'old-one']) {
      expect(all).toContain(word)
    }
    await ui.unmount()
  }
})

test('a row unfolds into why, what, risk and auto mode', async ($, on) => {
  engine(on)
  await open($)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' } as any)
  await $.ui.press({ plugin: 'selfautomate', key: 'fold:draft:7' })
  let all = await texts(ui)
  for (const word of ['5 runs in 3 sessions', 'update the changelog for 2.4.1', 'Adds an entry', 'version', 'git log, Edit', '*.md', 'git push', 'because of Edit', 'description: "x"']) {
    expect(all).toContain(word)
  }
  await $.ui.press({ plugin: 'selfautomate', key: 'fold:command:3' })
  all = await texts(ui)
  expect(all).toContain('suggest; at most immediate for R0')
  expect(all).not.toContain('description: "x"')
  await ui.unmount()
})

test('each action of a draft asks the core for one thing', async ($, on) => {
  const asked = engine(on, { accept: { ok: true, result: { ...COMMAND, name: 'update-changelog' } }, draft: { draft: DRAFT, model_failed: false } })
  await open($)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' } as any)
  await $.ui.press({ plugin: 'selfautomate', key: 'fold:draft:7' })
  for (const [key, args] of [
    ['accept', ['accept', '7']], ['project', ['accept', '7', '--scope', 'project', '--repo', '/work/app']],
    ['word', ['draft', '7']], ['dismiss', ['dismiss', '7']],
  ] as const) {
    asked.core.length = 0
    await $.ui.press({ plugin: 'selfautomate', key: `${key}:draft:7` })
    expect(asked.core).toEqual([args, ['snapshot']])
  }
  await $.ui.press({ plugin: 'selfautomate', key: 'accept:draft:7' })
  expect(await texts(ui)).toContain('update-changelog is in your library. Run /reload-plugins to load it.')
  await ui.unmount()
})

test('an answer of an unknown shape does not break the panel', async ($, on) => {
  engine(on, { draft: { odd: true } })
  await open($)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' } as any)
  await $.ui.press({ plugin: 'selfautomate', key: 'fold:draft:7' })
  await $.ui.press({ plugin: 'selfautomate', key: 'word:draft:7' })
  expect(await texts(ui)).toContain('That did not work.')
  expect(await ui.find({ key: 'accept:draft:7' })).toBeDefined()
  await ui.unmount()
})

test('a refusal is shown as the core words it', async ($, on) => {
  engine(on, { accept: { ok: false, error: 'There is a command named x already.' } })
  await open($)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' } as any)
  await $.ui.press({ plugin: 'selfautomate', key: 'fold:draft:7' })
  await $.ui.press({ plugin: 'selfautomate', key: 'accept:draft:7' })
  expect(await texts(ui)).toContain('There is a command named x already.')
  expect(await ui.find({ key: 'accept:draft:7' })).toBeDefined()
  await ui.unmount()
})

test('a command without parameters runs; one with them waits in the prompt box', async ($, on) => {
  const asked = engine(on, { snapshot: { ...EMPTY, library: [COMMAND, { ...COMMAND, id: 5, name: 'p', invocation: '/lib:p', params: ['version'] }] } })
  await open($)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' } as any)
  await $.ui.press({ plugin: 'selfautomate', key: 'fold:command:3' })
  await $.ui.press({ plugin: 'selfautomate', key: 'run:command:3' })
  expect(asked.ran).toEqual([['selfautomate-library:list-pulls', '']])
  await $.ui.press({ plugin: 'selfautomate', key: 'fold:command:5' })
  await $.ui.press({ plugin: 'selfautomate', key: 'run:command:5' })
  expect(asked.filled).toEqual(['/lib:p '])
  expect(asked.ran.length).toBe(1)
  await ui.unmount()
})

test('a draft in the prompt box is left alone', async ($, on) => {
  const asked = engine(on, { box: 'half a thought', snapshot: { ...EMPTY, library: [{ ...COMMAND, params: ['version'] }] } })
  await open($)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' } as any)
  await $.ui.press({ plugin: 'selfautomate', key: 'fold:command:3' })
  await $.ui.press({ plugin: 'selfautomate', key: 'run:command:3' })
  expect(asked.filled).toEqual([])
  expect(asked.toasts[0]).toContain('version')
  await ui.unmount()
})

test('an uninstalled library offers to install itself', async ($, on) => {
  const asked = engine(on, { snapshot: { ...FULL, registered: false } })
  await open($)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' } as any)
  await $.ui.press({ plugin: 'selfautomate', key: 'register' })
  expect(asked.core).toContainEqual(['register'])
  await ui.unmount()
})

for (const [name, snapshot] of [['missing', ''], ['broken', '{'], ['older', { ...FULL, version: 0 }], ['odd', { version: 1 }]] as const) {
  test(`a ${name} snapshot draws an empty panel`, async ($, on) => {
    const asked = engine(on, { snapshot })
    await open($)
    const ui = await $.ui.mount({ ...PANE, surface: 'terminal' } as any)
    expect(await texts(ui)).toContain('Nothing repeated often enough yet.')
    expect(asked.status).toEqual([])
    await ui.unmount()
  })
}

test('the words of the command', async ($, on) => {
  engine(on, { status: 'sa: 1 draft', backfill: '12 turns added.', replay: 'Gate: go.' })
  expect((await open($, 'status')).text).toBe('sa: 1 draft')
  expect((await open($, 'backfill')).text).toBe('12 turns added.')
  expect((await open($, 'replay')).text).toBe('Gate: go.')
  expect((await open($, 'frobnicate')).text).toContain('Usage')
})

test('the settings reach the core', { options: { keep_days: 30 } } as any, async ($: any, on: any) => {
  const asked = engine(on)
  await start($)
  expect(JSON.parse(asked.env[0].SELFAUTOMATE_CONFIG).keep_days).toBe(30)
})
