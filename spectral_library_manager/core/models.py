"""Dataclasses shared across storage, importers, processing and the UI.

Spectra are kept as plain ``tuple[float, ...]`` here (not ``numpy.ndarray``)
so the dataclasses stay hashable/serializable and trivial to unit test;
:meth:`Spectrum.as_arrays` is the single conversion point into ``numpy`` for
the numerical routines in :mod:`processing` and :mod:`similarity`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

SAMPLE_TYPES: frozenset[str] = frozenset(
    {"soil", "vegetation", "water", "mineral", "rock", "snow_ice", "urban", "other"}
)

VALUE_TYPES: frozenset[str] = frozenset({"reflectance", "radiance", "transmittance"})

QUALITY_FLAGS: frozenset[str] = frozenset({"good", "warn", "bad", "unverified"})


@dataclass(frozen=True)
class SensorBand:
    """One spectral band of a sensor's response, approximated as a Gaussian
    centered at ``center_nm`` with full-width-at-half-maximum ``fwhm_nm``."""

    index: int
    name: str
    center_nm: float
    fwhm_nm: float

    def __post_init__(self) -> None:
        if self.center_nm <= 0:
            raise ValueError(f"band {self.name!r}: center_nm must be positive, got {self.center_nm}")
        if self.fwhm_nm <= 0:
            raise ValueError(f"band {self.name!r}: fwhm_nm must be positive, got {self.fwhm_nm}")


@dataclass(frozen=True)
class SensorProfile:
    """A sensor's band set, used to resample library/pixel spectra onto a
    common wavelength grid for cross-sensor comparison."""

    key: str
    label: str
    bands: tuple[SensorBand, ...]
    is_builtin: bool = False

    def __post_init__(self) -> None:
        if not self.key:
            raise ValueError("sensor key must not be empty")
        if not self.bands:
            raise ValueError(f"sensor {self.key!r} must have at least one band")

    @property
    def n_bands(self) -> int:
        return len(self.bands)

    @property
    def centers_nm(self) -> tuple[float, ...]:
        return tuple(b.center_nm for b in self.bands)

    @property
    def fwhms_nm(self) -> tuple[float, ...]:
        return tuple(b.fwhm_nm for b in self.bands)

    @property
    def band_names(self) -> tuple[str, ...]:
        return tuple(b.name for b in self.bands)


@dataclass
class Library:
    """A named collection of samples (e.g. one field campaign or one
    mineral reference set)."""

    id: int | None
    name: str
    description: str = ""
    created_at: str = ""

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("library name must not be empty")


@dataclass
class Sample:
    """A physical sample/measurement location. May be linked to a feature in
    a QGIS vector layer (``layer_id`` + ``feature_fid``) and can carry
    multiple :class:`Spectrum` records (repeat measurements, sensors, dates)."""

    id: int | None
    library_id: int | None
    sample_code: str
    sample_type: str
    collected_at: str | None = None
    longitude: float | None = None
    latitude: float | None = None
    layer_id: str | None = None
    feature_fid: int | None = None
    notes: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.sample_code.strip():
            raise ValueError("sample_code must not be empty")
        if self.sample_type not in SAMPLE_TYPES:
            raise ValueError(
                f"sample_type {self.sample_type!r} not in {sorted(SAMPLE_TYPES)}"
            )

    @property
    def is_linked(self) -> bool:
        return self.layer_id is not None and self.feature_fid is not None

    @property
    def has_location(self) -> bool:
        return self.longitude is not None and self.latitude is not None


@dataclass
class Spectrum:
    """One measured spectrum: a strictly increasing wavelength grid (nm) and
    matching values (reflectance/radiance/transmittance)."""

    id: int | None
    sample_id: int | None
    wavelengths_nm: tuple[float, ...]
    values: tuple[float, ...]
    value_type: str = "reflectance"
    instrument: str = ""
    illumination: str = ""
    measured_at: str | None = None
    view_zenith_deg: float | None = None
    view_azimuth_deg: float | None = None
    sun_zenith_deg: float | None = None
    snr: float | None = None
    quality_flag: str = "unverified"
    source_file: str = ""

    def __post_init__(self) -> None:
        if len(self.wavelengths_nm) != len(self.values):
            raise ValueError(
                f"wavelengths_nm ({len(self.wavelengths_nm)}) and values "
                f"({len(self.values)}) must have equal length"
            )
        if len(self.wavelengths_nm) < 2:
            raise ValueError("a spectrum needs at least 2 bands")
        for a, b in zip(self.wavelengths_nm, self.wavelengths_nm[1:]):
            if b <= a:
                raise ValueError("wavelengths_nm must be strictly increasing")
        if self.value_type not in VALUE_TYPES:
            raise ValueError(f"value_type {self.value_type!r} not in {sorted(VALUE_TYPES)}")
        if self.quality_flag not in QUALITY_FLAGS:
            raise ValueError(f"quality_flag {self.quality_flag!r} not in {sorted(QUALITY_FLAGS)}")

    @property
    def n_bands(self) -> int:
        return len(self.wavelengths_nm)

    @property
    def wavelength_range_nm(self) -> tuple[float, float]:
        return self.wavelengths_nm[0], self.wavelengths_nm[-1]

    def as_arrays(self):
        """Return ``(wavelengths_nm, values)`` as ``numpy.ndarray`` (float64)."""

        import numpy as np

        return np.asarray(self.wavelengths_nm, dtype=np.float64), np.asarray(
            self.values, dtype=np.float64
        )

    def replace_values(self, wavelengths_nm, values, **overrides) -> "Spectrum":
        """Return a new :class:`Spectrum` with a different wavelength/value
        grid, carrying over metadata (used after resampling/smoothing)."""

        import numpy as np

        kwargs = dict(
            id=None,
            sample_id=self.sample_id,
            wavelengths_nm=tuple(float(w) for w in np.asarray(wavelengths_nm).ravel()),
            values=tuple(float(v) for v in np.asarray(values).ravel()),
            value_type=self.value_type,
            instrument=self.instrument,
            illumination=self.illumination,
            measured_at=self.measured_at,
            view_zenith_deg=self.view_zenith_deg,
            view_azimuth_deg=self.view_azimuth_deg,
            sun_zenith_deg=self.sun_zenith_deg,
            snr=self.snr,
            quality_flag=self.quality_flag,
            source_file=self.source_file,
        )
        kwargs.update(overrides)
        return Spectrum(**kwargs)


@dataclass(frozen=True)
class SimilarityScore:
    """One similarity comparison between a query spectrum (e.g. a raster
    pixel) and a library spectrum."""

    spectrum_id: int | None
    sample_id: int | None
    sample_code: str
    metric: str
    score: float

    def __post_init__(self) -> None:
        if self.metric not in ("spectral_angle_deg", "correlation", "rmse", "sid"):
            raise ValueError(f"unknown similarity metric {self.metric!r}")


@dataclass
class ImportResult:
    """Summary returned by every importer in :mod:`importers`.

    ``samples`` and ``spectra`` are parallel arrays: ``samples[i]`` is the
    (not-yet-persisted, ``id is None``) sample that owns ``spectra[i]``. One
    physical sample per spectrum is the common case for importers (each CSV
    row / ENVI library record / ASD export is one measurement); the caller
    persists each pair together via ``store.add_sample`` then
    ``store.add_spectrum`` (setting ``sample_id`` from the returned id).
    """

    samples: list[Sample] = field(default_factory=list)
    spectra: list[Spectrum] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def n_imported(self) -> int:
        return len(self.spectra)
