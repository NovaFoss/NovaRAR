"""Run backend operations off the main thread with progress, cancel and password retry."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from gi.repository import Adw, GLib, Gtk, Pango

from ..core.jobs import Job
from ..core.models import (
    ArchiveError,
    ConflictPolicy,
    OperationCancelled,
    PasswordRequired,
    WrongPassword,
)
from .util import format_size

log = logging.getLogger(__name__)


class ProgressDialog(Adw.Dialog):
    def __init__(self, title: str, on_cancel: Callable[[], None]):
        super().__init__(title=title, content_width=440, can_close=False)
        self._on_cancel = on_cancel
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                      margin_top=24, margin_bottom=24, margin_start=24, margin_end=24)
        heading = Gtk.Label(label=title, xalign=0, css_classes=["title-4"])
        self.bar = Gtk.ProgressBar(show_text=True)
        self.bar.update_property([Gtk.AccessibleProperty.LABEL], [title])
        self.detail = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE,
                                css_classes=["dim-label", "caption"])
        self.cancel_button = Gtk.Button(label="_Cancel", use_underline=True, halign=Gtk.Align.END,
                                        css_classes=["pill"])
        self.cancel_button.connect("clicked", self._cancel)
        for child in (heading, self.bar, self.detail, self.cancel_button):
            box.append(child)
        self.set_child(box)
        self._pulse_id = GLib.timeout_add(120, self._pulse)
        self._determinate = False

    def _pulse(self) -> bool:
        if not self._determinate:
            self.bar.pulse()
        return True

    def _cancel(self, _button) -> None:
        self.cancel_button.set_sensitive(False)
        self.cancel_button.set_label("Cancelling…")
        self._on_cancel()

    def update(self, done: int, total: int, current: str) -> None:
        if total > 0:
            self._determinate = True
            fraction = min(1.0, done / total)
            self.bar.set_fraction(fraction)
            self.bar.set_text(f"{fraction * 100:.0f} %  ·  {format_size(done)} of {format_size(total)}")
        if current:
            self.detail.set_label(current)

    def finish(self, presented: bool) -> None:
        if self._pulse_id:
            GLib.source_remove(self._pulse_id)
            self._pulse_id = 0
        self.set_can_close(True)
        if presented:
            self.close()


def ask_password(parent: Gtk.Widget, archive_name: str, wrong: bool,
                 callback: Callable[[str | None], None]) -> None:
    body = (f"The password for “{archive_name}” is incorrect. Try again."
            if wrong else f"“{archive_name}” is encrypted. Enter its password to continue.")
    dialog = Adw.AlertDialog(heading="Password Required", body=body)
    entry = Gtk.PasswordEntry(show_peek_icon=True, activates_default=True)
    entry.update_property([Gtk.AccessibleProperty.LABEL], ["Password"])
    dialog.set_extra_child(entry)
    dialog.add_response("cancel", "_Cancel")
    dialog.add_response("ok", "_Unlock")
    dialog.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
    dialog.set_default_response("ok")
    dialog.set_close_response("cancel")

    def on_response(_dialog, response):
        text = entry.get_text()
        entry.set_text("")
        callback(text if response == "ok" and text else None)

    dialog.connect("response", on_response)
    dialog.present(parent)
    entry.grab_focus()


class ConflictPrompt:
    """Resolver callable for the backend that asks the user on the main thread."""

    def __init__(self, parent: Gtk.Widget):
        self.parent = parent
        self.job: Job | None = None
        self._apply_all: ConflictPolicy | None = None

    def __call__(self, rel_path: str) -> ConflictPolicy:
        if self._apply_all is not None:
            return self._apply_all
        answer: dict[str, object] = {}
        done = threading.Event()
        GLib.idle_add(self._show, rel_path, answer, done)
        while not done.wait(0.1):
            if self.job is not None and self.job.cancelled:
                raise OperationCancelled()
        choice = answer.get("choice")
        if choice is None:
            raise OperationCancelled()
        if answer.get("all"):
            self._apply_all = choice
        return choice

    def _show(self, rel_path: str, answer: dict, done: threading.Event) -> bool:
        dialog = Adw.AlertDialog(heading="File Already Exists",
                                 body=f"“{rel_path}” already exists in the destination folder.")
        check = Gtk.CheckButton(label="_Apply to all remaining conflicts", use_underline=True)
        dialog.set_extra_child(check)
        dialog.add_response("cancel", "_Stop")
        dialog.add_response("skip", "_Skip")
        dialog.add_response("rename", "_Keep Both")
        dialog.add_response("overwrite", "_Replace")
        dialog.set_response_appearance("overwrite", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("skip")
        dialog.set_close_response("cancel")

        def on_response(_dialog, response):
            if response != "cancel":
                answer["choice"] = ConflictPolicy(response)
                answer["all"] = check.get_active()
            done.set()

        dialog.connect("response", on_response)
        dialog.present(self.parent)
        return False


class OperationRunner:
    """Owns at most one running operation for a window."""

    def __init__(self, window: Gtk.Window, show_error: Callable[[str, str], None],
                 show_toast: Callable[[str], None]):
        self.window = window
        self.show_error = show_error
        self.show_toast = show_toast
        self.busy = False
        self.job: Job | None = None

    def run(self, title: str, func: Callable[[Job, str | None], object], *,
            on_success: Callable[[object, str | None], None] | None = None,
            password: str | None = None, archive_name: str = "",
            conflict_prompt: ConflictPrompt | None = None,
            on_failure: Callable[[BaseException], None] | None = None) -> bool:
        if self.busy:
            self.show_toast("Another operation is still running")
            return False
        self.busy = True
        dialog = ProgressDialog(title, on_cancel=lambda: job.cancel())
        job = Job(on_progress=lambda d, t, c: GLib.idle_add(dialog.update, d, t, c))
        self.job = job
        if conflict_prompt is not None:
            conflict_prompt.job = job
        state = {"shown": False, "finished": False}

        def maybe_show() -> bool:
            if not state["finished"]:
                state["shown"] = True
                dialog.present(self.window)
            return False

        show_id = GLib.timeout_add(250, maybe_show)

        def worker() -> None:
            try:
                result = func(job, password)
            except BaseException as exc:  # reported on the main thread
                GLib.idle_add(finish, None, exc)
            else:
                GLib.idle_add(finish, result, None)

        def finish(result, exc) -> bool:
            state["finished"] = True
            if not state["shown"]:
                GLib.source_remove(show_id)
            dialog.finish(state["shown"])
            self.busy = False
            self.job = None
            if exc is None:
                if on_success:
                    on_success(result, password)
                return False
            if isinstance(exc, (PasswordRequired, WrongPassword)):
                def retry(new_password: str | None) -> None:
                    if new_password:
                        self.run(title, func, on_success=on_success, password=new_password,
                                 archive_name=archive_name, conflict_prompt=conflict_prompt,
                                 on_failure=on_failure)
                    elif on_failure:
                        on_failure(exc)
                ask_password(self.window, archive_name or "The archive",
                             isinstance(exc, WrongPassword) and password is not None, retry)
                return False
            if on_failure:
                on_failure(exc)
            if isinstance(exc, OperationCancelled):
                self.show_toast("Operation cancelled")
            elif isinstance(exc, ArchiveError):
                self.show_error(title.rstrip("…") + " Failed", str(exc))
            elif isinstance(exc, OSError):
                self.show_error(title.rstrip("…") + " Failed", exc.strerror or str(exc))
            else:
                log.error("Unexpected error during %s", title, exc_info=exc)
                self.show_error("Unexpected Error", f"{type(exc).__name__}: {exc}")
            return False

        threading.Thread(target=worker, name=f"novarar-{title}", daemon=True).start()
        return True
