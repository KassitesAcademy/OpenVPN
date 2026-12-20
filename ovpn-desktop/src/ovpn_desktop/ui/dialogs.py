"""All modal dialogs of the application."""
from __future__ import annotations

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk, Pango  # noqa: E402

from .. import protocol as pr  # noqa: E402
from .. import secrets_store  # noqa: E402
from ..configscan import Finding  # noqa: E402
from ..i18n import _  # noqa: E402

R = Gtk.ResponseType


def _dialog(parent, title, *buttons, default=None) -> Gtk.Dialog:
    d = Gtk.Dialog(title=title, transient_for=parent, modal=True, use_header_bar=True)
    d.set_resizable(False)
    for label, resp in buttons:
        b = d.add_button(label, resp)
        if resp == default:
            b.get_style_context().add_class("suggested-action")
            d.set_default_response(resp)
    box = d.get_content_area()
    box.set_spacing(10)
    for side in ("start", "end", "top", "bottom"):
        getattr(box, f"set_margin_{side}")(18)
    return d


def _label(text, *, dim=False, wrap=True, markup=False, selectable=False) -> Gtk.Label:
    lab = Gtk.Label(xalign=0)
    if markup:
        lab.set_markup(text)
    else:
        lab.set_text(text)
    lab.set_line_wrap(wrap)
    lab.set_max_width_chars(56)
    lab.set_selectable(selectable)
    if dim:
        lab.get_style_context().add_class("dim-label")
    return lab


def _password_entry() -> Gtk.Entry:
    e = Gtk.Entry(visibility=False, activates_default=True, width_chars=32)
    e.set_input_purpose(Gtk.InputPurpose.PASSWORD)
    e.set_icon_from_icon_name(Gtk.EntryIconPosition.SECONDARY, "view-reveal-symbolic")
    e.set_icon_tooltip_text(Gtk.EntryIconPosition.SECONDARY, _("Show or hide"))
    e.connect("icon-press", lambda ent, *_a: ent.set_visibility(not ent.get_visibility()))
    return e


# --------------------------------------------------------------------------
def ask_credentials(parent, profile_name, prompt: pr.PasswordPrompt, failed: bool,
                    saved: tuple[str, str] | None, can_remember: bool):
    """Return (username, password, challenge_response, remember) or None."""
    kind = prompt.kind
    if kind == "Private Key":
        heading = _("Private key password")
    elif kind == "Auth":
        heading = _("Sign in to the VPN")
    else:
        heading = _("%s credentials") % kind

    d = _dialog(parent, heading, (_("Cancel"), R.CANCEL), (_("Connect"), R.OK), default=R.OK)
    box = d.get_content_area()
    box.add(_label(f"<b>{GLib.markup_escape_text(profile_name)}</b>", markup=True))
    if failed:
        err = _label(_("The server rejected the credentials. Please try again."))
        err.get_style_context().add_class("error")
        box.add(err)

    grid = Gtk.Grid(row_spacing=8, column_spacing=12)
    box.add(grid)
    row = 0
    user = pw = chal = None
    if prompt.need_username:
        user = Gtk.Entry(activates_default=True, width_chars=32)
        user.set_text(prompt.preset_username or (saved[0] if saved else ""))
        grid.attach(_label(_("Username"), wrap=False), 0, row, 1, 1)
        grid.attach(user, 1, row, 1, 1)
        row += 1
    if prompt.need_password:
        pw = _password_entry()
        if saved and not failed:
            pw.set_text(saved[1])
        grid.attach(_label(_("Password"), wrap=False), 0, row, 1, 1)
        grid.attach(pw, 1, row, 1, 1)
        row += 1
    if prompt.challenge_text:
        chal = Gtk.Entry(activates_default=True, width_chars=32)
        chal.set_visibility(prompt.challenge_echo)
        grid.attach(_label(prompt.challenge_text), 0, row, 1, 1)
        grid.attach(chal, 1, row, 1, 1)
        row += 1

    remember = Gtk.CheckButton(label=_("Remember in the system keyring"))
    if can_remember:
        remember.set_active(saved is not None)
        if prompt.challenge_text:
            remember.set_active(False)
            remember.set_sensitive(False)
            remember.set_tooltip_text(_("One-time codes cannot be remembered"))
        box.add(remember)
    d.show_all()
    (user or pw or chal).grab_focus()
    resp = d.run()
    out = None
    if resp == R.OK:
        out = ((user.get_text() if user else ""), (pw.get_text() if pw else ""),
               (chal.get_text() if chal else ""), remember.get_active() and can_remember)
    d.destroy()
    return out


def ask_text(parent, title, message, *, secret=False, echo=True):
    """Single-line prompt used for challenges and NEED-STR."""
    d = _dialog(parent, title, (_("Cancel"), R.CANCEL), (_("OK"), R.OK), default=R.OK)
    box = d.get_content_area()
    box.add(_label(message))
    entry = _password_entry() if secret else Gtk.Entry(activates_default=True, width_chars=32)
    if not secret:
        entry.set_visibility(echo)
    box.add(entry)
    d.show_all()
    resp = d.run()
    text = entry.get_text()
    d.destroy()
    return text if resp == R.OK else None


def ask_yes_no(parent, title, message, yes=None, no=None, destructive=False) -> bool:
    d = Gtk.MessageDialog(transient_for=parent, modal=True, message_type=Gtk.MessageType.QUESTION,
                          text=title, secondary_text=message)
    d.add_button(no or _("Cancel"), R.CANCEL)
    b = d.add_button(yes or _("OK"), R.OK)
    b.get_style_context().add_class("destructive-action" if destructive else "suggested-action")
    resp = d.run()
    d.destroy()
    return resp == R.OK


def show_error(parent, title, message) -> None:
    d = Gtk.MessageDialog(transient_for=parent, modal=True, message_type=Gtk.MessageType.ERROR,
                          buttons=Gtk.ButtonsType.CLOSE, text=title, secondary_text=message)
    d.run()
    d.destroy()


# --------------------------------------------------------------------------
_REASONS = {
    "runs-command": lambda: _("runs a program as administrator"),
    "loads-library": lambda: _("loads native code as administrator"),
    "script-security": lambda: _("allows scripts to run"),
    "management-interface": lambda: _("conflicts with the management channel used by this app"),
    "process-control": lambda: _("changes how the process runs"),
    "log-file": lambda: _("writes its own log file"),
    "writes-files": lambda: _("writes files as administrator"),
    "filesystem": lambda: _("changes the working directory"),
    "include": lambda: _("includes another file"),
}


def _findings_view(findings: list[Finding]) -> Gtk.Widget:
    store = Gtk.ListStore(str, str)
    for f in findings:
        reason = _REASONS.get(f.code, lambda: f.code)()
        store.append([f"{f.text}", reason])
    tv = Gtk.TreeView(model=store, headers_visible=False)
    for i, mono in ((0, True), (1, False)):
        r = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END)
        if mono:
            r.set_property("family", "monospace")
            r.set_property("width-chars", 34)
        else:
            r.set_property("foreground", "#8b95a3")
        tv.append_column(Gtk.TreeViewColumn("", r, text=i))
    sw = Gtk.ScrolledWindow(min_content_height=60, max_content_height=160, propagate_natural_height=True)
    sw.set_shadow_type(Gtk.ShadowType.IN)
    sw.add(tv)
    return sw


def review_import(parent, plan, name: str):
    """Show what the import will do.  Returns (name, consent) or None."""
    r = plan.result
    d = _dialog(parent, _("Import profile"), (_("Cancel"), R.CANCEL), (_("Import"), R.OK), default=R.OK)
    box = d.get_content_area()
    d.set_resizable(True)
    box.set_size_request(480, -1)
    grid = Gtk.Grid(row_spacing=8, column_spacing=12)
    name_entry = Gtk.Entry(text=name, activates_default=True, hexpand=True)
    grid.attach(_label(_("Name"), wrap=False), 0, 0, 1, 1)
    grid.attach(name_entry, 1, 0, 1, 1)
    if r.remotes:
        rem = r.remotes[0]
        grid.attach(_label(_("Server"), wrap=False), 0, 1, 1, 1)
        grid.attach(_label(f"{rem.host}:{rem.port} ({rem.proto.upper()})", selectable=True), 1, 1, 1, 1)
    box.add(grid)

    if plan.missing:
        box.add(_label(_("Files referenced by the profile were not found next to it and "
                         "were not imported:") + "\n" + "\n".join(f"  • {m}" for m in plan.missing),
                       dim=False))
    if plan.too_big:
        box.add(_label(_("Some referenced files are too large and were skipped.")))
    if plan.disabled:
        box.add(_label(_("These options were switched off because this app manages them itself:"), dim=True))
        box.add(_findings_view(plan.disabled))

    consent = None
    if r.dangerous:
        warn = _label("<b>" + _("This profile runs commands with administrator rights") + "</b>\n" +
                      _("Only continue if you got it from someone you trust, such as your employer "
                        "or VPN provider. A malicious profile can take over this computer."), markup=True)
        warn.get_style_context().add_class("error")
        box.add(warn)
        box.add(_findings_view(r.dangerous))
        consent = Gtk.CheckButton(label=_("I trust this profile and allow it to run these commands"))
        box.add(consent)
        ok = d.get_widget_for_response(R.OK)
        ok.set_sensitive(False)
        consent.connect("toggled", lambda c: ok.set_sensitive(c.get_active()))
    d.show_all()
    name_entry.grab_focus()
    resp = d.run()
    result = (name_entry.get_text().strip() or name, bool(consent and consent.get_active())) \
        if resp == R.OK else None
    d.destroy()
    return result


def ask_consent(parent, profile_name, findings: list[Finding]) -> bool:
    d = _dialog(parent, _("Approve commands?"), (_("Cancel"), R.CANCEL), (_("Allow and connect"), R.OK))
    d.set_resizable(True)
    box = d.get_content_area()
    box.set_size_request(460, -1)
    box.add(_label("<b>" + GLib.markup_escape_text(profile_name) + "</b>", markup=True))
    box.add(_label(_("This profile has changed or has not been approved yet. It wants to run the "
                     "following with administrator rights:")))
    box.add(_findings_view(findings))
    d.show_all()
    ok = d.run() == R.OK
    d.destroy()
    return ok


# --------------------------------------------------------------------------
def edit_config(parent, profile_name: str, text: str, validate):
    """Plain text editor.  *validate(text)* raises on a bad configuration."""
    d = Gtk.Dialog(title=_("Edit configuration"), transient_for=parent, modal=True, use_header_bar=True)
    d.add_button(_("Cancel"), R.CANCEL)
    save = d.add_button(_("Save"), R.OK)
    save.get_style_context().add_class("suggested-action")
    d.set_default_size(680, 520)
    box = d.get_content_area()
    box.set_spacing(6)
    box.set_margin_start(12)
    box.set_margin_end(12)
    box.set_margin_top(12)
    box.set_margin_bottom(12)
    box.add(_label(f"<b>{GLib.markup_escape_text(profile_name)}</b>", markup=True))
    view = Gtk.TextView(monospace=True, top_margin=6, bottom_margin=6, left_margin=6, right_margin=6)
    view.get_buffer().set_text(text)
    sw = Gtk.ScrolledWindow(vexpand=True, shadow_type=Gtk.ShadowType.IN)
    sw.add(view)
    box.pack_start(sw, True, True, 0)
    err = _label("")
    err.get_style_context().add_class("error")
    box.add(err)
    d.show_all()
    result = None
    while True:
        if d.run() != R.OK:
            break
        buf = view.get_buffer()
        new = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
        try:
            validate(new)
        except Exception as exc:  # noqa: BLE001 - shown to the user
            err.set_text(str(exc))
            continue
        result = new
        break
    d.destroy()
    return result


# --------------------------------------------------------------------------
def settings_dialog(parent, settings, profiles, on_autostart):
    d = Gtk.Dialog(title=_("Preferences"), transient_for=parent, modal=True, use_header_bar=True)
    d.add_button(_("Close"), R.CLOSE)
    d.set_resizable(False)
    box = d.get_content_area()
    for side in ("start", "end", "top", "bottom"):
        getattr(box, f"set_margin_{side}")(18)
    box.set_spacing(12)

    def switch_row(grid, row, label, key, sub=None, cb=None):
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        text.add(_label(label, wrap=False))
        if sub:
            text.add(_label(sub, dim=True))
        sw = Gtk.Switch(active=settings[key], valign=Gtk.Align.CENTER, halign=Gtk.Align.END)

        def changed(s, _p):
            settings[key] = s.get_active()
            if cb:
                cb(s.get_active())
        sw.connect("notify::active", changed)
        grid.attach(text, 0, row, 1, 1)
        grid.attach(sw, 1, row, 1, 1)

    grid = Gtk.Grid(row_spacing=14, column_spacing=24, column_homogeneous=False)
    grid.set_hexpand(True)
    box.add(grid)
    switch_row(grid, 0, _("Start when I log in"), "autostart", cb=on_autostart)
    switch_row(grid, 1, _("Start minimised to the tray"), "start_minimized")
    switch_row(grid, 2, _("Keep running in the tray when the window is closed"), "close_to_tray")
    switch_row(grid, 3, _("Desktop notifications"), "notifications")

    # DNS
    dns = Gtk.ComboBoxText()
    modes = [("auto", _("Automatic")), ("resolved", _("Always use systemd-resolved")), ("off", _("Leave DNS alone"))]
    for key, label in modes:
        dns.append(key, label)
    dns.set_active_id(settings["dns_mode"])
    dns.connect("changed", lambda c: settings.__setitem__("dns_mode", c.get_active_id()))
    grid.attach(_label(_("DNS handling"), wrap=False), 0, 4, 1, 1)
    grid.attach(dns, 1, 4, 1, 1)

    # auto-connect
    auto = Gtk.ComboBoxText()
    auto.append("", _("None"))
    for p in profiles:
        auto.append(p.id, p.name)
    auto.set_active_id(settings["auto_connect_profile"] if any(
        p.id == settings["auto_connect_profile"] for p in profiles) else "")
    auto.connect("changed", lambda c: settings.__setitem__("auto_connect_profile", c.get_active_id() or ""))
    grid.attach(_label(_("Connect automatically on start"), wrap=False), 0, 5, 1, 1)
    grid.attach(auto, 1, 5, 1, 1)

    kr = _("Saved passwords are kept in your system keyring.") if secrets_store.AVAILABLE else \
        _("No keyring available: passwords cannot be saved.")
    box.add(_label(kr, dim=True))
    d.show_all()
    d.run()
    d.destroy()


def about_dialog(parent, version: str):
    d = Gtk.AboutDialog(transient_for=parent, modal=True)
    d.set_program_name("OVPN Desktop")
    d.set_version(version)
    d.set_logo_icon_name("ovpn-desktop")
    d.set_comments(_("A graphical client for OpenVPN on Debian and Ubuntu.\n"
                     "Talks to OpenVPN through its management interface."))
    d.set_license_type(Gtk.License.GPL_2_0)
    d.set_website("https://openvpn.net/community-resources/")
    d.set_website_label(_("OpenVPN documentation"))
    d.run()
    d.destroy()
