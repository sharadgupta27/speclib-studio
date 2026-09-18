"""The spectral plot canvas: overlays one or more spectra (library curves,
or a raster pixel spectrum against its top library matches), with optional
continuum-removed/normalized display transforms.

Uses matplotlib (not pyqtgraph) so the plugin has no extra hard dependency
beyond what QGIS's own Python environment already ships (mirrors the
approach in the sibling time_series_planner plugin).
"""

from __future__ import annotations

import matplotlib

matplotlib.use("QtAgg")

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure

from ..core import processing
from ..core.models import Sample, Spectrum
from ..core.similarity import RankedMatch

_SAMPLE_TYPE_COLORS: dict[str, str] = {
    "soil": "#8d6e63",
    "vegetation": "#2e7d32",
    "water": "#1565c0",
    "mineral": "#8e24aa",
    "rock": "#616161",
    "snow_ice": "#4fc3f7",
    "urban": "#f57f17",
    "other": "#9e9e9e",
}

DISPLAY_MODES = ("raw", "continuum_removed", "normalized_max")


def _transform(w, v, mode: str):
    if mode == "raw":
        return v
    if mode == "continuum_removed":
        return processing.continuum_removed(w, v)
    if mode == "normalized_max":
        return processing.normalize(v, method="max")
    raise ValueError(f"unknown display mode {mode!r}")


class SpectralCanvas(FigureCanvasQTAgg):
    def __init__(self, parent=None, figsize=(6, 4)):
        self.figure = Figure(figsize=figsize, tight_layout=True)
        super().__init__(self.figure)
        self.setParent(parent)
        self._empty_state("Select one or more spectra to plot them here.")

    def _axes(self):
        self.figure.clear()
        return self.figure.add_subplot(111)

    def _empty_state(self, message: str) -> None:
        ax = self._axes()
        ax.text(0.5, 0.5, message, ha="center", va="center", transform=ax.transAxes, color="#9e9e9e", fontsize=10)
        ax.set_xticks([])
        ax.set_yticks([])
        for spine in ax.spines.values():
            spine.set_visible(False)
        self.draw_idle()

    def _finish(self, ax, mode: str, title: str) -> None:
        ax.set_xlabel("Wavelength (nm)")
        ylabel = {"raw": "Value", "continuum_removed": "Continuum-removed reflectance", "normalized_max": "Normalized value"}[mode]
        ax.set_ylabel(ylabel)
        ax.set_title(title)
        ax.grid(alpha=0.3)
        handles, labels = ax.get_legend_handles_labels()
        if handles:
            shown = handles[:12], labels[:12]
            ax.legend(*shown, fontsize=8, loc="best")
            if len(handles) > 12:
                ax.text(
                    0.99, 0.01, f"+{len(handles) - 12} more not shown in legend",
                    ha="right", va="bottom", transform=ax.transAxes, fontsize=7, color="#757575",
                )
        self.draw_idle()

    def plot_pairs(self, pairs: list[tuple[Sample, Spectrum]], mode: str = "raw") -> None:
        if not pairs:
            self._empty_state("Select one or more spectra to plot them here.")
            return
        ax = self._axes()
        for sample, spectrum in pairs:
            w, v = spectrum.as_arrays()
            try:
                y = _transform(w, v, mode)
            except ValueError:
                continue
            color = _SAMPLE_TYPE_COLORS.get(sample.sample_type, "#9e9e9e")
            ax.plot(w, y, label=sample.sample_code, color=color, linewidth=1.4, alpha=0.85)
        self._finish(ax, mode, f"{len(pairs)} spectrum/spectra")

    def plot_pixel_comparison(
        self, pixel_w, pixel_v, matches: list[RankedMatch], mode: str = "raw", metric_label: str = ""
    ) -> None:
        ax = self._axes()
        try:
            pixel_y = _transform(pixel_w, pixel_v, mode)
        except ValueError:
            pixel_y = pixel_v
        ax.plot(pixel_w, pixel_y, label="Pixel spectrum", color="black", linewidth=2.2, linestyle="--", zorder=10)

        cmap_colors = ["#e53935", "#fb8c00", "#fdd835", "#43a047", "#1e88e5", "#8e24aa", "#00897b"]
        for i, match in enumerate(matches[:7]):
            w, v = match.spectrum.as_arrays()
            try:
                y = _transform(w, v, mode)
            except ValueError:
                continue
            score_text = f"{match.score.score:.2f}"
            ax.plot(
                w,
                y,
                label=f"#{i + 1} {match.sample.sample_code} ({score_text})",
                color=cmap_colors[i % len(cmap_colors)],
                linewidth=1.2,
                alpha=0.8,
            )
        title = "Pixel vs. library matches" + (f"  ·  ranked by {metric_label}" if metric_label else "")
        self._finish(ax, mode, title)
