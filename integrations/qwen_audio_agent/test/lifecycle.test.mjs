import test from 'node:test'
import assert from 'node:assert/strict'
import { createShutdown } from '../lifecycle.mjs'
import { credentialValues, errorDetail, safeText } from '../errors.mjs'

test('socket error and subsequent close share cleanup and retain an error exit', async () => {
  const events = []
  let release
  const gate = new Promise(resolve => { release = resolve })
  const shutdown = createShutdown({
    steps: () => [['application', async () => { events.push('started'); await gate; events.push('finished') }]],
    onExit: code => events.push(`exit_${code}`),
  })
  const first = shutdown.exit(1)
  const second = shutdown.exit(0)
  assert.equal(first, second)
  assert.equal(shutdown.close(), shutdown.close())
  await Promise.resolve()
  assert.ok(!events.some(value => value.startsWith('exit_')))
  release()
  await Promise.all([first, second])
  await shutdown.exit(0)
  assert.deepEqual(events, ['started', 'finished', 'exit_1'])
})

test('normal shutdown closes every owner once in the original order', async () => {
  const events = []
  const phases = ['observer', 'broker', 'client', 'application', 'agent', 'gateway', 'speech']
  const shutdown = createShutdown({ steps: () => phases.map(phase => [phase, () => events.push(phase)]),
    onExit: code => events.push(code) })
  await shutdown.exit(0)
  await shutdown.exit(0)
  assert.deepEqual(events, [...phases, 0])
})

test('cleanup errors do not skip later steps or escape as unhandled rejections', async () => {
  const first = new Error('first'), second = new Error('second')
  const events = [], errors = []
  const shutdown = createShutdown({ steps: () => [
    ['application', () => { throw first }],
    ['agent', async () => { throw second }],
    ['speech', () => events.push('speech_closed')],
  ], onError: (error, phase) => errors.push([error, phase]), onExit: code => events.push(code) })
  await shutdown.exit(0)
  assert.deepEqual(errors, [[first, 'application'], [second, 'agent']])
  assert.deepEqual(events, ['speech_closed', 1])
})

test('reporting failure does not prevent the remaining cleanup', async () => {
  const events = []
  const shutdown = createShutdown({ steps: () => [
    ['application', () => { throw new Error('original') }],
    ['speech', () => events.push('closed')],
  ], onError: () => { throw new Error('log failed') }, onExit: code => events.push(code) })
  await shutdown.exit(0)
  assert.deepEqual(events, ['closed', 1])
})

test('a hanging owner has a deadline and cannot prevent later cleanup', async () => {
  const events = [], errors = []
  let rejectLate
  const shutdown = createShutdown({ steps: () => [
    ['application', () => new Promise((_, reject) => { rejectLate = reject })],
    ['speech', () => events.push('closed')],
  ], stepTimeoutMs: 5, totalTimeoutMs: 20,
  onError: (error, phase) => errors.push([error.name, phase]), onExit: code => events.push(code) })
  await shutdown.exit(0)
  rejectLate(new Error('late cleanup failure'))
  await Promise.resolve()
  assert.deepEqual(errors, [['TimeoutError', 'application']])
  assert.deepEqual(events, ['closed', 1])
})

test('a primary runtime failure remains an error even when all cleanup succeeds', async () => {
  const exits = []
  const shutdown = createShutdown({ steps: () => [], onExit: code => exits.push(code) })
  shutdown.markFailed()
  await shutdown.exit(0)
  assert.deepEqual(exits, [1])
})

test('abnormal socket close retains failure while a normal close preserves success', async () => {
  for (const [code, expected] of [[1000, 0], [1001, 0], [1006, 1], [1011, 1]]) {
    const exits = []
    const shutdown = createShutdown({ steps: () => [], onExit: value => exits.push(value) })
    const result = shutdown.controlClosed(code)
    assert.equal(result.unexpected, expected === 1)
    await result.completion
    assert.deepEqual(exits, [expected])
  }
})

test('socket close during requested shutdown cannot downgrade an existing error', async () => {
  const exits = []
  let release
  const gate = new Promise(resolve => { release = resolve })
  const shutdown = createShutdown({ steps: () => [['application', () => gate]], onExit: code => exits.push(code) })
  const first = shutdown.exit(1)
  const close = shutdown.controlClosed(1000)
  assert.equal(close.unexpected, false)
  assert.equal(close.completion, first)
  release()
  await close.completion
  assert.deepEqual(exits, [1])
})

test('remote error details retain only bounded public fields and redact credentials', () => {
  const environment = { OPENAI_API_KEY: 'private-test-key', REALBENCH_BRIDGE_TOKEN: 'control-secret',
    OTHER_CONFIG: 'not-a-secret', EMPTY_TOKEN: '' }
  const secrets = credentialValues(environment)
  assert.deepEqual(secrets, ['private-test-key', 'control-secret'])
  const cause = Object.assign(new Error('HTTP 429 private-test-key https://private.invalid/?token=x'),
    { code: 'Throttling.RateQuota', status: 429, request_id: 'req-17', response: { headers: { authorization: 'private-test-key' } } })
  const error = new Error('operation failed control-secret', { cause })
  error.request = { audio: 'never-record-this' }
  const detail = errorDetail(error, { operation: 'gateway_voice', secrets })
  assert.equal(detail.operation, 'gateway_voice')
  assert.equal(detail.cause.status_code, 429)
  assert.equal(detail.cause.request_id, 'req-17')
  assert.equal(detail.cause.code, 'Throttling.RateQuota')
  const text = JSON.stringify(detail)
  for (const secret of [...secrets, 'never-record-this', 'private.invalid', 'headers', 'stack']) assert.ok(!text.includes(secret))
  error.cause = error
  assert.doesNotThrow(() => JSON.stringify(errorDetail(error)))
  assert.ok(safeText('x'.repeat(1000)).length <= 300)
  assert.ok(!safeText('{"api_key": "hidden"} Authorization: Bearer hidden').includes('hidden'))
})
