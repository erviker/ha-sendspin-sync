"""Deterministic test signals served as 16-bit mono WAV.

``chirp``: a train of short wideband chirps (400-3800 Hz, up or down) with
pseudo-random gaps. Every 2-3 s window is wideband (sharp correlation peak,
sub-ms resolution) and its gap pattern occurs only once in the file, so
cross-correlation has no modulo ambiguity.

``noise``: 6 minutes of pseudo-random noise band-limited to 1.5-8 kHz
(24 kHz WAV), long enough that a room-to-room calibration walk normally
never reaches the loop point. Continuous and aperiodic, so the matched filter gets the full
processing gain of every window, above the band where TV, music and voices
carry most of their energy. Used by the microphone measurement.

``clicks``: an evenly spaced click track (accent every 4th) for listening by
ear in manual mode. Not meant for measurement.
"""

from __future__ import annotations

import hashlib
import io
import math
import random
import struct
import wave

SAMPLE_RATE = 16000
MEASURE_SECONDS = 60
CLICK_SECONDS = 120
MEASURE_SEED = 20261205

SIGNALS = ("noise", "soft", "musical", "pad", "chirp", "clicks")
NOISE_RATE = 24000
NOISE_SECONDS = 360
NOISE_SEED = 20261206
NOISE_BAND = (1500.0, 8000.0)


def _biquad(x: list[float], kind: str, freq: float, rate: int, q: float = 0.7071) -> list[float]:
    """RBJ biquad, in place friendly (returns a new list)."""
    w0 = 2 * math.pi * freq / rate
    alpha = math.sin(w0) / (2 * q)
    cos = math.cos(w0)
    if kind == "lp":
        b0, b1, b2 = (1 - cos) / 2, 1 - cos, (1 - cos) / 2
    else:
        b0, b1, b2 = (1 + cos) / 2, -(1 + cos), (1 + cos) / 2
    a0, a1, a2 = 1 + alpha, -2 * cos, 1 - alpha
    b0, b1, b2, a1, a2 = b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0
    y = [0.0] * len(x)
    x1 = x2 = y1 = y2 = 0.0
    for i, v in enumerate(x):
        out = b0 * v + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        x2, x1, y2, y1 = x1, v, y1, out
        y[i] = out
    return y


def _noise_pcm_numpy(seconds: int, seed: int) -> bytes | None:
    """Fast path (numpy ships with Home Assistant): FFT band mask."""
    try:
        import numpy as np
    except ImportError:
        return None
    n = seconds * NOISE_RATE
    x = np.random.default_rng(seed).standard_normal(n)
    spec = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(n, 1 / NOISE_RATE)
    lo, hi = NOISE_BAND
    edge = 200.0
    mask = np.clip((freqs - (lo - edge)) / edge, 0, 1) * np.clip(((hi + edge) - freqs) / edge, 0, 1)
    y = np.fft.irfft(spec * mask, n)
    y *= 0.18 / np.sqrt(np.mean(y * y))
    fade = int(0.05 * NOISE_RATE)
    env = np.minimum(1.0, np.minimum(np.arange(n) / fade, (n - 1 - np.arange(n)) / fade))
    y = np.clip(y * env, -0.9, 0.9)
    return (y * 32767).astype("<i2").tobytes()


def noise_samples(seconds: int = NOISE_SECONDS, seed: int = NOISE_SEED) -> list[float]:
    """Pure Python fallback (slow for long signals)."""
    rng = random.Random(seed)
    x = [rng.uniform(-1.0, 1.0) for _ in range(seconds * NOISE_RATE)]
    lo, hi = NOISE_BAND
    for _ in range(2):  # 4th order band-pass
        x = _biquad(x, "hp", lo, NOISE_RATE)
        x = _biquad(x, "lp", hi, NOISE_RATE)
    rms = math.sqrt(sum(v * v for v in x) / len(x))
    gain = 0.18 / rms  # about -15 dBFS RMS, crest factor kept by clipping at 0.9
    fade = int(0.05 * NOISE_RATE)
    n = len(x)
    out = []
    for i, v in enumerate(x):
        env = min(1.0, i / fade, (n - 1 - i) / fade)
        out.append(max(-0.9, min(0.9, v * gain * env)))
    return out


def _to_wav(samples: list[float] | bytes, sample_rate: int = SAMPLE_RATE) -> bytes:
    if isinstance(samples, bytes):
        pcm = samples
    else:
        pcm = struct.pack(
            f"<{len(samples)}h", *(int(max(-1.0, min(1.0, s)) * 32767) for s in samples)
        )
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm)
    return buf.getvalue()


def _chirp(out: list[float], start: int, length: int, f0: float, f1: float, amp: float) -> None:
    sr = SAMPLE_RATE
    duration = length / sr
    k = (f1 - f0) / duration
    taper = int(0.005 * sr)
    for n in range(length):
        idx = start + n
        if idx >= len(out):
            return
        t = n / sr
        env = 1.0
        if n < taper:
            env = 0.5 - 0.5 * math.cos(math.pi * n / taper)
        elif n >= length - taper:
            env = 0.5 - 0.5 * math.cos(math.pi * (length - n) / taper)
        out[idx] += amp * env * math.sin(2 * math.pi * (f0 * t + 0.5 * k * t * t))


def measurement_samples(seconds: int = MEASURE_SECONDS, seed: int = MEASURE_SEED) -> list[float]:
    rng = random.Random(seed)
    total = seconds * SAMPLE_RATE
    out = [0.0] * total
    pos = int(0.25 * SAMPLE_RATE)
    while pos < total - SAMPLE_RATE // 4:
        length = int(rng.uniform(0.07, 0.15) * SAMPLE_RATE)
        lo, hi = 400.0, 3800.0
        f0, f1 = (lo, hi) if rng.random() < 0.5 else (hi, lo)
        _chirp(out, pos, length, f0, f1, 0.5)
        pos += length + int(rng.uniform(0.08, 0.42) * SAMPLE_RATE)
    return out


def click_samples(seconds: int = CLICK_SECONDS) -> list[float]:
    total = seconds * SAMPLE_RATE
    out = [0.0] * total
    period = SAMPLE_RATE // 2
    burst = int(0.004 * SAMPLE_RATE)
    for beat, start in enumerate(range(SAMPLE_RATE // 4, total - burst, period)):
        freq = 3000.0 if beat % 4 == 0 else 2000.0
        amp = 0.7 if beat % 4 == 0 else 0.45
        for n in range(burst):
            env = math.sin(math.pi * n / burst)
            out[start + n] = amp * env * math.sin(2 * math.pi * freq * n / SAMPLE_RATE)
    return out


def render(name: str) -> bytes:
    if name == "noise":
        return render_noise()
    if name == "soft":
        return _to_wav(soft_pcm(), NOISE_RATE)
    if name == "musical":
        return _to_wav(musical_pcm(), NOISE_RATE)
    if name == "pad":
        return _to_wav(pad_pcm(), NOISE_RATE)
    if name == "chirp":
        return _to_wav(measurement_samples())
    if name == "clicks":
        return _to_wav(click_samples())
    raise KeyError(name)


def render_short(name: str, seconds: int) -> bytes:
    """A shorter version of a measurement signal (tests and previews)."""
    if name == "noise":
        return render_noise(seconds)
    return _to_wav({"soft": soft_pcm, "musical": musical_pcm, "pad": pad_pcm}[name](seconds), NOISE_RATE)


def render_noise(seconds: int = NOISE_SECONDS, use_numpy: bool = True) -> bytes:
    pcm = _noise_pcm_numpy(seconds, NOISE_SEED) if use_numpy else None
    if pcm is None:
        return _to_wav(noise_samples(seconds), NOISE_RATE)
    return _to_wav(pcm, NOISE_RATE)


def content_tag(data: bytes) -> str:
    """Short content hash, used to version the signal URL (browser cache)."""
    return hashlib.sha1(data).hexdigest()[:12]


# ---------------------------------------------------------------------------
# Pleasant measurement signals (numpy, which ships with Home Assistant).
# Each is 6 minutes, non-periodic, with a 1.5 s fade-in. ``SIGNAL_INFO`` tells
# the card which band to correlate in and how long its windows should be.
# ---------------------------------------------------------------------------

SIGNAL_INFO = {
    "noise": {"band": [1500, 7800], "window": 2.0},
    "soft": {"band": [400, 4500], "window": 4.0},
    "musical": {"band": [450, 7800], "window": 3.0},
    "pad": {"band": [1500, 7800], "window": 4.0},
}


def _np():
    import numpy as np

    return np


def _shape(np, x, rate, gain_fn):
    spec = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1 / rate)
    return np.fft.irfft(spec * gain_fn(f), len(x))


def _finish(np, y, rms_dbfs, rate, fade_in=1.5, fade_out=0.3):
    y = y * (10 ** (rms_dbfs / 20) / np.sqrt(np.mean(y * y)))
    n = len(y)
    env = np.ones(n)
    a, b = int(fade_in * rate), int(fade_out * rate)
    env[:a] = 0.5 - 0.5 * np.cos(np.pi * np.arange(a) / a)
    env[n - b :] = 0.5 + 0.5 * np.cos(np.pi * np.arange(b) / b)
    y = np.clip(y * env, -0.9, 0.9)
    return (y * 32767).astype("<i2").tobytes()


def soft_pcm(seconds: int = NOISE_SECONDS, seed: int = NOISE_SEED + 1) -> bytes:
    """Rain/surf: pink-tilted noise, 4-8 kHz rolled off, slow swells, -32 dBFS."""
    np = _np()
    rate = NOISE_RATE
    n = seconds * rate
    rng = np.random.default_rng(seed)
    x = rng.standard_normal(n)

    def gain(f):
        f = np.maximum(f, 1.0)
        pink = (1000.0 / f) ** 0.5
        hp = 1 / (1 + (250.0 / f) ** 4)
        lp = 1 / (1 + (f / 3500.0) ** 4)
        return pink * hp * lp

    y = _shape(np, x, rate, gain)
    t = np.arange(n) / rate
    swell = 1 + 0.35 * np.sin(2 * np.pi * 0.11 * t + 1.3) + 0.2 * np.sin(2 * np.pi * 0.047 * t + 0.4)
    return _finish(np, y * swell, -32.0, rate)


def musical_pcm(seconds: int = NOISE_SECONDS, seed: int = NOISE_SEED + 2) -> bytes:
    """Soft kalimba/marimba plucks, pentatonic, random timing and pitch, -24 dBFS."""
    np = _np()
    rate = NOISE_RATE
    n = seconds * rate
    rng = np.random.default_rng(seed)
    y = np.zeros(n + rate * 2)
    # C major pentatonic over two and a half octaves (C5 .. E7)
    steps = [0, 2, 4, 7, 9]
    notes = [523.25 * 2 ** ((o * 12 + st) / 12) for o in range(3) for st in steps][:13]
    t = 0.25
    while t < seconds - 0.5:
        for _ in range(1 if rng.random() < 0.8 else 2):  # sometimes a dyad
            f0 = notes[rng.integers(len(notes))]
            dur = rng.uniform(0.35, 0.8)
            k = int(dur * rate)
            tt = np.arange(k) / rate
            tau = rng.uniform(0.12, 0.3)
            env = np.exp(-tt / tau) * (1 - np.exp(-tt / 0.002))
            tone = np.sin(2 * np.pi * f0 * tt) + 0.25 * np.sin(2 * np.pi * 3.9 * f0 * tt) * np.exp(-tt / 0.05)
            # the "tine" click: a short band-limited noise burst gives a sharp correlation peak
            burst_len = int(0.012 * rate)
            burst = rng.standard_normal(burst_len) * np.hanning(burst_len)
            burst = _shape(np, burst, rate, lambda f: ((f > 1800) & (f < 7000)).astype(float))
            note = 0.8 * tone * env
            note[:burst_len] += 0.5 * burst
            i = int(t * rate)
            y[i : i + k] += note * rng.uniform(0.6, 1.0)
        t += rng.uniform(0.12, 0.45)
    return _finish(np, y[:n], -24.0, rate)


def pad_pcm(seconds: int = NOISE_SECONDS, seed: int = NOISE_SEED + 3) -> bytes:
    """Quiet chord pad with an embedded low-level noise sequence (1.5-8 kHz)."""
    np = _np()
    rate = NOISE_RATE
    n = seconds * rate
    t = np.arange(n) / rate
    rng = np.random.default_rng(seed)
    chords = [[130.81, 164.81, 196.0, 246.94], [110.0, 130.81, 164.81, 196.0], [87.31, 110.0, 130.81, 164.81], [98.0, 123.47, 146.83, 196.0]]
    pad = np.zeros(n)
    seg = int(8 * rate)
    for c, start in enumerate(range(0, n, seg)):
        end = min(n, start + seg)
        tt = t[start:end]
        for f in chords[c % len(chords)]:
            for detune in (0.997, 1.003):
                pad[start:end] += np.sin(2 * np.pi * f * detune * tt + rng.uniform(0, 6.28))
        xf = int(0.5 * rate)  # crossfade between chords
        ramp = np.ones(end - start)
        ramp[:xf] = np.linspace(0, 1, xf)
        ramp[-xf:] = np.linspace(1, 0, xf)
        pad[start:end] *= ramp
    pad *= 10 ** (-26 / 20) / np.sqrt(np.mean(pad * pad))
    noise = _shape(np, rng.standard_normal(n), rate, lambda f: ((f > 1500) & (f < 8000)).astype(float))
    noise *= 10 ** (-36 / 20) / np.sqrt(np.mean(noise * noise))
    y = pad + noise
    return _finish(np, y, 20 * np.log10(np.sqrt(np.mean(y * y))), rate)
