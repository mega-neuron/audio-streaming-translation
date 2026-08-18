"""Conversion path checks.

A resampling bug does not crash, it just pitch-shifts the meeting into
gibberish, and you would only find out from bad translations. So assert on the
spectrum rather than eyeballing it.
"""

from __future__ import annotations

import asyncio

import numpy as np
import soxr

from livetl.audio import SystemAudioCapture
from livetl.config import CHUNK_SAMPLES, TARGET_RATE

NATIVE = 48_000
FREQ = 440.0


def _capture(channels: int, gate: bool = False, **kw) -> SystemAudioCapture:
    cap = SystemAudioCapture(asyncio.get_running_loop(), silence_gate=gate, **kw)
    cap._channels = channels
    cap._resampler = soxr.ResampleStream(NATIVE, TARGET_RATE, 1, dtype="float32", quality="HQ")
    return cap


async def _flush() -> None:
    """Chunks reach the queue via call_soon_threadsafe; let the loop run."""
    await asyncio.sleep(0.05)


def _sine(seconds: float, channels: int, freq: float = FREQ, amp: float = 0.5) -> bytes:
    t = np.arange(int(NATIVE * seconds)) / NATIVE
    mono = np.sin(2 * np.pi * freq * t) * amp
    signal = np.repeat(mono, channels) if channels > 1 else mono
    return (signal * 32767).astype(np.int16).tobytes()


def _drain(cap: SystemAudioCapture) -> list[bytes]:
    out = []
    while not cap.queue.empty():
        out.append(cap.queue.get_nowait())
    return out


async def test_resample_preserves_pitch_and_level() -> None:
    cap = _capture(channels=2)
    for _ in range(20):
        cap._process(_sine(0.1, 2))
    await _flush()

    chunks = _drain(cap)
    assert chunks, "no audio came through"
    assert all(len(c) == CHUNK_SAMPLES * 2 for c in chunks), "ragged chunk size"

    pcm = np.frombuffer(b"".join(chunks), dtype=np.int16).astype(np.float64) / 32768
    spectrum = np.abs(np.fft.rfft(pcm * np.hanning(len(pcm))))
    peak_hz = np.fft.rfftfreq(len(pcm), 1 / TARGET_RATE)[spectrum.argmax()]
    rms = float(np.sqrt(np.mean(pcm**2)))

    assert abs(peak_hz - FREQ) < 5, f"48k->16k shifted the pitch to {peak_hz:.0f} Hz"
    assert abs(rms - 0.354) < 0.02, f"downmix changed the level: rms {rms:.3f}"


async def test_mono_device_path() -> None:
    """Headsets often expose a 1-channel loopback; the downmix must be skipped."""
    cap = _capture(channels=1)
    cap._process(_sine(1.0, 1))
    await _flush()
    assert 9 <= len(_drain(cap)) <= 10


async def test_silence_gate_keeps_a_tail() -> None:
    """Gate the quiet, but not so promptly that the model never sees speech end."""
    cap = _capture(channels=2, gate=True, silence_threshold=0.006, silence_hangover_ms=1500)

    cap._process(_sine(1.0, 2))
    await _flush()
    speech = len(_drain(cap))

    cap._process(np.zeros(int(NATIVE * 5) * 2, dtype=np.int16).tobytes())
    await _flush()
    tail = len(_drain(cap))

    assert speech >= 9, "speech was gated out"
    assert 14 <= tail <= 17, f"hangover was {tail * 100} ms, wanted ~1500 ms"


async def test_queue_drops_oldest_when_full() -> None:
    """A stalled socket must cost us old audio, not unbounded latency."""
    cap = _capture(channels=1, queue_maxsize=5)
    for _ in range(3):
        cap._process(_sine(1.0, 1))
    await _flush()
    assert cap.queue.qsize() == 5
    assert cap._dropped > 0
