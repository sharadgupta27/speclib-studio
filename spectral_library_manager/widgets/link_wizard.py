"""The 3-step "Link Spectra to Layer" wizard from the plan's UI sketches:
choose a vector layer + key field, preview the sample-code match, confirm
and save."""

from __future__ import annotations

from qgis.core import QgsMapLayerProxyModel
from qgis.gui import QgsFieldComboBox, QgsMapLayerComboBox
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWizard,
    QWizardPage,
)

from ..core.models import Sample
from ..gis.linkage import LinkPreview, preview_links


class _ChooseLayerPage(QWizardPage):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTitle("1. Choose vector layer and key field")
        self.setSubTitle("Pick the layer whose features you want to link spectra to, and the field that holds each sample's code.")
        layout = QVBoxLayout(self)

        layout.addWidget(QLabel("Vector layer"))
        self.layer_combo = QgsMapLayerComboBox()
        self.layer_combo.setFilters(QgsMapLayerProxyModel.Filter.VectorLayer)
        layout.addWidget(self.layer_combo)

        layout.addWidget(QLabel("Key field (holds the sample code)"))
        self.field_combo = QgsFieldComboBox()
        self.field_combo.setLayer(self.layer_combo.currentLayer())
        self.layer_combo.layerChanged.connect(self.field_combo.setLayer)
        layout.addWidget(self.field_combo)

        self.case_sensitive_check = QCheckBox("Case-sensitive matching")
        layout.addWidget(self.case_sensitive_check)

        self.registerField("layer", self.layer_combo)
        self.registerField("field_name", self.field_combo)

    def isComplete(self) -> bool:
        return self.layer_combo.currentLayer() is not None and bool(self.field_combo.currentField())


class _PreviewPage(QWizardPage):
    def __init__(self, samples: list[Sample], choose_page: _ChooseLayerPage, parent=None):
        super().__init__(parent)
        self.setTitle("2. Preview the match")
        self.setSubTitle("Sample codes are matched to the key field by exact string equality.")
        self._samples = samples
        self._choose_page = choose_page
        self.preview: LinkPreview | None = None

        layout = QVBoxLayout(self)
        self.summary_label = QLabel("")
        layout.addWidget(self.summary_label)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Sample code", "Matched?"])
        layout.addWidget(self.table)

    def initializePage(self) -> None:
        layer = self._choose_page.layer_combo.currentLayer()
        field_name = self._choose_page.field_combo.currentField()
        case_sensitive = self._choose_page.case_sensitive_check.isChecked()
        self.preview = preview_links(self._samples, layer, field_name, case_sensitive)

        self.table.setRowCount(len(self.preview.rows))
        for row, r in enumerate(self.preview.rows):
            self.table.setItem(row, 0, QTableWidgetItem(r.sample_code))
            self.table.setItem(row, 1, QTableWidgetItem("Yes" if r.matched_fid is not None else "No match"))
        self.summary_label.setText(
            f"{self.preview.n_matched} matched, {self.preview.n_unmatched} unmatched out of {len(self.preview.rows)} sample(s)."
        )


class _ConfirmPage(QWizardPage):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTitle("3. Confirm and save")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Matched samples will be linked to their feature. This can be changed later."))
        self.populate_location_check = QCheckBox("Also fill sample longitude/latitude from the feature centroid")
        self.populate_location_check.setChecked(True)
        layout.addWidget(self.populate_location_check)


class LinkSpectraWizard(QWizard):
    def __init__(self, samples: list[Sample], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Link spectra to layer")
        self.setOption(QWizard.WizardOption.NoBackButtonOnStartPage, True)

        self.choose_page = _ChooseLayerPage()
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
