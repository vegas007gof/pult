import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from websockets.asyncio.client import connect

ROOT = Path(__file__).resolve().parents[1]
PORT = 8765
WS_URL = f"ws://127.0.0.1:{PORT}"


async def recv_json(ws, label: str, timeout: float = 5.0) -> dict:
    message = await asyncio.wait_for(ws.recv(), timeout)
    if isinstance(message, bytes):
        raise AssertionError(f"{label}: expected JSON, got bytes")
    data = json.loads(message)
    return data


async def new_agent():
    ws = await connect(f"{WS_URL}/ws/agent")
    session = await recv_json(ws, "agent session")
    assert session["type"] == "session"
    assert len(session["code"]) == 6
    return ws, session["code"]


async def test_approve() -> None:
    agent, code = await new_agent()
    viewer = await connect(f"{WS_URL}/ws/viewer")
    await viewer.send(json.dumps({"type": "join", "code": code}))
    assert (await recv_json(viewer, "viewer waiting"))["type"] == "waiting"
    request = await recv_json(agent, "agent request")
    assert request["type"] == "connection_request"

    await agent.send(json.dumps({"type": "approve", "viewer_id": request["viewer_id"]}))
    assert (await recv_json(viewer, "viewer approved"))["type"] == "approved"
    assert (await recv_json(agent, "agent approved"))["type"] == "approved"

    await agent.send(json.dumps({"type": "screen_info", "width": 1280, "height": 720}))
    assert (await recv_json(viewer, "viewer screen_info"))["type"] == "screen_info"

    await agent.send(b"frame")
    frame = await asyncio.wait_for(viewer.recv(), 5)
    assert isinstance(frame, bytes)

    await viewer.send(json.dumps({"type": "mouse_move", "x": 0.5, "y": 0.4}))
    move = await recv_json(agent, "agent mouse_move")
    assert move["type"] == "mouse_move"

    await viewer.send(json.dumps({"type": "end_session"}))
    assert (await recv_json(agent, "agent viewer_left"))["type"] == "viewer_left"

    await viewer.close()
    await agent.close()


async def test_deny() -> None:
    agent, code = await new_agent()
    viewer = await connect(f"{WS_URL}/ws/viewer")
    await viewer.send(json.dumps({"type": "join", "code": code}))
    await recv_json(viewer, "viewer waiting")
    request = await recv_json(agent, "agent request")

    await agent.send(json.dumps({"type": "deny", "viewer_id": request["viewer_id"]}))
    denied = await recv_json(viewer, "viewer denied")
    assert denied["type"] == "denied"

    await viewer.close()
    await agent.close()


async def test_cancel() -> None:
    agent, code = await new_agent()
    viewer = await connect(f"{WS_URL}/ws/viewer")
    await viewer.send(json.dumps({"type": "join", "code": code}))
    await recv_json(viewer, "viewer waiting")
    request = await recv_json(agent, "agent request")

    await viewer.send(json.dumps({"type": "cancel"}))
    cancelled = await recv_json(agent, "agent connection_cancelled")
    assert cancelled["type"] == "connection_cancelled"
    assert cancelled["viewer_id"] == request["viewer_id"]

    await viewer.close()
    await agent.close()


async def run_scenarios() -> None:
    await test_approve()
    await test_deny()
    await test_cancel()


def wait_for_server() -> None:
    url = f"http://127.0.0.1:{PORT}/api/health"
    for _ in range(60):
        try:
            with urllib.request.urlopen(url, timeout=1) as response:
                if response.status == 200:
                    return
        except Exception:
            time.sleep(0.25)
    raise RuntimeError("Сервер не запустился")


def main() -> None:
    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "server.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(PORT),
        ],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    try:
        wait_for_server()
        asyncio.run(run_scenarios())
        print("OK: approve, deny, cancel, frame relay")
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()

        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(server.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )


if __name__ == "__main__":
    main()
