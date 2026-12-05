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
