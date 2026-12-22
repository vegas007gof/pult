from __future__ import annotations

from typing import Any, Optional

from pynput import keyboard, mouse


def make_key(key: str) -> Optional[Any]:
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


class InputInjector:
    def __init__(self, screen_width: int, screen_height: int) -> None:
        self.mouse_controller = mouse.Controller()
        self.keyboard_controller = keyboard.Controller()
        self.screen_width = screen_width
        self.screen_height = screen_height

    def handle(self, data: dict) -> None:
        kind = data.get("type")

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
            key = make_key(key_name)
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

    def release_all(self) -> None:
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
