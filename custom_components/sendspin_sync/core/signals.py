"""Deterministic test signals served as 16-bit mono WAV.

``maaling``: a train of short wideband chirps (400-3800 Hz, up or down) with
pseudo-random gaps. Every 2-3 s window is wideband (sharp correlation peak,
sub-ms resolution) and its gap pattern occurs only once in the file, so
cross-correlation has no modulo ambiguity.

``klikk``: an evenly spaced click track (accent every 4th) for listening by
ear in manual mode. Not meant for measurement.
"""

from __future__ import annotations

import io
import math
import random
import struct
import wave

SAMPLE_RATE = 16000
MEASURE_SECONDS = 60
CLICK_SECONDS = 120
MEASURE_SEED = 20261205

SIGNALS = ("maaling", "klikk")


def _to_wav(samples: list[float], sample_rate: int = SAMPLE_RATE) -> bytes:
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
    if name == "maaling":
        return _to_wav(measurement_samples())
    if name == "klikk":
        return _to_wav(click_samples())
    raise KeyError(name)
