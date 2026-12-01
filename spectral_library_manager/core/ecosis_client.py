"""Live client for the EcoSIS (ecosis.org) spectral-library REST API.

Unlike JHU/ASTER/ECOSTRESS and USGS SP07 (see :mod:`external_libraries`),
ecosis.org exposes a genuinely open, unauthenticated JSON API
(``https://ecosis.org/api/spectra/search/``), confirmed by hand against
the live service, so this is a true on-demand connector: nothing is
downloaded or cached ahead of time, every search hits the live API.

Uses only the standard library (``urllib``), so it adds no new dependency.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from .cleaning import infer_wavelength_scale, sort_and_deduplicate, to_fraction_if_percent
from .importers import ImportDefaults
from .models import ImportResult, Sample, Spectrum

API_BASE = "https://ecosis.org/api"
USER_AGENT = "speclib-studio-qgis-plugin (+https://github.com/sharadgupta27/speclib-studio)"
# The live API silently caps every page at 100 items, whatever ``stop`` asks for.
MAX_PAGE_SIZE = 100


class EcosisError(Exception):
    """Raised for any network, HTTP, or response-parsing failure talking to ecosis.org."""


def _get_json(url: str, timeout: float = 30.0) -> dict:
    # Only the fixed HTTPS API is ever contacted: no file:// or other schemes.
    if not url.startswith(API_BASE + "/"):
        raise EcosisError(f"refusing to fetch a URL outside {API_BASE}: {url}")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # nosec B310 - https API_BASE only
            raw = response.read().decode("utf-8")
    except urllib.error.URLError as exc:
        raise EcosisError(f"could not reach ecosis.org: {exc}") from exc
    except TimeoutError as exc:
        raise EcosisError(f"ecosis.org request timed out: {exc}") from exc
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise EcosisError(f"ecosis.org returned an unparseable response: {exc}") from exc


@dataclass(frozen=True)
class EcosisSearchResult:
    total: int
    start: int
    stop: int
    items: list[dict] = field(default_factory=list)


def search_spectra(query: str, start: int = 0, stop: int = 50) -> EcosisSearchResult:
    """Free-text search against ecosis.org's individual-spectrum index.

    Each returned item is a raw EcoSIS record: a flat, dataset-defined set
    of metadata fields (varies per contributed dataset: EcoSIS does not
    enforce a fixed schema) plus a ``datapoints`` map of
    ``{wavelength_str: value_str}``. Use :func:`item_to_pair` to convert
    one into this plugin's (Sample, Spectrum) model.
    """

    if stop <= start:
        raise ValueError("stop must be greater than start")
    if stop - start > MAX_PAGE_SIZE:
        raise ValueError(f"request at most {MAX_PAGE_SIZE} spectra per page")
    params = urllib.parse.urlencode({"q": query, "start": start, "stop": stop})
    data = _get_json(f"{API_BASE}/spectra/search/?{params}")
    return EcosisSearchResult(
        total=int(data.get("total", 0)), start=int(data.get("start", start)),
        stop=int(data.get("stop", stop)), items=list(data.get("items", [])),
    )


def search_packages(query: str, start: int = 0, stop: int = 50) -> EcosisSearchResult:
    """Free-text search against ecosis.org's dataset ("package") index:
    useful for browsing by contributed dataset rather than individual
    spectrum."""

    params = urllib.parse.urlencode({"q": query, "start": start, "stop": stop})
    data = _get_json(f"{API_BASE}/package/search/?{params}")
    return EcosisSearchResult(
        total=int(data.get("total", 0)), start=int(data.get("start", start)),
        stop=int(data.get("stop", stop)), items=list(data.get("items", [])),
    )


def _try_float(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _field(item: dict, *names: str):
    """First non-empty value among ``names``, matched case-insensitively:
    EcoSIS datasets are free-form, and the same field shows up as e.g.
    ``Latin Genus`` in one package and ``Latin genus`` in another."""

    lowered = {str(k).strip().lower(): v for k, v in item.items() if k != "datapoints"}
    for name in names:
        value = lowered.get(name.lower())
        if value not in (None, ""):
            return value
    return None


def item_to_pair(item: dict, defaults: ImportDefaults = ImportDefaults()) -> tuple[Sample, Spectrum] | None:
    """Converts one ecosis.org ``/api/spectra/search/`` item into a
    ``(Sample, Spectrum)`` pair. Returns ``None`` if the item has fewer
    than 2 usable (numeric wavelength, numeric value) datapoints.

    Units are decided from the data, not only the labels: many EcoSIS
    records are labelled ``"Percent"`` yet hold fractional reflectance, so
    values are only divided by 100 when they are evidently on a 0-100 scale
    (see :func:`cleaning.to_fraction_if_percent`)."""

    datapoints = item.get("datapoints") or {}
    raw_w, raw_v = [], []
    for wl_key, raw_value in datapoints.items():
        wl = _try_float(wl_key)
        value = _try_float(raw_value)
        if wl is not None and value is not None:
            raw_w.append(wl)
            raw_v.append(value)
    if len(raw_w) < 2:
        return None
    w, v, _notes = sort_and_deduplicate(raw_w, raw_v)
    if w.size < 2:
        return None

    unit_hint = str(_field(item, "wavelengths", "wavelength units") or "").lower()
    if "micro" in unit_hint or unit_hint in ("um", "microns"):
        wl_scale = 1000.0
    elif "nano" in unit_hint or unit_hint == "nm":
        wl_scale = 1.0
    else:
        wl_scale = infer_wavelength_scale(w)
    w = w * wl_scale
    v, _percent_note = to_fraction_if_percent(v, defaults.value_type)

    genus = str(_field(item, "Latin Genus") or "").strip()
    species = str(_field(item, "Latin Species") or "").strip()
    taxon = " ".join(p for p in (genus, species) if p)
    item_id = str(item.get("_id", ""))
    sample_code_base = taxon or str(_field(item, "sample name", "project") or "ecosis_spectrum")
    sample_code = f"{sample_code_base} [{item_id[-8:]}]" if item_id else sample_code_base

    lon = _try_float(_field(item, "Longitude"))
    lat = _try_float(_field(item, "Latitude"))
    if lon is not None and lat is not None and not (-180 <= lon <= 180 and -90 <= lat <= 90):
        lon = lat = None
    notes = " | ".join(
        str(x) for x in (_field(item, "project"), _field(item, "affiliation"), _field(item, "Location Name")) if x
    )

    sample = Sample(
        id=None,
        library_id=defaults.library_id,
        sample_code=sample_code,
        sample_type=defaults.sample_type,
        longitude=lon,
        latitude=lat,
        notes=notes,
        metadata={"source": "ecosis.org", "ecosis_id": item_id},
    )
    spectrum = Spectrum(
        id=None,
        sample_id=None,
        wavelengths_nm=tuple(w.tolist()),
        values=tuple(v.tolist()),
        value_type=defaults.value_type,
        instrument=str(_field(item, "Instrument Model", "instrumentation", "measurement type") or "ecosis.org"),
        source_file=f"https://ecosis.org/package/{item_id}" if item_id else "https://ecosis.org",
    )
    return sample, spectrum


def results_to_import_result(items: list[dict], defaults: ImportDefaults = ImportDefaults()) -> ImportResult:
    samples, spectra, warnings = [], [], []
    for item in items:
        pair = item_to_pair(item, defaults)
        if pair is None:
            warnings.append(f"{item.get('_id', '?')}: no usable numeric datapoints, skipped")
            continue
        samples.append(pair[0])
        spectra.append(pair[1])
    return ImportResult(samples=samples, spectra=spectra, warnings=warnings)
