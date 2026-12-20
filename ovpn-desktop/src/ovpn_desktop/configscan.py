"""Static analysis of OpenVPN client configuration files.

This module is deliberately dependency-free (standard library only) because it
is used in two places:

* by the GUI, to explain to the user what a profile does when it is imported;
* by the root helper, to *enforce* the policy before OpenVPN is started with
  elevated privileges.

The tokenizer is a faithful port of ``parse_line()`` from OpenVPN 2.7
(``src/openvpn/options_parse.c``).  A scanner that tokenizes differently from
OpenVPN could be bypassed, so every quirk is reproduced on purpose:

* ``#`` and ``;`` start a comment only at the beginning of a token;
* quotes are only recognised at the beginning of a token;
* a backslash may only escape ``\\``, ``"`` or white space;
* a leading ``--`` on the directive name is ignored;
* a line that consists of exactly one ``<tag>`` token opens an inline block that
  ends at the first line *starting with* ``</tag>``;
* ``setenv opt <option ...>`` re-injects ``<option ...>`` as a normal option.

Lines longer than 200 characters are rejected outright.  OpenVPN reads the file
with ``fgets()`` into a 256 byte buffer, so a longer line is silently split into
several "lines"; accepting such input would let a crafted file hide a
directive from any scanner that splits on newlines only.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterator

MAX_LINE = 200
MAX_CONFIG_BYTES = 1024 * 1024

# --------------------------------------------------------------------------
# Policy tables
# --------------------------------------------------------------------------

#: Options that would let the profile take over things the GUI must own, write
#: files as root, or otherwise do something that makes no sense for a desktop
#: client.  They are never allowed to run.
BLOCKED = {
    "management": "management-interface",
    "management-client": "management-interface",
    "management-hold": "management-interface",
    "management-query-passwords": "management-interface",
    "management-query-remote": "management-interface",
    "management-query-proxy": "management-interface",
    "management-forget-disconnect": "management-interface",
    "management-signal": "management-interface",
    "management-log-cache": "management-interface",
    "management-up-down": "management-interface",
    "management-client-auth": "management-interface",
    "management-client-user": "management-interface",
    "management-client-group": "management-interface",
    "management-external-key": "management-interface",
    "management-external-cert": "management-interface",
    "daemon": "process-control",
    "inetd": "process-control",
    "remap-usr1": "process-control",
    "log": "log-file",
    "log-append": "log-file",
    "syslog": "log-file",
    "writepid": "writes-files",
    "status": "writes-files",
    "memstats": "writes-files",
    "tls-export-cert": "writes-files",
    "tmp-dir": "writes-files",
    "cd": "filesystem",
    "chroot": "filesystem",
    "config": "include",
    "mode": "server-config",
    "server": "server-config",
    "server-bridge": "server-config",
    "tls-server": "server-config",
    "client-config-dir": "server-config",
    "genkey": "not-a-connection",
    "mktun": "not-a-connection",
    "rmtun": "not-a-connection",
    "test-crypto": "not-a-connection",
    "show-ciphers": "not-a-connection",
    "show-digests": "not-a-connection",
    "show-tls": "not-a-connection",
    "show-engines": "not-a-connection",
    "show-curves": "not-a-connection",
    "show-gateway": "not-a-connection",
    "show-net": "not-a-connection",
    "show-net-up": "not-a-connection",
    "show-pkcs11-ids": "not-a-connection",
    "show-groups": "not-a-connection",
    "help": "not-a-connection",
    "version": "not-a-connection",
}

#: Options that make OpenVPN execute programs or load native code as root.
#: They require explicit, per-profile consent from the user.
DANGEROUS = {
    "up": "runs-command",
    "down": "runs-command",
    "route-up": "runs-command",
    "route-pre-down": "runs-command",
    "ipchange": "runs-command",
    "up-restart": "runs-command",
    "tls-verify": "runs-command",
    "auth-user-pass-verify": "runs-command",
    "client-connect": "runs-command",
    "client-disconnect": "runs-command",
    "learn-address": "runs-command",
    "plugin": "loads-library",
    "pkcs11-providers": "loads-library",
    "engine": "loads-library",
}

#: file-valued options -> indices of the arguments that are file names
FILE_OPTIONS = {
    "ca": (0,),
    "cert": (0,),
    "key": (0,),
    "dh": (0,),
    "pkcs12": (0,),
    "tls-auth": (0,),
    "tls-crypt": (0,),
    "tls-crypt-v2": (0,),
    "secret": (0,),
    "crl-verify": (0,),
    "extra-certs": (0,),
    "askpass": (0,),
    "auth-user-pass": (0,),
    "http-proxy-user-pass": (0,),
}
_NOT_A_FILE = {"inline", "stdin", "dir", "none", "[inline]"}

# Tags whose body is key material / credentials.  The body is opaque data and is
# never scanned for options (OpenVPN does not scan it either).
_SCANNED_BLOCKS = {"connection"}


class ConfigParseError(ValueError):
    """The text cannot be tokenized the way OpenVPN would tokenize it."""


# --------------------------------------------------------------------------
# Tokenizer (port of parse_line)
# --------------------------------------------------------------------------

_SPACE = " \t\n\v\f\r\0"


def _space(c: str) -> bool:
    return c in _SPACE


def parse_line(line: str, max_parms: int = 16) -> list[str]:
    INITIAL, QUOTED, UNQUOTED, DONE, SQUOTED = range(5)
    state = INITIAL
    backslash = False
    parm: list[str] = []
    ret: list[str] = []

    for ch in line + "\0":
        out = ""
        if not backslash and ch == "\\" and state != SQUOTED:
            backslash = True
        else:
            if state == INITIAL:
                if not _space(ch):
                    if ch in ";#":
                        break
                    if not backslash and ch == '"':
                        state = QUOTED
                    elif not backslash and ch == "'":
                        state = SQUOTED
                    else:
                        out = ch
                        state = UNQUOTED
            elif state == UNQUOTED:
                if not backslash and _space(ch):
                    state = DONE
                else:
                    out = ch
            elif state == QUOTED:
                if not backslash and ch == '"':
                    state = DONE
                else:
                    out = ch
            elif state == SQUOTED:
                if ch == "'":
                    state = DONE
                else:
                    out = ch

            if state == DONE:
                ret.append("".join(parm))
                parm = []
                state = INITIAL

            if backslash and out and out != "\0":
                if not (out == "\\" or out == '"' or _space(out)):
                    raise ConfigParseError("bad backslash usage")
            backslash = False

        if out and out != "\0":
            parm.append(out)
        if len(ret) >= max_parms:
            break

    if state in (QUOTED, SQUOTED):
        raise ConfigParseError("missing closing quotation mark")
    if state != INITIAL:
        raise ConfigParseError("residual parse state")
    return ret


# --------------------------------------------------------------------------
# Data model
# --------------------------------------------------------------------------

@dataclass
class Directive:
    name: str
    args: list[str]
    line_no: int
    inline: str | None = None  # body of an inline <tag> block

    @property
    def text(self) -> str:
        return " ".join([self.name, *self.args])


@dataclass
class Finding:
    directive: str
    code: str          # machine readable reason, translated by the UI
    line_no: int
    text: str          # the offending line, for display


@dataclass
class FileRef:
    directive: str
    path: str
    line_no: int


@dataclass
class Remote:
    host: str
    port: str = "1194"
    proto: str = "udp"


@dataclass
class ScanResult:
    directives: list[Directive] = field(default_factory=list)
    blocked: list[Finding] = field(default_factory=list)
    dangerous: list[Finding] = field(default_factory=list)
    refs: list[FileRef] = field(default_factory=list)
    remotes: list[Remote] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    needs_user_pass: bool = False
    user_pass_file: str | None = None
    static_challenge: bool = False
    dev: str = "tun"

    @property
    def ok(self) -> bool:
        return not self.blocked and not self.errors

    @property
    def needs_consent(self) -> bool:
        return bool(self.dangerous)


# --------------------------------------------------------------------------
# Scanner
# --------------------------------------------------------------------------

def _strip_doubledash(name: str) -> str:
    return name[2:] if len(name) >= 3 and name.startswith("--") else name


def _unwrap_setenv_opt(tokens: list[str]) -> list[str]:
    """``setenv opt <option ...>`` is interpreted by OpenVPN as ``<option ...>``."""
    while len(tokens) >= 2 and tokens[0] == "setenv" and tokens[1] == "opt":
        tokens = tokens[2:] if len(tokens) > 2 else ["setenv opt"]
        if tokens and tokens[0].startswith("--"):
            tokens[0] = _strip_doubledash(tokens[0])
    return tokens


def iter_directives(text: str) -> Iterator[Directive]:
    """Yield every option OpenVPN would see, in order.

    Raises ConfigParseError for anything that cannot be tokenized safely.
    """
    if text.startswith("\ufeff"):
        text = text[1:]
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        raw = lines[i]
        line_no = i + 1
        i += 1
        if len(raw) > MAX_LINE:
            raise ConfigParseError(f"line {line_no} is longer than {MAX_LINE} characters")
        try:
            tokens = parse_line(raw)
        except ConfigParseError as exc:
            raise ConfigParseError(f"line {line_no}: {exc}") from None
        if not tokens:
            continue
        tokens[0] = _strip_doubledash(tokens[0])

        inline = None
        if len(tokens) == 1 and tokens[0].startswith("<") and tokens[0].endswith(">"):
            tag = tokens[0][1:-1]
            close = f"</{tag}>"
            body: list[str] = []
            found = False
            while i < len(lines):
                data = lines[i]
                i += 1
                if len(data) > MAX_LINE:
                    raise ConfigParseError(f"line {i} is longer than {MAX_LINE} characters")
                if data.lstrip(" \t\n\v\f\r").startswith(close):
                    found = True
                    break
                body.append(data)
            if not found:
                raise ConfigParseError(f"missing end tag {close}")
            inline = "\n".join(body)
            tokens = [tag]

        tokens = _unwrap_setenv_opt(tokens)
        if not tokens:
            continue
        yield Directive(tokens[0], tokens[1:], line_no, inline)

        if inline is not None and tokens[0] in _SCANNED_BLOCKS:
            for sub in iter_directives(inline):
                yield Directive(sub.name, sub.args, line_no, sub.inline)


def _file_args(d: Directive) -> list[str]:
    idx = FILE_OPTIONS.get(d.name)
    if not idx or d.inline is not None:
        return []
    out = []
    for n in idx:
        if n < len(d.args) and d.args[n] not in _NOT_A_FILE:
            out.append(d.args[n])
    return out


def scan(text: str) -> ScanResult:
    """Analyse *text*; never raises."""
    res = ScanResult()
    if len(text.encode("utf-8", "surrogateescape")) > MAX_CONFIG_BYTES:
        res.errors.append("config-too-large")
        return res
    try:
        directives = list(iter_directives(text))
    except ConfigParseError as exc:
        res.errors.append(str(exc))
        return res

    res.directives = directives
    for d in directives:
        shown = d.text if d.inline is None else f"<{d.name}> …"
        if d.name in BLOCKED:
            res.blocked.append(Finding(d.name, BLOCKED[d.name], d.line_no, shown))
        elif d.name in DANGEROUS:
            res.dangerous.append(Finding(d.name, DANGEROUS[d.name], d.line_no, shown))
        elif d.name == "dns-updown" and d.args and d.args[0] not in ("disable", "force"):
            res.dangerous.append(Finding(d.name, "runs-command", d.line_no, shown))
        elif d.name == "script-security" and d.args:
            try:
                level = int(d.args[0])
            except ValueError:
                level = 3
            if level >= 2:
                res.dangerous.append(Finding(d.name, "script-security", d.line_no, shown))

        for path in _file_args(d):
            res.refs.append(FileRef(d.name, path, d.line_no))

        if d.name == "remote" and d.args and d.inline is None:
            r = Remote(d.args[0])
            if len(d.args) > 1:
                r.port = d.args[1]
            if len(d.args) > 2:
                r.proto = d.args[2]
            res.remotes.append(r)
        elif d.name == "auth-user-pass":
            res.needs_user_pass = True
            if d.args and d.inline is None and d.args[0] not in _NOT_A_FILE:
                res.user_pass_file = d.args[0]
            elif d.inline is not None:
                res.user_pass_file = "[inline]"
        elif d.name == "static-challenge":
            res.static_challenge = True
        elif d.name == "dev" and d.args:
            res.dev = d.args[0]

    # honour a global proto/port for remotes that did not name their own
    proto = next((d.args[0] for d in directives if d.name == "proto" and d.args), None)
    port = next((d.args[0] for d in directives if d.name in ("port", "rport") and d.args), None)
    for r in res.remotes:
        if proto and r.proto == "udp":
            r.proto = proto
        if port and r.port == "1194":
            r.port = port
    return res


# --------------------------------------------------------------------------
# Rewriting helpers used at import time
# --------------------------------------------------------------------------

def comment_out_lines(text: str, line_numbers: set[int], note: str = "disabled by OVPN Desktop") -> str:
    """Comment out whole lines (1-based numbers) of the top-level file."""
    out = []
    for n, line in enumerate(text.split("\n"), start=1):
        out.append(f"# [{note}] {line}" if n in line_numbers else line)
    return "\n".join(out)


_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def safe_filename(name: str) -> str:
    name = _SAFE_NAME.sub("_", name).strip("._") or "file"
    return name[:80]
