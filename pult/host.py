from __future__ import annotations

import base64
import json
import queue
import secrets
import socket
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from websockets.exceptions import ConnectionClosed
from websockets.sync.server import ServerConnection, serve

from .auth import create_nonce, verify_auth
from .capture import ScreenCapture, primary_monitor_size
from .input import InputInjector

INPUT_TYPES = {
    "mouse_move",
    "mouse_down",
    "mouse_up",
    "mouse_wheel",
    "text",
    "key",
    "combo",
}


@dataclass
class ApprovalRequest:
    client_name: str
    client_ip: str
    event: threading.Event = field(default_factory=threading.Event)
    approved: bool = False
    request_id: str = field(default_factory=lambda: secrets.token_hex(4))


class HostServer:
    def __init__(
        self,
        events: queue.Queue,
        password_provider: Callable[[], tuple[bool, Optional[str], Optional[str]]],
    ) -> None:
        self.events = events
        self.password_provider = password_provider

        self.lock = threading.Lock()
        self.send_lock = threading.Lock()
        self.stop_event = threading.Event()
        self._active = False
        self._active_ws: Optional[ServerConnection] = None
        self._pending_request: Optional[ApprovalRequest] = None
        self._server = None
        self._thread: Optional[threading.Thread] = None
        self.running = False
        self.port: Optional[int] = None

    def start(self, port: int) -> None:
        if self.running:
            return
        self.stop_event.clear()
        self._server = serve(
            self._handle_client,
            host="0.0.0.0",
            port=port,
            max_size=16 * 1024 * 1024,
            max_queue=64,
            compression=None,
        )
        self.port = port
        self.running = True
        self._thread = threading.Thread(target=self._serve_loop, daemon=True)
        self._thread.start()

    def disconnect_client(self) -> None:
        with self.lock:
            pending = self._pending_request
            ws = self._active_ws

        if pending is not None:
            pending.approved = False
            pending.event.set()

        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass

    def stop(self) -> None:
        if not self.running and self._server is None:
            return
        self.stop_event.set()

        with self.lock:
            pending = self._pending_request
            ws = self._active_ws

        if pending is not None:
            pending.approved = False
            pending.event.set()

        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass

        server = self._server
        if server is not None:
            try:
                server.shutdown(close_connections=True)
            except Exception:
                pass

        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=3)

        self._server = None
        self._thread = None
        self.running = False

    def _serve_loop(self) -> None:
        try:
            if self._server is not None:
                self._server.serve_forever()
        except Exception as exc:
            if not self.stop_event.is_set():
                self.events.put(("error", f"Сервер подключений остановлен: {exc}"))

    def _send_json(self, ws: ServerConnection, payload: dict) -> bool:
        try:
            with self.send_lock:
                ws.send(json.dumps(payload, ensure_ascii=False))
            return True
        except Exception:
            return False

    def _send_binary(self, ws: ServerConnection, payload: bytes) -> bool:
        try:
            with self.send_lock:
                ws.send(payload)
            return True
        except Exception:
            return False

    def _claim_connection(self, ws: ServerConnection) -> bool:
        with self.lock:
            if self._active:
                return False
            self._active = True
            self._active_ws = ws
            return True

    def _release_connection(self) -> None:
        with self.lock:
            self._active = False
            self._active_ws = None
            self._pending_request = None

    def _handle_client(self, ws: ServerConnection) -> None:
        ip = ws.remote_address[0] if ws.remote_address else "неизвестен"
        if not self._claim_connection(ws):
            self._send_json(
                ws,
                {"type": "error", "message": "Уже есть активное подключение"},
            )
            try:
                ws.close()
            except Exception:
                pass
            return

        client_name = ""
        session_active = False
        capture: Optional[ScreenCapture] = None
        injector: Optional[InputInjector] = None

        try:
            password_enabled, salt_b64, key_b64 = self.password_provider()
            salt = base64.b64decode(salt_b64) if password_enabled and salt_b64 else None
            key = base64.b64decode(key_b64) if password_enabled and key_b64 else None
            if password_enabled and (salt is None or key is None):
                self._send_json(
                    ws,
                    {"type": "error", "message": "Пароль не настроен на этом компьютере"},
                )
                return

            nonce = create_nonce()
            hello = {
                "type": "server_hello",
                "version": 1,
                "name": socket.gethostname(),
                "password_required": bool(password_enabled),
                "salt": base64.b64encode(salt).decode("ascii") if salt else None,
                "nonce": base64.b64encode(nonce).decode("ascii"),
            }
            if not self._send_json(ws, hello):
                return

            message = ws.recv(timeout=10)
            if not isinstance(message, str):
                return
            data = json.loads(message)
            if data.get("type") != "client_hello":
                self._send_json(ws, {"type": "error", "message": "Некорректный запрос"})
                return

            client_name = str(data.get("name") or "Клиент")[:80]

            if password_enabled:
                if not verify_auth(key or b"", nonce, data.get("auth")):
                    self.events.put(
                        ("auth_failed", {"name": client_name, "ip": ip})
                    )
                    self._send_json(
                        ws,
                        {"type": "denied", "message": "Неверный пароль"},
                    )
                    time.sleep(1.0)
                    return
                if not self._send_json(ws, {"type": "accepted"}):
                    return
            else:
                request = ApprovalRequest(client_name=client_name, client_ip=ip)
                with self.lock:
                    self._pending_request = request
                self.events.put(("request", request))

                deadline = time.monotonic() + 60
                while time.monotonic() < deadline:
                    if request.event.wait(0.2):
                        break
                    if self.stop_event.is_set():
                        break

                with self.lock:
                    if self._pending_request is request:
                        self._pending_request = None
                self.events.put(("request_closed", request))

                if not request.approved:
                    self._send_json(
                        ws,
                        {"type": "denied", "message": "Подключение отклонено"},
                    )
                    return
                if not self._send_json(ws, {"type": "accepted"}):
                    return

            session_active = True
            self.events.put(
                (
                    "session_started",
                    {
                        "name": client_name,
                        "ip": ip,
                        "mode": "password" if password_enabled else "approval",
                    },
                )
            )

            width, height = primary_monitor_size()
            injector = InputInjector(width, height)

            def send_screen_info(w: int, h: int) -> bool:
                return self._send_json(
                    ws,
                    {"type": "screen_info", "width": w, "height": h},
                )

            def send_frame(frame: bytes) -> bool:
                return self._send_binary(ws, frame)

            def capture_error(message: str) -> None:
                self.events.put(("error", f"Ошибка захвата экрана: {message}"))

            capture = ScreenCapture(
                send_frame=send_frame,
                send_screen_info=send_screen_info,
                on_error=capture_error,
            )
            capture.start()

            while not self.stop_event.is_set():
                try:
                    incoming = ws.recv(timeout=0.5)
                except TimeoutError:
                    continue

                if isinstance(incoming, bytes):
                    continue

                try:
                    payload = json.loads(incoming)
                except json.JSONDecodeError:
                    continue

                kind = payload.get("type")
                if kind == "end_session":
                    break
                if kind in INPUT_TYPES:
                    try:
                        injector.handle(payload)
                    except Exception as exc:
                        self.events.put(("error", f"Ошибка ввода: {exc}"))

        except ConnectionClosed:
            pass
        except TimeoutError:
            pass
        except Exception as exc:
            self.events.put(("error", f"Ошибка подключения: {exc}"))
        finally:
            if capture is not None:
                capture.stop()
            if injector is not None:
                injector.release_all()
            if session_active:
                self.events.put(
                    ("session_ended", {"name": client_name, "ip": ip})
                )
            try:
                ws.close()
            except Exception:
                pass
            self._release_connection()
