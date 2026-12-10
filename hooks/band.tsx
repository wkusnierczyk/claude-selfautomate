import type { EngineInterface } from 'claude-code'

import type { Snapshot } from '../types'
import { cancel, now } from './autopilot'
import { bandItems, markSeen, readCountdown, unfold, wave } from './core'
import { PANE, run } from './pane'

/** The band above the prompt, or null for none: the likeliest command, or one new draft, never more than the two. */
export async function drawBand($: EngineInterface, e: any) {
  if (e.props.hasSurvey) {
    return null
  }

  const { predicted, draft } = await bandItems($)
  const counting = await readCountdown($)
  const isCounting = predicted !== undefined && counting?.prediction === predicted.prediction.id

  if (predicted === undefined && draft === undefined) {
    return null
  }

  const { Box, Button, Text } = $.ui.resolve(e) as any
  const show = (key: string) => async () => {
    await unfold($, key)
    await $.ui.open({ id: PANE, title: 'Selfautomate' })
  }

  return (
    <Box flexDirection="column">
      {predicted !== undefined && isCounting && (
        <Box key="countdown" columnGap={1} flexWrap="wrap">
          <Text color="warning">
            Running /{predicted.command.name} in {counting?.left} s <Text dimColor>· {predicted.prediction.p.toFixed(2)} · {predicted.prediction.reason}</Text>
          </Text>
          <Button key="cancel" label="Cancel" variant="primary" onPress={() => cancel($)} />
          <Button key="run-now" label="Run now" onPress={() => now($, predicted.prediction)} />
          <Text dimColor>Typing cancels it.</Text>
        </Box>
      )}
      {predicted !== undefined && !isCounting && (
        <Box key="predicted" columnGap={1} flexWrap="wrap">
          <Text>
            /{predicted.command.name} <Text dimColor>· {predicted.prediction.p.toFixed(2)} · {predicted.prediction.reason}</Text>
          </Text>
          <Button
            key="run"
            label="Run"
            onPress={async () => {
              await wave($, predicted.prediction.id)
              await run($, predicted.command)
            }}
          />
          <Button key="not-now" label="Not now" onPress={() => wave($, predicted.prediction.id)} />
          <Button key="why" label="Why" onPress={show(`command:${predicted.command.id}`)} />
        </Box>
      )}
      {draft !== undefined && (
        <Box key="draft" columnGap={1} flexWrap="wrap">
          <Text>
            New draft: {draft.name} <Text dimColor>· {draft.why.runs} runs</Text>
          </Text>
          <Button
            key="review"
            label="Review"
            onPress={async () => {
              await markSeen($, draft.cluster)
              await show(`draft:${draft.cluster}`)()
            }}
          />
          <Button key="later" label="Later" onPress={() => markSeen($, draft.cluster)} />
        </Box>
      )}
    </Box>
  )
}

/** Puts the predicted command in the prompt box, if that is what the policy allows and the box is empty. */
export async function prefill($: EngineInterface, s: Snapshot): Promise<void> {
  const [prediction] = s.predicted
  const command = s.library.find(c => c.id === prediction?.command)

  if (prediction?.action !== 'prefill' || command === undefined || (await $.prompt.read()).text !== '') {
    return
  }

  // Added, not put in place: a key pressed since the box was read stays.
  // The space after it closes the list of commands, which would cover the band, and leaves room for parameters.
  await $.prompt.fill({ text: `${command.invocation} `, mode: 'append' })
}
