"""Real-world-shaped quick-start spectral library: soil and vegetation
targets, matching CLAUDE.md's testing focus and the plan's "crops, soils,
vegetation types" use cases.

**Honesty note**: these are *physically plausible synthetic spectra* —
built from the well-documented reflectance shapes of vegetation (chlorophyll
absorption in blue/red, the red edge, the NIR plateau, water absorption at
1450/1940 nm) and soil (a smooth rising VIS-NIR continuum modulated by
organic-matter darkening, iron-oxide absorption near 880 nm, and
clay/moisture absorption near 1400/1900/2200 nm) — not measurements of real
samples. They exist so the plugin has an in-app quick start and the test
suite has realistic-shaped fixtures without depending on network access to
an external spectral-library archive. For real reference spectra, import
your own field/ASD/ENVI data, or fetch entries from the USGS Spectral
Library or ECOSTRESS Spectral Library (see the plan's "Future Extensions").
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np

from .models import Sample, Spectrum


def default_wavelength_grid(start_nm: float = 400.0, end_nm: float = 2400.0, step_nm: float = 5.0) -> np.ndarray:
    return np.arange(start_nm, end_nm + step_nm / 2, step_nm)


def _gaussian_feature(wavelengths_nm: np.ndarray, center_nm: float, depth: float, width_nm: float) -> np.ndarray:
    return depth * np.exp(-0.5 * ((wavelengths_nm - center_nm) / width_nm) ** 2)


def synthetic_vegetation_spectrum(
    wavelengths_nm: np.ndarray, *, chlorophyll: float = 1.0, water: float = 1.0, seed: int | None = None
) -> np.ndarray:
    """A green-vegetation-canopy-shaped reflectance curve: chlorophyll
    absorption dips (blue/red), a sigmoid red edge, an NIR plateau, and
    water-absorption dips in the SWIR. ``chlorophyll``/``water`` scale the
    corresponding absorption depth (>1 = more pigment/moisture than a
    reference healthy canopy, <1 = senescent/stressed)."""

    w = np.asarray(wavelengths_nm, dtype=np.float64)
    # Canopy vigor (LAI/structure proxy) tracks pigment and water content together:
    # a senescing/stressed canopy loses NIR brightness (structure, background soil
    # exposure) as well as chlorophyll, not just the red/blue absorption depth.
    vigor = 0.5 * (chlorophyll + water)
    red_edge_center, red_edge_width = 720.0, 12.0
    vis_base, nir_plateau = 0.06, 0.30 + 0.20 * vigor
    logistic = 1.0 / (1.0 + np.exp(-(w - red_edge_center) / red_edge_width))
    refl = vis_base + (nir_plateau - vis_base) * logistic
    refl += _gaussian_feature(w, 550.0, 0.05, 25.0)  # green reflectance peak
    refl -= chlorophyll * _gaussian_feature(w, 460.0, 0.03, 25.0)
    refl -= chlorophyll * _gaussian_feature(w, 670.0, 0.045, 20.0)
    refl -= np.clip((w - 1300.0), 0.0, 1100.0) / 1100.0 * 0.15  # gradual SWIR decline past the NIR plateau
    refl -= water * _gaussian_feature(w, 980.0, 0.015, 20.0)
    refl -= water * _gaussian_feature(w, 1450.0, 0.15, 30.0)
    refl -= water * _gaussian_feature(w, 1940.0, 0.18, 35.0)
    if seed is not None:
        refl = refl + np.random.default_rng(seed).normal(0.0, 0.004, size=w.shape)
    return np.clip(refl, 0.001, 0.95)


def synthetic_soil_spectrum(
    wavelengths_nm: np.ndarray,
    *,
    organic_matter: float = 0.3,
    iron_oxide: float = 0.3,
    moisture: float = 0.2,
    seed: int | None = None,
) -> np.ndarray:
    """A soil-shaped reflectance curve: a smooth, saturating rise from VIS
    to NIR (darkened by ``organic_matter``), a broad iron-oxide charge-
    transfer absorption near 880 nm (``iron_oxide``), and clay/water
    absorption near 1400/1900/2200 nm (``moisture``). All three parameters
    are conventionally in ``[0, 1]``."""

    w = np.asarray(wavelengths_nm, dtype=np.float64)
    albedo = 0.55 - 0.35 * organic_matter
    slope = 0.00015 * (1.0 - 0.5 * organic_matter)
    refl = albedo * (0.3 + 0.7 * (1.0 - np.exp(-slope * (w - 350.0))))
    refl -= iron_oxide * _gaussian_feature(w, 880.0, 0.05, 80.0)
    refl -= iron_oxide * 0.5 * _gaussian_feature(w, 600.0, 0.02, 60.0)
    refl -= moisture * _gaussian_feature(w, 1400.0, 0.06, 25.0)
    refl -= moisture * _gaussian_feature(w, 1900.0, 0.08, 30.0)
    refl -= 0.4 * _gaussian_feature(w, 2200.0, 0.04, 20.0)  # clay Al-OH feature, largely moisture-independent
    if seed is not None:
        refl = refl + np.random.default_rng(seed).normal(0.0, 0.003, size=w.shape)
    return np.clip(refl, 0.01, 0.6)


_GENERATORS: dict[str, Callable[..., np.ndarray]] = {
    "vegetation": synthetic_vegetation_spectrum,
    "soil": synthetic_soil_spectrum,
}


@dataclass(frozen=True)
class ExampleSpectrumSpec:
    id: str
    label: str
    category: str  # "Vegetation" or "Soil"
    sample_type: str  # matches models.SAMPLE_TYPES
    description: str
    generator: str  # key into _GENERATORS
    params: dict[str, Any] = field(default_factory=dict)


EXAMPLES: tuple[ExampleSpectrumSpec, ...] = (
    ExampleSpectrumSpec(
        id="veg-wheat-healthy",
        label="Healthy wheat canopy (peak growth)",
        category="Vegetation",
        sample_type="vegetation",
        description="Vigorous, high-chlorophyll, well-watered wheat canopy near peak growth.",
        generator="vegetation",
        params={"chlorophyll": 1.2, "water": 1.15},
    ),
    ExampleSpectrumSpec(
        id="veg-wheat-senescent",
        label="Senescent (drying) wheat canopy",
        category="Vegetation",
        sample_type="vegetation",
        description="Late-season wheat approaching harvest: reduced chlorophyll and leaf water content.",
        generator="vegetation",
        params={"chlorophyll": 0.35, "water": 0.35},
    ),
    ExampleSpectrumSpec(
        id="veg-maize-irrigated",
        label="Irrigated maize canopy",
        category="Vegetation",
        sample_type="vegetation",
        description="Well-irrigated maize under active growth, central-valley-style row crop.",
        generator="vegetation",
        params={"chlorophyll": 1.3, "water": 1.2},
    ),
    ExampleSpectrumSpec(
        id="veg-maize-stressed",
        label="Water-stressed maize canopy",
        category="Vegetation",
        sample_type="vegetation",
        description="Maize under drought/deficit-irrigation stress: reduced leaf water content.",
        generator="vegetation",
        params={"chlorophyll": 0.85, "water": 0.5},
    ),
    ExampleSpectrumSpec(
        id="soil-sandy-bare",
        label="Bare sandy soil (low organic matter)",
        category="Soil",
        sample_type="soil",
        description="Bright, low-organic-matter sandy soil typical of arid/semi-arid cropland.",
        generator="soil",
        params={"organic_matter": 0.05, "iron_oxide": 0.15, "moisture": 0.10},
    ),
    ExampleSpectrumSpec(
        id="soil-organic-dark",
        label="Dark organic-rich topsoil",
        category="Soil",
        sample_type="soil",
        description="Dark, high-organic-matter topsoil (e.g. temperate grassland/forest A-horizon).",
        generator="soil",
        params={"organic_matter": 0.80, "iron_oxide": 0.20, "moisture": 0.30},
    ),
    ExampleSpectrumSpec(
        id="soil-lateritic-iron",
        label="Iron-rich lateritic soil",
        category="Soil",
        sample_type="soil",
        description="Strongly weathered, iron-oxide-rich tropical/subtropical soil.",
        generator="soil",
        params={"organic_matter": 0.10, "iron_oxide": 0.90, "moisture": 0.15},
    ),
    ExampleSpectrumSpec(
        id="soil-clay-moist",
        label="Moist clay-rich soil",
        category="Soil",
        sample_type="soil",
        description="Fine-textured, clay-rich soil at moderate-to-high moisture content.",
        generator="soil",
        params={"organic_matter": 0.30, "iron_oxide": 0.30, "moisture": 0.70},
    ),
)

EXAMPLES_BY_ID: dict[str, ExampleSpectrumSpec] = {e.id: e for e in EXAMPLES}


def build_example_pair(
    spec: ExampleSpectrumSpec, wavelengths_nm: np.ndarray | None = None, seed: int | None = 0
) -> tuple[Sample, Spectrum]:
    if wavelengths_nm is None:
        wavelengths_nm = default_wavelength_grid()
    values = _GENERATORS[spec.generator](wavelengths_nm, seed=seed, **spec.params)
    sample = Sample(
        id=None,
        library_id=None,
        sample_code=spec.id,
        sample_type=spec.sample_type,
        notes=spec.description,
        metadata={"quick_start_category": spec.category},
    )
    spectrum = Spectrum(
        id=None,
        sample_id=None,
        wavelengths_nm=tuple(float(w) for w in wavelengths_nm),
        values=tuple(float(v) for v in values),
        value_type="reflectance",
        instrument="synthetic (quick-start example)",
        quality_flag="good",
        source_file="",
    )
    return sample, spectrum


def build_example_pairs(
    wavelengths_nm: np.ndarray | None = None, seed: int | None = 0
) -> list[tuple[Sample, Spectrum]]:
    return [build_example_pair(spec, wavelengths_nm, seed) for spec in EXAMPLES]
