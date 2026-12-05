import { test } from 'node:test'
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import path from 'node:path'

import {
  Correlator,
  WORK_RATE,
  fft,
  measureWindow,
  parseWav,
  planSequence,
  prepareReference,
  proposeDelays,
  resample,
  selectArrivals,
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

test('selectArrivals drops quiet and uncertain windows and unwraps loops', () => {
  const { arrivals, rejected } = selectArrivals(
    [
      { id: 'a', arrivalMs: 1000, confidence: 1.1, rms: 0.05 },
      { id: 'a', arrivalMs: 1700, confidence: 5, rms: 0.05 },
      { id: 'b', arrivalMs: 1760, confidence: 4, rms: 0.0001 },
      { id: 'b', arrivalMs: 1762 - 60000, confidence: 4, rms: 0.05 },
      { id: 'c', arrivalMs: 1690, confidence: 0, rms: 0 }
    ],
    { periodMs: 60000 }
  )
  assert.deepEqual(arrivals, { a: [1700], b: [1762] })
  assert.deepEqual(rejected.map((r) => [r.id, r.reason]), [['a', 'low_confidence'], ['b', 'too_quiet'], ['c', 'too_quiet']])
  assert.equal(unwrapArrival(61700, 1700, 60000), 1700)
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

test('end to end: recovers per-player offsets from a noisy, echoing recording', () => {
  const wav = parseWav(renderSignal('chirp'))
  const reference = prepareReference(wav)
  const recRate = 48000
  const ref48 = resample(wav.samples, wav.sampleRate, recRate, 7000)

  // Two players heard one at a time: A then B then B then A (symmetric plan).
  // The recording starts 1.7 s before the stream reaches the phone.
  const offsets = { a: 1.7234, b: 1.7234 + 0.0617 } // seconds, b is 61.7 ms later
  const segment = 3.6 // seconds per solo step
  const settle = 1.0
  const windowSec = 2.5
  const plan = planSequence(['a', 'b'])
  const total = Math.ceil((2 + plan.length * segment) * recRate)
  const rec = new Float32Array(total)
  const noise = rng(7)
  const echo = Math.round(0.0135 * recRate)
  plan.forEach((id, step) => {
    const start = Math.round((2 + step * segment) * recRate)
    const end = Math.round((2 + (step + 1) * segment) * recRate)
    const shift = Math.round(offsets[id] * recRate)
    for (let t = start; t < end; t++) {
      const i = t - shift
      if (i >= 0 && i < ref48.length) rec[t] += 0.2 * ref48[i]
      if (i - echo >= 0 && i - echo < ref48.length) rec[t] += 0.12 * ref48[i - echo]
    }
  })
  for (let t = 0; t < total; t++) rec[t] += 0.02 * noise()

  const correlator = new Correlator(reference, WORK_RATE, Math.ceil(windowSec * WORK_RATE) + 16)
  const arrivals = { a: [], b: [] }
  plan.forEach((id, step) => {
    const start = Math.round((2 + step * segment + settle) * recRate)
    const m = measureWindow(correlator, rec, recRate, start, Math.round(windowSec * recRate))
    assert.ok(m.confidence > 1.5, `confidence ${m.confidence}`)
    arrivals[id].push(m.arrivalMs)
  })
  for (const id of ['a', 'b']) {
    for (const ms of arrivals[id]) {
      assert.ok(Math.abs(ms - offsets[id] * 1000) < 1, `${id}: ${ms} vs ${offsets[id] * 1000}`)
    }
  }
  const { rows } = proposeDelays([
    { id: 'a', arrivalsMs: arrivals.a, currentDelayMs: 0 },
    { id: 'b', arrivalsMs: arrivals.b, currentDelayMs: 0 }
  ])
  assert.equal(rows.find((r) => r.id === 'a').proposedMs, 0)
  assert.ok(Math.abs(rows.find((r) => r.id === 'b').proposedMs - 62) <= 1)

  // A window where nothing was heard must be rejected, not averaged in.
  const silent = new Float32Array(Math.round(windowSec * recRate))
  const noise2 = rng(11)
  for (let i = 0; i < silent.length; i++) silent[i] = 0.002 * noise2()
  const m = measureWindow(correlator, silent, recRate, 0, silent.length)
  let energy = 0
  for (const v of silent) energy += v * v
  const { arrivals: kept } = selectArrivals([{ id: 'a', ...m, rms: Math.sqrt(energy / silent.length) }])
  assert.deepEqual(kept, {})
})
