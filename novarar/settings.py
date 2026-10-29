"""User preferences stored as JSON in the XDG config directory.

A plain file is used instead of GSettings so NovaRAR runs from a source
checkout without installing a compiled schema.
"""

from __future__ import annotations

import json
import os
import tempfile

DEFAULTS: dict[str, object] = {
    "color_scheme": "system",        # system | light | dark
    "conflict_policy": "ask",        # ask | overwrite | skip | rename
    "extract_subfolder": True,
    "open_after_extract": False,
    "default_format": "zip",
    "default_level": 6,
    "window_width": 980,
    "window_height": 640,
}


def config_dir() -> str:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "novarar")


class Settings:
    def __init__(self, path: str | None = None):
        self.path = path or os.path.join(config_dir(), "settings.json")
        self._values = dict(DEFAULTS)
        self._listeners: list = []
        try:
            with open(self.path, encoding="utf-8") as fh:
                stored = json.load(fh)
            if isinstance(stored, dict):
                for key, value in stored.items():
                    if key in DEFAULTS and isinstance(value, type(DEFAULTS[key])):
                        self._values[key] = value
        except (OSError, ValueError):
            pass

    def __getitem__(self, key: str):
        return self._values[key]

    def __setitem__(self, key: str, value) -> None:
        if key not in DEFAULTS:
            raise KeyError(key)
        if self._values.get(key) == value:
            return
        self._values[key] = value
        self.save()
        for listener in self._listeners:
            listener(key, value)

    def connect(self, callback) -> None:
        self._listeners.append(callback)

    def save(self) -> None:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(self.path), prefix=".settings.")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self._values, fh, indent=2)
            os.replace(tmp, self.path)
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass
