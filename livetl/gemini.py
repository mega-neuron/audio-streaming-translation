"""Gemini Live session: audio in, Japanese transcript + English translation out.

One socket gives us both halves. `input_audio_transcription` reports what the
model heard (the Japanese), and the model's own TEXT response is the English.
Pairing them per turn is what lets the UI show the two languages side by side.

Live sessions are not indefinite -- the server sends `goAway` before it drops
one, and connections fail on their own too -- so `run()` reconnects for as long
as the meeting lasts, resuming the old session when the SDK supports it.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable

from google import genai
from google.genai import types

from .config import SYSTEM_INSTRUCTION, TARGET_RATE, Settings
from .transcript import Segment

log = logging.getLogger(__name__)

AUDIO_MIME = f"audio/pcm;rate={TARGET_RATE}"

SegmentSink = Callable[[Segment], Awaitable[None]]
StatusSink = Callable[[str, str], Awaitable[None]]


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

        self._client = genai.Client(api_key=settings.api_key)
        self._resume_handle: str | None = None
        self._next_id = 1
        self._current: Segment | None = None
        self._stopping = False
        #: How many optional connect options to shed. Bumped each time a session
        #: fails, so a model that rejects one of them still ends up working.
        self._degrade = 0

    async def run(self) -> None:
        backoff = 1.0
        while not self._stopping:
            try:
                await self._status("connecting", f"connecting to {self._settings.model}")
                await self._one_session()
                backoff = 1.0  # clean end (goAway); reconnect straight away
                await asyncio.sleep(0.25)  # ...but never spin on a rejecting server
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - a dropped meeting is worse
                log.warning("live session ended: %s", exc, exc_info=log.isEnabledFor(logging.DEBUG))
                await self._status("error", str(exc) or exc.__class__.__name__)
                self._degrade += 1
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 20.0)

            await self._close_current()
            self._drain_audio()

    def stop(self) -> None:
        self._stopping = True

    # -- one connection --------------------------------------------------

    async def _one_session(self) -> None:
        config = self._build_config()

        async with self._client.aio.live.connect(
            model=self._settings.model, config=config
        ) as session:
            log.info("live session open (%s)", self._settings.model)
            self._degrade = 0  # this config works; stop shedding options
            await self._status("live", self._settings.model)
            self._drain_audio()

            sender = asyncio.create_task(self._send_loop(session), name="livetl-send")
            receiver = asyncio.create_task(self._receive_loop(session), name="livetl-recv")

            done, pending = await asyncio.wait(
                {sender, receiver}, return_when=asyncio.FIRST_COMPLETED
            )
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for task in done:
                task.result()  # surface whichever side failed

    def _build_config(self):
        """Assemble the connect config.

        The optional options are ordered least- to most-important, and shed from
        the end: first if this SDK version has never heard of them, then one per
        failed session, so a model that refuses one of them still gets us a
        working connection instead of an endless retry loop. Input transcription
        goes last because losing it costs us the Japanese half of the display.
        """
        base = {
            "response_modalities": ["TEXT"],
            "system_instruction": types.Content(
                parts=[types.Part(text=SYSTEM_INSTRUCTION)], role="user"
            ),
        }

        extras: list[tuple[str, object]] = []
        if hasattr(types, "AudioTranscriptionConfig"):
            # Without this we get the English but never the Japanese.
            extras.append(("input_audio_transcription", types.AudioTranscriptionConfig()))
        if hasattr(types, "ContextWindowCompressionConfig") and hasattr(types, "SlidingWindow"):
            # Lets a session outlive the default context limit -- meetings are long.
            extras.append(
                (
                    "context_window_compression",
                    types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
                )
            )
        if hasattr(types, "SessionResumptionConfig"):
            extras.append(
                ("session_resumption", types.SessionResumptionConfig(handle=self._resume_handle))
            )

        for _ in range(min(self._degrade, len(extras))):
            name, _value = extras.pop()
            log.warning("retrying without live config option %r", name)

        while True:
            try:
                return types.LiveConnectConfig(**base, **dict(extras))
            except Exception:  # noqa: BLE001 - unknown field for this SDK version
                if not extras:
                    raise
                name, _ = extras.pop()
                log.info("live config option %r unsupported by this SDK; continuing without", name)

    # -- pumps -----------------------------------------------------------

    async def _send_loop(self, session) -> None:  # noqa: ANN001
        use_realtime = hasattr(session, "send_realtime_input")
        while True:
            pcm = await self._audio.get()
            if use_realtime:
                await session.send_realtime_input(
                    audio=types.Blob(data=pcm, mime_type=AUDIO_MIME)
                )
            else:  # pre-1.x SDK surface
                await session.send(input={"data": pcm, "mime_type": AUDIO_MIME})

    async def _receive_loop(self, session) -> None:  # noqa: ANN001
        async for message in session.receive():
            update = getattr(message, "session_resumption_update", None)
            if update is not None and getattr(update, "resumable", False) and update.new_handle:
                self._resume_handle = update.new_handle

            if getattr(message, "go_away", None) is not None:
                # Server is about to close. Finish cleanly so run() reconnects
                # straight away instead of waiting out a backoff.
                log.info("server sent goAway; reconnecting")
                return

            content = getattr(message, "server_content", None)
            if content is None:
                continue

            heard = getattr(content, "input_transcription", None)
            if heard is not None and heard.text:
                await self._append(ja=heard.text)

            draft = getattr(content, "interim_input_transcription", None)
            if draft is not None and getattr(draft, "text", None):
                await self._set_interim(draft.text)

            turn = getattr(content, "model_turn", None)
            if turn is not None and turn.parts:
                text = "".join(p.text for p in turn.parts if getattr(p, "text", None))
                if text:
                    await self._append(en=text)

            if getattr(content, "interrupted", False) or getattr(content, "turn_complete", False):
                await self._close_current()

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
        if ja:
            # Whatever was provisional is now committed.
            segment.ja_interim = ""
        await self._emit(segment)

    async def _set_interim(self, text: str) -> None:
        """Interim transcripts are revised hypotheses, not deltas -- they may
        restate the whole utterance so far. Keep only the part we have not
        already committed, so the two never read double."""
        segment = self._open()
        segment.ja_interim = text[len(segment.ja) :] if text.startswith(segment.ja) else text
        await self._emit(segment)

    async def _close_current(self) -> None:
        segment = self._current
        self._current = None
        if segment is None:
            return
        if not (segment.ja.strip() or segment.en.strip()):
            return  # the model correctly stayed quiet through silence
        segment.final = True
        segment.ja = (segment.ja + segment.ja_interim).strip()
        segment.ja_interim = ""
        segment.en = segment.en.strip()
        await self._emit(segment)

    def _drain_audio(self) -> None:
        """Throw away audio buffered while we had no socket -- replaying it would
        put the translation minutes behind the meeting."""
        while True:
            try:
                self._audio.get_nowait()
            except asyncio.QueueEmpty:
                return
