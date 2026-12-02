"""Tiny diagram toolkit on top of matplotlib. Coordinates are pixels at 100 dpi (y grows downwards);
PNGs are saved at 160 dpi, so everything is crisp."""
from __future__ import annotations

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyBboxPatch, Polygon  # noqa: E402

PAL = {
    "cmd": ("#DCEBFF", "#2F6BC9"),       # deterministic / command path
    "content": ("#DDF3E4", "#2E8B57"),   # content path
    "llm": ("#FFE9CC", "#D9822B"),       # anything that calls Gemini
    "guard": ("#FBE0E0", "#C0392B"),     # checks, guards, fallbacks
    "neutral": ("#EEF0F2", "#6B7280"),
    "ui": ("#EDE4FA", "#6D4AC2"),        # browser
    "data": ("#FFF6CC", "#B8860B"),      # state / document
    "white": ("#FFFFFF", "#374151"),
}
INK, MUTED = "#1F2937", "#6B7280"
CHAR_W = 0.58 * 100 / 72     # approx. glyph width in px per pt of font size (DejaVu Sans)
LINE_H = 1.62 * 100 / 72     # line height in px per pt


class Canvas:
    def __init__(self, w: int, h: int, title: str, subtitle: str = ""):
        self.w, self.h, self.warnings, self.name = w, h, [], title
        self.fig = plt.figure(figsize=(w / 100, h / 100), dpi=100)
        self.ax = self.fig.add_axes([0, 0, 1, 1])
        self.ax.set_xlim(0, w); self.ax.set_ylim(h, 0); self.ax.axis("off")
        self.ax.text(40, 46, title, fontsize=26, fontweight="bold", color=INK, va="center")
        if subtitle:
            self.ax.text(40, 88, subtitle, fontsize=13.5, color=MUTED, va="center")

    # ---- text ---------------------------------------------------------------------
    def _fit(self, lines, w, h, fs, pad, bold_first):
        longest = max((len(l) * (1.07 if (bold_first and i == 0) else 1.0) for i, l in enumerate(lines)), default=1)
        fs_w = (w - 2 * pad) / (longest * CHAR_W)
        fs_h = (h - 2 * pad) / (len(lines) * LINE_H)
        eff = min(fs, fs_w, fs_h)
        if eff < fs * 0.88:
            self.warnings.append(f"shrunk {fs:.1f}->{eff:.1f}: {lines[0][:40]!r} in {w}x{h}")
        return eff

    def text_block(self, x, y, w, h, text, fs=12, bold_first=False, align="center", valign="center",
                   color=INK, pad=12, mono_after=None):
        lines = text.split("\n")
        eff = self._fit(lines, w, h, fs, pad, bold_first)
        lh = eff * LINE_H
        total = lh * len(lines)
        top = y + pad if valign == "top" else y + (h - total) / 2
        for i, line in enumerate(lines):
            cy = top + lh * (i + 0.5)
            kw = dict(fontsize=eff, color=color, va="center", ha=align,
                      fontweight="bold" if (bold_first and i == 0) else "normal")
            if mono_after is not None and i >= mono_after:
                kw["family"] = "DejaVu Sans Mono"
            tx = x + w / 2 if align == "center" else x + pad
            self.ax.text(tx, cy, line.replace("$", r"\$"), **kw)

    def label(self, x, y, text, fs=11, color=MUTED, ha="center", bold=False, bg="white"):
        self.ax.text(x, y, text.replace("$", r"\$"), fontsize=fs, color=color, ha=ha, va="center",
                     fontweight="bold" if bold else "normal",
                     bbox=dict(boxstyle="round,pad=0.25", fc=bg, ec="none") if bg else None, zorder=6)

    # ---- shapes -------------------------------------------------------------------
    def box(self, x, y, w, h, text, kind="neutral", fs=12, bold_first=True, align="center", valign="center",
            radius=12, lw=2.0, dashed=False, mono_after=None, pad=12):
        fc, ec = PAL[kind]
        self.ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle=f"round,pad=0,rounding_size={radius}",
                                         fc=fc, ec=ec, lw=lw, ls="--" if dashed else "-", zorder=2))
        self.text_block(x, y, w, h, text, fs, bold_first, align, valign, pad=pad, mono_after=mono_after)

    def diamond(self, cx, cy, w, h, text, kind="white", fs=11.5):
        fc, ec = PAL[kind]
        self.ax.add_patch(Polygon([(cx, cy - h / 2), (cx + w / 2, cy), (cx, cy + h / 2), (cx - w / 2, cy)],
                                  closed=True, fc=fc, ec=ec, lw=2, zorder=2))
        self.text_block(cx - w * 0.3, cy - h * 0.3, w * 0.6, h * 0.6, text, fs, False, pad=2)

    def lane(self, x, y, w, h, title, kind="neutral", right=False):
        fc, ec = PAL[kind]
        self.ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=16",
                                         fc=fc, ec=ec, lw=1.2, alpha=0.28, zorder=0))
        self.ax.text(x + w - 18 if right else x + 18, y + 22, title, fontsize=12.5, fontweight="bold", color=ec,
                     va="center", ha="right" if right else "left", zorder=1)

    def pill(self, x, y, text, kind="neutral", fs=10.5, h=30, mono=False):
        fc, ec = PAL[kind]
        w = len(text) * CHAR_W * fs + 26
        self.ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle=f"round,pad=0,rounding_size={h / 2}",
                                         fc=fc, ec=ec, lw=1.4, zorder=2))
        kw = dict(family="DejaVu Sans Mono") if mono else {}
        self.ax.text(x + w / 2, y + h / 2, text, fontsize=fs, color=INK, ha="center", va="center", zorder=3, **kw)
        return w

    def arrow(self, pts, label=None, color="#4B5563", dashed=False, lw=2.2, both=False, label_at=0,
              label_dx=0, label_dy=-13, fs=10.5, head=True):
        """Polyline arrow through pts [(x, y), ...]; head at the end (and the start if both)."""
        for a, b in zip(pts[:-2], pts[1:-1]):
            self.ax.plot([a[0], b[0]], [a[1], b[1]], color=color, lw=lw, ls="--" if dashed else "-",
                         solid_capstyle="round", zorder=3)
        if not head:
            xs, ys = zip(*pts)
            self.ax.plot(xs, ys, color=color, lw=lw, ls="--" if dashed else "-", zorder=3)
            if label:
                i = min(label_at, len(pts) - 2)
                self.label((pts[i][0] + pts[i + 1][0]) / 2 + label_dx, (pts[i][1] + pts[i + 1][1]) / 2 + label_dy,
                           label, fs=fs, color=color)
            return
        ap = dict(arrowstyle="<|-|>" if both else "-|>", color=color, lw=lw, mutation_scale=20,
                  shrinkA=0, shrinkB=0, ls="--" if dashed else "-")
        if len(pts) > 2 and both:
            self.ax.plot([pts[-2][0], pts[-1][0]], [pts[-2][1], pts[-1][1]], color=color, lw=lw, zorder=3)
            ap["arrowstyle"] = "-|>"
        self.ax.annotate("", xy=pts[-1], xytext=pts[-2], arrowprops=ap, zorder=4)
        if label:
            i = min(label_at, len(pts) - 2)
            mx, my = (pts[i][0] + pts[i + 1][0]) / 2, (pts[i][1] + pts[i + 1][1]) / 2
            self.label(mx + label_dx, my + label_dy, label, fs=fs, color=color)

    def save(self, path: str):
        self.fig.savefig(path, dpi=160, facecolor="white")
        plt.close(self.fig)
        for w in self.warnings:
            print("  WARN", w)
        print("saved", path)
