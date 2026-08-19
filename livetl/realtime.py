"""OpenAI Realtime session: audio in, Japanese transcript + English translation out.

One socket does both jobs. Input transcription reports what was actually said
(the Japanese) while the model's text response is the translation (the English),
so the two halves of a subtitle come from the same turn and stay in step.

Turn shape, per utterance:

    speech_started -> committed -> transcription deltas -> .completed
                                \\-> response.output_text deltas -> response.done

Transcription and the response run concurrently and either can finish first, so
a segment is only closed once *both* are done -- closing on `response.done`
alone would strand a late transcript at the head of the next subtitle.
"""

from __future__ import annotations

import asyncio
import base64
import logging
from typing import Awaitable, Callable

from openai import AsyncOpenAI

from .config import TARGET_RATE, Settings
from .reading import annotate
from .transcript import Segment

log = logging.getLogger(__name__)

SegmentSink = Callable[[Segment], Awaitable[None]]
StatusSink = Callable[[str, str], Awaitable[None]]

#: Always available, and the fallback when a fancier transcriber is not on the
#: account. Losing it would cost us the Japanese half of the display entirely.
SAFE_TRANSCRIBE_MODEL = "whisper-1"


class LiveTranslator:
    def __init__(
        self,
        settings: Settings,
        audio_queue: "asyncio.Queue[bytes]",
        on_segment: SegmentSink,
        on_status: StatusSink,
    ) -> None:
        self._settings = settings
        self._audio = audio_queue
        self._emit = on_segment
        self._status = on_status

        self._client = AsyncOpenAI(api_key=settings.api_key)
        self._next_id = 1
        self._current: Segment | None = None
        self._stopping = False

        # A turn is finished when neither half is still outstanding.
        self._awaiting_transcript = False
        self._awaiting_response = False

        self._transcribe_model = settings.transcribe_model

    async def run(self) -> None:
        backoff = 1.0
        while not self._stopping:
            try:
                await self._status("connecting", f"connecting to {self._settings.model}")
                await self._one_session()
                backoff = 1.0
                await asyncio.sleep(0.25)  # never spin on a rejecting server
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - a dropped meeting is worse
                log.warning("realtime session ended: %s", exc, exc_info=log.isEnabledFor(logging.DEBUG))
                await self._status("error", _readable(exc))
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 20.0)

            await self._close_current()
            self._drain_audio()

    def stop(self) -> None:
        self._stopping = True

    # -- one connection --------------------------------------------------

    async def _one_session(self) -> None:
        async with self._client.realtime.connect(model=self._settings.model) as conn:
            await conn.session.update(session=self._session_config())
            log.info("realtime session open (%s)", self._settings.model)
            await self._status("live", self._settings.model)
            self._drain_audio()

            sender = asyncio.create_task(self._send_loop(conn), name="livetl-send")
            receiver = asyncio.create_task(self._receive_loop(conn), name="livetl-recv")

            done, pending = await asyncio.wait(
                {sender, receiver}, return_when=asyncio.FIRST_COMPLETED
            )
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for task in done:
                task.result()  # surface whichever side failed

    def _session_config(self) -> dict:
        transcription: dict = {"model": self._transcribe_model}
        if self._settings.language:
            # A language hint measurably improves both accuracy and latency.
            transcription["language"] = self._settings.language
        if self._settings.keywords:
            transcription["keywords"] = list(self._settings.keywords)

        return {
            "type": "realtime",
            "output_modalities": ["text"],
            "instructions": self._settings.instruction,
            "audio": {
                "input": {
                    "format": {"type": "audio/pcm", "rate": TARGET_RATE},
                    "transcription": transcription,
                    # Semantic VAD waits for a complete thought instead of a
                    # fixed gap, which suits speakers who pause mid-sentence.
                    "turn_detection": {
                        "type": "semantic_vad",
                        "eagerness": self._settings.vad_eagerness,
                        "create_response": True,
                        "interrupt_response": True,
                    },
                }
            },
        }

    # -- pumps -----------------------------------------------------------

    async def _send_loop(self, conn) -> None:  # noqa: ANN001
        while True:
            pcm = await self._audio.get()
            await conn.input_audio_buffer.append(audio=base64.b64encode(pcm).decode("ascii"))

    async def _receive_loop(self, conn) -> None:  # noqa: ANN001
        async for event in conn:
            kind = event.type

            if kind == "input_audio_buffer.speech_started":
                # New speaker starting; anything still open belongs to the past.
                await self._close_current()

            elif kind == "input_audio_buffer.committed":
                self._awaiting_transcript = True

            elif kind == "response.created":
                self._awaiting_response = True

            elif kind == "conversation.item.input_audio_transcription.delta":
                if event.delta:
                    await self._append(ja=event.delta)

            elif kind == "conversation.item.input_audio_transcription.completed":
                # Authoritative text; replaces whatever the deltas assembled.
                segment = self._open()
                segment.ja = (event.transcript or segment.ja).strip()
                self._awaiting_transcript = False
                await self._emit(segment)
                await self._maybe_close()

            elif kind == "conversation.item.input_audio_transcription.failed":
                log.warning("transcription failed: %s", _readable(event))
                self._awaiting_transcript = False
                await self._maybe_close()

            elif kind == "response.output_text.delta":
                if event.delta:
                    await self._append(en=event.delta)

            elif kind == "response.done":
                self._awaiting_response = False
                await self._maybe_close()

            elif kind == "error":
                await self._on_error(event)

    async def _on_error(self, event) -> None:  # noqa: ANN001
        message = _readable(event)
        log.error("realtime error: %s", message)

        # Losing the transcriber costs us the Japanese column, so drop to the
        # model every account has and reconnect rather than run half-blind.
        if self._transcribe_model != SAFE_TRANSCRIBE_MODEL and "transcri" in message.lower():
            log.warning(
                "falling back to %s for transcription (was %s)",
                SAFE_TRANSCRIBE_MODEL,
                self._transcribe_model,
            )
            self._transcribe_model = SAFE_TRANSCRIBE_MODEL
            raise RuntimeError(f"retrying with {SAFE_TRANSCRIBE_MODEL}: {message}")

        await self._status("error", message)

    # -- segment assembly ------------------------------------------------

    def _open(self) -> Segment:
        if self._current is None:
            self._current = Segment(id=self._next_id)
            self._next_id += 1
        return self._current

    async def _append(self, *, ja: str = "", en: str = "") -> None:
        segment = self._open()
        segment.ja += ja
        segment.en += en
        await self._emit(segment)

    async def _maybe_close(self) -> None:
        if not self._awaiting_transcript and not self._awaiting_response:
            await self._close_current()

    async def _close_current(self) -> None:
        segment = self._current
        self._current = None
        self._awaiting_transcript = False
        self._awaiting_response = False
        if segment is None:
            return
        if not (segment.ja.strip() or segment.en.strip()):
            return  # the model correctly stayed quiet through silence
        segment.final = True
        segment.ja = segment.ja.strip()
        segment.en = segment.en.strip()
        # Only now that the Japanese has stopped changing -- furigana computed
        # over a half-finished sentence would be wrong and would visibly jitter.
        if segment.ja:
            segment.ruby, segment.romaji = await asyncio.to_thread(annotate, segment.ja)
        await self._emit(segment)

    def _drain_audio(self) -> None:
        """Throw away audio buffered while we had no socket -- replaying it would
        put the translation minutes behind the meeting."""
        while True:
            try:
                self._audio.get_nowait()
            except asyncio.QueueEmpty:
                return


#: Raw close-frame text is unhelpful in a subtitle bar, and these three are what
#: people actually hit. Matched against the lower-cased message.
_KNOWN_FAULTS = (
    ("invalid_api_key", "API key rejected — check OPENAI_API_KEY in .env"),
    ("insufficient_quota", "OpenAI account is out of credit"),
    ("model_not_found", "Model unavailable on this key — try: python -m tools.list_models"),
    ("does not exist", "Model unavailable on this key — try: python -m tools.list_models"),
)


def _readable(obj: object) -> str:
    """Pull a human message out of an error event or exception."""
    error = getattr(obj, "error", None)
    if error is not None:
        raw = str(getattr(error, "message", None) or error)
    else:
        raw = str(obj) or obj.__class__.__name__

    lowered = raw.lower()
    for needle, friendly in _KNOWN_FAULTS:
        if needle in lowered:
            return friendly
    return raw
