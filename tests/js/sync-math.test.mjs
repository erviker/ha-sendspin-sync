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
  resample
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

test('proposeDelays: latest player gets 0, others delayed by the difference', () => {
  const { rows } = proposeDelays([
    { id: 'a', arrivalsMs: [100, 102], currentDelayMs: 0 },
    { id: 'b', arrivalsMs: [150], currentDelayMs: 0 }
  ])
  const a = rows.find((r) => r.id === 'a')
  const b = rows.find((r) => r.id === 'b')
  assert.equal(b.proposedMs, 0)
  assert.equal(a.proposedMs, 49)
  assert.equal(a.repeatSpreadMs, 2)
})

test('proposeDelays: accounts for an existing 200 ms delay', () => {
  // b already has 200 ms applied and is heard 150 ms after a, so b is
  // intrinsically 50 ms earlier than a: a becomes 0, b drops to 50.
  const { rows, spreadBeforeMs } = proposeDelays([
    { id: 'a', arrivalsMs: [100], currentDelayMs: 0 },
    { id: 'b', arrivalsMs: [250], currentDelayMs: 200 }
  ])
  assert.equal(spreadBeforeMs, 150)
  assert.equal(rows.find((r) => r.id === 'a').proposedMs, 0)
  const b = rows.find((r) => r.id === 'b')
  assert.equal(b.proposedMs, 50)
  assert.equal(b.changeMs, -150)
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
  assert.equal(clamped.rows.find((r) => r.id === 'x').proposedMs, 5000)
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
  const wav = parseWav(renderSignal('maaling'))
  assert.equal(wav.sampleRate, 16000)
  assert.equal(wav.samples.length, 60 * 16000)
  const peak = wav.samples.reduce((m, v) => Math.max(m, Math.abs(v)), 0)
  assert.ok(peak > 0.3 && peak <= 1)
})

test('end to end: recovers per-player offsets from a noisy, echoing recording', () => {
  const wav = parseWav(renderSignal('maaling'))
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
  assert.equal(rows.find((r) => r.id === 'b').proposedMs, 0)
  assert.ok(Math.abs(rows.find((r) => r.id === 'a').proposedMs - 62) <= 1)
})
