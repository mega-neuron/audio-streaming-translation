"""List the models your key can reach, split into the two roles this app uses.

Model names move around; run this if a default in .env stops working.

    python -m tools.list_models
"""

from __future__ import annotations

import sys

from openai import OpenAI

from livetl.config import Settings


def main() -> int:
    settings = Settings.load()
    if not settings.api_key or settings.api_key == "your-key-here":
        print("Set OPENAI_API_KEY in .env first.", file=sys.stderr)
        return 1

    client = OpenAI(api_key=settings.api_key)
    try:
        names = sorted(m.id for m in client.models.list())
    except Exception as exc:  # noqa: BLE001
        print(f"Could not list models: {exc}", file=sys.stderr)
        return 1

    realtime = [n for n in names if "realtime" in n]
    transcribe = [n for n in names if "transcribe" in n or n.startswith("whisper")]

    print("\nLIVETL_MODEL  (translation, must be a realtime model):\n")
    for name in realtime or ["  (none — your key may not have realtime access)"]:
        print(f"  {name}")

    print("\nLIVETL_TRANSCRIBE_MODEL  (the Japanese column):\n")
    for name in transcribe or ["  (none found)"]:
        print(f"  {name}")

    print(f"\n{len(names)} models visible in total.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
