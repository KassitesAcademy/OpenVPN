"""Profile storage and import.

A profile is a private directory::

    ~/.local/share/ovpn-desktop/profiles/<id>/
        config.ovpn      the (sanitised) OpenVPN configuration
        meta.json        name, consent signature, flags
        ca.crt, ...      every file the configuration referenced, copied in

Keeping profiles self-contained lets the privileged helper snapshot a single
directory instead of reading arbitrary paths chosen by an unprivileged user.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from . import configscan as cs

APP_DIR = "ovpn-desktop"
MAX_FILE_BYTES = 1024 * 1024


def data_dir() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / APP_DIR


def config_dir() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / APP_DIR


def runtime_dir() -> Path:
    base = os.environ.get("XDG_RUNTIME_DIR")
    if not base:
        base = tempfile.gettempdir()
    return Path(base) / APP_DIR


class ProfileError(Exception):
    pass


def dangerous_signature(result: cs.ScanResult) -> str:
    """Stable fingerprint of everything a profile may execute as root."""
    items = sorted(f"{f.directive}|{f.text}" for f in result.dangerous)
    return hashlib.sha256("\n".join(items).encode()).hexdigest()[:24]


def _atomic_write(path: Path, data: str | bytes, mode: int = 0o600) -> None:
    raw = data.encode() if isinstance(data, str) else data
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _emit_line(tokens: list[str]) -> str:
    def q(tok: str) -> str:
        if tok and not any(c in tok for c in " \t\"'\\#;"):
            return tok
        return '"' + tok.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return " ".join(q(t) for t in tokens)


# --------------------------------------------------------------------------
# Profile
# --------------------------------------------------------------------------

@dataclass
class Profile:
    id: str
    name: str
    path: Path
    created: float = 0.0
    consent: str = ""          # dangerous_signature the user agreed to
    auto_connect: bool = False
    _scan: cs.ScanResult | None = field(default=None, repr=False, compare=False)

    @property
    def config_path(self) -> Path:
        return self.path / "config.ovpn"

    def read_config(self) -> str:
        return self.config_path.read_text("utf-8", "surrogateescape")

    def scan(self, refresh: bool = False) -> cs.ScanResult:
        if self._scan is None or refresh:
            try:
                self._scan = cs.scan(self.read_config())
            except OSError as exc:
                self._scan = cs.ScanResult(errors=[str(exc)])
        return self._scan

    @property
    def signature(self) -> str:
        return dangerous_signature(self.scan())

    @property
    def needs_consent(self) -> bool:
        """True if the profile runs code and the user has not approved *this* code."""
        r = self.scan()
        return bool(r.dangerous) and self.consent != self.signature

    @property
    def summary(self) -> str:
        r = self.scan()
        if r.remotes:
            rem = r.remotes[0]
            more = f" +{len(r.remotes) - 1}" if len(r.remotes) > 1 else ""
            return f"{rem.host}:{rem.port} ({rem.proto.upper()}){more}"
        return ""

    def _meta(self) -> dict:
        return {"name": self.name, "created": self.created, "consent": self.consent,
                "auto_connect": self.auto_connect}

    def save_meta(self) -> None:
        _atomic_write(self.path / "meta.json", json.dumps(self._meta(), indent=2))


# --------------------------------------------------------------------------
# Import
# --------------------------------------------------------------------------

@dataclass
class ImportPlan:
    source: Path
    name: str
    text: str                       # sanitised configuration
    result: cs.ScanResult           # scan of the *sanitised* text
    disabled: list[cs.Finding] = field(default_factory=list)   # blocked lines we commented out
    files: dict[str, Path] = field(default_factory=dict)       # original ref -> resolved source
    missing: list[str] = field(default_factory=list)
    too_big: list[str] = field(default_factory=list)


class ProfileStore:
    def __init__(self, root: Path | None = None) -> None:
        self.root = (root or data_dir() / "profiles")
        self.root.mkdir(parents=True, exist_ok=True)
        os.chmod(self.root, 0o700)

    # ---- queries ---------------------------------------------------------
    def list(self) -> list[Profile]:
        out = []
        for d in sorted(self.root.iterdir()):
            if d.is_dir() and (d / "config.ovpn").is_file() and not d.is_symlink():
                p = self._load(d)
                if p:
                    out.append(p)
        out.sort(key=lambda p: p.name.lower())
        return out

    def get(self, pid: str) -> Profile | None:
        d = self.root / pid
        if "/" in pid or not d.is_dir():
            return None
        return self._load(d)

    def _load(self, d: Path) -> Profile | None:
        try:
            meta = json.loads((d / "meta.json").read_text("utf-8"))
        except (OSError, ValueError):
            meta = {}
        return Profile(
            id=d.name,
            name=str(meta.get("name") or d.name),
            path=d,
            created=float(meta.get("created") or 0),
            consent=str(meta.get("consent") or ""),
            auto_connect=bool(meta.get("auto_connect")),
        )

    # ---- import ----------------------------------------------------------
    def prepare_import(self, src: Path) -> ImportPlan:
        src = Path(src)
        try:
            if src.stat().st_size > cs.MAX_CONFIG_BYTES:
                raise ProfileError("The file is larger than 1 MB; it does not look like an OpenVPN profile.")
            raw = src.read_bytes()
        except OSError as exc:
            raise ProfileError(str(exc)) from exc
        text = raw.decode("utf-8", "surrogateescape").replace("\r\n", "\n")

        first = cs.scan(text)
        if first.errors:
            raise ProfileError(first.errors[0])

        # Comment out blocked top-level lines instead of refusing the file: most
        # of them (log, daemon, management…) are harmless to drop on a desktop.
        if any(f.code == "server-config" for f in first.blocked):
            raise ProfileError("This looks like a server configuration, not a client profile.")
        disabled = first.blocked
        src_lines = text.split("\n")
        for f in disabled:
            # only a plain top-level directive can be commented out safely; one that
            # hides in a <connection> block or behind `setenv opt` makes the file unusable
            try:
                toks = cs.parse_line(src_lines[f.line_no - 1])
            except (cs.ConfigParseError, IndexError):
                toks = []
            if not toks or cs._strip_doubledash(toks[0]) != f.directive:
                raise ProfileError(f"Unsupported option on line {f.line_no}: {f.text}")
        top_level = {f.line_no for f in disabled}
        text = cs.comment_out_lines(text, top_level) if top_level else text
        result = cs.scan(text)
        if result.blocked:
            # blocked directive hiding inside <connection> or via setenv opt
            raise ProfileError(f"Unsupported option: {result.blocked[0].text}")

        plan = ImportPlan(source=src, name=src.stem, text=text, result=result, disabled=disabled)
        base = src.parent
        for ref in result.refs:
            if ref.path in plan.files:
                continue
            p = Path(ref.path)
            cand = p if p.is_absolute() else base / p
            if not cand.is_file():
                plan.missing.append(ref.path)
                continue
            if cand.stat().st_size > MAX_FILE_BYTES:
                plan.too_big.append(ref.path)
                continue
            plan.files[ref.path] = cand
        return plan

    def commit_import(self, plan: ImportPlan, name: str | None = None, consent: bool = False) -> Profile:
        pid = uuid.uuid4().hex[:12]
        d = self.root / pid
        d.mkdir(mode=0o700)
        try:
            names: dict[str, str] = {}
            for ref, src in plan.files.items():
                dest_name = cs.safe_filename(Path(ref).name)
                stem, suffix = os.path.splitext(dest_name)
                n = 2
                while dest_name in names.values():
                    dest_name = f"{stem}-{n}{suffix}"
                    n += 1
                data = src.read_bytes()
                _atomic_write(d / dest_name, data, 0o600)
                names[ref] = dest_name

            text = self._rewrite_paths(plan.text, plan.result, names)
            _atomic_write(d / "config.ovpn", text, 0o600)
            prof = Profile(id=pid, name=(name or plan.name).strip() or pid, path=d, created=time.time())
            if consent:
                prof.consent = dangerous_signature(prof.scan(refresh=True))
            prof.save_meta()
            return prof
        except BaseException:
            shutil.rmtree(d, ignore_errors=True)
            raise

    @staticmethod
    def _rewrite_paths(text: str, result: cs.ScanResult, names: dict[str, str]) -> str:
        wanted: dict[int, dict[str, str]] = {}
        for ref in result.refs:
            if ref.path in names:
                wanted.setdefault(ref.line_no, {})[ref.path] = names[ref.path]
        if not wanted:
            return text
        lines = text.split("\n")
        for line_no, mapping in wanted.items():
            raw = lines[line_no - 1]
            try:
                toks = cs.parse_line(raw)
            except cs.ConfigParseError:
                continue
            if not toks or cs._strip_doubledash(toks[0]) not in cs.FILE_OPTIONS:
                continue  # e.g. reached through setenv opt: leave untouched
            changed = False
            for i, t in enumerate(toks[1:], start=1):
                if t in mapping:
                    toks[i] = mapping[t]
                    changed = True
            if changed:
                lines[line_no - 1] = _emit_line(toks)
        return "\n".join(lines)

    # ---- mutation --------------------------------------------------------
    def rename(self, prof: Profile, name: str) -> None:
        prof.name = name.strip() or prof.name
        prof.save_meta()

    def delete(self, prof: Profile) -> None:
        if prof.path.parent != self.root or prof.path.is_symlink():
            raise ProfileError("refusing to delete a path outside the profile store")
        shutil.rmtree(prof.path)

    def save_config(self, prof: Profile, text: str) -> cs.ScanResult:
        text = text.replace("\r\n", "\n")
        result = cs.scan(text)
        if result.errors:
            raise ProfileError(result.errors[0])
        if result.blocked:
            f = result.blocked[0]
            raise ProfileError(f"Line {f.line_no}: “{f.text}” is not allowed in a profile.")
        _atomic_write(prof.config_path, text, 0o600)
        prof.scan(refresh=True)
        return prof.scan()

    def grant_consent(self, prof: Profile) -> None:
        prof.consent = prof.signature
        prof.save_meta()


# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------

DEFAULT_SETTINGS = {
    "start_minimized": False,
    "autostart": False,
    "close_to_tray": True,
    "notifications": True,
    "dns_mode": "auto",        # auto | resolved | off
    "openvpn_path": "",
    "auto_connect_profile": "",
    "last_profile": "",
}


class Settings:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or config_dir() / "settings.json"
        self.values = dict(DEFAULT_SETTINGS)
        try:
            loaded = json.loads(self.path.read_text("utf-8"))
            for k, v in loaded.items():
                if k in DEFAULT_SETTINGS and type(v) is type(DEFAULT_SETTINGS[k]):
                    self.values[k] = v
        except (OSError, ValueError):
            pass

    def __getitem__(self, key: str):
        return self.values[key]

    def __setitem__(self, key: str, value) -> None:
        if key not in DEFAULT_SETTINGS:
            raise KeyError(key)
        self.values[key] = value
        self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(self.path, json.dumps(self.values, indent=2), 0o600)


def set_autostart(enabled: bool, exec_cmd: str = "ovpn-desktop --minimized") -> None:
    p = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "autostart" / "ovpn-desktop.desktop"
    if enabled:
        p.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(p, (
            "[Desktop Entry]\nType=Application\nName=OVPN Desktop\n"
            f"Exec={exec_cmd}\nIcon=ovpn-desktop\nX-GNOME-Autostart-enabled=true\n"
            "NoDisplay=true\n"), 0o644)
    else:
        try:
            p.unlink()
        except FileNotFoundError:
            pass
