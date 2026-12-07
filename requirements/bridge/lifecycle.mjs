// One owned shutdown, shared by socket errors, socket close and signals.
export function createShutdown({ steps, onError = () => {}, onExit,
  stepTimeoutMs = 8000, totalTimeoutMs = 20000 }) {
  let closePromise, exitPromise, exitCode = 0
  function markFailed() { exitCode = 1 }
  function close() {
    if (!closePromise) closePromise = Promise.resolve().then(async () => {
      const deadline = performance.now() + totalTimeoutMs
      for (const [phase, action] of steps()) {
        let timer
        try {
          await Promise.race([
            Promise.resolve().then(action),
            new Promise((_, reject) => {
              timer = setTimeout(() => {
                const error = new Error('Bridge cleanup step timed out')
                error.name = 'TimeoutError'
                reject(error)
              }, Math.max(0, Math.min(stepTimeoutMs, deadline - performance.now())))
            }),
          ])
        } catch (error) {
          markFailed()
          try { onError(error, phase) } catch { /* diagnostics must not skip cleanup */ }
        } finally { clearTimeout(timer) }
      }
    })
    return closePromise
  }
  function exit(code = 0) {
    if (code !== 0) markFailed()
    if (!exitPromise) exitPromise = close().then(
      () => onExit(exitCode),
      error => {
        markFailed()
        try { onError(error, 'shutdown') } catch { /* retain error exit */ }
        return onExit(exitCode)
      },
    )
    return exitPromise
  }
  function controlClosed(code) {
    const unexpected = !closePromise && ![1000, 1001].includes(code)
    return { unexpected, completion: exit(unexpected ? 1 : 0) }
  }
  return { close, exit, markFailed, controlClosed }
}
