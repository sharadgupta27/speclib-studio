"""The spectral plot canvas. It overlays library spectra, or a raster pixel
spectrum (with its window ±1σ envelope and any pinned pixels) against the
pixel's closest library matches.

What helps reading a spectrum:

- **Spectral regions**: VIS / NIR / SWIR-1 / SWIR-2 are labelled along the
  top. A visible-light colour strip runs along the bottom of the VIS range.
  The atmospheric water-vapour absorption bands (≈1.4 µm and ≈1.9 µm),
  where field and airborne spectra are unreliable, are hatched.
- **Hover readout**: a guide line follows the mouse and shows every
  plotted curve's value at that wavelength.
- **Display modes**: reflectance, continuum removed (Clark & Roush 1984),
  normalized by maximum, and first derivative (dR/dλ, which shows the red
  edge and absorption-feature shoulders).

matplotlib is used rather than pyqtgraph because QGIS's own Python always
ships it. The Qt canvas class is imported directly from ``backend_qtagg``.
The plugin never calls ``matplotlib.use()``, which would switch the
process-wide backend for every other plugin. Figure colours follow the
widget palette, so the plot matches QGIS's light or dark theme.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np
from matplotlib import transforms
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.collections import PolyCollection
from matplotlib.figure import Figure

from ..core import processing
from ..core.models import Sample, Spectrum
from ..core.similarity import METRIC_LABELS, RankedMatch

SAMPLE_TYPE_COLORS: dict[str, str] = {
    "soil": "#a1673f",
    "vegetation": "#2f9e44",
    "water": "#1c7ed6",
    "mineral": "#9c36b5",
    "rock": "#6b7280",
    "snow_ice": "#22b8cf",
    "urban": "#f08c00",
    "other": "#868e96",
}
_SAMPLE_TYPE_COLORS = SAMPLE_TYPE_COLORS  # backwards-compatible name
# Okabe-Ito-derived, colour-blind-safe cycle for overlaying spectra of one type.
CYCLE = ["#0072b2", "#d55e00", "#009e73", "#cc79a7", "#e69f00", "#56b4e9", "#8c564b", "#c0392b", "#7f8c8d", "#2c3e50"]
MATCH_COLORS = ["#e8590c", "#1971c2", "#2f9e44", "#ae3ec9", "#f59f00", "#0c8599", "#c2255c"]
PIN_COLORS = ["#7048e8", "#d6336c", "#0ca678", "#f76707", "#1098ad", "#5c940d"]
_CYCLE = CYCLE
_MATCH_COLORS = MATCH_COLORS

DISPLAY_MODES = ("raw", "continuum_removed", "normalized_max", "first_derivative")
_Y_LABELS = {
    "raw": "Reflectance",
    "continuum_removed": "Continuum-removed reflectance",
    "normalized_max": "Reflectance / max",
    "first_derivative": "dR/dλ (per µm)",
}
_MAX_LEGEND = 12
_MATCH_LABEL = re.compile(r"^#\d+ ")  # ranked library matches, e.g. "#1 veg-wheat (SAM 14.6°)"
_MAX_MATCHES_DRAWN = 5

# Spectral regions (nm) and atmospheric water-vapour absorption windows.
REGIONS = (("VIS", 400.0, 700.0), ("NIR", 700.0, 1300.0), ("SWIR-1", 1300.0, 1900.0), ("SWIR-2", 1900.0, 2500.0))
WATER_BANDS = ((1340.0, 1460.0), (1790.0, 1960.0))


def wavelength_to_rgb(nm: float) -> tuple[float, float, float]:
    """Approximate perceived colour of monochromatic light (Bruton 1996),
    with intensity falling off at the ends of the visible range."""

    if nm < 380 or nm > 750:
        return (0.5, 0.5, 0.5)
    if nm < 440:
        r, g, b = -(nm - 440) / 60.0, 0.0, 1.0
    elif nm < 490:
        r, g, b = 0.0, (nm - 440) / 50.0, 1.0
    elif nm < 510:
        r, g, b = 0.0, 1.0, -(nm - 510) / 20.0
    elif nm < 580:
        r, g, b = (nm - 510) / 70.0, 1.0, 0.0
    elif nm < 645:
        r, g, b = 1.0, -(nm - 645) / 65.0, 0.0
    else:
        r, g, b = 1.0, 0.0, 0.0
    if nm < 420:
        f = 0.3 + 0.7 * (nm - 380) / 40.0
    elif nm > 700:
        f = 0.3 + 0.7 * (750 - nm) / 50.0
    else:
        f = 1.0
    return (r * f, g * f, b * f)


def _transform(w, v, mode: str):
    if mode == "raw":
        return v
    if mode == "continuum_removed":
        return processing.continuum_removed(w, v)
    if mode == "normalized_max":
        return processing.normalize(v, method="max")
    if mode == "first_derivative":
        w = np.asarray(w, dtype=np.float64)
        v = np.asarray(v, dtype=np.float64)
        if w.size < 3:
            raise ValueError("a derivative needs at least 3 bands")
        return np.gradient(v, w) * 1000.0  # per µm reads better than per nm
    raise ValueError(f"unknown display mode {mode!r}")


def transform_values(w, v, mode: str):
    """Public wrapper of the display transform (used by CSV export)."""

    return _transform(w, v, mode)


def format_score(metric: str, score: float) -> str:
    """``"SAM 3.21°"``-style text for a similarity score."""

    label, unit = METRIC_LABELS.get(metric, (metric, ""))
    short = {"spectral_angle_deg": "SAM", "correlation": "r", "rmse": "RMSE", "sid": "SID"}.get(metric, label)
    precision = 2 if metric == "spectral_angle_deg" else 3
    return f"{short} {score:.{precision}f}{unit}"


@dataclass
class PlottedSeries:
    """One curve as drawn (after the display transform): for the hover
    readout and for exporting what is on screen."""

    label: str
    color: str
    w: np.ndarray
    y: np.ndarray


@dataclass
class PinnedSpectrum:
    label: str
    spectrum: Spectrum


class SpectralCanvas(FigureCanvasQTAgg):
    def __init__(self, parent=None, figsize=(6, 4)):
        self.figure = Figure(figsize=figsize, layout="constrained")
        super().__init__(self.figure)
        self.setParent(parent)
        self.show_regions = True
        self.series: list[PlottedSeries] = []
        self.mode = "raw"
        self._ax = None
        self._hover_line = None
        self._hover_text = None
        self._hover_dots = None
        self.mpl_connect("motion_notify_event", self._on_motion)
        self.mpl_connect("axes_leave_event", self._on_leave)
        self.mpl_connect("figure_leave_event", self._on_leave)
        self._empty_state("Select spectra in the table to plot them here,\nor use Pick pixel to read a spectrum from an image.")

    # -- theming ---------------------------------------------------------------
    def _colors(self) -> dict[str, str]:
        try:
            from qgis.PyQt.QtGui import QPalette
            from qgis.PyQt.QtWidgets import QApplication

            # matplotlib's Qt canvas installs its own white palette, so the
            # QGIS theme is read from the parent widget (or the application).
            parent = self.parentWidget()
            palette = parent.palette() if parent is not None else QApplication.palette()
            window = palette.color(QPalette.ColorRole.Base)
            text = palette.color(QPalette.ColorRole.WindowText)
            mid = palette.color(QPalette.ColorRole.Mid)
            dark = window.lightness() < 128
            return {
                "bg": window.name(),
                "fg": text.name(),
                "muted": mid.name() if not dark else "#8a94a6",
                "grid": "#ffffff" if dark else "#000000",
                "region": "#ffffff" if dark else "#0f172a",
                "dark": dark,
            }
        except Exception:  # noqa: BLE001 - theming must never break plotting
            return {"bg": "#ffffff", "fg": "#263238", "muted": "#9e9e9e", "grid": "#000000", "region": "#0f172a", "dark": False}

    def _axes(self):
        colors = self._colors()
        self.figure.clear()
        self._hover_line = self._hover_text = self._hover_dots = None
        self.series = []
        self.figure.set_facecolor(colors["bg"])
        ax = self.figure.add_subplot(111)
        ax.set_facecolor(colors["bg"])
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            ax.spines[side].set_color(colors["muted"])
        ax.tick_params(colors=colors["fg"], labelsize=8, length=3)
        ax.xaxis.label.set_color(colors["fg"])
        ax.yaxis.label.set_color(colors["fg"])
        ax.title.set_color(colors["fg"])
        self._ax = ax
        return ax

    def _empty_state(self, message: str) -> None:
        colors = self._colors()
        ax = self._axes()
        self._ax = None
        # A faint illustrative vegetation-like curve behind the message.
        x = np.linspace(0, 1, 200)
        y = 0.08 + 0.05 * np.exp(-((x - 0.08) / 0.03) ** 2) + 0.4 / (1 + np.exp(-(x - 0.16) / 0.012)) * np.exp(-((x - 0.16) / 0.9) ** 2)
        y -= 0.12 * np.exp(-((x - 0.47) / 0.03) ** 2) + 0.18 * np.exp(-((x - 0.73) / 0.04) ** 2)
        ax.plot(x, y, color=colors["muted"], alpha=0.25, linewidth=2.5)
        ax.text(0.5, 0.5, message, ha="center", va="center", transform=ax.transAxes,
                color=colors["fg"], alpha=0.75, fontsize=9.5, linespacing=1.6)
        ax.set_xticks([])
        ax.set_yticks([])
        for spine in ax.spines.values():
            spine.set_visible(False)
        self.draw_idle()

    def show_message(self, message: str) -> None:
        self._empty_state(message)

    # -- decorations --------------------------------------------------------------
    def _decorate_regions(self, ax) -> None:
        if not self.show_regions:
            return
        colors = self._colors()
        x0, x1 = ax.get_xlim()
        blend = transforms.blended_transform_factory(ax.transData, ax.transAxes)
        # alternate faint bands per region + label at the top
        for i, (name, lo, hi) in enumerate(REGIONS):
            if hi < x0 or lo > x1:
                continue
            if i % 2 == 1:
                ax.axvspan(max(lo, x0), min(hi, x1), color=colors["region"], alpha=0.035, linewidth=0, zorder=0)
            mid = (max(lo, x0) + min(hi, x1)) / 2.0
            if min(hi, x1) - max(lo, x0) > 0.06 * (x1 - x0):
                ax.text(mid, 0.985, name, transform=blend, ha="center", va="top", fontsize=7,
                        color=colors["fg"], alpha=0.45, zorder=1)
        for lo, hi in WATER_BANDS:
            if hi < x0 or lo > x1:
                continue
            ax.axvspan(max(lo, x0), min(hi, x1), facecolor="none", edgecolor=colors["muted"], hatch="////",
                       alpha=0.35, linewidth=0, zorder=0)
            if min(hi, x1) - max(lo, x0) > 0.03 * (x1 - x0):
                ax.text((max(lo, x0) + min(hi, x1)) / 2, 0.93, "H₂O", transform=blend, ha="center", va="top",
                        fontsize=6.5, color=colors["fg"], alpha=0.4, zorder=1)
        # visible-light colour strip along the bottom of the axes
        lo, hi = max(380.0, x0), min(750.0, x1)
        if hi > lo:
            edges = np.arange(lo, hi + 5.0, 5.0)
            polys = [[(a, 0.0), (b, 0.0), (b, 0.018), (a, 0.018)] for a, b in zip(edges[:-1], edges[1:])]
            strip = PolyCollection(polys, facecolors=[wavelength_to_rgb((a + b) / 2) for a, b in zip(edges[:-1], edges[1:])],
                                   edgecolors="none", transform=blend, alpha=0.85, zorder=1)
            ax.add_collection(strip, autolim=False)
        ax.set_xlim(x0, x1)

    def _finish(self, ax, mode: str, title: str, value_type: str = "reflectance") -> None:
        colors = self._colors()
        ax.set_xlabel("Wavelength (nm)", fontsize=8.5)
        ylabel = _Y_LABELS[mode]
        if mode == "raw" and value_type != "reflectance":
            ylabel = value_type.title()
        ax.set_ylabel(ylabel, fontsize=8.5)
        ax.set_title(title, fontsize=9, loc="left", pad=8)
        ax.grid(axis="both", color=colors["grid"], alpha=0.07, linewidth=0.8)
        ax.margins(x=0.01)
        if mode == "first_derivative":
            ax.axhline(0.0, color=colors["muted"], linewidth=0.8, alpha=0.6, zorder=1)
        self._decorate_regions(ax)
        self._legend(ax, colors)
        self.mode = mode
        self.draw_idle()

    # Below this figure height (inches), ranked-match entries ("#1 ...") are
    # left out of the legend: the "Closest library spectra" list under the
    # plot shows them with the same colour swatches, and a four-row legend
    # would otherwise take half of a short plot.
    COMPACT_LEGEND_HEIGHT_IN = 3.4

    def _compact_legend(self) -> bool:
        return self.figure.get_figheight() < self.COMPACT_LEGEND_HEIGHT_IN

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        args = getattr(self, "_legend_args", None)
        if args is None or self._compact_legend() == getattr(self, "_legend_compact", None):
            return
        old = getattr(self, "_legend_artist", None)
        try:
            if old is not None:
                old.remove()
            self._legend(*args)
            self.draw_idle()
        except Exception:  # noqa: BLE001 - a legend relayout must never break the plot
            pass

    def _legend(self, ax, colors) -> None:
        """Up to three entries sit inside the axes. More go below the axes in
        columns, so the legend never hides the curves. On a short plot the
        ranked matches are left to the match list (see
        ``COMPACT_LEGEND_HEIGHT_IN``)."""

        self._legend_args, self._legend_artist = (ax, colors), None
        self._legend_compact = self._compact_legend()
        handles, labels = ax.get_legend_handles_labels()
        if self._legend_compact and len(handles) > 3:
            kept = [(h, l) for h, l in zip(handles, labels) if not _MATCH_LABEL.match(l)]
            if kept:
                handles, labels = [h for h, _l in kept], [l for _h, l in kept]
        if not handles:
            return
        extra = len(handles) - _MAX_LEGEND
        handles, labels = handles[:_MAX_LEGEND], [l if len(l) <= 42 else l[:41] + "…" for l in labels[:_MAX_LEGEND]]
        if extra > 0:
            labels[-1] += f"  (+{extra} more)"
        legend = None
        if len(handles) > 3:
            width_in = self.figure.get_figwidth()
            ncols = 1 if width_in < 3.6 else (2 if width_in < 6.5 else 3)
            try:
                legend = self.figure.legend(handles, labels, loc="outside lower center", ncols=ncols, fontsize=7,
                                            frameon=False, handlelength=1.6, columnspacing=1.2)
            except (TypeError, ValueError):  # matplotlib < 3.7: no "outside" placement
                legend = None
        if legend is None:
            legend = ax.legend(handles, labels, fontsize=7, loc="best", framealpha=0.9, borderpad=0.5, handlelength=1.6)
            legend.get_frame().set_facecolor(colors["bg"])
            legend.get_frame().set_edgecolor(colors["muted"])
            legend.get_frame().set_linewidth(0.6)
        for text in legend.get_texts():
            text.set_color(colors["fg"])
        self._legend_artist = legend

    def _plot_series(self, ax, w, y, label: str, color: str, **kwargs) -> None:
        kwargs.setdefault("linewidth", 1.5)
        kwargs.setdefault("alpha", 0.95)
        kwargs.setdefault("solid_joinstyle", "round")
        ax.plot(w, y, label=label, color=color, **kwargs)
        self.series.append(PlottedSeries(label, color, np.asarray(w, float), np.asarray(y, float)))

    # -- plots -------------------------------------------------------------------
    def plot_pairs(self, pairs: list[tuple[Sample, Spectrum]], mode: str = "raw") -> None:
        if not pairs:
            self._empty_state("Select spectra in the table to plot them here,\nor use Pick pixel to read a spectrum from an image.")
            return
        ax = self._axes()
        types = {s.sample_type for s, _ in pairs}
        # One sample type selected: colour by spectrum so they can be told
        # apart. Several types: colour by type, the more useful grouping.
        by_type = len(types) > 1
        skipped = 0
        for i, (sample, spectrum) in enumerate(pairs):
            w, v = spectrum.as_arrays()
            try:
                y = _transform(w, v, mode)
            except ValueError:
                skipped += 1
                continue
            color = SAMPLE_TYPE_COLORS.get(sample.sample_type, "#868e96") if by_type else CYCLE[i % len(CYCLE)]
            self._plot_series(ax, w, y, sample.sample_code, color, linewidth=1.4 if len(pairs) > 6 else 1.7)
        title = f"{len(pairs)} spectrum" if len(pairs) == 1 else f"{len(pairs)} spectra"
        if by_type:
            title += " · coloured by sample type"
        if skipped:
            title += f" · {skipped} not shown in this display mode"
        self._finish(ax, mode, title, pairs[0][1].value_type)

    def plot_pixel_comparison(
        self,
        pixel_w,
        pixel_v,
        matches: list[RankedMatch],
        mode: str = "raw",
        metric: str = "",
        *,
        pixel_std=None,
        pixel_label: str = "Clicked pixel",
        pins: list[PinnedSpectrum] | None = None,
        n_matches: int = _MAX_MATCHES_DRAWN,
        title: str | None = None,
    ) -> None:
        colors = self._colors()
        ax = self._axes()
        pixel_w = np.asarray(pixel_w, dtype=np.float64)
        pixel_v = np.asarray(pixel_v, dtype=np.float64)
        try:
            pixel_y = _transform(pixel_w, pixel_v, mode)
        except ValueError:
            pixel_y = pixel_v
        if pixel_std is not None and mode == "raw" and len(pixel_std) == len(pixel_v):
            std = np.asarray(pixel_std, dtype=np.float64)
            ax.fill_between(pixel_w, pixel_v - std, pixel_v + std, color=colors["fg"], alpha=0.12, linewidth=0,
                            label="window ±1σ", zorder=8)
        for i, pin in enumerate(pins or []):
            w, v = pin.spectrum.as_arrays()
            try:
                y = _transform(w, v, mode)
            except ValueError:
                continue
            self._plot_series(ax, w, y, f"◆ {pin.label}", PIN_COLORS[i % len(PIN_COLORS)], linewidth=1.5,
                              linestyle=(0, (4, 2)), marker="o" if len(w) <= 30 else None, markersize=3, zorder=9)
        for i, match in enumerate(matches[:n_matches]):
            w, v = match.spectrum.as_arrays()
            try:
                y = _transform(w, v, mode)
            except ValueError:
                continue
            self._plot_series(
                ax, w, y,
                f"#{i + 1} {match.sample.sample_code} ({format_score(match.score.metric, match.score.score)})",
                MATCH_COLORS[i % len(MATCH_COLORS)], linewidth=2.0 if i == 0 else 1.2, alpha=0.95 if i == 0 else 0.75,
            )
        self._plot_series(ax, pixel_w, pixel_y, pixel_label, colors["fg"], linewidth=2.3, linestyle="-",
                          marker="o" if len(pixel_w) <= 40 else None, markersize=4, markerfacecolor=colors["bg"],
                          markeredgewidth=1.4, zorder=10)
        if title is None:
            short = {"spectral_angle_deg": "SAM", "correlation": "r", "rmse": "RMSE", "sid": "SID"}.get(metric, metric)
            title = "Pixel vs. closest library spectra" + (f" ({short})" if metric else "")
            if not matches:
                title = "Pixel spectrum"
        self._finish(ax, mode, title)

    # -- hover readout -------------------------------------------------------------
    def _on_motion(self, event) -> None:
        ax = self._ax
        if ax is None or event.inaxes is not ax or event.xdata is None or not self.series:
            self._on_leave(event)
            return
        x = float(event.xdata)
        colors = self._colors()
        rows, dots_x, dots_y, dot_colors = [], [], [], []
        for s in self.series[-8:][::-1]:
            if s.w.size < 2 or x < s.w[0] or x > s.w[-1]:
                continue
            y = float(np.interp(x, s.w, s.y))
            if not np.isfinite(y):
                continue
            label = s.label if len(s.label) <= 28 else s.label[:27] + "…"
            rows.append(f"{label}: {y:.4f}")
            dots_x.append(x)
            dots_y.append(y)
            dot_colors.append(s.color)
        if not rows:
            self._on_leave(event)
            return
        text = f"λ {x:.0f} nm\n" + "\n".join(rows)
        if self._hover_line is None:
            self._hover_line = ax.axvline(x, color=colors["fg"], linewidth=0.8, alpha=0.45, zorder=20)
            self._hover_dots = ax.scatter(dots_x, dots_y, s=22, c=dot_colors, edgecolors=colors["bg"], linewidths=1.0, zorder=21)
            self._hover_text = ax.text(
                0.01, 0.98, text, transform=ax.transAxes, ha="left", va="top", fontsize=7, color=colors["fg"],
                zorder=22, bbox=dict(boxstyle="round,pad=0.4", facecolor=colors["bg"], edgecolor=colors["muted"], alpha=0.92, linewidth=0.6),
            )
        else:
            self._hover_line.set_xdata([x, x])
            self._hover_dots.set_offsets(np.column_stack([dots_x, dots_y]))
            self._hover_dots.set_facecolors(dot_colors)
            self._hover_text.set_text(text)
            for artist in (self._hover_line, self._hover_dots, self._hover_text):
                artist.set_visible(True)
        # keep the box out of the way of the cursor
        xmin, xmax = ax.get_xlim()
        on_left = (x - xmin) / max(xmax - xmin, 1e-9) < 0.45
        self._hover_text.set_x(0.99 if on_left else 0.01)
        self._hover_text.set_ha("right" if on_left else "left")
        self.draw_idle()

    def _on_leave(self, _event=None) -> None:
        changed = False
        for artist in (self._hover_line, self._hover_dots, self._hover_text):
            if artist is not None and artist.get_visible():
                artist.set_visible(False)
                changed = True
        if changed:
            self.draw_idle()
