"""Settings, read once from the environment / .env at import time."""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()

# Gemini Live only accepts 16 kHz, mono, signed 16-bit little-endian PCM.
TARGET_RATE = 16_000
TARGET_WIDTH = 2

# How much audio we hand to the socket at a time. 100 ms is small enough that
# the model's voice-activity detector reacts promptly, big enough that we are
# not spending all our time in websocket frame overhead.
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


SYSTEM_INSTRUCTION = """\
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


@dataclass(frozen=True)
class Settings:
    api_key: str
    model: str
    device_index: int | None
    silence_gate: bool
    silence_threshold: float
    silence_hangover_ms: int
    host: str
    port: int

    @classmethod
    def load(cls) -> "Settings":
        key = os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY") or ""
        return cls(
            api_key=key.strip(),
            model=os.getenv("LIVETL_MODEL", "gemini-2.0-flash-live-001").strip(),
            device_index=_env_int("LIVETL_DEVICE_INDEX", None),
            silence_gate=_env_flag("LIVETL_SILENCE_GATE", True),
            silence_threshold=_env_float("LIVETL_SILENCE_THRESHOLD", 0.006),
            silence_hangover_ms=_env_int("LIVETL_SILENCE_HANGOVER_MS", 1500) or 1500,
            host=os.getenv("LIVETL_HOST", "127.0.0.1").strip(),
            port=_env_int("LIVETL_PORT", 8760) or 8760,
        )
