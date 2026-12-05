// End-to-end simulation of the room-to-room calibration: one continuous
// group stream, speakers measured one after another while the user walks,
// phone clock drift, phone input latency, per-window jitter, different
// distances, room echo and background noise. Also chaining of sessions.
import { test } from 'node:test'
import assert from 'node:assert/strict'

import {
  WORK_RATE,
  aggregate,
  expectedPosition,
  fitDrift,
  measureWindowAt,
  prepareReference,
  proposeFromLatencies,
  rejectReason,
  solveSessions,
  unwrapArrival
} from '../../custom_components/sendspin_sync/frontend/sync-math.js'
import { REC_RATE, micWindow, rng, roomTaps } from './noise-sim.mjs'
import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import path from 'node:path'
import { parseWav } from '../../custom_components/sendspin_sync/frontend/sync-math.js'

const here = path.dirname(fileURLToPath(import.meta.url))
const pkgDir = path.resolve(here, '../../custom_components/sendspin_sync')
function renderNoise(seconds) {
  const out = execFileSync(
    'python3',
    ['-c', `import sys; sys.path.insert(0, ${JSON.stringify(pkgDir)}); from core import signals; sys.stdout.buffer.write(signals.render_noise(${seconds}, use_numpy=False))`],
    { maxBuffer: 64 * 1024 * 1024 }
  )
  return parseWav(out.buffer.slice(out.byteOffset, out.byteOffset + out.byteLength))
}

const SOUND_MS_PER_M = 2.915
const WINDOW_SEC = 2

/**
 * Simulate one walk session.
 * speakers: [{id, latencyMs, delayMs, distM, noise, snrDb, startSec}]
 * Arrival of reference position 0 on the phone clock, seen from a window at t0:
 *   S0 + L - d + dist/c + inputLatency + drift * t0  (+ jitter per window)
 */
function runSession(wav, refWork, speakers, { driftPpm, inputLatencyMs, jitterMs, streamStartSec, seed }) {
  const r = rng(seed)
  const periodMs = (wav.samples.length / wav.sampleRate) * 1000
  const periodSamples = refWork.length
  const windows = []
  const rejected = []
  let anchor = null // last accepted arrival, for the local search
  for (const sp of speakers) {
    for (let w = 0; w < 6; w++) {
      const t0 = sp.startSec + w * (WINDOW_SEC + 0.3)
      const serverArrivalMs = streamStartSec * 1000 + sp.latencyMs - sp.delayMs + sp.distM * SOUND_MS_PER_M
      // phone clock = server clock * (1 + drift) + offset: the arrival of reference
      // position 0, seen from a window at phone time t0, moves by drift * t0
      const truthArrivalMs = serverArrivalMs + inputLatencyMs + (driftPpm / 1e6) * t0 * 1000 + (r() - 0.5) * 2 * jitterMs
      const y = micWindow({
        ref: wav.samples, refRate: wav.sampleRate, arrivalSec: truthArrivalMs / 1000, t0,
        len: WINDOW_SEC * REC_RATE, taps: roomTaps(sp.room ?? 7), noise: sp.noise, snrDb: sp.snrDb, seed: seed * 100 + windows.length + rejected.length
      })
      // before the first lock we only know roughly when the stream started
      const guess = anchor ?? (streamStartSec + 0.8) * 1000
      const m = measureWindowAt(refWork, y, REC_RATE, t0, expectedPosition(t0, guess, periodSamples), (anchor ? 1.5 : 4) * WORK_RATE)
      if (rejectReason(m)) {
        rejected.push(m)
        continue
      }
      const arrivalMs = unwrapArrival(m.arrivalMs, guess, periodMs)
      anchor = arrivalMs
      windows.push({ id: sp.id, tSec: t0, arrivalMs })
    }
  }
  // per speaker robust inliers, then the drift fit over all of them
  const kept = []
  const quality = {}
  for (const sp of speakers) {
    const ws = windows.filter((w) => w.id === sp.id)
    const agg = aggregate(ws.map((w) => w.arrivalMs - 0)) // drift within one speaker's 13 s is < 1 ms
    quality[sp.id] = agg.quality
    if (agg.quality === 'poor') continue
    const tol = Math.max(2.5, 3 * 1.4826 * (agg.mad ?? 0))
    kept.push(...ws.filter((w) => Math.abs(w.arrivalMs - agg.estimateMs) <= tol + 1))
  }
  const fit = fitDrift(kept)
  const results = speakers
    .filter((sp) => fit.latencyMs[sp.id] !== undefined)
    .map((sp) => ({ target_id: sp.id, intrinsic_ms: fit.latencyMs[sp.id] + sp.delayMs }))
  return { results, fit, quality, rejected: rejected.length, accepted: windows.length }
}

test('walk: three speakers measured one at a time, drift and noise', { timeout: 300_000 }, () => {
  const wav = renderNoise(60)
  const refWork = prepareReference(wav)
  const speakers = [
    { id: 'kitchen', latencyMs: 35, delayMs: 0, distM: 1.0, noise: 'babble', snrDb: 0, startSec: 8, room: 3 },
    { id: 'office', latencyMs: 96.7, delayMs: 200, distM: 1.3, noise: 'tv', snrDb: -10, startSec: 45, room: 5 },
    { id: 'kids', latencyMs: 12, delayMs: 0, distM: 0.8, noise: 'music', snrDb: -10, startSec: 85, room: 9 }
  ]
  const rows = []
  for (const [driftPpm, jitterMs] of [[0, 0], [60, 0.3], [-120, 0.5]]) {
    const s = runSession(wav, refWork, speakers, { driftPpm, inputLatencyMs: 41, jitterMs, streamStartSec: 3.2, seed: 7 + driftPpm })
    const latency = Object.fromEntries(s.results.map((x) => [x.target_id, x.intrinsic_ms]))
    const proposal = proposeFromLatencies(latency, speakers.map((x) => x.id))
    // truth: device latency plus sound travel at the measuring distance
    const truthLatency = Object.fromEntries(speakers.map((x) => [x.id, x.latencyMs + x.distM * SOUND_MS_PER_M]))
    const truth = proposeFromLatencies(truthLatency, speakers.map((x) => x.id))
    for (const sp of speakers) {
      const err = Math.abs(proposal[sp.id] - truth[sp.id])
      rows.push(`drift ${driftPpm} ppm, jitter ${jitterMs} ms: ${sp.id} proposed ${proposal[sp.id]} ms, truth ${truth[sp.id]} ms, error ${err} ms (${s.quality[sp.id]})`)
      assert.ok(err <= 2, `${sp.id} error ${err} ms`)
    }
    assert.ok(Math.abs(s.fit.ratePpm - driftPpm) < 20, `drift estimate ${s.fit.ratePpm} vs ${driftPpm}`)
    rows.push(`  estimated drift ${s.fit.ratePpm.toFixed(1)} ppm, fit residual ${s.fit.residualMs.toFixed(2)} ms, windows kept ${s.accepted}/${s.accepted + s.rejected}`)
  }
  console.log('\n' + rows.join('\n'))
})

test('walk: a speaker that cannot be heard gets no proposal', { timeout: 300_000 }, () => {
  const wav = renderNoise(60)
  const refWork = prepareReference(wav)
  const s = runSession(wav, refWork, [
    { id: 'a', latencyMs: 20, delayMs: 0, distM: 1, noise: 'babble', snrDb: 0, startSec: 8 },
    { id: 'b', latencyMs: 60, delayMs: 0, distM: 1, noise: 'babble', snrDb: -35, startSec: 30 }
  ], { driftPpm: 40, inputLatencyMs: 30, jitterMs: 0.2, streamStartSec: 2, seed: 3 })
  assert.equal(s.quality.b, 'poor')
  assert.deepEqual(s.results.map((x) => x.target_id), ['a'])
})

test('sessions chain through a shared speaker; separate ones are not mixed', () => {
  // session 1: kitchen and office; session 2 (other day, other phone latency): office and kids
  const sessions = [
    { id: 's1', ts: 1, results: [{ target_id: 'kitchen', intrinsic_ms: 1000 + 37.9 }, { target_id: 'office', intrinsic_ms: 1000 + 100.5 }] },
    { id: 's2', ts: 2, results: [{ target_id: 'office', intrinsic_ms: 5000 + 100.2 }, { target_id: 'kids', intrinsic_ms: 5000 + 14.3 }] },
    { id: 's3', ts: 3, results: [{ target_id: 'garage', intrinsic_ms: 42 }] }
  ]
  const { latencyMs, component } = solveSessions(sessions)
  const p = proposeFromLatencies(latencyMs, ['kitchen', 'office', 'kids'])
  assert.ok(Math.abs(p.kitchen - 24) <= 1, `kitchen ${p.kitchen}`)
  assert.ok(Math.abs(p.office - 86) <= 1, `office ${p.office}`)
  assert.equal(p.kids, 0)
  assert.notEqual(component.garage, component.kitchen)

  // re-measuring kids later (with office as anchor) replaces its old value
  sessions.push({ id: 's4', ts: 4, results: [{ target_id: 'office', intrinsic_ms: 900 + 100.4 }, { target_id: 'kids', intrinsic_ms: 900 + 20.4 }] })
  const again = proposeFromLatencies(solveSessions(sessions).latencyMs, ['kitchen', 'office', 'kids'])
  assert.ok(Math.abs(again.kitchen - 17.6) <= 1.2, `kitchen ${again.kitchen}`)
  assert.equal(again.kids, 0)
})
