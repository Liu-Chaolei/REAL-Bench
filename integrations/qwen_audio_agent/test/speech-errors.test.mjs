import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createSpeechOutputReader } from '../speech-runtime.mjs'
import { errorDetail } from '../errors.mjs'

test('fragmented speech errors retain the provider cause and report only once', () => {
  const failures = []; let ready = 0
  const read = createSpeechOutputReader({ onReady() { ready++ }, onFailure: error => failures.push(error), secrets: ['private-key'] })
  const detail = { message: 'MiMo ASR failed private-key', provider: 'MiMo', operation: 'asr_transcription', category: 'timeout',
    status_code: 504, code: 'Timeout', request_id: 'req-1', provider_message: 'private-key https://private.invalid',
    attempt: 2, max_attempts: 2, retry_after_seconds: 1, cause: { error_type: 'ReadTimeout' } }
  const line = Buffer.from('REALBENCH_S2S_PROVIDER_ERROR ' + JSON.stringify(detail) + '\n')
  read(Buffer.from('REALBENCH_S2S_')); read(Buffer.from('READY\n'))
  for (let i = 0; i < line.length; i += 7) read(line.subarray(i, i + 7))
  read(line)
  assert.equal(ready, 1); assert.equal(failures.length, 1)
  const safe = errorDetail(failures[0], { operation: 'speech' })
  assert.equal(safe.operation, 'asr_transcription')
  assert.equal(safe.provider, 'MiMo'); assert.equal(safe.request_id, 'req-1')
  assert.equal(safe.cause.error_type, 'ReadTimeout'); assert.equal(safe.attempt, 2)
  assert.equal(safe.retry_after_seconds, 1)
  assert.ok(!JSON.stringify(safe).includes('private-key') && !JSON.stringify(safe).includes('private.invalid'))
})

test('permanent billing failures remain nonretryable and oversized stdout is ignored', () => {
  const failures = []
  const read = createSpeechOutputReader({ onReady() {}, onFailure: error => failures.push(error) })
  read(Buffer.from('x'.repeat(20000))); read(Buffer.from('ignored\n'))
  read(Buffer.from('REALBENCH_S2S_PROVIDER_ERROR invalid\n'))
  read(Buffer.from('REALBENCH_S2S_PROVIDER_ERROR ' + JSON.stringify({ provider: 'MiMo', operation: 'tts_synthesis',
    category: 'http', status_code: 429, code: 'insufficient_quota', retryable: false }) + '\n'))
  assert.equal(failures.length, 1)
  const safe = errorDetail(failures[0])
  assert.equal(safe.retryable, false); assert.equal(safe.status_code, 429)
})
