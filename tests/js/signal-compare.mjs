// Compare the measurement signals at the SAME speaker volume and room noise.
// The noise level is fixed relative to the "noise" (Presis) signal; quieter
// signals therefore see a correspondingly lower SNR. For each condition the
// card's loop is simulated: 2-speaker windows until 4 consistent ones or the
// timeout, then the error of the accepted estimate.
//   PYTHON=<python with numpy> node tests/js/signal-compare.mjs
import { WORK_RATE, aggregate, expectedPosition, measureWindowAt, prepareReference, rejectReason } from '../../custom_components/sendspin_sync/frontend/sync-math.js'
import { NOISES, REC_RATE, SIGNAL_INFO, micWindow, renderSignal, rms, roomTaps } from './noise-sim.mjs'

export function compare({ signals = ['noise', 'soft', 'musical', 'pad'], snrs = [10, 0, -10, -20], noises = Object.keys(NOISES), timeoutSec = 30, log = console.log } = {}) {
  const ref0 = renderSignal('noise')
  const level0 = rms(ref0.samples)
  const out = []
  for (const name of signals) {
    const wav = name === 'noise' ? ref0 : renderSignal(name)
    const info = SIGNAL_INFO[name]
    const refWork = prepareReference(wav)
    const offsetDb = 20 * Math.log10(rms(wav.samples) / level0)
    for (const noise of noises) {
      for (const snr of snrs) {
        const truth = 1.7234
        const arrivals = []
        let t = 6
        let windows = 0
        let rejected = 0
        let agg = { quality: 'poor' }
        while (t < 6 + timeoutSec) {
          const y = micWindow({
            ref: wav.samples, refRate: wav.sampleRate, arrivalSec: truth, t0: t, len: Math.round(info.window * REC_RATE),
            taps: roomTaps(5), noise, snrDb: snr + offsetDb, seed: 1000 + windows + Math.round(snr * 13)
          })
          const m = measureWindowAt(refWork, y, REC_RATE, t, expectedPosition(t, truth * 1000 + 1500, refWork.length), 4 * WORK_RATE, info.band)
          windows++
          if (rejectReason(m)) rejected++
          else arrivals.push(m.arrivalMs)
          agg = aggregate(arrivals)
          t += info.window + 0.1
          if (agg.quality === 'good') break
        }
        const err = agg.estimateMs === null ? null : Math.abs(agg.estimateMs - truth * 1000)
        const accepted = agg.quality !== 'poor'
        out.push({ name, noise, snr, accepted, quality: agg.quality, err, windows, rejected, seconds: 1 + (t - 6) })
      }
    }
    log(`${name}: level ${offsetDb.toFixed(1)} dB vs Presis, band ${info.band.join('-')} Hz, window ${info.window} s`)
  }
  return out
}

if (import.meta.url === `file://${process.argv[1]}`) {
  const rows = compare()
  const snrs = [...new Set(rows.map((r) => r.snr))]
  console.log('\n| signal | noise | ' + snrs.map((s) => `${s} dB`).join(' | ') + ' |')
  console.log('|---|---|' + snrs.map(() => '---').join('|') + '|')
  for (const name of [...new Set(rows.map((r) => r.name))]) {
    for (const noise of [...new Set(rows.map((r) => r.noise))]) {
      const cells = snrs.map((s) => {
        const r = rows.find((x) => x.name === name && x.noise === noise && x.snr === s)
        return r.accepted ? `${r.quality} ${r.err.toFixed(2)} ms, ${r.seconds.toFixed(0)} s` : `rejected (${r.rejected}/${r.windows})`
      })
      console.log(`| ${name} | ${noise} | ${cells.join(' | ')} |`)
    }
  }
}
