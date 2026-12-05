import { test } from 'node:test'
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import path from 'node:path'

import {
  aggregate,
  fft,
  parseWav,
  planSequence,
  proposeDelays,
  rejectReason,
  unwrapArrival
} from '../../custom_components/sendspin_sync/frontend/sync-math.js'

const here = path.dirname(fileURLToPath(import.meta.url))
const coreDir = path.resolve(here, '../../custom_components/sendspin_sync')

function renderSignal(name) {
  const out = execFileSync(
    'python3',
    ['-c', `import sys; sys.path.insert(0, ${JSON.stringify(coreDir)}); from core import signals; sys.stdout.buffer.write(signals.render(${JSON.stringify(name)}))`],
    { maxBuffer: 64 * 1024 * 1024 }
  )
  return out.buffer.slice(out.byteOffset, out.byteOffset + out.byteLength)
}

// Deterministic noise
function rng(seed) {
  let s = seed >>> 0
  return () => {
    s ^= s << 13
    s ^= s >>> 17
    s ^= s << 5
    return ((s >>> 0) / 4294967296) * 2 - 1
  }
}

test('proposeDelays: earliest player gets 0, later players are advanced', () => {
  // Output delay is latency compensation: a larger value is heard earlier.
  const { rows } = proposeDelays([
    { id: 'a', arrivalsMs: [100, 102], currentDelayMs: 0 },
    { id: 'b', arrivalsMs: [150], currentDelayMs: 0 }
  ])
  const a = rows.find((r) => r.id === 'a')
  const b = rows.find((r) => r.id === 'b')
  assert.equal(a.proposedMs, 0)
  assert.equal(b.proposedMs, 49)
  assert.equal(a.repeatSpreadMs, 2)
})

test('proposeDelays: accounts for an existing 200 ms compensation', () => {
  // b already plays 200 ms early and is still heard 150 ms after a,
  // so without compensation b would be 350 ms late.
  const { rows, spreadBeforeMs } = proposeDelays([
    { id: 'a', arrivalsMs: [100], currentDelayMs: 0 },
    { id: 'b', arrivalsMs: [250], currentDelayMs: 200 }
  ])
  assert.equal(spreadBeforeMs, 150)
  assert.equal(rows.find((r) => r.id === 'a').proposedMs, 0)
  const b = rows.find((r) => r.id === 'b')
  assert.equal(b.proposedMs, 350)
  assert.equal(b.changeMs, 150)
})

test('proposeDelays: over-compensated player is pulled back, others stay', () => {
  // b with 200 ms is heard 50 ms *before* a: intrinsic b = 50 + 200 = 250 vs a = 100.
  const { rows } = proposeDelays([
    { id: 'a', arrivalsMs: [100], currentDelayMs: 0 },
    { id: 'b', arrivalsMs: [50], currentDelayMs: 200 }
  ])
  assert.equal(rows.find((r) => r.id === 'a').proposedMs, 0)
  assert.equal(rows.find((r) => r.id === 'b').proposedMs, 150)
})

test('proposeDelays: already in sync keeps delays, ignores unmeasured, clamps', () => {
  const { rows } = proposeDelays([
    { id: 'a', arrivalsMs: [300], currentDelayMs: 200 },
    { id: 'b', arrivalsMs: [300], currentDelayMs: 0 },
    { id: 'c', arrivalsMs: [], currentDelayMs: 10 }
  ])
  assert.equal(rows.length, 2)
  assert.equal(rows.find((r) => r.id === 'a').proposedMs, 200)
  assert.equal(rows.find((r) => r.id === 'b').proposedMs, 0)
  const clamped = proposeDelays([
    { id: 'x', arrivalsMs: [0], currentDelayMs: 0 },
    { id: 'y', arrivalsMs: [9000], currentDelayMs: 0 }
  ])
  assert.equal(clamped.rows.find((r) => r.id === 'y').proposedMs, 5000)
})

test('proposeDelays: a member whose recordings disagree is left unchanged', () => {
  // The case from a real run: one speaker was not heard, so its two windows
  // matched noise at unrelated offsets and produced a huge bogus proposal.
  const { rows, reliableCount } = proposeDelays([
    { id: 'kitchen', arrivalsMs: [1200.1, 1200.6], currentDelayMs: 0 },
    { id: 'office', arrivalsMs: [409.0, 1950.0], currentDelayMs: 300 }
  ])
  assert.equal(reliableCount, 1)
  const office = rows.find((r) => r.id === 'office')
  assert.equal(office.reliable, false)
  assert.equal(office.proposedMs, 300)
  assert.equal(rows.find((r) => r.id === 'kitchen').proposedMs, 0)
})

test('aggregate keeps the agreeing majority and rates quality', () => {
  const good = aggregate([100.1, 100.3, 99.9, 100.2, 140.0])
  assert.equal(good.quality, 'good')
  assert.equal(good.n, 4)
  assert.ok(Math.abs(good.estimateMs - 100.15) < 0.01)
  assert.equal(aggregate([100, 450]).quality, 'poor') // no majority
  assert.equal(aggregate([]).quality, 'poor')
  assert.equal(aggregate([100, 101.5]).quality, 'ok')
})

test('rejectReason', () => {
  const ok = { clipFraction: 0, gatedFraction: 0.1, pnr: 30, psr: 5 }
  assert.equal(rejectReason(ok), null)
  assert.equal(rejectReason({ ...ok, clipFraction: 0.01 }), 'clipping')
  assert.equal(rejectReason({ ...ok, gatedFraction: 0.7 }), 'impulsive')
  assert.equal(rejectReason({ ...ok, pnr: 4.5 }), 'low_confidence')
})

test('planSequence is symmetric', () => {
  assert.deepEqual(planSequence(['a', 'b', 'c']), ['a', 'b', 'c', 'c', 'b', 'a'])
  assert.deepEqual(planSequence(['a']), ['a', 'a'])
  assert.deepEqual(planSequence([]), [])
})

test('fft round trip', () => {
  const re = new Float64Array([1, 2, 3, 4, 0, -1, 0.5, 2])
  const im = new Float64Array(8)
  const orig = Array.from(re)
  fft(re, im)
  fft(re, im, true)
  re.forEach((v, i) => assert.ok(Math.abs(v - orig[i]) < 1e-9))
})

test('parseWav reads the served measurement signal', () => {
  const wav = parseWav(renderSignal('chirp'))
  assert.equal(wav.sampleRate, 16000)
  assert.equal(wav.samples.length, 60 * 16000)
  const peak = wav.samples.reduce((m, v) => Math.max(m, Math.abs(v)), 0)
  assert.ok(peak > 0.3 && peak <= 1)
})
