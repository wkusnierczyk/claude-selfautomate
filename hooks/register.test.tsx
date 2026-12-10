import { expect, test } from 'claude-code/testing'

import { COMMAND, DRAFT, EMPTY, FULL, PANE, engine } from './testkit'

const start = ($: any) => $.session.start({ cwd: '/work/app', surface: 'terminal', isInteractive: true })
const open = ($: any, args = '') =>
  $.command.run({ command: 'selfautomate', args, origin: { kind: 'composer' }, presentation: { isFullscreen: true, columns: 160 } })
const texts = async (ui: any) => (await ui.findAll({})).map((x: any) => x.text).join('\n')

test('a turn is captured, and the status line says what is there', async ($, on) => {
  const asked = engine(on)
  await start($)
  await turn($, asked)
  expect(asked.core).toContainEqual(['turn', '--transcript', '/t/s.jsonl', '--repo', '/work/app', '--mode', '', '--by', 'other'])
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
  test(`a ${name} snapshot says that the core is not working, and does not pass for an empty library`, async ($, on) => {
    const asked = engine(on, { snapshot, stderr: snapshot === '' ? 'Traceback\nselfautomate snapshot failed: the store cannot be read' : '' })
    await open($)
    const ui = await $.ui.mount({ ...PANE, surface: 'terminal' } as any)
    const all = await texts(ui)
    expect(all).toContain(snapshot === '' ? 'Selfautomate is not working: selfautomate snapshot failed: the store cannot be read' : 'Selfautomate is not working: its core answered in a form')
    expect(all).not.toContain('Nothing repeated often enough yet.')
    expect(asked.status.at(-1)).toBe('sa: not working')
    await ui.unmount()
  })
}

test('a core that works again takes the trouble down', async ($, on) => {
  const answers: Record<string, any> = { snapshot: '', stderr: 'selfautomate snapshot failed: the store is in use by another session. Try again.' }
  const asked = engine(on, answers)
  await open($)
  answers.snapshot = EMPTY
  await open($)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' } as any)
  const all = await texts(ui)
  expect(all).toContain('Nothing repeated often enough yet.')
  expect(all).not.toContain('not working')
  expect(asked.status.at(-1)).toBe(undefined)
  await ui.unmount()
})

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

test('the text the engine puts back into the box is taken out once the command runs', async ($, on) => {
  const answers = { match: MATCH, choose: 'Run the command', box: '' }
  const asked = engine(on, answers)
  await open($)
  answers.box = 'list my open pulls'
  await submit($, asked.clock, typed('list my open pulls '))
  expect(asked.ran.length).toBe(1)
  expect(asked.filled).toEqual([''])
  answers.box = 'something new'
  await submit($, asked.clock, typed('list my open pulls'))
  expect(asked.ran.length).toBe(2)
  expect(asked.filled).toEqual([''])
})

test('an offered command that is interrupted gives nothing back', async ($, on) => {
  const answers: any = { match: MATCH, choose: 'Run the command' }
  const asked = engine(on, answers)
  await open($)
  answers.running = async () => {
    await $.turn.start({ turnId: 't2', text: '' } as any)
    throw new Error('interrupted')
  }
  await submit($, asked.clock, typed('list my open pulls'))
  expect(asked.filled).toEqual([])
  expect(asked.toasts).toEqual([])
})

test('a command run from the panel and interrupted is not called unloaded', async ($, on) => {
  const answers: any = {}
  const asked = engine(on, answers)
  await open($)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' } as any)
  await $.ui.press({ plugin: 'selfautomate', key: 'fold:command:3' })
  answers.running = async () => {
    await $.turn.start({ turnId: 't2', text: '' } as any)
    throw new Error('interrupted')
  }
  await $.ui.press({ plugin: 'selfautomate', key: 'run:command:3' })
  expect(asked.toasts).toEqual([])
  answers.running = () => { throw new Error('unknown command') }
  await $.ui.press({ plugin: 'selfautomate', key: 'run:command:3' })
  expect(asked.toasts[0]).toContain('is not loaded')
  await ui.unmount()
})

test('text already back in the box is not added twice', async ($, on) => {
  const asked = engine(on, { match: MATCH, choose: 'Run the command', notLoaded: true, box: 'list my open pulls' })
  await open($)
  await submit($, asked.clock, typed('list my open pulls'))
  expect(asked.filled).toEqual([])
})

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
  ['puts a command in an empty box', { action: 'prefill' }, {}, '', ['/selfautomate-library:list-pulls ']],
  ['never touches a box with text in it', { action: 'prefill' }, {}, 'a thought', []],
  ['does not fill for a suggestion', { action: 'suggest' }, {}, '', []],
  ['does not fill for an action it does not know', { action: 'launch' }, {}, '', []],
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

test('a worded draft can be tried out, and its result is shown', async ($, on) => {
  const failed = { ok: false, missing: ['git log'], extra: ['Write'], worse: ['git push'], with: 'x' }
  const answers: any = { snapshot: { ...EMPTY, drafts: [{ ...DRAFT, source: 'model' }] }, verify: { ok: true, result: failed } }
  const asked = engine(on, answers)
  await open($)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' } as any)
  await $.ui.press({ plugin: 'selfautomate', key: 'fold:draft:7' })
  await $.ui.press({ plugin: 'selfautomate', key: 'verify:draft:7' })
  expect(asked.core).toContainEqual(['verify', '7'])
  const all = await texts(ui)
  for (const part of ['cannot be accepted as it is', 'Not done: git log.', 'Done besides: Write.', 'Worse than its class allows: git push.']) {
    expect(all).toContain(part)
  }
  answers.snapshot = { ...EMPTY, drafts: [{ ...DRAFT, source: 'model', risk: 'R2' }] }
  await open($)
  expect(await ui.find({ key: 'verify:draft:7' })).toBeUndefined()
  await ui.unmount()
})

test('upkeep proposes, and each proposal is one action of the person', async ($, on) => {
  const asked = engine(on, {
    snapshot: {
      ...EMPTY, drafts: [DRAFT], library: [{ ...COMMAND, advice: 'unused for 40 days' }, { ...COMMAND, id: 5, name: 'second', path: '/lib/y/SKILL.md' }],
      overlaps: [{ a: ['draft', 7], b: ['command', 3], likeness: 0.91 }, { a: ['command', 3], b: ['command', 5], likeness: 0.85 }],
      rules: [{ cluster: 12, text: 'always use uv', runs: 4, sessions: 3 }], macros: [{ first: 'list-pulls', second: 'second', times: 5, share: 0.83 }],
    },
  })
  const copied: string[] = []
  on('ui.copy', (_: any, e: any) => { copied.push(e.text); return { value: { isCopied: true } } })
  await open($)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' } as any)
  expect(await texts(ui)).toContain('draft update-changelog and list-pulls')
  for (const [key, args] of [
    ['merge:draft:7:command:3', ['merge', 'draft:7', 'command:3']], ['merge:command:5:command:3', ['merge', 'command:5', 'command:3']], ['no-rule:12', ['dismiss', '12']],
  ] as const) {
    asked.core.length = 0
    await $.ui.press({ plugin: 'selfautomate', key })
    expect(asked.core[0]).toEqual(args)
  }
  await $.ui.press({ plugin: 'selfautomate', key: 'copy:12' })
  expect(copied).toEqual(['- always use uv'])
  await $.ui.press({ plugin: 'selfautomate', key: 'macro:list-pulls:second' })
  expect(asked.filled).toEqual(['Write one skill that does what /lib/x/SKILL.md says and then what /lib/y/SKILL.md says. '])
  await $.ui.press({ plugin: 'selfautomate', key: 'fold:command:3' })
  expect(await texts(ui)).toContain('Retire it? It is unused for 40 days.')
  await ui.unmount()
})
