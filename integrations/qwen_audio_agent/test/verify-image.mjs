// The platform wrapper may itself exit zero after a failing container command.
import { spawnSync } from 'node:child_process'
const result = spawnSync(process.execPath, ['--test', '--test-concurrency=1',
  '/opt/realbench-bridge/test/contracts.test.mjs', '/opt/realbench-bridge/test/core.test.mjs',
  '/opt/realbench-bridge/test/sandbox.test.mjs', '/opt/realbench-bridge/test/system.test.mjs',
  '/opt/realbench-bridge/test/lifecycle.test.mjs',
  '/opt/realbench-bridge/test/bridge-errors.test.mjs',
  '/opt/realbench-bridge/test/gateway-errors.test.mjs',
  '/opt/realbench-bridge/test/speech-errors.test.mjs',
], { stdio: 'inherit', env: process.env })
if (result.status !== 0) process.exit(result.status || 1)
console.log('REALBENCH_IMAGE_VERIFIED')
