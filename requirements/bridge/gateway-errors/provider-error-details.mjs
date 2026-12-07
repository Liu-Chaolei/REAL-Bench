// Public provider fields only: no request objects, headers, audio or stacks.
function secrets() {
  return Object.entries(process.env)
    .filter(([name, value]) => value && /(?:^|_)(?:KEY|TOKEN|SECRET|PASSWORD)(?:_|$)/i.test(name))
    .map(([, value]) => value)
}
function text(value) {
  if (typeof value !== 'string') return undefined
  for (const secret of secrets()) value = value.replaceAll(secret, '[REDACTED]')
  return value.replace(/https?:\/\/\S+|data:\S+/gi, '[REDACTED]')
    .replace(/\bbearer\s+\S+|\bsk-[\w-]+|["']?\b(?:api[_-]?key|token|authorization)["']?\s*[:=]\s*(?:"[^"]*"|'[^']*'|[^\s,}]+)/gi, '[REDACTED]')
    .replace(/\s+/g, ' ').trim().slice(0, 300) || undefined
}
function token(value) {
  return typeof value === 'string' && /^[\w.-]{1,128}$/.test(value) && text(value) === value ? value : undefined
}
export function providerErrorDetail(value) {
  if (!value || typeof value !== 'object') return null
  let error
  if (value instanceof Error) error = value
  else if (value.error && typeof value.error === 'object') error = value.error
  else if (['response.done', 'response.failed'].includes(value.type) && value.response?.status === 'failed') error = value.response.error ?? value.response.status_details?.error
  else if (value.type === 'error' && typeof value.error === 'string') error = { ...value, message: value.error }
  else if (value.type === 'error' || (!value.type && value.code && value.message)) error = value
  if (!error || typeof error !== 'object') return null
  const result = { error_type: token(error.name) || token(error.type) || 'ProviderError' }
  for (const field of ['code', 'request_id', 'param', 'event_id']) {
    const candidate = token(error[field] ?? value[field])
    if (candidate) result[field] = candidate
  }
  if (text(error.message)) result.message = text(error.message)
  const status = error.status_code ?? error.statusCode ?? error.status
    ?? String(error.message || '').match(/Unexpected server response:\s*(\d{3})/i)?.[1]
  if (status != null && Number.isInteger(Number(status)) && Number(status) >= 100 && Number(status) <= 599) result.status_code = Number(status)
  if (Number.isInteger(error.close_code)) result.close_code = error.close_code
  if (text(error.close_reason)) result.close_reason = text(error.close_reason)
  return result
}
