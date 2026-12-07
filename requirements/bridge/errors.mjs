// Bounded public diagnostics only; never serialize requests, headers or stacks.
export function safeText(value, secrets = []) {
  if (typeof value !== 'string') return undefined
  let text = value
  for (const secret of secrets) if (secret) text = text.replaceAll(secret, '[REDACTED]')
  return text.replace(/https?:\/\/\S+|data:\S+/gi, '[REDACTED]')
    .replace(/\bbearer\s+\S+|\bsk-[\w-]+|["']?\b(?:api[_-]?key|token|authorization)["']?\s*[:=]\s*(?:bearer\s+)?(?:"[^"]*"|'[^']*'|[^\s,}]+)/gi, '[REDACTED]')
    .replace(/\s+/g, ' ').trim().slice(0, 300) || undefined
}

export function safeToken(value, secrets = []) {
  return typeof value === 'string' && /^[\w.-]{1,128}$/.test(value)
    && !secrets.some(secret => secret && value.includes(secret))
    && safeText(value, secrets) === value ? value : undefined
}

export function errorDetail(error, { operation, secrets = [], seen = new Set() } = {}) {
  const detail = {
    error_type: safeToken(error?.name, secrets) || 'Error',
    message: safeText(typeof error === 'string' ? error : error?.message, secrets) || 'Bridge operation failed',
    ...(safeToken(error?.operation || operation, secrets) ? { operation: safeToken(error?.operation || operation, secrets) } : {}),
  }
  if (!error || seen.has(error) || seen.size >= 4) return detail
  seen.add(error)
  for (const field of ['code', 'request_id', 'call_id', 'tool', 'category', 'provider', 'model']) {
    const value = safeToken(error[field], secrets)
    if (value) detail[field] = value
  }
  const status = error.status_code ?? error.statusCode ?? error.status
  if (Number.isInteger(status) && status >= 100 && status <= 599) detail.status_code = status
  if (typeof error.retryable === 'boolean') detail.retryable = error.retryable
  if (safeText(error.provider_message, secrets)) detail.provider_message = safeText(error.provider_message, secrets)
  for (const field of ['attempt', 'max_attempts']) {
    if (Number.isInteger(error[field]) && error[field] > 0 && error[field] <= 4) detail[field] = error[field]
  }
  if (Number.isFinite(error.retry_after_seconds) && error.retry_after_seconds >= 0) {
    detail.retry_after_seconds = error.retry_after_seconds
  }
  if (Number.isInteger(error.close_code)) detail.close_code = error.close_code
  if (safeText(error.close_reason, secrets)) detail.close_reason = safeText(error.close_reason, secrets)
  if (error.cause) detail.cause = errorDetail(error.cause, { secrets, seen })
  return detail
}

// Read values only for redaction; never emit the environment itself.
export function credentialValues(environment = process.env) {
  return Object.entries(environment)
    .filter(([name, value]) => value && /(?:^|_)(?:KEY|TOKEN|SECRET|PASSWORD)(?:_|$)/i.test(name))
    .map(([, value]) => value)
}
