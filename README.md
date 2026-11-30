# Spectral Library & Field Spectroscopy Manager

A native QGIS plugin for managing field/lab spectral libraries alongside
hyperspectral and multispectral imagery: a central GeoPackage-backed store,
spatial linkage to your own vector layers, click-a-pixel comparison against
imagery, research-grade pre-processing, and ML-ready dataset export.

## What it does

- **Spectral library store** — a single GeoPackage/SQLite file holding
  `libraries`, `samples` and `spectra` tables (spectra as packed float64
  arrays, so a "table" of variable-length, thousand-band ASD spectra is a
  first-class QGIS Browser entry, not a side-channel database).
- **Importers** for generic CSV/TSV (two-column or multi-spectrum matrix
  layout), ENVI spectral libraries (`.hdr` + `.sli`/`.esl`), and ASD
  ViewSpecPro/Indico text exports.
- **Spatial linkage** — a 3-step wizard matches sample codes to features in
  any QGIS vector layer, and can add a styled point layer to the map.
- **Pick pixel, from any image** — click a pixel of any raster QGIS can
  open to plot its spectrum. Supported inputs:
  - hyperspectral: ENVI, EnMAP/EMIT/PRISMA GeoTIFF, NetCDF cubes;
  - multispectral stacks, including per-band files: Landsat
    `…_SR_B4.TIF` and Sentinel-2 `…_B04_10m.jp2` are assembled into one
    spectrum automatically;
  - drone cameras, RGB photos and orthomosaics;
  - JPEG2000, GeoPackage, VRT, ERDAS IMG and COGs.

  The spectrum is ranked against the current library (or all libraries) by
  spectral angle, correlation, RMSE or spectral information divergence. For
  a known sensor, library spectra are first convolved to the raster's own
  bands.
  - **Wavelengths** come from the file's metadata (GDAL IMAGERY, ENVI,
    SENTINEL2 driver, NetCDF wavelength dimensions), band names, sensor band
    codes (`B04`, `B8A`, `SR_B4`), RGB colour bands, or 20+ built-in sensor
    profiles. Alpha bands and ENVI bad bands are excluded.
  - **Reflectance scaling** is decided once per layer: from file metadata,
    ENVI scale factors, or product rules (Landsat C2 L2; Sentinel-2 L2A
    baseline 04+, with the −1000 offset verified against the data).
  - **Raster settings** override any of this per layer, and are saved in
    the QGIS project.
  - Average 1×1, 3×3 or 5×5 windows (plotted with a ±1σ envelope), **pin**
    pixels to compare them, see **spectral indices** (NDVI, NDWI, NDMI, NBR,
    BSI, NDSI, CAI, red-edge position, ExG/VARI) with a sample-type
    suggestion, and **save pixels to a library** with their location, to
    build image-endmember or training libraries.
- **Pre-processing** — sensor bandpass resampling by spectral-response
  integration (Sentinel-2, Landsat 8/9, EnMAP, PRISMA, EMIT, or your own
  custom sensor profile), continuum
  removal, 4 normalization methods, Savitzky-Golay smoothing, and an
  SNR/view-angle/sun-angle quality-flag heuristic.
- **ML export** — CSV/Parquet tables with metadata columns, optional
  class-balanced sampling, on the native grid or simulating a sensor's bands.
- **Robust imports** — descending/duplicated wavelengths, micrometres,
  percent reflectance, masked bands and both ENVI spectral-library layouts
  are handled automatically, with every change listed in the import report.
- **External reference libraries** (Import ▸ External libraries):
  - **ecosis.org** — live search against its public API; preview and
    selectively import spectra, nothing pre-downloaded.
  - **JHU / ASTER / ECOSTRESS** and **USGS Spectral Library (SP07)** —
    point the plugin at an archive you've downloaded once through the
    publisher's own site (both gate their bulk downloads, so this can't be
    automated — see the in-app help text for exact links) and it indexes +
    imports every matching spectrum, with category filtering.
- **Cross-library resampling** (Tools ▸ Resample a library) — linearly
  interpolate every spectrum in one library onto another library's (or one
  of its reference spectra's) wavelength grid, for direct comparison
  across libraries measured on different instruments.
- Ships an in-app **soil & vegetation example** library (Import ▸
  Example spectra) of
  physically-plausible synthetic spectra (see
  `spectral_library_manager/core/examples.py` for exactly what that means
  and why) so there's something to explore immediately.

## Interface

The dock adapts to its width:

- **wide:** three columns (libraries | spectra | plot);
- **medium:** two columns;
- **narrow:** a stacked side panel with an icon-only toolbar.

The plot shows the spectral regions (VIS/NIR/SWIR), a visible-light colour
strip and the atmospheric water-vapour bands, and reads out every curve
under the mouse. It offers reflectance, continuum-removed, normalized and
first-derivative views, and copies, saves (PNG/SVG/PDF) or exports the
plotted values as CSV. It follows QGIS's light or dark theme.

## Tested on real data

Version 1.5.0 was exercised end to end inside QGIS 4.0.3 with:

- **Soil:** 40 OSSL VisNIR lab spectra (KSSL and ICRAF-ISRIC). All 40 were
  suggested as soil.
- **Hyperspectral imagery:** an EnMAP L2A scene of Potsdam (DLR, 24 Jul
  2022) with land-cover-labelled ground points. Image endmembers were saved
  and used to classify held-out pixels by SAM.
- **Multispectral imagery:** a Sentinel-2 L2A scene of California's Central
  Valley (29 Jul 2024), as a stacked GeoTIFF and as per-band product files.
  Both read the same reflectance, and bare fields matched real ICRAF soil
  spectra.

See `CHANGELOG.md` for the findings this produced.

## Installing into QGIS

1. Copy (or symlink — see `scripts/dev_install.ps1`)
   `spectral_library_manager/` into your QGIS profile's
   `python/plugins/` folder.
2. Enable it in QGIS's Plugin Manager.
3. Open it via the toolbar icon or Plugins menu.

The plugin needs `scipy`/`matplotlib` (and, optionally, `pyarrow` for
Parquet export and `spectral` for the JHU/ASTER/ECOSTRESS/USGS-SP07
importers) — not always bundled with QGIS's own Python. If any are
missing, clicking the toolbar icon opens **Plugins → Spectral Manager →
Spectral Manager Settings…** instead of the dock: a package-status table
plus an "Install Dependencies" button that downloads a standalone Python
interpreter and installs everything into an isolated
`~/.qgis_spectral_manager/` environment, leaving QGIS's own Python
untouched. See `docs/ARCHITECTURE.md`'s "Dependency installer" section for
how it works.

## Development

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements-dev.txt
.\.venv\Scripts\pytest tests/                                    # core logic + import/construction checks
$env:SPECTRAL_MANAGER_QT_BINDING="PyQt6"; .\.venv\Scripts\pytest tests/test_plugin_imports.py
.\.venv\Scripts\pytest tests/ -m live                             # hits the real ecosis.org API, needs network
```

See `docs/ARCHITECTURE.md` for how the codebase is organized and why, and
`docs/MANUAL_TEST_CHECKLIST.md` for the GUI smoke test to run inside real
QGIS (this repo's automated tests cover everything they can without a QGIS
install — see that doc for exactly what's left to check by hand).

## License

GPL-3.0 (see `LICENSE`) — required for QGIS Plugin Repository submission.
