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
    if not settings.api_key or settings.api_key == "your-key-here":
        print(
            "No API key found.\n"
            "  1. Get one at https://platform.openai.com/api-keys\n"
            "  2. Put it in .env as OPENAI_API_KEY\n",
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
