"""UI helpers and settings that do not need a display."""

import json

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from novarar.settings import DEFAULTS, Settings  # noqa: E402
from novarar.ui.util import archive_stem, format_ratio, format_size  # noqa: E402


def test_archive_stem():
    assert archive_stem("/x/photos.tar.gz") == "photos"
    assert archive_stem("/x/backup.2024.zip") == "backup.2024"
    assert archive_stem("/x/set.part1.rar") == "set.part1"
    assert archive_stem("/x/noext") == "noext"


def test_formatting():
    assert format_size(None) == "—"
    assert format_size(2048).endswith("kB")
    assert format_ratio(0.254) == "25 %"
    assert format_ratio(None) == "—"


def test_settings_roundtrip_and_validation(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"default_level": "nine", "conflict_policy": "skip", "bogus": 1}))
    settings = Settings(str(path))
    assert settings["default_level"] == DEFAULTS["default_level"]  # wrong type ignored
    assert settings["conflict_policy"] == "skip"
    seen = []
    settings.connect(lambda key, value: seen.append((key, value)))
    settings["color_scheme"] = "dark"
    assert seen == [("color_scheme", "dark")]
    assert Settings(str(path))["color_scheme"] == "dark"
    assert "bogus" not in json.loads(path.read_text())
