// Managed stock HF pipeline, inside the same private filesystem as the Agent.
import { spawn } from 'node:child_process'
import { randomBytes, createHash } from 'node:crypto'
import { once } from 'node:events'
import { readFileSync } from 'node:fs'
import { StringDecoder } from 'node:string_decoder'
import { safeText, safeToken } from './errors.mjs'

export function createSpeechOutputReader({ onReady, onFailure, secrets = [] }) {
  const decoder = new StringDecoder('utf8')
  let pending = '', dropping = false, failed = false
  return data => {
    pending += decoder.write(data)
    let end
    while ((end = pending.indexOf('\n')) !== -1) {
      const line = pending.slice(0, end).trim()
      pending = pending.slice(end + 1)
      if (dropping || line.length > 16384) { dropping = false; continue }
      if (line === 'REALBENCH_S2S_READY') onReady()
      if (failed || !line.startsWith('REALBENCH_S2S_PROVIDER_ERROR ')) continue
      let detail
      try { detail = JSON.parse(line.slice('REALBENCH_S2S_PROVIDER_ERROR '.length)) } catch { continue }
      if (!detail || typeof detail !== 'object') continue
      const error = new Error(safeText(detail.message, secrets) || 'Speech audio provider failed')
      error.name = 'ProviderRequestError'
      for (const field of ['provider', 'operation', 'category', 'code', 'request_id']) {
        const value = safeToken(detail[field], secrets)
        if (value) error[field] = value
      }
      if (Number.isInteger(detail.status_code)) error.status_code = detail.status_code
      if (typeof detail.retryable === 'boolean') error.retryable = detail.retryable
      error.provider_message = safeText(detail.provider_message, secrets)
      for (const field of ['attempt', 'max_attempts']) {
        if (Number.isInteger(detail[field]) && detail[field] > 0 && detail[field] <= 4) error[field] = detail[field]
      }
      if (Number.isFinite(detail.retry_after_seconds) && detail.retry_after_seconds >= 0) {
        error.retry_after_seconds = detail.retry_after_seconds
      }
      if (safeToken(detail.cause?.error_type, secrets)) {
        error.cause = new Error('Audio provider transport failed')
        error.cause.name = detail.cause.error_type
      }
      failed = true
      onFailure(error)
    }
    if (pending.length > 16384) { pending = ''; dropping = true }
  }
}

export async function startSpeechToSpeech({ onFailure, timeoutMs = 120000 } = {}) {
  if (!process.env.REALBENCH_S2S_CONFIG) return null
  const settings = JSON.parse(process.env.REALBENCH_S2S_CONFIG)
  const audioToken = randomBytes(32).toString('hex')
  const redact = text => [audioToken, process.env.REALBENCH_S2S_LLM_API_KEY, process.env.REALBENCH_S2S_LLM_FALLBACK_API_KEY, process.env.REALBENCH_S2S_MIMO_API_KEY, process.env.REALBENCH_S2S_ASR_API_KEY]
    .filter(Boolean).reduce((content, key) => content.replaceAll(key, '[REDACTED]'), text)
  const child = spawn('/opt/s2s/bin/python', ['/opt/realbench-bridge/speech/server.py'], {
    env: { ...process.env, PYTHONNOUSERSITE: 'True', PYTHONUNBUFFERED: '1',
      PYTHONDONTWRITEBYTECODE: '1', OMP_NUM_THREADS: '1', OPENBLAS_NUM_THREADS: '1',
      NUMBA_CACHE_DIR: `${process.env.REALBENCH_TRIAL_ROOT}/cache/numba`,
      TORCH_HOME: '/opt/s2s-assets/torch', NLTK_DATA: '/opt/s2s-assets/nltk',
      HF_HUB_OFFLINE: '1', TRANSFORMERS_OFFLINE: '1',
      REALBENCH_S2S_AUDIO_TOKEN: audioToken,
    }, stdio: ['ignore', 'pipe', 'pipe'],
  })
  let stopping = false, ready = false, failed = false
  const stopped = once(child, 'exit').catch(() => {})
  const stop = async () => {
    stopping = true
    if (child.exitCode !== null || child.signalCode !== null) return
    child.kill('SIGTERM')
    const kill = setTimeout(() => child.kill('SIGKILL'), 7000)
    try { await stopped } finally { clearTimeout(kill) }
  }
  try {
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('Speech-to-Speech startup timed out')), timeoutMs)
      const report = error => {
        if (stopping || failed) return
        failed = true
        clearTimeout(timer)
        if (!ready) reject(error)
        else onFailure?.(error)
      }
      child.stdout.on('data', createSpeechOutputReader({
        secrets: [audioToken, process.env.REALBENCH_S2S_MIMO_API_KEY, process.env.REALBENCH_S2S_ASR_API_KEY],
        onReady() { if (!failed && !ready) { ready = true; clearTimeout(timer); resolve() } },
        onFailure: report,
      }))
      child.stderr.on('data', data => process.stderr.write(redact(data.toString())))
      child.on('error', () => {
        clearTimeout(timer)
        report(new Error('Speech-to-Speech process failed'))
      })
      child.on('exit', () => {
        clearTimeout(timer)
        report(new Error('Speech-to-Speech exited during the call'))
      })
    })
  } catch (error) { await stop(); throw error }
  return { stop, metadata: {
    implementation: 'huggingface/speech-to-speech', version: '1.1.0',
    llm_model: process.env.REALBENCH_S2S_LLM_MODEL, llm_api: settings.llm_api,
    reasoning_effort: settings.reasoning_effort,
    asr_model: settings.asr_model, tts_model: settings.tts_model,
    asr_provider: settings.asr_model === 'qwen-audio-3.1-asr-flash' ? 'dashscope' : 'mimo',
    voice: settings.voice, language: settings.language,
    streaming_audio_input: false, tts_sentence_batch_size: 1,
    llm_fallback_enabled: Boolean(process.env.REALBENCH_S2S_LLM_FALLBACK_API_KEY),
    asset_manifest_sha256: createHash('sha256').update(readFileSync('/opt/s2s-assets/manifest.json')).digest('hex'),
  } }
}
