import io
import wave

from core import signals


def _read(data: bytes):
    with wave.open(io.BytesIO(data)) as wav:
        return wav.getframerate(), wav.getnchannels(), wav.getsampwidth(), wav.getnframes()


def test_measurement_signal_format_and_determinism():
    data = signals.render("chirp")
    assert data == signals.render("chirp")
    assert _read(data) == (16000, 1, 2, 60 * 16000)


def test_click_signal_format():
    assert _read(signals.render("clicks")) == (16000, 1, 2, 120 * 16000)


def test_measurement_gaps_are_not_periodic():
    samples = signals.measurement_samples(seconds=20)
    onsets, active = [], False
    for i, v in enumerate(samples):
        loud = abs(v) > 0.05
        if loud and not active and (not onsets or i - onsets[-1] > 800):
            onsets.append(i)
        active = loud
    gaps = [b - a for a, b in zip(onsets, onsets[1:])]
    assert len(gaps) > 20
    assert len(set(round(g / 160) for g in gaps)) > 10  # many distinct spacings


def test_noise_signal_format_and_tag():
    data = signals.render_noise(5, use_numpy=False)
    assert data == signals.render_noise(5, use_numpy=False)
    assert _read(data) == (24000, 1, 2, 5 * 24000)
    assert signals.content_tag(data) == signals.content_tag(data) and len(signals.content_tag(data)) == 12
    assert "noise" in signals.SIGNALS


def test_pleasant_signals_render():
    pytest = __import__("pytest")
    pytest.importorskip("numpy")
    for name in ("soft", "musical", "pad"):
        data = signals.render_short(name, 3)
        assert _read(data) == (24000, 1, 2, 3 * 24000)
        assert data == signals.render_short(name, 3)  # deterministic
    assert set(signals.SIGNAL_INFO) >= {"noise", "soft", "musical"}


def test_full_render_streams_with_little_memory(tmp_path):
    """L3: a six-minute signal renders to disk without holding it in memory
    (the one-shot FFT render peaked at 366-597 MiB)."""
    import tracemalloc

    pytest = __import__("pytest")
    pytest.importorskip("numpy")
    path = tmp_path / "noise.wav"
    tracemalloc.start()
    try:
        signals.render_to_file("noise", path)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 32 * 2**20, f"peak {peak / 2**20:.0f} MiB"
    with wave.open(str(path)) as wav:
        assert (wav.getframerate(), wav.getnframes()) == (24000, signals.NOISE_SECONDS * 24000)
    assert not list(tmp_path.glob(".*.tmp"))  # written atomically


def test_render_short_matches_full_render_format():
    pytest = __import__("pytest")
    pytest.importorskip("numpy")
    for name in ("noise", "soft", "musical", "pad"):
        data = signals.render_short(name, 2)
        assert _read(data) == (24000, 1, 2, 2 * 24000)
