// Signal processing and delay math for the Sendspin Sync calibration card.
// Pure functions, no DOM: unit tested with `node --test`.

// Working rate and band of the matched filter. The measurement signal is
// noise band-limited to 1.5-8 kHz: above most TV, music and voice energy.
export const WORK_RATE = 16000
export const WORK_CUTOFF = 7900
export const BAND = [1500, 7800]

/** Parse a PCM16 WAV (first channel) into Float32 samples. */
export function parseWav(buffer) {
  const view = new DataView(buffer)
  const tag = (o) => String.fromCharCode(view.getUint8(o), view.getUint8(o + 1), view.getUint8(o + 2), view.getUint8(o + 3))
  if (tag(0) !== 'RIFF' || tag(8) !== 'WAVE') throw new Error('not a WAV file')
  let offset = 12
  let channels = 1
  let sampleRate = 0
  let bits = 16
  while (offset + 8 <= view.byteLength) {
    const id = tag(offset)
    const size = view.getUint32(offset + 4, true)
    const body = offset + 8
    if (id === 'fmt ') {
      channels = view.getUint16(body + 2, true)
      sampleRate = view.getUint32(body + 4, true)
      bits = view.getUint16(body + 14, true)
    } else if (id === 'data') {
      if (bits !== 16) throw new Error('only PCM16 is supported')
      const frames = Math.floor(size / (2 * channels))
      const samples = new Float32Array(frames)
      for (let i = 0; i < frames; i++) samples[i] = view.getInt16(body + i * 2 * channels, true) / 32768
      return { sampleRate, samples }
    }
    offset = body + size + (size % 2)
  }
  throw new Error('WAV has no data chunk')
}

/** Band-limited (windowed sinc) resampling, works for any rate ratio. */
export function resample(x, fsIn, fsOut, cutoff, zeroCrossings = 8) {
  const fc = Math.min(cutoff, fsIn / 2, fsOut / 2) / fsIn // normalised to input rate
  const half = Math.ceil(zeroCrossings / (2 * fc))
  const outLen = Math.floor(((x.length - 1) * fsOut) / fsIn) + 1
  const y = new Float32Array(outLen)
  const step = fsIn / fsOut
  const kernel = (d) => {
    const arg = 2 * fc * d
    const sinc = arg === 0 ? 1 : Math.sin(Math.PI * arg) / (Math.PI * arg)
    const w = 0.42 + 0.5 * Math.cos((Math.PI * d) / half) + 0.08 * Math.cos((2 * Math.PI * d) / half)
    return 2 * fc * sinc * w
  }
  // rational ratio with few phases (24k->16k: 2, 48k->16k: 1, 44.1k->16k: 160):
  // precompute the taps per phase instead of evaluating sin/cos per tap
  const gcd = (a, b) => (b ? gcd(b, a % b) : a)
  const g = Number.isInteger(fsIn) && Number.isInteger(fsOut) ? gcd(fsIn, fsOut) : 0
  const phases = g ? fsOut / g : 0
  const taps = 2 * half
  let table = null
  if (phases && phases <= 4096) {
    table = new Float32Array(phases * taps)
    for (let ph = 0; ph < phases; ph++) {
      const t = ph * step
      const frac = t - Math.floor(t)
      for (let j = 0; j < taps; j++) table[ph * taps + j] = kernel(frac - (j - half + 1))
    }
  }
  for (let n = 0; n < outLen; n++) {
    const t = n * step
    const center = Math.floor(t)
    let acc = 0
    if (table) {
      const base = (n % phases) * taps
      const j0 = center - half + 1
      const lo = Math.max(0, j0)
      const hi = Math.min(x.length - 1, center + half)
      for (let j = lo; j <= hi; j++) acc += x[j] * table[base + (j - j0)]
    } else {
      const lo = Math.max(0, center - half + 1)
      const hi = Math.min(x.length - 1, center + half)
      for (let j = lo; j <= hi; j++) acc += x[j] * kernel(t - j)
    }
    y[n] = acc
  }
  return y
}

export function nextPow2(n) {
  let p = 1
  while (p < n) p <<= 1
  return p
}

/** In-place iterative radix-2 FFT. `inverse` scales by 1/N. */
export function fft(re, im, inverse = false) {
  const n = re.length
  for (let i = 1, j = 0; i < n; i++) {
    let bit = n >> 1
    for (; j & bit; bit >>= 1) j ^= bit
    j ^= bit
    if (i < j) {
      let t = re[i]; re[i] = re[j]; re[j] = t
      t = im[i]; im[i] = im[j]; im[j] = t
    }
  }
  for (let len = 2; len <= n; len <<= 1) {
    const ang = ((inverse ? 2 : -2) * Math.PI) / len
    const wr = Math.cos(ang)
    const wi = Math.sin(ang)
    const halfLen = len >> 1
    for (let i = 0; i < n; i += len) {
      let cr = 1
      let ci = 0
      for (let k = 0; k < halfLen; k++) {
        const a = i + k
        const b = a + halfLen
        const xr = re[b] * cr - im[b] * ci
        const xi = re[b] * ci + im[b] * cr
        re[b] = re[a] - xr
        im[b] = im[a] - xi
        re[a] += xr
        im[a] += xi
        const ncr = cr * wr - ci * wi
        ci = cr * wi + ci * wr
        cr = ncr
      }
    }
  }
  if (inverse) {
    for (let i = 0; i < n; i++) {
      re[i] /= n
      im[i] /= n
    }
  }
}


const median = (xs) => {
  const s = [...xs].sort((a, b) => a - b)
  const m = s.length >> 1
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2
}

/**
 * Matched filter against the (looping) reference signal.
 *
 * The cross-spectrum is limited to BAND (zero-phase band-pass, so no delay
 * bias), partially whitened (PHAT-beta: sharper peaks, less weight on loud
 * narrow-band interference such as music tones) and kept one-sided, so the
 * inverse FFT is the analytic correlation and its magnitude the envelope.
 */
export class Correlator {
  constructor(reference, fs, maxWindowLen, { band = BAND, beta = 0.7, circular = true } = {}) {
    this.fs = fs
    this.circular = circular
    this.period = reference.length
    // lags that can be reported: all of them for a looping reference, only
    // full overlaps for a slice of it
    this.validLags = circular ? reference.length : Math.max(1, reference.length - maxWindowLen + 1)
    this.beta = beta
    // circular extension: a window may straddle the loop point
    const ext = new Float64Array(reference.length + (circular ? maxWindowLen : 0))
    ext.set(reference)
    if (circular) ext.set(reference.subarray(0, Math.min(maxWindowLen, reference.length)), reference.length)
    this.n = nextPow2(ext.length + maxWindowLen)
    this.re = new Float64Array(this.n)
    this.im = new Float64Array(this.n)
    this.re.set(ext)
    fft(this.re, this.im)
    this.kLo = Math.max(1, Math.ceil((band[0] * this.n) / fs))
    this.kHi = Math.min(this.n / 2 - 1, Math.floor((band[1] * this.n) / fs))
  }

  /**
   * @returns {{lag:number, psr:number, pnr:number, bandPower:number}}
   *   lag: reference position (samples) at the window start, in [0, period)
   *   psr: envelope peak / strongest peak outside +-60 ms (echoes live inside)
   *   pnr: envelope peak / median envelope (detection statistic)
   *   bandPower: in-band power of the window (for level and SNR display)
   */
  locate(window) {
    const n = this.n
    const wr = new Float64Array(n)
    const wi = new Float64Array(n)
    let mean = 0
    for (let i = 0; i < window.length; i++) mean += window[i]
    mean /= window.length || 1
    for (let i = 0; i < window.length; i++) wr[i] = window[i] - mean
    fft(wr, wi)
    let bandPower = 0
    const xr = new Float64Array(n)
    const xi = new Float64Array(n)
    for (let k = this.kLo; k <= this.kHi; k++) {
      const br = wr[k]
      const bi = wi[k]
      bandPower += br * br + bi * bi
      // REF * conj(WIN)
      const cr = this.re[k] * br + this.im[k] * bi
      const ci = this.im[k] * br - this.re[k] * bi
      const mag = Math.hypot(cr, ci)
      const w = mag > 0 ? 1 / Math.pow(mag, this.beta) : 0
      xr[k] = cr * w
      xi[k] = ci * w
    }
    bandPower = (2 * bandPower) / (n * Math.max(1, window.length))
    fft(xr, xi, true)
    const period = this.period
    const valid = this.validLags
    const env = new Float64Array(valid)
    let best = 0
    let bestVal = -1
    for (let k = 0; k < valid; k++) {
      const v = Math.hypot(xr[k], xi[k])
      env[k] = v
      if (v > bestVal) {
        bestVal = v
        best = k
      }
    }
    const exclusion = Math.round(0.06 * this.fs)
    let second = 0
    const sample = []
    for (let k = 0; k < valid; k++) {
      let d = Math.abs(k - best)
      if (this.circular) d = Math.min(d, period - d)
      if (k % 13 === 0) sample.push(env[k])
      if (d <= exclusion) continue
      if (env[k] > second) second = env[k]
    }
    const noise = median(sample) || 1e-12
    const a = this.circular ? env[(best - 1 + period) % period] : env[Math.max(0, best - 1)]
    const c = this.circular ? env[(best + 1) % period] : env[Math.min(valid - 1, best + 1)]
    const denom = a - 2 * bestVal + c
    const lag = denom !== 0 ? best + (0.5 * (a - c)) / denom : best
    return {
      lag: this.circular ? (lag + period) % period : lag,
      psr: second > 0 ? bestVal / second : Infinity,
      pnr: bestVal / noise,
      bandPower
    }
  }
}

/** Prepares the reference WAV for correlation at the working rate. */
export function prepareReference(wav) {
  return resample(wav.samples, wav.sampleRate, WORK_RATE, WORK_CUTOFF)
}

/** One-pole-pair high-pass (RBJ biquad), used for level statistics only. */
function highpass(x, fs, freq) {
  const w0 = (2 * Math.PI * freq) / fs
  const alpha = Math.sin(w0) / Math.SQRT2
  const cos = Math.cos(w0)
  const a0 = 1 + alpha
  const b0 = (1 + cos) / 2 / a0
  const b1 = -(1 + cos) / a0
  const b2 = (1 + cos) / 2 / a0
  const a1 = (-2 * cos) / a0
  const a2 = (1 - alpha) / a0
  const y = new Float32Array(x.length)
  let x1 = 0, x2 = 0, y1 = 0, y2 = 0
  for (let i = 0; i < x.length; i++) {
    const v = x[i]
    const out = b0 * v + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
    x2 = x1; x1 = v; y2 = y1; y1 = out
    y[i] = out
  }
  return y
}

export const GATE_FRAME_MS = 10
export const GATE_RATIO = 8

/**
 * Prepare a raw recording segment: resample to the working rate and cut out
 * impulsive frames (shouts, bangs, clatter) whose in-band energy is far above
 * the window's median, so they cannot dominate the matched filter.
 */
export function conditionWindow(segment, recRate, band = BAND) {
  let clipped = 0
  for (let i = 0; i < segment.length; i++) if (Math.abs(segment[i]) >= 0.985) clipped++
  const work = resample(segment, recRate, WORK_RATE, WORK_CUTOFF)
  const hp = highpass(work, WORK_RATE, band[0])
  const frame = Math.round((GATE_FRAME_MS / 1000) * WORK_RATE)
  const frames = Math.floor(work.length / frame)
  const energy = new Float64Array(frames)
  for (let f = 0; f < frames; f++) {
    let e = 0
    for (let i = f * frame; i < (f + 1) * frame; i++) e += hp[i] * hp[i]
    energy[f] = e / frame
  }
  const med = median(Array.from(energy)) || 1e-20
  let gated = 0
  const cut = new Uint8Array(frames)
  for (let f = 0; f < frames; f++) {
    if (energy[f] > GATE_RATIO * med) {
      for (let g = Math.max(0, f - 1); g <= Math.min(frames - 1, f + 1); g++) cut[g] = 1
    }
  }
  for (let f = 0; f < frames; f++) {
    if (!cut[f]) continue
    gated++
    work.fill(0, f * frame, (f + 1) * frame)
  }
  return {
    work,
    clipFraction: clipped / Math.max(1, segment.length),
    gatedFraction: gated / Math.max(1, frames)
  }
}

/**
 * Measures one recording window.
 * @param segment Float32Array at `recRate` (the window only)
 * @param startSec window start on the recording clock
 * @returns arrival offset (ms, recording clock) of reference position 0, modulo the loop
 */
export function measureWindow(correlator, segment, recRate, startSec) {
  const { work, clipFraction, gatedFraction } = conditionWindow(segment, recRate)
  const { lag, psr, pnr, bandPower } = correlator.locate(work)
  return {
    arrivalMs: (startSec - lag / WORK_RATE) * 1000,
    psr,
    pnr,
    clipFraction,
    gatedFraction,
    bandDb: 10 * Math.log10(bandPower + 1e-20)
  }
}

/** In-band (BAND) level of a recording segment, dB relative to full scale. */
export function bandLevelDb(segment, recRate, band = BAND) {
  const work = resample(segment, recRate, WORK_RATE, WORK_CUTOFF)
  const n = nextPow2(work.length)
  const re = new Float64Array(n)
  const im = new Float64Array(n)
  re.set(work)
  fft(re, im)
  let p = 0
  const kLo = Math.ceil((band[0] * n) / WORK_RATE)
  const kHi = Math.floor((band[1] * n) / WORK_RATE)
  for (let k = kLo; k <= kHi; k++) p += re[k] * re[k] + im[k] * im[k]
  return 10 * Math.log10((2 * p) / (n * Math.max(1, work.length)) + 1e-20)
}

export const THRESHOLDS = {
  minPnr: 8,
  minPsr: 1.6,
  maxClipFraction: 0.001,
  maxGatedFraction: 0.5
}

/** Why a window cannot be used, or null when it can. */
export function rejectReason(m, th = THRESHOLDS) {
  if (m.clipFraction > th.maxClipFraction) return 'clipping'
  if (m.gatedFraction > th.maxGatedFraction) return 'impulsive'
  if (!(m.pnr >= th.minPnr) || !(m.psr >= th.minPsr)) return 'low_confidence'
  return null
}

/**
 * Robust per-speaker estimate from accepted windows: median, MAD and the
 * windows within max(2.5 ms, 3 sigma) of the median.
 * quality: good (>= target inliers, MAD <= 1 ms), ok (>= 2, MAD <= 2.5 ms), poor.
 */
export function aggregate(arrivalsMs, { target = 4 } = {}) {
  if (arrivalsMs.length === 0) return { quality: 'poor', inliers: [], n: 0, mad: null, estimateMs: null }
  const med = median(arrivalsMs)
  const mad = median(arrivalsMs.map((x) => Math.abs(x - med)))
  const tol = Math.max(2.5, 3 * 1.4826 * mad)
  const inliers = arrivalsMs.filter((x) => Math.abs(x - med) <= tol)
  const inMad = inliers.length ? median(inliers.map((x) => Math.abs(x - median(inliers)))) : null
  let quality = 'poor'
  if (inliers.length >= target && inMad <= 1) quality = 'good'
  else if (inliers.length >= 2 && inMad <= 2.5) quality = 'ok'
  // a majority of the accepted windows must agree
  if (inliers.length * 2 <= arrivalsMs.length) quality = 'poor'
  return {
    quality,
    inliers,
    n: inliers.length,
    mad: inMad,
    estimateMs: inliers.length ? median(inliers) : null
  }
}

/** A B C C B A: symmetric order so linear clock drift averages out per member. */
export function planSequence(ids) {
  if (ids.length === 0) return []
  return [...ids, ...[...ids].reverse()]
}

const mean = (xs) => xs.reduce((a, b) => a + b, 0) / xs.length

export const MAX_DELAY_MS = 5000

/**
 * The test signal loops (repeat one), so a window can land in a later pass.
 * Bring every arrival to within half a period of the reference arrival.
 */
export function unwrapArrival(arrivalMs, referenceMs, periodMs) {
  if (!periodMs) return arrivalMs
  return arrivalMs - Math.round((arrivalMs - referenceMs) / periodMs) * periodMs
}

/**
 * Delay proposal.
 *
 * Sendspin's output delay is latency compensation: the client schedules audio
 * `delay` ms *earlier* (aiosendspin: play_time = client_time - output_delay),
 * so a larger value makes the player heard earlier. A player measured at
 * arrival_i with compensation current_i would be heard at
 * intrinsic_i = arrival_i + current_i without it. Values cannot be negative,
 * so the earliest player gets 0 and every later player is advanced by how
 * much later it is.
 *
 * A member whose repeated recordings disagree by more than `maxSpreadMs` was
 * probably not heard (another speaker, echo or noise was correlated instead).
 * It is marked unreliable, keeps its current value and does not anchor the
 * others.
 *
 * @param members [{id, arrivalsMs: number[], currentDelayMs}]
 */
export function proposeDelays(members, { maxSpreadMs = 10 } = {}) {
  const measured = members.filter((m) => m.arrivalsMs && m.arrivalsMs.length > 0)
  if (measured.length === 0) return { rows: [], spreadBeforeMs: 0 }
  const rows = measured.map((m) => {
    const arrivalMs = median(m.arrivalsMs)
    const current = m.currentDelayMs ?? 0
    return {
      id: m.id,
      arrivalMs,
      currentDelayMs: current,
      intrinsicMs: arrivalMs + current,
      repeatSpreadMs: m.arrivalsMs.length > 1 ? Math.max(...m.arrivalsMs) - Math.min(...m.arrivalsMs) : 0
    }
  })
  for (const r of rows) r.reliable = r.repeatSpreadMs <= maxSpreadMs
  const reliable = rows.filter((r) => r.reliable)
  const basis = reliable.length ? reliable : rows
  const earliest = Math.min(...basis.map((r) => r.intrinsicMs))
  const firstArrival = Math.min(...basis.map((r) => r.arrivalMs))
  const lastArrival = Math.max(...basis.map((r) => r.arrivalMs))
  for (const r of rows) {
    r.relativeMs = r.arrivalMs - firstArrival
    r.proposedMs = r.reliable
      ? Math.max(0, Math.min(MAX_DELAY_MS, Math.round(r.intrinsicMs - earliest)))
      : r.currentDelayMs
    r.changeMs = r.proposedMs - r.currentDelayMs
  }
  return { rows, reliableCount: reliable.length, spreadBeforeMs: lastArrival - firstArrival }
}


// ---------------------------------------------------------------------------
// Room-to-room calibration
//
// One continuous test signal plays to a sync group (one server timeline for
// all members) while the phone records without a break. The user walks to
// each speaker, which is played alone (the others are turned down). Each
// speaker's arrival on the phone's recording clock, corrected for the drift
// between the phone and the server clock, is its output latency plus a
// constant (the phone's input latency and the stream start), so differences
// between speakers are their latency differences.
// ---------------------------------------------------------------------------

/**
 * Locate a window near an expected reference position (local search, cheap:
 * the FFT covers a few seconds instead of the whole multi-minute signal).
 * @param refWork the reference at WORK_RATE (looping)
 * @param expectedPos expected reference position at the window start (samples)
 * @param halfWidth search +- this many samples
 */
export function locateAround(refWork, work, expectedPos, halfWidth, band = BAND) {
  const period = refWork.length
  const sliceLen = Math.min(period, 2 * halfWidth + work.length)
  const start = Math.round(expectedPos - halfWidth)
  const slice = new Float32Array(sliceLen)
  for (let i = 0; i < sliceLen; i++) {
    let k = (start + i) % period
    if (k < 0) k += period
    slice[i] = refWork[k]
  }
  const corr = new Correlator(slice, WORK_RATE, work.length, { circular: false, band })
  const res = corr.locate(work)
  return { ...res, lag: (((start + res.lag) % period) + period) % period }
}

/**
 * Measure one window against the long reference, near an expected position
 * (or anywhere when expectedPos is null, which is slower).
 * @returns arrival of reference position 0 on the recording clock (ms, modulo the loop)
 */
export function measureWindowAt(refWork, segment, recRate, startSec, expectedPos = null, halfWidth = 4 * WORK_RATE, band = BAND) {
  const { work, clipFraction, gatedFraction } = conditionWindow(segment, recRate, band)
  const res =
    expectedPos === null
      ? new Correlator(refWork, WORK_RATE, work.length, { band }).locate(work)
      : locateAround(refWork, work, expectedPos, halfWidth, band)
  return {
    arrivalMs: (startSec - res.lag / WORK_RATE) * 1000,
    lag: res.lag,
    psr: res.psr,
    pnr: res.pnr,
    clipFraction,
    gatedFraction,
    bandDb: 10 * Math.log10(res.bandPower + 1e-20)
  }
}

/** Reference position (samples) expected at recording time tSec, given a known arrival. */
export function expectedPosition(tSec, arrivalMs, periodSamples) {
  const pos = (tSec - arrivalMs / 1000) * WORK_RATE
  return ((pos % periodSamples) + periodSamples) % periodSamples
}

/**
 * Least-squares fit of arrival = latency_i + rate * t, with one latency per
 * speaker and one common clock rate (phone vs server drift). Speakers are
 * measured at different times during the walk, so without this a 50 ppm
 * phone clock would add 5 ms per 100 s.
 * @param windows [{id, tSec, arrivalMs}] (accepted, unwrapped)
 * @returns {{latencyMs: Object<string, number>, ratePpm: number, residualMs: number}}
 *   latencyMs at t = 0 of the recording
 */
export function fitDrift(windows, { maxPpm = 300 } = {}) {
  const byId = {}
  for (const w of windows) (byId[w.id] ||= []).push(w)
  let num = 0
  let den = 0
  const means = {}
  for (const [id, ws] of Object.entries(byId)) {
    const tm = ws.reduce((a, w) => a + w.tSec, 0) / ws.length
    const am = ws.reduce((a, w) => a + w.arrivalMs, 0) / ws.length
    means[id] = { tm, am }
    for (const w of ws) {
      num += (w.tSec - tm) * (w.arrivalMs - am)
      den += (w.tSec - tm) ** 2
    }
  }
  // ms per second == ppm / 1000
  let rate = den > 1 ? num / den : 0
  rate = Math.max(-maxPpm / 1000, Math.min(maxPpm / 1000, rate))
  const latencyMs = {}
  for (const [id, { tm, am }] of Object.entries(means)) latencyMs[id] = am - rate * tm
  let sq = 0
  for (const w of windows) sq += (w.arrivalMs - latencyMs[w.id] - rate * w.tSec) ** 2
  return { latencyMs, ratePpm: rate * 1000, residualMs: Math.sqrt(sq / Math.max(1, windows.length)) }
}

/**
 * Combine stored sessions into one latency per player.
 *
 * Each session only fixes latencies relative to each other (unknown common
 * offset), so sessions are linked through players measured in both. Least
 * squares over players and per-session offsets (Gauss-Seidel). Only sessions
 * that are the latest for at least one of their players are used, so a
 * re-measured speaker replaces its old value while the old session can still
 * link the others.
 * @param sessions [{id, ts, results: [{target_id, intrinsic_ms}]}]
 * @returns {{latencyMs: Object<string, number>, component: Object<string, number>, used: string[]}}
 *   latencies relative to the earliest player of each connected component
 */
export function solveSessions(sessions) {
  const latest = {}
  for (const s of sessions) {
    for (const r of s.results) {
      if (!latest[r.target_id] || latest[r.target_id].ts < s.ts) latest[r.target_id] = s
    }
  }
  const used = sessions.filter((s) => s.results.some((r) => latest[r.target_id] === s))
  // newest session wins for a player: drop its older results
  const obs = []
  for (const s of used) {
    for (const r of s.results) {
      const newer = latest[r.target_id] !== s
      obs.push({ s: s.id, p: r.target_id, v: r.intrinsic_ms, w: newer ? 0.2 : 1 })
    }
  }
  // connected components (players linked through sessions)
  const parent = {}
  const find = (x) => (parent[x] === x ? x : (parent[x] = find(parent[x])))
  const union = (a, b) => (parent[find(a)] = find(b))
  for (const o of obs) {
    parent['p:' + o.p] ??= 'p:' + o.p
    parent['s:' + o.s] ??= 's:' + o.s
    union('p:' + o.p, 's:' + o.s)
  }
  const x = {}
  const off = {}
  for (const o of obs) {
    x[o.p] ??= 0
    off[o.s] ??= 0
  }
  for (let it = 0; it < 200; it++) {
    const sNum = {}, sDen = {}
    for (const o of obs) {
      sNum[o.s] = (sNum[o.s] || 0) + o.w * (x[o.p] - o.v)
      sDen[o.s] = (sDen[o.s] || 0) + o.w
    }
    for (const s in sNum) off[s] = sNum[s] / sDen[s]
    const pNum = {}, pDen = {}
    for (const o of obs) {
      pNum[o.p] = (pNum[o.p] || 0) + o.w * (o.v + off[o.s])
      pDen[o.p] = (pDen[o.p] || 0) + o.w
    }
    for (const p in pNum) x[p] = pNum[p] / pDen[p]
  }
  const comps = {}
  const component = {}
  for (const p in x) {
    const root = find('p:' + p)
    comps[root] ??= Object.keys(comps).length
    component[p] = comps[root]
  }
  const latencyMs = {}
  for (const c of new Set(Object.values(component))) {
    const members = Object.keys(x).filter((p) => component[p] === c)
    const min = Math.min(...members.map((p) => x[p]))
    for (const p of members) latencyMs[p] = x[p] - min
  }
  return { latencyMs, component, used: used.map((s) => s.id) }
}

/**
 * Proposed delays for the chosen players from their latencies (relative,
 * including the delay that was active when they were measured). The earliest
 * gets 0; later ones get compensation equal to how much later they are.
 */
export function proposeFromLatencies(latencyMs, ids) {
  const known = ids.filter((id) => latencyMs[id] !== undefined)
  if (known.length === 0) return {}
  const min = Math.min(...known.map((id) => latencyMs[id]))
  const out = {}
  for (const id of known) out[id] = Math.max(0, Math.min(MAX_DELAY_MS, Math.round(latencyMs[id] - min)))
  return out
}
