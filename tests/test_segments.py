"""Segment assembly: pairing the Japanese with its English, and turn boundaries.

Both languages arrive as independent delta streams on one socket. Getting the
pairing wrong glues two speakers into one subtitle, or shows the translation of
a sentence next to the transcript of the previous one.
"""

from __future__ import annotations

import asyncio

from livetl.config import Settings
from livetl.gemini import LiveTranslator
from livetl.transcript import Segment, Transcript

SETTINGS = Settings(
    api_key="test", model="test", device_index=None, silence_gate=True,
    silence_threshold=0.006, silence_hangover_ms=1500, host="127.0.0.1", port=0,
)


def _translator() -> tuple[LiveTranslator, list[dict]]:
    emitted: list[dict] = []

    async def on_segment(seg: Segment) -> None:
        emitted.append(
            {"id": seg.id, "ja": seg.ja, "draft": seg.ja_interim,
             "en": seg.en, "final": seg.final}
        )

    async def on_status(*_: str) -> None:
        pass

    return LiveTranslator(SETTINGS, asyncio.Queue(), on_segment, on_status), emitted


async def test_deltas_pair_into_one_segment() -> None:
    tr, out = _translator()
    await tr._append(ja="今日の")
    await tr._append(ja="会議は")
    await tr._append(en="Today's ")
    await tr._append(en="meeting is")
    await tr._close_current()

    assert out[-1] == {"id": 1, "ja": "今日の会議は", "draft": "",
                       "en": "Today's meeting is", "final": True}


async def test_interim_never_doubles_committed_text() -> None:
    """Interim transcripts are revised hypotheses and may restate the whole
    utterance, so the preview must only ever be the uncommitted remainder."""
    tr, out = _translator()
    await tr._append(ja="来週の")

    await tr._set_interim("来週の予定")
    assert out[-1]["ja"] == "来週の" and out[-1]["draft"] == "予定"

    await tr._set_interim("まったく別")  # unrelated revision, not a prefix
    assert out[-1]["draft"] == "まったく別"

    await tr._append(ja="予定です")  # committing clears the preview
    assert out[-1]["ja"] == "来週の予定です" and out[-1]["draft"] == ""


async def test_dangling_interim_is_kept_on_close() -> None:
    tr, out = _translator()
    await tr._append(ja="部長が")
    await tr._set_interim("来ます")
    await tr._append(en="The manager is coming")
    await tr._close_current()

    assert out[-1]["ja"] == "部長が来ます", "uncommitted tail was dropped"
    assert out[-1]["draft"] == ""


async def test_silent_turn_publishes_nothing() -> None:
    tr, out = _translator()
    await tr._close_current()
    await tr._append(ja="   ")
    await tr._close_current()
    assert not any(e["final"] for e in out)


async def test_each_turn_gets_its_own_id() -> None:
    tr, out = _translator()
    await tr._append(ja="一つ目", en="First")
    await tr._close_current()
    await tr._append(ja="二つ目", en="Second")
    await tr._close_current()

    finals = [e for e in out if e["final"]]
    assert [(e["id"], e["en"]) for e in finals] == [(1, "First"), (2, "Second")]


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
    assert len(snap) == 10
    assert snap[-1]["en"] == "line 25"
