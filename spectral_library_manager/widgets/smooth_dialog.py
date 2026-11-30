"""One small dialog for Savitzky-Golay smoothing parameters (replacing two
chained input prompts), with the constraints enforced by the controls
themselves: an odd window that is longer than the polynomial order."""

from __future__ import annotations

from qgis.PyQt.QtWidgets import QDialog, QDialogButtonBox, QFormLayout, QLabel, QSpinBox, QVBoxLayout

from . import theme


class SmoothDialog(QDialog):
    def __init__(self, n_spectra: int, median_step_nm: float | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Smooth spectra (Savitzky–Golay)")
        theme.apply_stylesheet(self)
        from .help_assistant import install_context_help

        install_context_help(self, "smoothing")

        layout = QVBoxLayout(self)
        intro = QLabel(
            f"Fits a local polynomial in a moving window to each of the {n_spectra} selected spectra, "
            "reducing noise while keeping absorption-feature shape. Smoothed copies are saved as new spectra."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QFormLayout()
        self.window_spin = QSpinBox()
        self.window_spin.setRange(3, 501)
        self.window_spin.setSingleStep(2)
        self.window_spin.setValue(11)
        self.window_spin.setSuffix(" bands")
        self.window_spin.setToolTip("Number of neighbouring bands in each fit (always odd). Larger = smoother.")
        form.addRow("Window length", self.window_spin)
        self.order_spin = QSpinBox()
        self.order_spin.setRange(1, 6)
        self.order_spin.setValue(2)
        self.order_spin.setToolTip("Degree of the fitted polynomial. 2–3 preserves peaks and dips well.")
        form.addRow("Polynomial order", self.order_spin)
        layout.addLayout(form)

        self.hint = QLabel("")
        self.hint.setObjectName("FieldHint")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self._median_step = median_step_nm

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Smooth")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.window_spin.valueChanged.connect(self._sync)
        self.order_spin.valueChanged.connect(self._sync)
        self._sync()

    def _sync(self, *_args) -> None:
        window = self.window_spin.value()
        if window % 2 == 0:  # typed in by hand
            self.window_spin.setValue(window + 1)
            return
        # polyorder must be < window length
        self.order_spin.setMaximum(min(6, window - 1))
        text = ""
        if self._median_step:
            text = f"≈ {window * self._median_step:.0f} nm wide at this data's typical {self._median_step:g} nm band spacing."
        self.hint.setText(text)

    def window_length(self) -> int:
        return self.window_spin.value()

    def polyorder(self) -> int:
        return self.order_spin.value()
