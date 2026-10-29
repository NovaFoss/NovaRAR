"""NovaRAR context-menu items for GNOME Files (nautilus-python, API 4.x).

Installed to /usr/share/nautilus-python/extensions/. Requires python3-nautilus.
Every action launches ``novarar`` with an argument list; no shell is involved.
"""

import subprocess

from gi.repository import GObject, Nautilus

try:
    from novarar.core.formats import ARCHIVE_MIME_TYPES
except ImportError:  # extension installed without the Python package on sys.path
    ARCHIVE_MIME_TYPES = (
        "application/zip", "application/vnd.rar", "application/x-rar",
        "application/x-7z-compressed", "application/x-tar", "application/x-compressed-tar",
        "application/x-bzip2-compressed-tar", "application/x-xz-compressed-tar",
        "application/x-zstd-compressed-tar", "application/gzip", "application/x-xz",
    )

_ARCHIVES = frozenset(ARCHIVE_MIME_TYPES)


def _local_paths(files):
    paths = []
    for info in files:
        location = info.get_location()
        path = location.get_path() if location is not None else None
        if path is None:
            return []
        paths.append(path)
    return paths


def _launch(_item, args, paths):
    subprocess.Popen(["novarar", *args, "--", *paths], stdin=subprocess.DEVNULL,
                     start_new_session=True)


class NovaRARMenuProvider(GObject.GObject, Nautilus.MenuProvider):
    def get_file_items(self, files):
        paths = _local_paths(files)
        if not paths:
            return []
        items = []
        if all(info.get_mime_type() in _ARCHIVES for info in files):
            extract = Nautilus.MenuItem(name="NovaRAR::extract_here", label="Extract Here",
                                        tip="Extract with NovaRAR next to the archive")
            extract.connect("activate", _launch, ["--extract-here"], paths)
            items.append(extract)
        compress = Nautilus.MenuItem(name="NovaRAR::compress", label="Compress with NovaRAR…",
                                     tip="Create a new archive from the selection")
        compress.connect("activate", _launch, ["--compress"], paths)
        items.append(compress)
        return items
