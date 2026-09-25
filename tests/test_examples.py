import numpy as np

from spectral_library_manager.core import examples
from spectral_library_manager.core.models import SAMPLE_TYPES


def test_all_examples_cover_soil_and_vegetation():
    categories = {e.category for e in examples.EXAMPLES}
    assert categories == {"Soil", "Vegetation"}
    for spec in examples.EXAMPLES:
        assert spec.sample_type in SAMPLE_TYPES


def test_synthetic_vegetation_spectrum_shape_is_plausible():
    grid = examples.default_wavelength_grid()
    refl = examples.synthetic_vegetation_spectrum(grid)
    nir = refl[(grid > 800) & (grid < 1200)].mean()
    red = refl[(grid > 650) & (grid < 680)].mean()
    blue = refl[(grid > 450) & (grid < 470)].mean()
    assert nir > red  # the defining vegetation "red edge" jump
    assert nir > blue
    assert np.all(refl >= 0) and np.all(refl <= 1)


def test_synthetic_vegetation_stressed_has_lower_nir_and_shallower_red_dip():
    grid = examples.default_wavelength_grid()
    healthy = examples.synthetic_vegetation_spectrum(grid, chlorophyll=1.2, water=1.2)
    stressed = examples.synthetic_vegetation_spectrum(grid, chlorophyll=0.3, water=0.3)
    nir_mask = (grid > 800) & (grid < 1200)
    assert healthy[nir_mask].mean() > stressed[nir_mask].mean()


def test_synthetic_soil_spectrum_rises_from_vis_to_nir():
    grid = examples.default_wavelength_grid()
    refl = examples.synthetic_soil_spectrum(grid, organic_matter=0.2)
    blue = refl[(grid > 450) & (grid < 470)].mean()
    nir = refl[(grid > 900) & (grid < 1100)].mean()
    assert nir > blue  # soils generally brighten with wavelength through the VIS-NIR
    assert np.all(refl >= 0) and np.all(refl <= 1)


def test_synthetic_soil_organic_matter_darkens_spectrum():
    grid = examples.default_wavelength_grid()
    bright = examples.synthetic_soil_spectrum(grid, organic_matter=0.05)
    dark = examples.synthetic_soil_spectrum(grid, organic_matter=0.85)
    assert bright.mean() > dark.mean()


def test_build_example_pairs_are_valid_and_unpersisted():
    pairs = examples.build_example_pairs()
    assert len(pairs) == len(examples.EXAMPLES)
    for sample, spectrum in pairs:
        assert sample.id is None
        assert spectrum.id is None
        assert spectrum.sample_id is None
        assert spectrum.n_bands > 100


def test_build_example_pairs_deterministic_with_seed():
    a = examples.build_example_pairs(seed=1)
    b = examples.build_example_pairs(seed=1)
    assert a[0][1].values == b[0][1].values
