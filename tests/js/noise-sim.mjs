// Synthetic room recordings for the offline robustness tests: the real test
// signal through a simulated room, mixed with babble/child speech, music,
// broadband TV noise or impulsive bursts at a chosen SNR.

import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import path from 'node:path'

import { parseWav, resample } from '../../custom_components/sendspin_sync/frontend/sync-math.js'

export const REC_RATE = 48000

const here = path.dirname(fileURLToPath(import.meta.url))
const pkgDir = path.resolve(here, '../../custom_components/sendspin_sync')

/**
 * Render a served signal. Measurement signals are shortened to `seconds` to keep
 * tests fast. `soft`, `musical` and `pad` need numpy: set PYTHON to an
 * interpreter that has it (Home Assistant always does).
 */
export function renderSignal(name, seconds = 60) {
  const short = ['noise', 'soft', 'musical', 'pad'].includes(name)
  const expr = short ? `signals.render_short(${JSON.stringify(name)}, ${seconds})` : `signals.render(${JSON.stringify(name)})`
  const out = execFileSync(
    process.env.PYTHON || 'python3',
    ['-c', `import sys; sys.path.insert(0, ${JSON.stringify(pkgDir)}); from core import signals; sys.stdout.buffer.write(${expr})`],
    { maxBuffer: 64 * 1024 * 1024 }
  )
  return parseWav(out.buffer.slice(out.byteOffset, out.byteOffset + out.byteLength))
}

/** Correlation band and window length per signal (mirrors core/signals.py SIGNAL_INFO). */
export const SIGNAL_INFO = {
  noise: { band: [1500, 7800], window: 2.0 },
  soft: { band: [400, 4500], window: 4.0 },
  musical: { band: [450, 7800], window: 3.0 },
  pad: { band: [1500, 7800], window: 4.0 }
}

export function rng(seed) {
  let s = seed >>> 0 || 1
  return () => {
    s ^= s << 13
    s ^= s >>> 17
    s ^= s << 5
    return (s >>> 0) / 4294967296
  }
}

const gauss = (r) => Math.sqrt(-2 * Math.log(r() + 1e-12)) * Math.cos(2 * Math.PI * r())

/** Room impulse response as sparse taps: direct sound, early reflections, decaying tail. */
export function roomTaps(seed, { rt60 = 0.4, early = 8, late = 60 } = {}) {
  const r = rng(seed)
  const taps = [{ d: 0, g: 1 }]
  for (let i = 0; i < early; i++) taps.push({ d: 0.003 + r() * 0.037, g: (0.2 + r() * 0.35) * (r() < 0.5 ? -1 : 1) })
  for (let i = 0; i < late; i++) {
    const d = 0.04 + r() * 0.35
    const g = 0.25 * Math.exp((-6.9 * d) / rt60) * (r() < 0.5 ? -1 : 1)
    taps.push({ d, g })
  }
  return taps
}

/** Speaker contribution at the mic for samples [t0, t0+len) (seconds/samples), signal looping. */
export function speakerSegment(ref, refRate, arrivalSec, t0, len, taps) {
  const ref48 = ref._r48 || (ref._r48 = resample(ref, refRate, REC_RATE, 11000))
  const period = ref48.length
  const y = new Float32Array(len)
  for (const { d, g } of taps) {
    const shift = Math.round((arrivalSec + d) * REC_RATE)
    const base = Math.round(t0 * REC_RATE) - shift
    for (let n = 0; n < len; n++) {
      let i = (base + n) % period
      if (i < 0) i += period
      y[n] += g * ref48[i]
    }
  }
  return y
}

function biquadBP(x, fs, f, q) {
  const w0 = (2 * Math.PI * f) / fs
  const alpha = Math.sin(w0) / (2 * q)
  const a0 = 1 + alpha
  const b0 = alpha / a0
  const b2 = -alpha / a0
  const a1 = (-2 * Math.cos(w0)) / a0
  const a2 = (1 - alpha) / a0
  const y = new Float32Array(x.length)
  let x1 = 0, x2 = 0, y1 = 0, y2 = 0
  for (let i = 0; i < x.length; i++) {
    const v = x[i]
    const o = b0 * v + b2 * x2 - a1 * y1 - a2 * y2
    x2 = x1; x1 = v; y2 = y1; y1 = o
    y[i] = o
  }
  return y
}

/** Child-like voice: glottal pulses at 250-400 Hz through moving formants, syllables and pauses. */
function voice(len, r, { shout = false } = {}) {
  const fs = REC_RATE
  const src = new Float32Array(len)
  let phase = 0
  let f0 = 250 + r() * 150
  for (let n = 0; n < len; n++) {
    if (n % 2400 === 0) f0 = Math.max(220, Math.min(450, f0 + (r() - 0.5) * 60))
    phase += f0 / fs
    if (phase >= 1) {
      phase -= 1
      src[n] += 1
    }
    src[n] += 0.05 * gauss(r)
  }
  const out = new Float32Array(len)
  for (const [lo, hi, q] of [[600, 1100, 5], [1600, 3200, 8], [3300, 4800, 10]]) {
    const f = lo + r() * (hi - lo)
    const band = biquadBP(src, fs, f, q)
    for (let n = 0; n < len; n++) out[n] += band[n]
  }
  // syllables ~4 Hz with pauses
  const syl = Math.round(fs / (3 + r() * 3))
  for (let n = 0; n < len; n++) {
    const k = Math.floor(n / syl)
    const on = (k * 7919 + Math.floor(r() * 0)) % 5 !== 0
    const env = on ? Math.sin((Math.PI * (n % syl)) / syl) : 0
    out[n] *= env * (shout ? 3 : 1)
  }
  return out
}

function babble(len, r) {
  const out = new Float32Array(len)
  for (let v = 0; v < 4; v++) {
    const x = voice(len, r, { shout: v === 0 && r() < 0.5 })
    const g = 0.5 + r()
    for (let n = 0; n < len; n++) out[n] += g * x[n]
  }
  return out
}

function music(len, r) {
  const fs = REC_RATE
  const out = new Float32Array(len)
  const step = Math.round(0.5 * fs)
  for (let s0 = 0; s0 < len; s0 += step) {
    const root = 110 * Math.pow(2, Math.floor(r() * 24) / 12)
    const chord = [root, root * 1.26, root * 1.5, root * 2]
    for (const f of chord) {
      for (let h = 1; h <= 10; h++) {
        const amp = 0.3 / h
        const ph = r() * 6.28
        for (let n = s0; n < Math.min(len, s0 + step); n++) out[n] += amp * Math.sin((2 * Math.PI * f * h * n) / fs + ph)
      }
    }
  }
  // kick every 0.5 s, hi-hat every 0.25 s
  for (let s0 = 0; s0 < len; s0 += Math.round(0.25 * fs)) {
    const kick = (s0 / Math.round(0.25 * fs)) % 2 === 0
    for (let n = 0; n < Math.round(0.08 * fs) && s0 + n < len; n++) {
      const t = n / fs
      if (kick) out[s0 + n] += 2 * Math.exp(-t * 30) * Math.sin(2 * Math.PI * 60 * t)
      if (n < Math.round(0.01 * fs)) out[s0 + n] += 0.6 * gauss(r) * Math.exp(-t * 400)
    }
  }
  return out
}

function tv(len, r) {
  // pink-ish broadband noise (Paul Kellet filter) plus a voice
  const out = new Float32Array(len)
  let b0 = 0, b1 = 0, b2 = 0
  for (let n = 0; n < len; n++) {
    const w = gauss(r)
    b0 = 0.99765 * b0 + w * 0.099046
    b1 = 0.963 * b1 + w * 0.2965164
    b2 = 0.57 * b2 + w * 1.0526913
    out[n] = b0 + b1 + b2 + w * 0.1848
  }
  const v = voice(len, r)
  for (let n = 0; n < len; n++) out[n] += 2 * v[n]
  return out
}

function impulsive(len, r) {
  const fs = REC_RATE
  const out = babble(len, r)
  for (let i = 0; i < out.length; i++) out[i] *= 0.15
  const bursts = 1 + Math.floor(r() * 3)
  for (let b = 0; b < bursts; b++) {
    const start = Math.floor(r() * (len - 0.1 * fs))
    const dur = Math.round((0.02 + r() * 0.08) * fs)
    for (let n = 0; n < dur; n++) out[start + n] += 25 * gauss(r) * Math.exp((-n / dur) * 3)
  }
  return out
}

/** Fan, running water or a vacuum cleaner: broadband noise with full energy inside the signal band. */
function fan(len, r) {
  const out = new Float32Array(len)
  let lp = 0
  for (let n = 0; n < len; n++) {
    const w = gauss(r)
    lp = 0.7 * lp + 0.3 * w // gentle roll-off above ~5 kHz
    out[n] = 0.6 * w + lp
  }
  return out
}

export const NOISES = { babble, music, tv, impulsive, fan }

export const rms = (x) => Math.sqrt(x.reduce((a, v) => a + v * v, 0) / x.length)

/**
 * Mic recording of one window: speaker (through the room) plus noise at
 * `snrDb` (broadband RMS ratio at the mic, signal vs noise) plus a little
 * sensor noise. Peak-normalised below clipping like an automatic recording.
 */
export function micWindow({ ref, refRate, arrivalSec, t0, len, taps, noise, snrDb, seed }) {
  const r = rng(seed)
  const s = speakerSegment(ref, refRate, arrivalSec, t0, len, taps)
  const nz = NOISES[noise](len, r)
  const gain = rms(s) / (rms(nz) * Math.pow(10, snrDb / 20))
  const y = new Float32Array(len)
  let peak = 0
  for (let n = 0; n < len; n++) {
    y[n] = s[n] + gain * nz[n] + 1e-4 * gauss(r)
    peak = Math.max(peak, Math.abs(y[n]))
  }
  const norm = peak > 0.9 ? 0.9 / peak : 0.3
  for (let n = 0; n < len; n++) y[n] *= norm
  return y
}
