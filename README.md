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
- **Image-pixel interaction** — click a hyperspectral/multispectral raster
  pixel to plot its spectrum, ranked against the current library (or all
  libraries) by spectral angle, correlation, RMSE or spectral information
  divergence. Works in any project CRS; wavelengths come from the raster's
  own metadata, or from a sensor profile recognised by band count
  (Sentinel-2 L1C/L2A, Landsat 8/9). For a known sensor, library spectra are
  convolved to its bands before comparison.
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
