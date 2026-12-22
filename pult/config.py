from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Optional


def default_config_path() -> Path:
    override = os.environ.get("PULT_CONFIG")
    if override:
        return Path(override)
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "Pult" / "config.json"
    return Path.home() / ".pult" / "config.json"


class ConfigStore:
    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = path or default_config_path()
        self.lock = threading.Lock()
        self.data: dict = self._load()

    def _load(self) -> dict:
        try:
            raw = self.path.read_text(encoding="utf-8")
            data = json.loads(raw)
            if isinstance(data, dict):
                return data
        except (OSError, json.JSONDecodeError):
            pass
        return {}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(self.data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def password_state(self) -> tuple[bool, Optional[str], Optional[str]]:
        with self.lock:
            return (
                bool(self.data.get("password_enabled")),
                self.data.get("password_salt") or None,
                self.data.get("password_key") or None,
            )

    def set_password(
        self,
        enabled: bool,
        salt: Optional[str] = None,
        key: Optional[str] = None,
    ) -> None:
        with self.lock:
            if salt is not None:
                self.data["password_salt"] = salt
            if key is not None:
                self.data["password_key"] = key
            self.data["password_enabled"] = bool(enabled)
            self._save()
