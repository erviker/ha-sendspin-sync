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

Memory: the six-minute signals are generated block by block (``BLOCK``
samples, FIR filtering with overlap-add instead of one FFT over the whole
signal) in two passes, the first only measures the level. A full render
needs a few MB instead of several hundred, and ``render_to_file`` writes the
WAV straight to disk.
"""

from __future__ import annotations

import hashlib
import io
import math
import os
import random
import sys
import wave
from array import array
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, BinaryIO

SAMPLE_RATE = 16000
MEASURE_SECONDS = 60
CLICK_SECONDS = 120
MEASURE_SEED = 20261205

SIGNALS = ("noise", "soft", "musical", "pad", "chirp", "clicks")
NOISE_RATE = 24000
NOISE_SECONDS = 360
NOISE_SEED = 20261206
NOISE_BAND = (1500.0, 8000.0)

# streaming: FIR length and FFT size of the overlap-add filter, block length
FIR_TAPS = 4097
FFT_SIZE = 1 << 15
BLOCK = FFT_SIZE - FIR_TAPS + 1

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


def noise_samples(seconds: int = NOISE_SECONDS, seed: int = NOISE_SEED) -> list[float]:
    """Pure Python noise (tests without numpy; slow and large for long signals)."""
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


def _pcm16(samples) -> bytes:
    """Little-endian 16-bit PCM of float samples (pure Python, 2 bytes per sample)."""
    pcm = array("h", (int(max(-1.0, min(1.0, s)) * 32767) for s in samples))
    if sys.byteorder == "big":
        pcm.byteswap()
    return pcm.tobytes()


def _to_wav(samples, sample_rate: int = SAMPLE_RATE) -> bytes:
    buf = io.BytesIO()
    _write_wav(buf, sample_rate, len(samples), iter([_pcm16(samples)]))
    return buf.getvalue()


def _write_wav(fileobj: BinaryIO, rate: int, frames: int, blocks: Iterator[bytes]) -> None:
    with wave.open(fileobj, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.setnframes(frames)
        for block in blocks:
            wav.writeframesraw(block)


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


def measurement_samples(seconds: int = MEASURE_SECONDS, seed: int = MEASURE_SEED) -> array:
    rng = random.Random(seed)
    total = seconds * SAMPLE_RATE
    out = array("d", bytes(8 * total))
    pos = int(0.25 * SAMPLE_RATE)
    while pos < total - SAMPLE_RATE // 4:
        length = int(rng.uniform(0.07, 0.15) * SAMPLE_RATE)
        lo, hi = 400.0, 3800.0
        f0, f1 = (lo, hi) if rng.random() < 0.5 else (hi, lo)
        _chirp(out, pos, length, f0, f1, 0.5)
        pos += length + int(rng.uniform(0.08, 0.42) * SAMPLE_RATE)
    return out


def click_samples(seconds: int = CLICK_SECONDS) -> array:
    total = seconds * SAMPLE_RATE
    out = array("d", bytes(8 * total))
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
    """The full signal as WAV bytes (tests; the integration renders to a file)."""
    buf = io.BytesIO()
    write_wav(name, buf)
    return buf.getvalue()


def render_short(name: str, seconds: int) -> bytes:
    """A shorter version of a measurement signal (tests and previews)."""
    if name not in STREAMED:
        raise KeyError(name)
    buf = io.BytesIO()
    write_wav(name, buf, seconds)
    return buf.getvalue()


def render_noise(seconds: int = NOISE_SECONDS, use_numpy: bool = True) -> bytes:
    if not use_numpy:
        return _to_wav(noise_samples(seconds), NOISE_RATE)
    return render_short("noise", seconds)


def write_wav(name: str, fileobj: BinaryIO, seconds: int | None = None) -> None:
    """Write a signal as WAV to a seekable binary file, block by block."""
    if name == "chirp":
        _write_wav(fileobj, SAMPLE_RATE, MEASURE_SECONDS * SAMPLE_RATE, iter([_pcm16(measurement_samples())]))
        return
    if name == "clicks":
        _write_wav(fileobj, SAMPLE_RATE, CLICK_SECONDS * SAMPLE_RATE, iter([_pcm16(click_samples())]))
        return
    if name not in STREAMED:
        raise KeyError(name)
    seconds = NOISE_SECONDS if seconds is None else seconds
    n = seconds * NOISE_RATE
    _write_wav(fileobj, NOISE_RATE, n, (b.tobytes() for b in STREAMED[name](_np(), seconds)))


def render_to_file(name: str, path: str | os.PathLike[str]) -> None:
    """Render a signal to ``path`` atomically (temp file, then rename)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with open(tmp, "wb") as fh:
            write_wav(name, fh)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def content_tag(data: bytes) -> str:
    """Short content hash, used to version the signal URL (browser cache)."""
    return hashlib.sha1(data).hexdigest()[:12]


# ---------------------------------------------------------------------------
# Pleasant measurement signals and the 1.5-8 kHz noise (numpy, which ships
# with Home Assistant). Each is 6 minutes, non-periodic, with a fade-in.
# ``SIGNAL_INFO`` tells the card which band to correlate in and how long its
# windows should be.
#
# Every generator yields int16 blocks of ``BLOCK`` samples (the last one
# shorter). The raw parts are generated twice from the same seeds: once to
# measure their RMS, once to scale, fade, clip and emit them.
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


def _fir(np, gain_fn: Callable[[Any], Any], rate: int) -> Any:
    """Linear-phase FIR (Hann windowed) approximating a zero-phase gain curve."""
    f = np.fft.rfftfreq(FFT_SIZE, 1 / rate)
    h = np.fft.irfft(gain_fn(f), FFT_SIZE)
    half = FIR_TAPS // 2
    return np.concatenate([h[-half:], h[: half + 1]]) * np.hanning(FIR_TAPS)


def _filtered_noise(np, rng, h) -> Iterator[Any]:
    """Endless Gaussian noise through ``h`` (overlap-add), ``BLOCK`` samples a step,
    already in steady state at the first sample."""
    spec = np.fft.rfft(h, FFT_SIZE)
    tail = np.zeros(FIR_TAPS - 1)
    first = True
    while True:
        y = np.fft.irfft(np.fft.rfft(rng.standard_normal(BLOCK), FFT_SIZE) * spec, FFT_SIZE)
        y[: FIR_TAPS - 1] += tail
        tail = y[BLOCK:].copy()
        if first:  # filter warm-up
            first = False
            continue
        yield y[:BLOCK]


def _envelope(np, start: int, length: int, n: int, fade_in: int, fade_out: int, linear: bool) -> Any:
    i = np.arange(start, start + length, dtype=float)
    if linear:
        return np.minimum(1.0, np.minimum(i / fade_in, (n - 1 - i) / fade_out))
    env = np.ones(length)
    head = i < fade_in
    env[head] = 0.5 - 0.5 * np.cos(np.pi * i[head] / fade_in)
    end = i >= n - fade_out
    env[end] = 0.5 + 0.5 * np.cos(np.pi * (i[end] - (n - fade_out)) / fade_out)
    return env


def _two_pass(
    np,
    raw: Callable[[], Iterator[tuple[Any, ...]]],
    n: int,
    gains: Callable[[list[float]], list[float]],
    fade_in: float,
    fade_out: float,
    linear: bool = False,
) -> Iterator[Any]:
    """Measure the RMS of each raw part, then mix, fade, clip and emit int16."""
    sums: list[float] = []
    for parts in raw():
        if not sums:
            sums = [0.0] * len(parts)
        for k, part in enumerate(parts):
            sums[k] += float(np.dot(part, part))
    scale = gains([math.sqrt(x / n) for x in sums])
    a, b = int(fade_in * NOISE_RATE), int(fade_out * NOISE_RATE)
    pos = 0
    for parts in raw():
        y = sum(g * part for g, part in zip(scale, parts))
        y = np.clip(y * _envelope(np, pos, len(y), n, a, b, linear), -0.9, 0.9)
        pos += len(y)
        yield (y * 32767).astype("<i2")


def _blocks(stream: Iterator[Any], n: int) -> Iterator[Any]:
    """Cut an endless ``BLOCK`` stream to ``n`` samples."""
    pos = 0
    for block in stream:
        if pos >= n:
            return
        take = block[: n - pos]
        pos += len(take)
        yield take


def noise_pcm(np, seconds: int = NOISE_SECONDS, seed: int = NOISE_SEED) -> Iterator[Any]:
    """1.5-8 kHz noise with 200 Hz edges, -15 dBFS RMS."""
    n = seconds * NOISE_RATE
    lo, hi = NOISE_BAND
    edge = 200.0

    def gain(f):
        return np.clip((f - (lo - edge)) / edge, 0, 1) * np.clip(((hi + edge) - f) / edge, 0, 1)

    h = _fir(np, gain, NOISE_RATE)

    def raw():
        for block in _blocks(_filtered_noise(np, np.random.default_rng(seed), h), n):
            yield (block,)

    return _two_pass(np, raw, n, lambda rms: [0.18 / rms[0]], 0.05, 0.05, linear=True)


def soft_pcm(np, seconds: int = NOISE_SECONDS, seed: int = NOISE_SEED + 51) -> Iterator[Any]:
    """Rain/surf: pink-tilted noise, 4-8 kHz rolled off, slow swells, -32 dBFS.

    The seed is picked by tests/js/signals.test.mjs: at -10 dB TV noise this
    quiet signal is borderline and the outcome depends on the realisation.
    """
    rate = NOISE_RATE
    n = seconds * rate

    def gain(f):
        f = np.maximum(f, 1.0)
        pink = (1000.0 / f) ** 0.5
        hp = 1 / (1 + (250.0 / f) ** 4)
        lp = 1 / (1 + (f / 3500.0) ** 4)
        return pink * hp * lp

    h = _fir(np, gain, rate)

    def raw():
        pos = 0
        for block in _blocks(_filtered_noise(np, np.random.default_rng(seed), h), n):
            t = np.arange(pos, pos + len(block)) / rate
            pos += len(block)
            swell = 1 + 0.35 * np.sin(2 * np.pi * 0.11 * t + 1.3) + 0.2 * np.sin(2 * np.pi * 0.047 * t + 0.4)
            yield (block * swell,)

    return _two_pass(np, raw, n, lambda rms: [10 ** (-32.0 / 20) / rms[0]], 1.5, 0.3)


def musical_pcm(np, seconds: int = NOISE_SECONDS, seed: int = NOISE_SEED + 2) -> Iterator[Any]:
    """Soft kalimba/marimba plucks, pentatonic, random timing and pitch, -24 dBFS."""
    rate = NOISE_RATE
    n = seconds * rate
    # C major pentatonic over two and a half octaves (C5 .. E7)
    steps = [0, 2, 4, 7, 9]
    notes = [523.25 * 2 ** ((o * 12 + st) / 12) for o in range(3) for st in steps][:13]
    burst_len = int(0.012 * rate)
    max_len = int(0.8 * rate) + 1
    burst_mask = None

    def plucks(rng) -> Iterator[tuple[int, Any]]:
        nonlocal burst_mask
        t = 0.25
        while t < seconds - 0.5:
            for _ in range(1 if rng.random() < 0.8 else 2):  # sometimes a dyad
                f0 = notes[rng.integers(len(notes))]
                k = int(rng.uniform(0.35, 0.8) * rate)
                tt = np.arange(k) / rate
                tau = rng.uniform(0.12, 0.3)
                env = np.exp(-tt / tau) * (1 - np.exp(-tt / 0.002))
                tone = np.sin(2 * np.pi * f0 * tt) + 0.25 * np.sin(2 * np.pi * 3.9 * f0 * tt) * np.exp(-tt / 0.05)
                # the "tine" click: a short band-limited noise burst gives a sharp correlation peak
                burst = rng.standard_normal(burst_len) * np.hanning(burst_len)
                if burst_mask is None:
                    f = np.fft.rfftfreq(burst_len, 1 / rate)
                    burst_mask = ((f > 1800) & (f < 7000)).astype(float)
                burst = np.fft.irfft(np.fft.rfft(burst) * burst_mask, burst_len)
                note = 0.8 * tone * env
                note[:burst_len] += 0.5 * burst
                yield int(t * rate), note * rng.uniform(0.6, 1.0)
            t += rng.uniform(0.12, 0.45)

    def raw():
        buf = np.zeros(BLOCK + max_len)
        start = 0
        for at, note in plucks(np.random.default_rng(seed)):
            while at >= start + BLOCK:
                if start >= n:
                    return
                yield (buf[: min(BLOCK, n - start)].copy(),)
                buf[:-BLOCK] = buf[BLOCK:]
                buf[-BLOCK:] = 0
                start += BLOCK
            buf[at - start : at - start + len(note)] += note
        while start < n:
            yield (buf[: min(BLOCK, n - start)].copy(),)
            buf[:-BLOCK] = buf[BLOCK:]
            buf[-BLOCK:] = 0
            start += BLOCK

    return _two_pass(np, raw, n, lambda rms: [10 ** (-24.0 / 20) / rms[0]], 1.5, 0.3)


PAD_CHORDS = [
    [130.81, 164.81, 196.0, 246.94],
    [110.0, 130.81, 164.81, 196.0],
    [87.31, 110.0, 130.81, 164.81],
    [98.0, 123.47, 146.83, 196.0],
]


def pad_pcm(np, seconds: int = NOISE_SECONDS, seed: int = NOISE_SEED + 3) -> Iterator[Any]:
    """Quiet chord pad (-26 dBFS) with an embedded low-level noise sequence
    (1.5-8 kHz, -36 dBFS)."""
    rate = NOISE_RATE
    n = seconds * rate
    seg = int(8 * rate)
    xf = int(0.5 * rate)  # crossfade between chords
    h = _fir(np, lambda f: ((f > 1500) & (f < 8000)).astype(float), rate)

    def raw():
        rng = np.random.default_rng(seed)
        phases = [
            [[rng.uniform(0, 6.28) for _ in (0.997, 1.003)] for _ in PAD_CHORDS[c % len(PAD_CHORDS)]]
            for c in range(math.ceil(n / seg))
        ]
        noise = _blocks(_filtered_noise(np, rng, h), n)
        for pos in range(0, n, BLOCK):
            end = min(n, pos + BLOCK)
            pad = np.zeros(end - pos)
            for c in range(pos // seg, (end - 1) // seg + 1):
                s0, e0 = c * seg, min(n, c * seg + seg)
                lo, hi = max(pos, s0), min(end, e0)
                idx = np.arange(lo, hi)
                tt = idx / rate
                part = np.zeros(hi - lo)
                for f, ph in zip(PAD_CHORDS[c % len(PAD_CHORDS)], phases[c]):
                    for detune, p in zip((0.997, 1.003), ph):
                        part += np.sin(2 * np.pi * f * detune * tt + p)
                j = idx - s0
                ramp = np.ones(hi - lo)
                head = j < xf
                ramp[head] = j[head] / (xf - 1)
                tail = j >= (e0 - s0) - xf
                ramp[tail] = 1 - (j[tail] - ((e0 - s0) - xf)) / (xf - 1)
                pad[lo - pos : hi - pos] = part * ramp
            yield pad, next(noise)

    return _two_pass(
        np, raw, n, lambda rms: [10 ** (-26 / 20) / rms[0], 10 ** (-36 / 20) / rms[1]], 1.5, 0.3
    )


STREAMED: dict[str, Callable[..., Iterator[Any]]] = {
    "noise": noise_pcm,
    "soft": soft_pcm,
    "musical": musical_pcm,
    "pad": pad_pcm,
}
