"""Local-archive importers for JHU / ASTER / ECOSTRESS and the USGS
Spectral Library (SP07).

These three, unlike ecosis.org (:mod:`ecosis_client`), cannot be fetched
automatically and reliably from inside a QGIS plugin:

- JPL's `speclib.jpl.nasa.gov <https://speclib.jpl.nasa.gov/download>`_
  bulk-download is a shopping-cart-style "order" flow gated behind an
  email address, not a direct HTTP download.
- USGS's `ScienceBase catalog <https://www.sciencebase.gov/catalog/item/5807a2a2e4b0841e59e3a18d>`_
  sits behind a Cloudflare bot-challenge that blocks scripted requests.

So — verified by hand against both live services — these are "point the
plugin at your already-downloaded archive folder" importers instead: you
download the official archive once, through your own browser, and the
plugin indexes and imports from that local folder.

Both formats are also genuinely tricky to parse correctly: USGS splib07
pairs each sample file with a *separate* wavelength file using a
documented-as-fuzzy name/length-matching heuristic (see
``spectral.database.usgs.USGSDatabase._assume_wavelength_spectrometer_data_id``).
Rather than re-implement that from scratch and risk subtly misreading
scientific reference data, this module is a thin adapter around the
`spectral <https://www.spectralpython.net/>`_ package's (SPy, MIT-licensed)
own ``AsterDatabase``/``EcostressDatabase``/``USGSDatabase`` parsers — the
same parsers used by USGS/JPL-adjacent tooling. ``spectral`` is an
*optional* dependency (already named as such in this plugin's design
notes), imported lazily only when one of these two functions is called.
"""

from __future__ import annotations

import os
import re
import tempfile
import uuid

import numpy as np

from .cleaning import sort_and_deduplicate, to_fraction_if_percent
from .importers import ImportDefaults
from .models import ImportResult, Sample, Spectrum

# Category names as shown on https://speclib.jpl.nasa.gov/download
ECOSTRESS_CATEGORIES = (
    "mineral", "rock", "soil", "vegetation", "nonphotosyntheticvegetation",
    "water", "manmade", "meteorites", "lunar",
)

# The seven chapters of USGS splib07, as substrings of its ASCIIdata
# directory names (e.g. "ChapterS_SoilsAndMixtures", "ChapterV_Vegetation").
# splib07 has no separate "Rocks" or "Mixtures" chapter: rocks are filed
# under Minerals, mixtures under SoilsAndMixtures.
USGS_CHAPTER_HINTS = (
    "ArtificialMaterials", "Coatings", "Liquids", "Minerals",
    "OrganicCompounds", "SoilsAndMixtures", "Vegetation",
)


class MissingSpectralPackageError(ImportError):
    """Raised when an external-archive importer needs the optional
    ``spectral`` package and it is not installed."""


def _require_spectral_database():
    try:
        import spectral.database as spectral_db
    except ImportError as exc:
        raise MissingSpectralPackageError(
            "Importing JHU/ASTER/ECOSTRESS or USGS SP07 archives needs the optional "
            "'spectral' package (not required for the rest of the plugin). Install it with: "
            "pip install spectral"
        ) from exc
    return spectral_db


# Checked in order against whole words of each hint, most specific first.
# Whole-word matching matters: a substring test reads "pumice" (a rock) or
# "lattice" as "ice".
_SAMPLE_TYPE_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("vegetation", ("vegetation", "nonphotosyntheticvegetation", "npv", "leaf", "leaves", "bark", "lichen",
                    "moss", "grass", "tree", "shrub", "litter")),
    ("soil", ("soil", "soils", "soilsandmixtures", "alfisol", "aridisol", "entisol", "inceptisol", "mollisol",
              "oxisol", "spodosol", "ultisol", "vertisol", "histosol")),
    ("water", ("water", "liquid", "liquids", "seawater")),
    ("snow_ice", ("snow", "ice", "frost")),
    ("mineral", ("mineral", "minerals")),
    ("rock", ("rock", "rocks", "igneous", "sedimentary", "metamorphic")),
    ("urban", ("manmade", "artificial", "artificialmaterials", "urban", "coating", "coatings", "construction")),
)


def _map_sample_type(*hints: str) -> str:
    """Maps free-text library metadata onto :data:`models.SAMPLE_TYPES`.
    Hints are tried in the order given (the library's own ``Type`` field
    first), so a primary category always wins over incidental words in
    the class/subclass/description."""

    for hint in hints:
        words = set(re.findall(r"[a-z]+", (hint or "").lower()))
        if not words:
            continue
        for sample_type, keywords in _SAMPLE_TYPE_RULES:
            if words.intersection(keywords):
                return sample_type
    return "other"


def _normalized_category(text: str | None) -> str:
    """``"Non photosynthetic vegetation"`` -> ``"nonphotosyntheticvegetation"``,
    so a category checkbox matches however the archive spells it."""

    return re.sub(r"[^a-z]", "", (text or "").lower())


def _wavelength_scale_from_unit(unit: str | None, wavelengths=None) -> float:
    """Nanometres if the unit string says so, micrometres if it says so;
    otherwise inferred from the values (these archives are conventionally
    in micrometres, which is also what the value test finds)."""

    u = (unit or "").strip().lower()
    if "nanomet" in u or re.search(r"\bnm\b", u):
        return 1.0
    if "micro" in u or re.search(r"\b(um|µm)\b", u):
        return 1000.0
    if wavelengths is not None:
        w = np.asarray(wavelengths, dtype=np.float64)
        w = w[np.isfinite(w)]
        if w.size and w.max() > 30.0:
            return 1.0
    return 1000.0


def _clean_arrays(name: str, wavelengths_nm, values, value_type: str, warnings: list[str]):
    """Sort/de-duplicate and percent-normalize one archive record; returns
    ``None`` (after recording why) if fewer than 2 finite points remain."""

    w, v, notes = sort_and_deduplicate(wavelengths_nm, values)
    v, percent_note = to_fraction_if_percent(v, value_type)
    finite = np.isfinite(v)
    w, v = w[finite], v[finite]
    if w.size < 2:
        warnings.append(f"{name}: fewer than 2 valid data points, skipped")
        return None
    if percent_note:
        notes.append(percent_note)
    warnings.extend(f"{name}: {n}" for n in notes if "sorted" not in n)  # sorting is routine for these archives
    return w, v


def import_jhu_aster_ecostress_directory(
    data_dir: str,
    defaults: ImportDefaults = ImportDefaults(),
    *,
    categories: set[str] | None = None,
) -> ImportResult:
    """Indexes a locally-downloaded JHU/ASTER/ECOSTRESS archive (a directory
    of ``*.spectrum.txt`` files, exactly as distributed by JPL's download
    page) and converts every spectrum into an unpersisted (Sample,
    Spectrum) pair.

    ``categories``, if given, restricts the import to samples whose `Type`
    field (case-insensitive) is in this set — see :data:`ECOSTRESS_CATEGORIES`.
    """

    spectral_db = _require_spectral_database()
    tmp_db_path = os.path.join(tempfile.gettempdir(), f"spectral_manager_ecostress_{uuid.uuid4().hex}.db")
    db = None
    try:
        db = spectral_db.EcostressDatabase.create(tmp_db_path, data_dir)
        rows = db.cursor.execute(
            "SELECT Spectra.SpectrumID, Samples.Name, Samples.Type, Samples.Class, "
            "Samples.SubClass, Samples.Origin, Spectra.Instrument, Spectra.XUnit, Spectra.YUnit "
            "FROM Spectra JOIN Samples ON Samples.SampleID = Spectra.SampleID"
        ).fetchall()

        categories_norm = {_normalized_category(c) for c in categories} if categories else None
        samples: list[Sample] = []
        spectra: list[Spectrum] = []
        warnings: list[str] = []

        for spectrum_id, name, type_, class_, subclass, origin, instrument, x_unit, y_unit in rows:
            if categories_norm and _normalized_category(type_) not in categories_norm:
                continue
            try:
                x, y = db.get_spectrum(spectrum_id)
                scale = _wavelength_scale_from_unit(x_unit, x)
                cleaned = _clean_arrays(
                    name, [float(v) * scale for v in x], [float(v) for v in y], defaults.value_type, warnings
                )
                if cleaned is None:
                    continue
                wavelengths, values = cleaned
                sample = Sample(
                    id=None,
                    library_id=defaults.library_id,
                    sample_code=f"{name} [{spectrum_id}]",
                    sample_type=_map_sample_type(type_, class_, subclass),
                    notes=" / ".join(p for p in (type_, class_, subclass) if p),
                    metadata={
                        "source": "JHU/ASTER/ECOSTRESS", "origin": origin or "",
                        "type": type_ or "", "class": class_ or "", "subclass": subclass or "",
                    },
                )
                spectrum = Spectrum(
                    id=None,
                    sample_id=None,
                    wavelengths_nm=tuple(wavelengths.tolist()),
                    values=tuple(values.tolist()),
                    value_type=defaults.value_type,
                    instrument=instrument or "",
                    source_file=os.path.basename(os.path.normpath(data_dir)),
                )
            except Exception as exc:  # noqa: BLE001 - one bad record must not abort the batch
                warnings.append(f"{name}: {exc}")
                continue
            samples.append(sample)
            spectra.append(spectrum)
        return ImportResult(samples=samples, spectra=spectra, warnings=warnings)
    finally:
        if db is not None:
            db.db.close()
        if os.path.exists(tmp_db_path):
            os.remove(tmp_db_path)


def import_usgs_splib07_directory(
    data_dir: str,
    defaults: ImportDefaults = ImportDefaults(),
    *,
    chapters: set[str] | None = None,
) -> ImportResult:
    """Indexes a locally-downloaded USGS Spectral Library Version 7 (SP07)
    ``ASCIIdata`` archive and converts every sample into an unpersisted
    (Sample, Spectrum) pair, pairing each sample's values with its
    instrument's wavelength array via ``spectral``'s matching heuristic.

    ``chapters``, if given, restricts the import to sample directories whose
    chapter name contains one of these strings (case-insensitive) — see
    :data:`USGS_CHAPTER_HINTS`.

    USGS ASCII spectra mark unmeasured/deleted bands with a large negative
    sentinel value (conventionally around -1.23e34); those bands are
    dropped rather than imported as if they were real measurements.
    """

    spectral_db = _require_spectral_database()
    tmp_db_path = os.path.join(tempfile.gettempdir(), f"spectral_manager_usgs_{uuid.uuid4().hex}.db")
    db = None
    try:
        db = spectral_db.USGSDatabase.create(tmp_db_path, data_dir)
        rows = db.cursor.execute(
            "SELECT Samples.SampleID, Samples.Description, Samples.Chapter, Samples.Spectrometer, "
            "Samples.LibName, SpectrometerData.Unit "
            "FROM Samples JOIN SpectrometerData "
            "ON SpectrometerData.SpectrometerDataID = Samples.AssumedWLSpmeterDataID"
        ).fetchall()

        samples: list[Sample] = []
        spectra: list[Spectrum] = []
        warnings: list[str] = []

        for sample_id, description, chapter, spectrometer, libname, unit in rows:
            if chapters and not any(c.lower() in (chapter or "").lower() for c in chapters):
                continue
            try:
                x, y = db.get_spectrum(sample_id)
                scale = _wavelength_scale_from_unit(unit, x)
                # USGS marks deleted/unmeasured channels with a large negative
                # sentinel (about -1.23e34); anything below -1 is not a real
                # reflectance and is dropped.
                valid = [(float(xi) * scale, float(yi)) for xi, yi in zip(x, y) if yi > -1.0]
                if len(valid) < 2:
                    warnings.append(f"{description}: fewer than 2 valid (non-deleted) data points, skipped")
                    continue
                cleaned = _clean_arrays(
                    description, [p[0] for p in valid], [p[1] for p in valid], defaults.value_type, warnings
                )
                if cleaned is None:
                    continue
                wavelengths, values = cleaned
                sample = Sample(
                    id=None,
                    library_id=defaults.library_id,
                    sample_code=f"{description} [{sample_id}]",
                    sample_type=_map_sample_type(chapter),
                    notes=chapter or "",
                    metadata={
                        "source": "USGS SP07", "chapter": chapter or "",
                        "libname": libname or "", "spectrometer": spectrometer or "",
                    },
                )
                spectrum = Spectrum(
                    id=None,
                    sample_id=None,
                    wavelengths_nm=tuple(wavelengths.tolist()),
                    values=tuple(values.tolist()),
                    value_type=defaults.value_type,
                    instrument=spectrometer or "",
                    source_file=os.path.basename(os.path.normpath(data_dir)),
                )
            except Exception as exc:  # noqa: BLE001 - one bad record must not abort the batch
                warnings.append(f"{description}: {exc}")
                continue
            samples.append(sample)
            spectra.append(spectrum)
        return ImportResult(samples=samples, spectra=spectra, warnings=warnings)
    finally:
        if db is not None:
            db.db.close()
        if os.path.exists(tmp_db_path):
            os.remove(tmp_db_path)
