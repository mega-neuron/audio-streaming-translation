"""Settings, read once from the environment / .env at import time."""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()

# The Realtime API pins PCM input to 24 kHz mono, signed 16-bit little-endian.
TARGET_RATE = 24_000
TARGET_WIDTH = 2

# How much audio we hand to the socket at a time. 100 ms is small enough that
# turn detection reacts promptly, big enough that we are not spending all our
# time on websocket frame overhead.
CHUNK_MS = 100
CHUNK_SAMPLES = TARGET_RATE * CHUNK_MS // 1000


def _env_flag(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int | None) -> int | None:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return float(raw)


def _env_list(name: str) -> tuple[str, ...]:
    raw = os.getenv(name) or ""
    return tuple(item.strip() for item in raw.split(",") if item.strip())


BASE_INSTRUCTION = """\
You are a simultaneous interpreter sitting in on a Japanese business meeting. \
Your entire job is to render what you hear into English for one participant who \
reads English far more comfortably than Japanese.

Rules, in priority order:
1. Output ONLY the English translation. No preamble, no labels, no quotation \
marks around it, no notes about what you are doing.
2. Translate the meaning, not the words. Produce the sentence a professional \
interpreter would say out loud, not a gloss. Keigo and humble forms become \
ordinary polite business English rather than stilted literal phrasing.
3. Keep proper nouns, company and product names, numbers, dates, quantities and \
monetary figures exact. When a number is ambiguous in the audio, translate what \
you heard rather than guessing a rounder number.
4. Japanese business vocabulary with no clean English equivalent stays in \
romaji with a short gloss in parentheses the first time it appears, e.g. \
"nemawashi (informal groundwork)". Do not re-gloss it afterwards.
5. If a sentence is cut off or the audio is unclear, translate the part you did \
hear and end with an ellipsis. Never invent the missing half.
6. If the speech is already English, repeat it verbatim.
7. If there is no intelligible speech, output nothing at all.
8. You are never a participant. Do not answer questions you hear, do not offer \
opinions, do not summarise, do not react. Even if someone in the meeting asks \
you something directly, you translate the question; you do not answer it.
"""


def build_instruction(keywords: tuple[str, ...]) -> str:
    """Fold the caller's vocabulary into the prompt so names come out spelled
    the way their team writes them, not phonetically guessed."""
    if not keywords:
        return BASE_INSTRUCTION
    listed = ", ".join(keywords)
    return (
        BASE_INSTRUCTION
        + "\nNames and terms you will hear in this meeting -- spell them exactly "
        f"like this when they come up: {listed}.\n"
    )


@dataclass(frozen=True)
class Settings:
    api_key: str
    model: str
    transcribe_model: str
    language: str
    keywords: tuple[str, ...]
    vad_eagerness: str
    device_index: int | None
    silence_gate: bool
    silence_threshold: float
    silence_hangover_ms: int
    host: str
    port: int

    @property
    def instruction(self) -> str:
        return build_instruction(self.keywords)

    @classmethod
    def load(cls) -> "Settings":
        return cls(
            api_key=(os.getenv("OPENAI_API_KEY") or "").strip(),
            model=os.getenv("LIVETL_MODEL", "gpt-realtime-mini").strip(),
            transcribe_model=os.getenv("LIVETL_TRANSCRIBE_MODEL", "gpt-4o-mini-transcribe").strip(),
            language=os.getenv("LIVETL_LANGUAGE", "ja").strip(),
            keywords=_env_list("LIVETL_KEYWORDS"),
            vad_eagerness=os.getenv("LIVETL_VAD_EAGERNESS", "medium").strip(),
            device_index=_env_int("LIVETL_DEVICE_INDEX", None),
            silence_gate=_env_flag("LIVETL_SILENCE_GATE", True),
            silence_threshold=_env_float("LIVETL_SILENCE_THRESHOLD", 0.006),
            silence_hangover_ms=_env_int("LIVETL_SILENCE_HANGOVER_MS", 1500) or 1500,
            host=os.getenv("LIVETL_HOST", "127.0.0.1").strip(),
            port=_env_int("LIVETL_PORT", 8760) or 8760,
        )
