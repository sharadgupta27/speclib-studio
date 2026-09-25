"""Importers for the spectral-library formats named in the plan: generic
CSV/TSV, ENVI spectral libraries (``.sli``/``.esl`` + ``.hdr``), and ASD
field-spectrometer exports.

Every importer returns an :class:`~.models.ImportResult` of *unpersisted*
``(Sample, Spectrum)`` pairs (``id is None``) — the caller inserts them into
a :class:`~.db.SpectralLibraryStore`. None of this module touches a
database or QGIS, so it is fully unit testable against small fixture
strings/files.

Every record passes through :func:`_build_pair`, which applies the
data-driven clean-up in :mod:`.cleaning` (ascending sort, duplicate
wavelengths averaged, micrometre and percent detection) and reports each
change as an import warning — real files break the "strictly increasing,
fractional reflectance" contract far too often to reject them outright.

Scope note on ASD: the raw ``.asd`` binary format is proprietary and only
fully documented via ASD's own SDK. Rather than guess at its layout and
risk silently mis-parsing spectra, :func:`import_asd_text` supports the
text/CSV export ASD's own ViewSpecPro/Indico software produces (the
standard hand-off format used in the field-spectroscopy community) —
export your ``.asd`` files to text first.
"""

from __future__ import annotations

import csv
import io
import os
import re
from dataclasses import dataclass

import numpy as np

from .cleaning import infer_wavelength_scale, sort_and_deduplicate, to_fraction_if_percent
from .models import ImportResult, Sample, Spectrum

# Column headers that name the *quantity* rather than the sample: when a
# two-column file's value column is called one of these, the spectrum is
# named after the file instead.
_GENERIC_VALUE_HEADERS = frozenset(
    {"reflectance", "refl", "value", "values", "r", "y", "data", "spectrum", "transmittance",
     "radiance", "%r", "reflectance (%)", "reflectance(%)"}
)
_SPECTRUM_FILE_SUFFIXES = (".asd", ".sed", ".sig", ".txt", ".csv", ".tsv")
_MISSING_TOKENS = frozenset({"", "NA", "N/A", "NAN", "NULL", "-"})


@dataclass(frozen=True)
class ImportDefaults:
    """Metadata applied to every record an importer produces, when the
    source file itself doesn't specify it."""

    library_id: int | None = None
    sample_type: str = "other"
    value_type: str = "reflectance"
    instrument: str = ""
    illumination: str = ""
    wavelength_unit: str = "auto"  # "auto", "nm" or "um"


def _wavelength_scale(unit: str, wavelengths=None) -> float:
    """Multiplier converting the file's wavelengths to nanometres.

    ``"auto"`` — and anything unrecognised, e.g. ENVI's ``wavelength units =
    Unknown`` — infers the unit from the values themselves (see
    :func:`cleaning.infer_wavelength_scale`)."""

    u = (unit or "").strip().lower()
    if u in ("nm", "nanometer", "nanometers", "nanometre", "nanometres"):
        return 1.0
    if u in ("um", "µm", "micrometer", "micrometers", "micrometre", "micrometres", "microns", "micron"):
        return 1000.0
    if wavelengths is None:
        return 1.0
    return infer_wavelength_scale(wavelengths)


def _detect_delimiter(sample_text: str) -> str:
    first_lines = "\n".join(sample_text.splitlines()[:5])
    try:
        return csv.Sniffer().sniff(first_lines, delimiters=",\t; ").delimiter
    except csv.Error:
        if "\t" in first_lines:
            return "\t"
        if ";" in first_lines:
            return ";"
        return ","


def _is_float(token: str) -> bool:
    try:
        float(token)
        return True
    except ValueError:
        return False


def _parse_float(token: str) -> float:
    """``float()`` that also accepts the usual missing-value markers
    (``NA``, ``NaN``, empty, ...), returned as NaN."""

    t = token.strip()
    if t.upper() in _MISSING_TOKENS:
        return float("nan")
    return float(t)


def _build_pair(
    sample_code: str,
    wavelengths,
    values,
    source_name: str,
    defaults: ImportDefaults,
    warnings: list[str] | None = None,
    *,
    instrument: str | None = None,
    illumination: str | None = None,
) -> tuple[Sample, Spectrum]:
    """Builds one unpersisted (Sample, Spectrum) pair, cleaning the arrays
    on the way (sort, de-duplicate, trim unmeasured NaN edges, percent ->
    fraction). Every change made is appended to ``warnings``."""

    w, v, notes = sort_and_deduplicate(wavelengths, values)
    v, percent_note = to_fraction_if_percent(v, defaults.value_type)
    if percent_note:
        notes.append(percent_note)
    finite = np.isfinite(v)
    if finite.sum() < 2:
        raise ValueError("fewer than 2 numeric values")
    # Trim leading/trailing NaN (unmeasured detector edges) but keep interior
    # gaps, which carry meaning (e.g. masked water-vapour absorption bands).
    first = int(np.argmax(finite))
    last = int(len(finite) - np.argmax(finite[::-1]) - 1)
    w, v = w[first : last + 1], v[first : last + 1]
    if warnings is not None:
        warnings.extend(f"{sample_code}: {n}" for n in notes)

    sample = Sample(
        id=None,
        library_id=defaults.library_id,
        sample_code=sample_code,
        sample_type=defaults.sample_type,
    )
    spectrum = Spectrum(
        id=None,
        sample_id=None,
        wavelengths_nm=tuple(float(x) for x in w),
        values=tuple(float(x) for x in v),
        value_type=defaults.value_type,
        instrument=instrument if instrument is not None else defaults.instrument,
        illumination=illumination if illumination is not None else defaults.illumination,
        source_file=source_name,
    )
    return sample, spectrum


# ---------------------------------------------------------------------------
# Generic CSV / TSV
# ---------------------------------------------------------------------------
def _two_column_sample_code(header: list[str] | None, source_name: str) -> str:
    """Names a two-column file's spectrum after its value-column header
    (ViewSpecPro writes the source ``.asd`` filename there), unless that
    header only names the quantity, e.g. ``reflectance``."""

    file_stem = os.path.splitext(os.path.basename(source_name))[0]
    if header is None or len(header) < 2:
        return file_stem
    label = header[1].strip()
    if not label or label.lower() in _GENERIC_VALUE_HEADERS:
        return file_stem
    for suffix in _SPECTRUM_FILE_SUFFIXES:
        if label.lower().endswith(suffix):
            label = label[: -len(suffix)]
            break
    return label or file_stem


def import_generic_csv(
    text: str, source_name: str, defaults: ImportDefaults = ImportDefaults()
) -> ImportResult:
    """Auto-detects one of two common layouts:

    - **Two-column** (``wavelength, reflectance``): one spectrum, named
      after the value column's header when it names a sample (as
      ViewSpecPro exports do), otherwise after ``source_name``.
    - **Matrix** (``wavelength`` column + one column per sample): one
      spectrum per non-wavelength column, named after its header.
    """

    delimiter = _detect_delimiter(text)
    rows = [r for r in csv.reader(io.StringIO(text), delimiter=delimiter) if any(c.strip() for c in r)]
    if not rows:
        raise ValueError(f"{source_name}: file is empty")

    header = rows[0]
    header_is_labels = not all(_is_float(c) for c in header[:2] if c.strip())
    data_rows = rows[1:] if header_is_labels else rows
    if not data_rows:
        raise ValueError(f"{source_name}: no data rows below the header")

    n_cols = max(len(r) for r in data_rows)
    if n_cols < 2:
        raise ValueError(f"{source_name}: need at least 2 columns (wavelength + value)")

    warnings: list[str] = []

    if n_cols == 2:
        sample_code = _two_column_sample_code(header if header_is_labels else None, source_name)
        wavelengths, values = [], []
        for r in data_rows:
            if len(r) < 2 or not r[0].strip():
                continue
            wavelengths.append(_parse_float(r[0]))
            values.append(_parse_float(r[1]))
        scale = _wavelength_scale(defaults.wavelength_unit, wavelengths)
        wavelengths = [w * scale for w in wavelengths]
        sample, spectrum = _build_pair(sample_code, wavelengths, values, source_name, defaults, warnings)
        return ImportResult(samples=[sample], spectra=[spectrum], warnings=warnings)

    # Matrix layout: column 0 = wavelength, columns 1..n = named spectra.
    if not header_is_labels:
        raise ValueError(
            f"{source_name}: matrix CSV (>2 columns) needs a header row naming each spectrum"
        )
    sample_codes = [h.strip() for h in header[1:]]
    wavelengths: list[float] = []
    columns: list[list[float]] = [[] for _ in sample_codes]
    for r in data_rows:
        if not r[0].strip():
            continue
        wavelengths.append(_parse_float(r[0]))
        for i in range(len(sample_codes)):
            token = r[i + 1] if i + 1 < len(r) else ""
            columns[i].append(_parse_float(token))
    scale = _wavelength_scale(defaults.wavelength_unit, wavelengths)
    wavelengths = [w * scale for w in wavelengths]

    samples, spectra = [], []
    seen_codes: set[str] = set()
    for code, values in zip(sample_codes, columns):
        if not code:
            warnings.append("skipped a column with an empty header")
            continue
        if code in seen_codes:
            warnings.append(f"column {code!r} appears more than once; only the first was imported")
            continue
        seen_codes.add(code)
        try:
            sample, spectrum = _build_pair(code, wavelengths, values, source_name, defaults, warnings)
        except ValueError as exc:
            warnings.append(f"{code}: skipped ({exc})")
            continue
        samples.append(sample)
        spectra.append(spectrum)
    if not spectra:
        raise ValueError(f"{source_name}: no column held at least 2 numeric values")
    return ImportResult(samples=samples, spectra=spectra, warnings=warnings)


# ---------------------------------------------------------------------------
# ASD field-spectrometer text/CSV export
# ---------------------------------------------------------------------------
def import_asd_text(
    text: str, source_name: str, defaults: ImportDefaults = ImportDefaults()
) -> ImportResult:
    """Parses an ASD ViewSpecPro/Indico text export: an optional block of
    ``key: value`` / ``key = value`` metadata lines, followed by a
    two-column (whitespace/comma/tab-separated) wavelength/reflectance
    table."""

    lines = text.splitlines()
    metadata: dict[str, str] = {}
    data_start = None
    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            continue
        tokens = [t for t in re.split(r"[,\t ]+", stripped) if t]
        if len(tokens) >= 2 and _is_float(tokens[0]) and _is_float(tokens[1]):
            data_start = i
            break
        for sep in (":", "="):
            if sep in stripped:
                key, _, value = stripped.partition(sep)
                metadata[key.strip().lower()] = value.strip()
                break

    if data_start is None:
        raise ValueError(f"{source_name}: could not find a numeric wavelength/reflectance data table")

    wavelengths, values = [], []
    for line in lines[data_start:]:
        stripped = line.strip()
        if not stripped:
            continue
        tokens = [t for t in re.split(r"[,\t ]+", stripped) if t]
        if len(tokens) < 2 or not _is_float(tokens[0]) or not _is_float(tokens[1]):
            continue
        wavelengths.append(float(tokens[0]))
        values.append(float(tokens[1]))

    if len(wavelengths) < 2:
        raise ValueError(f"{source_name}: fewer than 2 valid data rows found")
    scale = _wavelength_scale(defaults.wavelength_unit, wavelengths)
    wavelengths = [w * scale for w in wavelengths]

    sample_code = metadata.get("file name") or os.path.splitext(os.path.basename(source_name))[0]
    instrument = metadata.get("instrument") or defaults.instrument or "ASD FieldSpec"
    illumination = metadata.get("illumination") or defaults.illumination

    warnings: list[str] = []
    sample, spectrum = _build_pair(
        sample_code, wavelengths, values, source_name, defaults, warnings,
        instrument=instrument, illumination=illumination,
    )
    return ImportResult(samples=[sample], spectra=[spectrum], warnings=warnings)


# ---------------------------------------------------------------------------
# ENVI spectral library (.sli/.esl + .hdr)
# ---------------------------------------------------------------------------
_ENVI_DTYPES: dict[int, str] = {
    1: "u1",
    2: "i2",
    3: "i4",
    4: "f4",
    5: "f8",
    12: "u2",
    13: "u4",
    14: "i8",
    15: "u8",
}


def parse_envi_header(hdr_text: str) -> dict[str, str | list[str]]:
    """Parses an ENVI ``.hdr`` file into a ``{lowercased key: value}`` dict.
    Values are either a plain string or, for ``{a, b, c}`` list syntax
    (which may itself span multiple lines), a list of strings."""

    text = hdr_text.replace("\r\n", "\n")
    result: dict[str, str | list[str]] = {}
    # Strip a leading "ENVI" magic line if present.
    if text.lstrip().startswith("ENVI"):
        text = text.lstrip()[4:]
    for match in re.finditer(r"([^\n=]+?)\s*=\s*({[^}]*}|[^\n]*)", text):
        key = match.group(1).strip().lower()
        raw_value = match.group(2).strip()
        if raw_value.startswith("{"):
            inner = raw_value.strip("{}")
            items = [v.strip() for v in inner.split(",")]
            result[key] = [v for v in items if v != ""] if inner.strip() else []
        else:
            result[key] = raw_value
    return result


def _header_floats(header: dict, key: str) -> list[float]:
    value = header.get(key, [])
    if isinstance(value, str):
        value = [value]
    return [float(v) for v in value]


def _header_int(header: dict, key: str, default: int) -> int:
    value = header.get(key, default)
    if isinstance(value, list):
        value = value[0] if value else default
    return int(float(value))


def import_envi_library(
    hdr_text: str,
    binary_data: bytes,
    source_name: str,
    defaults: ImportDefaults = ImportDefaults(),
) -> ImportResult:
    """Reads an ENVI spectral-library ``.hdr`` + binary pair, in either
    layout found in the wild:

    - the **standard** one written by ENVI itself and by the ``spectral``
      package: ``samples`` = number of wavelengths, ``lines`` = number of
      spectra, ``bands = 1`` (one spectrum per image row);
    - the transposed one: ``samples = 1``, ``bands`` = number of
      wavelengths, with BSQ, BIL or BIP interleave.

    Any of ENVI's common integer/float data types is accepted. ``data
    ignore value`` samples become NaN; a missing or ``Unknown``
    ``wavelength units`` is inferred from the wavelength values."""

    header = parse_envi_header(hdr_text)

    samples_dim = _header_int(header, "samples", 1)
    lines = _header_int(header, "lines", 0)
    bands = _header_int(header, "bands", 1)
    if lines <= 0 or bands <= 0 or samples_dim <= 0:
        raise ValueError(f"{source_name}: header must specify positive 'samples', 'lines' and 'bands'")
    if bands == 1 and samples_dim > 1:
        layout, n_wavelengths = "rows", samples_dim
    elif samples_dim == 1:
        layout, n_wavelengths = "bands", bands
    else:
        raise ValueError(
            f"{source_name}: this is an image ({samples_dim} x {lines} pixels x {bands} bands), not a "
            "spectral library — load it as a raster layer and use Pick pixel instead"
        )

    data_type = _header_int(header, "data type", 4)
    if data_type not in _ENVI_DTYPES:
        raise ValueError(f"{source_name}: unsupported ENVI data type code {data_type}")
    byte_order = _header_int(header, "byte order", 0)
    endian = ">" if byte_order == 1 else "<"
    dtype = np.dtype(endian + _ENVI_DTYPES[data_type])
    header_offset = _header_int(header, "header offset", 0)
    interleave = str(header.get("interleave", "bsq")).strip().lower()

    expected_count = lines * bands * samples_dim
    available = max(len(binary_data) - header_offset, 0) // dtype.itemsize
    if available < expected_count:
        raise ValueError(
            f"{source_name}: expected {expected_count} values ({lines} spectra x {n_wavelengths} wavelengths), "
            f"but the binary file only holds {available}"
        )
    raw = np.frombuffer(binary_data, dtype=dtype, count=expected_count, offset=header_offset)

    if interleave not in ("bsq", "bil", "bip"):
        raise ValueError(f"{source_name}: unsupported interleave {interleave!r} (expected bsq/bil/bip)")
    if layout == "rows" or interleave in ("bil", "bip"):
        # One spectrum per row: with bands = 1 every interleave is the same
        # byte order, and with samples = 1 BIL/BIP are too.
        matrix = raw.reshape(lines, n_wavelengths)
    else:  # samples = 1, band-sequential: all spectra's band 1, then band 2, ...
        matrix = raw.reshape(bands, lines).T
    matrix = matrix.astype(np.float64)

    wavelengths = _header_floats(header, "wavelength")
    if len(wavelengths) != n_wavelengths:
        raise ValueError(
            f"{source_name}: header 'wavelength' list has {len(wavelengths)} entries, expected {n_wavelengths}"
        )
    scale = _wavelength_scale(str(header.get("wavelength units", defaults.wavelength_unit)), wavelengths)
    wavelengths_nm = [w * scale for w in wavelengths]

    names = header.get("spectra names", [])
    if isinstance(names, str):
        names = [names]
    if len(names) != lines:
        names = [f"spectrum_{i + 1}" for i in range(lines)]

    scale_factor_raw = header.get("reflectance scale factor")
    scale_factor = float(scale_factor_raw) if isinstance(scale_factor_raw, str) and _is_float(scale_factor_raw) else None
    ignore_raw = header.get("data ignore value")
    ignore_value = float(ignore_raw) if isinstance(ignore_raw, str) and _is_float(ignore_raw) else None

    samples_out, spectra_out, warnings = [], [], []
    seen: set[str] = set()
    for i in range(lines):
        values = matrix[i, :].copy()
        if ignore_value is not None:
            values[values == ignore_value] = np.nan
        if scale_factor:
            values = values / scale_factor
        name = names[i] if names[i] not in seen else f"{names[i]} ({i + 1})"
        seen.add(name)
        try:
            sample, spectrum = _build_pair(name, wavelengths_nm, values, source_name, defaults, warnings)
        except ValueError as exc:
            warnings.append(f"{name}: skipped ({exc})")
            continue
        samples_out.append(sample)
        spectra_out.append(spectrum)

    return ImportResult(samples=samples_out, spectra=spectra_out, warnings=warnings)


# ---------------------------------------------------------------------------
# Dispatcher
# ---------------------------------------------------------------------------
SUPPORTED_EXTENSIONS = (".csv", ".tsv", ".txt", ".hdr")


def import_file(
    path: str, defaults: ImportDefaults = ImportDefaults(), *, paired_binary_path: str | None = None
) -> ImportResult:
    """Picks an importer by extension and reads from disk.

    ENVI headers (``.hdr``) need a paired binary file — pass its path
    explicitly via ``paired_binary_path``, or it is guessed by trying the
    same basename with ``.sli``, ``.esl``, ``.bin``, or no extension.
    """

    ext = os.path.splitext(path)[1].lower()
    if ext == ".hdr":
        binary_path = paired_binary_path
        if binary_path is None:
            stem = path[: -len(ext)]
            for candidate_ext in (".sli", ".esl", ".bin", ""):
                candidate = stem + candidate_ext
                if os.path.isfile(candidate) and candidate != path:
                    binary_path = candidate
                    break
        if binary_path is None or not os.path.isfile(binary_path):
            raise FileNotFoundError(
                f"{path}: could not find the paired ENVI binary file (.sli/.esl/.bin)"
            )
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            hdr_text = fh.read()
        with open(binary_path, "rb") as fh:
            binary_data = fh.read()
        return import_envi_library(hdr_text, binary_data, os.path.basename(binary_path), defaults)

    if ext == ".asd":
        raise NotImplementedError(
            f"{path}: raw ASD binary files are not supported. Export to text/CSV from ASD's "
            "ViewSpecPro or Indico software first, then import the exported .txt/.csv file."
        )

    with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
        text = fh.read()

    if ext in (".csv", ".tsv", ".txt"):
        # Generic CSV/TSV files start with data or a single simple header
        # row; ASD text exports carry a multi-line metadata preamble before
        # the data table, which trips up the generic parser — fall back to
        # the ASD parser (which expects exactly that preamble) in that case.
        try:
            return import_generic_csv(text, os.path.basename(path), defaults)
        except ValueError as generic_error:
            try:
                return import_asd_text(text, os.path.basename(path), defaults)
            except ValueError:
                raise generic_error from None

    raise ValueError(f"{path}: unsupported file extension {ext!r}")
