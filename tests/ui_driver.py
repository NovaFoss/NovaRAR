"""Drives the real NovaRAR window for tests/test_ui_smoke.py (runs in a subprocess).

Usage: ui_driver.py ARCHIVE WORKDIR. Exits 0 when every step passed.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import GLib  # noqa: E402

from novarar.ui.application import NovaApplication  # noqa: E402

ARCHIVE, WORKDIR = sys.argv[1], sys.argv[2]
app = NovaApplication()
failures: list[str] = []


def check(condition, message):
    if not condition:
        failures.append(message)


def wait_idle(then, timeout=10.0):
    """Call ``then`` once the window's runner is idle."""
    deadline = GLib.get_monotonic_time() + int(timeout * 1e6)

    def poll():
        win = app.props.active_window
        if win.runner.busy and GLib.get_monotonic_time() < deadline:
            return True
        then(win)
        return False

    GLib.timeout_add(50, poll)


def finish(_win=None):
    for f in failures:
        print("FAIL:", f, flush=True)
    app.quit()


def step_open():
    app.props.active_window.open_archive(ARCHIVE)
    wait_idle(step_browse)


def step_browse(win):
    check(win.info is not None, "archive did not open")
    check(win.stack.get_visible_child_name() == "browser", "browser page not shown")
    names = [win.sort_model.get_item(i).entry.name for i in range(win.sort_model.get_n_items())]
    check(names == ["src"], f"unexpected root listing {names}")
    win.navigate("src/docs")
    names = [win.sort_model.get_item(i).entry.name for i in range(win.sort_model.get_n_items())]
    check(names[0] == "sub", f"folders should sort first: {names}")
    win.search_entry.set_text("readme")
    win._filter_changed()
    check(win.sort_model.get_n_items() == 1, "search filter did not apply")
    win.search_entry.set_text("")
    win._filter_changed()
    win.selection.select_item(0, True)
    check(win.lookup_action("delete").get_enabled(), "delete should be enabled for ZIP selection")
    provider = win._on_drag_prepare(None, 0, 0)
    check(provider is not None, "drag-out offered no content")
    if provider is not None:
        from gi.repository import Gdk, Gio
        check(provider.ref_formats().contain_gtype(Gdk.FileList.__gtype__),
              "drag content is not a file list")
        drag_dirs = [d for d in os.listdir(app.temp_root()) if d.startswith("drag-")]
        dragged = [os.path.join(app.temp_root(), d, "sub") for d in drag_dirs]
        check(len(dragged) == 1 and os.path.isdir(dragged[0]), f"bad drag files {drag_dirs}")
        own = Gdk.FileList.new_from_list([Gio.File.new_for_path(p) for p in dragged])
        check(win._on_drop(None, own, 0, 0) is False, "own drag must not be re-added")
    win.go_up()
    check(win.cwd == "src", "go_up failed")
    win.add_to_archive([os.path.join(WORKDIR, "added.txt")])
    wait_idle(step_added)


def step_added(win):
    check(win.cwd == "src", "folder not kept after add")
    names = [win.sort_model.get_item(i).entry.name for i in range(win.sort_model.get_n_items())]
    check("added.txt" in names, f"added file missing: {names}")
    win.test()
    wait_idle(step_tested)


def step_tested(win):
    dialog = win.get_visible_dialog()
    check(dialog is not None and "No Errors" in dialog.get_heading(), "test result dialog missing")
    if dialog:
        dialog.close()
    win.close_archive()
    check(win.stack.get_visible_child_name() == "empty", "empty page not shown after close")
    win.extract_here(ARCHIVE)
    wait_idle(step_extracted)


def step_extracted(win):
    def later():
        check(os.path.isfile(os.path.join(WORKDIR, "src", "added.txt")),
              "extract-here did not extract the archive flat")
        finish()
        return False

    GLib.timeout_add(300, later)


app.connect("activate", lambda *_: GLib.timeout_add(300, lambda: step_open() and False))
GLib.timeout_add_seconds(40, lambda: (failures.append("timed out"), finish()) and False)
app.run([sys.argv[0]])
sys.exit(1 if failures else 0)
