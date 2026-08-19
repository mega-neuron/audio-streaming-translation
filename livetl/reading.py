"""Pronunciation aids for the Japanese column: furigana and romaji.

Both come from a local morphological analyser, so they cost nothing per meeting
and add no latency to the socket. Two different readings are needed:

* **furigana** uses the token's *spelling* reading, because ruby text sits over
  kanji and has to match how the word is written -- は stays は.
* **romaji** uses the *pronunciation*, because it describes how the sentence
  sounds -- the topic particle は is romanised "wa".

Getting that backwards is the classic mistake, and it is exactly the detail a
learner is relying on.
"""

from __future__ import annotations

import logging
import re
import threading

log = logging.getLogger(__name__)

#: CJK ideographs. Kana-only tokens need no ruby.
_KANJI = re.compile(r"[㐀-䶿一-鿿豈-﫿]")

#: (surface, furigana) pairs; furigana is "" when the surface needs no gloss.
Ruby = list[list[str]]

_lock = threading.Lock()
_engine: "_Engine | None" = None
_failed = False


class _Engine:
    """Holds the analyser and romaniser. Built once, on first use -- loading the
    dictionary takes about a second and a half of startup we would rather not
    spend in tools that never touch Japanese."""

    def __init__(self) -> None:
        import cutlet
        import fugashi
        import jaconv

        self._tagger = fugashi.Tagger()
        self._kata2hira = jaconv.kata2hira
        self._romanizer = cutlet.Cutlet()
        # We want how the Japanese sounds, so katakana loanwords stay
        # transliterated: purojekuto, not "project".
        self._romanizer.use_foreign_spelling = False

    def ruby(self, text: str) -> Ruby:
        pairs: Ruby = []
        for word in self._tagger(text):
            surface = word.surface
            if not surface:
                continue
            if not _KANJI.search(surface):
                _push(pairs, surface, "")
                continue

            kana = getattr(word.feature, "kana", None) or ""
            reading = self._kata2hira(kana)
            if not reading or reading == surface:
                _push(pairs, surface, "")
                continue

            stem, stem_reading, okurigana = _trim_okurigana(surface, reading)
            if _KANJI.search(stem):
                _push(pairs, stem, stem_reading)
            else:  # trimming ate the kanji; annotate the whole token instead
                _push(pairs, surface, reading)
                continue
            if okurigana:
                _push(pairs, okurigana, "")
        return pairs

    def romaji(self, text: str) -> str:
        return self._romanizer.romaji(text)


def _push(pairs: Ruby, surface: str, reading: str) -> None:
    """Merge runs of un-annotated text so the DOM does not get a node per token."""
    if not reading and pairs and not pairs[-1][1]:
        pairs[-1][0] += surface
    else:
        pairs.append([surface, reading])


def _trim_okurigana(surface: str, reading: str) -> tuple[str, str, str]:
    """Pull trailing kana shared by both off the end, so 見積もり/みつもり renders
    as 見積(みつ)もり rather than dragging the ruby across the okurigana."""
    tail = 0
    while (
        tail < len(surface) - 1
        and tail < len(reading) - 1
        and surface[-1 - tail] == reading[-1 - tail]
        and not _KANJI.match(surface[-1 - tail])
    ):
        tail += 1
    if not tail:
        return surface, reading, ""
    return surface[:-tail], reading[:-tail], surface[-tail:]


def _get_engine() -> "_Engine | None":
    global _engine, _failed
    if _engine is not None or _failed:
        return _engine
    with _lock:
        if _engine is None and not _failed:
            try:
                _engine = _Engine()
            except Exception as exc:  # noqa: BLE001 - readings are a nicety
                _failed = True
                log.warning("pronunciation unavailable (%s); showing plain Japanese", exc)
    return _engine


def annotate(text: str) -> tuple[Ruby, str]:
    """Return (ruby pairs, romaji) for `text`, or empties if either is unavailable."""
    text = text.strip()
    if not text:
        return [], ""

    engine = _get_engine()
    if engine is None:
        return [], ""

    try:
        return engine.ruby(text), engine.romaji(text)
    except Exception:  # noqa: BLE001 - never lose a subtitle over its furigana
        log.debug("could not annotate %r", text, exc_info=True)
        return [], ""
