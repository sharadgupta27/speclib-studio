"""Raster settings: tells the plugin how to read spectra from one layer.

With it, any image the plugin cannot fully interpret on its own can still
be used. The dialog sets:

- **Band wavelengths**: the file's own metadata (when it has any), a
  sensor profile whose band count matches, or values typed per band
  (``Custom``).
- **Bands used**: switch off noisy or irrelevant bands. Alpha bands and
  ENVI bad bands are shown but always excluded.
- **Reflectance scaling**: automatic (documented by the file or product
  id, or inferred from the value range), or a manual factor and offset,
  with presets for common products.

The result is a :class:`gis.pixel_extraction.RasterSettings`. The dock
stores it as layer custom properties, so it is saved with the project.
"""

from __future__ import annotations

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
)

from ..core.models import SensorProfile
from . import theme

_AUTO, _SENSOR, _CUSTOM = "auto", "sensor", "custom"
_COLUMNS = ("Use", "Band", "Name", "Center (nm)", "FWHM (nm)")
SCALE_PRESETS = (
    ("÷ 10000: Sentinel-2, HLS, most Level-2 products", 1e-4, 0.0),
    ("(DN − 1000) ÷ 10000: Sentinel-2 L2A, baseline 04.00 and later", 1e-4, -0.1),
    ("× 0.0000275 − 0.2: Landsat Collection-2 Level-2", 2.75e-5, -0.2),
    ("÷ 100: percent reflectance", 1e-2, 0.0),
    ("÷ 255: 8-bit image", 1.0 / 255.0, 0.0),
    ("× 1: values are already reflectance", 1.0, 0.0),
)


class RasterSettingsDialog(QDialog):
    def __init__(self, layer_name: str, inspection, settings, sensors: list[SensorProfile], parent=None, prompt: str = ""):
        """``inspection`` is a :class:`gis.pixel_extraction.LayerInspection`,
        ``settings`` the layer's current :class:`RasterSettings`, and
        ``sensors`` every sensor profile (built-in + custom)."""

        super().__init__(parent)
        self.setWindowTitle(f"Raster settings: {layer_name}")
        theme.apply_stylesheet(self)
        from .help_assistant import install_context_help

        install_context_help(self, "raster_settings")
        self.resize(640, 640)
        self._inspection = inspection
        self._settings = settings
        self._sensors = {s.key: s for s in sensors}
        self._spectral = list(inspection.spectral_bands)
        self._loading = False

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        if prompt:
            banner = QLabel(prompt)
            banner.setObjectName("NoticeBanner")
            banner.setWordWrap(True)
            layout.addWidget(banner)

        desc = inspection.desc
        facts = QLabel(
            f"<b>{layer_name}</b><br><span>{inspection.driver} · {desc.data_type} · {len(desc.bands)} "
            f"band{'s' if len(desc.bands) != 1 else ''}"
            + (f" · {len(inspection.auto_excluded)} excluded automatically" if inspection.auto_excluded else "")
            + "</span>"
        )
        facts.setObjectName("FactsLabel")
        facts.setWordWrap(True)
        layout.addWidget(facts)

        # -- wavelengths --------------------------------------------------------
        wl_box = QGroupBox("Band wavelengths")
        wl_layout = QVBoxLayout(wl_box)
        row = QHBoxLayout()
        row.addWidget(QLabel("Take them from"))
        self.source_combo = QComboBox()
        auto = inspection.auto_wavelengths
        if auto is not None:
            self.source_combo.addItem(theme.icon("info"), f"The file itself: {auto.source}", (_AUTO, None))
        n = len(self._spectral)
        matching = [s for s in sensors if s.n_bands == n]
        for s in matching:
            self.source_combo.addItem(theme.icon("sensor"), f"Sensor: {s.label}", (_SENSOR, s.key))
        self.source_combo.addItem(theme.icon("table"), "Custom: type each band's wavelength below", (_CUSTOM, None))
        row.addWidget(self.source_combo, stretch=1)
        wl_layout.addLayout(row)
        self.source_hint = QLabel("")
        self.source_hint.setObjectName("FieldHint")
        self.source_hint.setWordWrap(True)
        wl_layout.addWidget(self.source_hint)
        if not matching and auto is None:
            self.source_hint.setText(
                f"No built-in sensor has {n} bands. Type the band centres below (FWHM is optional; with it, "
                "library spectra are convolved to these bands for comparison), or define a reusable sensor in "
                "Tools ▸ Sensor profiles."
            )

        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        for col in (0, 1, 3, 4):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        wl_layout.addWidget(self.table, stretch=1)
        bulk = QHBoxLayout()
        self.all_on = QPushButton("Use all")
        self.all_off_water = QPushButton("Switch off water-vapour bands")
        self.all_off_water.setToolTip("Switches off bands centred in the 1340–1460 nm and 1790–1960 nm atmospheric absorption windows")
        bulk.addWidget(self.all_on)
        bulk.addWidget(self.all_off_water)
        bulk.addStretch(1)
        self.table_hint = QLabel("")
        self.table_hint.setObjectName("FieldHint")
        bulk.addWidget(self.table_hint)
        wl_layout.addLayout(bulk)
        layout.addWidget(wl_box, stretch=1)

        # -- scaling --------------------------------------------------------------
        sc_box = QGroupBox("Reflectance scaling")
        sc_layout = QVBoxLayout(sc_box)
        mode_row = QHBoxLayout()
        self.scale_mode = QComboBox()
        self.scale_mode.addItem("Automatic", "auto")
        self.scale_mode.addItem("Manual", "manual")
        mode_row.addWidget(self.scale_mode)
        self.auto_scale_label = QLabel(self._describe_auto_scaling())
        self.auto_scale_label.setWordWrap(True)
        mode_row.addWidget(self.auto_scale_label, stretch=1)
        sc_layout.addLayout(mode_row)
        manual = QFrame()
        form = QFormLayout(manual)
        form.setContentsMargins(0, 0, 0, 0)
        factor_row = QHBoxLayout()
        self.factor_spin = QDoubleSpinBox()
        self.factor_spin.setDecimals(8)
        self.factor_spin.setRange(1e-8, 1e6)
        self.factor_spin.setValue(1.0)
        self.factor_spin.setToolTip("reflectance = value × factor + offset")
        factor_row.addWidget(self.factor_spin, stretch=1)
        form.addRow("Factor", factor_row)
        # Presets stay usable in Automatic mode: choosing one switches to Manual.
        presets = QToolButton()
        presets.setText("Presets")
        presets.setToolTip("Published scalings of common products: choosing one switches to Manual")
        presets.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(presets)
        for label, f, o in SCALE_PRESETS:
            menu.addAction(label, lambda _c=False, f=f, o=o: self._apply_preset(f, o))
        presets.setMenu(menu)
        mode_row.addWidget(presets)
        self.offset_spin = QDoubleSpinBox()
        self.offset_spin.setDecimals(6)
        self.offset_spin.setRange(-1e6, 1e6)
        self.offset_spin.setSingleStep(0.01)
        form.addRow("Offset", self.offset_spin)
        self.manual_frame = manual
        sc_layout.addWidget(manual)
        layout.addWidget(sc_box)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.reset_button = QPushButton(theme.icon("refresh"), "Reset to automatic")
        self.reset_button.setToolTip("Forget every setting for this layer")
        buttons.addButton(self.reset_button, QDialogButtonBox.ButtonRole.ResetRole)
        self.save_button = QPushButton(theme.icon("save-white"), "Save settings")
        self.save_button.setObjectName("PrimaryButton")
        self.save_button.setDefault(True)
        buttons.addButton(self.save_button, QDialogButtonBox.ButtonRole.AcceptRole)
        self.save_button.clicked.connect(self._on_save)
        self.reset_button.clicked.connect(self._on_reset)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.source_combo.currentIndexChanged.connect(self._on_source_changed)
        self.scale_mode.currentIndexChanged.connect(self._sync_scale_mode)
        self.table.itemChanged.connect(self._on_item_changed)
        self.all_on.clicked.connect(lambda: self._set_all(True))
        self.all_off_water.clicked.connect(self._switch_off_water)
        self._result = None
        self._load(settings)

    # -- loading --------------------------------------------------------------------
    def _load(self, settings) -> None:
        if settings.centers_nm and len(settings.centers_nm) == len(self._spectral):
            idx = self._find_source(_CUSTOM, None)
        elif settings.sensor_key and settings.sensor_key in self._sensors:
            idx = self._find_source(_SENSOR, settings.sensor_key)
        else:
            idx = 0
        self.source_combo.setCurrentIndex(max(idx, 0))
        self._fill_table(settings)
        if settings.scale_factor is not None:
            self.scale_mode.setCurrentIndex(1)
            self.factor_spin.setValue(float(settings.scale_factor))
            self.offset_spin.setValue(float(settings.scale_offset or 0.0))
        else:
            self.scale_mode.setCurrentIndex(0)
            s = self._inspection.auto_scaling
            self.factor_spin.setValue(s.factor)
            self.offset_spin.setValue(s.offset)
        self._sync_scale_mode()

    def _find_source(self, kind: str, key) -> int:
        for i in range(self.source_combo.count()):
            k, sk = self.source_combo.itemData(i)
            if k == kind and (key is None or sk == key):
                return i
        return -1

    def _current_source(self):
        return self.source_combo.currentData() or (_CUSTOM, None)

    def _source_values(self, kind, key, settings=None):
        n = len(self._spectral)
        if kind == _AUTO and self._inspection.auto_wavelengths is not None:
            a = self._inspection.auto_wavelengths
            return list(a.centers_nm), list(a.fwhms_nm) if a.fwhms_nm else [None] * n
        if kind == _SENSOR and key in self._sensors:
            s = self._sensors[key]
            return list(s.centers_nm), list(s.fwhms_nm)
        if settings is not None and settings.centers_nm and len(settings.centers_nm) == n:
            fw = settings.fwhms_nm if settings.fwhms_nm and len(settings.fwhms_nm) == n else [None] * n
            return list(settings.centers_nm), list(fw)
        return [None] * n, [None] * n

    def _fill_table(self, settings=None) -> None:
        self._loading = True
        kind, key = self._current_source()
        centers, fwhms = self._source_values(kind, key, settings)
        excluded_user = set((settings or self._settings).excluded_bands)
        desc = self._inspection.desc
        rows = [b.number for b in desc.bands]
        self.table.setRowCount(len(rows))
        spectral_index = {b: i for i, b in enumerate(self._spectral)}
        editable = kind == _CUSTOM
        sensor_names = list(self._sensors[key].band_names) if kind == _SENSOR and key in self._sensors else None
        for r, number in enumerate(rows):
            band = desc.bands[number - 1]
            use = QTableWidgetItem()
            auto_reason = self._inspection.auto_excluded.get(number)
            if auto_reason:
                use.setFlags(Qt.ItemFlag.ItemIsEnabled)
                use.setCheckState(Qt.CheckState.Unchecked)
                use.setToolTip(f"Always excluded: {auto_reason}")
            else:
                use.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
                use.setCheckState(Qt.CheckState.Unchecked if number in excluded_user else Qt.CheckState.Checked)
            self.table.setItem(r, 0, use)
            self.table.setItem(r, 1, self._readonly(str(number)))
            i = spectral_index.get(number)
            name = band.description or band.name.split(":", 1)[-1].strip()
            if sensor_names is not None and i is not None:
                name = sensor_names[i]
            self.table.setItem(r, 2, self._readonly(name or f"Band {number}"))
            for col, values in ((3, centers), (4, fwhms)):
                value = values[i] if i is not None and i < len(values) else None
                item = QTableWidgetItem("" if value is None else f"{value:g}")
                if editable and i is not None:
                    item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEditable)
                else:
                    item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                if auto_reason:
                    item.setForeground(QColor("#9e9e9e"))
                self.table.setItem(r, col, item)
        self._loading = False
        self._update_table_hint()

    @staticmethod
    def _readonly(text: str) -> QTableWidgetItem:
        item = QTableWidgetItem(text)
        item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        return item

    # -- reactions ----------------------------------------------------------------
    def _on_source_changed(self, _i: int) -> None:
        kind, key = self._current_source()
        if kind == _CUSTOM:
            # keep whatever is in the table as a starting point for editing
            centers = [self._cell_float(r, 3) for r in self._spectral_rows()]
            fwhms = [self._cell_float(r, 4) for r in self._spectral_rows()]
            self._fill_table()
            for r, c, f in zip(self._spectral_rows(), centers, fwhms):
                self._loading = True
                self.table.item(r, 3).setText("" if c is None else f"{c:g}")
                self.table.item(r, 4).setText("" if f is None else f"{f:g}")
                self._loading = False
            self.source_hint.setText("Double-click a cell to type a band centre (and, optionally, its FWHM) in nanometres.")
        else:
            self._fill_table()
            self.source_hint.setText("")
        self._update_table_hint()

    def _on_item_changed(self, _item) -> None:
        if not self._loading:
            self._update_table_hint()

    def _spectral_rows(self) -> list[int]:
        index = {b.number: r for r, b in enumerate(self._inspection.desc.bands)}
        return [index[b] for b in self._spectral]

    def _cell_float(self, row: int, col: int):
        item = self.table.item(row, col)
        try:
            value = float(item.text()) if item is not None and item.text().strip() else None
        except ValueError:
            return None
        return value if value is not None and value > 0 else None

    def _set_all(self, on: bool) -> None:
        for r in self._spectral_rows():
            self.table.item(r, 0).setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)

    def _switch_off_water(self) -> None:
        for r in self._spectral_rows():
            c = self._cell_float(r, 3)
            if c is not None and (1340.0 <= c <= 1460.0 or 1790.0 <= c <= 1960.0):
                self.table.item(r, 0).setCheckState(Qt.CheckState.Unchecked)

    def _update_table_hint(self) -> None:
        rows = self._spectral_rows()
        used = sum(1 for r in rows if self.table.item(r, 0) and self.table.item(r, 0).checkState() == Qt.CheckState.Checked)
        missing = sum(1 for r in rows if self._cell_float(r, 3) is None)
        text = f"{used} of {len(rows)} spectral bands used"
        if missing:
            text += f" · {missing} without a wavelength"
        self.table_hint.setText(text)

    def _describe_auto_scaling(self) -> str:
        s = self._inspection.auto_scaling
        if s.is_identity:
            return f"<span>Values are used as they are: {s.note or 'no scaling needed'}.</span>"
        return f"<span>{s.note or 'scaled'}{'' if s.confident else ' <i>(a guess from the value range: check it)</i>'}.</span>"

    def _sync_scale_mode(self, *_args) -> None:
        manual = self.scale_mode.currentData() == "manual"
        self.manual_frame.setEnabled(manual)
        self.auto_scale_label.setEnabled(not manual)

    def _apply_preset(self, factor: float, offset: float) -> None:
        self.scale_mode.setCurrentIndex(1)
        self.factor_spin.setValue(factor)
        self.offset_spin.setValue(offset)

    # -- results ------------------------------------------------------------------
    def _collect(self):
        from ..gis.pixel_extraction import RasterSettings

        kind, key = self._current_source()
        rows = self._spectral_rows()
        result = RasterSettings()
        if kind == _SENSOR:
            result.sensor_key = key
        elif kind == _CUSTOM:
            centers = [self._cell_float(r, 3) for r in rows]
            if any(c is None for c in centers):
                raise ValueError("every spectral band needs a centre wavelength (or switch to a sensor profile)")
            if len(set(centers)) != len(centers):
                raise ValueError("two bands have the same centre wavelength")
            fwhms = [self._cell_float(r, 4) for r in rows]
            result.centers_nm = [float(c) for c in centers]
            result.fwhms_nm = [float(f) for f in fwhms] if all(f is not None for f in fwhms) else None
        result.excluded_bands = [
            self._spectral[i] for i, r in enumerate(rows) if self.table.item(r, 0).checkState() != Qt.CheckState.Checked
        ]
        if len(rows) - len(result.excluded_bands) < 2:
            raise ValueError("keep at least 2 bands switched on")
        if self.scale_mode.currentData() == "manual":
            result.scale_factor = float(self.factor_spin.value())
            result.scale_offset = float(self.offset_spin.value())
        return result

    def _on_save(self) -> None:
        try:
            self._result = self._collect()
        except ValueError as exc:
            self.table_hint.setText(f"<span style='color:#c62828'>⚠ {exc}</span>")
            return
        self.accept()

    def _on_reset(self) -> None:
        from ..gis.pixel_extraction import RasterSettings

        self._result = RasterSettings()
        self.accept()

    def result_settings(self):
        return self._result
