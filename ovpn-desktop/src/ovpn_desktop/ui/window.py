"""Main application window."""
from __future__ import annotations

import time
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

from .. import APP_NAME, __version__  # noqa: E402
from .. import session as S  # noqa: E402
from ..controller import Controller  # noqa: E402
from ..i18n import _  # noqa: E402
from ..profile import Profile, set_autostart  # noqa: E402
from ..util import fmt_bytes, fmt_duration, fmt_rate  # noqa: E402
from . import dialogs  # noqa: E402
from .graph import TrafficGraph  # noqa: E402

CSS = """
.sidebar-pane { background: alpha(@theme_fg_color, 0.035); border-right: 1px solid alpha(@theme_fg_color, 0.10); }
.sidebar-pane list, .sidebar-pane viewport { background: transparent; }
.profile-row { padding: 10px 12px; }
.profile-name { font-weight: 600; }
.profile-sub { font-size: 90%; opacity: 0.65; }
.dot { min-width: 10px; min-height: 10px; border-radius: 5px; background: #8b95a3; }
.dot.big { min-width: 16px; min-height: 16px; border-radius: 8px; }
.dot-connected { background: #1f9d7a; box-shadow: 0 0 0 4px alpha(#1f9d7a, 0.20); }
.dot-connecting, .dot-starting, .dot-reconnecting, .dot-disconnecting { background: #d9951a; }
.dot-failed { background: #d64545; }
.hero { padding: 22px 26px; border-radius: 14px; background: alpha(@theme_fg_color, 0.045);
        border: 1px solid alpha(@theme_fg_color, 0.09); }
.hero-connected { background: alpha(#1f9d7a, 0.12); border-color: alpha(#1f9d7a, 0.35); }
.hero-failed { background: alpha(#d64545, 0.10); border-color: alpha(#d64545, 0.35); }
.hero-title { font-size: 190%; font-weight: 700; }
.hero-sub { opacity: 0.70; }
.tile { padding: 12px 16px; border-radius: 12px; background: alpha(@theme_fg_color, 0.04);
        border: 1px solid alpha(@theme_fg_color, 0.08); }
.tile-caption { font-size: 85%; opacity: 0.60; }
.tile-value { font-size: 135%; font-weight: 600; font-feature-settings: "tnum"; }
.card { padding: 12px 14px 8px 14px; border-radius: 12px; background: alpha(@theme_fg_color, 0.04);
        border: 1px solid alpha(@theme_fg_color, 0.08); }
.log-view { font-family: monospace; font-size: 90%; }
.empty-title { font-size: 150%; font-weight: 700; }
.detail-key { opacity: 0.6; }
button.connect-btn { padding: 8px 26px; font-weight: 600; }
"""

STATUS_TEXT = {
    S.IDLE: lambda: _("Disconnected"),
    S.STARTING: lambda: _("Waiting for authorisation…"),
    S.CONNECTING: lambda: _("Connecting…"),
    S.CONNECTED: lambda: _("Connected"),
    S.RECONNECTING: lambda: _("Connection lost, reconnecting…"),
    S.DISCONNECTING: lambda: _("Disconnecting…"),
    S.FAILED: lambda: _("Connection failed"),
}

PHASE = {
    "RESOLVE": lambda: _("Resolving server name"),
    "TCP_CONNECT": lambda: _("Opening connection"),
    "WAIT": lambda: _("Contacting server"),
    "AUTH": lambda: _("Authenticating"),
    "GET_CONFIG": lambda: _("Receiving settings"),
    "ASSIGN_IP": lambda: _("Setting up the tunnel"),
    "ADD_ROUTES": lambda: _("Adding routes"),
    "AUTH_PENDING": lambda: _("Waiting for sign-in"),
    "CONNECTING": lambda: _("Starting"),
}


def _dot(extra="") -> Gtk.Box:
    b = Gtk.Box(valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
    b.get_style_context().add_class("dot")
    if extra:
        b.get_style_context().add_class(extra)
    return b


def _set_dot(dot: Gtk.Widget, status: str) -> None:
    ctx = dot.get_style_context()
    for st in (S.IDLE, S.STARTING, S.CONNECTING, S.CONNECTED, S.RECONNECTING, S.DISCONNECTING, S.FAILED):
        ctx.remove_class(f"dot-{st}")
    ctx.add_class(f"dot-{status}")


class ProfileRow(Gtk.ListBoxRow):
    def __init__(self, prof: Profile) -> None:
        super().__init__()
        self.pid = prof.id
        box = Gtk.Box(spacing=12)
        box.get_style_context().add_class("profile-row")
        self.dot = _dot()
        box.pack_start(self.dot, False, False, 0)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        self.name = Gtk.Label(label=prof.name, xalign=0, ellipsize=3)
        self.name.get_style_context().add_class("profile-name")
        self.sub = Gtk.Label(label=prof.summary, xalign=0, ellipsize=3)
        self.sub.get_style_context().add_class("profile-sub")
        text.add(self.name)
        text.add(self.sub)
        box.pack_start(text, True, True, 0)
        self.switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        box.pack_end(self.switch, False, False, 0)
        self.add(box)
        self.show_all()

    def update(self, prof: Profile, status: str) -> None:
        self.name.set_text(prof.name)
        self.sub.set_text(prof.summary)
        _set_dot(self.dot, status)


class MainWindow(Gtk.ApplicationWindow):
    def __init__(self, app, ctl: Controller) -> None:
        super().__init__(application=app, title=APP_NAME)
        self.ctl = ctl
        ctl.window = self
        self.set_default_size(980, 640)
        self.set_icon_name("ovpn-desktop")
        self.rows: dict[str, ProfileRow] = {}
        self.selected: str | None = None
        self._updating = False
        self._log_pid: str | None = None

        provider = Gtk.CssProvider()
        provider.load_from_data(CSS.encode())
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        self._build_header()
        self._build_body()
        self._enable_drop()

        ctl.connect("profiles-changed", lambda *_a: self.reload_profiles())
        ctl.connect("session-changed", lambda _c, pid: self._on_session_changed(pid))
        ctl.connect("session-stats", self._on_stats)
        ctl.connect("session-log", self._on_log)
        self.connect("delete-event", self._on_delete)
        GLib.timeout_add_seconds(1, self._tick)

        self.reload_profiles()
        last = ctl.settings["last_profile"]
        if last in self.rows:
            self.select(last)
        elif self.rows:
            self.select(next(iter(self.rows)))

    # ------------------------------------------------------------------
    # construction
    # ------------------------------------------------------------------
    def _build_header(self) -> None:
        hb = Gtk.HeaderBar(show_close_button=True, title=APP_NAME)
        add = Gtk.Button.new_from_icon_name("list-add-symbolic", Gtk.IconSize.BUTTON)
        add.set_tooltip_text(_("Add profile (.ovpn)"))
        add.connect("clicked", lambda *_a: self.on_add())
        hb.pack_start(add)

        menu = Gtk.Menu()
        for label, cb in ((_("Preferences"), self.on_prefs), (_("About"), self.on_about)):
            item = Gtk.MenuItem(label=label)
            item.connect("activate", lambda _i, f=cb: f())
            menu.append(item)
        menu.append(Gtk.SeparatorMenuItem())
        quit_item = Gtk.MenuItem(label=_("Quit"))
        quit_item.connect("activate", lambda *_a: self.get_application().quit_app())
        menu.append(quit_item)
        menu.show_all()
        mb = Gtk.MenuButton(popup=menu)
        mb.add(Gtk.Image.new_from_icon_name("open-menu-symbolic", Gtk.IconSize.BUTTON))
        hb.pack_end(mb)
        self.set_titlebar(hb)

    def _build_body(self) -> None:
        root = Gtk.Box()
        self.add(root)

        # sidebar
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        side.set_size_request(290, -1)
        side.get_style_context().add_class("sidebar-pane")
        self.listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.listbox.connect("row-selected", self._on_row_selected)
        self.listbox.connect("button-press-event", self._on_list_click)
        sw = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        sw.add(self.listbox)
        side.pack_start(sw, True, True, 0)
        root.pack_start(side, False, False, 0)

        # main stack
        self.stack = Gtk.Stack(hexpand=True, transition_type=Gtk.StackTransitionType.CROSSFADE)
        root.pack_start(self.stack, True, True, 0)
        self.stack.add_named(self._build_empty(), "empty")
        self.stack.add_named(self._build_profile_page(), "profile")

    def _build_empty(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, valign=Gtk.Align.CENTER,
                      halign=Gtk.Align.CENTER)
        img = Gtk.Image.new_from_icon_name("ovpn-desktop", Gtk.IconSize.DIALOG)
        img.set_pixel_size(96)
        box.add(img)
        t = Gtk.Label(label=_("No VPN profiles yet"))
        t.get_style_context().add_class("empty-title")
        box.add(t)
        box.add(Gtk.Label(label=_("Import the .ovpn file from your VPN provider or administrator.\n"
                                  "You can also drop the file onto this window."),
                          justify=Gtk.Justification.CENTER))
        btn = Gtk.Button(label=_("Import profile…"), halign=Gtk.Align.CENTER, margin_top=8)
        btn.get_style_context().add_class("suggested-action")
        btn.connect("clicked", lambda *_a: self.on_add())
        box.add(btn)
        return box

    def _build_profile_page(self) -> Gtk.Widget:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        for side in ("start", "end", "top", "bottom"):
            getattr(page, f"set_margin_{side}")(22)

        # hero
        self.hero = Gtk.Box(spacing=16)
        self.hero.get_style_context().add_class("hero")
        self.hero_dot = _dot("big")
        self.hero.pack_start(self.hero_dot, False, False, 0)
        txt = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.hero_title = Gtk.Label(xalign=0)
        self.hero_title.get_style_context().add_class("hero-title")
        self.hero_sub = Gtk.Label(xalign=0, ellipsize=3)
        self.hero_sub.get_style_context().add_class("hero-sub")
        txt.add(self.hero_title)
        txt.add(self.hero_sub)
        self.hero.pack_start(txt, True, True, 0)
        self.main_btn = Gtk.Button(valign=Gtk.Align.CENTER)
        self.main_btn.get_style_context().add_class("connect-btn")
        self.main_btn.connect("clicked", self._on_main_button)
        self.hero.pack_end(self.main_btn, False, False, 0)
        page.pack_start(self.hero, False, False, 0)

        # switcher + stack
        self.sub_stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, vexpand=True)
        switcher = Gtk.StackSwitcher(stack=self.sub_stack, halign=Gtk.Align.START)
        page.pack_start(switcher, False, False, 0)
        page.pack_start(self.sub_stack, True, True, 0)
        self.sub_stack.add_titled(self._build_activity(), "activity", _("Activity"))
        self.sub_stack.add_titled(self._build_log(), "log", _("Log"))
        self.sub_stack.add_titled(self._build_details(), "details", _("Profile"))
        return page

    def _tile(self, caption: str):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        box.get_style_context().add_class("tile")
        cap = Gtk.Label(label=caption, xalign=0)
        cap.get_style_context().add_class("tile-caption")
        val = Gtk.Label(label="—", xalign=0, ellipsize=3)
        val.get_style_context().add_class("tile-value")
        box.add(cap)
        box.add(val)
        return box, val

    def _build_activity(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        row = Gtk.Box(spacing=12, homogeneous=True)
        t1, self.v_duration = self._tile(_("Connected for"))
        t2, self.v_down = self._tile(_("Downloaded"))
        t3, self.v_up = self._tile(_("Uploaded"))
        t4, self.v_ip = self._tile(_("Your VPN address"))
        for t in (t1, t2, t3, t4):
            row.add(t)
        box.pack_start(row, False, False, 0)
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        card.get_style_context().add_class("card")
        self.graph = TrafficGraph()
        card.pack_start(self.graph, True, True, 0)
        box.pack_start(card, True, True, 0)
        return box

    def _build_log(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.log_buf = Gtk.TextBuffer()
        self.tag_warn = self.log_buf.create_tag("warn", foreground="#d9951a")
        self.tag_err = self.log_buf.create_tag("err", foreground="#d64545")
        view = Gtk.TextView(buffer=self.log_buf, editable=False, cursor_visible=False,
                            wrap_mode=Gtk.WrapMode.WORD_CHAR, left_margin=8, right_margin=8,
                            top_margin=6, bottom_margin=6)
        view.get_style_context().add_class("log-view")
        self.log_view = view
        sw = Gtk.ScrolledWindow(vexpand=True, shadow_type=Gtk.ShadowType.IN)
        sw.add(view)
        self.log_sw = sw
        box.pack_start(sw, True, True, 0)
        bar = Gtk.Box(spacing=8)
        for label, cb in ((_("Copy"), self._log_copy), (_("Save…"), self._log_save)):
            b = Gtk.Button(label=label)
            b.connect("clicked", lambda _b, f=cb: f())
            bar.add(b)
        box.pack_start(bar, False, False, 0)
        return box

    def _build_details(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self.details_grid = Gtk.Grid(row_spacing=8, column_spacing=18)
        box.pack_start(self.details_grid, False, False, 0)
        bar = Gtk.Box(spacing=8)
        self.btn_rename = Gtk.Button(label=_("Rename…"))
        self.btn_edit = Gtk.Button(label=_("Edit configuration…"))
        self.btn_forget = Gtk.Button(label=_("Forget saved password"))
        self.btn_delete = Gtk.Button(label=_("Delete profile"))
        self.btn_delete.get_style_context().add_class("destructive-action")
        self.btn_rename.connect("clicked", lambda *_a: self.on_rename())
        self.btn_edit.connect("clicked", lambda *_a: self.on_edit())
        self.btn_forget.connect("clicked", lambda *_a: self.on_forget())
        self.btn_delete.connect("clicked", lambda *_a: self.on_delete())
        for b in (self.btn_rename, self.btn_edit, self.btn_forget):
            bar.add(b)
        bar.pack_end(self.btn_delete, False, False, 0)
        box.pack_end(bar, False, False, 0)
        return box

    def _enable_drop(self) -> None:
        self.drag_dest_set(Gtk.DestDefaults.ALL, [Gtk.TargetEntry.new("text/uri-list", 0, 0)],
                           Gdk.DragAction.COPY)
        self.connect("drag-data-received", self._on_drop)

    # ------------------------------------------------------------------
    # profile list
    # ------------------------------------------------------------------
    def reload_profiles(self) -> None:
        profiles = self.ctl.profiles()
        keep = self.selected
        for row in list(self.listbox.get_children()):
            self.listbox.remove(row)
        self.rows.clear()
        for p in profiles:
            row = ProfileRow(p)
            row.switch.connect("notify::active", self._on_row_switch, p.id)
            self.listbox.add(row)
            self.rows[p.id] = row
            row.update(p, self.ctl.status(p.id))
            self._sync_switch(row, self.ctl.status(p.id))
        self.listbox.show_all()
        if keep in self.rows:
            self.select(keep)
        elif self.rows:
            self.select(next(iter(self.rows)))
        else:
            self.selected = None
            self.stack.set_visible_child_name("empty")

    def select(self, pid: str) -> None:
        row = self.rows.get(pid)
        if row:
            self.listbox.select_row(row)

    def _on_row_selected(self, _lb, row) -> None:
        if row is None:
            return
        self.selected = row.pid
        self.stack.set_visible_child_name("profile")
        self._reload_log()
        self.graph.reset()
        sess = self.ctl.session(row.pid)
        if sess and sess.rx:
            self.graph.add_sample(sess.rx, sess.tx)
        self.refresh()

    def _on_row_switch(self, switch, _p, pid) -> None:
        if self._updating:
            return
        if switch.get_active():
            self.ctl.connect_profile(pid)
        else:
            self.ctl.disconnect_profile(pid)

    def _sync_switch(self, row: ProfileRow, status: str) -> None:
        self._updating = True
        row.switch.set_active(status in (S.STARTING, S.CONNECTING, S.CONNECTED, S.RECONNECTING))
        self._updating = False

    def _on_list_click(self, _lb, ev) -> bool:
        if ev.button != 3:
            return False
        row = self.listbox.get_row_at_y(int(ev.y))
        if row is None:
            return False
        self.listbox.select_row(row)
        menu = Gtk.Menu()
        for label, cb in ((_("Rename…"), self.on_rename), (_("Edit configuration…"), self.on_edit),
                          (_("Forget saved password"), self.on_forget), (_("Delete profile"), self.on_delete)):
            it = Gtk.MenuItem(label=label)
            it.connect("activate", lambda _i, f=cb: f())
            menu.append(it)
        menu.show_all()
        menu.popup_at_pointer(ev)
        return True

    # ------------------------------------------------------------------
    # state -> widgets
    # ------------------------------------------------------------------
    def _current(self) -> Profile | None:
        return self.ctl.store.get(self.selected) if self.selected else None

    def _on_session_changed(self, pid: str) -> None:
        prof = self.ctl.store.get(pid)
        row = self.rows.get(pid)
        if prof and row:
            st = self.ctl.status(pid)
            row.update(prof, st)
            self._sync_switch(row, st)
        if pid == self.selected:
            sess = self.ctl.session(pid)
            if sess and sess.status in (S.STARTING, S.CONNECTING):
                self.graph.reset()
            self.refresh()

    def refresh(self) -> None:
        prof = self._current()
        if prof is None:
            return
        sess = self.ctl.session(prof.id)
        status = sess.status if sess else S.IDLE
        detail = sess.detail if sess else ""

        _set_dot(self.hero_dot, status)
        ctx = self.hero.get_style_context()
        ctx.remove_class("hero-connected")
        ctx.remove_class("hero-failed")
        if status == S.CONNECTED:
            ctx.add_class("hero-connected")
        elif status == S.FAILED:
            ctx.add_class("hero-failed")
        self.hero_title.set_text(STATUS_TEXT[status]())

        sub = prof.name
        if status == S.CONNECTING and detail:
            phase = PHASE.get(detail.split()[0], lambda: "")()
            sub = f"{prof.name} · {phase}" if phase else prof.name
        elif status == S.FAILED and detail:
            sub = detail
        elif status == S.CONNECTED and sess:
            sub = f"{prof.name} · {sess.remote_ip}"
        elif status == S.IDLE:
            sub = prof.summary or prof.name
        self.hero_sub.set_text(sub)

        bc = self.main_btn.get_style_context()
        for c in ("suggested-action", "destructive-action"):
            bc.remove_class(c)
        if status in (S.IDLE, S.FAILED):
            self.main_btn.set_label(_("Connect"))
            bc.add_class("suggested-action")
        else:
            self.main_btn.set_label(_("Disconnect") if status != S.DISCONNECTING else _("Disconnecting…"))
            bc.add_class("destructive-action")
        self.main_btn.set_sensitive(status != S.DISCONNECTING)

        self.v_ip.set_text(sess.local_ip if sess and sess.local_ip and status == S.CONNECTED else "—")
        if status not in (S.CONNECTED, S.RECONNECTING):
            self.v_duration.set_text("—")
        self._update_traffic(sess)
        self._fill_details(prof, status)

    def _update_traffic(self, sess) -> None:
        if sess and sess.active:
            self.v_down.set_text(fmt_bytes(sess.rx))
            self.v_up.set_text(fmt_bytes(sess.tx))
        elif sess and (sess.rx or sess.tx):
            self.v_down.set_text(fmt_bytes(sess.rx))
            self.v_up.set_text(fmt_bytes(sess.tx))
        else:
            self.v_down.set_text("—")
            self.v_up.set_text("—")

    def _tick(self) -> bool:
        sess = self.ctl.session(self.selected) if self.selected else None
        if sess and sess.connected_since:
            self.v_duration.set_text(fmt_duration(time.time() - sess.connected_since))
        return True

    def _on_stats(self, _c, pid, rx, tx) -> None:
        if pid != self.selected:
            return
        self.graph.add_sample(rx, tx)
        self._update_traffic(self.ctl.session(pid))

    # ------------------------------------------------------------------
    # log
    # ------------------------------------------------------------------
    def _reload_log(self) -> None:
        self.log_buf.set_text("")
        self._log_pid = self.selected
        sess = self.ctl.session(self.selected) if self.selected else None
        for line in (sess.log_lines if sess else []):
            self._append_log(line)

    def _append_log(self, line: str) -> None:
        sw_adj = self.log_sw.get_vadjustment()
        at_bottom = sw_adj.get_value() >= sw_adj.get_upper() - sw_adj.get_page_size() - 20
        low = line.lower()
        tag = self.tag_err if ("error" in low or "fatal" in low or "failed" in low) else \
            self.tag_warn if "warning" in low else None
        end = self.log_buf.get_end_iter()
        if tag:
            self.log_buf.insert_with_tags(end, line + "\n", tag)
        else:
            self.log_buf.insert(end, line + "\n")
        if self.log_buf.get_line_count() > 3000:
            start = self.log_buf.get_start_iter()
            cut = self.log_buf.get_iter_at_line(500)
            self.log_buf.delete(start, cut)
        if at_bottom:
            GLib.idle_add(lambda: sw_adj.set_value(sw_adj.get_upper() - sw_adj.get_page_size()) or False)

    def _on_log(self, _c, pid, line) -> None:
        if pid == self.selected and pid == self._log_pid:
            self._append_log(line)

    def _log_text(self) -> str:
        return self.log_buf.get_text(self.log_buf.get_start_iter(), self.log_buf.get_end_iter(), False)

    def _log_copy(self) -> None:
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(self._log_text(), -1)

    def _log_save(self) -> None:
        dlg = Gtk.FileChooserNative.new(_("Save log"), self, Gtk.FileChooserAction.SAVE, _("Save"), _("Cancel"))
        dlg.set_current_name("vpn.log")
        dlg.set_do_overwrite_confirmation(True)
        if dlg.run() == Gtk.ResponseType.ACCEPT:
            Path(dlg.get_filename()).write_text(self._log_text())

    # ------------------------------------------------------------------
    # details
    # ------------------------------------------------------------------
    def _fill_details(self, prof: Profile, status: str) -> None:
        for c in self.details_grid.get_children():
            self.details_grid.remove(c)
        r = prof.scan()
        rows = [(_("Name"), prof.name)]
        for i, rem in enumerate(r.remotes[:4]):
            rows.append((_("Server") if i == 0 else "", f"{rem.host}:{rem.port}  ({rem.proto.upper()})"))
        if len(r.remotes) > 4:
            rows.append(("", _("… and %d more") % (len(r.remotes) - 4)))
        rows.append((_("Device"), r.dev))
        if r.needs_user_pass:
            rows.append((_("Sign-in"), _("Username and password")))
        if r.dangerous:
            rows.append((_("Runs commands"), _("Yes, approved") if not prof.needs_consent else _("Yes, not approved yet")))
        rows.append((_("Stored in"), str(prof.path)))
        for i, (k, v) in enumerate(rows):
            kl = Gtk.Label(label=k, xalign=0, yalign=0)
            kl.get_style_context().add_class("detail-key")
            vl = Gtk.Label(label=v, xalign=0, selectable=True, wrap=True)
            self.details_grid.attach(kl, 0, i, 1, 1)
            self.details_grid.attach(vl, 1, i, 1, 1)
        self.details_grid.show_all()
        busy = status not in (S.IDLE, S.FAILED)
        for b in (self.btn_rename, self.btn_edit, self.btn_delete):
            b.set_sensitive(not busy or b is self.btn_rename)

    # ------------------------------------------------------------------
    # actions
    # ------------------------------------------------------------------
    def _on_main_button(self, *_a) -> None:
        if not self.selected:
            return
        if self.ctl.status(self.selected) in (S.IDLE, S.FAILED):
            self.ctl.connect_profile(self.selected)
        else:
            self.ctl.disconnect_profile(self.selected)

    def on_add(self) -> None:
        dlg = Gtk.FileChooserNative.new(_("Choose an OpenVPN profile"), self, Gtk.FileChooserAction.OPEN,
                                        _("Import"), _("Cancel"))
        flt = Gtk.FileFilter()
        flt.set_name(_("OpenVPN profiles"))
        for pat in ("*.ovpn", "*.conf"):
            flt.add_pattern(pat)
        dlg.add_filter(flt)
        allf = Gtk.FileFilter()
        allf.set_name(_("All files"))
        allf.add_pattern("*")
        dlg.add_filter(allf)
        if dlg.run() == Gtk.ResponseType.ACCEPT:
            self._import(dlg.get_filename())

    def _import(self, path: str) -> None:
        prof = self.ctl.import_file(path)
        if prof:
            self.select(prof.id)

    def _on_drop(self, _w, _ctx, _x, _y, data, _info, _time) -> None:
        for uri in data.get_uris():
            path = Gio.File.new_for_uri(uri).get_path()
            if path:
                self._import(path)

    def on_rename(self) -> None:
        prof = self._current()
        if not prof:
            return
        name = dialogs.ask_text(self, _("Rename profile"), _("New name"))
        if name and name.strip():
            self.ctl.rename(prof, name)

    def on_edit(self) -> None:
        prof = self._current()
        if prof and self.ctl.status(prof.id) in (S.IDLE, S.FAILED):
            self.ctl.edit_config(prof)

    def on_forget(self) -> None:
        prof = self._current()
        if prof:
            self.ctl.forget_credentials(prof)

    def on_delete(self) -> None:
        prof = self._current()
        if prof:
            self.ctl.delete(prof)

    def on_prefs(self) -> None:
        dialogs.settings_dialog(self, self.ctl.settings, self.ctl.profiles(), set_autostart)

    def on_about(self) -> None:
        dialogs.about_dialog(self, __version__)

    def _on_delete(self, *_a) -> bool:
        app = self.get_application()
        # Closing the window must never silently drop a live VPN: keep running in the
        # background (relaunching the app brings the window back) unless nothing is active.
        if app.tray_available and self.ctl.settings["close_to_tray"] or self.ctl.active_sessions():
            self.hide()
            return True
        app.quit_app()
        return True
