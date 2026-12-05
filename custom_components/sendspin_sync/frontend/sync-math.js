// Signal processing and delay math for the Sendspin Sync calibration card.
// Pure functions, no DOM: unit tested with `node --test`.

export const WORK_RATE = 8000
export const WORK_CUTOFF = 3600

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
  for (let n = 0; n < outLen; n++) {
    const t = n * step
    const center = Math.floor(t)
    let acc = 0
    const lo = Math.max(0, center - half + 1)
    const hi = Math.min(x.length - 1, center + half)
    for (let j = lo; j <= hi; j++) {
      const d = t - j
      const arg = 2 * fc * d
      const sinc = arg === 0 ? 1 : Math.sin(Math.PI * arg) / (Math.PI * arg)
      const w = 0.42 + 0.5 * Math.cos((Math.PI * d) / half) + 0.08 * Math.cos((2 * Math.PI * d) / half)
      acc += x[j] * 2 * fc * sinc * w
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

/**
 * Locates where a short recording window sits inside the long reference.
 * Reference and windows must be at the same sample rate (`fs`).
 */
export class Correlator {
  constructor(reference, fs, maxWindowLen) {
    this.fs = fs
    this.refLen = reference.length
    this.n = nextPow2(reference.length + maxWindowLen)
    this.re = new Float64Array(this.n)
    this.im = new Float64Array(this.n)
    this.re.set(reference)
    fft(this.re, this.im)
  }

  /**
   * @returns {{lag:number, confidence:number}} lag in samples such that
   * window[i] ~ reference[i + lag], and peak / strongest other peak.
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
    // corr[k] = sum_i ref[i + k] * win[i]  <=>  IFFT(REF * conj(WIN))
    for (let k = 0; k < n; k++) {
      const ar = this.re[k]
      const ai = this.im[k]
      const br = wr[k]
      const bi = -wi[k]
      wr[k] = ar * br - ai * bi
      wi[k] = ar * bi + ai * br
    }
    fft(wr, wi, true)
    const last = Math.max(0, this.refLen - window.length)
    let best = 0
    let bestVal = -1
    for (let k = 0; k <= last; k++) {
      const v = Math.abs(wr[k])
      if (v > bestVal) {
        bestVal = v
        best = k
      }
    }
    const exclusion = Math.round(0.02 * this.fs)
    let second = 0
    for (let k = 0; k <= last; k++) {
      if (Math.abs(k - best) <= exclusion) continue
      const v = Math.abs(wr[k])
      if (v > second) second = v
    }
    let lag = best
    if (best > 0 && best < last) {
      const a = Math.abs(wr[best - 1])
      const b = bestVal
      const c = Math.abs(wr[best + 1])
      const denom = a - 2 * b + c
      if (denom !== 0) lag = best + (0.5 * (a - c)) / denom
    }
    return { lag, confidence: second > 0 ? bestVal / second : Infinity }
  }
}

/** Prepares the reference WAV for correlation at the working rate. */
export function prepareReference(wav) {
  return resample(wav.samples, wav.sampleRate, WORK_RATE, WORK_CUTOFF)
}

/**
 * Measures one recording window.
 * @param recording Float32Array at `recRate`, continuous for the whole session
 * @param startSample first sample of the window (recording clock)
 * @param length window length in samples
 * @returns arrival offset (ms, recording clock) of reference position 0
 */
export function measureWindow(correlator, recording, recRate, startSample, length) {
  const segment = recording.subarray(startSample, startSample + length)
  const work = resample(segment, recRate, WORK_RATE, WORK_CUTOFF)
  const { lag, confidence } = correlator.locate(work)
  const startSec = startSample / recRate
  return { arrivalMs: (startSec - lag / WORK_RATE) * 1000, confidence }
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
 * Keep only trustworthy windows.
 * @param windows [{id, arrivalMs, confidence, rms}]
 * @returns {{arrivals: Object<string, number[]>, rejected: Array}}
 */
export function selectArrivals(windows, { minConfidence = 1.5, minRms = 0.002, periodMs = 0 } = {}) {
  const arrivals = {}
  const rejected = []
  let reference = null
  for (const w of windows) {
    if (!(w.confidence >= minConfidence) || !(w.rms >= minRms)) {
      rejected.push({ ...w, reason: w.rms >= minRms ? 'low_confidence' : 'too_quiet' })
      continue
    }
    if (reference === null) reference = w.arrivalMs
    ;(arrivals[w.id] ||= []).push(unwrapArrival(w.arrivalMs, reference, periodMs))
  }
  return { arrivals, rejected }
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
    const arrivalMs = mean(m.arrivalsMs)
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
