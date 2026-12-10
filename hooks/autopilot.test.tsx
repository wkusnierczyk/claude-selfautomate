// What runs by itself, and everything that stops it.
import { expect, test } from 'claude-code/testing'

import { COMMAND, EMPTY, engine } from './testkit'

const GUESS = { id: 11, command: 3, p: 0.93, reason: 'after git commit', layer: 1, action: 'immediate' }
const ARMED = { ...COMMAND, level: 4, highest: 4, record: [12, 12], lacks: [], armed: true }
const guess = (action: string, more = {}) => ({ ...EMPTY, armed: 1, auto: { on: true, here: true }, library: [ARMED], predicted: [{ ...GUESS, action, ...more }] })
const OK = { ok: true, result: { name: 'list-pulls', invocation: '/selfautomate-library:list-pulls' } }
const RAN = [['selfautomate-library:list-pulls', '']]
const BAND = { plugin: 'selfautomate', component: 'AbovePrompt', props: { hasSurvey: false, bodyColumns: 120, view: {} }, surface: 'terminal' } as any

const person = (text = 'commit this', more = {}) => ({ text, wait: false, origin: { kind: 'composer' }, ...more }) as any
const texts = async (ui: any) => (await ui.findAll({})).map((x: any) => x.text).join('\n')
const of = (asked: any, verb: string) => asked.core.filter((args: string[]) => args[0] === verb)

async function bandText($: any) {
  const ui = await $.ui.mount(BAND)
  const all = await texts(ui)
  await ui.unmount()

  return all
}

/** One whole turn: who asked for it, in which permission mode, and how it ended. */
async function turn($: any, asked: any, { id = 't1', by = person(), mode = 'default' as string | null, isAborted = false, text = undefined }: any = {}) {
  if (by !== null) {
    await $.prompt.submit(by)
  }

  await $.turn.start({ turnId: id, text: text ?? by?.text ?? '' })
  await $.classic.Stop({ stop_hook_active: false, ...(mode === null ? {} : { permission_mode: mode }) })
  await $.turn.complete({ answer: '', durationMs: 1, isAborted, turnId: id, reason: isAborted ? 'aborted' : 'answered' })
  await asked.clock.advance(1)
}

const type = ($: any, inputText = 'x') => $.prompt.edit({ origin: { kind: 'composer' }, text: '', cursor: 0, start: 0, end: 0, inputText })

test('an immediate run asks the core once more, then runs and says so', async ($, on) => {
  const asked = engine(on, { snapshot: guess('immediate'), confirm: OK })
  await turn($, asked)
  expect(of(asked, 'turn')[0].slice(-4)).toEqual(['--mode', 'default', '--by', 'person'])
  expect(of(asked, 'confirm')).toEqual([['confirm', '11', '--repo', '/work/app', '--cwd', '/work/app/src', '--mode', 'default', '--by', 'person']])
  expect(asked.ran).toEqual(RAN)
  expect(asked.toasts[0]).toContain('Running /list-pulls by itself: 0.93, after git commit')
})

for (const [name, confirm] of [
  ['refuses', { ok: false, error: 'list-pulls may not run by itself now.' }], ['fails', ''], ['answers nonsense', { ok: true }],
  ['names no command', { ok: true, result: { name: 'x', invocation: 'rm -rf /' } }], ['adds arguments', { ok: true, result: { name: 'x', invocation: '/x --force' } }],
  ['is not quite sure', { ok: 'yes', result: OK.result }],
] as const) {
  test(`nothing runs when the core ${name}`, async ($, on) => {
    const asked = engine(on, { snapshot: guess('immediate'), confirm })
    await turn($, asked)
    expect(of(asked, 'confirm').length).toBe(1)
    expect(asked.ran).toEqual([])
    expect(asked.toasts.length).toBe(1)
  })
}

test('a countdown counts, can be read in the band, and runs at its end', async ($, on) => {
  const asked = engine(on, { snapshot: guess('countdown'), confirm: OK })
  await turn($, asked)
  expect(await bandText($)).toContain('Running /list-pulls in 8 s')
  await asked.clock.advance(3000)
  expect(await bandText($)).toContain('in 5 s')
  await asked.clock.advance(4990)
  expect(asked.ran).toEqual([])
  expect(of(asked, 'confirm')).toEqual([])
  await asked.clock.advance(20)
  expect(asked.ran).toEqual(RAN)
  expect(await bandText($)).not.toContain('Running')
})

test('its length is a setting, held within bounds', { options: { countdown_seconds: 3 } } as any, async ($: any, on: any) => {
  const asked = engine(on, { snapshot: guess('countdown'), confirm: OK })
  await turn($, asked)
  await asked.clock.advance(2900)
  expect(asked.ran).toEqual([])
  await asked.clock.advance(200)
  expect(asked.ran).toEqual(RAN)
})

const CANCELS: [string, ($: any, asked: any) => Promise<unknown>][] = [
  ['a key', $ => type($)],
  ['moving the cursor', $ => type($, '')],
  ['a draft recalled from history', $ => $.prompt.change({ text: 'old one', cursor: 7, origin: { kind: 'history' } })],
  ['a new prompt', $ => $.prompt.submit(person('something else'))],
  ['the button', async $ => {
    const ui = await $.ui.mount(BAND)
    await $.ui.press({ plugin: 'selfautomate', key: 'cancel' })
    await ui.unmount()
  }],
]

for (const [name, act] of CANCELS) {
  test(`${name} cancels the countdown and turns the command down, once`, async ($, on) => {
    const asked = engine(on, { snapshot: guess('countdown'), confirm: OK })
    await turn($, asked)
    await asked.clock.advance(2000)
    await act($, asked)
    await asked.clock.advance(1)
    await type($)
    await asked.clock.advance(20_000)
    expect(asked.ran).toEqual([])
    expect(of(asked, 'confirm')).toEqual([])
    expect(of(asked, 'reject')).toEqual([['reject', '11', 'cancelled']])
    expect(of(asked, 'snapshot').at(-1)).toContain('--notices')
    expect(await bandText($)).not.toContain('Running')
  })
}

test('a turn the person did not start ends the countdown without blame', async ($, on) => {
  const asked = engine(on, { snapshot: guess('countdown'), confirm: OK })
  await turn($, asked)
  await $.prompt.submit({ text: 'done', wait: false, origin: { kind: 'task-notification' } } as any)
  await $.turn.start({ turnId: 't2', text: '' })
  await asked.clock.advance(20_000)
  expect(asked.ran).toEqual([])
  expect(of(asked, 'reject')).toEqual([])
})

test('run now cuts the countdown short, and asks the core all the same', async ($, on) => {
  const asked = engine(on, { snapshot: guess('countdown'), confirm: OK })
  await turn($, asked)
  const ui = await $.ui.mount(BAND)
  await $.ui.press({ plugin: 'selfautomate', key: 'run-now' })
  await ui.unmount()
  expect(of(asked, 'confirm').length).toBe(1)
  expect(asked.ran).toEqual(RAN)
  await asked.clock.advance(20_000)
  expect(asked.ran).toEqual(RAN)
})

test('a run never starts another', async ($, on) => {
  const asked = engine(on, { snapshot: guess('immediate'), confirm: OK })
  await turn($, asked)
  await turn($, asked, { id: 't2', by: { text: '/x', wait: false, origin: { kind: 'plugin', name: 'selfautomate' } } })
  expect(asked.ran).toEqual(RAN)
  expect(of(asked, 'turn').at(-1).slice(-1)).toEqual(['auto'])
  await turn($, asked, { id: 't3', by: null })
  expect(of(asked, 'turn').at(-1).slice(-1)).toEqual(['other'])
  expect(asked.ran).toEqual(RAN)
  await turn($, asked, { id: 't4' })
  expect(of(asked, 'turn').at(-1).slice(-1)).toEqual(['person'])
})

test('only a prompt of the person at an idle prompt counts as theirs', async ($, on) => {
  const asked = engine(on, { snapshot: EMPTY })
  let n = 0
  for (const [by, expected] of [
    [person(), 'person'], [person('x', { origin: { kind: 'bridge' } }), 'person'], [person('x', { turnId: 't' }), 'other'], [null, 'other'],
    ...['sdk', 'task-notification', 'scheduled-trigger', 'peer', 'channel', 'coordinator', 'auto-continuation', 'unclassified', 'something-new'].map(kind => [person('x', { origin: { kind } }), 'other']),
  ] as const) {
    await turn($, asked, { id: `t${++n}`, by })
    expect(of(asked, 'turn').at(-1).slice(-1)).toEqual([expected])
  }
})

test('a command the person typed is theirs, by its own record and no other', async ($, on) => {
  const asked = engine(on, { snapshot: EMPTY })
  const typed = person('/lib:list a', { command: { name: 'lib:list', args: 'a' } })
  const record = (name: string) => `<command-message>${name}</command-message>\n<command-name>/${name}</command-name>\n<command-args>a</command-args>`
  let n = 0
  for (const [text, expected] of [[record('lib:list'), 'person'], [record('lib:other'), 'other'], ['/lib:list a', 'other'], ['', 'other']] as const) {
    await turn($, asked, { id: `t${++n}`, by: typed, text })
    expect(of(asked, 'turn').at(-1).slice(-1)).toEqual([expected])
  }
})

test('the permission mode is passed on as it was last seen, and as unknown when it was not', async ($, on) => {
  const asked = engine(on, { snapshot: EMPTY })
  let n = 0
  for (const [mode, expected] of [['bypassPermissions', 'bypassPermissions'], ['auto', 'auto'], [null, '']] as const) {
    await turn($, asked, { id: `t${++n}`, mode })
    expect(of(asked, 'turn').at(-1).slice(-4, -2)).toEqual(['--mode', expected])
  }
})

for (const action of ['immediate', 'countdown']) {
  test(`text in the prompt box holds back: ${action}`, async ($, on) => {
    const asked = engine(on, { snapshot: guess(action), confirm: OK, box: 'half a thought' })
    await turn($, asked)
    await asked.clock.advance(20_000)
    expect(asked.ran).toEqual([])
    expect(of(asked, 'confirm')).toEqual([])
  })
}

test('a box that fills while the core is asked holds it back too', async ($, on) => {
  const answers: any = { snapshot: guess('immediate'), confirm: OK, box: '' }
  answers.during = (verb: string) => { if (verb === 'confirm') answers.box = 'wait' }
  const asked = engine(on, answers)
  await turn($, asked)
  expect(of(asked, 'confirm').length).toBe(1)
  expect(asked.ran).toEqual([])
  expect(of(asked, 'reject')).toEqual([['reject', '11', 'cancelled']])
})

test('a key pressed and taken back while the core is asked is a no all the same', async ($, on) => {
  const during = async (verb: string) => {
    if (verb === 'confirm') {
      await type($)
    }
  }
  const asked = engine(on, { snapshot: guess('immediate'), confirm: OK, during })
  await turn($, asked)
  expect(of(asked, 'confirm').length).toBe(1)
  expect(of(asked, 'reject')).toEqual([['reject', '11', 'cancelled']])
  expect(asked.ran).toEqual([])
})

for (const [name, verdict, ran] of [['would ask', 'ask', 1], ['would refuse', 'deny', 1], ['would allow anything', 'allow', 0], ['gives no verdict', undefined, 1]] as const) {
  test(`where the engine ${name}, ${ran === 1 ? 'a run is guarded' : 'nothing runs, whatever the mode is called'}`, async ($, on) => {
    const asked = engine(on, { snapshot: guess('immediate'), confirm: OK, verdict })
    await turn($, asked)
    expect(asked.ran.length).toBe(ran)
    expect(of(asked, 'turn')[0]).toContain(ran === 1 ? 'default' : 'bypassPermissions')
  })
}

test('text that comes into the box during the last verdict holds the run back', async ($, on) => {
  const answers: any = { snapshot: guess('immediate'), confirm: OK }
  const asked = engine(on, answers)
  let verdicts = 0
  answers.onVerdict = () => {
    verdicts += 1

    if (asked.core.some((args: string[]) => args[0] === 'confirm')) {
      answers.box = 'wait'
    }
  }
  await turn($, asked)
  expect(verdicts).toBeGreaterThan(1)
  expect(asked.ran).toEqual([])
  expect(of(asked, 'reject')).toEqual([['reject', '11', 'cancelled']])
})

test('permissions bypassed during the countdown stop the run at its end', async ($, on) => {
  const answers: any = { snapshot: guess('countdown'), confirm: OK }
  const asked = engine(on, answers)
  await turn($, asked)
  await asked.clock.advance(4000)
  answers.verdict = 'allow'
  await asked.clock.advance(10_000)
  expect(of(asked, 'confirm')[0]).toContain('bypassPermissions')
  expect(asked.ran).toEqual([])
})

test("a turn of somebody else's is not taken for the person's after a prompt that started none", async ($, on) => {
  const answers: any = { snapshot: EMPTY }
  const asked = engine(on, answers)
  let n = 0
  for (const start of [
    async () => { await $.prompt.submit({ text: 'done', wait: false, origin: { kind: 'task-notification' } } as any) },
    async () => { await $.prompt.submit({ text: 'hello', wait: false, origin: { kind: 'peer' } } as any) },
    async () => {},
  ]) {
    await $.prompt.submit(person('a prompt that starts no turn'))
    await start()
    await turn($, asked, { id: `t${++n}`, by: null, text: 'done' })
    expect(of(asked, 'turn').at(-1).slice(-1)).toEqual(['other'])
  }
  answers.drops = true
  await $.prompt.submit(person('refused by a hook'))
  await turn($, asked, { id: 't9', by: null, text: 'refused by a hook' })
  expect(of(asked, 'turn').at(-1).slice(-1)).toEqual(['other'])
})

test("the model's choice never runs, whatever the core says", async ($, on) => {
  const asked = engine(on, { snapshot: guess('immediate', { layer: 2 }), confirm: OK })
  await turn($, asked)
  expect(of(asked, 'confirm')).toEqual([])
  expect(asked.ran).toEqual([])
})

test('interrupting a run turns the command down; interrupting anything else does not', async ($, on) => {
  const answers: any = { snapshot: guess('immediate'), confirm: OK }
  const asked = engine(on, answers)
  await turn($, asked)
  answers.snapshot = EMPTY
  await turn($, asked, { id: 't2', by: null, isAborted: true })
  expect(of(asked, 'reject')).toEqual([['reject', '11', 'interrupted']])
  await turn($, asked, { id: 't3', isAborted: true })
  expect(of(asked, 'reject').length).toBe(1)
})

test('a run that is interrupted is turned down, even when its call fails before the turn ends', async ($, on) => {
  const answers: any = { snapshot: guess('immediate'), confirm: OK }
  const asked = engine(on, answers)
  answers.running = async () => {
    answers.snapshot = EMPTY
    await $.turn.start({ turnId: 't2', text: '<command-name>/selfautomate-library:list-pulls</command-name>' })
    throw new Error('interrupted')
  }
  await turn($, asked)
  expect(asked.toasts.join()).not.toContain('not loaded')
  await $.turn.complete({ answer: '', durationMs: 1, isAborted: true, turnId: 't2', reason: 'aborted' })
  await asked.clock.advance(1)
  expect(of(asked, 'reject')).toEqual([['reject', '11', 'interrupted']])
})

test('a run whose turn never came is forgotten with the next prompt of the person', async ($, on) => {
  const answers: any = { snapshot: guess('immediate'), confirm: OK }
  const asked = engine(on, answers)
  await turn($, asked)
  answers.snapshot = EMPTY
  await turn($, asked, { id: 't2', isAborted: true })
  expect(of(asked, 'reject')).toEqual([])
})

test('a command that is not loaded runs nothing and blames nobody', async ($, on) => {
  const asked = engine(on, { snapshot: guess('immediate'), confirm: OK, notLoaded: true })
  await turn($, asked)
  expect(asked.toasts.at(-1)).toContain('is not loaded, so nothing ran')
  expect(of(asked, 'reject')).toEqual([])
})
