"""Windows system-audio capture.

WASAPI loopback lets us record whatever the machine is *playing* -- the other
people in the Teams/Zoom/Meet call -- without a virtual cable and without
touching the microphone. PyAudioWPatch is a PyAudio fork that exposes it.

The device gives us its own native format (usually 48 kHz stereo); the Realtime
API pins input to 24 kHz mono PCM16, so everything is converted on the way
through.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Iterator

import numpy as np
import pyaudiowpatch as pyaudio
import soxr

from .config import CHUNK_SAMPLES, TARGET_RATE

log = logging.getLogger(__name__)


class NoLoopbackDeviceError(RuntimeError):
    pass


def iter_loopback_devices(pa: pyaudio.PyAudio) -> Iterator[dict]:
    try:
        yield from pa.get_loopback_device_info_generator()
    except (OSError, LookupError):  # no WASAPI host API at all
        return


def describe_devices() -> list[dict]:
    """Every WASAPI loopback device, with the auto-pick marked."""
    with pyaudio.PyAudio() as pa:
        try:
            default = pick_loopback_device(pa)
            default_index = default["index"]
        except NoLoopbackDeviceError:
            default_index = None

        return [
            {
                "index": dev["index"],
                "name": dev["name"],
                "channels": dev["maxInputChannels"],
                "rate": int(dev["defaultSampleRate"]),
                "is_default": dev["index"] == default_index,
            }
            for dev in iter_loopback_devices(pa)
        ]


def pick_loopback_device(pa: pyaudio.PyAudio) -> dict:
    """The loopback device that mirrors the current default speakers."""
    try:
        wasapi = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
        speakers = pa.get_device_info_by_index(wasapi["defaultOutputDevice"])
    except (OSError, LookupError) as exc:
        raise NoLoopbackDeviceError(
            "WASAPI is unavailable on this machine. System-audio capture needs "
            "Windows Vista or newer."
        ) from exc

    if speakers.get("isLoopbackDevice"):
        return speakers

    # The default output itself is not a capture device; find its loopback twin.
    # The twin's name is the speaker name plus a suffix, so match on prefix.
    for dev in iter_loopback_devices(pa):
        if speakers["name"] in dev["name"]:
            return dev

    for dev in iter_loopback_devices(pa):
        return dev

    raise NoLoopbackDeviceError(
        "No WASAPI loopback device found. Check that an audio output device is "
        "enabled in Windows sound settings."
    )


class SystemAudioCapture:
    """Streams 24 kHz mono PCM16 chunks off the speakers into an asyncio queue.

    PortAudio delivers audio on its own thread, so the callback converts the
    block and hands it to the event loop with `call_soon_threadsafe`.
    """

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        *,
        device_index: int | None = None,
        silence_gate: bool = True,
        silence_threshold: float = 0.006,
        silence_hangover_ms: int = 1500,
        queue_maxsize: int = 100,
    ) -> None:
        self._loop = loop
        self._device_index = device_index
        self._silence_gate = silence_gate
        self._silence_threshold = silence_threshold
        self._hangover_chunks = max(1, silence_hangover_ms // (CHUNK_SAMPLES * 1000 // TARGET_RATE))

        self.queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=queue_maxsize)
        self.device_name = "?"

        self._pa: pyaudio.PyAudio | None = None
        self._stream = None
        self._resampler: soxr.ResampleStream | None = None
        self._channels = 2
        self._pending = np.zeros(0, dtype=np.float32)
        self._quiet_chunks = 0
        self._dropped = 0
        self._muted = False

    # -- lifecycle ------------------------------------------------------

    def start(self) -> None:
        self._pa = pyaudio.PyAudio()

        if self._device_index is not None:
            device = self._pa.get_device_info_by_index(self._device_index)
        else:
            device = pick_loopback_device(self._pa)

        self.device_name = device["name"]
        self._channels = max(1, int(device["maxInputChannels"]))
        native_rate = int(device["defaultSampleRate"])

        if native_rate != TARGET_RATE:
            self._resampler = soxr.ResampleStream(
                native_rate, TARGET_RATE, 1, dtype="float32", quality="HQ"
            )

        log.info(
            "Capturing from %r (%d ch @ %d Hz)", self.device_name, self._channels, native_rate
        )

        self._stream = self._pa.open(
            format=pyaudio.paInt16,
            channels=self._channels,
            rate=native_rate,
            input=True,
            input_device_index=device["index"],
            frames_per_buffer=max(256, native_rate // 20),  # ~50 ms
            stream_callback=self._on_audio,
        )

    def stop(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop_stream()
                self._stream.close()
            except Exception:  # noqa: BLE001 - teardown must not mask the real error
                log.debug("error closing audio stream", exc_info=True)
            self._stream = None
        if self._pa is not None:
            self._pa.terminate()
            self._pa = None
        if self._dropped:
            log.warning("dropped %d audio chunks because the queue was full", self._dropped)

    def set_muted(self, muted: bool) -> None:
        """Stop feeding the model without tearing down the audio device."""
        self._muted = muted

    # -- PortAudio callback ---------------------------------------------

    def _on_audio(self, in_data, frame_count, time_info, status):  # noqa: ANN001
        try:
            self._process(in_data)
        except Exception:  # noqa: BLE001 - never raise into PortAudio
            log.exception("audio callback failed")
        return (None, pyaudio.paContinue)

    def _process(self, raw: bytes) -> None:
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0

        if self._channels > 1:
            usable = (samples.size // self._channels) * self._channels
            samples = samples[:usable].reshape(-1, self._channels).mean(axis=1)

        if self._resampler is not None:
            samples = self._resampler.resample_chunk(samples)
            if samples.size == 0:
                return

        self._pending = np.concatenate((self._pending, samples))

        while self._pending.size >= CHUNK_SAMPLES:
            chunk, self._pending = (
                self._pending[:CHUNK_SAMPLES],
                self._pending[CHUNK_SAMPLES:],
            )
            if self._should_send(chunk) and not self._muted:
                self._emit(chunk)

    def _should_send(self, chunk: np.ndarray) -> bool:
        """Gate out long silences, but keep a tail so the model's VAD can close
        the turn. Without the tail the last sentence of an utterance would hang
        unfinalised until the next person spoke."""
        if not self._silence_gate:
            return True

        rms = float(np.sqrt(np.mean(np.square(chunk))))
        if rms >= self._silence_threshold:
            self._quiet_chunks = 0
            return True

        self._quiet_chunks += 1
        return self._quiet_chunks <= self._hangover_chunks

    def _emit(self, chunk: np.ndarray) -> None:
        pcm = (np.clip(chunk, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()
        self._loop.call_soon_threadsafe(self._put, pcm)

    def _put(self, pcm: bytes) -> None:
        try:
            self.queue.put_nowait(pcm)
        except asyncio.QueueFull:
            # Better to lose the oldest audio than to build unbounded latency.
            self._dropped += 1
            try:
                self.queue.get_nowait()
                self.queue.put_nowait(pcm)
            except (asyncio.QueueEmpty, asyncio.QueueFull):
                pass
