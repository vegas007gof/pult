from __future__ import annotations

import io
import threading
import time
from typing import Callable, Optional

import mss
from PIL import Image, ImageDraw
from pynput import mouse

MAX_DIMENSION = 1280
FPS = 10
JPEG_QUALITY = 62


def primary_monitor_size() -> tuple[int, int]:
    with mss.MSS() as sct:
        monitor = sct.monitors[1]
        return monitor["width"], monitor["height"]


class ScreenCapture:
    def __init__(
        self,
        send_frame: Callable[[bytes], bool],
        send_screen_info: Callable[[int, int], bool],
        on_error: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.send_frame = send_frame
        self.send_screen_info = send_screen_info
        self.on_error = on_error
        self.stop_event = threading.Event()
        self.thread: Optional[threading.Thread] = None
        self.mouse_controller = mouse.Controller()
        self.screen_width, self.screen_height = primary_monitor_size()

    def start(self) -> None:
        if self.thread is not None and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()

    def _draw_cursor(self, image: Image.Image) -> None:
        try:
            x, y = self.mouse_controller.position
            scale = image.width / self.screen_width
            px = int(x * scale)
            py = int(y * scale)
            if not (0 <= px < image.width and 0 <= py < image.height):
                return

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
            shadow = [(px + dx + 2, py + dy + 2) for dx, dy in pointer]
            draw.polygon(shadow, fill=(0, 0, 0))
            points = [(px + dx, py + dy) for dx, dy in pointer]
            draw.polygon(points, fill=(255, 255, 255))
            draw.line(points + [points[0]], fill=(0, 0, 0), width=2)
        except Exception:
            pass

    def _run(self) -> None:
        try:
            with mss.MSS() as sct:
                monitor = sct.monitors[1]
                self.screen_width = monitor["width"]
                self.screen_height = monitor["height"]
                if not self.send_screen_info(self.screen_width, self.screen_height):
                    return

                last_frame: Optional[bytes] = None
                while not self.stop_event.is_set():
                    frame_started = time.monotonic()
                    shot = sct.grab(monitor)
                    image = Image.frombytes("RGB", shot.size, shot.rgb)

                    if max(image.size) > MAX_DIMENSION:
                        image.thumbnail(
                            (MAX_DIMENSION, MAX_DIMENSION),
                            Image.Resampling.BILINEAR,
                        )

                    self._draw_cursor(image)

                    buffer = io.BytesIO()
                    image.save(buffer, format="JPEG", quality=JPEG_QUALITY)
                    frame = buffer.getvalue()

                    if frame != last_frame:
                        if not self.send_frame(frame):
                            return
                        last_frame = frame

                    elapsed = time.monotonic() - frame_started
                    if elapsed < 1 / FPS:
                        time.sleep(1 / FPS - elapsed)
        except Exception as exc:
            if not self.stop_event.is_set() and self.on_error is not None:
                self.on_error(str(exc))
