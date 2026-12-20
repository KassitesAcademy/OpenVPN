"""OpenVPN management interface protocol (sans-IO).

Implements the subset of the protocol described in ``doc/management-notes.txt``
(OpenVPN 2.7) that a desktop client needs: state changes, log lines, byte
counters, credential prompts (including static and dynamic challenge/response),
web-auth / text challenges, ``NEED-OK`` / ``NEED-STR`` requests and the hold
mechanism.

Nothing here touches sockets or GTK, which keeps it trivially unit-testable.
"""
from __future__ import annotations

import base64
import re
from dataclasses import dataclass, field

#: management interface version we announce; >= 6 gives us ``UN:`` hints and
#: multi-line (base64) passwords.
CLIENT_VERSION = 6

STATES_ACTIVE = {
    "CONNECTING", "WAIT", "AUTH", "GET_CONFIG", "ASSIGN_IP", "ADD_ROUTES",
    "RESOLVE", "TCP_CONNECT", "AUTH_PENDING", "RECONNECTING",
}


# --------------------------------------------------------------------------
# Events
# --------------------------------------------------------------------------

@dataclass
class StateEvent:
    ts: int
    state: str
    desc: str = ""
    local_ip: str = ""
    remote_ip: str = ""
    remote_port: str = ""
    local_addr: str = ""
    local_port: str = ""
    local_ipv6: str = ""


@dataclass
class LogEvent:
    ts: int
    flags: str
    msg: str


@dataclass
class ByteCountEvent:
    rx: int
    tx: int


@dataclass
class PasswordPrompt:
    kind: str                       # "Auth", "Private Key", "HTTP Proxy", ...
    need_username: bool
    need_password: bool
    preset_username: str = ""       # decoded UN: hint
    challenge_text: str = ""        # static challenge text ("" if none)
    challenge_echo: bool = False
    challenge_concat: bool = False  # FORMAT flag: plain concatenation


@dataclass
class Crv1:
    flags: str
    state_id: str
    username: str
    text: str

    @property
    def echo(self) -> bool:
        return "E" in self.flags.split(",")

    @property
    def response_required(self) -> bool:
        return "R" in self.flags.split(",")


@dataclass
class PasswordFailed:
    kind: str
    reason: str = ""
    crv1: Crv1 | None = None


@dataclass
class AuthToken:
    pass  # value intentionally discarded; never log or store it


@dataclass
class HoldEvent:
    seconds: int


@dataclass
class InfoEvent:
    text: str


@dataclass
class FatalEvent:
    text: str


@dataclass
class NeedOk:
    name: str
    message: str


@dataclass
class NeedStr:
    name: str
    message: str


@dataclass
class WebAuth:
    url: str
    flags: str = ""


@dataclass
class CrText:
    flags: str
    text: str

    @property
    def echo(self) -> bool:
        return "E" in self.flags.split(",")

    @property
    def response_required(self) -> bool:
        return "R" in self.flags.split(",")


@dataclass
class NotifyEvent:
    level: str
    name: str
    message: str


@dataclass
class EchoEvent:
    ts: int
    text: str


@dataclass
class Success:
    text: str


@dataclass
class Error:
    text: str


@dataclass
class Block:
    command: str
    lines: list[str] = field(default_factory=list)


@dataclass
class Unknown:
    line: str


# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------

_NEED = re.compile(
    r"^Need '(?P<kind>.+?)' (?P<what>username/password|username|password)"
    r"(?: UN:(?P<un>\S+))?(?: SC:(?P<sc>\d+),(?P<sctext>.*))?$"
)
_FAILED = re.compile(
    r"^Verification Failed:\s*(?:'(?P<reason>[^']*)')?\s*(?:\['(?P<crv1>CRV1:.*)'\])?\s*$"
)
_WEB_AUTH = re.compile(r"^WEB_AUTH:(?P<flags>.*?):(?P<url>[A-Za-z][A-Za-z0-9+.-]*://.*)$")
_NEED_MSG = re.compile(r"^Need '(?P<name>[^']*)'.*? MSG:(?P<msg>.*)$")


def _int(s: str, default: int = 0) -> int:
    try:
        return int(s)
    except (TypeError, ValueError):
        return default


def _b64(s: str) -> str:
    try:
        return base64.b64decode(s, validate=False).decode("utf-8", "replace")
    except Exception:
        return ""


def parse_crv1(text: str) -> Crv1 | None:
    """Parse ``CRV1:<flags>:<state_id>:<username_base64>:<challenge_text>``."""
    parts = text.split(":", 4)
    if len(parts) != 5 or parts[0] != "CRV1":
        return None
    return Crv1(parts[1], parts[2], _b64(parts[3]), parts[4])


def parse_state_fields(payload: str) -> StateEvent:
    f = payload.split(",")
    f += [""] * (9 - len(f))
    return StateEvent(_int(f[0]), f[1], f[2], f[3], f[4], f[5], f[6], f[7], f[8])


def parse_password(payload: str):
    m = _NEED.match(payload)
    if m:
        what = m.group("what")
        prompt = PasswordPrompt(
            kind=m.group("kind"),
            need_username="username" in what,
            need_password="password" in what,
        )
        if m.group("un"):
            prompt.preset_username = _b64(m.group("un"))
        if m.group("sc") is not None:
            flag = int(m.group("sc"))
            prompt.challenge_text = m.group("sctext")
            prompt.challenge_echo = bool(flag & 1)
            prompt.challenge_concat = bool(flag & 2)
        return prompt
    if payload.startswith("Auth-Token:"):
        return AuthToken()
    m = _FAILED.match(payload)
    if m:
        crv1 = parse_crv1(m.group("crv1")) if m.group("crv1") else None
        return PasswordFailed(kind=m.group("reason") or "", crv1=crv1)
    return Unknown(">PASSWORD:" + payload)


def parse_infomsg(payload: str):
    if payload.startswith("WEB_AUTH:"):
        # WEB_AUTH:<flags>:<url>; flags are comma separated and may be empty
        m = _WEB_AUTH.match(payload)
        if m:
            return WebAuth(url=m.group("url"), flags=m.group("flags"))
        return Unknown(">INFOMSG:" + payload)
    if payload.startswith("OPEN_URL:"):
        return WebAuth(url=payload[len("OPEN_URL:"):])
    if payload.startswith("CR_TEXT:"):
        flags, _, text = payload[len("CR_TEXT:"):].partition(":")
        return CrText(flags, text)
    if payload.startswith("NOTIFY:"):
        flags, _, text = payload[len("NOTIFY:"):].partition(":")
        return NotifyEvent("info", "pending-auth", text)
    return Unknown(">INFOMSG:" + payload)


def parse_realtime(line: str):
    """Parse one ``>TYPE:payload`` line."""
    if not line.startswith(">") or ":" not in line:
        return Unknown(line)
    kind, _, payload = line[1:].partition(":")
    if kind == "STATE":
        return parse_state_fields(payload)
    if kind == "LOG":
        ts, _, rest = payload.partition(",")
        flags, _, msg = rest.partition(",")
        return LogEvent(_int(ts), flags, msg)
    if kind == "BYTECOUNT":
        rx, _, tx = payload.partition(",")
        return ByteCountEvent(_int(rx), _int(tx))
    if kind == "PASSWORD":
        return parse_password(payload)
    if kind == "HOLD":
        return HoldEvent(_int(payload.rsplit(":", 1)[-1]))
    if kind == "INFO":
        return InfoEvent(payload)
    if kind == "FATAL":
        return FatalEvent(payload)
    if kind in ("NEED-OK", "NEED-STR"):
        m = _NEED_MSG.match(payload)
        name, msg = (m.group("name"), m.group("msg")) if m else ("", payload)
        return NeedOk(name, msg) if kind == "NEED-OK" else NeedStr(name, msg)
    if kind == "INFOMSG":
        return parse_infomsg(payload)
    if kind == "NOTIFY":
        parts = payload.split(",", 2)
        parts += [""] * (3 - len(parts))
        return NotifyEvent(parts[0], parts[1], parts[2])
    if kind == "ECHO":
        ts, _, text = payload.partition(",")
        return EchoEvent(_int(ts), text)
    return Unknown(line)


class ManagementProtocol:
    """Turns raw lines into events and groups multi-line command replies."""

    def __init__(self) -> None:
        self._collecting: Block | None = None

    def expect_block(self, command: str) -> None:
        """Call when sending a command whose reply is terminated by ``END``."""
        self._collecting = Block(command)

    def feed_line(self, line: str) -> list:
        line = line.rstrip("\r\n")
        if not line:
            return []
        if line.startswith(">"):
            return [parse_realtime(line)]
        if self._collecting is not None:
            if line == "END":
                block, self._collecting = self._collecting, None
                return [block]
            if line.startswith("ERROR:"):
                self._collecting = None
                return [Error(line[6:].strip())]
            self._collecting.lines.append(line)
            return []
        if line.startswith("SUCCESS:"):
            return [Success(line[8:].strip())]
        if line.startswith("ERROR:"):
            return [Error(line[6:].strip())]
        return [Unknown(line)]


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------

class CommandError(ValueError):
    pass


def quote(arg: str) -> str:
    """Quote *arg* using OpenVPN's command-line lexer rules.

    Newlines would terminate the command and let the rest be interpreted as a
    second command, so they are rejected rather than escaped.
    """
    if "\n" in arg or "\r" in arg or "\0" in arg:
        raise CommandError("control characters are not allowed in management arguments")
    return '"' + arg.replace("\\", "\\\\").replace('"', '\\"') + '"'


def cmd_username(kind: str, username: str) -> str:
    return f"username {quote(kind)} {quote(username)}"


def cmd_password(kind: str, secret: str) -> str:
    """Build a ``password`` command; uses the multi-line form for long secrets."""
    raw = secret.encode("utf-8")
    if "\n" in secret or "\r" in secret or len(raw) > 200:
        b64 = base64.b64encode(raw).decode("ascii")
        chunks = [b64[i:i + 72] for i in range(0, len(b64), 72)] or [""]
        return f"password {quote(kind)}\n" + "\n".join(chunks) + "\nEND"
    return f"password {quote(kind)} {quote(secret)}"


def static_challenge_password(prompt: PasswordPrompt, password: str, response: str) -> str:
    """Combine password and static-challenge response as the protocol demands."""
    if prompt.challenge_concat:
        return password + response
    pw = base64.b64encode(password.encode()).decode()
    rsp = base64.b64encode(response.encode()).decode()
    return f"SCRV1:{pw}:{rsp}"


def dynamic_challenge_password(crv1: Crv1, response: str) -> str:
    return f"CRV1::{crv1.state_id}::{response}"


def cmd_cr_response(response: str) -> str:
    return "cr-response " + base64.b64encode(response.encode()).decode()


def cmd_needok(name: str, ok: bool) -> str:
    return f"needok {quote(name)} {'ok' if ok else 'cancel'}"


def cmd_needstr(name: str, value: str) -> str:
    return f"needstr {quote(name)} {quote(value)}"
