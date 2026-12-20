"""Saved credentials in the desktop keyring (libsecret).

Credentials are never written to profile files or settings.  If libsecret or a
keyring daemon is unavailable, everything degrades to "ask every time".
"""
from __future__ import annotations

import json

import gi

try:
    gi.require_version("Secret", "1")
    from gi.repository import GLib, Secret
    _SCHEMA = Secret.Schema.new(
        "org.ovpndesktop.Credentials", Secret.SchemaFlags.NONE,
        {"profile": Secret.SchemaAttributeType.STRING, "kind": Secret.SchemaAttributeType.STRING})
    AVAILABLE = True
except (ValueError, ImportError):
    AVAILABLE = False


def load(profile_id: str, kind: str) -> tuple[str, str] | None:
    if not AVAILABLE:
        return None
    try:
        raw = Secret.password_lookup_sync(_SCHEMA, {"profile": profile_id, "kind": kind}, None)
        if raw:
            data = json.loads(raw)
            return data.get("u", ""), data.get("p", "")
    except (GLib.Error, ValueError):
        pass
    return None


def store(profile_id: str, kind: str, username: str, password: str) -> bool:
    if not AVAILABLE:
        return False
    try:
        return bool(Secret.password_store_sync(
            _SCHEMA, {"profile": profile_id, "kind": kind}, Secret.COLLECTION_DEFAULT,
            f"OVPN Desktop: {kind}", json.dumps({"u": username, "p": password}), None))
    except GLib.Error:
        return False


def clear(profile_id: str, kind: str | None = None) -> None:
    if not AVAILABLE:
        return
    attrs = {"profile": profile_id}
    if kind:
        attrs["kind"] = kind
    try:
        Secret.password_clear_sync(_SCHEMA, attrs, None)
    except GLib.Error:
        pass
