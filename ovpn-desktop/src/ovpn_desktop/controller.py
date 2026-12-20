"""Application logic that is independent of window layout."""
from __future__ import annotations

from pathlib import Path
from urllib.parse import urlparse

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gio, GObject, Gtk  # noqa: E402

from . import configscan as cs  # noqa: E402
from . import secrets_store  # noqa: E402
from . import session as S  # noqa: E402
from .i18n import _  # noqa: E402
from .profile import Profile, ProfileError, ProfileStore, Settings  # noqa: E402
from .ui import dialogs  # noqa: E402


class Controller(GObject.Object):
    __gsignals__ = {
        "profiles-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "session-changed": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "session-stats": (GObject.SignalFlags.RUN_FIRST, None, (str, object, object)),
        "session-log": (GObject.SignalFlags.RUN_FIRST, None, (str, str)),
    }

    def __init__(self, app: Gtk.Application, store: ProfileStore | None = None,
                 settings: Settings | None = None) -> None:
        super().__init__()
        self.app = app
        self.store = store or ProfileStore()
        self.settings = settings or Settings()
        self.sessions: dict[str, S.VpnSession] = {}
        self.window: Gtk.Window | None = None
        self._prompting: set[str] = set()

    # ------------------------------------------------------------------
    # queries
    # ------------------------------------------------------------------
    def profiles(self) -> list[Profile]:
        return self.store.list()

    def status(self, pid: str) -> str:
        s = self.sessions.get(pid)
        return s.status if s else S.IDLE

    def session(self, pid: str) -> S.VpnSession | None:
        return self.sessions.get(pid)

    def active_sessions(self) -> list[S.VpnSession]:
        return [s for s in self.sessions.values() if s.active]

    def find(self, key: str) -> Profile | None:
        key = key.lower()
        for p in self.profiles():
            if p.id == key or p.name.lower() == key:
                return p
        return None

    # ------------------------------------------------------------------
    # notifications
    # ------------------------------------------------------------------
    def notify(self, nid: str, title: str, body: str = "", icon: str = "ovpn-desktop") -> None:
        if not self.settings["notifications"]:
            return
        n = Gio.Notification.new(title)
        n.set_body(body)
        n.set_icon(Gio.ThemedIcon.new(icon))
        self.app.send_notification(nid, n)

    # ------------------------------------------------------------------
    # import / edit / delete
    # ------------------------------------------------------------------
    def import_file(self, path: str | Path) -> Profile | None:
        try:
            plan = self.store.prepare_import(Path(path))
        except ProfileError as exc:
            dialogs.show_error(self.window, _("Cannot import this file"), str(exc))
            return None
        review = dialogs.review_import(self.window, plan, plan.name)
        if review is None:
            return None
        name, consent = review
        try:
            prof = self.store.commit_import(plan, name, consent)
        except (OSError, ProfileError) as exc:
            dialogs.show_error(self.window, _("Import failed"), str(exc))
            return None
        self.emit("profiles-changed")
        return prof

    def edit_config(self, prof: Profile) -> None:
        def check(text: str) -> None:
            r = cs.scan(text)
            if r.errors:
                raise ProfileError(r.errors[0])
            if r.blocked:
                f = r.blocked[0]
                raise ProfileError(_("Line %d: “%s” is not allowed in a profile.") % (f.line_no, f.text))

        new = dialogs.edit_config(self.window, prof.name, prof.read_config(), check)
        if new is not None:
            self.store.save_config(prof, new)
            self.emit("profiles-changed")

    def rename(self, prof: Profile, name: str) -> None:
        self.store.rename(prof, name)
        self.emit("profiles-changed")

    def delete(self, prof: Profile) -> None:
        if not dialogs.ask_yes_no(self.window, _("Delete “%s”?") % prof.name,
                                  _("The profile and its saved password will be removed."),
                                  yes=_("Delete"), destructive=True):
            return
        sess = self.sessions.get(prof.id)
        if sess and sess.active:
            sess.stop()
        secrets_store.clear(prof.id)
        self.store.delete(prof)
        self.sessions.pop(prof.id, None)
        self.emit("profiles-changed")

    def forget_credentials(self, prof: Profile) -> None:
        secrets_store.clear(prof.id)
        self.notify("forget", _("Saved password removed"), prof.name)

    # ------------------------------------------------------------------
    # connecting
    # ------------------------------------------------------------------
    def connect_profile(self, pid: str) -> None:
        prof = self.store.get(pid)
        if prof is None:
            return
        cur = self.sessions.get(pid)
        if cur and cur.active:
            return
        scan = prof.scan(refresh=True)
        if not scan.ok:
            msg = scan.errors[0] if scan.errors else _("Line %d: “%s” is not allowed in a profile.") % (
                scan.blocked[0].line_no, scan.blocked[0].text)
            dialogs.show_error(self.window, _("This profile cannot be used"), msg)
            return
        if prof.needs_consent:
            if not dialogs.ask_consent(self.window, prof.name, scan.dangerous):
                return
            self.store.grant_consent(prof)

        others = [s for s in self.active_sessions() if s.profile.id != pid]
        if others:
            pending = len(others)

            def after(*_a):
                nonlocal pending
                pending -= 1
                if pending == 0:
                    self._launch(prof)
            for o in others:
                o.connect("finished", after)
                o.stop()
            return
        self._launch(prof)

    def _launch(self, prof: Profile) -> None:
        sess = S.VpnSession(prof, self.settings, allow_scripts=prof.signature if prof.scan().dangerous else "")
        self.sessions[prof.id] = sess
        pid = prof.id
        sess.connect("status", lambda s, st: self._on_status(pid, s, st))
        sess.connect("stats", lambda s, rx, tx: self.emit("session-stats", pid, rx, tx))
        sess.connect("log", lambda s, t: self.emit("session-log", pid, t))
        sess.connect("auth-request", lambda s, p, note: self._on_auth(pid, s, p, note))
        sess.connect("auth-failed", lambda s, kind: self._on_auth_failed(pid, s, kind))
        sess.connect("dynamic-challenge", lambda s, c: self._on_dynamic(pid, s, c))
        sess.connect("text-challenge", lambda s, c: self._on_text_challenge(pid, s, c))
        sess.connect("need-ok", lambda s, ev: self._on_need_ok(s, ev))
        sess.connect("need-str", lambda s, ev: self._on_need_str(s, ev))
        sess.connect("web-auth", lambda s, url: self._on_web_auth(pid, url))
        sess.connect("finished", lambda s, code, reason: self._on_finished(pid, s, code, reason))
        self.settings["last_profile"] = pid
        sess.start()
        self.emit("session-changed", pid)

    def disconnect_profile(self, pid: str) -> None:
        sess = self.sessions.get(pid)
        if sess:
            sess.stop()

    def disconnect_all(self) -> None:
        for s in self.active_sessions():
            s.stop()

    # ------------------------------------------------------------------
    # session callbacks
    # ------------------------------------------------------------------
    def _on_status(self, pid: str, sess: S.VpnSession, status: str) -> None:
        name = sess.profile.name
        if status == S.CONNECTED:
            self.notify(f"vpn-{pid}", _("Connected"), f"{name} · {sess.local_ip}", "network-vpn-symbolic")
        elif status == S.RECONNECTING:
            self.notify(f"vpn-{pid}", _("Connection lost"), _("Reconnecting to %s…") % name,
                        "network-vpn-no-route-symbolic")
        self.emit("session-changed", pid)

    def _on_finished(self, pid: str, sess: S.VpnSession, code: int, reason: str) -> None:
        if sess.status == S.FAILED:
            self.notify(f"vpn-{pid}", _("Connection failed"), reason or sess.profile.name,
                        "network-vpn-error-symbolic")
        elif sess.status == S.IDLE:
            self.app.withdraw_notification(f"vpn-{pid}")
        self.emit("session-changed", pid)

    def _guard(self, pid: str) -> bool:
        if pid in self._prompting:
            return False
        self._prompting.add(pid)
        return True

    def _on_auth(self, pid, sess, prompt, note) -> None:
        if not self._guard(pid):
            return
        try:
            prof = sess.profile
            failed = note == "failed"
            saved = secrets_store.load(prof.id, prompt.kind)
            if saved and not failed and not prompt.challenge_text and \
                    (saved[0] or not prompt.need_username):
                sess.answer_credentials(prompt, saved[0], saved[1])
                return
            if self.window:
                self.window.present()
            res = dialogs.ask_credentials(self.window, prof.name, prompt, failed, saved,
                                          secrets_store.AVAILABLE)
            if res is None:
                sess.stop()
                return
            user, pw, chal, remember = res
            if remember:
                secrets_store.store(prof.id, prompt.kind, user, pw)
            else:
                secrets_store.clear(prof.id, prompt.kind)
            sess.answer_credentials(prompt, user, pw, chal)
        finally:
            self._prompting.discard(pid)

    def _on_auth_failed(self, pid, sess, kind) -> None:
        secrets_store.clear(sess.profile.id, kind if kind in ("Auth", "Private Key") else "Auth")
        self.notify(f"auth-{pid}", _("Authentication failed"), sess.profile.name, "dialog-password-symbolic")

    def _on_dynamic(self, pid, sess, crv1) -> None:
        if not self._guard(pid):
            return
        try:
            ans = dialogs.ask_text(self.window, sess.profile.name, crv1.text, echo=crv1.echo,
                                   secret=not crv1.echo)
            if ans is None:
                sess.stop()
            else:
                sess.answer_dynamic_challenge(crv1, ans)
        finally:
            self._prompting.discard(pid)

    def _on_text_challenge(self, pid, sess, ev) -> None:
        if not self._guard(pid):
            return
        try:
            ans = dialogs.ask_text(self.window, sess.profile.name, ev.text, echo=ev.echo,
                                   secret=not ev.echo)
            if ans is None:
                sess.stop()
            else:
                sess.answer_text_challenge(ans)
        finally:
            self._prompting.discard(pid)

    def _on_need_ok(self, sess, ev) -> None:
        ok = dialogs.ask_yes_no(self.window, sess.profile.name, ev.message, yes=_("OK"))
        sess.answer_need_ok(ev.name, ok)

    def _on_need_str(self, sess, ev) -> None:
        ans = dialogs.ask_text(self.window, sess.profile.name, ev.message)
        if ans is None:
            sess.stop()
        else:
            sess.answer_need_str(ev.name, ans)

    def _on_web_auth(self, pid: str, url: str) -> None:
        # Only ever hand http(s) URLs to the desktop: the string comes from the server.
        if urlparse(url).scheme not in ("http", "https"):
            return
        self.notify(f"web-{pid}", _("Sign-in required"), _("Complete the sign-in in your browser."))
        try:
            Gtk.show_uri_on_window(self.window, url, Gdk.CURRENT_TIME)
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------
    def shutdown(self) -> None:
        self.disconnect_all()
