from __future__ import annotations

import io
import time
import tkinter as tk
from typing import Optional

from PIL import Image, ImageTk

from .client import ClientSession

SPECIAL_KEYS = {
    "Return": "Enter",
    "KP_Enter": "Enter",
    "BackSpace": "Backspace",
    "Tab": "Tab",
    "Escape": "Escape",
    "Delete": "Delete",
    "Insert": "Insert",
    "Home": "Home",
    "End": "End",
    "Prior": "PageUp",
    "Next": "PageDown",
    "Up": "ArrowUp",
    "Down": "ArrowDown",
    "Left": "ArrowLeft",
    "Right": "ArrowRight",
    "Caps_Lock": "CapsLock",
    "Print": "PrintScreen",
    "Scroll_Lock": "ScrollLock",
    "Pause": "Pause",
}

MODIFIER_KEYS = {
    "Shift_L",
    "Shift_R",
    "Control_L",
    "Control_R",
    "Alt_L",
    "Alt_R",
    "Meta_L",
    "Meta_R",
    "Super_L",
    "Super_R",
}

KEYSYM_CHARS = {
    "minus": "-",
    "plus": "+",
    "equal": "=",
    "underscore": "_",
    "bracketleft": "[",
    "bracketright": "]",
    "braceleft": "{",
    "braceright": "}",
    "backslash": "\\",
    "bar": "|",
    "semicolon": ";",
    "colon": ":",
    "apostrophe": "'",
    "quotedbl": '"',
    "grave": "`",
    "asciitilde": "~",
    "comma": ",",
    "less": "<",
    "period": ".",
    "greater": ">",
    "slash": "/",
    "question": "?",
}

MASK_SHIFT = 0x1
MASK_CONTROL = 0x4
MASK_ALT = 0x20000
MASK_ALT_X11 = 0x8


class RemoteWindow:
    def __init__(
        self,
        root: tk.Tk,
        session: ClientSession,
        host_name: str,
        on_close,
    ) -> None:
        self.root = root
        self.session = session
        self.on_close = on_close
        self.window = tk.Toplevel(root)
        self.window.title(f"Pult — {host_name}")
        self.window.geometry("1000x800")
        self.window.minsize(640, 480)
        self.window.configure(bg="#070b14")
        self.window.protocol("WM_DELETE_WINDOW", self._request_close)

        self.photo: Optional[ImageTk.PhotoImage] = None
        self.image_item: Optional[int] = None
        self.image_rect: Optional[tuple[int, int, int, int]] = None
        self.last_frame: Optional[bytes] = None
        self.last_seq = 0
        self.last_move = 0.0
        self.fullscreen = False
        self.auto_sized = False

        self._build_ui()
        self.window.after(50, self._poll_frames)
        self.window.after_idle(self._focus_canvas)

    def _build_ui(self) -> None:
        bg = "#0b1220"
        toolbar = tk.Frame(self.window, bg=bg)
        toolbar.pack(fill="x", padx=10, pady=(10, 6))

        tk.Button(
            toolbar,
            text="Завершить",
            bg="#ff6b3d",
            fg="#1a0d07",
            activebackground="#ff8a63",
            activeforeground="#1a0d07",
            relief="flat",
            bd=0,
            font=("Segoe UI", 10, "bold"),
            cursor="hand2",
            command=self._request_close,
        ).pack(side="left", ipadx=14, ipady=6)

        self.fullscreen_button = tk.Button(
            toolbar,
            text="Во весь экран",
            bg="#1f2a44",
            fg="#ffffff",
            activebackground="#2b3a5c",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            font=("Segoe UI", 10),
            cursor="hand2",
            command=self._toggle_fullscreen,
        )
        self.fullscreen_button.pack(side="left", padx=(8, 0), ipadx=12, ipady=6)

        tk.Label(
            toolbar,
            text="Текст",
            bg=bg,
            fg="#90a0bb",
            font=("Segoe UI", 9),
        ).pack(side="left", padx=(18, 8))

        tk.Button(
            toolbar,
            text="Отправить",
            bg="#1f2a44",
            fg="#ffffff",
            activebackground="#2b3a5c",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            font=("Segoe UI", 10),
            cursor="hand2",
            command=self._send_text,
        ).pack(side="right", ipadx=12, ipady=6)

        self.text_input = tk.Entry(
            toolbar,
            bg="#0a1221",
            fg="#ffffff",
            insertbackground="#ffffff",
            relief="flat",
            bd=0,
            highlightbackground="#1e2b45",
            highlightthickness=1,
            font=("Segoe UI", 11),
        )
        self.text_input.pack(side="right", fill="x", expand=True, padx=(8, 8), ipady=5)
        self.text_input.bind("<Return>", lambda _event: self._send_text())

        self.canvas = tk.Canvas(
            self.window,
            bg="#000000",
            highlightthickness=0,
            takefocus=1,
        )
        self.canvas.pack(fill="both", expand=True, padx=10, pady=(0, 10))

        self.canvas.bind("<ButtonPress-1>", self._mouse_down)
        self.canvas.bind("<ButtonRelease-1>", self._mouse_up)
        self.canvas.bind("<ButtonPress-2>", self._mouse_down)
        self.canvas.bind("<ButtonRelease-2>", self._mouse_up)
        self.canvas.bind("<ButtonPress-3>", self._mouse_down)
        self.canvas.bind("<ButtonRelease-3>", self._mouse_up)
        self.canvas.bind("<Motion>", self._mouse_move)
        self.canvas.bind("<MouseWheel>", self._mouse_wheel)
        self.canvas.bind("<KeyPress>", self._key_press)
        self.canvas.bind("<Configure>", self._canvas_resized)

    def _focus_canvas(self) -> None:
        self.canvas.focus_set()

    def _request_close(self) -> None:
        self.on_close()

    def destroy(self) -> None:
        try:
            self.window.destroy()
        except Exception:
            pass

    def update_frame(self) -> None:
        if self.session is None:
            return
        seq, frame = self.session.get_latest_frame(self.last_seq)
        if frame is None:
            return
        self.last_seq = seq
        self.last_frame = frame
        self._draw_frame(frame)

    def _poll_frames(self) -> None:
        try:
            self.update_frame()
        finally:
            try:
                self.window.after(50, self._poll_frames)
            except tk.TclError:
                pass

    def _draw_frame(self, frame: bytes) -> None:
        try:
            image = Image.open(io.BytesIO(frame))
            image.load()
        except Exception:
            return

        if not self.auto_sized:
            self._auto_size(image.width, image.height)
            self.auto_sized = True

        width = max(1, self.canvas.winfo_width())
        height = max(1, self.canvas.winfo_height())
        if width <= 1 or height <= 1:
            width, height = image.width, image.height

        image.thumbnail((width, height), Image.Resampling.BILINEAR)
        photo = ImageTk.PhotoImage(image)
        x = (width - image.width) // 2
        y = (height - image.height) // 2

        if self.image_item is None:
            self.image_item = self.canvas.create_image(
                x, y, anchor="nw", image=photo
            )
        else:
            self.canvas.coords(self.image_item, x, y)
            self.canvas.itemconfigure(self.image_item, image=photo)

        self.photo = photo
        self.image_rect = (x, y, image.width, image.height)
        try:
            self.canvas.configure(cursor="none")
        except tk.TclError:
            pass

    def _auto_size(self, image_width: int, image_height: int) -> None:
        screen_width = self.window.winfo_screenwidth()
        screen_height = self.window.winfo_screenheight()
        toolbar_height = 70
        available_width = max(420, min(1200, screen_width - 120))
        available_height = max(420, min(950, screen_height - 160))
        scale = min(
            available_width / max(1, image_width),
            (available_height - toolbar_height) / max(1, image_height),
        )
        scale = max(0.25, scale)
        window_width = max(480, int(image_width * scale) + 20)
        window_height = max(420, int(image_height * scale) + toolbar_height + 20)
        self.window.geometry(f"{window_width}x{window_height}")

    def _canvas_resized(self, _event: tk.Event) -> None:
        if self.last_frame is not None:
            self._draw_frame(self.last_frame)

    def _normalize(self, event: tk.Event) -> Optional[tuple[float, float]]:
        if self.image_rect is None:
            return None
        x0, y0, width, height = self.image_rect
        if width <= 0 or height <= 0:
            return None
        if not (x0 <= event.x < x0 + width and y0 <= event.y < y0 + height):
            return None
        return (event.x - x0) / width, (event.y - y0) / height

    def _send_input(self, payload: dict) -> None:
        if self.session is not None:
            self.session.send_json(payload)

    def _mouse_down(self, event: tk.Event) -> str:
        self.canvas.focus_set()
        if event.num not in (1, 2, 3):
            return "break"
        button = {1: "left", 2: "middle", 3: "right"}[event.num]
        point = self._normalize(event)
        if point is None:
            return "break"
        self._send_input({"type": "mouse_move", "x": point[0], "y": point[1]})
        self._send_input({"type": "mouse_down", "button": button})
        return "break"

    def _mouse_up(self, event: tk.Event) -> str:
        if event.num not in (1, 2, 3):
            return "break"
        button = {1: "left", 2: "middle", 3: "right"}[event.num]
        self._send_input({"type": "mouse_up", "button": button})
        return "break"

    def _mouse_move(self, event: tk.Event) -> str:
        now = time.monotonic()
        if now - self.last_move < 0.03:
            return "break"
        point = self._normalize(event)
        if point is None:
            return "break"
        self.last_move = now
        self._send_input({"type": "mouse_move", "x": point[0], "y": point[1]})
        return "break"

    def _mouse_wheel(self, event: tk.Event) -> str:
        if event.delta:
            steps = int(event.delta / 120)
            if steps:
                self._send_input({"type": "mouse_wheel", "delta": steps})
        return "break"

    def _key_press(self, event: tk.Event) -> str:
        keysym = event.keysym
        if keysym in MODIFIER_KEYS:
            return "break"

        if keysym == "Escape" and self.fullscreen:
            self._toggle_fullscreen()
            return "break"

        char = event.char
        printable = len(char) == 1 and ord(char) >= 32
        ctrl = bool(event.state & MASK_CONTROL)
        shift = bool(event.state & MASK_SHIFT)
        alt = bool(event.state & MASK_ALT) or bool(event.state & MASK_ALT_X11)

        key_name = SPECIAL_KEYS.get(keysym)
        if key_name is None and keysym.startswith("F") and keysym[1:].isdigit():
            key_name = keysym

        modifiers = []
        if ctrl:
            modifiers.append("ctrl")
        if alt:
            modifiers.append("alt")
        if shift:
            modifiers.append("shift")

        if ctrl or alt:
            if key_name is not None:
                combo_key = key_name
            elif len(keysym) == 1 and keysym.isprintable():
                combo_key = keysym.lower()
            elif keysym in KEYSYM_CHARS:
                combo_key = KEYSYM_CHARS[keysym]
            elif printable:
                combo_key = char.lower() if char.isalpha() else char
            else:
                return "break"
            self._send_input(
                {"type": "combo", "key": combo_key, "modifiers": modifiers}
            )
            return "break"

        if printable:
            self._send_input({"type": "text", "text": char})
            return "break"

        if key_name is not None:
            if shift:
                self._send_input(
                    {"type": "combo", "key": key_name, "modifiers": ["shift"]}
                )
            else:
                self._send_input({"type": "key", "key": key_name})
        return "break"

    def _send_text(self) -> None:
        text = self.text_input.get()
        if text:
            self._send_input({"type": "text", "text": text})
        self.text_input.delete(0, tk.END)
        self.canvas.focus_set()

    def _toggle_fullscreen(self) -> None:
        self.fullscreen = not self.fullscreen
        self.window.attributes("-fullscreen", self.fullscreen)
        self.fullscreen_button.configure(
            text="Выйти из полного экрана" if self.fullscreen else "Во весь экран"
        )
        self.canvas.focus_set()
