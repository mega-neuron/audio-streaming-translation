"""Segment assembly: pairing the Japanese with its English, and turn boundaries.

Transcription and the translation response run concurrently on one socket and
either can finish first. Getting the close rule wrong strands a late transcript
at the head of the next subtitle, so the ordering cases below are the point of
this file.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from livetl.config import Settings
from livetl.realtime import LiveTranslator
from livetl.transcript import Segment, Transcript

SETTINGS = Settings(
    api_key="test", model="test", transcribe_model="test", language="ja",
    keywords=(), vad_eagerness="medium", device_index=None, silence_gate=True,
    silence_threshold=0.006, silence_hangover_ms=1500, host="127.0.0.1", port=0,
)


def _translator() -> tuple[LiveTranslator, list[dict]]:
    emitted: list[dict] = []

    async def on_segment(seg: Segment) -> None:
        emitted.append({"id": seg.id, "ja": seg.ja, "en": seg.en, "final": seg.final})

    async def on_status(*_: str) -> None:
        pass

    return LiveTranslator(SETTINGS, asyncio.Queue(), on_segment, on_status), emitted


class _FakeConnection:
    """Replays a scripted event stream. `async for` resolves __aiter__ on the
    type, so this cannot be a SimpleNamespace."""

    def __init__(self, events: tuple[SimpleNamespace, ...]) -> None:
        self._events = events

    async def __aiter__(self):
        for event in self._events:
            yield event


async def _feed(tr: LiveTranslator, *events: SimpleNamespace) -> None:
    """Drive the real receive loop over a scripted event stream."""
    await tr._receive_loop(_FakeConnection(events))


def ev(type_: str, **kw) -> SimpleNamespace:
    return SimpleNamespace(type=type_, **kw)


SPEECH = ev("input_audio_buffer.speech_started")
COMMIT = ev("input_audio_buffer.committed")
RESP_CREATED = ev("response.created")
RESP_DONE = ev("response.done")


def ja_delta(text): return ev("conversation.item.input_audio_transcription.delta", delta=text)
def ja_done(text): return ev("conversation.item.input_audio_transcription.completed", transcript=text)
def en_delta(text): return ev("response.output_text.delta", delta=text)


async def test_one_turn_pairs_both_languages() -> None:
    tr, out = _translator()
    await _feed(
        tr, SPEECH, COMMIT, RESP_CREATED,
        ja_delta("今日の"), ja_delta("会議は"), ja_done("今日の会議は"),
        en_delta("Today's "), en_delta("meeting is"), RESP_DONE,
    )
    assert out[-1] == {"id": 1, "ja": "今日の会議は", "en": "Today's meeting is", "final": True}


async def test_late_transcript_still_lands_in_its_own_turn() -> None:
    """The response finishes first and the transcript arrives after. Closing on
    response.done alone would push the Japanese into the next subtitle."""
    tr, out = _translator()
    await _feed(
        tr, SPEECH, COMMIT, RESP_CREATED,
        en_delta("Please have it by Friday."), RESP_DONE,
        ja_done("金曜までにお願いします"),
    )
    finals = [e for e in out if e["final"]]
    assert len(finals) == 1, f"expected one subtitle, got {len(finals)}"
    assert finals[0] == {"id": 1, "ja": "金曜までにお願いします",
                         "en": "Please have it by Friday.", "final": True}


async def test_early_transcript_waits_for_the_response() -> None:
    tr, out = _translator()
    await _feed(
        tr, SPEECH, COMMIT, RESP_CREATED,
        ja_done("承知しました"),
        en_delta("Understood."), RESP_DONE,
    )
    finals = [e for e in out if e["final"]]
    assert len(finals) == 1
    assert finals[0]["ja"] == "承知しました" and finals[0]["en"] == "Understood."


async def test_completed_transcript_overrides_drifted_deltas() -> None:
    tr, out = _translator()
    await _feed(
        tr, SPEECH, COMMIT, RESP_CREATED,
        ja_delta("かい"), ja_delta("ぎ"), ja_done("会議"),
        en_delta("Meeting"), RESP_DONE,
    )
    assert out[-1]["ja"] == "会議", "authoritative transcript did not replace the deltas"


async def test_new_speaker_closes_the_open_turn() -> None:
    tr, out = _translator()
    await _feed(
        tr, SPEECH, COMMIT, RESP_CREATED,
        ja_done("一つ目"), en_delta("First"), RESP_DONE,
        SPEECH, COMMIT, RESP_CREATED,
        ja_done("二つ目"), en_delta("Second"), RESP_DONE,
    )
    finals = [e for e in out if e["final"]]
    assert [(e["id"], e["en"]) for e in finals] == [(1, "First"), (2, "Second")]


async def test_barge_in_does_not_glue_two_speakers_together() -> None:
    """Speech starts again before the previous response finished."""
    tr, out = _translator()
    await _feed(
        tr, SPEECH, COMMIT, RESP_CREATED,
        ja_delta("あの"), en_delta("Um"),
        SPEECH,  # someone cuts in
        COMMIT, RESP_CREATED, ja_done("次は"), en_delta("Next"), RESP_DONE,
    )
    finals = [e for e in out if e["final"]]
    assert [(e["id"], e["en"]) for e in finals] == [(1, "Um"), (2, "Next")]


async def test_failed_transcription_still_publishes_the_english() -> None:
    tr, out = _translator()
    await _feed(
        tr, SPEECH, COMMIT, RESP_CREATED,
        en_delta("Could not hear that clearly..."), RESP_DONE,
        ev("conversation.item.input_audio_transcription.failed", error=None),
    )
    finals = [e for e in out if e["final"]]
    assert len(finals) == 1 and finals[0]["en"].startswith("Could not hear")


async def test_silent_turn_publishes_nothing() -> None:
    tr, out = _translator()
    await _feed(tr, SPEECH, COMMIT, RESP_CREATED, ja_done(""), RESP_DONE)
    assert not any(e["final"] for e in out)


async def test_transcript_updates_in_place() -> None:
    """The UI redraws a growing segment; history must not accumulate copies."""
    t = Transcript()
    t.record(Segment(id=1, ja="お", en="P"))
    t.record(Segment(id=1, ja="お願いします", en="Please", final=True))

    assert len(t.snapshot()) == 1
    md = t.as_markdown()
    assert "お願いします" in md and "Please" in md


async def test_transcript_is_capped() -> None:
    t = Transcript(limit=10)
    for i in range(1, 26):
        t.record(Segment(id=i, en=f"line {i}", final=True))
    snap = t.snapshot()
    assert len(snap) == 10 and snap[-1]["en"] == "line 25"


async def test_keywords_reach_the_prompt_and_session() -> None:
    settings = Settings(**{**SETTINGS.__dict__, "keywords": ("Rakuten", "Tanaka-san")})
    tr, _ = _translator()
    tr._settings = settings

    assert "Rakuten" in settings.instruction and "Tanaka-san" in settings.instruction
    config = tr._session_config()
    assert config["audio"]["input"]["transcription"]["keywords"] == ["Rakuten", "Tanaka-san"]
    assert config["audio"]["input"]["transcription"]["language"] == "ja"
    assert config["audio"]["input"]["format"] == {"type": "audio/pcm", "rate": 24000}
    assert config["output_modalities"] == ["text"]
