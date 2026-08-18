"""List the models your key can reach, highlighting the Live-capable ones.

Model names move around; run this if the default in .env stops working.

    python -m tools.list_models
"""

from __future__ import annotations

import sys

from google import genai

from livetl.config import Settings


def main() -> int:
    settings = Settings.load()
    if not settings.api_key:
        print("Set GOOGLE_API_KEY in .env first.", file=sys.stderr)
        return 1

    client = genai.Client(api_key=settings.api_key)
    live, other = [], []
    for model in client.models.list():
        name = model.name.removeprefix("models/")
        actions = set(getattr(model, "supported_actions", None) or [])
        (live if "bidiGenerateContent" in actions else other).append(name)

    print("\nLive API models (usable as LIVETL_MODEL):\n")
    for name in sorted(live) or ["  (none reported — try one of the names below)"]:
        print(f"  {name}")
    print(f"\n{len(other)} other non-live models available.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
