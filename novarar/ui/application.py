"""Adw.Application subclass: app-wide actions, shortcuts, theming."""

from __future__ import annotations

import os
import shutil
import tempfile

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from .. import APP_ID, __version__
from ..core import libarchive_ffi
from ..settings import Settings
from .dialogs import show_preferences
from .window import NovaWindow

SHORTCUTS = [
    ("Archive", [
        ("Open archive", "<Control>o"),
        ("New archive", "<Control>n"),
        ("Extract", "<Control>e"),
        ("Test integrity", "<Control>t"),
        ("Add files", "<Control><Shift>a"),
        ("Delete selected items", "Delete"),
        ("Archive properties", "<Alt>Return"),
        ("Close archive", "<Control>w"),
    ]),
    ("Navigation", [
        ("Open item", "Return"),
        ("Parent folder", "<Alt>Up"),
        ("Search this folder", "<Control>f"),
    ]),
    ("General", [
        ("Preferences", "<Control>comma"),
        ("Keyboard shortcuts", "<Control>question"),
        ("Quit", "<Control>q"),
    ]),
]

ACCELS = {
    "win.open": ["<Control>o"],
    "win.new": ["<Control>n"],
    "win.extract": ["<Control>e"],
    "win.test": ["<Control>t"],
    "win.add-files": ["<Control><Shift>a"],
    "win.delete": ["Delete"],
    "win.info": ["<Alt>Return"],
    "win.close-archive": ["<Control>w"],
    "win.up": ["<Alt>Up", "BackSpace"],
    "win.search": ["<Control>f"],
    "app.preferences": ["<Control>comma"],
    "app.shortcuts": ["<Control>question"],
    "app.quit": ["<Control>q"],
}

CSS = b"""
.nova-toolbar button { padding-left: 10px; padding-right: 10px; }
"""


class NovaApplication(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID,
                         flags=Gio.ApplicationFlags.HANDLES_OPEN
                         | Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        GLib.set_application_name("NovaRAR")
        self.settings: Settings | None = None
        self._temp_root: str | None = None
        none, arg = GLib.OptionFlags.NONE, GLib.OptionArg
        self.add_main_option("extract-here", ord("x"), none, arg.NONE,
                             "Extract each ARCHIVE next to itself, then close", None)
        self.add_main_option("extract-to", ord("e"), none, arg.FILENAME,
                             "Extract each ARCHIVE into DIRECTORY, then close", "DIRECTORY")
        self.add_main_option("compress", ord("c"), none, arg.NONE,
                             "Create a new archive from FILES", None)
        self.add_main_option("version", ord("v"), none, arg.NONE, "Show the version", None)
        self.set_option_context_parameter_string("[ARCHIVE|FILE…]")

    def do_startup(self):
        Adw.Application.do_startup(self)
        self.settings = Settings()
        self.settings.connect(self._on_setting_changed)
        self._apply_color_scheme()

        display = Gdk.Display.get_default()
        source_icons = os.path.join(os.path.dirname(__file__), "..", "..", "data", "icons")
        if display and os.path.isdir(source_icons):
            Gtk.IconTheme.get_for_display(display).add_search_path(os.path.abspath(source_icons))
        Gtk.Window.set_default_icon_name(APP_ID)
        provider = Gtk.CssProvider()
        provider.load_from_bytes(GLib.Bytes.new(CSS))
        if display:
            Gtk.StyleContext.add_provider_for_display(
                display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        for name, callback in (("quit", lambda *_: self.quit()),
                               ("preferences", self._show_preferences),
                               ("shortcuts", self._show_shortcuts),
                               ("about", self._show_about)):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", callback)
            self.add_action(action)
        for action, accels in ACCELS.items():
            self.set_accels_for_action(action, accels)

    def do_handle_local_options(self, options):
        if options.contains("version"):
            print(f"NovaRAR {__version__} ({libarchive_ffi.version()})")
            return 0
        return -1

    def do_command_line(self, cmdline):
        options = cmdline.get_options_dict()
        args = [a for a in cmdline.get_arguments()[1:] if a != "--"]
        paths = [p for p in (cmdline.create_file_for_arg(a).get_path() for a in args) if p]
        extract_to = options.lookup_value("extract-to", GLib.VariantType.new("ay"))
        if extract_to is not None:
            target = cmdline.create_file_for_arg(
                bytes(extract_to.get_bytestring()).decode("utf-8", "surrogateescape")).get_path()
            for path in paths:
                window = NovaWindow(self)
                window.present()
                window.extract_here(path, target_dir=target, close_after=True)
        elif options.contains("extract-here"):
            for path in paths:
                window = NovaWindow(self)
                window.present()
                window.extract_here(path, close_after=True)
        elif options.contains("compress"):
            window = self._fresh_window()
            window.present()
            window.new_archive(paths)
        elif paths:
            self.open([Gio.File.new_for_path(p) for p in paths], "")
        else:
            self.activate()
        return 0

    def _fresh_window(self) -> NovaWindow:
        window = self.props.active_window
        if window is None or getattr(window, "info", None) is not None:
            window = NovaWindow(self)
        return window

    def notify_done(self, title: str, body: str) -> None:
        notification = Gio.Notification.new(title)
        notification.set_body(body)
        self.send_notification(None, notification)

    def do_activate(self):
        window = self.props.active_window or NovaWindow(self)
        window.present()

    def do_open(self, files, _n_files, _hint):
        for i, file in enumerate(files):
            path = file.get_path()
            if not path:
                continue
            window = self._fresh_window() if i == 0 else NovaWindow(self)
            window.present()
            window.open_path(path)

    def do_shutdown(self):
        if self._temp_root:
            shutil.rmtree(self._temp_root, ignore_errors=True)
        Adw.Application.do_shutdown(self)

    def temp_root(self) -> str:
        """Private (0700) per-session folder for files opened from archives."""
        if self._temp_root is None:
            base = GLib.get_user_runtime_dir() or GLib.get_tmp_dir()
            self._temp_root = tempfile.mkdtemp(prefix="novarar-", dir=base)
        return self._temp_root

    # ---------------------------------------------------------- settings
    def _on_setting_changed(self, key, _value):
        if key == "color_scheme":
            self._apply_color_scheme()

    def _apply_color_scheme(self):
        scheme = {
            "light": Adw.ColorScheme.FORCE_LIGHT,
            "dark": Adw.ColorScheme.FORCE_DARK,
        }.get(self.settings["color_scheme"], Adw.ColorScheme.DEFAULT)
        Adw.StyleManager.get_default().set_color_scheme(scheme)

    # ------------------------------------------------------------ dialogs
    def _show_preferences(self, *_):
        show_preferences(self.props.active_window, self.settings)

    def _show_shortcuts(self, *_):
        dialog = Adw.ShortcutsDialog()
        for title, items in SHORTCUTS:
            section = Adw.ShortcutsSection(title=title)
            for label, accel in items:
                section.add(Adw.ShortcutsItem(title=label, accelerator=accel))
            dialog.add(section)
        dialog.present(self.props.active_window)

    def _show_about(self, *_):
        about = Adw.AboutDialog(
            application_name="NovaRAR",
            application_icon=APP_ID,
            version=__version__,
            developer_name="NovaRAR contributors",
            comments="Create, browse, test and extract archives.",
            license_type=Gtk.License.GPL_3_0,
            website="https://github.com/novarar/novarar",
            issue_url="https://github.com/novarar/novarar/issues",
            debug_info=f"NovaRAR {__version__}\n{libarchive_ffi.version()}\n"
                       f"GTK {Gtk.get_major_version()}.{Gtk.get_minor_version()}."
                       f"{Gtk.get_micro_version()}\n"
                       f"libadwaita {Adw.get_major_version()}.{Adw.get_minor_version()}",
        )
        about.add_legal_section("libarchive", "Copyright © libarchive authors",
                                Gtk.License.BSD, None)
        about.present(self.props.active_window)
