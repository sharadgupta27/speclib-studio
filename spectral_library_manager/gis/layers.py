"""Materializes sample locations as a real QGIS point layer, styled by
sample type, so a spectral library can be browsed spatially like any other
QGIS layer — not just through the dock's table.

Geometry is serialized to GeoJSON with the pure :func:`core.exporters.samples_to_geojson_dict`
(unit tested without QGIS) and then loaded through OGR, matching the same
testable-core / thin-QGIS-wrapper split used throughout this plugin.
"""

from __future__ import annotations

import json
import os
import tempfile
import uuid

from qgis.core import (
    QgsCategorizedSymbolRenderer,
    QgsProject,
    QgsRendererCategory,
    QgsSymbol,
    QgsVectorLayer,
)

from ..core.exporters import samples_to_geojson_dict
from ..core.models import SAMPLE_TYPES, Sample

GROUP_NAME = "Spectral Manager"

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


def _temp_geojson_path() -> str:
    try:
        from qgis.core import QgsProcessingUtils

        temp_dir = QgsProcessingUtils.tempFolder()
    except Exception:  # pragma: no cover - defensive fallback
        temp_dir = tempfile.gettempdir()
    return os.path.join(temp_dir, f"spectral_manager_samples_{uuid.uuid4().hex}.geojson")


def build_samples_layer(samples: list[Sample], name: str = "Spectral samples") -> QgsVectorLayer:
    """Builds a (not-yet-added-to-project) point layer from every sample
    that has a location. Raises if none do."""

    feature_collection = samples_to_geojson_dict(samples)
    if not feature_collection["features"]:
        raise ValueError("none of the given samples have a longitude/latitude to map")

    path = _temp_geojson_path()
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(feature_collection, fh)

    layer = QgsVectorLayer(path, name, "ogr")
    if not layer.isValid():
        raise RuntimeError(f"failed to build a samples layer from {path!r}")
    return layer


def style_by_sample_type(layer: QgsVectorLayer) -> None:
    categories = []
    for sample_type in sorted(SAMPLE_TYPES):
        symbol = QgsSymbol.defaultSymbol(layer.geometryType())
        symbol.setColor(_qcolor(_SAMPLE_TYPE_COLORS.get(sample_type, "#9e9e9e")))
        categories.append(QgsRendererCategory(sample_type, symbol, sample_type.replace("_", " ").title()))
    renderer = QgsCategorizedSymbolRenderer("sample_type", categories)
    layer.setRenderer(renderer)
    layer.triggerRepaint()


def _qcolor(hex_color: str):
    from qgis.PyQt.QtGui import QColor

    return QColor(hex_color)


def add_samples_layer_to_project(samples: list[Sample], name: str = "Spectral samples") -> QgsVectorLayer:
    layer = build_samples_layer(samples, name)
    style_by_sample_type(layer)

    project = QgsProject.instance()
    root = project.layerTreeRoot()
    group = root.findGroup(GROUP_NAME)
    if group is None:
        group = root.insertGroup(0, GROUP_NAME)
    project.addMapLayer(layer, False)
    group.addLayer(layer)
    return layer
