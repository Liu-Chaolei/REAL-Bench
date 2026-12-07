// Apply only to the inspected source, or accept an already-patched tree.
import { readFileSync, writeFileSync } from 'node:fs'
import { resolve, relative } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createHash } from 'node:crypto'

const directory = fileURLToPath(new URL('.', import.meta.url))
const root = resolve(process.argv[2] || '/opt/qwen-audio-agent')
const manifest = JSON.parse(readFileSync(resolve(directory, 'patch.json'), 'utf8'))
const sha = data => createHash('sha256').update(data).digest('hex')
const writes = []
for (const entry of manifest.files) {
  const path = resolve(root, entry.path)
  if (relative(root, path).startsWith('..')) throw new Error('Invalid patch path')
  let source = readFileSync(path, 'utf8')
  if (sha(source) === entry.after_sha256) continue
  if (sha(source) !== entry.before_sha256) throw new Error(`Gateway source mismatch: ${entry.path}`)
  for (const { old, new: replacement } of entry.replacements) {
    if (source.split(old).length !== 2) throw new Error(`Ambiguous patch: ${entry.path}`)
    source = source.replace(old, replacement)
  }
  if (sha(source) !== entry.after_sha256) throw new Error(`Patch checksum mismatch: ${entry.path}`)
  writes.push([path, source])
}
// Validate every source before changing any file.
for (const [path, source] of writes) writeFileSync(path, source)
writeFileSync(resolve(root, 'server/src/voice/provider-error-details.mjs'),
  readFileSync(resolve(directory, 'provider-error-details.mjs')))
console.log(`Gateway error patch v${manifest.version}: ${writes.length} source files updated`)
