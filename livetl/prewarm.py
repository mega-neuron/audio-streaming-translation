"""Load the morphological dictionary before it is needed.

Building the analyser takes a second or two. Left to happen lazily it lands on
the first finalised subtitle of the meeting, which is exactly the moment the
reader is waiting on -- so pay for it during startup instead.
"""

from __future__ import annotations

import asyncio
import logging

from .reading import annotate

log = logging.getLogger(__name__)


def prewarm_readings() -> asyncio.Task:
    async def warm() -> None:
        await asyncio.to_thread(annotate, "会議")
        log.info("pronunciation dictionary ready")

    return asyncio.create_task(warm(), name="livetl-prewarm")
