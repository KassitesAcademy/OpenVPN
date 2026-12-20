"""One VPN connection, from "user clicked connect" to "process exited".

The GUI *listens* on a private unix socket and the root helper makes OpenVPN
connect to it (``--management-client``).  Consequences worth knowing:

* no TCP port is ever opened, nothing else on the machine can talk to OpenVPN;
* if the GUI dies, the socket closes and OpenVPN terminates itself;
* everything runs on the GLib main loop: no threads, no polling.
"""
from __future__ import annotations

import os
import secrets
import shlex
import time
from pathlib import Path

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib, GObject  # noqa: E402

from . import protocol as pr  # noqa: E402
from .profile import Profile, runtime_dir  # noqa: E402

HELPER_CANDIDATES = (
    "/usr/lib/ovpn-desktop/ovpn-desktop-helper",
    str(Path(__file__).resolve().parents[2] / "helper" / "ovpn-desktop-helper"),
)

# public, UI-facing status
IDLE, STARTING, CONNECTING, CONNECTED, RECONNECTING, DISCONNECTING, FAILED = (
    "idle", "starting", "connecting", "connected", "reconnecting", "disconnecting", "failed")

HELPER_EXIT_REASONS = {
    126: "authorisation was cancelled",
    127: "the privileged helper could not be started",
    2: "the helper rejected its arguments",
    3: "the profile was rejected",
    4: "the profile runs commands that have not been approved",
    5: "no trusted openvpn binary was found (is the openvpn package installed?)",
}


def find_helper() -> str | None:
    override = os.environ.get("OVPN_DESKTOP_HELPER")
    if override:
        return override
    for cand in HELPER_CANDIDATES:
        if os.path.exists(cand):
            return cand
    return None


def elevation_command() -> list[str]:
    override = os.environ.get("OVPN_DESKTOP_ELEVATE")
    if override is not None:
        return shlex.split(override)
    return ["pkexec"]


class VpnSession(GObject.Object):
    __gsignals__ = {
        "status": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "stats": (GObject.SignalFlags.RUN_FIRST, None, (object, object)),
        "log": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "auth-request": (GObject.SignalFlags.RUN_FIRST, None, (object, str)),
        "auth-failed": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "dynamic-challenge": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "text-challenge": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "need-ok": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "need-str": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "web-auth": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "error": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "finished": (GObject.SignalFlags.RUN_FIRST, None, (int, str)),
    }

    def __init__(self, profile: Profile, settings, *, allow_scripts: str = "") -> None:
        super().__init__()
        self.profile = profile
        self.settings = settings
        self.allow_scripts = allow_scripts
        self.status = IDLE
        self.detail = ""
        self.local_ip = ""
        self.remote_ip = ""
        self.remote_port = ""
        self.rx = 0
        self.tx = 0
        self.connected_since: float | None = None
        self.log_lines: list[str] = []
        self._proto = pr.ManagementProtocol()
        self._service: Gio.SocketService | None = None
        self._conn: Gio.SocketConnection | None = None
        self._in: Gio.DataInputStream | None = None
        self._proc: Gio.Subprocess | None = None
        self._sock_path: Path | None = None
        self._last_auth_failed = False
        self._helper_output: list[str] = []
        self._kill_timer = 0
        self._want_stop = False
        self._finished = False
        self._mgmt_seen = False

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------
    @property
    def active(self) -> bool:
        return self.status not in (IDLE, FAILED)

    def start(self) -> None:
        if self.active:
            return
        helper = find_helper()
        if not helper:
            self._fail("The privileged helper is not installed.")
            return
        self._reset()
        self._set_status(STARTING, "")
        rdir = runtime_dir()
        rdir.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(rdir, 0o700)
        self._sock_path = rdir / f"{self.profile.id}-{secrets.token_hex(4)}.sock"
        try:
            self._service = Gio.SocketService.new()
            addr = Gio.UnixSocketAddress.new(str(self._sock_path))
            self._service.add_address(addr, Gio.SocketType.STREAM, Gio.SocketProtocol.DEFAULT, None)
            os.chmod(self._sock_path, 0o600)
            self._service.connect("incoming", self._on_incoming)
            self._service.start()

            argv = elevation_command() + [
                helper, "start",
                "--profile", str(self.profile.path),
                "--socket", str(self._sock_path),
                "--dns-mode", self.settings["dns_mode"],
            ]
            if self.allow_scripts:
                argv += ["--allow-scripts", self.allow_scripts]
            if self.settings["openvpn_path"]:
                argv += ["--openvpn", self.settings["openvpn_path"]]
            if os.environ.get("OVPN_DESKTOP_ASSUME_UID") is not None:
                argv += ["--assume-uid", os.environ["OVPN_DESKTOP_ASSUME_UID"]]
            self._proc = Gio.Subprocess.new(
                argv, Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_MERGE)
        except (GLib.Error, OSError) as exc:
            self._fail(f"Could not start the connection: {exc}")
            return
        out = Gio.DataInputStream.new(self._proc.get_stdout_pipe())
        out.read_line_async(GLib.PRIORITY_DEFAULT, None, self._on_helper_line, out)
        self._proc.wait_async(None, self._on_proc_exit)

    def stop(self) -> None:
        """Ask OpenVPN to shut down gracefully; escalate if it does not."""
        if not self.active or self._want_stop:
            return
        self._want_stop = True
        self._set_status(DISCONNECTING, "")
        if self._conn is not None:
            self._send("signal SIGTERM")
            self._arm_kill(8, self._close_connection)
        elif self._proc is not None:
            self._proc.send_signal(15)
            self._arm_kill(5, self._proc.force_exit)
        else:
            self._cleanup()
            self._set_status(IDLE, "")

    def _arm_kill(self, seconds: int, fn) -> None:
        if self._kill_timer:
            GLib.source_remove(self._kill_timer)

        def fire():
            self._kill_timer = 0
            fn()
            if fn == self._close_connection and self._proc is not None:
                self._arm_kill(6, self._proc.force_exit)
            return False
        self._kill_timer = GLib.timeout_add_seconds(seconds, fire)

    def _close_connection(self) -> None:
        # OpenVPN started with --management-client terminates when we hang up
        if self._conn is not None:
            try:
                self._conn.close(None)
            except GLib.Error:
                pass
            self._conn = None

    def _reset(self) -> None:
        self.rx = self.tx = 0
        self.local_ip = self.remote_ip = self.remote_port = ""
        self.connected_since = None
        self.log_lines = []
        self._proto = pr.ManagementProtocol()
        self._last_auth_failed = False
        self._helper_output = []
        self._want_stop = False
        self._finished = False
        self._mgmt_seen = False

    def _cleanup(self) -> None:
        if self._kill_timer:
            GLib.source_remove(self._kill_timer)
            self._kill_timer = 0
        self._close_connection()
        if self._service is not None:
            self._service.stop()
            self._service.close()
            self._service = None
        if self._sock_path is not None:
            try:
                self._sock_path.unlink()
            except OSError:
                pass
            self._sock_path = None

    # ------------------------------------------------------------------
    # helper process
    # ------------------------------------------------------------------
    def _on_helper_line(self, stream, result, _data) -> None:
        try:
            line, _ = stream.read_line_finish_utf8(result)
        except GLib.Error:
            return
        if line is None:
            return
        self._helper_output.append(line)
        self._helper_output = self._helper_output[-20:]
        if not self._mgmt_seen:  # afterwards the management log carries the same lines
            self._emit_log(line)
        stream.read_line_async(GLib.PRIORITY_DEFAULT, None, self._on_helper_line, stream)

    def _on_proc_exit(self, proc, result) -> None:
        try:
            proc.wait_finish(result)
        except GLib.Error:
            pass
        code = proc.get_exit_status() if proc.get_if_exited() else 128
        self._cleanup()
        self._proc = None
        if self._finished:
            return
        self._finished = True
        reason = ""
        if code != 0 and not self._want_stop:
            reason = HELPER_EXIT_REASONS.get(code, "")
            tail = [ln for ln in self._helper_output if ln.strip()]
            if tail and code in (2, 3, 4, 5):
                reason = tail[-1].split("ovpn-desktop-helper: ", 1)[-1]
            elif not reason and tail:
                reason = tail[-1]
        failed = code != 0 and not self._want_stop and self.status != IDLE
        self.connected_since = None
        self._set_status(FAILED if failed else IDLE, reason)
        self.emit("finished", code, reason)

    # ------------------------------------------------------------------
    # management socket
    # ------------------------------------------------------------------
    def _on_incoming(self, _service, conn, _src) -> bool:
        if self._conn is not None:
            conn.close(None)
            return True
        self._conn = conn
        self._mgmt_seen = True
        self._in = Gio.DataInputStream.new(conn.get_input_stream())
        self._in.read_line_async(GLib.PRIORITY_DEFAULT, None, self._on_line)
        return True

    def _on_line(self, stream, result) -> None:
        try:
            line, _ = stream.read_line_finish_utf8(result)
        except GLib.Error:
            line = None
        if line is None:  # EOF: OpenVPN went away
            self._conn = None
            return
        for ev in self._proto.feed_line(line):
            self._dispatch(ev)
        if self._conn is not None:
            stream.read_line_async(GLib.PRIORITY_DEFAULT, None, self._on_line)

    def _send(self, text: str, block: str | None = None) -> None:
        if self._conn is None:
            return
        if block:
            self._proto.expect_block(block)
        try:
            self._conn.get_output_stream().write_all((text + "\n").encode(), None)
        except GLib.Error:
            pass

    # ------------------------------------------------------------------
    # event dispatch
    # ------------------------------------------------------------------
    def _dispatch(self, ev) -> None:
        if isinstance(ev, pr.HoldEvent):
            self._send(f"version {pr.CLIENT_VERSION}")
            self._send("state on")
            self._send("bytecount 2")
            self._send("log on all", block="log")
            self._send("hold release")
            self._set_status(CONNECTING, "")
        elif isinstance(ev, pr.StateEvent):
            self._on_state(ev)
        elif isinstance(ev, pr.ByteCountEvent):
            self.rx, self.tx = ev.rx, ev.tx
            self.emit("stats", ev.rx, ev.tx)
        elif isinstance(ev, pr.LogEvent):
            self._emit_log(self._fmt_log(ev))
        elif isinstance(ev, pr.Block):
            if ev.command == "log":
                for ln in ev.lines:
                    parts = ln.split(",", 2)
                    if len(parts) == 3:
                        self._emit_log(self._fmt_log(pr.LogEvent(int(parts[0] or 0), parts[1], parts[2])))
        elif isinstance(ev, pr.PasswordPrompt):
            note = "failed" if self._last_auth_failed and ev.kind == "Auth" else ""
            self._last_auth_failed = False
            self.emit("auth-request", ev, note)
        elif isinstance(ev, pr.PasswordFailed):
            if ev.crv1 and ev.crv1.response_required:
                self.emit("dynamic-challenge", ev.crv1)
            else:
                self._last_auth_failed = True
                self.emit("auth-failed", ev.kind or ev.reason or "Auth")
        elif isinstance(ev, pr.CrText):
            self.emit("text-challenge", ev)
        elif isinstance(ev, pr.NeedOk):
            self.emit("need-ok", ev)
        elif isinstance(ev, pr.NeedStr):
            self.emit("need-str", ev)
        elif isinstance(ev, pr.WebAuth):
            self.emit("web-auth", ev.url)
        elif isinstance(ev, pr.FatalEvent):
            self.emit("error", ev.text)
        elif isinstance(ev, pr.NotifyEvent):
            self._emit_log(f"[{ev.level}] {ev.name}: {ev.message}")

    def _on_state(self, ev: pr.StateEvent) -> None:
        name = ev.state
        if name == "CONNECTED":
            self.local_ip, self.remote_ip, self.remote_port = ev.local_ip, ev.remote_ip, ev.remote_port
            self.connected_since = time.time()
            self._set_status(CONNECTED, ev.desc)
        elif name == "RECONNECTING":
            self.connected_since = None
            self._set_status(RECONNECTING, ev.desc)
        elif name == "EXITING":
            self._set_status(DISCONNECTING, ev.desc)
        elif not self._want_stop:
            self._set_status(CONNECTING, f"{name} {ev.desc}".strip())

    # ------------------------------------------------------------------
    # answers from the UI
    # ------------------------------------------------------------------
    def answer_credentials(self, prompt: pr.PasswordPrompt, username: str = "", password: str = "",
                           challenge_response: str = "") -> None:
        try:
            if prompt.need_username:
                self._send(pr.cmd_username(prompt.kind, username))
            if prompt.need_password:
                if prompt.challenge_text:
                    password = pr.static_challenge_password(prompt, password, challenge_response)
                self._send(pr.cmd_password(prompt.kind, password))
        except pr.CommandError as exc:
            self.emit("error", str(exc))
            self.stop()

    def answer_dynamic_challenge(self, crv1: pr.Crv1, response: str) -> None:
        self._send(pr.cmd_username("Auth", crv1.username))
        self._send(pr.cmd_password("Auth", pr.dynamic_challenge_password(crv1, response)))

    def answer_text_challenge(self, response: str) -> None:
        self._send(pr.cmd_cr_response(response))

    def answer_need_ok(self, name: str, ok: bool) -> None:
        self._send(pr.cmd_needok(name, ok))

    def answer_need_str(self, name: str, value: str) -> None:
        self._send(pr.cmd_needstr(name, value))

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _fmt_log(ev: pr.LogEvent) -> str:
        return f"{time.strftime('%H:%M:%S', time.localtime(ev.ts))}  {ev.msg}"

    def _emit_log(self, text: str) -> None:
        self.log_lines.append(text)
        if len(self.log_lines) > 5000:
            del self.log_lines[:1000]
        self.emit("log", text)

    def _set_status(self, status: str, detail: str) -> None:
        if status == self.status and detail == self.detail:
            return
        self.status, self.detail = status, detail
        self.emit("status", status)

    def _fail(self, message: str) -> None:
        self._cleanup()
        self._finished = True
        self._set_status(FAILED, message)
        self.emit("error", message)
