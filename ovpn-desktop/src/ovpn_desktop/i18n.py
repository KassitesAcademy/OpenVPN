"""gettext setup; falls back to the English source strings."""
import gettext
import os
from pathlib import Path

DOMAIN = "ovpn-desktop"
_CANDIDATES = (
    Path(__file__).resolve().parents[2] / "build" / "locale",   # source checkout
    Path("/usr/share/locale"),
)


def _find() -> str | None:
    for base in _CANDIDATES:
        if any(base.glob(f"*/LC_MESSAGES/{DOMAIN}.mo")):
            return str(base)
    return None


_t = gettext.translation(DOMAIN, localedir=_find(), fallback=True)
_ = _t.gettext
ngettext = _t.ngettext


def reload(lang: str | None = None) -> None:
    global _t, _, ngettext
    if lang:
        os.environ["LANGUAGE"] = lang
    _t = gettext.translation(DOMAIN, localedir=_find(), fallback=True)
    _, ngettext = _t.gettext, _t.ngettext


RTL_LANGS = ("fa", "ar", "he", "ur")


def is_rtl() -> bool:
    """True if the user's language is written right-to-left."""
    for var in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        val = os.environ.get(var)
        if val:
            return val.replace("_", "-").split(":")[0].split("-")[0].split(".")[0].lower() in RTL_LANGS
    return False
