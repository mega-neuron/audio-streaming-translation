"""The running record of the meeting."""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field


@dataclass
class Segment:
    """One utterance: what was said in Japanese, and what it means in English.

    Both halves stream in as deltas and only stop changing once `final` is set,
    so the UI has to be able to redraw a segment it has already shown.
    """

    id: int
    ja: str = ""
    en: str = ""
    #: (surface, furigana) pairs, filled in once the Japanese stops changing.
    #: Empty while streaming, so the UI falls back to plain `ja`.
    ruby: list[list[str]] = field(default_factory=list)
    romaji: str = ""
    final: bool = False
    started_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return asdict(self)


class Transcript:
    """Segment history, capped so a three-hour meeting cannot eat all the RAM."""

    def __init__(self, limit: int = 2000) -> None:
        self._segments: list[Segment] = []
        self._limit = limit

    def record(self, segment: Segment) -> None:
        for i, existing in enumerate(self._segments):
            if existing.id == segment.id:
                self._segments[i] = segment
                return
        self._segments.append(segment)
        if len(self._segments) > self._limit:
            del self._segments[: len(self._segments) - self._limit]

    def clear(self) -> None:
        self._segments.clear()

    def snapshot(self) -> list[dict]:
        return [s.to_dict() for s in self._segments]

    def as_markdown(self) -> str:
        stamp = time.strftime("%Y-%m-%d %H:%M")
        lines = [f"# Meeting transcript — {stamp}", ""]
        for seg in self._segments:
            if not (seg.ja or seg.en):
                continue
            clock = time.strftime("%H:%M:%S", time.localtime(seg.started_at))
            lines.append(f"**{clock}**")
            if seg.ja:
                lines.append(f"> {seg.ja}")
            if seg.romaji:
                lines.append(f"> *{seg.romaji}*")
            if seg.en:
                lines.append(f"{seg.en}")
            lines.append("")
        return "\n".join(lines)
