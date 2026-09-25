# Changelog

## 1.4.0

Bug-fix and usability release, driven by running the plugin inside QGIS 4
against real data: OSSL soil spectra (KSSL, LUCAS, ICRAF-ISRIC), EcoSIS leaf
and canopy spectra, and a Sentinel-2 L2A scene of irrigated fields and bare
soil in California's Central Valley.

### Fixed — results

- **Pixel picking read the wrong pixel** whenever the project CRS differed
  from the raster's (e.g. a UTM Sentinel-2 scene in a Web-Mercator project):
  the click is now transformed from the canvas CRS to the raster CRS.
- **Integer-coded rasters** (Sentinel-2/Landsat digital numbers without GDAL
  scale metadata) were compared with 0-1 library reflectance as-is; they are
  now rescaled (÷10000 or ÷100, noted on the spectrum).
- **Wavelengths in GDAL band metadata** (`CENTRAL_WAVELENGTH_UM`/`FWHM_UM`,
  ENVI `wavelength`) were ignored, so every such raster needed a sensor.
- **Sensor bandpass resampling** weighted source samples without regard to
  their spacing, biasing bands on irregular or gappy grids; it now integrates
  the Gaussian response on a dense grid, and treats masked (NaN) bands
  correctly.
- **Similarity ranking** compared a 10-band pixel at 16 interpolated points;
  it now compares at the coarser spectrum's own bands, and for a known sensor
  convolves library spectra to that sensor first. The metric can now be
  chosen (it was fixed to SAM).
- **ML export "Resample to *sensor*"** only interpolated at band centres; it
  now truly simulates the sensor (band-response convolution).
- **Sentinel-2 "L2A" profile had 13 bands** (L2A has 12 — no B10); both L1C
  (13) and L2A (12) are now built in, plus Landsat 8/9 surface reflectance
  (7). EMIT, EnMAP and PRISMA grids now have their published band counts
  (285, 224, 239).
- **EcoSIS** spectra labelled "Percent" but stored as fractions were divided
  by 100 again; units are now decided from the data. Case variants of field
  names (`Latin genus`/`Latin Genus`) are recognised.
- **Savitzky-Golay smoothing spread each missing band across the whole
  window** (6 NaN bands became 66 on real OSSL spectra); gaps now stay put.
  Area normalization no longer fails on spectra with masked bands.

### Fixed — imports

- Standard **ENVI spectral libraries** (`samples` = wavelengths, `bands` = 1,
  as written by ENVI and the `spectral` package) were rejected outright.
- Files with **descending or duplicated wavelengths** (most ECOSTRESS files,
  many exports) failed — or, for ECOSTRESS, aborted the whole archive import.
- `wavelength units = Unknown` (ENVI) and "Wavelength (nanometers)"
  (ECOSTRESS, read as micrometres) are handled; micrometres and percent
  reflectance are auto-detected, with a note in the import report.
- Sample-type mapping read "pumice" as snow/ice; the USGS tab offered
  "Rocks" and "Mixtures" chapters splib07 doesn't have.
- Re-importing a sample code dropped genuine repeat measurements; now an
  identical spectrum is skipped and a new one is kept as a repeat.
- Cancelling the Import dialog didn't stop the import — its results were
  added anyway.

### Fixed — interface

- After an import the table showed the target library while the list still
  highlighted another one.
- "Switch store" left the pixel tool armed against a closed store.
- Ctrl+A with a filter active acted on hidden rows too.
- Choosing a normalization method passed the menu's `checked` flag instead.
- Invalid sensor-table cells raised an unhandled exception.
- The spectrum count loaded every spectrum's data; the plot forced
  `matplotlib.use()` on the whole QGIS session; linking matched NULL keys
  and missed `101.0` vs `101`; selected-row and quality colours were
  unreadable in dark mode.

### Easier to use

- One toolbar with five grouped buttons (Import ▾, Pick pixel, Map ▾,
  Export…, Tools ▾) replaces two rows of nine buttons; a header names the
  open store and its counts; a hint line says what to do next.
- Pick pixel uses the raster under the click (no need to select it first),
  recognises Sentinel-2/Landsat stacks from their band count, and remembers
  the choice per layer. "Search all libraries" compares against everything.
- Import: drag-and-drop, units detected automatically, create a target
  library from inside any import dialog, one summary with per-file details.
- The link wizard pre-selects the key field that matches the most samples.
- Sensor profiles opens read-only as a picker (filtered to matching band
  counts) and as an editor only from Tools.
- Removed: the stat tiles, the separate sample-type filter panel (now next
  to the table's search), the table's duplicate "Add sample locations to
  map", the always-visible quick-start button (shown only for an empty
  store; also under Import ▾), per-tab library pickers in External
  libraries, and the two chained smoothing prompts (now one dialog).

## 1.3.0

Visual redesign — the plugin previously only styled the dock itself, so
every dialog (Import, Export, Sensor Editor, External Libraries, Resample,
Settings) was plain, unstyled Qt even where the dock looked reasonable. A
new `widgets/theme.py` is now the single source of the plugin's visual
identity — a shared stylesheet (`resources/style.qss`, substantially
rewritten: buttons, inputs, tables, lists, tabs, progress bars, scrollbars
and tooltips all styled consistently, following QGIS's active light/dark
theme via `palette(...)` roles) and a hand-authored line-icon set
(`resources/icons/`) — applied to the dock *and* every dialog, so the
whole plugin now reads as one designed surface.

- Every toolbar button has an icon and a tooltip explaining what it does;
  the two toolbar rows are grouped with subtle separators (Import/External
  libraries · Link/Add-to-map · Export, then Sensors/Resample/Pixel-pick)
  instead of one undifferentiated wall of text buttons.
- The empty-state page (no store open) now has an icon, a clear heading,
  and — new — a "reopen last store" chip when a previously-used store path
  is remembered and still exists, so returning users don't have to
  re-browse for their file every session.
- The library/spectra-table/plot panels each got a small icon+title header
  instead of a plain bold label; the spectra search box got a leading
  search icon; the stat tiles got icons and refined typography; the
  context menu and every dialog's primary action button got icons too.
- Destructive actions (Delete library, Delete spectra, Remove custom
  sensor) are now visually distinguished (red-tinted) rather than looking
  identical to routine actions.

## 1.2.5

Fixed `sqlite3.ProgrammingError: Cannot operate on a closed database` after
closing and reopening the dock. `closeEvent` was closing the store's
sqlite connection on *every* dock close — but a `QDockWidget`'s own
title-bar "×" fires the same `closeEvent` as any other close, and QGIS
doesn't destroy the widget on that close (it stays alive; `plugin.py`'s
`_toggle_dock` reuses the same instance on the next open via
`setVisible(True)`). So after closing the dock via its own "×" (or, on
some platforms/QGIS versions, the toolbar icon) and reopening it, every
store operation hit a permanently-closed connection. `closeEvent` no
longer touches the store; a new `shutdown()` method does the real
teardown, called once from `plugin.py`'s `unload()`.

## 1.2.4

Fixed the root cause behind the 1.2.1-1.2.3 crashes: numpy (and scipy/
pandas/matplotlib) cannot have two different installations coexist in one
QGIS process at all — no amount of `sys.modules` purging can safely force
a second copy in once anything else (another plugin's own isolated-venv
installer, or a plugin that simply imports numpy early via a project-load
hook, such as SemiAutomaticClassificationPlugin) has already loaded one.
`venv_manager.ensure_venv_packages_available()` no longer touches
`sys.modules` at all — it only ever prepends to `sys.path` (harmless and
idempotent) — and a new `resident_conflicts()`/`describe_loaded_scientific_modules()`
pair lets a failure be reported accurately ("X is already loaded from
Y") instead of attempting further, ultimately-futile in-process fixes.
The Settings dialog now tells you to restart QGIS after a successful
install, since only a fresh process gives this plugin's own venv a chance
to win the race against other plugins for these packages. See
`docs/ARCHITECTURE.md`'s "Hard limit: only one numpy per process" section.

## 1.2.3

Fixed a crash (`AttributeError: module 'numpy.dtypes' has no attribute
'BoolDType'`) from a QGIS-bundled numpy whose compiled `_core` extension
and pure-Python files disagree (dist-info metadata present, but the
package itself fails to import). `core/dependencies.installed_version()`
previously trusted `importlib.metadata` without ever verifying a real
import succeeds, so a broken install like this slipped through the
"already satisfied, no need to install our own copy" check and only
surfaced as a raw traceback deep inside this plugin's own modules. It now
always verifies with a real `import` first; a broken install is reported
as missing, which routes the user to Spectral Manager Settings to install
a fresh, working copy into this plugin's own isolated venv instead
(ahead of the broken one on `sys.path`). Also broadened `_toggle_dock`'s
dock-import guard from `ImportError` to `Exception`, since broken native
installs can fail in more ways than plain `ImportError`.

## 1.2.2

Fixed a follow-up regression from 1.2.1's fix: purging and reimporting
`numpy`/`scipy`/`pandas`/`matplotlib` from `sys.modules` to recover from a
cross-plugin conflict could itself crash with `ImportError: cannot load
module more than once per process` — a hard CPython restriction on
reinitializing an already-loaded *compiled* extension (e.g.
`matplotlib.ft2font`) within the same process; there is no way to safely
"reload" one once it's been initialized. `venv_manager._refresh_module`
now only ever drops pure-Python submodules from `sys.modules`, and
`plugin.py` no longer retries the dock import after a purge — if a
compiled extension was already loaded from a conflicting location (most
commonly: another isolated-venv-based plugin, e.g. HyperCoast, whose own
dependency loader initialized a mismatched version first in this session),
that can only be resolved by restarting QGIS; the message-bar error now
names exactly which modules are loaded from where so this is diagnosable
rather than a raw traceback.

## 1.2.1

Fixed a crash (`ImportError: cannot import name 'CharacterCodeType' from
'matplotlib.ft2font'`) that could happen when another plugin with its own
isolated-venv dependency installer (e.g. HyperCoast) is also enabled: that
plugin's own venv-activation can already satisfy our "is matplotlib
installed" check via `sys.path`, and/or leave `sys.modules` holding a
broken mix of that plugin's pure-Python matplotlib files paired with a
stale compiled extension cached from a different install. Opening the dock
now re-asserts this plugin's own venv ahead of `sys.path` immediately
before importing it (not just once at `initGui()`).

## 1.2.0

Added a dependency installer: **Plugins → Spectral Manager → Spectral
Manager Settings…** opens a package-status table (required: numpy, scipy,
pandas, matplotlib; optional: pyarrow, spectral) with per-package installed
version and OK/Outdated/Missing status, and an "Install Dependencies"
button. Installing downloads a standalone Python interpreter matched to
QGIS's own Python version (from `astral-sh/python-build-standalone`, via
`QgsBlockingNetworkRequest` so it respects QGIS's proxy settings) and
builds an isolated venv at `~/.qgis_spectral_manager/`, so QGIS's own
Python environment is never modified — including Windows-specific handling
so numpy/scipy's compiled DLLs resolve correctly when imported from QGIS's
process. If required packages are missing, the toolbar icon now opens this
dialog instead of the dock.

## 1.1.0

Added external reference libraries and cross-library resampling:

- **ecosis.org live search** (`core/ecosis_client.py`): a genuine on-demand
  connector against ecosis.org's public JSON API — search, preview, and
  selectively import spectra, nothing bundled or pre-downloaded.
- **JHU / ASTER / ECOSTRESS** and **USGS Spectral Library (SP07)**
  local-archive importers (`core/external_libraries.py`): point the plugin
  at an archive you've downloaded once through the publisher's own site
  (both gate their bulk downloads — an email-request flow for JPL, a
  bot-challenge for USGS's ScienceBase — so neither can be auto-downloaded
  from inside a plugin) and it indexes + imports every matching spectrum,
  with category/chapter filtering. Uses the `spectral` package's own
  tested parsers for these two intricate ASCII formats (optional
  dependency, only needed for this feature).
- **Resample library to another library's grid**
  (`core/processing.resample_pairs_to_grid`): linearly interpolate every
  spectrum in one library onto another library's (or one of its reference
  spectra's) native wavelength grid, for direct cross-library/cross-
  instrument comparison — saved as new spectra in a new or the same
  library.

## 1.0.0

Initial release: GeoPackage-backed spectral library store; CSV/TSV, ENVI
and ASD-text importers; spatial linkage wizard; raster pixel-spectrum
extraction with similarity ranking; sensor bandpass resampling (Sentinel-2,
Landsat 8/9, EnMAP, PRISMA, EMIT) plus continuum removal, normalization and
Savitzky-Golay smoothing; class-balanced CSV/Parquet ML export; soil &
vegetation quick-start examples.
