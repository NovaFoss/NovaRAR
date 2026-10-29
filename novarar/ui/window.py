"""The main NovaRAR window."""

from __future__ import annotations

import os
import stat
import tempfile

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango

from .. import APP_ID
from ..core import backend as backends
from ..core.formats import ARCHIVE_MIME_TYPES, CREATE_FORMATS, READ_EXTENSIONS
from ..core.models import ArchiveEntry, ArchiveError, ArchiveIndex, ConflictPolicy, EntryKind
from ..core.safety import unique_path
from ..core.volumes import first_volume
from .dialogs import CreateDialog, ExtractDialog, show_info
from .operations import ConflictPrompt, OperationRunner
from .util import (
    archive_stem,
    format_date,
    format_ratio,
    format_size,
    icon_for,
    type_description,
)


class EntryItem(GObject.Object):
    __gtype_name__ = "NovaEntryItem"

    def __init__(self, entry: ArchiveEntry, size: int | None, packed: int | None):
        super().__init__()
        self.entry = entry
        self.size = size
        self.packed = packed
        self.type_text = type_description(entry.name, entry.is_dir)
        self.ratio = packed / size if packed is not None and size else None
        self.sort_name = GLib.utf8_collate_key_for_filename(entry.name, -1)


def _cmp(a, b) -> int:
    if a is None and b is None:
        return 0
    if a is None:
        return -1
    if b is None:
        return 1
    return (a > b) - (a < b)


DRAG_LIMIT = 256 * 1024 * 1024  # bytes extracted synchronously when dragging out

COLUMNS = [
    # title, attribute, expand, numeric
    ("Name", "sort_name", True, False),
    ("Size", "size", False, True),
    ("Packed", "packed", False, True),
    ("Ratio", "ratio", False, True),
    ("Type", "type_text", False, False),
    ("Modified", "mtime", False, True),
]


class NovaWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="NovaRAR")
        self.app = app
        self.settings = app.settings
        self.set_default_size(self.settings["window_width"], self.settings["window_height"])
        self.backend = None
        self.archive_path: str | None = None
        self.info = None
        self.index: ArchiveIndex | None = None
        self.cwd = ""
        self.password: str | None = None
        self.runner = OperationRunner(self, self.show_error, self.toast)

        self._build_ui()
        self._install_actions()
        self._install_drop_target()
        self.connect("close-request", self._on_close_request)
        self._update_state()

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        self.toasts = Adw.ToastOverlay()
        view = Adw.ToolbarView(top_bar_style=Adw.ToolbarStyle.RAISED)

        header = Adw.HeaderBar()
        self.title_widget = Adw.WindowTitle(title="NovaRAR")
        header.set_title_widget(self.title_widget)
        self.recent_menu = Gio.Menu()
        open_button = Adw.SplitButton(
            child=Adw.ButtonContent(icon_name="folder-open-symbolic", label="_Open",
                                    use_underline=True),
            action_name="win.open", menu_model=self.recent_menu,
            tooltip_text="Open an archive (Ctrl+O)", dropdown_tooltip="Recent archives")
        new_button = Gtk.Button(icon_name="document-new-symbolic", action_name="win.new",
                                tooltip_text="New archive (Ctrl+N)")
        new_button.update_property([Gtk.AccessibleProperty.LABEL], ["New archive"])
        header.pack_start(open_button)
        header.pack_start(new_button)

        menu = Gio.Menu()
        section = Gio.Menu()
        section.append("_Close Archive", "win.close-archive")
        section.append("Archive _Properties", "win.info")
        menu.append_section(None, section)
        section = Gio.Menu()
        section.append("_Preferences", "app.preferences")
        section.append("_Keyboard Shortcuts", "app.shortcuts")
        section.append("_About NovaRAR", "app.about")
        menu.append_section(None, section)
        menu_button = Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu,
                                     primary=True, tooltip_text="Main menu")
        menu_button.update_property([Gtk.AccessibleProperty.LABEL], ["Main menu"])
        header.pack_end(menu_button)
        self.search_button = Gtk.ToggleButton(icon_name="system-search-symbolic",
                                              tooltip_text="Search this folder (Ctrl+F)")
        self.search_button.update_property([Gtk.AccessibleProperty.LABEL], ["Search"])
        header.pack_end(self.search_button)
        view.add_top_bar(header)

        view.add_top_bar(self._build_toolbar())
        view.add_top_bar(self._build_pathbar())

        self.search_bar = Gtk.SearchBar(show_close_button=True)
        self.search_entry = Gtk.SearchEntry(placeholder_text="Filter names in this folder",
                                            hexpand=True)
        clamp = Adw.Clamp(maximum_size=520, child=self.search_entry)
        self.search_bar.set_child(clamp)
        self.search_bar.connect_entry(self.search_entry)
        self.search_bar.set_key_capture_widget(self)
        self.search_button.bind_property("active", self.search_bar, "search-mode-enabled",
                                         GObject.BindingFlags.BIDIRECTIONAL)
        self.search_entry.connect("search-changed", lambda *_: self._filter_changed())
        view.add_top_bar(self.search_bar)

        self.stack = Adw.ViewStack()
        self.stack.add_named(self._build_empty_page(), "empty")
        self.stack.add_named(self._build_file_list(), "browser")
        view.set_content(self.stack)

        status = Gtk.Box(spacing=12, margin_start=12, margin_end=12, margin_top=4, margin_bottom=4)
        self.status_left = Gtk.Label(xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END,
                                     css_classes=["caption", "dim-label"])
        self.status_right = Gtk.Label(xalign=1, css_classes=["caption", "dim-label"])
        status.append(self.status_left)
        status.append(self.status_right)
        view.add_bottom_bar(status)

        self.toasts.set_child(view)
        self.set_content(self.toasts)

    def _tool_button(self, icon: str, label: str, action: str, tooltip: str) -> Gtk.Button:
        return Gtk.Button(child=Adw.ButtonContent(icon_name=icon, label=label, use_underline=True),
                          action_name=action, tooltip_text=tooltip, css_classes=["flat"])

    def _build_toolbar(self) -> Gtk.Widget:
        bar = Gtk.Box(spacing=4, css_classes=["toolbar", "nova-toolbar"])
        add_menu = Gio.Menu()
        add_menu.append("Add _Files…", "win.add-files")
        add_menu.append("Add F_older…", "win.add-folder")
        self.add_button = Gtk.MenuButton(
            child=Adw.ButtonContent(icon_name="list-add-symbolic", label="_Add", use_underline=True),
            menu_model=add_menu, tooltip_text="Add files or folders to this archive",
            css_classes=["flat"])
        bar.append(self.add_button)
        bar.append(self._tool_button("folder-download-symbolic", "E_xtract To…", "win.extract",
                                     "Extract files (Ctrl+E)"))
        bar.append(self._tool_button("checkbox-checked-symbolic", "_Test", "win.test",
                                     "Test archive integrity (Ctrl+T)"))
        bar.append(self._tool_button("user-trash-symbolic", "_Delete", "win.delete",
                                     "Delete selected items from the archive (Delete)"))
        bar.append(self._tool_button("document-properties-symbolic", "_Info", "win.info",
                                     "Archive properties (Alt+Return)"))
        return bar

    def _build_pathbar(self) -> Gtk.Widget:
        bar = Gtk.Box(spacing=6, margin_start=6, margin_end=6, margin_top=2, margin_bottom=2)
        up = Gtk.Button(icon_name="go-up-symbolic", action_name="win.up", css_classes=["flat"],
                        tooltip_text="Parent folder (Alt+Up)")
        up.update_property([Gtk.AccessibleProperty.LABEL], ["Parent folder"])
        bar.append(up)
        self.crumbs = Gtk.Box(spacing=0, css_classes=["linked"])
        scroller = Gtk.ScrolledWindow(child=self.crumbs, hexpand=True,
                                      vscrollbar_policy=Gtk.PolicyType.NEVER,
                                      hscrollbar_policy=Gtk.PolicyType.EXTERNAL)
        bar.append(scroller)
        self.pathbar = bar
        return bar

    def _build_empty_page(self) -> Gtk.Widget:
        page = Adw.StatusPage(icon_name=APP_ID, title="NovaRAR",
                              description="Open an archive to browse it, or drop files here to "
                                          "create a new one.")
        buttons = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER)
        for label, action, css in (("_Open Archive…", "win.open", "suggested-action"),
                                   ("_New Archive…", "win.new", "")):
            buttons.append(Gtk.Button(label=label, use_underline=True, action_name=action,
                                      css_classes=["pill"] + ([css] if css else [])))
        page.set_child(buttons)
        return page

    def _build_file_list(self) -> Gtk.Widget:
        self.store = Gio.ListStore(item_type=EntryItem)
        self.filter = Gtk.CustomFilter.new(self._filter_item)
        filtered = Gtk.FilterListModel(model=self.store, filter=self.filter)
        self.sort_model = Gtk.SortListModel(model=filtered)
        self.selection = Gtk.MultiSelection(model=self.sort_model)
        self.selection.connect("selection-changed", lambda *_: self._update_state())
        self.column_view = Gtk.ColumnView(model=self.selection, css_classes=["data-table"])
        self.column_view.update_property([Gtk.AccessibleProperty.LABEL], ["Archive contents"])
        for title, attr, expand, numeric in COLUMNS:
            factory = Gtk.SignalListItemFactory()
            factory.connect("setup", self._setup_cell, attr, numeric)
            factory.connect("bind", self._bind_cell, attr)
            column = Gtk.ColumnViewColumn(title=title, factory=factory, expand=expand,
                                          resizable=True)
            column.set_sorter(Gtk.CustomSorter.new(self._make_sort(attr)))
            self.column_view.append_column(column)
        sorter = Gtk.MultiSorter()
        sorter.append(Gtk.CustomSorter.new(lambda a, b, *_: _cmp(not a.entry.is_dir,
                                                                  not b.entry.is_dir)))
        sorter.append(self.column_view.get_sorter())
        self.sort_model.set_sorter(sorter)
        self.column_view.sort_by_column(self.column_view.get_columns().get_item(0),
                                        Gtk.SortType.ASCENDING)
        self.column_view.connect("activate", self._on_activate)

        drag = Gtk.DragSource(actions=Gdk.DragAction.COPY)
        drag.connect("prepare", self._on_drag_prepare)
        self.column_view.add_controller(drag)

        click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        click.connect("pressed", self._on_context_click)
        self.column_view.add_controller(click)
        ctx = Gio.Menu()
        ctx.append("_Open", "win.open-item")
        ctx.append("E_xtract To…", "win.extract")
        ctx.append("_Delete", "win.delete")
        self.context_menu = Gtk.PopoverMenu(menu_model=ctx, has_arrow=False,
                                            halign=Gtk.Align.START)
        self.context_menu.set_parent(self.column_view)

        return Gtk.ScrolledWindow(child=self.column_view, vexpand=True)

    @staticmethod
    def _make_sort(attr: str):
        def sort(a, b, *_):
            if attr == "mtime":
                return _cmp(a.entry.mtime, b.entry.mtime)
            return _cmp(getattr(a, attr), getattr(b, attr))
        return sort

    @staticmethod
    def _setup_cell(_factory, item, attr: str, numeric: bool) -> None:
        label = Gtk.Label(xalign=1 if numeric else 0, ellipsize=Pango.EllipsizeMode.END)
        if numeric:
            label.add_css_class("numeric")
        if attr == "sort_name":
            box = Gtk.Box(spacing=8)
            box.append(Gtk.Image(accessible_role=Gtk.AccessibleRole.PRESENTATION))
            box.append(label)
            item.set_child(box)
        else:
            if attr != "type_text":
                label.add_css_class("dim-label")
            item.set_child(label)

    @staticmethod
    def _bind_cell(_factory, item, attr: str) -> None:
        obj: EntryItem = item.get_item()
        entry = obj.entry
        child = item.get_child()
        if attr == "sort_name":
            image, label = child.get_first_child(), child.get_last_child()
            image.set_from_gicon(icon_for(entry.name, entry.is_dir))
            suffix = " 🔒" if entry.encrypted else ""
            if entry.kind is EntryKind.SYMLINK:
                suffix += f" → {entry.link_target}"
            label.set_label(entry.name + suffix)
            label.set_tooltip_text(entry.path)
        elif attr == "size":
            child.set_label(format_size(obj.size))
        elif attr == "packed":
            child.set_label(format_size(obj.packed))
        elif attr == "ratio":
            child.set_label(format_ratio(obj.ratio))
        elif attr == "type_text":
            child.set_label(obj.type_text)
        elif attr == "mtime":
            child.set_label(format_date(entry.mtime))

    # ------------------------------------------------------------- actions
    def _install_actions(self) -> None:
        def add(name, callback, param=None):
            action = Gio.SimpleAction.new(name, param)
            action.connect("activate", callback)
            self.add_action(action)
            return action

        add("open", lambda *_: self.choose_archive())
        add("new", lambda *_: self.new_archive([]))
        add("open-recent", lambda _a, p: self.open_archive(Gio.File.new_for_uri(p.get_string()).get_path()),
            GLib.VariantType.new("s"))
        add("add-files", lambda *_: self.choose_sources_to_add(False))
        add("add-folder", lambda *_: self.choose_sources_to_add(True))
        add("extract", lambda *_: self.extract())
        add("test", lambda *_: self.test())
        add("delete", lambda *_: self.delete_selected())
        add("info", lambda *_: show_info(self, self.info) if self.info else None)
        add("up", lambda *_: self.go_up())
        add("open-item", lambda *_: self.open_selected())
        add("close-archive", lambda *_: self.close_archive())
        add("search", lambda *_: self.search_button.set_active(not self.search_button.get_active()))
        self.refresh_recent()

    def _action(self, name: str) -> Gio.SimpleAction:
        return self.lookup_action(name)

    def _update_state(self) -> None:
        has = self.info is not None
        writable = bool(has and self.info.format_key
                        and not CREATE_FORMATS[self.info.format_key].single_file)
        selected = self.selected_entries() if has else []
        for name in ("extract", "test", "info", "close-archive", "search"):
            self._action(name).set_enabled(has)
        for name in ("add-files", "add-folder"):
            self._action(name).set_enabled(writable)
        self.add_button.set_sensitive(writable)
        self._action("delete").set_enabled(writable and bool(selected))
        self._action("up").set_enabled(has and bool(self.cwd))
        self._action("open-item").set_enabled(len(selected) == 1)
        self.pathbar.set_visible(has)
        self.search_button.set_visible(has)
        if not has:
            self.title_widget.set_title("NovaRAR")
            self.title_widget.set_subtitle("")
            self.status_left.set_label("")
            self.status_right.set_label("")
            self.stack.set_visible_child_name("empty")
            return
        self.stack.set_visible_child_name("browser")
        count = self.sort_model.get_n_items()
        if selected:
            total = sum(self.index.size_of(e.path) for e in selected)
            self.status_left.set_label(f"{len(selected)} of {count} selected · {format_size(total)}")
        else:
            self.status_left.set_label(f"{count} item{'s' if count != 1 else ''}")
        info = self.info
        ratio = f" · ratio {format_ratio(info.ratio)}" if info.ratio is not None else ""
        self.status_right.set_label(
            f"{info.file_count} files · {format_size(info.total_size)} → "
            f"{format_size(info.archive_size)}{ratio}")

    # ------------------------------------------------------ open & browse
    def choose_archive(self) -> None:
        chooser = Gtk.FileDialog(title="Open Archive", modal=True)
        filters = Gio.ListStore(item_type=Gtk.FileFilter)
        archives = Gtk.FileFilter(name="Archives")
        for mime in ARCHIVE_MIME_TYPES:
            archives.add_mime_type(mime)
        for ext in READ_EXTENSIONS:
            archives.add_suffix(ext.lstrip("."))
        everything = Gtk.FileFilter(name="All Files")
        everything.add_pattern("*")
        filters.append(archives)
        filters.append(everything)
        chooser.set_filters(filters)
        chooser.set_default_filter(archives)
        if self.archive_path:
            chooser.set_initial_folder(Gio.File.new_for_path(os.path.dirname(self.archive_path)))

        def done(dlg, result):
            try:
                file = dlg.open_finish(result)
            except GLib.Error:
                return
            if file and file.get_path():
                self.open_archive(file.get_path())

        chooser.open(self, None, done)

    def open_path(self, path: str) -> None:
        """Open an archive, or start a new archive from a non-archive path."""
        if os.path.isdir(path):
            self.new_archive([path])
        else:
            self.open_archive(path)

    def open_archive(self, path: str, folder: str = "", password: str | None = None,
                     on_loaded=None) -> None:
        path = first_volume(os.path.abspath(path))
        if self.archive_path != path:
            password = password or None
        else:
            password = password or self.password

        def work(job, pw):
            return backends.open_archive(path, pw, job)

        def done(result, pw):
            self.backend, self.info = result
            self.archive_path = path
            self.password = pw
            self.index = ArchiveIndex(self.info.entries)
            name = os.path.basename(path)
            self.title_widget.set_title(name)
            lock = " · encrypted" if self.info.encrypted else ""
            ro = "" if self.info.format_key else " · read-only"
            self.title_widget.set_subtitle(f"{self.info.description}{lock}{ro}")
            self.set_title(f"{name} – NovaRAR")
            self.add_recent(path)
            self.navigate(folder if self.index.is_dir(folder) else "")
            unsafe = sum(1 for e in self.info.entries if e.unsafe)
            if unsafe:
                self.toast(f"{unsafe} entr{'ies' if unsafe != 1 else 'y'} with unsafe paths hidden")
            if on_loaded:
                on_loaded()

        self.runner.run("Opening archive…", work, on_success=done, password=password,
                        archive_name=os.path.basename(path))

    def extract_here(self, path: str, target_dir: str | None = None,
                     close_after: bool = False) -> None:
        """One-shot extraction used by the file-manager integration.

        Without ``target_dir`` the archive is extracted beside itself: directly
        if it holds a single top-level folder that does not exist yet,
        otherwise into a new folder named after the archive.
        """
        def loaded():
            parent = target_dir or os.path.dirname(self.archive_path)
            top = self.index.children("")
            flat = (target_dir is None and len(top) == 1 and top[0].is_dir
                    and not os.path.lexists(os.path.join(parent, top[0].name)))
            if target_dir is not None or flat:
                dest = parent
            else:
                dest = unique_path(os.path.join(parent, archive_stem(self.archive_path)))
            shown = os.path.join(parent, top[0].name) if flat else dest
            policy = self.settings["conflict_policy"]
            prompt = ConflictPrompt(self) if policy == "ask" else None
            fixed = ConflictPolicy.OVERWRITE if policy == "ask" else ConflictPolicy(policy)
            path_, backend = self.archive_path, self.backend

            def done(result, pw):
                self.password = pw
                self.app.notify_done(f"Extracted {os.path.basename(path_)}",
                                     f"{result.extracted} items → {shown}")
                if result.skipped:
                    self.show_skipped(result.skipped)
                elif close_after:
                    self.close()

            self.runner.run("Extracting…",
                            lambda job, pw: backend.extract(path_, dest, password=pw, policy=fixed,
                                                            resolver=prompt, job=job),
                            on_success=done, password=self.password,
                            archive_name=os.path.basename(path_), conflict_prompt=prompt)

        self.open_archive(path, on_loaded=loaded)

    def close_archive(self) -> None:
        self.backend = self.info = self.index = self.archive_path = None
        self.password = None
        self.cwd = ""
        self.store.remove_all()
        self.set_title("NovaRAR")
        self._update_state()

    def navigate(self, folder: str) -> None:
        self.cwd = folder
        items = []
        for entry in self.index.children(folder):
            if entry.is_dir:
                items.append(EntryItem(entry, self.index.size_of(entry.path),
                                       self.index.packed_of(entry.path)))
            else:
                items.append(EntryItem(entry, entry.size, entry.compressed_size))
        self.search_entry.set_text("")
        self.store.splice(0, self.store.get_n_items(), items)
        self._rebuild_crumbs()
        self._update_state()
        self.column_view.scroll_to(0, None, Gtk.ListScrollFlags.NONE, None) if items else None

    def _rebuild_crumbs(self) -> None:
        while (child := self.crumbs.get_first_child()) is not None:
            self.crumbs.remove(child)
        parts = [p for p in self.cwd.split("/") if p]
        targets = [("", os.path.basename(self.archive_path))]
        for i, part in enumerate(parts):
            targets.append(("/".join(parts[: i + 1]), part))
        for i, (target, label) in enumerate(targets):
            button = Gtk.Button(label=label, css_classes=["flat"], use_underline=False)
            if i == 0:
                button.set_child(Adw.ButtonContent(icon_name="package-x-generic-symbolic",
                                                   label=label, use_underline=False))
            if i == len(targets) - 1:
                button.add_css_class("heading")
            button.connect("clicked", lambda _b, t=target: self.navigate(t))
            self.crumbs.append(button)
            if i < len(targets) - 1:
                self.crumbs.append(Gtk.Label(label="/", css_classes=["dim-label"],
                                             accessible_role=Gtk.AccessibleRole.PRESENTATION))

    def go_up(self) -> None:
        if self.cwd:
            previous = self.cwd
            self.navigate(os.path.dirname(self.cwd))
            for i in range(self.sort_model.get_n_items()):
                if self.sort_model.get_item(i).entry.path == previous:
                    self.selection.select_item(i, True)
                    self.column_view.scroll_to(i, None, Gtk.ListScrollFlags.FOCUS, None)
                    break

    def _filter_item(self, item: EntryItem, *_args) -> bool:
        text = self.search_entry.get_text().strip().casefold() if hasattr(self, "search_entry") else ""
        return not text or text in item.entry.name.casefold()

    def _filter_changed(self) -> None:
        self.filter.changed(Gtk.FilterChange.DIFFERENT)
        self._update_state()

    def selected_entries(self) -> list[ArchiveEntry]:
        out = []
        bitset = self.selection.get_selection()
        ok, iterator, pos = Gtk.BitsetIter.init_first(bitset)
        while ok:
            out.append(self.sort_model.get_item(pos).entry)
            ok, pos = iterator.next()
        return out

    def _on_activate(self, _view, position: int) -> None:
        entry = self.sort_model.get_item(position).entry
        if entry.is_dir:
            self.navigate(entry.path)
        else:
            self.open_entry(entry)

    def _on_drag_prepare(self, _source, _x, _y):
        """Extract the selection to a private temp folder and offer it as files.

        This runs synchronously inside the drag gesture, so it is limited to
        small selections and never prompts for a password.
        """
        selected = self.selected_entries()
        if not selected or self.runner.busy:
            return None
        if sum(self.index.size_of(e.path) for e in selected) > DRAG_LIMIT:
            self.toast("The selection is too large to drag; use Extract instead")
            return None
        workdir = tempfile.mkdtemp(prefix="drag-", dir=self.app.temp_root())
        try:
            self.backend.extract(self.archive_path, workdir, members=[e.path for e in selected],
                                 base=self.cwd, password=self.password)
        except ArchiveError as exc:
            self.toast(str(exc))
            return None
        files = [Gio.File.new_for_path(os.path.join(workdir, e.name)) for e in selected
                 if os.path.lexists(os.path.join(workdir, e.name))]
        if not files:
            return None
        return Gdk.ContentProvider.new_for_value(Gdk.FileList.new_from_list(files))

    def _on_context_click(self, gesture, _n, x, y) -> None:
        if not self.selected_entries():
            return
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        self.context_menu.set_pointing_to(rect)
        self.context_menu.popup()

    def open_selected(self) -> None:
        selected = self.selected_entries()
        if len(selected) == 1:
            if selected[0].is_dir:
                self.navigate(selected[0].path)
            else:
                self.open_entry(selected[0])

    def open_entry(self, entry: ArchiveEntry) -> None:
        """Extract one file to a private temp folder and hand it to the default app.

        Execute bits are removed first so the file is opened as data, never run.
        """
        if entry.kind is not EntryKind.FILE:
            self.toast("Only regular files can be opened")
            return
        workdir = tempfile.mkdtemp(prefix="open-", dir=self.app.temp_root())
        path, backend = self.archive_path, self.backend

        def work(job, pw):
            backend.extract(path, workdir, members=[entry.path], base=entry.parent,
                            password=pw, job=job)
            return os.path.join(workdir, entry.name)

        def done(target, pw):
            self.password = pw
            if not os.path.isfile(target):
                self.show_error("Cannot Open File", "The file could not be extracted.")
                return
            mode = os.stat(target).st_mode
            os.chmod(target, stat.S_IMODE(mode) & ~0o111 & 0o666)
            launcher = Gtk.FileLauncher(file=Gio.File.new_for_path(target))
            launcher.launch(self, None, self._launch_done)

        self.runner.run("Opening file…", work, on_success=done, password=self.password,
                        archive_name=os.path.basename(path))

    def _launch_done(self, launcher, result) -> None:
        try:
            launcher.launch_finish(result)
        except GLib.Error as exc:
            if not exc.matches(Gtk.dialog_error_quark(), Gtk.DialogError.DISMISSED):
                self.toast(f"Could not open the file: {exc.message}")

    # ---------------------------------------------------------- operations
    def extract(self) -> None:
        if not self.info:
            return
        selected = self.selected_entries()
        path, backend = self.archive_path, self.backend
        cwd = self.cwd

        def accept(dest: str, policy: str, open_after: bool, selected_only: bool) -> None:
            members = [e.path for e in selected] if selected_only else None
            base = cwd if selected_only else ""
            prompt = ConflictPrompt(self) if policy == "ask" else None
            fixed = ConflictPolicy.OVERWRITE if policy == "ask" else ConflictPolicy(policy)

            def work(job, pw):
                return backend.extract(path, dest, members=members, base=base, password=pw,
                                       policy=fixed, resolver=prompt, job=job)

            def done(result, pw):
                self.password = pw
                self.toast(f"Extracted {result.extracted} item{'s' if result.extracted != 1 else ''}")
                if result.skipped:
                    self.show_skipped(result.skipped)
                if open_after:
                    Gtk.FileLauncher(file=Gio.File.new_for_path(dest)).launch(self, None,
                                                                               self._launch_done)

            self.runner.run("Extracting…", work, on_success=done, password=self.password,
                            archive_name=os.path.basename(path), conflict_prompt=prompt)

        ExtractDialog(self, path, len(selected), self.settings, accept)

    def test(self) -> None:
        if not self.info:
            return
        path, backend = self.archive_path, self.backend

        def done(result, pw):
            self.password = pw
            if result.ok:
                dialog = Adw.AlertDialog(heading="No Errors Found",
                                         body=f"All {result.tested} files in “{os.path.basename(path)}” "
                                              "were read and verified successfully.")
            else:
                lines = "\n".join(f"• {name or 'archive'}: {msg}" for name, msg in result.errors[:15])
                more = f"\n…and {len(result.errors) - 15} more" if len(result.errors) > 15 else ""
                dialog = Adw.AlertDialog(heading="Archive Is Damaged",
                                         body=f"{len(result.errors)} problem(s) found:\n\n{lines}{more}")
            dialog.add_response("close", "_Close")
            dialog.present(self)

        self.runner.run("Testing archive…", lambda job, pw: backend.test(path, pw, job),
                        on_success=done, password=self.password,
                        archive_name=os.path.basename(path))

    def choose_sources_to_add(self, folders: bool) -> None:
        if not self._action("add-files").get_enabled():
            return
        chooser = Gtk.FileDialog(title="Add Folders" if folders else "Add Files", modal=True)

        def done(dlg, result):
            try:
                files = (dlg.select_multiple_folders_finish(result) if folders
                         else dlg.open_multiple_finish(result))
            except GLib.Error:
                return
            paths = [files.get_item(i).get_path() for i in range(files.get_n_items())]
            self.add_to_archive([p for p in paths if p])

        if folders:
            chooser.select_multiple_folders(self, None, done)
        else:
            chooser.open_multiple(self, None, done)

    def add_to_archive(self, sources: list[str]) -> None:
        if not sources or not self.info:
            return
        path, backend, folder = self.archive_path, self.backend, self.cwd

        def done(_result, pw):
            self.toast(f"Added {len(sources)} item{'s' if len(sources) != 1 else ''}")
            self.open_archive(path, folder, pw)

        self.runner.run("Adding files…",
                        lambda job, pw: backend.add(path, sources, folder=folder, password=pw, job=job),
                        on_success=done, password=self.password,
                        archive_name=os.path.basename(path))

    def delete_selected(self) -> None:
        selected = self.selected_entries()
        if not selected or not self._action("delete").get_enabled():
            return
        names = ", ".join(f"“{e.name}”" for e in selected[:3])
        if len(selected) > 3:
            names += f" and {len(selected) - 3} more"
        dialog = Adw.AlertDialog(heading="Delete From Archive?",
                                 body=f"{names} will be permanently removed from the archive.")
        dialog.add_response("cancel", "_Cancel")
        dialog.add_response("delete", "_Delete")
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_close_response("cancel")
        path, backend, folder = self.archive_path, self.backend, self.cwd
        members = [e.path for e in selected]

        def done(_result, pw):
            self.toast(f"Deleted {len(members)} item{'s' if len(members) != 1 else ''}")
            self.open_archive(path, folder, pw)

        def on_response(_d, response):
            if response == "delete":
                self.runner.run("Deleting…",
                                lambda job, pw: backend.delete(path, members, password=pw, job=job),
                                on_success=done, password=self.password,
                                archive_name=os.path.basename(path))

        dialog.connect("response", on_response)
        dialog.present(self)

    def new_archive(self, sources: list[str]) -> None:
        def accept(output, srcs, options):
            def done(_result, _pw):
                self.toast(f"Created {os.path.basename(output)}")
                self.open_archive(output, password=options.password)

            self.runner.run("Creating archive…",
                            lambda job, _pw: backends.default_writer().create(output, srcs, options, job),
                            on_success=done)

        CreateDialog(self, sources, self.settings, accept)

    # ------------------------------------------------------- drag and drop
    def _install_drop_target(self) -> None:
        target = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        target.connect("drop", self._on_drop)
        self.add_controller(target)

    def _on_drop(self, _target, value, _x, _y) -> bool:
        paths = [f.get_path() for f in value.get_files() if f.get_path()]
        own = self.app.temp_root() + os.sep
        if not paths or all(p.startswith(own) for p in paths):
            return False  # nothing, or our own drag coming back
        single_archive = (len(paths) == 1 and os.path.isfile(paths[0])
                          and backends.backend_for_or_none(paths[0]) is not None)
        if self.info is None:
            if single_archive:
                self.open_archive(paths[0])
            else:
                self.new_archive(paths)
            return True
        writable = self._action("add-files").get_enabled()
        if not writable and not single_archive:
            self.toast("This archive format is read-only; files cannot be added")
            return False
        if writable and not single_archive:
            self._confirm_add(paths)
            return True
        dialog = Adw.AlertDialog(heading="Dropped an Archive",
                                 body=f"Open “{os.path.basename(paths[0])}” or add it to the "
                                      "current archive?")
        dialog.add_response("cancel", "_Cancel")
        if writable:
            dialog.add_response("add", "_Add to Archive")
        dialog.add_response("open", "_Open")
        dialog.set_response_appearance("open", Adw.ResponseAppearance.SUGGESTED)
        dialog.connect("response", lambda _d, r: self.open_archive(paths[0]) if r == "open"
                       else self.add_to_archive(paths) if r == "add" else None)
        dialog.present(self)
        return True

    def _confirm_add(self, paths: list[str]) -> None:
        where = f"“{self.cwd}”" if self.cwd else "the archive root"
        dialog = Adw.AlertDialog(heading="Add to Archive?",
                                 body=f"Add {len(paths)} item{'s' if len(paths) != 1 else ''} to "
                                      f"{where} in “{os.path.basename(self.archive_path)}”?")
        dialog.add_response("cancel", "_Cancel")
        dialog.add_response("add", "_Add")
        dialog.set_response_appearance("add", Adw.ResponseAppearance.SUGGESTED)
        dialog.connect("response", lambda _d, r: self.add_to_archive(paths) if r == "add" else None)
        dialog.present(self)

    # ------------------------------------------------------------ recents
    def add_recent(self, path: str) -> None:
        Gtk.RecentManager.get_default().add_item(Gio.File.new_for_path(path).get_uri())
        GLib.idle_add(self.refresh_recent)

    def refresh_recent(self) -> bool:
        self.recent_menu.remove_all()
        app_name = GLib.get_application_name()
        items = [i for i in Gtk.RecentManager.get_default().get_items()
                 if i.has_application(app_name) and i.exists() and i.is_local()]
        items.sort(key=lambda i: i.get_modified().to_unix(), reverse=True)
        for item in items[:10]:
            label = item.get_display_name().replace("_", "__")
            menu_item = Gio.MenuItem.new(label, None)
            menu_item.set_action_and_target_value("win.open-recent",
                                                  GLib.Variant.new_string(item.get_uri()))
            self.recent_menu.append_item(menu_item)
        if not items:
            self.recent_menu.append("No recent archives", "win.none")
        return False

    # ------------------------------------------------------------ feedback
    def toast(self, message: str) -> None:
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(message), timeout=3))

    def show_error(self, heading: str, body: str) -> None:
        dialog = Adw.AlertDialog(heading=heading, body=body)
        dialog.add_response("close", "_Close")
        dialog.present(self)

    def show_skipped(self, skipped: list[tuple[str, str]]) -> None:
        lines = "\n".join(f"• {name}: {reason}" for name, reason in skipped[:15])
        more = f"\n…and {len(skipped) - 15} more" if len(skipped) > 15 else ""
        dialog = Adw.AlertDialog(heading=f"{len(skipped)} Item(s) Not Extracted",
                                 body=f"{lines}{more}")
        dialog.add_response("close", "_Close")
        dialog.present(self)

    def _on_close_request(self, _window) -> bool:
        if self.runner.job is not None:
            self.runner.job.cancel()
        width, height = self.get_default_size()
        if not self.is_maximized() and width > 0 and height > 0:
            self.settings["window_width"] = width
            self.settings["window_height"] = height
        return False
