# Architecture

## Layout

```
spectral_library_manager/
  core/         pure Python: no qgis/PyQt import. Unit tested with plain pytest.
    models.py       dataclasses: Library, Sample, Spectrum, SensorBand, SensorProfile, ...
    db.py           SpectralLibraryStore: the GeoPackage/SQLite-backed store (sqlite3, not OGR)
    sensors.py      built-in sensor band profiles (Sentinel-2 + common stacks, Landsat TM/ETM+/OLI, MODIS,
                    PlanetScope, MicaSense, DJI P4M, RGB camera, EnMAP, PRISMA, EMIT) + band-code lookup
    raster_metadata.py  "any image format" decision rules, pure Python: band wavelengths (IMAGERY, ENVI,
                    SENTINEL2, NetCDF dims, band names, sensor codes), alpha/bad-band exclusion, per-layer
                    reflectance scaling (file metadata, ENVI factor, Landsat C2 / Sentinel-2 L2A product
                    rules, offset verified against the data), per-band file scene grouping
    indices.py      broadband spectral indices + a transparent sample-type suggestion
    help_kb.py      the user guide as data: 34 topics with summary, theory, steps, flowchart nodes, references
    help_engine.py  offline NLP help: tokenise, stem, synonyms, typo correction, BM25 ranking, intent detection
    help_llm.py     optional online answers with Claude (anthropic SDK): cached guide prompt, JSON schema, fallbacks
    importers.py    generic CSV/TSV, ENVI spectral library (both layouts), ASD text export
    cleaning.py     data-driven clean-up shared by all importers: sort/de-duplicate wavelengths,
                    micrometre and percent detection (each change reported as an import warning)
    processing.py   SRF-integrated bandpass resampling, continuum removal, normalization,
                    NaN-aware Savitzky-Golay, quality flags
    similarity.py   spectral angle mapper, correlation, RMSE, SID; rank_library() (optionally
                    convolving library spectra to the query's sensor first)
    exporters.py    ML table building (CSV/Parquet), class-balanced sampling, GeoJSON for map layers
    examples.py     synthetic soil/vegetation quick-start spectra (see its module docstring)
    ecosis_client.py       live ecosis.org REST client (stdlib urllib; genuine on-demand connector)
    external_libraries.py  JHU/ASTER/ECOSTRESS & USGS SP07 *local-archive* importers (optional `spectral` dep)
    dependencies.py         package requirements + pure version-check logic (no qgis import: see below)

  gis/          QGIS-specific glue: imports qgis.core/qgis.gui.
    layers.py           sample locations -> a real QgsVectorLayer, styled by sample type
    linkage.py          sample-code <-> feature matching and persistence for the link wizard
    pixel_extraction.py describe_raster (GDAL/QGIS metadata -> core.raster_metadata.RasterDescription),
                        analyse_layer (-> RasterSpectralSource: channels, wavelengths, scaling; assembles
                        per-band scenes; raises NeedsBandWavelengths), extract_pixel (window read through
                        QgsRasterDataProvider.block, any provider), RasterSettings saved as layer custom
                        properties (travel with the .qgz project)
    map_tool.py          PixelPickMapTool: click-to-extract map tool
    tasks.py             QgsTask wrappers (import, ranking, ecosis search, external-archive import)

  widgets/      Qt widgets composing the main window and its dialogs.
    theme.py                    shared visual identity: icon(name), apply_stylesheet(widget): see below
    library_picker.py           "target library" dropdown + New… button shared by the import dialogs
    smooth_dialog.py            Savitzky-Golay parameters in one validated dialog
    online_libraries_dialog.py  "External libraries" dialog: ecosis.org live search + the two local-archive tabs
    library_resample_dialog.py  "Resample library to another library's grid" dialog
    settings_dialog.py          package-status table + "Install Dependencies" (see below)
    plots.py                    the matplotlib canvas: spectral regions, hover readout, envelope, pins
    plot_panel.py               plot toolbar, pixel inspector card, index chips, ranked matches
    raster_settings_dialog.py   per-layer band wavelengths / bands used / scaling
    save_pixel_dialog.py        save a picked pixel (and pins) as located library samples
    flow_layout.py              wrapping layout for chip rows
    screen_fit.py               keeps windows and dialogs inside the visible screen (fit_rect is pure and unit-tested)
    flowchart.py                QPainter flowchart renderer for process chains (help answers, Save flowchart)
    help_assistant.py           resizable help window: live-ranked question list, one answer, flowchart panel;
                                online settings; install_context_help() for dialogs
  main_window.py    The standalone main window (a QMainWindow, never a dock): store header,
                    one grouped toolbar, hint line, and a responsive work area (3 columns
                    wide / 2 medium / stacked narrow) inside a scroll area. See below.
                    Owns the single SpectralLibraryStore, the per-layer raster analysis cache,
                    the library-pairs and sensor-convolution caches, pins and canvas markers.
  plugin.py         QGIS plugin entry point (initGui/unload); gates the window on venv_manager,
                    opens/raises it, closes it on unload and when QGIS quits.
  python_manager.py Downloads a standalone Python interpreter (astral-sh/python-build-standalone).
  venv_manager.py   Builds an isolated venv from it and installs missing packages into it.
  resources/
    style.qss       the plugin's one stylesheet (buttons, inputs, tables, tabs, ...); palette(...)
                     roles for backgrounds/text so it follows QGIS's active light/dark theme
    icons/          hand-authored line-icon SVG set used via widgets/theme.icon(name)
```

## The main window: standalone, not a dock (1.8)

Up to 1.7 the interface was a `QDockWidget`: it snapped into the QGIS
main window, and on a small screen its fixed-height content was squeezed
and clipped (a dock cannot scroll). `main_window.SpectralManagerWindow` is
now a `QMainWindow` with these deliberate choices:

- **No parent.** A parented top-level window on Windows is "owned" by
  QGIS: no taskbar button, and minimising leaves a stub above the
  desktop. Without a parent it behaves like any application window, so
  `plugin.py` holds the only reference, reuses it on the next click
  (`bring_to_front()` also restores a minimised window), and closes it on
  `unload()` and on `QCoreApplication.aboutToQuit`.
- **Everything scrolls, but only below the true minimum.** The content
  sits in a resizable `QScrollArea`. Such an area gives content that
  reports height-for-width (any word-wrapped label) its *preferred*
  height, which made the whole window scroll even when it was large
  enough; `_ContentLayout` hides height-for-width at the top level so the
  minimum size decides. Measured in QGIS 4 with real data, the wide
  layout needs 571 px of height (fits 1280×680, i.e. 1920×1080 at 150 %)
  and the stacked layout fits 419-464 px of width (depending on the
  picked layer's title).
- **The plot keeps its room.** The pixel card and index chips share
  `plot_panel._FitScrollArea`, which asks for its content's height at the
  current width but may shrink to a few lines and is capped at 35 % of the
  panel; on a short plot the ranked-match legend entries are left to the
  match list (`SpectralCanvas.COMPACT_LEGEND_HEIGHT_IN`).
- **Keep on top / results visible.** A separate window can end up behind
  QGIS while the user clicks the map. "Keep on top of QGIS" sets
  `WindowStaysOnTopHint` (re-showing the window, since changing flags
  hides it); otherwise each picked pixel `raise_()`s the window without
  activating it, so keyboard focus stays on the map canvas.
- **Messages where the user looks.** A real `QgsMessageBar` is embedded at
  the top; `_notify()` falls back to the QGIS bar when the window is hidden
  or minimised (and in the stub test environment, where `qgis.gui` is fake).
- **Screens change.** Geometry is saved in `QgsSettings` and checked on
  restore with `widgets/screen_fit.py` (pure `fit_rect()` plus Qt glue);
  every dialog gets the same check on first show through
  `theme.apply_stylesheet()`. The help window is re-parented to whichever
  window opens it, so it stays above Speclib Studio when that is kept on
  top.

## Visual identity: one stylesheet/icon set, applied everywhere

Qt stylesheets don't cascade across top-level window boundaries: each
dialog is its own top-level `QDialog`, not a child of the main panel's widget
tree, so the main panel loading `style.qss` for itself alone left every
dialog (Import, Export, Sensor Editor, External Libraries, Resample,
Settings) completely unstyled. `widgets/theme.py` centralizes this:
`apply_stylesheet(self)` is called from every dialog's `__init__` (and the
main window's), and `icon(name)` loads/caches an SVG from `resources/icons/` as a
`QIcon`. Icons are monochrome slate (`#455a64`) for buttons on a plain
background; a `-white` variant exists for each icon used on a
`QPushButton#PrimaryButton` (solid teal fill), since a slate icon would
have poor contrast there.

## Why a hand-rolled SQLite store instead of QgsVectorLayer/OGR?

Spectra are variable-length, per-record float arrays (a few dozen bands for
a Sentinel-2-resampled spectrum, thousands for a full-range ASD spectrum).
GeoPackage/OGR models fixed-width attribute schemas well but not this
shape. `core/db.py` stores wavelengths/values as packed `float64` BLOBs in
plain `sqlite3` tables and, when the store file has a `.gpkg` extension,
writes the minimal required GeoPackage system tables
(`gpkg_spatial_ref_sys`, `gpkg_contents`) by hand and registers each table
with `data_type='attributes'`. That is exactly what makes QGIS's Browser
panel and "Add GeoPackage Layer" dialog recognize them as native
(non-spatial) tables: so the file this plugin manages is a first-class
citizen in QGIS, not a side-channel database QGIS knows nothing about.

Sample *locations* are a different story: those are simple points, so
`gis/layers.py` materializes them as a genuine `QgsVectorLayer` (via a
temporary GeoJSON + the OGR provider) whenever the user wants to see them
on the map, styled categorically by sample type.

## Dependency installer: isolated venv, not `pip install` into QGIS's Python

`numpy`/`pandas` usually ship with QGIS's own Python; `scipy`/`matplotlib`
often don't, and `pyarrow`/`spectral` (both optional: Parquet export and
external-library import, respectively) rarely do. Rather than `pip install`
into QGIS's own environment (which can be read-only on macOS app bundles
and some Linux packages, and mixes this plugin's dependencies into every
other plugin's environment), `venv_manager.py` builds an **isolated venv**
at `~/.qgis_spectral_manager/venv`:

1. `core/dependencies.py` checks the *currently running* Python first (pure
   logic, unit tested): most QGIS installs already have some of these, so
   there's nothing to install for those.
2. For whatever's still missing, `python_manager.py` downloads a standalone
   Python interpreter matching QGIS's own Python version from
   [`astral-sh/python-build-standalone`](https://github.com/astral-sh/python-build-standalone)
   (verified reachable for Windows/Linux/macOS at the time this was
   written) via `QgsBlockingNetworkRequest`, not `urllib`, so it respects
   QGIS's configured proxy settings.
3. `venv_manager.create_venv()` builds a venv from that interpreter, and
   `install_dependencies()` pip-installs the missing packages into it.
4. `ensure_venv_packages_available()` prepends the venv's `site-packages`
   to `sys.path` (called once at plugin load, and again right after a
   fresh install) so the packages become importable: including, on
   Windows, registering the venv's `numpy.libs`/`scipy.libs` directories
   via `os.add_dll_directory` so their compiled DLLs resolve correctly
   when imported from QGIS's process rather than the process pip ran in.

This mirrors the pattern used by other QGIS plugins with heavier Python
dependency stacks (e.g. `opengeos/HyperCoast`), scoped down to what this
plugin's actual (much smaller) dependency set needs: plain `pip` is
sufficient here; there was no need for `uv` or the conda-environment
special-casing a plugin with a dozen native-extension dependencies (HDF5,
GDAL, PROJ) requires.

### Hard limit: only one numpy (or scipy/pandas/matplotlib) per process

`numpy` (and `scipy`/`pandas`/`matplotlib`, all pure-Python layers wrapped
around a compiled core) cannot have two different installations coexist
in one Python process. The compiled core (e.g. `numpy._core._multiarray_umath`,
`matplotlib.ft2font`) is a single-phase-init C extension: once initialized,
it cannot be reinitialized, and CPython raises `ImportError: cannot load
module more than once per process` if it's dropped from `sys.modules` and
reimported. Dropping only the *pure-Python* wrapper layers while leaving
the compiled core cached doesn't work either: the freshly reimported
wrapper ends up calling into the stale compiled core with mismatched
internals, e.g. `RuntimeError: concatenate method already has a different
docstring`. Both failure modes were hit in the wild (see `CHANGELOG.md`
1.2.1-1.2.4) via other installed plugins: one with its own isolated-venv
dependency installer (e.g. HyperCoast), another that simply imports numpy
early via a project-load hook (e.g. SemiAutomaticClassificationPlugin,
commonly installed alongside a spectral-analysis plugin like this one):
loading a conflicting copy of one of these packages before this plugin
gets a chance to.

Consequently `ensure_venv_packages_available()` **only ever prepends to
`sys.path`** (plus Windows DLL-directory registration) and never touches
`sys.modules`. If numpy/scipy/pandas/matplotlib is already resident in the
process from elsewhere by the time this plugin needs it
(`venv_manager.resident_conflicts()` detects this), there is no in-process
fix: prepending our venv's path only helps for whichever of these
packages *nothing has imported yet* in this session. `plugin.py` catches
any exception from the main window's import chain and reports exactly which
module loaded from where (`describe_loaded_scientific_modules()`) rather
than letting a raw traceback through; the only real fix is restarting
QGIS, ideally opening this plugin (or its Settings dialog, right after an
install) before loading a project or any other plugin that touches these
packages, so this plugin's own venv wins the race.

## Why matplotlib, not pyqtgraph?

QGIS's own Python environment always ships matplotlib-compatible
dependencies already (used by Processing's report widgets, plot renderers,
etc.); pyqtgraph is not guaranteed to be present and would be one more
`pip install` prompt. The sibling `time_series_planner` plugin made the
same call.

## Background tasks

Importing a large ENVI spectral library, ranking a large library against a
clicked pixel spectrum, searching ecosis.org, or indexing a multi-thousand-
file JHU/ASTER/ECOSTRESS or USGS SP07 archive can all take real time. All
of these go through `QgsTask` (`gis/tasks.py`) so the UI thread is never
blocked and the operation is cancellable.

## External spectral libraries: two integration patterns, on purpose

The plan asked for JHU, ASTER, ECOSTRESS, USGS SP07 and ecosis.org.
Verified by hand against the live services (not assumed):

- **ecosis.org** exposes a genuine, unauthenticated JSON REST API
  (`https://ecosis.org/api/spectra/search/`): so `core/ecosis_client.py`
  is a true on-demand connector: every search hits the live API, nothing
  is cached or bundled.
- **JHU/ASTER/ECOSTRESS** (all three live in one combined database at
  `speclib.jpl.nasa.gov`) gate their bulk download behind a shopping-cart-
  style "order" flow that requires an email address: not a direct HTTP
  download.
- **USGS SP07**'s distribution point (a ScienceBase catalog item) sits
  behind a Cloudflare bot-challenge that blocks scripted requests.

Neither of the latter two can be fetched automatically and reliably from
inside a QGIS plugin without either impersonating a browser (fragile, and
arguably not appropriate to build into a redistributed plugin) or asking
every user for an email address the plugin would submit on their behalf.
So `core/external_libraries.py` instead indexes/imports from a local
folder the user has already downloaded once, through their own browser:
the same pattern the `spectral` (SPy) package's own
`AsterDatabase`/`EcostressDatabase`/`USGSDatabase` classes use, whose
parsers this module wraps (see that module's docstring for why: USGS
SP07's sample-to-wavelength-file pairing is a genuinely fuzzy heuristic,
not something worth re-implementing from scratch and risking a subtle
misread of scientific reference data).

## Testing strategy

- `core/` has zero QGIS dependency and is tested directly with `pytest`
  (`tests/test_models.py`, `test_db.py`, `test_processing.py`,
  `test_similarity.py`, `test_importers.py`, `test_exporters.py`,
  `test_sensors.py`, `test_examples.py`, `test_ecosis_client.py`,
  `test_external_libraries.py`, `test_dependencies.py`). The two ecosis.org
  tests that hit the real API are marked `@pytest.mark.live` (excluded by
  default, per `pytest.ini`); `test_external_libraries.py` builds small
  hand-verified fixture files in the JHU/ASTER/ECOSTRESS and USGS SP07
  ASCII formats and is skipped automatically if the optional `spectral`
  package isn't installed.
- `gis/`/`widgets/`/`main_window.py`/`plugin.py`/`python_manager.py`/
  `venv_manager.py` are import- and
  construction-checked under a stub `qgis.core`/`qgis.gui` backed by a real
  Qt binding (`tests/qgis_stub.py`, `tests/test_plugin_imports.py`), run
  under both PyQt5 and PyQt6 (`SPECTRAL_MANAGER_QT_BINDING=PyQt5|PyQt6`) to
  catch Qt5-vs-Qt6 breakage before a QGIS 4 user does. Widgets that embed a
  genuine QGIS GUI widget (e.g. the link wizard's `QgsMapLayerComboBox`)
  cannot be constructed under the stub (see `qgis_stub.py`'s docstring) and
  are import-checked only.
- Neither layer replaces manual testing inside real QGIS: see
  `docs/MANUAL_TEST_CHECKLIST.md`.
