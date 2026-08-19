"""Local web app: serves the subtitle page and pushes segments over a WebSocket."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from .audio import SystemAudioCapture
from .config import Settings
from .prewarm import prewarm_readings
from .realtime import LiveTranslator
from .transcript import Segment, Transcript

log = logging.getLogger(__name__)

WEB_DIR = Path(__file__).parent / "web"


class Hub:
    """Fan-out to every open browser tab."""

    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()

    async def join(self, ws: WebSocket) -> None:
        await ws.accept()
        self._clients.add(ws)

    def leave(self, ws: WebSocket) -> None:
        self._clients.discard(ws)

    async def broadcast(self, payload: dict) -> None:
        for ws in list(self._clients):
            try:
                await ws.send_json(payload)
            except Exception:  # noqa: BLE001 - tab closed mid-send
                self.leave(ws)


def create_app(settings: Settings) -> FastAPI:
    hub = Hub()
    transcript = Transcript()
    state: dict = {"status": "starting", "detail": "", "device": None, "muted": False}

    async def on_segment(segment: Segment) -> None:
        transcript.record(segment)
        await hub.broadcast({"type": "segment", "segment": segment.to_dict()})

    async def on_status(status: str, detail: str) -> None:
        state["status"] = status
        state["detail"] = detail
        await hub.broadcast({"type": "status", **_status_payload(state)})

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        loop = asyncio.get_running_loop()
        capture = SystemAudioCapture(
            loop,
            device_index=settings.device_index,
            silence_gate=settings.silence_gate,
            silence_threshold=settings.silence_threshold,
            silence_hangover_ms=settings.silence_hangover_ms,
        )
        translator: LiveTranslator | None = None
        task: asyncio.Task | None = None
        warm = prewarm_readings()

        try:
            capture.start()
        except Exception as exc:  # noqa: BLE001 - surface it in the UI, not a traceback
            log.error("could not open the audio device: %s", exc)
            state["status"] = "error"
            state["detail"] = f"Audio device: {exc}"
        else:
            state["device"] = capture.device_name
            translator = LiveTranslator(settings, capture.queue, on_segment, on_status)
            task = asyncio.create_task(translator.run(), name="livetl-translator")

        app.state.capture = capture
        app.state.translator = translator

        try:
            yield
        finally:
            if translator is not None:
                translator.stop()
            for pending in (task, warm):
                if pending is not None:
                    pending.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await pending
            capture.stop()

    app = FastAPI(title="Live JA→EN", lifespan=lifespan)
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html")

    @app.get("/export")
    async def export() -> PlainTextResponse:
        name = time.strftime("meeting-%Y%m%d-%H%M.md")
        return PlainTextResponse(
            transcript.as_markdown(),
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket) -> None:
        await hub.join(ws)
        try:
            await ws.send_json(
                {
                    "type": "init",
                    "segments": transcript.snapshot(),
                    **_status_payload(state),
                }
            )
            while True:
                message = await ws.receive_json()
                await _handle_client_message(message, app, state, transcript, hub)
        except WebSocketDisconnect:
            pass
        except Exception:  # noqa: BLE001
            log.debug("websocket closed with an error", exc_info=True)
        finally:
            hub.leave(ws)

    return app


def _status_payload(state: dict) -> dict:
    return {
        "status": state["status"],
        "detail": state["detail"],
        "device": state["device"],
        "muted": state["muted"],
    }


async def _handle_client_message(
    message: dict, app: FastAPI, state: dict, transcript: Transcript, hub: Hub
) -> None:
    kind = message.get("type")

    if kind == "mute":
        muted = bool(message.get("value"))
        state["muted"] = muted
        capture = getattr(app.state, "capture", None)
        if capture is not None:
            capture.set_muted(muted)
        await hub.broadcast({"type": "status", **_status_payload(state)})

    elif kind == "clear":
        transcript.clear()
        await hub.broadcast({"type": "cleared"})
