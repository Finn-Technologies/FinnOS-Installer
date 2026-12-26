"""The app for GNOME and every desktop that is not built with Qt."""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import APP_ID, APP_NAME, content, diskbar, system  # noqa: E402
from .flow import Flow  # noqa: E402
from .model import Backend, PartKind  # noqa: E402

ICONS = {
    "processor": "application-x-firmware-symbolic",
    "memory": "media-flash-symbolic",
    "startup": "system-shutdown-symbolic",
    "security": "security-high-symbolic",
    "encryption": "system-lock-screen-symbolic",
    "power": "ac-adapter-symbolic",
    "disk": "drive-harddisk-symbolic",
    "boot": "folder-symbolic",
    "space": "drive-multidisk-symbolic",
    "unallocated": "drive-harddisk-symbolic",
    "download": "folder-download-symbolic",
    "copy": "edit-copy-symbolic",
    "restart": "system-reboot-symbolic",
    "other": "computer-symbolic",
    "log": "text-x-generic-symbolic",
}
STATES = {
    "info": ("dialog-information-symbolic", "accent"),
    "success": ("object-select-symbolic", "success"),
    "warning": ("dialog-warning-symbolic", "warning"),
    "error": ("dialog-error-symbolic", "error"),
    "restart": ("system-reboot-symbolic", "accent"),
}
CSS = """
.notice { padding: 12px 16px; }
.notice.info { background-color: color-mix(in srgb, var(--accent-bg-color) 10%, var(--card-bg-color)); }
.notice.success { background-color: color-mix(in srgb, var(--success-bg-color) 14%, var(--card-bg-color)); }
.notice.warning { background-color: color-mix(in srgb, var(--warning-bg-color) 14%, var(--card-bg-color)); }
.notice.error { background-color: color-mix(in srgb, var(--error-bg-color) 14%, var(--card-bg-color)); }
.disk-part { border-radius: 8px; }
.disk-part.system, .disk-part.other, .disk-part.data { background-color: color-mix(in srgb, currentColor 10%, transparent); }
.disk-part.finnos { background-color: var(--accent-bg-color); color: var(--accent-fg-color); }
.disk-part.small { background-color: color-mix(in srgb, currentColor 30%, transparent); }
.disk-part.free { border: 1px dashed color-mix(in srgb, currentColor 35%, transparent); }
.legend .disk-part { border-radius: 4px; min-width: 14px; min-height: 14px; }
.footer { padding: 12px 24px; }
.footer button { min-width: 110px; }
.status-icon { -gtk-icon-size: 64px; }
"""


def icon_name(key: str) -> str:
    if key == "system":
        logo = system.logo_name()
        theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
        return logo if logo and theme.has_icon(logo) else ICONS["other"]
    return ICONS[key]


def label(text: str, *classes: str, role: Gtk.AccessibleRole | None = None, **properties: Any) -> Gtk.Label:
    if role is not None:
        properties["accessible_role"] = role
    return Gtk.Label(label=text, xalign=0, wrap=True, css_classes=list(classes), **properties)


def state_icon(state: str, name: str) -> Gtk.Widget:
    if state == "running":
        icon = Adw.Spinner(valign=Gtk.Align.CENTER)
    elif state == "waiting":
        icon = Gtk.Image(icon_name="content-loading-symbolic", css_classes=["dim-label"])
    else:
        image, style = STATES[state]
        icon = Gtk.Image(icon_name=image, css_classes=[style])
    icon.update_property([Gtk.AccessibleProperty.LABEL], [name])
    return icon


def make_row(row: content.Row) -> Adw.ActionRow:
    widget = Adw.ActionRow(title=row.title, subtitle=row.detail, use_markup=False)
    widget.add_prefix(Gtk.Image(icon_name=icon_name(row.icon), accessible_role=Gtk.AccessibleRole.PRESENTATION))
    if row.state:
        widget.add_suffix(state_icon(row.state, row.state_name))
    return widget


class NoticeBox(Gtk.Box):
    def __init__(self) -> None:
        super().__init__(spacing=12, css_classes=["card", "notice"], accessible_role=Gtk.AccessibleRole.STATUS)
        self.icon = Gtk.Image(valign=Gtk.Align.START, margin_top=2)
        self.title = label("", "heading")
        self.text = label("", selectable=True)
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        words.append(self.title)
        words.append(self.text)
        self.append(self.icon)
        self.append(words)

    def set(self, notice: content.Notice | None) -> None:
        self.set_visible(notice is not None)
        if notice is None:
            return
        icon, style = STATES[notice.kind]
        self.icon.set_from_icon_name(icon)
        self.icon.set_css_classes([style])
        self.set_css_classes(["card", "notice", notice.kind])
        self.title.set_label(notice.title)
        self.text.set_label(notice.text)
        self.text.set_visible(bool(notice.text))
        self.announce(f"{notice.title}. {notice.text}", Gtk.AccessibleAnnouncementPriority.MEDIUM)


class DiskBar(Gtk.Widget):
    """The disk in proportion. `legend` names the parts that are too narrow for their own text."""

    __gtype_name__ = "FinnDiskBar"

    def __init__(self) -> None:
        super().__init__(accessible_role=Gtk.AccessibleRole.IMG, hexpand=True)
        self.parts: list[tuple[int, Gtk.Widget, Gtk.Widget | None]] = []
        self.legend = Gtk.FlowBox(
            can_focus=False,
            selection_mode=Gtk.SelectionMode.NONE,
            column_spacing=18,
            max_children_per_line=6,
            css_classes=["legend"],
            visible=False,
        )
        self.keys: list[Gtk.Widget] = []

    def show_use(self, use: content.SpaceUse) -> None:
        for _, box, _ in self.parts:
            box.unparent()
        self.parts = []
        self.legend.remove_all()
        self.keys = []
        for part in use.parts:
            box = Gtk.Box(css_classes=["disk-part", part.kind.value], overflow=Gtk.Overflow.HIDDEN)
            text = f"{part.name}: {content.size(part.size)}"
            box.set_tooltip_text(text)
            words = None
            if part.kind is not PartKind.SMALL:
                words = Gtk.Box(spacing=10, margin_start=12, margin_end=12)
                if part.icon:
                    words.append(Gtk.Image(icon_name=icon_name(part.icon)))
                lines = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
                lines.append(Gtk.Label(label=part.name, xalign=0, ellipsize=3, css_classes=["heading"]))
                lines.append(Gtk.Label(label=content.size(part.size), xalign=0, ellipsize=3, css_classes=["caption"]))
                words.append(lines)
                box.append(words)
            key = Gtk.Box(spacing=8)
            key.append(Gtk.Box(css_classes=["disk-part", part.kind.value], valign=Gtk.Align.CENTER))
            key.append(Gtk.Label(label=f"{part.name} {content.size(part.size)}", css_classes=["caption"]))
            child = Gtk.FlowBoxChild(child=key, visible=False, focusable=False)
            self.legend.append(child)
            self.keys.append(child)
            box.set_parent(self)
            self.parts.append((part.size, box, words))
        self.update_property([Gtk.AccessibleProperty.LABEL], [use.summary])
        self.queue_resize()

    def do_measure(self, orientation: Gtk.Orientation, for_size: int) -> tuple[int, int, int, int]:
        if orientation is Gtk.Orientation.VERTICAL:
            return diskbar.HEIGHT, diskbar.HEIGHT, -1, -1
        least = len(self.parts) * (diskbar.MINIMUM + diskbar.GAP)
        return least, least, -1, -1

    def do_size_allocate(self, width: int, height: int, baseline: int) -> None:
        shares = diskbar.widths([size for size, _, _ in self.parts], width)
        narrow = [
            words is not None and share < diskbar.LABEL_WIDTH for share, (_, _, words) in zip(shares, self.parts, strict=True)
        ]
        # A widget cannot change others while it is laid out.
        GLib.idle_add(self.update_legend, narrow)
        x = 0.0
        for share, (_, box, words) in zip(shares, self.parts, strict=True):
            if words:
                words.set_visible(share >= diskbar.LABEL_WIDTH)
            box.measure(Gtk.Orientation.HORIZONTAL, -1)
            area = Gdk.Rectangle()
            area.x, area.y, area.width, area.height = round(x), 0, round(share), height
            if self.get_direction() is Gtk.TextDirection.RTL:
                area.x = width - area.x - area.width
            box.size_allocate(area, -1)
            x += share + diskbar.GAP

    def do_dispose(self) -> None:
        for _, box, _ in self.parts:
            box.unparent()
        self.parts = []
        Gtk.Widget.do_dispose(self)

    def update_legend(self, narrow: list[bool]) -> None:
        if len(narrow) == len(self.keys):
            for key, show in zip(self.keys, narrow, strict=True):
                key.set_visible(show)
            self.legend.set_visible(any(narrow))


class Page(Gtk.Box):
    """Content that scrolls above a bar with the buttons."""

    def __init__(self, flow: Flow) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.flow = flow
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12, margin_bottom=24)
        self.body.set_margin_start(24)
        self.body.set_margin_end(24)
        clamp = Adw.Clamp(maximum_size=800, tightening_threshold=700, child=self.body)
        scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True, child=clamp)
        self.footer = Gtk.Box(spacing=12, css_classes=["footer"])
        self.footer.append(Gtk.Box(hexpand=True))
        view = Adw.ToolbarView(content=scroller, vexpand=True, bottom_bar_style=Adw.ToolbarStyle.RAISED_BORDER)
        view.add_bottom_bar(self.footer)
        self.append(view)

    def heading(self, title: str = "", detail: str = "") -> tuple[Gtk.Label, Gtk.Label]:
        head = label(title, "title-1", role=Gtk.AccessibleRole.HEADING)
        text = label(detail, "dim-label")
        self.body.append(head)
        self.body.append(text)
        return head, text

    def section(self, title: str) -> Gtk.Label:
        head = label(title, "heading", role=Gtk.AccessibleRole.HEADING, margin_top=12)
        self.body.append(head)
        return head

    def group(self) -> Gtk.ListBox:
        rows = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        self.body.append(rows)
        return rows

    def button(self, text: str, action: Callable[[], None], *classes: str) -> Gtk.Button:
        button = Gtk.Button(label=text, css_classes=list(classes))
        button.connect("clicked", lambda _: action())
        self.footer.append(button)
        return button

    def focus(self) -> None:
        button = getattr(self, "primary", None)
        if button and button.is_sensitive():
            button.grab_focus()


class CheckPage(Page):
    def __init__(self, flow: Flow) -> None:
        super().__init__(flow)
        top = Gtk.Box(spacing=18)
        top.append(Gtk.Image(icon_name=APP_ID, pixel_size=72, accessible_role=Gtk.AccessibleRole.PRESENTATION))
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, valign=Gtk.Align.CENTER)
        self.title = label("", "title-1", role=Gtk.AccessibleRole.HEADING)
        self.detail = label("", "dim-label")
        words.append(self.title)
        words.append(self.detail)
        top.append(words)
        self.body.append(top)
        self.summary = NoticeBox()
        self.summary.set_margin_top(12)
        self.body.append(self.summary)
        self.busy = Gtk.ProgressBar(margin_top=6)
        self.busy.update_property([Gtk.AccessibleProperty.LABEL], ["Checking this PC"])
        self.body.append(self.busy)
        self.rows_title = self.section("PC requirements")
        self.rows = self.group()
        self.again = self.button("Check again", flow.check)
        self.primary = self.button("Next", flow.choose_space, "suggested-action")
        self.timer = 0
        self.connect("unrealize", lambda _: self.pulse(False))

    def pulse(self, on: bool) -> None:
        if on and not self.timer:
            self.timer = GLib.timeout_add(80, lambda: self.busy.pulse() or True)
        elif not on and self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0

    def update(self, view: content.CheckView) -> None:
        self.title.set_label(view.title)
        self.detail.set_label(view.detail)
        self.summary.set(view.summary)
        self.busy.set_visible(view.checking)
        self.pulse(view.checking)
        self.rows_title.set_visible(bool(view.rows))
        self.rows.set_visible(bool(view.rows))
        self.rows.remove_all()
        for row in view.rows:
            widget = make_row(row)
            if row.firmware_help:
                button = Gtk.Button(label="Restart to firmware settings", valign=Gtk.Align.CENTER)
                button.connect("clicked", lambda _: self.flow.restart_to_firmware())
                widget.add_suffix(button)
            self.rows.append(widget)
        self.again.set_visible(view.can_repeat)
        self.primary.set_sensitive(view.can_continue)


class SpacePage(Page):
    def __init__(self, flow: Flow) -> None:
        super().__init__(flow)
        self.title, self.detail = self.heading()
        self.section("Disk")
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16, css_classes=["card"])
        inside = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        for side in ("top", "bottom", "start", "end"):
            getattr(inside, f"set_margin_{side}")(14)
        name = Gtk.Box(spacing=12)
        name.append(Gtk.Image(icon_name=icon_name("disk")))
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.disk_name = label("")
        self.disk_size = label("", "dim-label", "caption")
        words.append(self.disk_name)
        words.append(self.disk_size)
        name.append(words)
        inside.append(name)
        self.bar = DiskBar()
        inside.append(self.bar)
        inside.append(self.bar.legend)
        card.append(inside)
        self.body.append(card)

        self.problem = NoticeBox()
        self.body.append(self.problem)
        self.sources_title = self.section("Where the space comes from")
        self.sources = self.group()
        self.size_title = self.section("Size")
        self.size_rows = self.group()
        self.adjustment = Gtk.Adjustment(step_increment=1, page_increment=10)
        self.size_row = Adw.ActionRow(title="Space for FinnOS (GB)")
        self.size_row.add_prefix(Gtk.Image(icon_name=icon_name("space")))
        self.slider = Gtk.Scale(adjustment=self.adjustment, draw_value=False, width_request=200, valign=Gtk.Align.CENTER)
        self.slider.update_property([Gtk.AccessibleProperty.LABEL], ["Space for FinnOS in gigabytes"])
        self.exact = Gtk.SpinButton(adjustment=self.adjustment, numeric=True, width_chars=4, valign=Gtk.Align.CENTER)
        self.exact.update_property([Gtk.AccessibleProperty.LABEL], ["Exact space for FinnOS in gigabytes"])
        self.size_row.add_suffix(self.slider)
        self.size_row.add_suffix(self.exact)
        self.size_rows.append(self.size_row)
        self.keeps = Adw.ActionRow(use_markup=False)
        self.keeps.add_prefix(Gtk.Image(icon_name=icon_name("system")))
        self.keeps_size = Gtk.Label(css_classes=["numeric"])
        self.keeps.add_suffix(self.keeps_size)
        self.size_rows.append(self.keeps)
        self.again = self.button("Check again", lambda: flow.check(back=True))
        self.primary = self.button("Next", flow.review, "suggested-action")
        self.changing = False
        self.adjustment.connect("value-changed", self.on_size)
        self.rows: list[Adw.ActionRow] = []

    def on_size(self, adjustment: Gtk.Adjustment) -> None:
        if not self.changing:
            self.flow.choose_size(round(adjustment.get_value()))

    def update(self, view: content.SpaceView) -> None:
        self.title.set_label(view.title)
        self.detail.set_label(view.detail)
        self.disk_name.set_label(view.disk_name)
        self.disk_size.set_label(view.disk_size)
        self.problem.set(view.problem)
        usable = view.problem is None
        self.size_title.set_visible(usable)
        self.size_rows.set_visible(usable)
        self.primary.set_sensitive(usable)
        self.again.set_visible(not usable)
        self.sources_title.set_visible(bool(view.sources))
        self.sources.set_visible(bool(view.sources))
        if len(self.rows) != len(view.sources):
            self.sources.remove_all()
            self.rows = []
            group = None
            for index, source in enumerate(view.sources):
                row = Adw.ActionRow(title=source.title, subtitle=source.detail, use_markup=False)
                row.add_prefix(Gtk.Image(icon_name=icon_name(source.icon)))
                if usable:
                    pick = Gtk.CheckButton(group=group, valign=Gtk.Align.CENTER, active=source.selected)
                    group = group or pick
                    pick.connect("toggled", lambda button, index=index: button.get_active() and self.flow.choose_source(index))
                    row.add_prefix(pick)
                    row.set_activatable_widget(pick)
                row.set_sensitive(source.usable or not usable)
                self.sources.append(row)
                self.rows.append(row)
        if usable:
            self.size_row.set_subtitle(view.range)
            self.changing = True
            self.adjustment.set_lower(view.minimum)
            self.adjustment.set_upper(view.maximum)
            self.changing = False

    def show_use(self, use: content.SpaceUse) -> None:
        self.bar.show_use(use)
        if use.gigabytes:
            self.changing = True
            self.adjustment.set_value(use.gigabytes)
            self.changing = False
            self.keeps.set_title(use.keeps_title)
            self.keeps.set_subtitle(use.keeps_detail)
            self.keeps_size.set_label(use.keeps)


class ReviewPage(Page):
    def __init__(self, flow: Flow) -> None:
        super().__init__(flow)
        self.title, self.detail = self.heading()
        self.section("What changes")
        self.rows = self.group()
        self.section("Before you continue")
        self.warning = NoticeBox()
        self.body.append(self.warning)
        self.agreed = Gtk.CheckButton(label="My important files are backed up")
        self.footer.prepend(self.agreed)
        self.primary = self.button("Prepare FinnOS", flow.prepare, "suggested-action")
        self.primary.set_sensitive(False)
        self.agreed.connect("toggled", lambda button: self.primary.set_sensitive(button.get_active()))

    def update(self, view: content.ReviewView) -> None:
        self.title.set_label(view.title)
        self.detail.set_label(view.detail)
        self.rows.remove_all()
        for row in view.rows:
            self.rows.append(make_row(row))
        self.warning.set(view.warning)

    def focus(self) -> None:
        self.agreed.grab_focus()


class ProgressPage(Page):
    def __init__(self, flow: Flow) -> None:
        super().__init__(flow)
        self.title, self.detail = self.heading()
        self.problem = NoticeBox()
        self.body.append(self.problem)
        self.bar = Gtk.ProgressBar(margin_top=12, margin_bottom=6)
        self.bar.update_property([Gtk.AccessibleProperty.LABEL], ["Progress of the current step"])
        self.body.append(self.bar)
        self.rows = self.group()
        self.cancel = self.button("Cancel", self.on_cancel)
        self.again = self.button("Start again", flow.check, "suggested-action")
        self.timer = 0
        self.connect("unrealize", lambda _: self.pulse(False))

    def on_cancel(self) -> None:
        self.cancel.set_sensitive(False)
        self.flow.cancel()

    def pulse(self, on: bool) -> None:
        if on and not self.timer:
            self.timer = GLib.timeout_add(80, lambda: self.bar.pulse() or True)
        elif not on and self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0

    def update(self, view: content.ProgressView) -> None:
        self.title.set_label(view.title)
        self.detail.set_label(view.detail)
        self.detail.set_visible(bool(view.detail))
        self.problem.set(view.problem)
        self.bar.set_visible(view.problem is None)
        self.rows.remove_all()
        for row in view.rows:
            self.rows.append(make_row(row))
        self.cancel.set_visible(view.can_cancel)
        self.again.set_visible(view.problem is not None)
        self.primary = self.again if view.problem else self.cancel
        if view.problem:
            self.pulse(False)

    def show_fraction(self, fraction: float | None) -> None:
        self.pulse(fraction is None)
        if fraction is not None:
            self.bar.set_fraction(fraction)


class StatusPage(Page):
    def __init__(self, flow: Flow) -> None:
        super().__init__(flow)
        self.icon = Gtk.Image(halign=Gtk.Align.START, margin_top=6, accessible_role=Gtk.AccessibleRole.PRESENTATION)
        self.body.append(self.icon)
        self.title, self.detail = self.heading()
        self.notice = NoticeBox()
        self.body.append(self.notice)
        self.busy = Gtk.ProgressBar(visible=False)
        self.busy.update_property([Gtk.AccessibleProperty.LABEL], ["Working"])
        self.body.append(self.busy)
        self.logs = self.group()
        self.log = ""
        row = Adw.ActionRow(title="Installation log", subtitle="Details of what FinnOS setup did", activatable=True)
        row.add_prefix(Gtk.Image(icon_name=icon_name("log")))
        row.add_suffix(Gtk.Image(icon_name="adw-external-link-symbolic"))
        row.connect("activated", self.open_log)
        self.logs.append(row)
        self.secondary = self.button("", flow.secondary)
        self.primary = self.button("", flow.primary, "suggested-action")
        self.timer = 0

    def open_log(self, _row: Adw.ActionRow) -> None:
        Gtk.FileLauncher.new(Gio.File.new_for_path(self.log)).launch(self.get_root(), None, None)

    def update(self, view: content.StatusView) -> None:
        name, style = STATES[view.icon]
        self.icon.set_from_icon_name(name)
        self.icon.set_css_classes(["status-icon", style])
        self.title.set_label(view.title)
        self.detail.set_label(view.detail)
        self.notice.set(view.notice)
        self.log = view.log
        self.logs.set_visible(bool(view.log))
        for button, text in ((self.primary, view.primary), (self.secondary, view.secondary)):
            button.set_label(text)
            button.set_visible(bool(text))
        self.footer.set_visible(bool(view.primary))

    def show_busy(self, busy: bool) -> None:
        self.primary.set_sensitive(not busy)
        self.secondary.set_sensitive(not busy)
        self.busy.set_visible(busy)
        if busy and not self.timer:
            self.timer = GLib.timeout_add(80, lambda: self.busy.pulse() or True)
        elif not busy and self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0


PAGES = {"check": CheckPage, "space": SpacePage, "review": ReviewPage, "progress": ProgressPage, "status": StatusPage}


class Window(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application, backend: Backend, system_name: str) -> None:
        super().__init__(application=app, title=APP_NAME, default_width=860, default_height=680)
        self.set_size_request(560, 480)
        self.flow = Flow(backend, self, system_name)
        self.stack = Gtk.Stack(vexpand=True, transition_duration=250)
        self.back_button = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text="Back", visible=False)
        self.back_button.connect("clicked", lambda _: self.flow.back())
        header = Adw.HeaderBar()
        header.pack_start(self.back_button)
        view = Adw.ToolbarView(content=self.stack)
        view.add_top_bar(header)
        self.set_content(view)
        self.page: Page | None = None
        self.name = ""
        keys = Gtk.ShortcutController(scope=Gtk.ShortcutScope.GLOBAL)
        keys.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string("<Alt>Left"), Gtk.CallbackAction.new(self.on_back)))
        self.add_controller(keys)
        self.connect("close-request", lambda _: not self.flow.may_close())

    def on_back(self, *_: Any) -> bool:
        if self.flow.can_go_back:
            self.flow.back()
        return True

    def show(self, page: str, view: Any, back: bool) -> None:
        if page == self.name:
            self.page.update(view)
            # The button may only be ready now, after a check or an operation has ended.
            if not self.get_focus() or not self.get_focus().is_sensitive():
                self.page.focus()
            return
        old, self.page, self.name = self.page, PAGES[page](self.flow), page
        self.page.update(view)
        self.back_button.set_visible(self.flow.can_go_back)
        self.stack.add_child(self.page)
        kind = Gtk.StackTransitionType.SLIDE_RIGHT if back else Gtk.StackTransitionType.SLIDE_LEFT
        self.stack.set_transition_type(kind if old else Gtk.StackTransitionType.NONE)
        self.stack.set_visible_child(self.page)
        if old:
            GLib.timeout_add(400, self.stack.remove, old)
        self.page.focus()

    def show_use(self, use: content.SpaceUse) -> None:
        self.page.show_use(use)

    def show_fraction(self, fraction: float | None) -> None:
        self.page.show_fraction(fraction)

    def show_busy(self, busy: bool) -> None:
        self.page.show_busy(busy)

    def ask(self, question: content.Question, accepted: Callable[[], None]) -> None:
        dialog = Adw.AlertDialog(heading=question.title, body=question.text)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("accept", question.action)
        look = Adw.ResponseAppearance.DESTRUCTIVE if question.destructive else Adw.ResponseAppearance.SUGGESTED
        dialog.set_response_appearance("accept", look)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", lambda _, answer: accepted() if answer == "accept" else None)
        dialog.present(self)

    def post(self, action: Callable[[], None]) -> None:
        GLib.idle_add(lambda: bool(action()) and False)


def run(backend: Backend, system_name: str, start: Callable[[Flow], None]) -> int:
    app = Adw.Application(application_id=APP_ID, flags=Gio.ApplicationFlags.NON_UNIQUE)

    def activate(_app: Adw.Application) -> None:
        display = Gdk.Display.get_default()
        Gtk.IconTheme.get_for_display(display).add_search_path(str(Path(__file__).parent / "assets"))
        style = Gtk.CssProvider()
        style.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(display, style, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        window = Window(app, backend, system_name)
        window.present()
        start(window.flow)

    app.connect("activate", activate)
    return app.run(sys.argv[:1])
