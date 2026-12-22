from __future__ import annotations

import argparse
import io
import json
import os
import queue
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional

import mss
from PIL import Image, ImageDraw
from pynput import keyboard, mouse
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

import tkinter as tk

DEFAULT_SERVER = "ws://127.0.0.1:8000/ws/agent"
MAX_DIMENSION = 1280
FPS = 10
JPEG_QUALITY = 62


def default_server() -> str:
    env_value = os.environ.get("PULT_SERVER")
    if env_value:
        return env_value

    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().with_name("server.txt"))
    candidates.append(Path(__file__).resolve().parent / "server.txt")

    for path in candidates:
        try:
            if path.is_file():
                value = path.read_text(encoding="utf-8").strip()
                if value:
                    return value
        except OSError:
            pass

    return DEFAULT_SERVER


def set_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            import ctypes

            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def monitor_size() -> tuple[int, int]:
    with mss.MSS() as sct:
        monitor = sct.monitors[1]
        return monitor["width"], monitor["height"]


def make_answer(key: str) -> Optional[Any]:
    if key in ("ctrl", "alt", "shift", "meta"):
        return None

    special = {
        "Enter": keyboard.Key.enter,
        "Backspace": keyboard.Key.backspace,
        "Tab": keyboard.Key.tab,
        "Escape": keyboard.Key.esc,
        "Delete": keyboard.Key.delete,
        "Insert": keyboard.Key.insert,
        "Home": keyboard.Key.home,
        "End": keyboard.Key.end,
        "PageUp": keyboard.Key.page_up,
        "PageDown": keyboard.Key.page_down,
        "ArrowUp": keyboard.Key.up,
        "ArrowDown": keyboard.Key.down,
        "ArrowLeft": keyboard.Key.left,
        "ArrowRight": keyboard.Key.right,
        "CapsLock": keyboard.Key.caps_lock,
        "PrintScreen": keyboard.Key.print_screen,
        "ScrollLock": keyboard.Key.scroll_lock,
        "Pause": keyboard.Key.pause,
    }

    if key in special:
        return special[key]

    if len(key) == 1:
        return keyboard.KeyCode.from_char(key)

    if key.startswith("F") and key[1:].isdigit():
        candidate = getattr(keyboard.Key, f"f{key[1:]}", None)
        if candidate is not None:
            return candidate

    return None


class PultAgent:
    def __init__(self, server_url: str) -> None:
        self.server_url = server_url
        self.ui_queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.stop_event = threading.Event()
        self.capture_event = threading.Event()
        self.state_lock = threading.Lock()
        self.send_lock = threading.Lock()
        self.current_ws: Any = None
        self.screen_width, self.screen_height = monitor_size()
        self.current_code = ""
        self.pending_viewer_id: Optional[str] = None

        self.mouse_controller = mouse.Controller()
        self.keyboard_controller = keyboard.Controller()

        self.root = tk.Tk()
        self.root.title("Pult — удалённая помощь")
        self.root.configure(bg="#0b1220")
        self.root.geometry("470x760")
        self.root.resizable(False, False)
        self.root.protocol("WM_DELETE_WINDOW", self.close)

        self.code_var = tk.StringVar(value="------")
        self.status_var = tk.StringVar(value="Подключение к серверу…")

        self._build_ui()
        self.root.bind("<Alt-a>", lambda _event: self._answer_request(True))
        self.root.bind("<Alt-d>", lambda _event: self._answer_request(False))

        self.network_thread = threading.Thread(target=self._network_loop, daemon=True)
        self.capture_thread = threading.Thread(target=self._capture_loop, daemon=True)
        self.network_thread.start()
        self.capture_thread.start()

        self.root.after(100, self._poll_queue)

    def _build_ui(self) -> None:
        bg = "#0b1220"
        card = "#111a2e"
        border = "#22304d"
        muted = "#8fa0bd"
        accent = "#ff6b3d"

        header = tk.Frame(self.root, bg=bg)
        header.pack(fill="x", padx=28, pady=(26, 0))
        tk.Label(
            header, text="Pult", bg=bg, fg="#ffffff", font=("Segoe UI", 26, "bold")
        ).pack(anchor="w")
        tk.Label(
            header,
            text="Удалённая помощь с компьютера",
            bg=bg,
            fg=muted,
            font=("Segoe UI", 11),
        ).pack(anchor="w", pady=(2, 0))

        code_card = tk.Frame(
            self.root,
            bg=card,
            highlightbackground=border,
            highlightthickness=1,
            bd=0,
        )
        code_card.pack(fill="x", padx=28, pady=(26, 0))

        tk.Label(
            code_card,
            text="КОД ДЛЯ ПОДКЛЮЧЕНИЯ",
            bg=card,
            fg=muted,
            font=("Segoe UI", 9, "bold"),
        ).pack(anchor="w", padx=22, pady=(18, 0))
        tk.Label(
            code_card,
            textvariable=self.code_var,
            bg=card,
            fg="#ffffff",
            font=("Consolas", 40, "bold"),
        ).pack(anchor="w", padx=22, pady=(0, 4))

        self.copy_button = tk.Button(
            code_card,
            text="Скопировать код",
            bg="#1f2a44",
            fg="#ffffff",
            activebackground="#2b3a5c",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            font=("Segoe UI", 10),
            cursor="hand2",
            command=self._copy_code,
        )
        self.copy_button.pack(anchor="w", padx=22, pady=(0, 18), ipadx=10, ipady=6)

        tk.Label(
            self.root,
            text="Передайте код тому, кто помогает. Доступ появится только после\nвашего подтверждения.",
            bg=bg,
            fg=muted,
            font=("Segoe UI", 10),
            justify="left",
        ).pack(anchor="w", padx=28, pady=(18, 0))

        status_card = tk.Frame(
            self.root,
            bg=card,
            highlightbackground=border,
            highlightthickness=1,
        )
        status_card.pack(fill="x", padx=28, pady=(22, 0))
        tk.Label(
            status_card,
            textvariable=self.status_var,
            bg=card,
            fg="#ffffff",
            font=("Segoe UI", 11),
            wraplength=390,
            justify="left",
        ).pack(anchor="w", padx=18, pady=16)

        self.request_frame = tk.Frame(
            self.root,
            bg=card,
            highlightbackground=accent,
            highlightthickness=1,
        )
        tk.Label(
            self.request_frame,
            text="ЗАПРОС НА ПОДКЛЮЧЕНИЕ",
            bg=card,
            fg="#ffb49b",
            font=("Segoe UI", 9, "bold"),
        ).pack(anchor="w", padx=18, pady=(14, 0))
        self.request_label = tk.Label(
            self.request_frame,
            text="",
            bg=card,
            fg="#ffffff",
            font=("Segoe UI", 10),
            wraplength=390,
            justify="left",
        )
        self.request_label.pack(anchor="w", padx=18, pady=(6, 10))
        request_buttons = tk.Frame(self.request_frame, bg=card)
        request_buttons.pack(anchor="w", padx=18, pady=(0, 14))
        self.deny_button = tk.Button(
            request_buttons,
            text="Отклонить",
            bg="#1f2a44",
            fg="#ffffff",
            activebackground="#2b3a5c",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            font=("Segoe UI", 10),
            cursor="hand2",
            command=lambda: self._answer_request(False),
        )
        self.deny_button.pack(side="left", ipadx=12, ipady=6)
        self.allow_button = tk.Button(
            request_buttons,
            text="Разрешить",
            bg=accent,
            fg="#1a0d07",
            activebackground="#ff8a63",
            activeforeground="#1a0d07",
            relief="flat",
            bd=0,
            font=("Segoe UI", 10, "bold"),
            cursor="hand2",
            command=lambda: self._answer_request(True),
        )
        self.allow_button.pack(side="left", padx=(8, 0), ipadx=12, ipady=6)

        self.end_button = tk.Button(
            self.root,
            text="Завершить сеанс",
            bg=accent,
            fg="#1a0d07",
            activebackground="#ff8a63",
            activeforeground="#1a0d07",
            relief="flat",
            bd=0,
            font=("Segoe UI", 11, "bold"),
            cursor="hand2",
            state="disabled",
            command=self._end_session,
        )
        self.end_button.pack(fill="x", padx=28, pady=(22, 0), ipady=9)

        tk.Label(
            self.root,
            text="Windows 10/11 · без звука и файлов · только по вашему подтверждению",
            bg=bg,
            fg="#63738f",
            font=("Segoe UI", 9),
        ).pack(side="bottom", pady=12)

    def _copy_code(self) -> None:
        if not self.current_code:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(self.current_code)
        self.root.update_idletasks()
        self.copy_button.configure(text="Код скопирован")
        self.root.after(1600, lambda: self.copy_button.configure(text="Скопировать код"))

    def _send(self, payload: dict) -> None:
        with self.state_lock:
            ws = self.current_ws
        if ws is None:
            return
        try:
            with self.send_lock:
                ws.send(json.dumps(payload, ensure_ascii=False))
        except Exception:
            pass

    def _send_approval(self, viewer_id: str, approved: bool) -> None:
        self._send(
            {
                "type": "approve" if approved else "deny",
                "viewer_id": viewer_id,
            }
        )

    def _end_session(self) -> None:
        with self.state_lock:
            ws = self.current_ws
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass
        self.end_button.configure(state="disabled")

    def _poll_queue(self) -> None:
        try:
            while True:
                kind, value = self.ui_queue.get_nowait()
                if kind == "code":
                    self.current_code = value
                    self.code_var.set(value)
                elif kind == "status":
                    self.status_var.set(value)
                elif kind == "connected":
                    self.end_button.configure(state="normal" if value else "disabled")
                elif kind == "request":
                    self._show_request(value)
                elif kind == "request_cancelled":
                    self._cancel_request(value)
        except queue.Empty:
            pass
        self.root.after(100, self._poll_queue)

    def _show_request(self, request: dict) -> None:
        viewer_id = request.get("viewer_id")
        ip = request.get("ip", "неизвестен")
        if not viewer_id:
            return

        self.pending_viewer_id = viewer_id
        self.request_label.configure(
            text=(
                f"Пользователь {ip} хочет подключиться.\n\n"
                "Разрешить ему видеть экран и управлять мышью и клавиатурой?"
            )
        )
        if not self.request_frame.winfo_ismapped():
            self.request_frame.pack(
                fill="x",
                padx=28,
                pady=(18, 0),
                before=self.end_button,
            )
        self.status_var.set("Есть запрос на подключение")

        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.focus_force()
        self.root.after(2500, self._drop_topmost)

        try:
            import winsound

            winsound.MessageBeep()
        except Exception:
            pass

    def _drop_topmost(self) -> None:
        try:
            self.root.attributes("-topmost", False)
        except Exception:
            pass

    def _hide_request(self) -> None:
        self.request_frame.pack_forget()
        self.pending_viewer_id = None

    def _answer_request(self, approved: bool) -> None:
        viewer_id = self.pending_viewer_id
        if not viewer_id:
            return

        self._send_approval(viewer_id, approved)
        self._hide_request()
        if approved:
            self.status_var.set("Подключаем…")
        else:
            self.status_var.set("Запрос отклонён. Ожидаем подключение…")

    def _cancel_request(self, viewer_id: Optional[str]) -> None:
        if viewer_id is None or viewer_id == self.pending_viewer_id:
            had_request = self.pending_viewer_id is not None
            self._hide_request()
            if had_request:
                self.status_var.set("Запрос отменён. Ожидаем подключение…")

    def _release_inputs(self) -> None:
        for button in (
            mouse.Button.left,
            mouse.Button.right,
            mouse.Button.middle,
        ):
            try:
                self.mouse_controller.release(button)
            except Exception:
                pass

        for key in (
            keyboard.Key.ctrl_l,
            keyboard.Key.alt_l,
            keyboard.Key.shift,
            keyboard.Key.cmd,
        ):
            try:
                self.keyboard_controller.release(key)
            except Exception:
                pass

    def _network_loop(self) -> None:
        while not self.stop_event.is_set():
            self.ui_queue.put(("status", "Подключение к серверу…"))
            try:
                with connect(
                    self.server_url,
                    max_size=16 * 1024 * 1024,
                    open_timeout=8,
                    ping_interval=20,
                    ping_timeout=20,
                ) as ws:
                    with self.state_lock:
                        self.current_ws = ws
                    self.ui_queue.put(("status", "Ожидаем подключение…"))
                    while not self.stop_event.is_set():
                        message = ws.recv()
                        if isinstance(message, bytes):
                            continue
                        data = json.loads(message)
                        kind = data.get("type")
                        if kind == "session":
                            self.ui_queue.put(("code", data.get("code", "------")))
                        elif kind == "connection_request":
                            self.ui_queue.put(("request", data))
                        elif kind == "connection_cancelled":
                            self.ui_queue.put(
                                ("request_cancelled", data.get("viewer_id"))
                            )
                        elif kind == "approved":
                            self._release_inputs()
                            self.capture_event.set()
                            self.ui_queue.put(("request_cancelled", None))
                            self.ui_queue.put(("connected", True))
                            self.ui_queue.put(
                                ("status", "К вам подключились. Идёт трансляция экрана.")
                            )
                        elif kind == "viewer_left":
                            self.capture_event.clear()
                            self._release_inputs()
                            self.ui_queue.put(("request_cancelled", None))
                            self.ui_queue.put(("connected", False))
                            self.ui_queue.put(
                                ("status", "Сеанс завершён. Ожидаем новое подключение.")
                            )
                        elif kind == "end_session":
                            self.capture_event.clear()
                            self._release_inputs()
                            self.ui_queue.put(("connected", False))
                            self.ui_queue.put(("status", "Сеанс завершён."))
                        elif kind in (
                            "mouse_move",
                            "mouse_down",
                            "mouse_up",
                            "mouse_wheel",
                            "text",
                            "key",
                            "combo",
                        ):
                            self._handle_input(data)
            except ConnectionClosed:
                pass
            except Exception as exc:
                self.ui_queue.put(("status", f"Нет связи с сервером: {exc}"))
            finally:
                self.capture_event.clear()
                self._release_inputs()
                with self.state_lock:
                    self.current_ws = None
                self.ui_queue.put(("request_cancelled", None))
                self.ui_queue.put(("connected", False))
                if not self.stop_event.is_set():
                    self.ui_queue.put(
                        ("status", "Нет связи с сервером. Переподключаемся…")
                    )
            if not self.stop_event.wait(2.0):
                continue

    def _capture_loop(self) -> None:
        while not self.stop_event.is_set():
            if not self.capture_event.wait(0.2):
                continue

            try:
                with mss.MSS() as sct:
                    monitor = sct.monitors[1]
                    self.screen_width = monitor["width"]
                    self.screen_height = monitor["height"]
                    self._send(
                        {
                            "type": "screen_info",
                            "width": self.screen_width,
                            "height": self.screen_height,
                        }
                    )

                    last_frame: Optional[bytes] = None
                    while self.capture_event.is_set() and not self.stop_event.is_set():
                        frame_started = time.monotonic()
                        shot = sct.grab(monitor)
                        image = Image.frombytes("RGB", shot.size, shot.rgb)

                        if max(image.size) > MAX_DIMENSION:
                            image.thumbnail(
                                (MAX_DIMENSION, MAX_DIMENSION),
                                Image.Resampling.BILINEAR,
                            )

                        try:
                            x, y = self.mouse_controller.position
                            scale = image.width / self.screen_width
                            px = int(x * scale)
                            py = int(y * scale)
                            if 0 <= px < image.width and 0 <= py < image.height:
                                draw = ImageDraw.Draw(image)
                                pointer = [
                                    (0, 0),
                                    (0, 21),
                                    (6, 16),
                                    (10, 26),
                                    (14, 24),
                                    (10, 15),
                                    (18, 14),
                                ]
                                shadow = [
                                    (px + dx + 2, py + dy + 2) for dx, dy in pointer
                                ]
                                draw.polygon(shadow, fill=(0, 0, 0))
                                points = [(px + dx, py + dy) for dx, dy in pointer]
                                draw.polygon(points, fill=(255, 255, 255))
                                draw.line(points + [points[0]], fill=(0, 0, 0), width=2)
                        except Exception:
                            pass

                        buffer = io.BytesIO()
                        image.save(buffer, format="JPEG", quality=JPEG_QUALITY)
                        frame = buffer.getvalue()

                        if frame != last_frame:
                            with self.state_lock:
                                ws = self.current_ws
                            if ws is None:
                                break
                            try:
                                with self.send_lock:
                                    ws.send(frame)
                            except Exception:
                                break
                            last_frame = frame

                        elapsed = time.monotonic() - frame_started
                        if elapsed < 1 / FPS:
                            time.sleep(1 / FPS - elapsed)
            except Exception as exc:
                self.ui_queue.put(("status", f"Ошибка захвата экрана: {exc}"))
                self.capture_event.clear()
                time.sleep(0.5)

    def _handle_input(self, data: dict) -> None:
        kind = data.get("type")

        try:
            if kind == "mouse_move":
                x = max(0.0, min(1.0, float(data.get("x", 0))))
                y = max(0.0, min(1.0, float(data.get("y", 0))))
                self.mouse_controller.position = (
                    int(x * self.screen_width),
                    int(y * self.screen_height),
                )
                return

            if kind in ("mouse_down", "mouse_up"):
                buttons = {
                    "left": mouse.Button.left,
                    "right": mouse.Button.right,
                    "middle": mouse.Button.middle,
                }
                button = buttons.get(data.get("button"))
                if button is None:
                    return
                if kind == "mouse_down":
                    self.mouse_controller.press(button)
                else:
                    self.mouse_controller.release(button)
                return

            if kind == "mouse_wheel":
                steps = int(data.get("delta", 0))
                if steps:
                    self.mouse_controller.scroll(0, steps)
                return

            if kind == "text":
                text = str(data.get("text", ""))
                if text:
                    self.keyboard_controller.type(text)
                return

            if kind in ("key", "combo"):
                key_name = str(data.get("key", ""))
                key = make_answer(key_name)
                if key is None:
                    return

                modifiers = list(data.get("modifiers") or [])
                modifier_keys = {
                    "ctrl": keyboard.Key.ctrl_l,
                    "alt": keyboard.Key.alt_l,
                    "shift": keyboard.Key.shift,
                    "meta": keyboard.Key.cmd,
                }
                pressed = []
                for modifier in modifiers:
                    mod_key = modifier_keys.get(modifier)
                    if mod_key is None:
                        continue
                    self.keyboard_controller.press(mod_key)
                    pressed.append(mod_key)

                try:
                    self.keyboard_controller.press(key)
                    self.keyboard_controller.release(key)
                finally:
                    for mod_key in reversed(pressed):
                        self.keyboard_controller.release(mod_key)
                return
        except Exception as exc:
            self.ui_queue.put(("status", f"Ошибка ввода: {exc}"))

    def run(self) -> None:
        self.root.mainloop()

    def close(self) -> None:
        self.stop_event.set()
        self.capture_event.clear()
        with self.state_lock:
            ws = self.current_ws
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass
        self.root.destroy()


def main() -> None:
    parser = argparse.ArgumentParser(description="Pult Agent — удалённая помощь")
    parser.add_argument(
        "--server",
        default=default_server(),
        help="WebSocket-адрес сервера, например ws://127.0.0.1:8000/ws/agent",
    )
    args = parser.parse_args()

    set_dpi_awareness()
    agent = PultAgent(args.server)
    agent.run()


if __name__ == "__main__":
    main()
