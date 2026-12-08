// No paid requests: real provider/session and Gateway, mock remote endpoints.
import test from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { once } from 'node:events'
import { pathToFileURL } from 'node:url'
import { spawn } from 'node:child_process'
import { WebSocket, WebSocketServer } from 'ws'
import { providerErrorDetail } from '../gateway-errors/provider-error-details.mjs'
import { gatewayFailure } from '../core.mjs'
import { errorDetail } from '../errors.mjs'

const root = process.env.REALBENCH_QWEN_TEST_ROOT
const options = { skip: !root, timeout: 15000 }
const debt = { code: 'Arrearage', message: 'Access denied, please make sure your account is in good standing.', request_id: 'request-debt-42' }

test('provider error envelopes preserve fields without serializing private payloads', () => {
  const variants = [debt, { type: 'error', error: debt }, { type: 'error', ...debt },
    { type: 'response.done', response: { status: 'failed', status_details: { error: debt } } },
    { type: 'response.failed', response: { status: 'failed', error: debt } }]
  for (const value of variants) {
    const detail = providerErrorDetail({ ...value, headers: { authorization: 'hidden' }, audio: 'hidden' })
    assert.equal(detail.code, debt.code)
    assert.equal(detail.message, debt.message)
    assert.equal(detail.request_id, debt.request_id)
    assert.ok(!JSON.stringify(detail).includes('hidden'))
    const error = gatewayFailure({ type: 'voice.provider_error', provider: 'dashscope', model: 'qwen-test', fatal: true, error: detail })
    assert.equal(error.message, debt.message)
    assert.equal(errorDetail(error).retryable, false)
    assert.equal(errorDetail(error).code, 'Arrearage')
  }
  assert.equal(providerErrorDetail({ type: 'session.updated', session: {} }), null)
  assert.equal(providerErrorDetail({ type: 'response.done', response: { status: 'cancelled' } }), null)
  assert.equal(gatewayFailure({ type: 'voice.provider_error', fatal: false, error: debt }), null)
  const safe = providerErrorDetail(new Error('Unauthorized api_key=hidden https://private.invalid bearer hidden'))
  assert.ok(!safe.message.includes('hidden'))
  const status = providerErrorDetail(new Error('Unexpected server response: 401'))
  assert.equal(status.status_code, 401)
})

async function fixture(behavior, { handshakeStatus } = {}) {
  const { RealtimeFrontend } = await import(pathToFileURL(`${root}/server/src/voice/realtime-provider.mjs`))
  const { RealtimeProviderSession } = await import(pathToFileURL(`${root}/server/src/voice/realtime-provider-session.mjs`))
  const { dashscopeProvider } = await import(pathToFileURL(`${root}/server/src/voice/providers/dashscope.mjs`))
  const http = createServer()
  const server = new WebSocketServer({ server: http })
  if (handshakeStatus) {
    http.removeAllListeners('upgrade')
    http.on('upgrade', (_request, socket) => socket.end(`HTTP/1.1 ${handshakeStatus} Rejected\r\nContent-Length: 0\r\n\r\n`))
  }
  let connections = 0, remote
  server.on('connection', ws => {
    connections++; remote = ws
    ws.send(JSON.stringify({ type: 'session.created', session: { id: 'mock' } }))
    ws.on('message', raw => {
      const event = JSON.parse(raw)
      if (event.type === 'session.update') behavior(ws, event)
    })
  })
  http.listen(0, '127.0.0.1'); await once(http, 'listening')
  const provider = { ...dashscopeProvider, model: () => 'qwen-test', modelProfile: () => null,
    isConfigured: () => true,
    validateSessionOptions() {}, buildSession: () => ({}),
    url: () => `ws://127.0.0.1:${http.address().port}`, headers: () => ({}), connectTimeoutMs: 2000 }
  const events = [], errors = []
  const session = new RealtimeProviderSession({ providerRegistry: { resolve: () => provider }, defaultProvider: 'dashscope',
    getAgentContext: () => ({}), shouldReconnect: () => true,
    onEvent() {}, onDiagnostic() {}, onConnected() {}, onReady() {}, onDisconnected() {}, onReconnected() {},
    onConnectionState() {}, onError: error => errors.push(error), onReconnectError: error => errors.push(error),
    onProviderError: detail => events.push(detail), logger: { info() {}, warn() {}, error() {} },
    reconnectBackoff: { reset() {}, next: () => 15 },
    createFrontend: args => new RealtimeFrontend({ ...args, provider }) })
  return { session, events, errors, connections: () => connections, remote: () => remote,
    async dispose() {
      session.close()
      for (const ws of server.clients) ws.terminate()
      await new Promise(resolve => server.close(resolve))
      await new Promise(resolve => http.close(resolve))
    } }
}

for (const nested of [false, true]) test(`real session blocks ${nested ? 'nested' : 'untyped flat'} debt without reconnect`, options, async () => {
  const f = await fixture(ws => ws.send(JSON.stringify(nested ? { type: 'error', error: debt } : debt)))
  try {
    await assert.rejects(f.session.ensure(), /Arrearage/)
    await new Promise(resolve => setTimeout(resolve, 80))
    const event = f.events.find(e => e.error.code === 'Arrearage')
    assert.equal(event.fatal, true)
    assert.equal(event.classification, 'fatal')
    assert.equal(event.error.request_id, debt.request_id)
    assert.equal(f.connections(), 1)
    assert.equal(f.session.reconnectScheduled, false)
    await assert.rejects(f.session.ensure(), /Arrearage/)
  } finally { await f.dispose() }
})

test('real session reports a provider failure after ready', options, async () => {
  const f = await fixture(ws => ws.send(JSON.stringify({ type: 'session.updated', session: {} })))
  try {
    await f.session.ensure()
    assert.equal(f.session.ready, true)
    f.remote().send(JSON.stringify({ type: 'response.done', response: { status: 'failed', status_details: { error: debt } } }))
    await new Promise(resolve => setTimeout(resolve, 40))
    assert.equal(f.events.find(e => e.error.code === 'Arrearage').fatal, true)
    assert.match(f.session.blockedError, /Arrearage/)
  } finally { await f.dispose() }
})

test('real WebSocket handshake 401 preserves status and blocks retry', options, async () => {
  const f = await fixture(() => {}, { handshakeStatus: 401 })
  try {
    // The native close handler may detach before connect's catch executes.
    // The error event must survive that order without changing native control flow.
    await f.session.ensure().catch(() => {})
    const event = f.events.find(e => e.phase === 'transport')
    assert.equal(event.error.status_code, 401)
    assert.equal(event.fatal, true)
    assert.equal(f.session.reconnectScheduled, false)
    await assert.rejects(f.session.ensure(), /401/)
  } finally { await f.dispose() }
})

test('recoverable response-slot error is forwarded without blocking the session', options, async () => {
  const f = await fixture(ws => ws.send(JSON.stringify({ type: 'session.updated', session: {} })))
  try {
    await f.session.ensure()
    f.remote().send(JSON.stringify({ type: 'error', error: {
      code: 'response_slot_busy', message: 'Another response is in progress', request_id: 'busy-42',
    } }))
    await new Promise(resolve => setTimeout(resolve, 30))
    const event = f.events.find(e => e.error.code === 'response_slot_busy')
    assert.equal(event.fatal, false)
    assert.equal(event.classification, 'response_slot_busy')
    assert.equal(gatewayFailure({ type: 'voice.provider_error', ...event }), null)
    assert.equal(f.session.blockedError, '')
    assert.equal(f.session.ready, true)
  } finally { await f.dispose() }
})

test('normal client shutdown does not report a provider failure or reconnect', options, async () => {
  const f = await fixture(ws => ws.send(JSON.stringify({ type: 'session.updated', session: {} })))
  try {
    await f.session.ensure()
    f.session.close()
    await new Promise(resolve => setTimeout(resolve, 40))
    assert.equal(f.events.length, 0)
    assert.equal(f.connections(), 1)
    assert.equal(f.session.reconnectScheduled, false)
  } finally { await f.dispose() }
})

test('provider rejection in a close reason retains the reason and blocks reconnect', options, async () => {
  const f = await fixture(ws => ws.send(JSON.stringify({ type: 'session.updated', session: {} })))
  try {
    await f.session.ensure()
    f.remote().close(1008, 'Arrearage: account is not in good standing')
    await new Promise(resolve => setTimeout(resolve, 50))
    const event = f.events.find(e => e.phase === 'close')
    assert.equal(event.error.close_code, 1008)
    assert.match(event.error.message, /Arrearage/)
    assert.equal(event.fatal, true)
    assert.equal(f.session.reconnectScheduled, false)
    assert.equal(f.connections(), 1)
  } finally { await f.dispose() }
})

test('abnormal transport close keeps native reconnection policy', options, async () => {
  const f = await fixture(ws => ws.send(JSON.stringify({ type: 'session.updated', session: {} })))
  try {
    await f.session.ensure()
    f.remote().terminate()
    const deadline = Date.now() + 2000
    while (f.connections() < 2 && Date.now() < deadline) await new Promise(resolve => setTimeout(resolve, 10))
    assert.ok(f.connections() >= 2)
    assert.equal(f.session.blockedError, '')
    assert.ok(f.events.some(e => e.phase === 'close' && e.error.close_code === 1006 && !e.fatal))
  } finally { await f.dispose() }
})

// Exercises actual Gateway -> GCP SDK -> bridge control socket, including startup.
test('real Gateway surfaces untyped billing error before ready through bridge', {
  skip: !process.env.REALBENCH_QWEN_SYSTEM_TEST, timeout: 30000,
}, async () => {
  const server = createServer()
  const realtime = new WebSocketServer({ server })
  let connections = 0
  realtime.on('connection', ws => {
    connections++
    ws.send(JSON.stringify({ type: 'session.created', session: { id: 'mock-debt' } }))
    ws.on('message', raw => {
      if (JSON.parse(raw).type === 'session.update') ws.send(JSON.stringify(debt))
    })
  })
  server.listen(0, '127.0.0.1'); await once(server, 'listening')
  const portServer = createServer(); portServer.listen(0, '127.0.0.1'); await once(portServer, 'listening')
  const port = portServer.address().port; await new Promise(resolve => portServer.close(resolve))
  const child = spawn(process.execPath, ['bootstrap.mjs'], { cwd: '/opt/realbench-bridge',
    env: { ...process.env, REALBENCH_BRIDGE_PORT: String(port), REALBENCH_BRIDGE_TOKEN: 'contract-token',
      QWEN_AUDIO_REALTIME_PROVIDER: 'dashscope', QWEN_AUDIO_REALTIME_API_KEY: 'fake-key',
      QWEN_AUDIO_REALTIME_MODEL: 'qwen-audio-3.1-realtime-plus',
      QWEN_AUDIO_REALTIME_URL: `ws://127.0.0.1:${server.address().port}/realtime`,
      OPENAI_API_KEY: 'fake-key', OPENAI_BASE_URL: `http://127.0.0.1:${server.address().port}/v1`, OPENAI_MODEL: 'qwen-test' },
    stdio: ['ignore', 'pipe', 'pipe'] })
  const exited = once(child, 'exit')
  let logs = '', control
  child.stdout.on('data', value => { logs += value }); child.stderr.on('data', value => { logs += value })
  const messages = []
  try {
    const deadline = Date.now() + 15000
    while (!control) {
      const ws = new WebSocket(`ws://127.0.0.1:${port}/control`, { headers: { Authorization: 'Bearer contract-token' } })
      try { await once(ws, 'open'); control = ws }
      catch {
        if (Date.now() > deadline || child.exitCode !== null) throw new Error(logs)
        await new Promise(resolve => setTimeout(resolve, 30))
      }
    }
    control.on('message', raw => messages.push(JSON.parse(raw)))
    control.send(JSON.stringify({ type: 'initialize', protocol: 1, session_id: 'billing-contract',
      policy: 'Use the supplied business tools.', tools: [], diagnostics_enabled: true, tool_timeout_ms: 3000 }))
    while (!messages.some(m => m.type === 'error')) {
      if (Date.now() > deadline || child.exitCode !== null) throw new Error(`${JSON.stringify(messages)} ${logs}`)
      await new Promise(resolve => setTimeout(resolve, 20))
    }
    const error = messages.find(m => m.type === 'error')
    assert.equal(error.message, debt.message)
    assert.equal(error.error_detail.code, 'Arrearage')
    assert.equal(error.error_detail.request_id, debt.request_id)
    assert.equal(error.error_detail.provider, 'dashscope')
    assert.equal(error.error_detail.retryable, false)
    assert.equal(error.error_detail.category, 'billing')
    assert.ok(!messages.some(m => ['ready', 'tool_call', 'audio'].includes(m.type)))
    assert.equal(connections, 1)
    control.close()
    const exit = await Promise.race([exited, new Promise((_, reject) => setTimeout(() => reject(new Error('Shutdown timed out')), 5000).unref())])
    assert.equal(exit[0], 1)
  } finally {
    control?.terminate()
    if (child.exitCode === null) child.kill('SIGKILL')
    await exited
    for (const ws of realtime.clients) ws.terminate()
    await new Promise(resolve => realtime.close(resolve))
    await new Promise(resolve => server.close(resolve))
  }
})
