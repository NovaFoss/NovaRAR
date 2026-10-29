"""Multi-volume archive detection (``x.part1.rar``…, ``x.rar``/``x.r00``…)."""

from __future__ import annotations

import os
import re

_PART = re.compile(r"^(?P<stem>.*\.part)(?P<num>\d+)(?P<ext>\.rar)$", re.IGNORECASE)
_OLD = re.compile(r"^(?P<stem>.*)\.(?:rar|r(?P<num>\d{2,3}))$", re.IGNORECASE)


def volume_set(path: str) -> list[str]:
    """Return all volumes of the set containing ``path``, first volume first.

    A single-file archive yields ``[path]``. Parts are discovered on disk and
    the sequence stops at the first missing volume.
    """
    directory, name = os.path.split(os.path.abspath(path))
    match = _PART.match(name)
    if match:
        width = len(match["num"])
        vols = []
        n = 1
        while True:
            candidate = os.path.join(directory, f"{match['stem']}{n:0{width}d}{match['ext']}")
            if not os.path.isfile(candidate):
                break
            vols.append(candidate)
            n += 1
        return vols or [os.path.abspath(path)]
    match = _OLD.match(name)
    if match:
        stem = match["stem"]
        first = _find_case_insensitive(directory, f"{stem}.rar")
        if first is None:
            return [os.path.abspath(path)]
        vols = [first]
        n = 0
        while True:
            nxt = _find_case_insensitive(directory, f"{stem}.r{n:02d}")
            if nxt is None:
                break
            vols.append(nxt)
            n += 1
        return vols
    return [os.path.abspath(path)]


def first_volume(path: str) -> str:
    return volume_set(path)[0]


def _find_case_insensitive(directory: str, name: str) -> str | None:
    exact = os.path.join(directory, name)
    if os.path.isfile(exact):
        return exact
    for variant in (name.lower(), name.upper()):
        candidate = os.path.join(directory, variant)
        if os.path.isfile(candidate):
            return candidate
    return None
