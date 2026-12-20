"""Rolling download/upload graph."""
from __future__ import annotations

import time
from collections import deque

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gtk, Pango, PangoCairo  # noqa: E402

from ..i18n import _  # noqa: E402
from ..util import fmt_rate, nice_ceiling  # noqa: E402

DOWN = (0.18, 0.56, 0.85)
UP = (0.88, 0.54, 0.18)
WINDOW = 90  # samples kept


class TrafficGraph(Gtk.DrawingArea):
    def __init__(self) -> None:
        super().__init__()
        self.set_size_request(-1, 150)
        self.set_hexpand(True)
        self.down: deque[float] = deque([0.0] * WINDOW, maxlen=WINDOW)
        self.up: deque[float] = deque([0.0] * WINDOW, maxlen=WINDOW)
        self._last: tuple[float, int, int] | None = None
        self.rate_down = 0.0
        self.rate_up = 0.0

    def reset(self) -> None:
        self.down.extend([0.0] * WINDOW)
        self.up.extend([0.0] * WINDOW)
        self._last = None
        self.rate_down = self.rate_up = 0.0
        self.queue_draw()

    def add_sample(self, rx: int, tx: int) -> None:
        now = time.monotonic()
        if self._last is not None:
            dt = max(now - self._last[0], 0.001)
            self.rate_down = max(0.0, (rx - self._last[1]) / dt)
            self.rate_up = max(0.0, (tx - self._last[2]) / dt)
            self.down.append(self.rate_down)
            self.up.append(self.rate_up)
        self._last = (now, rx, tx)
        self.queue_draw()

    # ------------------------------------------------------------------
    def do_draw(self, cr) -> bool:
        w, h = self.get_allocated_width(), self.get_allocated_height()
        ctx = self.get_style_context()
        fg = ctx.get_color(Gtk.StateFlags.NORMAL)
        pad_t, pad_b = 22, 6
        plot_h = h - pad_t - pad_b
        peak = nice_ceiling(max(max(self.down), max(self.up), 10 * 1024))

        # grid
        cr.set_line_width(1)
        cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.10)
        for i in range(4):
            y = pad_t + plot_h * i / 3 + 0.5
            cr.move_to(0, y)
            cr.line_to(w, y)
        cr.stroke()

        for series, colour in ((self.up, UP), (self.down, DOWN)):
            self._draw_series(cr, series, colour, w, pad_t, plot_h, peak)

        # labels (Pango: correct shaping for Persian/Arabic and any system font)
        rtl = self.get_direction() == Gtk.TextDirection.RTL
        fg = ctx.get_color(Gtk.StateFlags.NORMAL)
        cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.65)
        self._text(cr, fmt_rate(peak), w - 4 if rtl else 4, 2, align_end=rtl)

        items = ((_("Download"), self.rate_down, DOWN), (_("Upload"), self.rate_up, UP))
        edge = 4 if rtl else w - 4          # legend grows away from this edge
        for label, value, colour in items:
            text = f"{label} \u2066{fmt_rate(value)}\u2069"   # LRI…PDI keeps "21 B/s" in reading order
            tw = self._text(cr, text, 0, 0, measure_only=True)
            left = edge + 14 if rtl else edge - tw       # where the text starts
            cr.set_source_rgb(*colour)
            cr.arc(left - 8, 10, 4, 0, 6.2832)
            cr.fill()
            cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.85)
            self._text(cr, text, left, 2)
            edge = left + tw + 22 if rtl else left - 24
        return False

    def _text(self, cr, text, x, y, align_end=False, measure_only=False) -> int:
        layout = self.create_pango_layout(text)
        fd = self.get_style_context().get_font(Gtk.StateFlags.NORMAL).copy()
        fd.set_size(int(fd.get_size() * 0.85))
        layout.set_font_description(fd)
        width, _h = layout.get_pixel_size()
        if not measure_only:
            cr.move_to(x - width if align_end else x, y)
            PangoCairo.show_layout(cr, layout)
        return width

    @staticmethod
    def _draw_series(cr, series, colour, w, top, plot_h, peak) -> None:
        n = len(series)
        step = w / (n - 1)
        pts = [(i * step, top + plot_h * (1 - min(v / peak, 1.0))) for i, v in enumerate(series)]

        def path():
            cr.move_to(*pts[0])
            for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
                mx = (x0 + x1) / 2
                cr.curve_to(mx, y0, mx, y1, x1, y1)

        path()
        cr.set_source_rgb(*colour)
        cr.set_line_width(2)
        cr.stroke_preserve()
        cr.line_to(pts[-1][0], top + plot_h)
        cr.line_to(pts[0][0], top + plot_h)
        cr.close_path()
        cr.set_source_rgba(*colour, 0.16)
        cr.fill()
