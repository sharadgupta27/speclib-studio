"""The spectral plot canvas: overlays one or more spectra (library curves,
or a raster pixel spectrum against its top library matches), with optional
continuum-removed/normalized display transforms.

Uses matplotlib (not pyqtgraph) so the plugin has no extra hard dependency
beyond what QGIS's own Python environment already ships. The Qt canvas
class is imported directly from ``backend_qtagg`` — the plugin never calls
``matplotlib.use()``, which would switch the process-wide backend under
every other plugin in the same QGIS session. Figure colours follow the
widget palette, so the plot matches QGIS's light or dark theme.
"""

from __future__ import annotations

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure

from ..core import processing
from ..core.models import Sample, Spectrum
from ..core.similarity import METRIC_LABELS, RankedMatch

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
# Distinct hues for overlaying several spectra of the *same* sample type.
_CYCLE = ["#00796b", "#d84315", "#3949ab", "#c0ca33", "#8e24aa", "#00acc1", "#6d4c41", "#e53935", "#43a047", "#fb8c00"]
_MATCH_COLORS = ["#e53935", "#fb8c00", "#fdd835", "#43a047", "#1e88e5", "#8e24aa", "#00897b"]

DISPLAY_MODES = ("raw", "continuum_removed", "normalized_max")
_Y_LABELS = {
    "raw": "Reflectance",
    "continuum_removed": "Continuum-removed reflectance",
    "normalized_max": "Reflectance / max",
}
_MAX_LEGEND = 12


def _transform(w, v, mode: str):
    if mode == "raw":
        return v
    if mode == "continuum_removed":
        return processing.continuum_removed(w, v)
    if mode == "normalized_max":
        return processing.normalize(v, method="max")
    raise ValueError(f"unknown display mode {mode!r}")


def format_score(metric: str, score: float) -> str:
    """``"SAM 3.21°"``-style text for a similarity score."""

    label, unit = METRIC_LABELS.get(metric, (metric, ""))
    short = {"spectral_angle_deg": "SAM", "correlation": "r", "rmse": "RMSE", "sid": "SID"}.get(metric, label)
    precision = 2 if metric == "spectral_angle_deg" else 3
    return f"{short} {score:.{precision}f}{unit}"


class SpectralCanvas(FigureCanvasQTAgg):
    def __init__(self, parent=None, figsize=(6, 4)):
        self.figure = Figure(figsize=figsize, layout="constrained")
        super().__init__(self.figure)
        self.setParent(parent)
        self._empty_state("Select one or more spectra to plot them here.")

    # -- theming ---------------------------------------------------------------
    def _colors(self) -> dict[str, str]:
        palette = self.palette()
        try:
            from qgis.PyQt.QtGui import QPalette

            window = palette.color(QPalette.ColorRole.Window)
            text = palette.color(QPalette.ColorRole.WindowText)
            muted = palette.color(QPalette.ColorRole.PlaceholderText) if hasattr(QPalette.ColorRole, "PlaceholderText") else text
            return {"bg": window.name(), "fg": text.name(), "muted": muted.name()}
        except Exception:  # noqa: BLE001 - theming must never break plotting
            return {"bg": "#ffffff", "fg": "#263238", "muted": "#9e9e9e"}

    def _axes(self):
        colors = self._colors()
        self.figure.clear()
        self.figure.set_facecolor(colors["bg"])
        ax = self.figure.add_subplot(111)
        ax.set_facecolor(colors["bg"])
        for spine in ax.spines.values():
            spine.set_color(colors["muted"])
        ax.tick_params(colors=colors["fg"], labelsize=8)
        ax.xaxis.label.set_color(colors["fg"])
        ax.yaxis.label.set_color(colors["fg"])
        ax.title.set_color(colors["fg"])
        return ax

    def _empty_state(self, message: str) -> None:
        ax = self._axes()
        ax.text(0.5, 0.5, message, ha="center", va="center", transform=ax.transAxes,
                color=self._colors()["muted"], fontsize=10, wrap=True)
        ax.set_xticks([])
        ax.set_yticks([])
        for spine in ax.spines.values():
            spine.set_visible(False)
        self.draw_idle()

    def _finish(self, ax, mode: str, title: str, value_type: str = "reflectance") -> None:
        colors = self._colors()
        ax.set_xlabel("Wavelength (nm)", fontsize=9)
        ylabel = _Y_LABELS[mode]
        if mode == "raw" and value_type != "reflectance":
            ylabel = value_type.title()
        ax.set_ylabel(ylabel, fontsize=9)
        ax.set_title(title, fontsize=9.5)
        ax.grid(alpha=0.25)
        handles, labels = ax.get_legend_handles_labels()
        if handles:
            legend = ax.legend(handles[:_MAX_LEGEND], labels[:_MAX_LEGEND], fontsize=7.5, loc="best", framealpha=0.85)
            legend.get_frame().set_facecolor(colors["bg"])
            for text in legend.get_texts():
                text.set_color(colors["fg"])
            if len(handles) > _MAX_LEGEND:
                ax.text(
                    0.99, 0.01, f"+{len(handles) - _MAX_LEGEND} more not in legend",
                    ha="right", va="bottom", transform=ax.transAxes, fontsize=7, color=colors["muted"],
                )
        self.draw_idle()

    # -- plots -------------------------------------------------------------------
    def plot_pairs(self, pairs: list[tuple[Sample, Spectrum]], mode: str = "raw") -> None:
        if not pairs:
            self._empty_state("Select one or more spectra to plot them here.")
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
            color = _SAMPLE_TYPE_COLORS.get(sample.sample_type, "#9e9e9e") if by_type else _CYCLE[i % len(_CYCLE)]
            ax.plot(w, y, label=sample.sample_code, color=color, linewidth=1.3, alpha=0.9)
        title = f"{len(pairs)} spectrum" if len(pairs) == 1 else f"{len(pairs)} spectra"
        if by_type:
            title += " · coloured by sample type"
        if skipped:
            title += f" · {skipped} not shown in this display mode"
        value_type = pairs[0][1].value_type
        self._finish(ax, mode, title, value_type)

    def plot_pixel_comparison(
        self, pixel_w, pixel_v, matches: list[RankedMatch], mode: str = "raw", metric: str = ""
    ) -> None:
        ax = self._axes()
        try:
            pixel_y = _transform(pixel_w, pixel_v, mode)
        except ValueError:
            pixel_y = pixel_v
        ax.plot(pixel_w, pixel_y, label="Clicked pixel", color=self._colors()["fg"], linewidth=2.2,
                linestyle="--", marker="o", markersize=3.5, zorder=10)

        for i, match in enumerate(matches[:7]):
            w, v = match.spectrum.as_arrays()
            try:
                y = _transform(w, v, mode)
            except ValueError:
                continue
            ax.plot(
                w, y,
                label=f"#{i + 1} {match.sample.sample_code} ({format_score(match.score.metric, match.score.score)})",
                color=_MATCH_COLORS[i % len(_MATCH_COLORS)], linewidth=1.2, alpha=0.85,
            )
        metric_name = METRIC_LABELS.get(metric, (metric, ""))[0]
        title = "Pixel vs. closest library spectra" + (f" · ranked by {metric_name}" if metric else "")
        if not matches:
            title = "Pixel spectrum · no comparable library spectra (check the wavelength overlap)"
        self._finish(ax, mode, title)
