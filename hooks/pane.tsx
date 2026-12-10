import type { EngineInterface, PluginOptions } from 'claude-code'

import type { Command, Draft, Side, Snapshot, Verified } from '../types'
import { act, busy, core, fold, refresh, repository, runCommand, view } from './core'

export const PANE = 'selfautomate'

const RISKS = { R0: 'reads only', R1: 'writes in the work tree', R2: 'reaches outside the work tree' }
const LEVELS = ['off', 'suggest', 'prefill', 'countdown', 'immediate']

export async function drawPane($: EngineInterface, e: any, options: PluginOptions) {
  const { Box, Button, Text } = $.ui.resolve(e) as any
  const { snapshot: s, unfolded: open, note: said, isBusy, trouble } = await view($)
  const now = s?.at ?? 0

  const field = (name: string, value: string) =>
    value === '' ? null : (
      <Text>
        <Text dimColor>{name}: </Text>
        {value}
      </Text>
    )

  const details = (row: Draft | Command) => [
    field('Why', `${row.why.runs} runs in ${row.why.sessions} sessions on ${row.why.days} days, last ${day(row.why.last_seen)}`),
    ...row.why.samples.map(sample => <Text dimColor>  “{sample}”</Text>),
    field('Does', row.summary),
    field('Parameters', row.params.join(', ')),
    field('Uses', row.tools.slice(0, 12).join(', ')),
    field('Writes', row.files.slice(0, 6).join(', ')),
    field('Without asking', row.rules.join(', ')),
    field('Seen once, not granted', row.once.slice(0, 6).join(', ')),
    field('Risk', `${row.risk}, ${RISKS[row.risk]}${row.risk_by === '' ? '' : `, because of ${row.risk_by}`}`),
  ]

  const draft = (d: Draft) => {
    const key = `draft:${d.cluster}`
    const id = String(d.cluster)

    return (
      <Box flexDirection="column" key={key}>
        <Button key={`fold:${key}`} plain onPress={() => fold($, key)}>
          {open === key ? '▾ ' : '▸ '}
          {d.name} <Text dimColor>{d.risk} · {d.why.runs} runs</Text>
        </Button>
        {open === key && (
          <Box flexDirection="column" paddingLeft={2}>
            {details(d)}
            <Text dimColor>{d.source === 'model' ? 'Worded by the model. The file:' : 'From your prompts alone. The file:'}</Text>
            <Text>{d.text}</Text>
            {d.verified && field('Trial run', tried(d.verified))}
            {!isBusy && (
              <Box columnGap={1} flexWrap="wrap">
                <Button
                  key={`accept:${key}`}
                  label="Accept"
                  variant="primary"
                  onPress={() => act($, options, ['accept', id], accepted)}
                />
                <Button
                  key={`project:${key}`}
                  label="Accept for this repository"
                  onPress={async () => {
                    await act($, options, ['accept', id, '--scope', 'project', '--repo', await repository($)], accepted)
                  }}
                />
                <Button
                  key={`word:${key}`}
                  label="Let the model word it"
                  onPress={() =>
                    act(
                      $,
                      options,
                      ['draft', id],
                      r => (r.model_failed ? 'The model gave no usable answer; this is the draft without it.' : `${r.draft.name} is worded. Read it before you accept it.`),
                      180_000,
                    )
                  }
                />
                {d.source === 'model' && d.risk !== 'R2' && (
                  <Button
                    key={`verify:${key}`}
                    label="Try it out"
                    onPress={() => act($, options, ['verify', id], r => `Trial run: ${tried(r)}`, 600_000)}
                  />
                )}
                <Button
                  key={`dismiss:${key}`}
                  label="Dismiss"
                  onPress={() => act($, options, ['dismiss', id], () => `${d.name} will not be offered again.`)}
                />
              </Box>
            )}
          </Box>
        )}
      </Box>
    )
  }

  const command = (c: Command) => {
    const key = `command:${c.id}`
    const id = String(c.id)

    return (
      <Box flexDirection="column" key={key}>
        <Button key={`fold:${key}`} plain onPress={() => fold($, key)}>
          {open === key ? '▾ ' : '▸ '}
          {c.name} <Text dimColor>{c.scope} · v{c.version} · {c.risk} · {LEVELS[c.level]}{c.advice === '' ? '' : ' · retire?'}</Text>
        </Button>
        {open === key && (
          <Box flexDirection="column" paddingLeft={2}>
            {details(c)}
            {c.advice !== '' && <Text color="warning">Retire it? It is {c.advice}.</Text>}
            {field('Auto mode', `${LEVELS[c.level]}; at most ${LEVELS[c.cap]} for ${c.risk}`)}
            {field('Track record here', c.record[0] === 0 ? 'none yet' : `${c.record[1]} of ${c.record[0]} predictions right`)}
            {c.cap > 2 && c.lacks.length > 0 && field('To run by itself it lacks', c.lacks.join('; '))}
            {c.snoozed_until > now && field('Snoozed', `until ${day(c.snoozed_until)}`)}
            {field('File', c.path)}
            {!isBusy && (
              <Box columnGap={1} flexWrap="wrap">
                <Button key={`run:${key}`} label="Run" variant="primary" onPress={() => run($, c)} />
                <Button key={`edit:${key}`} label="Edit" onPress={() => edit($, c)} />
                <Button
                  key={`snooze:${key}`}
                  label="Snooze a week"
                  onPress={() => act($, options, ['snooze', id], () => `${c.name} will not be offered for a week. It still runs by name.`)}
                />
                <Button
                  key={`retire:${key}`}
                  label="Retire"
                  onPress={() => act($, options, ['retire', id], () => `${c.name} is retired. Restore it from below.`)}
                />
                <Button
                  key={`remove:${key}`}
                  label="Remove"
                  onPress={() => act($, options, ['remove', id], () => removed(c))}
                />
              </Box>
            )}
            {!isBusy && (
              <Box columnGap={1} flexWrap="wrap">
                <Text dimColor>When predicted:</Text>
                {LEVELS.slice(0, c.highest + 1).map((name, level) =>
                  level > 2 && c.lacks.length > 0 ? null : (
                    <Button
                      key={`level${level}:${key}`}
                      label={name}
                      variant={level === c.level ? 'primary' : 'secondary'}
                      onPress={() =>
                        level > 2 ? arm($, options, c, level) : act($, options, ['level', id, String(level)], () => `${c.name}: ${name}.`)
                      }
                    />
                  ),
                )}
              </Box>
            )}
          </Box>
        )}
      </Box>
    )
  }

  const retired = (c: Command) => (
    <Box key={`retired:${c.id}`} columnGap={1} flexWrap="wrap">
      <Text dimColor>{c.name}</Text>
      {!isBusy && (
        <Button
          key={`restore:${c.id}`}
          label="Restore"
          onPress={() => act($, options, ['restore', String(c.id)], () => `${c.name} is back. Run /reload-plugins to load it.`)}
        />
      )}
      {!isBusy && <Button key={`drop:${c.id}`} label="Remove" onPress={() => act($, options, ['remove', String(c.id)], () => removed(c))} />}
    </Box>
  )

  const label = ([kind, id]: Side) =>
    kind === 'draft' ? `draft ${s?.drafts.find(d => d.cluster === id)?.name ?? id}` : (s?.library.find(c => c.id === id)?.name ?? `command ${id}`)

  const pair = ({ a, b, likeness }: Snapshot['overlaps'][number]) => {
    // A draft goes into the other one. Of two commands the second goes into the first.
    const [source, target] = a[0] === 'draft' ? [a, b] : [b, a]
    const key = `${source.join(':')}:${target.join(':')}`

    return (
      <Box key={`pair:${key}`} columnGap={1} flexWrap="wrap">
        <Text>
          {label(source)} and {label(target)} <Text dimColor>are worded {Math.round(likeness * 100)} % alike</Text>
        </Text>
        {!isBusy && (
          <Button
            key={`merge:${key}`}
            label={`Merge into ${label(target)}`}
            onPress={() => act($, options, ['merge', source.join(':'), target.join(':')], () => `Merged into ${label(target)}. It starts at the lower level, with the higher risk.`)}
          />
        )}
      </Box>
    )
  }

  const rule = (r: Snapshot['rules'][number]) => (
    <Box key={`rule:${r.cluster}`} columnGap={1} flexWrap="wrap">
      <Text>
        “{r.text}” <Text dimColor>{r.runs} times in {r.sessions} sessions</Text>
      </Text>
      {!isBusy && <Button key={`copy:${r.cluster}`} label="Copy for CLAUDE.md" onPress={() => copy($, e, `- ${r.text}`)} />}
      {!isBusy && (
        <Button key={`no-rule:${r.cluster}`} label="Dismiss" onPress={() => act($, options, ['dismiss', String(r.cluster)], () => 'It will not be proposed again.')} />
      )}
    </Box>
  )

  const macro = (m: Snapshot['macros'][number]) => (
    <Box key={`macro:${m.first}:${m.second}`} columnGap={1} flexWrap="wrap">
      <Text>
        {m.second} follows {m.first} <Text dimColor>{Math.round(m.share * 100)} % of the time, {m.times} times</Text>
      </Text>
      {!isBusy && <Button key={`macro:${m.first}:${m.second}`} label="Ask for one command" onPress={() => combine($, s, m)} />}
    </Box>
  )

  const group = (title: string, rows: unknown[]) =>
    rows.length === 0 ? null : (
      <Box flexDirection="column" marginTop={1}>
        <Text bold>{title}</Text>
        {rows}
      </Box>
    )

  const isEmpty = s === null || s.library.length + s.drafts.length + s.retired.length === 0

  return (
    <Box flexDirection="column">
      {isBusy && <Text dimColor>Working…</Text>}
      {said !== '' && <Text color="warning">{said}</Text>}
      {s !== null && s.library.some(c => c.scope === 'user') && !s.registered && !isBusy && (
        <Box flexDirection="column">
          <Text>Your library is not installed in Claude Code yet, so its commands cannot run.</Text>
          <Button
            key="register"
            label="Install the library"
            variant="primary"
            onPress={() => act($, options, ['register'], () => 'Installed. Run /reload-plugins to load it.', 180_000)}
          />
        </Box>
      )}
      {trouble !== '' && <Text color="error">Selfautomate is not working: {trouble}</Text>}
      {isEmpty && trouble === '' && <Text dimColor>Nothing repeated often enough yet.</Text>}
      {isEmpty && trouble === '' && !isBusy && (
        <Button
          key="backfill"
          label="Read my past sessions"
          onPress={() => backfill($, options)}
        />
      )}
      {s !== null && s.library.some(c => c.cap > 2) && (
        <Box columnGap={1} flexWrap="wrap">
          <Text>
            Auto mode: {!s.auto?.on ? 'off everywhere' : s.auto.here ? 'on, and allowed here' : 'on, but not allowed here'}
          </Text>
          {s.auto?.on && !isBusy && <Button key="auto-off" label="Turn off everywhere" variant="primary" onPress={() => auto($, options, 'off')} />}
          {!(s.auto?.on && s.auto.here) && !isBusy && <Button key="auto-on" label="Allow here" onPress={() => auto($, options, 'on')} />}
          {s.auto?.on && s.auto.here && !isBusy && <Button key="auto-forbid" label="Forbid here" onPress={() => auto($, options, 'forbid')} />}
        </Box>
      )}
      {group('Predicted now', (s?.predicted ?? []).map(p => (
        <Text>
          {s?.library.find(c => c.id === p.command)?.name ?? ''} <Text dimColor>{p.p.toFixed(2)} · {p.reason}</Text>
        </Text>
      )))}
      {group('Library', (s?.library ?? []).map(command))}
      {group('Drafts', (s?.drafts ?? []).map(draft))}
      {group('One intent?', (s?.overlaps ?? []).map(pair))}
      {group('Better as a rule', (s?.rules ?? []).map(rule))}
      {group('Often together', (s?.macros ?? []).map(macro))}
      {group('Retired', (s?.retired ?? []).map(retired))}
    </Box>
  )
}

function accepted(c: Command & { ignored_by_git?: boolean }): string {
  if (c.scope === 'project') {
    return c.ignored_by_git
      ? `/${c.name} is written to ${c.path}. Git ignores that folder here: use git add -f to commit it.`
      : `/${c.name} is written to ${c.path}. Review and commit it like any other change.`
  }

  return `${c.name} is in your library. Run /reload-plugins to load it.`
}

/** Runs a command, or, when it takes parameters, puts it in the prompt box for the person to complete. */
export async function run($: EngineInterface, c: Command): Promise<void> {
  if (c.params.length > 0) {
    const box = await $.prompt.read()
    const filled = box.text === '' && (await $.prompt.fill({ text: `${c.invocation} `, mode: 'append' })).isFilled

    if (!filled) {
      $.ui.toast(`Type ${c.invocation} with: ${c.params.join(', ')}`)
    }

    return
  }

  if (!(await runCommand($, c.invocation.slice(1)))) {
    $.ui.toast(`${c.invocation} is not loaded. Run /reload-plugins first.`)
  }
}

export async function backfill($: EngineInterface, options: PluginOptions): Promise<string> {
  const said = await busy($, async () => {
    const { out, error } = await core($, options, ['backfill'], 600_000)

    return out.trim() || error
  })
  await refresh($, options)

  return said
}

async function auto($: EngineInterface, options: PluginOptions, word: string): Promise<void> {
  await busy($, async () => {
    const { out, error } = await core($, options, ['auto', word, '--repo', await repository($)])

    return out.trim() || error
  })
  await refresh($, options)
}

const YES = 'Yes, let it run by itself'

/** The opt-in to auto mode: a question of its own for each command, and only a clear yes counts. */
async function arm($: EngineInterface, options: PluginOptions, c: Command, level: number): Promise<void> {
  const how = level === 3 ? 'after a countdown that any key cancels' : 'at once, with a note of what ran'
  let answer = ''

  try {
    answer = await $.ui.ask(`When ${c.name} is predicted, run it without you, ${how}?`, {
      header: 'Auto mode',
      options: ['No', YES],
    })
  } catch {
    // Dismissed: no.
  }

  if (answer === YES) {
    const repo = await repository($)
    await act($, options, ['arm', String(c.id), String(level), '--repo', repo], () => `${c.name} may now run by itself, ${how}.`)
  }
}

async function copy($: EngineInterface, e: any, text: string): Promise<void> {
  const { isCopied } = await $.ui.copy({ text, surface: e.surface })
  $.ui.toast(isCopied ? 'Copied. Add it where it should hold: the project or your own CLAUDE.md.' : text)
}

/** Starts a request to Claude for a command of two, for the person to read and send. */
async function combine($: EngineInterface, s: Snapshot | null, m: Snapshot['macros'][number]): Promise<void> {
  const [first, second] = [m.first, m.second].map(name => s?.library.find(c => c.name === name)?.path ?? name)

  if ((await $.prompt.read()).text === '') {
    await $.prompt.fill({ text: `Write one skill that does what ${first} says and then what ${second} says. `, mode: 'append' })
  }
}

function tried(v: Verified): string {
  if (v.ok) {
    return 'it did what the past runs did.'
  }

  return [
    'it did something else than the past runs, so it cannot be accepted as it is.',
    v.missing.length > 0 ? `Not done: ${v.missing.join(', ')}.` : '',
    v.extra.length > 0 ? `Done besides: ${v.extra.join(', ')}.` : '',
    v.worse.length > 0 ? `Worse than its class allows: ${v.worse.join(', ')}.` : '',
  ].filter(part => part !== '').join(' ')
}

function removed(c: Command): string {
  return `${c.name} is removed. Its text stays in the library's history.`
}

/** Starts a request to Claude to change the command's file: the person says what, and reads the result as any edit. */
async function edit($: EngineInterface, c: Command): Promise<void> {
  const box = await $.prompt.read()
  const filled = box.text === '' && (await $.prompt.fill({ text: `In the command file ${c.path}, `, mode: 'append' })).isFilled

  if (!filled) {
    $.ui.toast(`Its file is ${c.path}`)
  }
}

function day(seconds: number): string {
  return new Date(seconds * 1000).toISOString().slice(0, 10)
}
