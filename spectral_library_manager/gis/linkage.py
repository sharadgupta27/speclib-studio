"""Backs the "Link Spectra to Layer" wizard: matching sample codes to
vector-layer features by a key field, and pulling each matched feature's
centroid (reprojected to EPSG:4326) back onto the :class:`Sample`.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsProject,
    QgsVectorLayer,
)

from ..core.db import SpectralLibraryStore
from ..core.models import Sample


def candidate_key_fields(layer: QgsVectorLayer) -> list[str]:
    """String/text fields, most likely to hold a sample code, listed first.

    Uses each field's ``typeName()`` (a stable, provider-supplied string
    like ``"String"``/``"Text"``) rather than comparing ``QVariant``/
    ``QMetaType`` enum values, which are named and scoped differently
    between the PyQt5 (QGIS 3.28-3.4x) and PyQt6 (QGIS 4) bindings.
    """

    string_type_hints = ("string", "text", "varchar", "char")
    names = [f.name() for f in layer.fields()]
    string_fields = [
        f.name() for f in layer.fields() if any(h in f.typeName().lower() for h in string_type_hints)
    ]
    others = [n for n in names if n not in string_fields]
    return string_fields + others


@dataclass
class LinkPreviewRow:
    sample_code: str
    sample_id: int
    matched_fid: int | None
    matched_value: str | None


@dataclass
class LinkPreview:
    rows: list[LinkPreviewRow] = field(default_factory=list)

    @property
    def n_matched(self) -> int:
        return sum(1 for r in self.rows if r.matched_fid is not None)

    @property
    def n_unmatched(self) -> int:
        return len(self.rows) - self.n_matched


def preview_links(
    samples: list[Sample], layer: QgsVectorLayer, key_field: str, case_sensitive: bool = False
) -> LinkPreview:
    """Matches each sample's ``sample_code`` against ``key_field`` values
    across ``layer``'s features by exact string equality."""

    value_to_fid: dict[str, int] = {}
    for feature in layer.getFeatures():
        raw = feature[key_field]
        if raw is None:
            continue
        key = str(raw) if case_sensitive else str(raw).lower()
        value_to_fid.setdefault(key, feature.id())

    rows = []
    for sample in samples:
        key = sample.sample_code if case_sensitive else sample.sample_code.lower()
        fid = value_to_fid.get(key)
        rows.append(
            LinkPreviewRow(
                sample_code=sample.sample_code,
                sample_id=sample.id,
                matched_fid=fid,
                matched_value=sample.sample_code if fid is not None else None,
            )
        )
    return LinkPreview(rows=rows)


def feature_centroid_lonlat(layer: QgsVectorLayer, fid: int) -> tuple[float, float] | None:
    """Reprojects a feature's centroid to EPSG:4326 (lon, lat), or ``None``
    if the feature has no geometry."""

    feature = layer.getFeature(fid)
    geometry = feature.geometry()
    if geometry is None or geometry.isEmpty():
        return None
    centroid = geometry.centroid().asPoint()

    wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
    if layer.crs() != wgs84:
        transform = QgsCoordinateTransform(layer.crs(), wgs84, QgsProject.instance())
        centroid = transform.transform(centroid)
    return centroid.x(), centroid.y()


def apply_links(
    store: SpectralLibraryStore,
    preview: LinkPreview,
    layer: QgsVectorLayer,
    layer_id: str,
    *,
    populate_location: bool = True,
) -> int:
    """Persists every matched row in ``preview`` and, when requested, fills
    the sample's longitude/latitude from the feature's centroid. Returns
    the number of samples linked."""

    n_linked = 0
    for row in preview.rows:
        if row.matched_fid is None:
            continue
        sample = store.link_sample_to_feature(row.sample_id, layer_id, row.matched_fid)
        if populate_location:
            lonlat = feature_centroid_lonlat(layer, row.matched_fid)
            if lonlat is not None:
                sample.longitude, sample.latitude = lonlat
                store.update_sample(sample)
        n_linked += 1
    return n_linked
