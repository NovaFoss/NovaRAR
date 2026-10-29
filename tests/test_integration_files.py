"""Checks for the desktop-integration files that ship in data/."""

import configparser
import importlib.util
import subprocess
import sys
import types
from pathlib import Path

import pytest

from novarar.core.formats import ARCHIVE_MIME_TYPES

DATA = Path(__file__).resolve().parent.parent / "data"


class _FakeMenuItem:
    def __init__(self, name, label, tip):
        self.name, self.label = name, label
        self.handlers = []

    def connect(self, _signal, callback, *args):
        self.handlers.append((callback, args))

    def activate(self):
        for callback, args in self.handlers:
            callback(self, *args)


class _FakeLocation:
    def __init__(self, path):
        self._path = path

    def get_path(self):
        return self._path


class _FakeFileInfo:
    def __init__(self, path, mime):
        self._path, self._mime = path, mime

    def get_location(self):
        return _FakeLocation(self._path)

    def get_mime_type(self):
        return self._mime


@pytest.fixture
def extension(monkeypatch):
    from gi.repository import GObject

    fake = types.ModuleType("gi.repository.Nautilus")
    fake.MenuItem = _FakeMenuItem
    fake.MenuProvider = type("MenuProvider", (), {})
    monkeypatch.setitem(sys.modules, "gi.repository.Nautilus", fake)
    import gi.repository
    monkeypatch.setattr(gi.repository, "Nautilus", fake, raising=False)
    spec = importlib.util.spec_from_file_location("novarar_nautilus",
                                                  DATA / "nautilus" / "novarar-nautilus.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    calls = []
    monkeypatch.setattr(module.subprocess, "Popen", lambda argv, **kw: calls.append(argv))
    assert GObject  # the extension also imports it
    return module, calls


def test_nautilus_menu_for_archives(extension):
    module, calls = extension
    provider = module.NovaRARMenuProvider()
    items = provider.get_file_items([_FakeFileInfo("/x/a.zip", "application/zip"),
                                     _FakeFileInfo("/x/b.rar", "application/vnd.rar")])
    assert [i.name for i in items] == ["NovaRAR::extract_here", "NovaRAR::compress"]
    items[0].activate()
    assert calls == [["novarar", "--extract-here", "--", "/x/a.zip", "/x/b.rar"]]


def test_nautilus_menu_for_plain_files_and_remote(extension):
    module, _calls = extension
    provider = module.NovaRARMenuProvider()
    items = provider.get_file_items([_FakeFileInfo("/x/notes.txt", "text/plain")])
    assert [i.name for i in items] == ["NovaRAR::compress"]
    assert provider.get_file_items([_FakeFileInfo(None, "application/zip")]) == []


def test_desktop_file_lists_all_mime_types():
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str
    parser.read(DATA / "io.github.novarar.NovaRAR.desktop")
    mimes = set(filter(None, parser["Desktop Entry"]["MimeType"].split(";")))
    assert mimes == set(ARCHIVE_MIME_TYPES)


@pytest.mark.skipif(subprocess.run(["which", "desktop-file-validate"], capture_output=True).returncode,
                    reason="desktop-file-utils not installed")
def test_desktop_file_validates():
    subprocess.run(["desktop-file-validate", str(DATA / "io.github.novarar.NovaRAR.desktop")],
                   check=True)


@pytest.mark.skipif(subprocess.run(["which", "appstreamcli"], capture_output=True).returncode,
                    reason="appstream not installed")
def test_metainfo_validates():
    subprocess.run(["appstreamcli", "validate", "--no-net",
                    str(DATA / "io.github.novarar.NovaRAR.metainfo.xml")], check=True,
                   capture_output=True)
