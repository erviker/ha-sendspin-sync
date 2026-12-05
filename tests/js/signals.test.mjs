// The pleasant measurement signals must keep the accuracy of the precise one
// at realistic noise (same speaker volume and room noise as "noise").
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'

import { compare } from './signal-compare.mjs'

let hasNumpy = true
try {
  execFileSync(process.env.PYTHON || 'python3', ['-c', 'import numpy'], { stdio: 'ignore' })
} catch {
  hasNumpy = false
}

test('musical and soft signals: accurate at 0 and -10 dB, never wrong when drowned', { skip: !hasNumpy && 'needs PYTHON with numpy', timeout: 600_000 }, () => {
  const rows = compare({ signals: ['musical', 'soft'], noises: ['babble', 'tv'], snrs: [0, -10, -30], timeoutSec: 45, log: () => {} })
  for (const r of rows) {
    if (r.accepted) assert.ok(r.err <= 2, `${r.name} ${r.noise} ${r.snr} dB: error ${r.err} ms`)
    if (r.snr >= -10) assert.ok(r.accepted, `${r.name} ${r.noise} ${r.snr} dB rejected`)
  }
})
