"""End-to-end UI smoke test. Opt-in: set NOVARAR_UI_TESTS=1.

It opens real windows, so run it under a headless display, for example:

    gtk4-broadwayd :9 &
    NOVARAR_UI_TESTS=1 GDK_BACKEND=broadway BROADWAY_DISPLAY=:9 python3 -m pytest tests/test_ui_smoke.py
"""

import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("NOVARAR_UI_TESTS"),
                                reason="set NOVARAR_UI_TESTS=1 to run UI tests")


def test_window_workflow(tmp_path, tree):
    archive = tmp_path / "ui.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(tree.rglob("*")):
            zf.write(p, p.relative_to(tree.parent).as_posix())
    (tmp_path / "added.txt").write_text("added via UI")
    (tree.parent / "src").rename(tmp_path / "original-src")  # so extract-here can go flat
    env = dict(os.environ, XDG_CONFIG_HOME=str(tmp_path / "config"))
    proc = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("ui_driver.py")), str(archive), str(tmp_path)],
        env=env, capture_output=True, text=True, timeout=90)
    assert proc.returncode == 0, proc.stdout + proc.stderr[-2000:]
