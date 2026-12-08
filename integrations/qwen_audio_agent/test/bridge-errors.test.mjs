// Real bridge process and control socket; no Qwen startup or model requests.
import test from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'node:net'
import { once } from 'node:events'
import { spawn } from 'node:child_process'
import { mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { WebSocket } from 'ws'

const token = 'bridge-error-test-token'

async function start() {
  const directory = await mkdtemp(join(tmpdir(), 'tau-bridge-error-test-'))
  const server = createServer()
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  const port = server.address().port
  await new Promise(resolve => server.close(resolve))
  const child = spawn(process.execPath, [fileURLToPath(new URL('../bridge.mjs', import.meta.url))], {
    env: { ...process.env, REALBENCH_TRIAL_ROOT: directory, REALBENCH_BRIDGE_TOKEN: token, REALBENCH_BRIDGE_PORT: String(port) },
    stdio: ['ignore', 'ignore', 'pipe'],
  })
  const exited = once(child, 'exit')
  let logs = '', socket
  child.stderr.on('data', data => { logs = (logs + data).slice(-65536) })
  try {
    const deadline = Date.now() + 10000
    while (true) {
      socket = new WebSocket(`ws://127.0.0.1:${port}/control`, { headers: { Authorization: `Bearer ${token}` } })
      try { await once(socket, 'open'); break }
      catch {
        if (child.exitCode !== null || Date.now() >= deadline) throw new Error('Test bridge did not start: ' + logs)
        await new Promise(resolve => setTimeout(resolve, 20))
      }
    }
    return { socket, exited, logs: () => logs,
      async dispose() {
        socket.terminate()
        if (child.exitCode === null) child.kill('SIGKILL')
        await exited
        await rm(directory, { recursive: true, force: true })
      } }
  } catch (error) {
    if (child.exitCode === null) child.kill('SIGKILL')
    await exited
    await rm(directory, { recursive: true, force: true })
    throw error
  }
}

test('bridge sends compatible error messages with details and retains the first failure at exit', { timeout: 15000 }, async () => {
  const bridge = await start()
  try {
    let received = once(bridge.socket, 'message')
    bridge.socket.send(JSON.stringify({ type: 'initialize', protocol: 0 }))
    const first = JSON.parse((await received)[0])
    assert.equal(first.type, 'error')
    assert.equal(first.message, 'Invalid bridge initialization')
    assert.equal(first.error_detail.operation, 'initialize')
    received = once(bridge.socket, 'message')
    bridge.socket.send(JSON.stringify({ type: 'input_audio', audio: 'must-not-be-logged' }))
    const second = JSON.parse((await received)[0])
    assert.equal(second.message, 'Bridge is not initialized')
    bridge.socket.close(1000, 'normal close ' + token)
    assert.equal((await bridge.exited)[0], 1)
    const rows = bridge.logs().split('\n').filter(Boolean).map(line => JSON.parse(line))
    const summary = rows.find(row => row.phase === 'shutdown_complete')
    assert.equal(summary.first_failure.operation, 'initialize')
    assert.equal(summary.first_failure.message, first.message)
    assert.equal(summary.exit_code, 1)
    assert.ok(!bridge.logs().includes(token))
    assert.ok(!bridge.logs().includes('must-not-be-logged'))
  } finally { await bridge.dispose() }
})

for (const abnormal of [false, true]) test(`bridge records ${abnormal ? 'abnormal' : 'normal'} socket closure and exits once`, { timeout: 15000 }, async () => {
  const bridge = await start()
  try {
    if (abnormal) bridge.socket.terminate()
    else bridge.socket.close(1000, 'finished')
    assert.equal((await bridge.exited)[0], abnormal ? 1 : 0)
    const rows = bridge.logs().split('\n').filter(Boolean).map(line => JSON.parse(line))
    const close = rows.find(row => row.phase === 'control_close')
    assert.equal(close.close_code, abnormal ? 1006 : 1000)
    assert.equal(close.expected, !abnormal)
    assert.equal(rows.filter(row => row.phase === 'shutdown_complete').length, 1)
  } finally { await bridge.dispose() }
})
