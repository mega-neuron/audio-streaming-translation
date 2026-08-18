"""Entry point: `python -m livetl`."""

from __future__ import annotations

import logging
import sys
import webbrowser

import uvicorn

from .config import Settings
from .server import create_app


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s  %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)

    settings = Settings.load()
    if not settings.api_key:
        print(
            "No API key found.\n"
            "  1. Get one at https://aistudio.google.com/apikey\n"
            "  2. Copy .env.example to .env and put the key in GOOGLE_API_KEY\n",
            file=sys.stderr,
        )
        return 1

    url = f"http://{settings.host}:{settings.port}"
    print(f"\n  Live JA->EN  ...  {url}\n")
    webbrowser.open(url)

    uvicorn.run(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        log_level="info",
        access_log=False,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
