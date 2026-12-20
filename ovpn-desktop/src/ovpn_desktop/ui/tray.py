"""System tray indicator (optional: needs AyatanaAppIndicator3)."""
from __future__ import annotations

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from .. import APP_NAME  # noqa: E402
from .. import session as S  # noqa: E402
from ..i18n import _  # noqa: E402

try:
    gi.require_version("AyatanaAppIndicator3", "0.1")
    from gi.repository import AyatanaAppIndicator3 as AppIndicator
except (ValueError, ImportError):
    AppIndicator = None

ICONS = {
    S.CONNECTED: "ovpn-desktop-connected-symbolic",
    S.CONNECTING: "ovpn-desktop-connecting-symbolic",
    S.STARTING: "ovpn-desktop-connecting-symbolic",
    S.RECONNECTING: "ovpn-desktop-connecting-symbolic",
    S.DISCONNECTING: "ovpn-desktop-connecting-symbolic",
}


class Tray:
    def __init__(self, app, ctl, icon_path: str | None = None) -> None:
        self.app, self.ctl = app, ctl
        self.available = AppIndicator is not None
        if not self.available:
            return
        self.ind = AppIndicator.Indicator.new(
            "ovpn-desktop", "ovpn-desktop-disconnected-symbolic",
            AppIndicator.IndicatorCategory.APPLICATION_STATUS)
        if icon_path:
            self.ind.set_icon_theme_path(icon_path)
        self.ind.set_status(AppIndicator.IndicatorStatus.ACTIVE)
        self.menu = Gtk.Menu()
        self.ind.set_menu(self.menu)
        self.ind.set_title(APP_NAME)
        ctl.connect("session-changed", lambda *_a: self.rebuild())
        ctl.connect("profiles-changed", lambda *_a: self.rebuild())
        self.rebuild()

    def rebuild(self) -> None:
        if not self.available:
            return
        active = self.ctl.active_sessions()
        top = max(active, key=lambda s: s.status == S.CONNECTED, default=None)
        status = top.status if top else S.IDLE
        self.ind.set_icon_full(ICONS.get(status, "ovpn-desktop-disconnected-symbolic"), APP_NAME)

        menu = self.menu
        for child in menu.get_children():
            menu.remove(child)
        head = Gtk.MenuItem(label=(f"{top.profile.name}: " + {
            S.CONNECTED: _("Connected"), S.CONNECTING: _("Connecting…"), S.STARTING: _("Connecting…"),
            S.RECONNECTING: _("Reconnecting…"), S.DISCONNECTING: _("Disconnecting…"),
        }.get(status, "")) if top else _("Not connected"))
        head.set_sensitive(False)
        menu.append(head)
        menu.append(Gtk.SeparatorMenuItem())
        for p in self.ctl.profiles():
            st = self.ctl.status(p.id)
            on = st not in (S.IDLE, S.FAILED)
            item = Gtk.CheckMenuItem(label=p.name)
            item.set_active(on)
            item.connect("activate", self._toggle, p.id, on)
            menu.append(item)
        menu.append(Gtk.SeparatorMenuItem())
        show = Gtk.MenuItem(label=_("Open window"))
        show.connect("activate", lambda *_a: self.app.show_window())
        menu.append(show)
        quit_item = Gtk.MenuItem(label=_("Quit"))
        quit_item.connect("activate", lambda *_a: self.app.quit_app())
        menu.append(quit_item)
        menu.show_all()

    def _toggle(self, _item, pid, was_on) -> None:
        if was_on:
            self.ctl.disconnect_profile(pid)
        else:
            self.ctl.connect_profile(pid)
