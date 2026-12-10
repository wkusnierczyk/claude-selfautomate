import { expect, mock, test } from 'claude-code/testing'

const WHY = { runs: 5, sessions: 3, days: 3, last_seen: 1790000000, samples: ['update the changelog for 2.4.1'] }
const ROW = {
  name: 'update-changelog', title: 'Update the changelog', summary: 'Adds an entry', why: WHY, params: ['version'], risk: 'R1',
  risk_by: 'Edit', tools: ['git log', 'Edit'], rules: [], once: ['git push'], files: ['*.md'],
}
const DRAFT = { ...ROW, cluster: 7, source: 'template', text: '---\ndescription: "x"\n---\n' }
const COMMAND = {
  ...ROW, id: 3, name: 'list-pulls', params: [], risk: 'R0', risk_by: '', scope: 'user', repo: '', version: 2, path: '/lib/x/SKILL.md',
  invocation: '/selfautomate-library:list-pulls', level: 1, cap: 4, highest: 2, snoozed_until: 0, armed: false, record: [4, 3], lacks: ['6 more predictions'], cues: ['list', 'pull'],
}
const EMPTY = { version: 1, at: 0, predicted: [], library: [], drafts: [], retired: [], armed: 0, registered: true, tie: null, notices: [], auto: { on: false, here: false } }
const FULL = { ...EMPTY, drafts: [DRAFT], library: [COMMAND], retired: [{ ...COMMAND, id: 4, name: 'old-one' }] }

const PANE = {
  plugin: 'selfautomate', component: 'Pane', requestId: 'selfautomate',
  props: { title: 'Selfautomate', isFocused: false, bodyColumns: 60, placement: 'dock', scroll: { offset: 0, bodyRows: 40 }, view: {} },
} as const

/** Stands for the engine and the core: `answers` by the core's verb. Returns what was asked of them. */
function engine(on: any, answers: Record<string, any> = {}) {
  const clock = mock.clock(on)
  const asked = { clock, core: [] as string[][], status: [] as unknown[], ran: [] as unknown[], filled: [] as string[], toasts: [] as string[], env: [] as any[], stdin: [] as string[], asks: [] as any[], sent: [] as string[], forks: [] as string[] }
  on('command.register', () => ({ value: { command: 'selfautomate' } }))
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }))
  on('session.info', () => ({ value: { transcriptPath: '/t/s.jsonl' } }))
  on('session.repo', () => ({ value: { root: '/work/app', remote: null, internal: false, name: null } }))
  on('turn.complete', () => ({ text: '' }))
  on('turn.start', (_: any, e: any) => ({ turnId: e.turnId }))
  mock.store(on, { 'seen-drafts': answers.seen ?? [] })
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('ui.status', (_: any, e: any) => { asked.status.push(e.text); return { value: undefined } })
  on('ui.toast', (_: any, e: any) => { asked.toasts.push(e.text); return { value: undefined } })
  on('model.fork', (_: any, e: any) => { asked.forks.push(e.prompt); return { value: answers.fork ?? { isAnswered: false, reason: 'nothing-to-fork' } } })
  on('prompt.read', () => ({ value: { text: answers.box ?? '', cursor: 0 } }))
  on('prompt.fill', (_: any, e: any) => { asked.filled.push(e.text); return { isFilled: true } })
  on('command.run', (_: any, e: any) => {
    asked.ran.push([e.command, e.args])
    if (answers.notLoaded) throw new Error('unknown command')
    return { text: '' }
  })
  on('prompt.submit', (_: any, e: any) => { asked.sent.push(e.text); return { text: e.text } })
  on('tool.call', { tool: 'AskUserQuestion' }, (_: any, e: any) => {
    asked.asks.push(e.questions[0])
    if (answers.choose === undefined) return { deny: 'dismissed' }
    return { result: { questions: e.questions, answers: { [e.questions[0].question]: answers.choose } } }
  })
  on('process.run', async (_: any, e: any) => {
    await answers.held
    const args = e.argv.slice(3)
    asked.core.push(args)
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

const start = ($: any) => $.session.start({ cwd: '/work/app', surface: 'terminal', isInteractive: true })
const open = ($: any, args = '') =>
  $.command.run({ command: 'selfautomate', args, origin: { kind: 'composer' }, presentation: { isFullscreen: true, columns: 160 } })
const texts = async (ui: any) => (await ui.findAll({})).map((x: any) => x.text).join('\n')

test('a turn is captured, and the status line says what is there', async ($, on) => {
  const asked = engine(on)
  await start($)
  await turn($, asked)
  expect(asked.core).toContainEqual(['turn', '--transcript', '/t/s.jsonl', '--repo', '/work/app'])
  expect(asked.status.at(-1)).toBe('sa: 1 draft · 0 armed')
})

test("a subagent's turn is not captured", async ($, on) => {
  const asked = engine(on)
  await $.turn.complete({ answer: '', durationMs: 1, isAborted: false, turnId: 't', reason: 'answered', agentId: 'a' } as any)
  await asked.clock.advance(1)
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
    expect(asked.core).toEqual([args, ['snapshot', '--repo', '/work/app']])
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
  engine(on, { status: 'sa: 1 draft', backfill: '12 turns added.', stats: 'Logged: nothing yet', replay: 'Gate: go.' })
  expect((await open($, 'status')).text).toBe('sa: 1 draft')
  expect((await open($, 'backfill')).text).toBe('12 turns added.')
  expect((await open($, 'stats')).text).toBe('Logged: nothing yet')
  expect((await open($, 'replay')).text).toBe('Gate: go.')
  expect((await open($, 'frobnicate')).text).toContain('Usage')
})

test('the settings reach the core', { options: { keep_days: 30 } } as any, async ($: any, on: any) => {
  const asked = engine(on)
  await start($)
  await asked.clock.advance(1)
  expect(JSON.parse(asked.env[0].SELFAUTOMATE_CONFIG).keep_days).toBe(30)
})

const MATCH = { id: 3, name: 'list-pulls', invocation: '/selfautomate-library:list-pulls', args: [], score: 0.95, risk: 'R0' }
const typed = (text: string, more = {}) => ({ text, wait: false, origin: { kind: 'composer' }, ...more }) as any

/** Submits a prompt and lets what it started finish. */
async function submit($: any, clock: any, e: any) {
  const answer = await $.prompt.submit(e)
  await clock.advance(1)

  return answer
}

test('a matching request is held, and the command runs in its place', async ($, on) => {
  const asked = engine(on, { match: { ...MATCH, invocation: "/selfautomate-library:p 2.4.1 'a b'" }, choose: 'Run the command' })
  await open($)
  const answer = await submit($, asked.clock, typed('List my open pulls'))
  expect(answer.drop).toContain('instead')
  expect(asked.asks[0].question).toContain("/selfautomate-library:p 2.4.1 'a b'")
  expect(JSON.parse(asked.stdin.at(-1)!)).toEqual({ prompt: 'List my open pulls', repo: '/work/app' })
  expect(asked.ran.at(-1)).toEqual(['selfautomate-library:p', "2.4.1 'a b'"])
  expect(asked.sent).toEqual([])
})

for (const [name, choose] of [['Send as typed', 'Send as typed'], ['something else', 'hm, what is that?'], ['nothing', undefined]] as const) {
  test(`answering ${name} sends the request as typed`, async ($, on) => {
    const asked = engine(on, { match: MATCH, choose })
    await open($)
    asked.ran.length = 0
    const answer = await submit($, asked.clock, typed('list my open pulls'))
    expect(answer.text).toBe('list my open pulls')
    expect(asked.sent).toEqual(['list my open pulls'])
    expect(asked.ran).toEqual([])
  })
}

test('what is not a request at an idle prompt is never held', async ($, on) => {
  const asked = engine(on, { match: MATCH, choose: 'Run the command' })
  await open($)
  for (const e of [
    typed('list my open pulls', { origin: { kind: 'plugin', name: 'x' } }), typed('list my open pulls', { origin: { kind: 'scheduled-trigger' } }),
    typed('list my open pulls', { origin: { kind: 'sdk' } }), typed('list my open pulls', { turnId: 't' }),
    typed('list my open pulls', { command: { name: 'x' } }), typed('list my open pulls', { attachments: [{ id: '1', kind: 'image' }] }),
    typed('/list pull'), typed('!list pull'), typed(`list pull ${'x'.repeat(500)}`),
  ]) {
    await submit($, asked.clock, e)
  }
  expect(asked.asks).toEqual([])
  expect(asked.core.filter(args => args[0] === 'match')).toEqual([])
})

test('the core is asked only about a prompt that could match', async ($, on) => {
  const asked = engine(on, { match: null })
  await open($)
  for (const text of ['list the files', 'pull the branch', 'explain this']) {
    await submit($, asked.clock, typed(text))
  }
  expect(asked.core.filter(args => args[0] === 'match')).toEqual([])
  await submit($, asked.clock, typed('list the pull requests that are stale'))
  expect(asked.core.filter(args => args[0] === 'match').length).toBe(1)
  expect(asked.asks).toEqual([])
  expect(asked.sent.length).toBe(4)
})

for (const answers of [{ 'fail:match': true }, { match: '' }, { match: 'Traceback' }, { match: { invocation: 'rm -rf' } }]) {
  test(`a core that fails lets the prompt through: ${JSON.stringify(answers)}`, async ($, on) => {
    const asked = engine(on, { ...answers, choose: 'Run the command' })
    await open($)
    await submit($, asked.clock, typed('list my open pulls'))
    expect(asked.sent).toEqual(['list my open pulls'])
    expect(asked.asks).toEqual([])
  })
}

test('a command that is not loaded gives the typed text back', async ($, on) => {
  const asked = engine(on, { match: MATCH, choose: 'Run the command', notLoaded: true })
  await open($)
  await submit($, asked.clock, typed('list my open pulls'))
  expect(asked.filled).toEqual(['list my open pulls'])
  expect(asked.toasts[0]).toContain('/reload-plugins')
})

for (const [name, replace, match, isAsked] of [
  ['runs without a question where that is on', true, { unasked: true }, false],
  ['asks where the setting is off, whatever the core says', false, { unasked: true }, true],
  ['asks for a command that writes, whatever the core says', true, { unasked: true, risk: 'R1' }, true],
  ['asks where the core does not say so', true, { unasked: false }, true],
] as const) {
  test(`a matching request ${name}`, { options: { replace_unasked: replace } } as any, async ($: any, on: any) => {
    const asked = engine(on, { match: { ...MATCH, ...match }, choose: 'Send as typed' })
    await open($)
    await submit($, asked.clock, typed('list my open pulls'))
    expect(asked.asks.length).toBe(isAsked ? 1 : 0)
    expect(asked.ran.length).toBe(isAsked ? 0 : 1)
    expect(asked.toasts.length).toBe(isAsked ? 0 : 1)
    expect(asked.sent.length).toBe(isAsked ? 1 : 0)
  })
}

const GUESS = { id: 11, command: 3, p: 0.86, reason: 'after git commit', layer: 1, action: 'suggest' }
const BAND = { plugin: 'selfautomate', component: 'AbovePrompt', props: { hasSurvey: false, bodyColumns: 120, view: {} } } as const
const ended = (more = {}) => ({ answer: '', durationMs: 1, isAborted: false, turnId: 't1', reason: 'answered', ...more }) as any
const begun = (turnId = 't1', more = {}) => ({ turnId, ...more }) as any

async function turn($: any, asked: any, turnId = 't1') {
  await $.turn.start(begun(turnId))
  await $.turn.complete(ended({ turnId }))
  await asked.clock.advance(1)
}

/** What the band shows, or '' when the plugin leaves it to the engine. */
async function band($: any, on: any, props = {}) {
  const ui = await $.ui.mount({ ...BAND, props: { ...BAND.props, ...props }, surface: 'terminal' })
  const all = await texts(ui)
  await ui.unmount()

  return all
}

test('the band shows the likeliest command with its probability and reason', async ($, on) => {
  const asked = engine(on, { snapshot: { ...EMPTY, library: [COMMAND], predicted: [GUESS] } })
  await turn($, asked)
  const all = await band($, on)
  for (const word of ['/list-pulls', '0.86', 'after git commit', 'Run', 'Not now', 'Why']) {
    expect(all).toContain(word)
  }
})

test('the band holds one prediction and one new draft at most', async ($, on) => {
  const many = { ...EMPTY, library: [COMMAND, { ...COMMAND, id: 8, name: 'second' }], predicted: [GUESS, { ...GUESS, id: 12, command: 8 }], drafts: [DRAFT, { ...DRAFT, cluster: 9, name: 'another' }] }
  const asked = engine(on, { snapshot: many })
  await turn($, asked)
  const all = await band($, on)
  expect(all).toContain('/list-pulls')
  expect(all).not.toContain('second')
  expect(all).toContain('update-changelog')
  expect(all).not.toContain('another')
})

test('no band with nothing to say, under a survey, or for a command that is gone', async ($, on) => {
  const answers = { snapshot: { ...EMPTY, library: [COMMAND], predicted: [GUESS] } as any }
  const asked = engine(on, answers)
  await turn($, asked)
  expect(await band($, on, { hasSurvey: true })).not.toContain('list-pulls')
  answers.snapshot = { ...EMPTY, predicted: [GUESS] }
  await turn($, asked, 't2')
  expect(await band($, on)).not.toContain('Not now')
  answers.snapshot = EMPTY
  await turn($, asked, 't3')
  expect(await band($, on)).not.toContain('Not now')
})

test('the buttons of a prediction', async ($, on) => {
  const asked = engine(on, { snapshot: { ...EMPTY, library: [COMMAND], predicted: [GUESS] } })
  await turn($, asked)
  let ui = await $.ui.mount({ ...BAND, surface: 'terminal' } as any)
  await $.ui.press({ plugin: 'selfautomate', key: 'why' })
  const pane = await $.ui.mount({ ...PANE, surface: 'terminal' } as any)
  const all = await texts(pane)
  expect(all).toContain('Predicted now')
  expect(all).toContain('suggest; at most immediate for R0')
  await pane.unmount()
  await $.ui.press({ plugin: 'selfautomate', key: 'run' })
  expect(asked.ran).toEqual([['selfautomate-library:list-pulls', '']])
  expect(await ui.find({ key: 'run' })).toBeUndefined()
  await ui.unmount()
})

test('not now takes it down until the next guess', async ($, on) => {
  const answers = { snapshot: { ...EMPTY, library: [COMMAND], predicted: [GUESS] } as any }
  const asked = engine(on, answers)
  await turn($, asked)
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' } as any)
  await $.ui.press({ plugin: 'selfautomate', key: 'not-now' })
  expect(await ui.find({ key: 'run' })).toBeUndefined()
  expect(asked.ran).toEqual([])
  await ui.unmount()
  answers.snapshot = { ...answers.snapshot, predicted: [{ ...GUESS, id: 12 }] }
  await turn($, asked, 't2')
  expect(await band($, on)).toContain('/list-pulls')
})

test('a new turn takes the prediction down', async ($, on) => {
  const asked = engine(on, { snapshot: { ...EMPTY, library: [COMMAND], predicted: [GUESS] } })
  await turn($, asked)
  await $.turn.start(begun('t2', { agentId: 'a' }))
  await asked.clock.advance(1)
  expect(await band($, on)).toContain('/list-pulls')
  await $.turn.start(begun('t2'))
  await asked.clock.advance(1)
  expect(await band($, on)).not.toContain('/list-pulls')
})

test('a draft is announced once, also across sessions', async ($, on) => {
  const asked = engine(on, { snapshot: { ...EMPTY, drafts: [DRAFT, { ...DRAFT, cluster: 9, name: 'another' }] }, seen: [7] })
  await start($)
  await turn($, asked)
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' } as any)
  expect(await texts(ui)).toContain('another')
  expect(await texts(ui)).not.toContain('update-changelog')
  await $.ui.press({ plugin: 'selfautomate', key: 'later' })
  expect(await ui.find({ key: 'review' })).toBeUndefined()
  await ui.unmount()
  expect(asked.core.filter(args => args[0] === 'accept')).toEqual([])
})

for (const [name, guess, command, box, filled] of [
  ['puts a command in an empty box', { action: 'prefill' }, {}, '', ['/selfautomate-library:list-pulls']],
  ['leaves room for its parameters', { action: 'prefill' }, { params: ['version'] }, '', ['/selfautomate-library:list-pulls ']],
  ['never touches a box with text in it', { action: 'prefill' }, {}, 'a thought', []],
  ['does not fill for a suggestion', { action: 'suggest' }, {}, '', []],
  ['does not fill for an action it does not know', { action: 'immediate' }, {}, '', []],
] as const) {
  test(`prefill ${name}`, async ($, on) => {
    const asked = engine(on, { box, snapshot: { ...EMPTY, library: [{ ...COMMAND, ...command }], predicted: [{ ...GUESS, ...guess }] } })
    await turn($, asked)
    expect(asked.filled).toEqual(filled)
    expect(asked.ran).toEqual([])
    expect(asked.sent).toEqual([])
  })
}

test('a guess that comes after the next turn began is dropped', async ($, on) => {
  let letGo = () => {}
  const held = new Promise<void>(resolve => { letGo = resolve })
  const asked = engine(on, { held, snapshot: { ...EMPTY, library: [COMMAND], predicted: [{ ...GUESS, action: 'prefill' }] } })
  await $.turn.start(begun('t1'))
  await $.turn.complete(ended())
  const working = asked.clock.advance(1)
  await $.turn.start(begun('t2'))
  letGo()
  await working
  await asked.clock.advance(1)
  expect(asked.core.length).toBe(1)
  expect(asked.filled).toEqual([])
  expect(await band($, on)).not.toContain('/list-pulls')
})

test('each action of a command asks the core for one thing', async ($, on) => {
  const asked = engine(on)
  await open($)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' } as any)
  await $.ui.press({ plugin: 'selfautomate', key: 'fold:command:3' })
  for (const [key, args] of [
    ['level0:command:3', ['level', '3', '0']], ['level2:command:3', ['level', '3', '2']], ['snooze:command:3', ['snooze', '3']],
    ['retire:command:3', ['retire', '3']], ['remove:command:3', ['remove', '3']], ['restore:4', ['restore', '4']], ['drop:4', ['remove', '4']],
  ] as const) {
    asked.core.length = 0
    await $.ui.press({ plugin: 'selfautomate', key })
    expect(asked.core).toEqual([args, ['snapshot', '--repo', '/work/app']])
  }
  expect(await ui.find({ key: 'level3:command:3' })).toBeUndefined()
  await $.ui.press({ plugin: 'selfautomate', key: 'edit:command:3' })
  expect(asked.filled).toEqual(['In the command file /lib/x/SKILL.md, '])
  expect(asked.sent).toEqual([])
  await ui.unmount()
})

test('a snoozed command says until when', async ($, on) => {
  engine(on, { snapshot: { ...EMPTY, at: 1790000000, library: [{ ...COMMAND, snoozed_until: 1790600000 }] } })
  await open($)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' } as any)
  await $.ui.press({ plugin: 'selfautomate', key: 'fold:command:3' })
  expect(await texts(ui)).toContain('until 2026-09-28')
  await ui.unmount()
})

const TIE = { ...EMPTY, library: [COMMAND], tie: { prediction: 11, prompt: 'Which?' } }
const SETTLED = { ...EMPTY, library: [COMMAND], predicted: [{ ...GUESS, layer: 2, reason: "the model's choice of two" }] }
const usage = { input_tokens: 0, output_tokens: 0, cache_creation_input_tokens: 0, cache_read_input_tokens: 0 }

test('a tie goes to the model, and its answer to the core', async ($, on) => {
  const asked = engine(on, { snapshot: TIE, tie: SETTLED, fork: { isAnswered: true, text: '3', usage } })
  await turn($, asked)
  expect(asked.forks).toEqual(['Which?'])
  expect(asked.core.at(-1)).toEqual(['tie', '11', '--repo', '/work/app'])
  expect(asked.stdin.at(-1)).toBe('3')
  expect(await band($, on)).toContain("the model's choice of two")
})

test('no model is asked without a tie, and one that fails changes nothing', async ($, on) => {
  const answers = { snapshot: { ...TIE, tie: null } as any }
  const asked = engine(on, answers)
  await turn($, asked)
  expect(asked.forks).toEqual([])
  answers.snapshot = TIE
  await turn($, asked, 't2')
  expect(asked.forks.length).toBe(1)
  expect(asked.core.filter(args => args[0] === 'tie')).toEqual([])
  expect(await band($, on)).not.toContain('Not now')
})

test("the model's choice never fills the prompt box, whatever the core says", async ($, on) => {
  const settled = { ...SETTLED, predicted: [{ ...SETTLED.predicted[0], action: 'prefill' }] }
  const asked = engine(on, { snapshot: TIE, tie: settled, fork: { isAnswered: true, text: '3', usage } })
  await turn($, asked)
  expect(asked.filled).toEqual([])
  expect(asked.ran).toEqual([])
})

const EARNED = { ...EMPTY, library: [{ ...COMMAND, highest: 4, record: [12, 12], lacks: [] }] }

test('arming asks its own question, and only a clear yes arms', async ($, on) => {
  const answers = { snapshot: EARNED, choose: undefined as string | undefined }
  const asked = engine(on, answers)
  await open($)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' } as any)
  await $.ui.press({ plugin: 'selfautomate', key: 'fold:command:3' })
  expect(await texts(ui)).toContain('12 of 12 predictions right')
  for (const choose of [undefined, 'No', 'yes', 'Yes, but ask me', '']) {
    answers.choose = choose
    await $.ui.press({ plugin: 'selfautomate', key: 'level3:command:3' })
  }
  expect(asked.asks.length).toBe(5)
  expect(asked.core.filter(args => args[0] === 'arm' || args[0] === 'level')).toEqual([])
  answers.choose = 'Yes, let it run by itself'
  await $.ui.press({ plugin: 'selfautomate', key: 'level4:command:3' })
  expect(asked.core.filter(args => args[0] === 'arm')).toEqual([['arm', '3', '4', '--repo', '/work/app']])
  await ui.unmount()
})

test('a command that has not earned it says what it lacks, and offers no button', async ($, on) => {
  engine(on, { snapshot: { ...EMPTY, library: [{ ...COMMAND, highest: 4 }] } })
  await open($)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' } as any)
  await $.ui.press({ plugin: 'selfautomate', key: 'fold:command:3' })
  expect(await texts(ui)).toContain('To run by itself it lacks: 6 more predictions')
  expect(await ui.find({ key: 'level2:command:3' })).toBeDefined()
  expect(await ui.find({ key: 'level3:command:3' })).toBeUndefined()
  await ui.unmount()
})

test('a notice is shown as a toast', async ($, on) => {
  const asked = engine(on, { snapshot: { ...EMPTY, notices: ['x is now R2.'] } })
  await turn($, asked)
  expect(asked.toasts).toEqual(['x is now R2.'])
})

test('the kill switch, from the command and from the panel', async ($, on) => {
  const answers = { auto: 'Auto mode is off. Nothing runs by itself.', snapshot: { ...EARNED, armed: 1, auto: { on: true, here: true } } as any }
  const asked = engine(on, answers)
  expect((await open($, 'auto off')).text).toBe('Auto mode is off. Nothing runs by itself.')
  expect(asked.core[0]).toEqual(['auto', 'off', '--repo', '/work/app'])
  expect((await open($, 'auto')).text).toContain('Auto mode')
  expect(asked.core.filter(args => args[0] === 'auto')[1]).toEqual(['auto', 'status', '--repo', '/work/app'])
  expect((await open($, 'auto offf')).text).toContain('Usage')
  await open($)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' } as any)
  expect(await texts(ui)).toContain('on, and allowed here')
  await $.ui.press({ plugin: 'selfautomate', key: 'auto-off' })
  expect(asked.core.filter(args => args[0] === 'auto').at(-1)).toEqual(['auto', 'off', '--repo', '/work/app'])
  await ui.unmount()
})

test('the status line says when armed commands are switched off', async ($, on) => {
  const asked = engine(on, { snapshot: { ...EARNED, armed: 2 } })
  await turn($, asked)
  expect(asked.status.at(-1)).toBe('sa: 0 drafts · 2 armed (auto off)')
})
