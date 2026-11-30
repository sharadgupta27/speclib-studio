"""The 3-step "Link spectra to layer" wizard: choose a vector layer + key
field (the field that best matches the sample codes is pre-selected),
preview the match, confirm and save."""

from __future__ import annotations

from qgis.core import QgsMapLayerProxyModel
from qgis.gui import QgsFieldComboBox, QgsMapLayerComboBox
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWizard,
    QWizardPage,
)

from ..core.models import Sample
from ..gis.linkage import LinkPreview, candidate_key_fields, normalize_key, preview_links
from . import theme

_MATCH_FILL = QColor("#c8e6c9")
_NO_MATCH_FILL = QColor("#ffe0b2")
_CELL_TEXT = QColor("#263238")


def best_key_field(samples: list[Sample], layer) -> tuple[str | None, int]:
    """The field whose values match the most sample codes (case-insensitive),
    and that match count. Scans each candidate field once."""

    codes = {normalize_key(s.sample_code) for s in samples} - {None}
    best, best_n = None, 0
    fields = candidate_key_fields(layer)
    if not fields or not codes:
        return (fields[0] if fields else None), 0
    values: dict[str, set] = {f: set() for f in fields}
    for feature in layer.getFeatures():
        for f in fields:
            key = normalize_key(feature[f])
            if key is not None:
                values[f].add(key)
    for f in fields:
        n = len(codes & values[f])
        if n > best_n:
            best, best_n = f, n
    return (best or fields[0]), best_n


class _ChooseLayerPage(QWizardPage):
    def __init__(self, samples: list[Sample], parent=None):
        super().__init__(parent)
        self._samples = samples
        self.setTitle("1. Choose the layer and the field holding sample codes")
        self.setSubTitle(
            "Pick the vector layer (plots, points, fields…) whose features the spectra belong to. "
            "The field that matches the most sample codes is selected for you."
        )
        layout = QVBoxLayout(self)

        layout.addWidget(QLabel("Vector layer"))
        self.layer_combo = QgsMapLayerComboBox()
        self.layer_combo.setFilters(QgsMapLayerProxyModel.Filter.VectorLayer)
        layout.addWidget(self.layer_combo)

        layout.addWidget(QLabel("Key field (holds each sample's code)"))
        self.field_combo = QgsFieldComboBox()
        layout.addWidget(self.field_combo)

        self.match_hint = QLabel("")
        self.match_hint.setObjectName("FieldHint")
        self.match_hint.setWordWrap(True)
        layout.addWidget(self.match_hint)

        self.case_sensitive_check = QCheckBox("Case-sensitive matching")
        self.case_sensitive_check.setToolTip("Off: “Plot_07” matches “plot_07”")
        layout.addWidget(self.case_sensitive_check)
        layout.addStretch(1)

        self.layer_combo.layerChanged.connect(self._on_layer_changed)
        self.field_combo.fieldChanged.connect(lambda _f: self.completeChanged.emit())
        self._on_layer_changed(self.layer_combo.currentLayer())

    def _on_layer_changed(self, layer) -> None:
        self.field_combo.setLayer(layer)
        if layer is not None:
            field, n = best_key_field(self._samples, layer)
            if field:
                self.field_combo.setField(field)
            self.match_hint.setText(
                f"“{field}” matches {n} of {len(self._samples)} sample codes." if n
                else "No field matches any sample code exactly: pick the key field by hand."
            )
        else:
            self.match_hint.setText("Add a vector layer to the project first.")
        self.completeChanged.emit()

    def isComplete(self) -> bool:
        return self.layer_combo.currentLayer() is not None and bool(self.field_combo.currentField())


class _PreviewPage(QWizardPage):
    def __init__(self, samples: list[Sample], choose_page: _ChooseLayerPage, parent=None):
        super().__init__(parent)
        self.setTitle("2. Check the match")
        self.setSubTitle("Green rows will be linked. Orange rows have no feature with that code and are left as they are.")
        self._samples = samples
        self._choose_page = choose_page
        self.preview: LinkPreview | None = None

        layout = QVBoxLayout(self)
        self.summary_label = QLabel("")
        layout.addWidget(self.summary_label)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Sample code", "Feature"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        layout.addWidget(self.table)

    def initializePage(self) -> None:
        layer = self._choose_page.layer_combo.currentLayer()
        field_name = self._choose_page.field_combo.currentField()
        case_sensitive = self._choose_page.case_sensitive_check.isChecked()
        self.preview = preview_links(self._samples, layer, field_name, case_sensitive)

        rows = sorted(self.preview.rows, key=lambda r: (r.matched_fid is None, r.sample_code))
        self.table.setRowCount(len(rows))
        for row, r in enumerate(rows):
            matched = r.matched_fid is not None
            cells = [QTableWidgetItem(r.sample_code), QTableWidgetItem(f"#{r.matched_fid}" if matched else "no match")]
            for col, item in enumerate(cells):
                item.setBackground(_MATCH_FILL if matched else _NO_MATCH_FILL)
                item.setForeground(_CELL_TEXT)
                self.table.setItem(row, col, item)
        self.summary_label.setText(
            f"<b>{self.preview.n_matched}</b> of {len(self.preview.rows)} sample(s) match a feature "
            f"in “{layer.name()}” (field “{field_name}”)."
        )
        self.completeChanged.emit()

    def isComplete(self) -> bool:
        return self.preview is not None and self.preview.n_matched > 0


class _ConfirmPage(QWizardPage):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTitle("3. Save the links")
        self.setSubTitle("Links can be changed later by running this wizard again.")
        layout = QVBoxLayout(self)
        self.populate_location_check = QCheckBox("Also set each sample's location from its feature")
        self.populate_location_check.setToolTip(
            "Stores a point on the feature's surface (as WGS 84 longitude/latitude), so the samples can be "
            "shown on the map and exported with coordinates."
        )
        self.populate_location_check.setChecked(True)
        layout.addWidget(self.populate_location_check)
        layout.addStretch(1)


class LinkSpectraWizard(QWizard):
    def __init__(self, samples: list[Sample], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Link spectra to layer features")
        theme.apply_stylesheet(self)
        from .help_assistant import install_context_help

        install_context_help(self, "link_features")
        self.setOption(QWizard.WizardOption.NoBackButtonOnStartPage, True)
        self.resize(560, 480)

        self.choose_page = _ChooseLayerPage(samples)
        self.preview_page = _PreviewPage(samples, self.choose_page)
        self.confirm_page = _ConfirmPage()
        self.addPage(self.choose_page)
        self.addPage(self.preview_page)
        self.addPage(self.confirm_page)

    def result_layer(self):
        return self.choose_page.layer_combo.currentLayer()

    def result_field_name(self) -> str:
        return self.choose_page.field_combo.currentField()

    def result_preview(self) -> LinkPreview | None:
        return self.preview_page.preview

    def result_populate_location(self) -> bool:
        return self.confirm_page.populate_location_check.isChecked()
