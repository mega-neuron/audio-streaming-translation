"""Furigana and romaji.

The two use different sources on purpose: ruby text must match how a word is
*written*, romaji must match how it *sounds*. The topic particle は is the
canonical case -- it is spelled ha and pronounced wa -- so it is asserted twice,
once in each direction.
"""

from __future__ import annotations

from livetl.reading import annotate, _trim_okurigana


def _text(ruby: list[list[str]]) -> str:
    return "".join(surface for surface, _ in ruby)


async def test_ruby_reconstructs_the_original_text() -> None:
    """Whatever the tokeniser does, concatenating the surfaces must give back
    exactly the sentence -- otherwise the Japanese column silently loses text."""
    for sentence in [
        "今日の会議は三時からです。",
        "田中さんに根回しをお願いします",
        "ABCプロジェクトの進捗はどうですか？",
        "すみません、もう一度お願いできますか",
        "来週までに見積もりを提出してください。",
    ]:
        ruby, _ = annotate(sentence)
        assert _text(ruby) == sentence, f"{_text(ruby)!r} != {sentence!r}"


async def test_kanji_get_readings_and_kana_do_not() -> None:
    ruby, _ = annotate("会議は三時からです")
    annotated = {surface: reading for surface, reading in ruby if reading}

    assert annotated.get("会議") == "かいぎ"
    assert all(not r for s, r in ruby if s in {"は", "からです"}), "kana were given ruby"


async def test_okurigana_is_not_dragged_under_the_ruby() -> None:
    """見積もり should render 見積(みつ)もり, not the whole word under one gloss."""
    ruby, _ = annotate("見積もりをお願いします")
    pairs = {surface: reading for surface, reading in ruby if reading}
    assert pairs.get("見積") == "みつ", f"got {pairs}"


async def test_romaji_uses_pronunciation_not_spelling() -> None:
    """は as a topic particle sounds "wa"; へ sounds "e". Getting this wrong
    teaches the reader the wrong pronunciation."""
    assert "wa" in annotate("会議は三時からです")[1].lower().split()
    assert "e" in annotate("学校へ行きます")[1].lower().split()


async def test_romaji_handles_gemination_and_long_vowels() -> None:
    assert "kippu" in annotate("切符を買った")[1].lower()
    assert "katta" in annotate("切符を買った")[1].lower()
    assert annotate("今日の会議")[1].lower().startswith("kyou")


async def test_loanwords_are_transliterated_not_translated() -> None:
    """We want how it sounds in Japanese, so プロジェクト is purojekuto."""
    romaji = annotate("プロジェクトの進捗")[1].lower()
    assert "puroje" in romaji, romaji
    assert "project" not in romaji


async def test_empty_and_whitespace_are_safe() -> None:
    assert annotate("") == ([], "")
    assert annotate("   ") == ([], "")


async def test_english_passes_through_unannotated() -> None:
    ruby, _ = annotate("OK")
    assert _text(ruby) == "OK"
    assert all(not reading for _, reading in ruby)


async def test_trim_okurigana_keeps_the_kanji() -> None:
    assert _trim_okurigana("見積もり", "みつもり") == ("見積", "みつ", "もり")
    assert _trim_okurigana("会議", "かいぎ") == ("会議", "かいぎ", "")
    # Nothing shared to trim.
    assert _trim_okurigana("三時", "さんじ") == ("三時", "さんじ", "")
