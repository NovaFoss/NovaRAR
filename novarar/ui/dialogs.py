"""Extract, create, info and preferences dialogs."""

from __future__ import annotations

import os
from collections.abc import Callable

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from ..core.formats import CREATE_FORMATS
from ..core.models import ArchiveInfo, CreateOptions
from ..settings import Settings
from .util import archive_stem, format_ratio, format_size

CONFLICT_CHOICES = [("ask", "Ask"), ("overwrite", "Replace"), ("skip", "Skip"), ("rename", "Keep Both")]
LEVELS = [(0, "Store (no compression)"), (1, "Fastest"), (3, "Fast"), (6, "Normal"),
          (8, "Good"), (9, "Best")]


def _string_list(labels) -> Gtk.StringList:
    return Gtk.StringList.new(list(labels))


def _dialog_shell(title: str, accept_label: str, width: int = 520,
                  height: int = 560) -> tuple[Adw.Dialog, Adw.PreferencesPage, Gtk.Button]:
    dialog = Adw.Dialog(title=title, content_width=width, content_height=height)
    view = Adw.ToolbarView()
    header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
    cancel = Gtk.Button(label="_Cancel", use_underline=True)
    cancel.connect("clicked", lambda _b: dialog.close())
    accept = Gtk.Button(label=accept_label, use_underline=True, css_classes=["suggested-action"])
    header.pack_start(cancel)
    header.pack_end(accept)
    view.add_top_bar(header)
    page = Adw.PreferencesPage()
    view.set_content(page)
    dialog.set_child(view)
    dialog.set_default_widget(accept)
    return dialog, page, accept


class FolderRow(Adw.ActionRow):
    """Action row showing a folder path with a chooser button."""

    def __init__(self, title: str, folder: str, parent: Gtk.Widget,
                 on_changed: Callable[[str], None] | None = None):
        super().__init__(title=title, subtitle=folder, subtitle_selectable=True, use_markup=False)
        self.folder = folder
        self._parent = parent
        self._on_changed = on_changed
        button = Gtk.Button(icon_name="folder-open-symbolic", valign=Gtk.Align.CENTER,
                            tooltip_text="Choose Folder", css_classes=["flat"])
        button.update_property([Gtk.AccessibleProperty.LABEL], [f"Choose {title.lower()}"])
        button.connect("clicked", self._choose)
        self.add_suffix(button)
        self.set_activatable_widget(button)

    def _choose(self, _button) -> None:
        chooser = Gtk.FileDialog(title=self.get_title(), modal=True)
        if os.path.isdir(self.folder):
            chooser.set_initial_folder(Gio.File.new_for_path(self.folder))
        root = self._parent.get_root()
        chooser.select_folder(root if isinstance(root, Gtk.Window) else None, None, self._chosen)

    def _chosen(self, chooser, result) -> None:
        try:
            folder = chooser.select_folder_finish(result)
        except GLib.Error:
            return
        if folder and folder.get_path():
            self.folder = folder.get_path()
            self.set_subtitle(self.folder)
            if self._on_changed:
                self._on_changed(self.folder)


class ExtractDialog:
    def __init__(self, parent: Gtk.Widget, archive_path: str, selected_count: int,
                 settings: Settings,
                 on_accept: Callable[[str, str, bool, bool], None]):
        """``on_accept(destination, conflict_policy, open_after, selected_only)``."""
        self.settings = settings
        self.archive_path = archive_path
        self.on_accept = on_accept
        self.dialog, page, accept = _dialog_shell("Extract", "_Extract", height=500)
        accept.connect("clicked", self._accept)

        dest_group = Adw.PreferencesGroup(title="Destination")
        self.folder_row = FolderRow("Folder", os.path.dirname(os.path.abspath(archive_path)),
                                    page, lambda _f: self._update_preview())
        self.subfolder_row = Adw.SwitchRow(title="Create a subfolder",
                                           active=bool(settings["extract_subfolder"]))
        self.subfolder_row.connect("notify::active", lambda *_: self._update_preview())
        self.preview = Adw.ActionRow(title="Files will be placed in", subtitle_selectable=True,
                                     use_markup=False, css_classes=["property"])
        for row in (self.folder_row, self.subfolder_row, self.preview):
            dest_group.add(row)
        page.add(dest_group)

        opts = Adw.PreferencesGroup(title="Options")
        self.scope_row = None
        if selected_count:
            self.scope_row = Adw.ComboRow(title="Extract", model=_string_list(
                [f"Selected items ({selected_count})", "Entire archive"]))
            opts.add(self.scope_row)
        self.conflict_row = Adw.ComboRow(title="When a file already exists",
                                         model=_string_list(label for _k, label in CONFLICT_CHOICES))
        keys = [k for k, _l in CONFLICT_CHOICES]
        self.conflict_row.set_selected(keys.index(settings["conflict_policy"])
                                       if settings["conflict_policy"] in keys else 0)
        self.open_row = Adw.SwitchRow(title="Open the folder when done",
                                      active=bool(settings["open_after_extract"]))
        opts.add(self.conflict_row)
        opts.add(self.open_row)
        page.add(opts)
        self._update_preview()
        self.dialog.present(parent)

    @property
    def destination(self) -> str:
        folder = self.folder_row.folder
        if self.subfolder_row.get_active():
            folder = os.path.join(folder, archive_stem(self.archive_path))
        return folder

    def _update_preview(self) -> None:
        self.preview.set_subtitle(self.destination)

    def _accept(self, _button) -> None:
        policy = CONFLICT_CHOICES[self.conflict_row.get_selected()][0]
        self.settings["extract_subfolder"] = self.subfolder_row.get_active()
        self.settings["open_after_extract"] = self.open_row.get_active()
        selected_only = self.scope_row is not None and self.scope_row.get_selected() == 0
        self.dialog.close()
        self.on_accept(self.destination, policy, self.open_row.get_active(), selected_only)


class CreateDialog:
    def __init__(self, parent: Gtk.Widget, sources: list[str], settings: Settings,
                 on_accept: Callable[[str, list[str], CreateOptions], None]):
        self.parent = parent
        self.settings = settings
        self.on_accept = on_accept
        self.sources: list[str] = []
        self.format_keys = list(CREATE_FORMATS)
        self.dialog, page, self.accept = _dialog_shell("New Archive", "C_reate", height=640)
        self.accept.connect("clicked", self._accept)

        group = Adw.PreferencesGroup(title="Archive")
        default_name = (os.path.splitext(os.path.basename(sources[0].rstrip("/")))[0]
                        if len(sources) == 1 else "Archive")
        self.name_row = Adw.EntryRow(title="Name", text=default_name or "Archive")
        self.name_row.connect("changed", lambda *_: self._validate())
        location = os.path.dirname(os.path.abspath(sources[0])) if sources else GLib.get_home_dir()
        self.folder_row = FolderRow("Location", location, page, lambda _f: self._validate())
        self.format_row = Adw.ComboRow(title="Format", model=_string_list(
            f"{CREATE_FORMATS[k].label}  ({CREATE_FORMATS[k].extension})" for k in self.format_keys))
        default_fmt = settings["default_format"]
        self.format_row.set_selected(self.format_keys.index(default_fmt)
                                     if default_fmt in self.format_keys else 0)
        self.format_row.connect("notify::selected", lambda *_: self._format_changed())
        self.level_row = Adw.ComboRow(title="Compression",
                                      model=_string_list(label for _l, label in LEVELS))
        levels = [lvl for lvl, _ in LEVELS]
        default_level = int(settings["default_level"])
        self.level_row.set_selected(levels.index(default_level) if default_level in levels else 3)
        for row in (self.name_row, self.folder_row, self.format_row, self.level_row):
            group.add(row)
        page.add(group)

        self.crypt_group = Adw.PreferencesGroup(
            title="Encryption",
            description="Optional. ZIP archives are encrypted with AES-256; file names stay visible.")
        self.password_row = Adw.PasswordEntryRow(title="Password")
        self.confirm_row = Adw.PasswordEntryRow(title="Confirm password")
        for row in (self.password_row, self.confirm_row):
            row.connect("changed", lambda *_: self._validate())
            self.crypt_group.add(row)
        page.add(self.crypt_group)

        self.files_group = Adw.PreferencesGroup(title="Contents")
        add_box = Gtk.Box(spacing=6)
        for label, folders in (("Add _Files…", False), ("Add F_older…", True)):
            button = Gtk.Button(label=label, use_underline=True, css_classes=["flat"])
            button.connect("clicked", self._pick_sources, folders)
            add_box.append(button)
        self.files_group.set_header_suffix(add_box)
        self.files_list = Gtk.ListBox(css_classes=["boxed-list"], selection_mode=Gtk.SelectionMode.NONE)
        self.files_group.add(self.files_list)
        page.add(self.files_group)

        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self._on_drop)
        page.add_controller(drop)

        for src in sources:
            self.add_source(src)
        self._format_changed()
        self.dialog.present(parent)
        self.name_row.grab_focus()

    def add_source(self, path: str) -> None:
        path = os.path.abspath(path)
        if path in self.sources:
            return
        self.sources.append(path)
        row = Adw.ActionRow(title=GLib.markup_escape_text(os.path.basename(path) or path),
                            subtitle=GLib.markup_escape_text(os.path.dirname(path)))
        icon = "folder-symbolic" if os.path.isdir(path) else "text-x-generic-symbolic"
        row.add_prefix(Gtk.Image(icon_name=icon, accessible_role=Gtk.AccessibleRole.PRESENTATION))
        remove = Gtk.Button(icon_name="list-remove-symbolic", valign=Gtk.Align.CENTER,
                            tooltip_text="Remove", css_classes=["flat"])
        remove.update_property([Gtk.AccessibleProperty.LABEL], [f"Remove {os.path.basename(path)}"])
        remove.connect("clicked", self._remove_source, row, path)
        row.add_suffix(remove)
        self.files_list.append(row)
        self._validate()

    def _remove_source(self, _button, row, path) -> None:
        self.sources.remove(path)
        self.files_list.remove(row)
        self._validate()

    def _on_drop(self, _target, value, _x, _y) -> bool:
        for f in value.get_files():
            if f.get_path():
                self.add_source(f.get_path())
        return True

    def _pick_sources(self, _button, folders: bool) -> None:
        chooser = Gtk.FileDialog(title="Add Folders" if folders else "Add Files", modal=True)
        root = self.dialog.get_root()
        parent = root if isinstance(root, Gtk.Window) else None

        def done(dlg, result):
            try:
                files = (dlg.select_multiple_folders_finish(result) if folders
                         else dlg.open_multiple_finish(result))
            except GLib.Error:
                return
            for i in range(files.get_n_items()):
                path = files.get_item(i).get_path()
                if path:
                    self.add_source(path)

        if folders:
            chooser.select_multiple_folders(parent, None, done)
        else:
            chooser.open_multiple(parent, None, done)

    @property
    def fmt(self):
        return CREATE_FORMATS[self.format_keys[self.format_row.get_selected()]]

    def _format_changed(self) -> None:
        fmt = self.fmt
        self.crypt_group.set_visible(fmt.supports_encryption)
        self.level_row.set_sensitive(fmt.key != "tar")
        self._validate()

    @property
    def output_path(self) -> str:
        name = self.name_row.get_text().strip()
        if not name.lower().endswith(self.fmt.extension):
            name += self.fmt.extension
        return os.path.join(self.folder_row.folder, name)

    def _validate(self) -> None:
        fmt = self.fmt
        name = self.name_row.get_text().strip()
        problems = []
        if not name or "/" in name:
            problems.append("Enter a valid file name.")
        if not self.sources:
            problems.append("Add files or folders to compress.")
        if fmt.single_file and (len(self.sources) != 1 or not os.path.isfile(self.sources[0])):
            problems.append(f"{fmt.label} can only contain exactly one file.")
        if fmt.supports_encryption and self.password_row.get_text() != self.confirm_row.get_text():
            problems.append("The passwords do not match.")
        self.accept.set_sensitive(not problems)
        self.files_group.set_description(problems[0] if problems else
                                         f"{len(self.sources)} item(s) will be compressed.")

    def _accept(self, _button) -> None:
        output = self.output_path
        password = self.password_row.get_text() if self.fmt.supports_encryption else ""
        options = CreateOptions(format_key=self.fmt.key, level=LEVELS[self.level_row.get_selected()][0],
                                password=password or None)
        self.settings["default_format"] = self.fmt.key
        self.settings["default_level"] = options.level

        def go():
            self.password_row.set_text("")
            self.confirm_row.set_text("")
            self.dialog.close()
            self.on_accept(output, list(self.sources), options)

        if not os.path.exists(output):
            go()
            return
        confirm = Adw.AlertDialog(heading="Replace Existing File?",
                                  body=f"“{os.path.basename(output)}” already exists in this folder.")
        confirm.add_response("cancel", "_Cancel")
        confirm.add_response("replace", "_Replace")
        confirm.set_response_appearance("replace", Adw.ResponseAppearance.DESTRUCTIVE)
        confirm.connect("response", lambda _d, r: go() if r == "replace" else None)
        confirm.present(self.dialog)


def show_info(parent: Gtk.Widget, info: ArchiveInfo) -> None:
    dialog = Adw.Dialog(title="Archive Properties", content_width=460, content_height=480)
    view = Adw.ToolbarView()
    view.add_top_bar(Adw.HeaderBar())
    page = Adw.PreferencesPage()
    group = Adw.PreferencesGroup(title=GLib.markup_escape_text(os.path.basename(info.path)))
    dirs = sum(1 for e in info.entries if e.is_dir)
    rows = [
        ("Location", os.path.dirname(info.path)),
        ("Format", info.description),
        ("Archive size", format_size(info.archive_size)),
        ("Uncompressed size", format_size(info.total_size)),
        ("Compression ratio", format_ratio(info.ratio)),
        ("Files", str(info.file_count)),
        ("Folders", str(dirs)),
        ("Encrypted", "Yes" if info.encrypted else "No"),
        ("Can be modified", "Yes" if info.format_key and not CREATE_FORMATS[info.format_key].single_file
         else "No (read-only format)"),
        ("Backend", info.backend_name),
    ]
    unsafe = sum(1 for e in info.entries if e.unsafe)
    if unsafe:
        rows.append(("Unsafe entries", f"{unsafe} (will not be extracted)"))
    for title, value in rows:
        group.add(Adw.ActionRow(title=title, subtitle=GLib.markup_escape_text(value),
                                subtitle_selectable=True, css_classes=["property"]))
    page.add(group)
    view.set_content(page)
    dialog.set_child(view)
    dialog.present(parent)


def show_preferences(parent: Gtk.Widget, settings: Settings) -> None:
    dialog = Adw.PreferencesDialog(title="Preferences")
    page = Adw.PreferencesPage(title="General", icon_name="preferences-system-symbolic")

    appearance = Adw.PreferencesGroup(title="Appearance")
    schemes = [("system", "Follow System"), ("light", "Light"), ("dark", "Dark")]
    style = Adw.ComboRow(title="Style", model=_string_list(label for _k, label in schemes))
    style.set_selected([k for k, _ in schemes].index(settings["color_scheme"])
                       if settings["color_scheme"] in [k for k, _ in schemes] else 0)
    style.connect("notify::selected",
                  lambda row, _p: settings.__setitem__("color_scheme", schemes[row.get_selected()][0]))
    appearance.add(style)
    page.add(appearance)

    extraction = Adw.PreferencesGroup(title="Extraction")
    conflict = Adw.ComboRow(title="When a file already exists",
                            model=_string_list(label for _k, label in CONFLICT_CHOICES))
    keys = [k for k, _ in CONFLICT_CHOICES]
    conflict.set_selected(keys.index(settings["conflict_policy"])
                          if settings["conflict_policy"] in keys else 0)
    conflict.connect("notify::selected",
                     lambda row, _p: settings.__setitem__("conflict_policy", keys[row.get_selected()]))
    subfolder = Adw.SwitchRow(title="Extract into a subfolder by default",
                              subtitle="Named after the archive",
                              active=bool(settings["extract_subfolder"]))
    subfolder.connect("notify::active",
                      lambda row, _p: settings.__setitem__("extract_subfolder", row.get_active()))
    open_after = Adw.SwitchRow(title="Open the destination folder after extracting",
                               active=bool(settings["open_after_extract"]))
    open_after.connect("notify::active",
                       lambda row, _p: settings.__setitem__("open_after_extract", row.get_active()))
    for row in (conflict, subfolder, open_after):
        extraction.add(row)
    page.add(extraction)

    creation = Adw.PreferencesGroup(title="New Archives")
    fmt_keys = list(CREATE_FORMATS)
    fmt = Adw.ComboRow(title="Default format",
                       model=_string_list(CREATE_FORMATS[k].label for k in fmt_keys))
    fmt.set_selected(fmt_keys.index(settings["default_format"])
                     if settings["default_format"] in fmt_keys else 0)
    fmt.connect("notify::selected",
                lambda row, _p: settings.__setitem__("default_format", fmt_keys[row.get_selected()]))
    levels = [lvl for lvl, _ in LEVELS]
    level = Adw.ComboRow(title="Default compression", model=_string_list(l for _v, l in LEVELS))
    level.set_selected(levels.index(settings["default_level"])
                       if settings["default_level"] in levels else 3)
    level.connect("notify::selected",
                  lambda row, _p: settings.__setitem__("default_level", levels[row.get_selected()]))
    creation.add(fmt)
    creation.add(level)
    page.add(creation)

    dialog.add(page)
    dialog.present(parent)
