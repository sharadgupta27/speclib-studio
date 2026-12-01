"""The spectral-library store: a GeoPackage/SQLite file holding
``libraries``, ``samples``, ``spectra`` and (custom) ``sensors`` tables.

Deliberately built on the standard-library ``sqlite3`` module rather than
``QgsVectorLayer``/OGR, so it (a) has zero QGIS dependency and is fully unit
testable, and (b) can store non-spatial ``spectra`` BLOB columns (packed
float64 wavelength/value arrays) that the OGR GeoPackage driver does not
model well. When the store file is created with a ``.gpkg`` extension, the
minimal required GeoPackage system tables (``gpkg_spatial_ref_sys``,
``gpkg_contents``) are written by hand per the OGC GeoPackage spec, and each
table is registered in ``gpkg_contents`` with ``data_type='attributes'``:
this is exactly what makes QGIS's Browser panel and "Add GeoPackage Layer"
dialog list them as native (non-spatial) tables, so the same file a user
points QGIS's Browser at is the one this plugin manages.
"""

from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone

import numpy as np

from .models import Library, Sample, SensorBand, SensorProfile, Spectrum

GPKG_APPLICATION_ID = 0x47504B47  # ASCII 'GPKG'
GPKG_USER_VERSION = 10300  # GeoPackage 1.3.0

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS libraries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    library_id INTEGER NOT NULL REFERENCES libraries(id) ON DELETE CASCADE,
    sample_code TEXT NOT NULL,
    sample_type TEXT NOT NULL,
    collected_at TEXT,
    longitude REAL,
    latitude REAL,
    layer_id TEXT,
    feature_fid INTEGER,
    notes TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    UNIQUE(library_id, sample_code)
);
CREATE INDEX IF NOT EXISTS idx_samples_library ON samples(library_id);
CREATE INDEX IF NOT EXISTS idx_samples_layer_feature ON samples(layer_id, feature_fid);

CREATE TABLE IF NOT EXISTS spectra (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sample_id INTEGER NOT NULL REFERENCES samples(id) ON DELETE CASCADE,
    instrument TEXT NOT NULL DEFAULT '',
    illumination TEXT NOT NULL DEFAULT '',
    value_type TEXT NOT NULL DEFAULT 'reflectance',
    measured_at TEXT,
    view_zenith_deg REAL,
    view_azimuth_deg REAL,
    sun_zenith_deg REAL,
    snr REAL,
    quality_flag TEXT NOT NULL DEFAULT 'unverified',
    source_file TEXT NOT NULL DEFAULT '',
    n_bands INTEGER NOT NULL,
    wavelengths_nm BLOB NOT NULL,
    values_blob BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_spectra_sample ON spectra(sample_id);

CREATE TABLE IF NOT EXISTS sensors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sensor_key TEXT NOT NULL UNIQUE,
    label TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sensor_bands (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sensor_id INTEGER NOT NULL REFERENCES sensors(id) ON DELETE CASCADE,
    band_index INTEGER NOT NULL,
    band_name TEXT NOT NULL,
    center_nm REAL NOT NULL,
    fwhm_nm REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sensor_bands_sensor ON sensor_bands(sensor_id);
"""

_ATTRIBUTE_TABLES = ("libraries", "samples", "spectra", "sensors", "sensor_bands")


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _pack_floats(values) -> bytes:
    return np.asarray(values, dtype=np.float64).tobytes()


def _unpack_floats(blob: bytes) -> tuple[float, ...]:
    return tuple(np.frombuffer(blob, dtype=np.float64).tolist())


def _is_geopackage_path(path: str) -> bool:
    return os.path.splitext(path)[1].lower() == ".gpkg"


@dataclass
class BulkAddReport:
    """What :meth:`SpectralLibraryStore.add_pairs` did with each pair."""

    new_samples: int = 0
    new_spectra: int = 0
    repeat_measurements: int = 0  # spectra attached to an already-existing sample code
    duplicates_skipped: list[str] = field(default_factory=list)  # sample codes whose identical spectrum was already stored


class SpectralLibraryStore:
    """Opens (creating if necessary) a spectral-library store file and
    provides typed CRUD access to it. Use as a context manager or call
    :meth:`close` explicitly."""

    def __init__(self, path: str):
        self.path = path
        is_new = not os.path.exists(path)
        self._conn = sqlite3.connect(path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")

        as_geopackage = is_new and _is_geopackage_path(path)
        if as_geopackage:
            self._init_geopackage_headers()
        with self._conn:
            self._conn.executescript(_SCHEMA_SQL)
        if self._has_gpkg_contents():
            self._register_attribute_tables()

    # -- construction / lifecycle ---------------------------------------
    @classmethod
    def create(cls, path: str) -> "SpectralLibraryStore":
        if os.path.exists(path):
            raise FileExistsError(f"{path!r} already exists; use SpectralLibraryStore(path) to open it")
        return cls(path)

    def __enter__(self) -> "SpectralLibraryStore":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def close(self) -> None:
        self._conn.close()

    def _init_geopackage_headers(self) -> None:
        self._conn.execute(f"PRAGMA application_id = {GPKG_APPLICATION_ID}")
        self._conn.execute(f"PRAGMA user_version = {GPKG_USER_VERSION}")
        with self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS gpkg_spatial_ref_sys (
                    srs_name TEXT NOT NULL,
                    srs_id INTEGER NOT NULL PRIMARY KEY,
                    organization TEXT NOT NULL,
                    organization_coordsys_id INTEGER NOT NULL,
                    definition TEXT NOT NULL,
                    description TEXT
                );
                CREATE TABLE IF NOT EXISTS gpkg_contents (
                    table_name TEXT NOT NULL PRIMARY KEY,
                    data_type TEXT NOT NULL,
                    identifier TEXT UNIQUE,
                    description TEXT DEFAULT '',
                    last_change DATETIME NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                    min_x DOUBLE, min_y DOUBLE, max_x DOUBLE, max_y DOUBLE,
                    srs_id INTEGER,
                    CONSTRAINT fk_gc_r_srs_id FOREIGN KEY (srs_id) REFERENCES gpkg_spatial_ref_sys(srs_id)
                );
                """
            )
            self._conn.executemany(
                "INSERT OR IGNORE INTO gpkg_spatial_ref_sys "
                "(srs_name, srs_id, organization, organization_coordsys_id, definition, description) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [
                    ("Undefined cartesian SRS", -1, "NONE", -1, "undefined", "undefined cartesian coordinate reference system"),
                    ("Undefined geographic SRS", 0, "NONE", 0, "undefined", "undefined geographic coordinate reference system"),
                    ("WGS 84 geodetic", 4326, "EPSG", 4326, 'GEOGCS["WGS 84",DATUM["WGS_1984",SPHEROID["WGS 84",6378137,298.257223563]],PRIMEM["Greenwich",0],UNIT["degree",0.0174532925199433]]', "longitude/latitude WGS 84"),
                ],
            )

    def _has_gpkg_contents(self) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='gpkg_contents'"
        ).fetchone()
        return row is not None

    def _register_attribute_tables(self) -> None:
        now = _utcnow_iso()
        with self._conn:
            for table in _ATTRIBUTE_TABLES:
                self._conn.execute(
                    "INSERT OR IGNORE INTO gpkg_contents (table_name, data_type, identifier, description, last_change) "
                    "VALUES (?, 'attributes', ?, ?, ?)",
                    (table, table, f"Speclib Studio: {table}", now),
                )

    # -- libraries --------------------------------------------------------
    def create_library(self, name: str, description: str = "") -> Library:
        library = Library(id=None, name=name, description=description, created_at=_utcnow_iso())
        with self._conn:
            cur = self._conn.execute(
                "INSERT INTO libraries (name, description, created_at) VALUES (?, ?, ?)",
                (library.name, library.description, library.created_at),
            )
        return Library(id=cur.lastrowid, name=library.name, description=library.description, created_at=library.created_at)

    def list_libraries(self) -> list[Library]:
        rows = self._conn.execute("SELECT * FROM libraries ORDER BY name").fetchall()
        return [self._row_to_library(r) for r in rows]

    def get_library(self, library_id: int) -> Library:
        row = self._conn.execute("SELECT * FROM libraries WHERE id = ?", (library_id,)).fetchone()
        if row is None:
            raise KeyError(f"no library with id {library_id}")
        return self._row_to_library(row)

    def delete_library(self, library_id: int) -> None:
        with self._conn:
            self._conn.execute("DELETE FROM libraries WHERE id = ?", (library_id,))

    def count_spectra(self) -> int:
        return int(self._conn.execute("SELECT COUNT(*) FROM spectra").fetchone()[0])

    def library_sample_counts(self) -> dict[int, int]:
        rows = self._conn.execute(
            "SELECT library_id, COUNT(*) AS n FROM samples GROUP BY library_id"
        ).fetchall()
        return {r["library_id"]: r["n"] for r in rows}

    @staticmethod
    def _row_to_library(row: sqlite3.Row) -> Library:
        return Library(id=row["id"], name=row["name"], description=row["description"], created_at=row["created_at"])

    # -- samples ------------------------------------------------------------
    def add_sample(self, sample: Sample) -> Sample:
        with self._conn:
            cur = self._conn.execute(
                "INSERT INTO samples (library_id, sample_code, sample_type, collected_at, longitude, "
                "latitude, layer_id, feature_fid, notes, metadata_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    sample.library_id,
                    sample.sample_code,
                    sample.sample_type,
                    sample.collected_at,
                    sample.longitude,
                    sample.latitude,
                    sample.layer_id,
                    sample.feature_fid,
                    sample.notes,
                    json.dumps(sample.metadata),
                ),
            )
        return self.get_sample(cur.lastrowid)

    def update_sample(self, sample: Sample) -> Sample:
        if sample.id is None:
            raise ValueError("sample.id is required for update")
        with self._conn:
            self._conn.execute(
                "UPDATE samples SET library_id=?, sample_code=?, sample_type=?, collected_at=?, "
                "longitude=?, latitude=?, layer_id=?, feature_fid=?, notes=?, metadata_json=? WHERE id=?",
                (
                    sample.library_id,
                    sample.sample_code,
                    sample.sample_type,
                    sample.collected_at,
                    sample.longitude,
                    sample.latitude,
                    sample.layer_id,
                    sample.feature_fid,
                    sample.notes,
                    json.dumps(sample.metadata),
                    sample.id,
                ),
            )
        return self.get_sample(sample.id)

    def get_sample(self, sample_id: int) -> Sample:
        row = self._conn.execute("SELECT * FROM samples WHERE id = ?", (sample_id,)).fetchone()
        if row is None:
            raise KeyError(f"no sample with id {sample_id}")
        return self._row_to_sample(row)

    def list_samples(
        self,
        library_id: int | None = None,
        sample_type: str | None = None,
        layer_id: str | None = None,
        search: str | None = None,
    ) -> list[Sample]:
        clauses, params = [], []
        if library_id is not None:
            clauses.append("library_id = ?")
            params.append(library_id)
        if sample_type is not None:
            clauses.append("sample_type = ?")
            params.append(sample_type)
        if layer_id is not None:
            clauses.append("layer_id = ?")
            params.append(layer_id)
        if search:
            clauses.append("(sample_code LIKE ? OR notes LIKE ?)")
            like = f"%{search}%"
            params.extend([like, like])
        # Only the fixed clause strings above are joined in; every value is a bound parameter.
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM samples {where} ORDER BY sample_code"  # nosec B608
        rows = self._conn.execute(sql, params).fetchall()
        return [self._row_to_sample(r) for r in rows]

    def samples_for_feature(self, layer_id: str, feature_fid: int) -> list[Sample]:
        rows = self._conn.execute(
            "SELECT * FROM samples WHERE layer_id = ? AND feature_fid = ? ORDER BY sample_code",
            (layer_id, feature_fid),
        ).fetchall()
        return [self._row_to_sample(r) for r in rows]

    def delete_sample(self, sample_id: int) -> None:
        with self._conn:
            self._conn.execute("DELETE FROM samples WHERE id = ?", (sample_id,))

    def link_sample_to_feature(self, sample_id: int, layer_id: str, feature_fid: int) -> Sample:
        sample = self.get_sample(sample_id)
        sample.layer_id = layer_id
        sample.feature_fid = feature_fid
        return self.update_sample(sample)

    def unlink_sample(self, sample_id: int) -> Sample:
        sample = self.get_sample(sample_id)
        sample.layer_id = None
        sample.feature_fid = None
        return self.update_sample(sample)

    @staticmethod
    def _row_to_sample(row: sqlite3.Row) -> Sample:
        return Sample(
            id=row["id"],
            library_id=row["library_id"],
            sample_code=row["sample_code"],
            sample_type=row["sample_type"],
            collected_at=row["collected_at"],
            longitude=row["longitude"],
            latitude=row["latitude"],
            layer_id=row["layer_id"],
            feature_fid=row["feature_fid"],
            notes=row["notes"],
            metadata=json.loads(row["metadata_json"] or "{}"),
        )

    # -- spectra --------------------------------------------------------
    def add_spectrum(self, spectrum: Spectrum) -> Spectrum:
        with self._conn:
            spectrum_id = self._insert_spectrum(spectrum)
        return self.get_spectrum(spectrum_id)

    def _insert_spectrum(self, spectrum: Spectrum) -> int:
        """INSERT without committing: callers own the transaction."""

        cur = self._conn.execute(
            "INSERT INTO spectra (sample_id, instrument, illumination, value_type, measured_at, "
            "view_zenith_deg, view_azimuth_deg, sun_zenith_deg, snr, quality_flag, source_file, "
            "n_bands, wavelengths_nm, values_blob) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                spectrum.sample_id,
                spectrum.instrument,
                spectrum.illumination,
                spectrum.value_type,
                spectrum.measured_at,
                spectrum.view_zenith_deg,
                spectrum.view_azimuth_deg,
                spectrum.sun_zenith_deg,
                spectrum.snr,
                spectrum.quality_flag,
                spectrum.source_file,
                spectrum.n_bands,
                _pack_floats(spectrum.wavelengths_nm),
                _pack_floats(spectrum.values),
            ),
        )
        return cur.lastrowid

    def get_spectrum(self, spectrum_id: int) -> Spectrum:
        row = self._conn.execute("SELECT * FROM spectra WHERE id = ?", (spectrum_id,)).fetchone()
        if row is None:
            raise KeyError(f"no spectrum with id {spectrum_id}")
        return self._row_to_spectrum(row)

    def list_spectra(self, sample_id: int | None = None, library_id: int | None = None) -> list[Spectrum]:
        if library_id is not None:
            rows = self._conn.execute(
                "SELECT spectra.* FROM spectra JOIN samples ON samples.id = spectra.sample_id "
                "WHERE samples.library_id = ? ORDER BY spectra.id",
                (library_id,),
            ).fetchall()
        elif sample_id is not None:
            rows = self._conn.execute(
                "SELECT * FROM spectra WHERE sample_id = ? ORDER BY id", (sample_id,)
            ).fetchall()
        else:
            rows = self._conn.execute("SELECT * FROM spectra ORDER BY id").fetchall()
        return [self._row_to_spectrum(r) for r in rows]

    def delete_spectrum(self, spectrum_id: int) -> None:
        with self._conn:
            self._conn.execute("DELETE FROM spectra WHERE id = ?", (spectrum_id,))

    def delete_spectra(self, spectrum_ids: list[int], *, drop_empty_samples: bool = True) -> int:
        """Deletes many spectra in one transaction; by default also removes
        samples left with no spectrum at all (otherwise they linger as
        invisible rows that still count towards the library's size and
        block re-importing that sample code with fresh metadata)."""

        ids = list(spectrum_ids)
        if not ids:
            return 0
        with self._conn:
            # The formatted part is only a run of "?" placeholders; the ids are bound parameters.
            placeholders = ",".join("?" * len(ids))
            select_sql = f"SELECT DISTINCT sample_id FROM spectra WHERE id IN ({placeholders})"  # nosec B608
            sample_ids = [r[0] for r in self._conn.execute(select_sql, ids)]
            delete_sql = f"DELETE FROM spectra WHERE id IN ({placeholders})"  # nosec B608
            self._conn.execute(delete_sql, ids)
            if drop_empty_samples and sample_ids:
                sp = ",".join("?" * len(sample_ids))
                orphan_sql = (
                    f"DELETE FROM samples WHERE id IN ({sp}) "  # nosec B608
                    "AND NOT EXISTS (SELECT 1 FROM spectra WHERE spectra.sample_id = samples.id)"
                )
                self._conn.execute(orphan_sql, sample_ids)
        return len(ids)

    def add_spectra(self, spectra: list[Spectrum]) -> int:
        """Inserts many spectra (each with ``sample_id`` set) in one
        transaction: orders of magnitude faster than one commit per row
        for the thousands of spectra a processing batch can create."""

        with self._conn:
            for spectrum in spectra:
                self._insert_spectrum(spectrum)
        return len(spectra)

    def add_pairs(self, pairs, library_id: int) -> BulkAddReport:
        """Persists unpersisted ``(Sample, Spectrum)`` pairs (as produced by
        every importer) into ``library_id``, in a single transaction.

        A sample code already present in the library is not an error: its
        spectrum is attached to the existing sample as a repeat measurement
        (the one-sample-to-many-spectra model), unless an identical spectrum
        (same wavelengths and values) is already stored for it, in which
        case it is skipped. Re-importing the same file is therefore a no-op,
        while a genuinely new measurement of a known sample is kept."""

        report = BulkAddReport()
        with self._conn:
            existing = {
                r["sample_code"]: r["id"]
                for r in self._conn.execute(
                    "SELECT id, sample_code FROM samples WHERE library_id = ?", (library_id,)
                )
            }
            for sample, spectrum in pairs:
                sample_id = existing.get(sample.sample_code)
                if sample_id is None:
                    sample.library_id = library_id
                    cur = self._conn.execute(
                        "INSERT INTO samples (library_id, sample_code, sample_type, collected_at, longitude, "
                        "latitude, layer_id, feature_fid, notes, metadata_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            library_id, sample.sample_code, sample.sample_type, sample.collected_at,
                            sample.longitude, sample.latitude, sample.layer_id, sample.feature_fid,
                            sample.notes, json.dumps(sample.metadata),
                        ),
                    )
                    sample_id = cur.lastrowid
                    existing[sample.sample_code] = sample_id
                    report.new_samples += 1
                else:
                    duplicate = self._conn.execute(
                        "SELECT 1 FROM spectra WHERE sample_id = ? AND n_bands = ? AND wavelengths_nm = ? "
                        "AND values_blob = ? LIMIT 1",
                        (sample_id, spectrum.n_bands, _pack_floats(spectrum.wavelengths_nm), _pack_floats(spectrum.values)),
                    ).fetchone()
                    if duplicate is not None:
                        report.duplicates_skipped.append(sample.sample_code)
                        continue
                    report.repeat_measurements += 1
                spectrum.sample_id = sample_id
                self._insert_spectrum(spectrum)
                report.new_spectra += 1
        return report

    def library_pairs(self, library_id: int) -> list[tuple[Sample, Spectrum]]:
        """All ``(sample, spectrum)`` pairs in a library: the shape
        :func:`core.similarity.rank_library` expects."""

        samples_by_id = {s.id: s for s in self.list_samples(library_id=library_id)}
        pairs = []
        for spectrum in self.list_spectra(library_id=library_id):
            sample = samples_by_id.get(spectrum.sample_id)
            if sample is not None:
                pairs.append((sample, spectrum))
        return pairs

    @staticmethod
    def _row_to_spectrum(row: sqlite3.Row) -> Spectrum:
        return Spectrum(
            id=row["id"],
            sample_id=row["sample_id"],
            wavelengths_nm=_unpack_floats(row["wavelengths_nm"]),
            values=_unpack_floats(row["values_blob"]),
            value_type=row["value_type"],
            instrument=row["instrument"],
            illumination=row["illumination"],
            measured_at=row["measured_at"],
            view_zenith_deg=row["view_zenith_deg"],
            view_azimuth_deg=row["view_azimuth_deg"],
            sun_zenith_deg=row["sun_zenith_deg"],
            snr=row["snr"],
            quality_flag=row["quality_flag"],
            source_file=row["source_file"],
        )

    # -- custom sensors ------------------------------------------------------
    def add_sensor(self, sensor: SensorProfile) -> SensorProfile:
        with self._conn:
            cur = self._conn.execute(
                "INSERT INTO sensors (sensor_key, label) VALUES (?, ?)", (sensor.key, sensor.label)
            )
            sensor_id = cur.lastrowid
            self._conn.executemany(
                "INSERT INTO sensor_bands (sensor_id, band_index, band_name, center_nm, fwhm_nm) "
                "VALUES (?, ?, ?, ?, ?)",
                [(sensor_id, b.index, b.name, b.center_nm, b.fwhm_nm) for b in sensor.bands],
            )
        return self.get_sensor_by_key(sensor.key)

    def list_sensors(self) -> list[SensorProfile]:
        rows = self._conn.execute("SELECT * FROM sensors ORDER BY label").fetchall()
        return [self._row_to_sensor(r) for r in rows]

    def get_sensor_by_key(self, key: str) -> SensorProfile | None:
        row = self._conn.execute("SELECT * FROM sensors WHERE sensor_key = ?", (key,)).fetchone()
        return self._row_to_sensor(row) if row is not None else None

    def delete_sensor(self, sensor_id: int) -> None:
        with self._conn:
            self._conn.execute("DELETE FROM sensors WHERE id = ?", (sensor_id,))

    def delete_sensor_by_key(self, key: str) -> None:
        with self._conn:
            self._conn.execute("DELETE FROM sensors WHERE sensor_key = ?", (key,))

    def _row_to_sensor(self, row: sqlite3.Row) -> SensorProfile:
        band_rows = self._conn.execute(
            "SELECT * FROM sensor_bands WHERE sensor_id = ? ORDER BY band_index", (row["id"],)
        ).fetchall()
        bands = tuple(
            SensorBand(index=b["band_index"], name=b["band_name"], center_nm=b["center_nm"], fwhm_nm=b["fwhm_nm"])
            for b in band_rows
        )
        return SensorProfile(key=row["sensor_key"], label=row["label"], bands=bands, is_builtin=False)
