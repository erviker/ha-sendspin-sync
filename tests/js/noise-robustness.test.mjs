// Offline robustness sweep: the real measurement signal through a simulated
// room, mixed with babble/child speech, music, TV noise or impulsive bursts at
// several SNRs. Accepted speaker estimates must be within 5 ms; anything worse
// must be rejected instead. Prints the accuracy/rejection table.
import { test } from 'node:test'
import assert from 'node:assert/strict'

import {
  WORK_RATE,
  aggregate,
  expectedPosition,
  measureWindowAt,
  planSequence,
  prepareReference,
  rejectReason,
  unwrapArrival
} from '../../custom_components/sendspin_sync/frontend/sync-math.js'
import { NOISES, REC_RATE, micWindow, renderSignal, roomTaps } from './noise-sim.mjs'

const SNRS = [10, 0, -10, -20, -30]
const WINDOW_SEC = 2
const ROUNDS = 2 // A B B A A B B A -> 4 windows per speaker
const TRUTH = { a: 1.7234, b: 1.7234 + 0.0617 }

test('noise robustness sweep', { timeout: 600_000 }, () => {
  const wav = renderSignal('noise')
  const periodMs = (wav.samples.length / wav.sampleRate) * 1000
  const refWork = prepareReference(wav)
  const plan = Array.from({ length: ROUNDS }, () => planSequence(['a', 'b'])).flat()
  const rows = []
  let seed = 1
  for (const noise of Object.keys(NOISES)) {
    for (const snr of SNRS) {
      const accepted = { a: [], b: [] }
      let windows = 0
      let kept = 0
      let worstWindowErr = 0
      plan.forEach((id, step) => {
        const t0 = 4 + step * 3.5 + (step >= plan.length / 2 ? 55 : 0) // second round after a loop
        const y = micWindow({
          ref: wav.samples, refRate: wav.sampleRate, arrivalSec: TRUTH[id], t0,
          len: WINDOW_SEC * REC_RATE, taps: roomTaps(id === 'a' ? 11 : 23), noise, snrDb: snr, seed: seed++
        })
        // local search +-4 s around a rough guess, as the card does before its first lock
        const guessMs = TRUTH.a * 1000 + 1500
        const m = measureWindowAt(refWork, y, REC_RATE, t0, expectedPosition(t0, guessMs, refWork.length), 4 * WORK_RATE)
        windows++
        if (rejectReason(m)) return
        kept++
        const arrival = unwrapArrival(m.arrivalMs, TRUTH.a * 1000, periodMs)
        worstWindowErr = Math.max(worstWindowErr, Math.abs(arrival - TRUTH[id] * 1000))
        accepted[id].push(arrival)
      })
      const result = {}
      for (const id of ['a', 'b']) {
        const agg = aggregate(accepted[id])
        const err = agg.estimateMs === null ? null : Math.abs(agg.estimateMs - TRUTH[id] * 1000)
        result[id] = { quality: agg.quality, err }
        if (agg.quality !== 'poor') {
          assert.ok(err <= 5, `${noise} ${snr} dB speaker ${id}: accepted with error ${err} ms`)
        }
      }
      rows.push({ noise, snr, windows, kept, worstWindowErr, result })
    }
  }

  const fmt = (r) => (r.quality === 'poor' ? 'rejected' : `${r.quality} (${r.err.toFixed(2)} ms)`)
  console.log('\n| noise | SNR | windows kept | worst kept window error | speaker A | speaker B |')
  console.log('|---|---|---|---|---|---|')
  for (const r of rows) {
    console.log(`| ${r.noise} | ${r.snr} dB | ${r.kept}/${r.windows} | ${r.kept ? r.worstWindowErr.toFixed(2) + ' ms' : '-'} | ${fmt(r.result.a)} | ${fmt(r.result.b)} |`)
  }

  // The usual situations must still give a result (SNR is broadband at the mic).
  for (const r of rows.filter((x) => x.snr >= 0)) {
    for (const id of ['a', 'b']) assert.notEqual(r.result[id].quality, 'poor', `${r.noise} ${r.snr} dB ${id} rejected`)
  }
})
