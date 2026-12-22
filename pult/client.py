from __future__ import annotations

import base64
import json
import queue
import secrets
import socket
import threading
import time
from typing import Optional

from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

from .auth import compute_auth, derive_password_key


class ClientSession:
    def __init__(
        self,
        events: queue.Queue,
        ip: str,
        port: int,
        password: str,
    ) -> None:
        self.events = events
        self.ip = ip
        self.port = port
        self.password = password
        self.session_id = secrets.token_hex(4)
        self.host_name = ""
        self.ws = None
        self.stop_event = threading.Event()
        self.state_lock = threading.Lock()
        self.frame_lock = threading.Lock()
        self.frame_seq = 0
        self.latest_frame: Optional[bytes] = None
        self.thread: Optional[threading.Thread] = None

    def start(self) -> None:
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _emit(self, kind: str, payload: Optional[dict] = None) -> None:
        self.events.put(("client_event", self, kind, payload or {}))

    def _run(self) -> None:
        accepted = False
        try:
            with connect(
                f"ws://{self.ip}:{self.port}/ws",
                max_size=16 * 1024 * 1024,
                max_queue=64,
                open_timeout=5,
                ping_interval=20,
                ping_timeout=20,
                compression=None,
                proxy=None,
            ) as ws:
                with self.state_lock:
                    self.ws = ws

                raw = ws.recv(timeout=10)
                if not isinstance(raw, str):
                    self._emit("error", {"message": "Некорректный ответ сервера"})
                    return
                hello = json.loads(raw)
                if hello.get("type") != "server_hello":
                    self._emit("error", {"message": "Некорректный ответ сервера"})
                    return

                self.host_name = str(hello.get("name") or "Компьютер")
                password_required = bool(hello.get("password_required"))
                auth = None

                if password_required:
                    salt_b64 = hello.get("salt")
                    nonce_b64 = hello.get("nonce")
                    if not salt_b64 or not nonce_b64:
                        self._emit("error", {"message": "Сервер не прислал параметры пароля"})
                        return
                    if not self.password:
                        self._emit("error", {"message": "Этот компьютер требует пароль"})
                        return
                    salt = base64.b64decode(salt_b64)
                    nonce = base64.b64decode(nonce_b64)
                    key = derive_password_key(self.password, salt)
                    auth = compute_auth(key, nonce)
                    self.password = ""

                ws.send(
                    json.dumps(
                        {
                            "type": "client_hello",
                            "version": 1,
                            "name": socket.gethostname(),
                            "auth": auth,
                        },
                        ensure_ascii=False,
                    )
                )
                self._emit(
                    "waiting",
                    {
                        "host": self.host_name,
                        "password_required": password_required,
                    },
                )

                while True:
                    raw = ws.recv(timeout=70)
                    if isinstance(raw, bytes):
                        continue
                    data = json.loads(raw)
                    kind = data.get("type")
                    if kind == "accepted":
                        break
                    if kind == "denied":
                        self._emit("error", {"message": data.get("message") or "Подключение отклонено"})
                        return
                    if kind == "error":
                        self._emit("error", {"message": data.get("message") or "Ошибка подключения"})
                        return

                accepted = True
                self._emit("accepted", {"host": self.host_name})

                while not self.stop_event.is_set():
                    try:
                        raw = ws.recv(timeout=0.5)
                    except TimeoutError:
                        continue

                    if isinstance(raw, bytes):
                        with self.frame_lock:
                            self.frame_seq += 1
                            self.latest_frame = raw
                        continue

                    try:
                        data = json.loads(raw)
                    except json.JSONDecodeError:
                        continue

                    kind = data.get("type")
                    if kind == "error":
                        self._emit("error", {"message": data.get("message") or "Ошибка сеанса"})
                    elif kind in ("session_end", "ended"):
                        self._emit("ended", {})
                        break
        except ConnectionClosed:
            pass
        except TimeoutError:
            self._emit("error", {"message": "Компьютер не ответил вовремя"})
        except OSError:
            self._emit(
                "error",
                {"message": "Не удалось подключиться. Проверьте адрес, сеть и брандмауэр."},
            )
        except Exception as exc:
            self._emit("error", {"message": f"Ошибка подключения: {exc}"})
        finally:
            with self.state_lock:
                self.ws = None
            self._emit("closed", {"accepted": accepted})

    def send_json(self, payload: dict) -> bool:
        with self.state_lock:
            ws = self.ws
        if ws is None:
            return False
        try:
            ws.send(json.dumps(payload, ensure_ascii=False))
            return True
        except Exception:
            return False

    def get_latest_frame(self, last_seq: int) -> tuple[int, Optional[bytes]]:
        with self.frame_lock:
            if self.frame_seq == last_seq:
                return last_seq, None
            return self.frame_seq, self.latest_frame

    def close(self) -> None:
        self.stop_event.set()
        with self.state_lock:
            ws = self.ws
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass
