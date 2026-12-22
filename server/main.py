from __future__ import annotations

import asyncio
import json
import logging
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

logger = logging.getLogger("pult")
logging.basicConfig(level=logging.INFO)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(title="Pult", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
SESSIONS: dict[str, "Session"] = {}


@dataclass
class Session:
    code: str
    agent: WebSocket
    viewer: Optional[WebSocket] = None
    approved: bool = False
    pending_future: Optional[asyncio.Future] = None
    pending_viewer_id: Optional[str] = None
    pending_viewer_ip: Optional[str] = None


def make_code() -> str:
    while True:
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))
        if code not in SESSIONS:
            return code


def client_ip(websocket: WebSocket) -> str:
    forwarded = websocket.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if websocket.client:
        return websocket.client.host
    return "неизвестен"


async def safe_json(websocket: WebSocket | None, payload: dict) -> None:
    if websocket is None:
        return
    try:
        await websocket.send_json(payload)
    except Exception:
        pass


async def safe_bytes(websocket: WebSocket | None, data: bytes) -> None:
    if websocket is None:
        return
    try:
        await websocket.send_bytes(data)
    except Exception:
        pass


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/viewer")
async def viewer() -> FileResponse:
    return FileResponse(STATIC_DIR / "viewer.html")


@app.get("/download")
async def download_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "download.html")


@app.get("/download/agent", response_model=None)
async def download_agent() -> FileResponse | JSONResponse:
    agent_file = BASE_DIR / "downloads" / "PultAgent-win64.zip"
    if not agent_file.exists():
        return JSONResponse(
            {"error": "Сборка агента ещё не готова"},
            status_code=404,
        )
    return FileResponse(
        agent_file,
        filename="PultAgent-win64.zip",
        media_type="application/zip",
    )


@app.get("/api/health")
async def health() -> dict:
    return {"ok": True, "sessions": len(SESSIONS)}


@app.websocket("/ws/agent")
async def agent_socket(websocket: WebSocket) -> None:
    await websocket.accept()

    code = make_code()
    session = Session(code=code, agent=websocket)
    SESSIONS[code] = session
    logger.info("Agent connected, session %s", code)

    await websocket.send_json({"type": "session", "code": code})

    try:
        while True:
            message = await websocket.receive()

            if message["type"] == "websocket.disconnect":
                break

            if message.get("bytes") is not None:
                if session.viewer is not None and session.approved:
                    await safe_bytes(session.viewer, message["bytes"])
                continue

            raw = message.get("text")
            if not raw:
                continue

            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue

            kind = data.get("type")

            if kind == "approve":
                if (
                    session.pending_future is not None
                    and not session.pending_future.done()
                    and data.get("viewer_id") == session.pending_viewer_id
                ):
                    session.pending_future.set_result(True)
            elif kind == "deny":
                if (
                    session.pending_future is not None
                    and not session.pending_future.done()
                    and data.get("viewer_id") == session.pending_viewer_id
                ):
                    session.pending_future.set_result(False)
            elif kind == "screen_info":
                if session.viewer is not None and session.approved:
                    await safe_json(session.viewer, data)

    except WebSocketDisconnect:
        pass
    except Exception:
        logger.exception("Agent socket error")
    finally:
        SESSIONS.pop(code, None)
        logger.info("Session %s closed", code)

        if session.pending_future is not None and not session.pending_future.done():
            session.pending_future.set_result(False)

        if session.viewer is not None:
            await safe_json(session.viewer, {"type": "agent_left"})


@app.websocket("/ws/viewer")
async def viewer_socket(websocket: WebSocket) -> None:
    await websocket.accept()
    session: Optional[Session] = None

    try:
        first_raw = await websocket.receive_text()
        try:
            first = json.loads(first_raw)
        except json.JSONDecodeError:
            await websocket.send_json({"type": "error", "message": "Некорректный запрос"})
            await websocket.close()
            return

        if first.get("type") != "join":
            await websocket.send_json({"type": "error", "message": "Нужно указать код сессии"})
            await websocket.close()
            return

        code = str(first.get("code", "")).strip().upper()
        session = SESSIONS.get(code)

        if session is None:
            await websocket.send_json({"type": "error", "message": "Сессия не найдена"})
            await websocket.close()
            return

        if session.viewer is not None or session.pending_future is not None:
            await websocket.send_json(
                {"type": "error", "message": "К этой сессии уже подключаются"}
            )
            await websocket.close()
            return

        viewer_id = secrets.token_urlsafe(8)
        loop = asyncio.get_running_loop()
        session.pending_future = loop.create_future()
        session.pending_viewer_id = viewer_id
        session.pending_viewer_ip = client_ip(websocket)

        await websocket.send_json({"type": "waiting"})
        await session.agent.send_json(
            {
                "type": "connection_request",
                "viewer_id": viewer_id,
                "ip": session.pending_viewer_ip,
            }
        )

        approved = False
        cancelled_while_waiting = False
        recv_task: Optional[asyncio.Task] = None

        try:
            recv_task = asyncio.create_task(websocket.receive())
            done, _ = await asyncio.wait(
                {session.pending_future, recv_task},
                timeout=60,
                return_when=asyncio.FIRST_COMPLETED,
            )

            if session.pending_future in done and session.pending_future.result():
                approved = True
            elif recv_task in done:
                message = recv_task.result()
                cancelled_while_waiting = True
                if message.get("type") != "websocket.disconnect":
                    raw = message.get("text") or ""
                    try:
                        payload = json.loads(raw)
                    except json.JSONDecodeError:
                        payload = {}
                    if payload.get("type") == "cancel":
                        logger.info("Viewer cancelled session %s", code)
                if not session.pending_future.done():
                    session.pending_future.set_result(False)
            else:
                cancelled_while_waiting = True
                if not session.pending_future.done():
                    session.pending_future.set_result(False)
        finally:
            if recv_task is not None and not recv_task.done():
                recv_task.cancel()
                try:
                    await recv_task
                except asyncio.CancelledError:
                    pass
                except Exception:
                    pass

        session.pending_future = None
        session.pending_viewer_id = None
        session.pending_viewer_ip = None

        if not approved:
            if cancelled_while_waiting:
                await safe_json(
                    session.agent,
                    {"type": "connection_cancelled", "viewer_id": viewer_id},
                )
            await safe_json(
                websocket,
                {"type": "denied", "message": "Подключение не разрешено"},
            )
            try:
                await websocket.close()
            except Exception:
                pass
            return

        session.viewer = websocket
        session.approved = True

        await websocket.send_json({"type": "approved"})
        await session.agent.send_json({"type": "approved"})

        while True:
            raw = await websocket.receive_text()
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue

            if data.get("type") == "end_session":
                break

            await session.agent.send_json(data)

    except WebSocketDisconnect:
        pass
    except Exception:
        logger.exception("Viewer socket error")
    finally:
        if session is not None and session.viewer is websocket:
            session.viewer = None
            session.approved = False
            await safe_json(session.agent, {"type": "viewer_left"})

        if session is not None and session.pending_future is not None and not session.pending_future.done():
            session.pending_future.set_result(False)
