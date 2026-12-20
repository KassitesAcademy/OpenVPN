"""Small formatting helpers."""
from __future__ import annotations


def fmt_bytes(n: float) -> str:
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def fmt_rate(n: float) -> str:
    return fmt_bytes(n) + "/s"


def fmt_duration(seconds: float) -> str:
    s = max(0, int(seconds))
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h:d}:{m:02d}:{s:02d}"


def nice_ceiling(value: float) -> float:
    """Round up to 1, 2, 5 or 10 of the largest binary unit (B, KB, MB…) so the scale reads well."""
    if value <= 0:
        return 1.0
    unit = 1.0
    while value >= unit * 1024 and unit < 1024 ** 4:
        unit *= 1024
    scaled = value / unit
    exp = 1
    while scaled >= exp * 10:
        exp *= 10
    for step in (1, 2, 5, 10):
        if scaled <= step * exp:
            return step * exp * unit
    return 10 * exp * unit
