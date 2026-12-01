# Changelog

## 1.8.2

Passes the plugins.qgis.org security and Qt6 compatibility scans, which
blocked 1.8.1.

- **Secrets Detection**: the 25 pinned SHA-256 digests of the optional
  standalone-Python installer were reported as possible secrets (hex
  strings in Python source). They now live in
  `resources/python_standalone_SHA256SUMS.txt`, in the release's own
  `SHA256SUMS` format, and are read at start-up. Verification is
  unchanged: an archive whose digest does not match is refused.
- **Bandit**: 0 findings at any severity (was 16 low).
  - Best-effort UI steps (removing a map marker, disconnecting a signal,
    resetting plot navigation) use `contextlib.suppress` instead of
    `try/except: pass`.
  - Class-balanced ML export samples with numpy's PCG64 generator instead
    of `random`; results are still reproducible for a given seed.
  - The installer's three subprocess calls (argument lists, no shell, the
    plugin's own interpreter and venv) are annotated with the reason.
- **Qt6**: `QgsBlockingNetworkRequest.ErrorCode.NoError` and, on
  QGIS 3.28, `QgsRaster.IdentifyFormat.IdentifyFormatValue` use scoped
  enum access.
- New `scripts/check_qt6_enums.py` (run with QGIS's Python) finds unscoped
  enum access; `scripts/package_plugin.py` now also runs Bandit and
  detect-secrets on the zip, as the upload scan does.

## 1.8.1

Packaging and security hardening for the QGIS Plugin Repository.

- `LICENSE` (GPL-3.0) is now shipped inside `spectral_library_manager/`,
  which plugins.qgis.org requires of every upload.
- The optional dependency installer verifies the standalone Python it
  downloads: each archive's SHA-256 must match the digest pinned in
  `python_manager.PYTHON_SHA256` (copied from the python-build-standalone
  release's official `SHA256SUMS`), otherwise nothing is extracted or run.
  An interpreter version without a pinned digest is refused.
- ecosis.org requests are restricted to its HTTPS API; the user agent
  names Speclib Studio and its repository.
- SQL built from placeholders is annotated for security scanners (all
  values were and remain bound parameters).
- `metadata.txt` declares `supportsQt6=True`.
- New `scripts/package_plugin.py` builds the upload zip reproducibly
  (`dist/spectral_library_manager-<version>.zip`) and runs every check of
  the plugins.qgis.org upload validator plus release-hygiene checks
  (version/changelog agreement, Python 3.9 syntax, icons, no binaries,
  secrets or local paths).

## 1.8.0

### New name: Speclib Studio

- The plugin is now called **Speclib Studio** (formerly *Spectral Library &
  Field Spectroscopy Manager*, shown as "Spectral Manager" in menus). The
  window, menus, dialogs, help assistant, log tag and map layer group use
  the new name. The package folder (`spectral_library_manager`), settings
  keys and store format are unchanged, so existing installs update in place
  and keep their settings.
- Source code, issues and releases now live at
  <https://github.com/sharadgupta27/speclib-studio>; `metadata.txt` links
  to them.
- `scripts/dev_install.ps1` finds QGIS 4 profiles as well as QGIS 3 ones.

### Its own window instead of a dock

- Speclib Studio now opens in a standalone window
  (`main_window.SpectralManagerWindow`, a `QMainWindow`) instead of a
  dock, so it no longer snaps into the QGIS main window. It has its own
  taskbar button and can be resized, minimised, maximised and moved to
  another monitor. The toolbar icon opens it, or brings it back when it is
  minimised or behind QGIS. `dockwidget.py` was renamed to `main_window.py`.
- The window remembers its size and position. On the next start they are
  checked against the connected screens, so a window saved on a monitor
  that is no longer there comes back on screen. **Help ▸ Reset window size
  and position** fits it to the current screen.
- **Keep on top of QGIS** (header button and Help menu) keeps the window
  above the map while you pick pixels. Without it, each picked pixel still
  brings the window forward, without taking the keyboard focus from the
  map.
- Messages such as "no raster under that point" now appear in a QGIS
  message bar inside the window, or in the QGIS main window when Spectral
  Manager is minimised.
- The help window opens above whichever window asked for it, also when
  Spectral Manager is kept on top.
- Replaces **Help ▸ Pop out into a resizable window**.

### Small screens: nothing cut off

- The content sits in a scroll area. Below the layout's minimum size,
  scroll bars appear instead of widgets being squeezed or clipped, which
  the dock could not do.
- The minimum sizes were reduced, measured in QGIS 4 with a picked EnMAP
  pixel:
  - wide layout: from 683 to 571 px of height, so it fits a 1280×680
    screen (1920×1080 at 150 %) without scrolling;
  - stacked layout: from 604 to 419 px of width (464 px with a long
    Sentinel-2 product title), and from 953 to 841 px of height. Below 760 px the toolbar switches to icons only (with
    tooltips); before, it only did so below 520 px, a width the window
    could never reach.
- The pixel details and index chips scroll in their own area, which uses
  at most 35 % of the panel, so the plot and the match list keep their
  space. On a short plot, the legend leaves the ranked matches to the
  match list, which shows them with the same colours.
- A long store file name, the welcome heading and the welcome buttons no
  longer hold a narrow window wide. The display-mode and match-metric
  lists are sized to their longest label.
- Every dialog is moved and shrunk onto the visible screen when it opens
  (`widgets/screen_fit.py`), so its title bar and buttons are never off
  screen. The help window no longer opens at 1180×780 on a 768-pixel-high
  screen.

### Documentation

- The README screenshots were retaken from the real plugin in QGIS 4 at
  2× resolution with the Segoe UI font. The old ones were rendered at 1×
  with a fallback bitmap font. They are framed and narrower (1180 px of
  window width), so they stay legible in the README column.
- `scripts/make_screenshots.py` regenerates them on the real data and
  checks 19 window behaviours (no docking, minimise and restore, keep on
  top, in-window messages, no scrolling at 1180×760 and 1280×680, scrolling
  instead of clipping below that, dialogs on screen, real-data matches).
- New help questions about the window, ARCHITECTURE and manual-test
  sections for it, and 21 new tests (382 in all).

## 1.7.0

### Help assistant redesigned around a question database

- The help window is no longer a chat transcript. Typing a question or a few
  keywords ranks a database of 244 answered questions as you type (an
  unfinished last word is completed, so "smo" already finds smoothing). The
  answer of the best-ranked question opens, one answer at a time, and any
  other question in the list is one click away. Every topic stays reachable
  under "Guide topics".
- Ranking (`HelpEngine.search`): each question scores its topic's BM25
  relevance plus its own IDF-weighted overlap with the query and its string
  similarity. Each topic contributes at most three questions to the list, and
  each question shows a relevance bar. A question that shares only "what" or
  "how" with the guide is not counted as a match.
- The answer shows the text and the process-chain flowchart side by side, or
  stacked in a narrow window. "Save answer as PDF" includes the flowchart.

### Sharp flowcharts

- Flowcharts are now painted as vectors directly on screen
  (`FlowchartView`) instead of being a scaled bitmap inside the text, so text
  is crisp at any screen scaling. They re-flow when resized: in a narrow
  panel a decision's branch moves inside its box. Saved PNGs are rendered
  from the same vector drawing at 3x resolution.

### Technical corrections to the guide

- Reflectance scaling: the Sentinel-2 rule is now stated in full,
  (DN + BOA_ADD_OFFSET) / QUANTIFICATION_VALUE, and the Landsat rule applies
  to the SR bands only. The page now covers the "already reflectance" case
  (99th percentile ≤ 1.5) and the exact offset check (1st percentile of
  positive values below -0.02).
- SAM is invariant to a multiplicative brightness factor, not to an additive
  offset. Correlation is invariant to positive gain and to offset. SID now
  gives its definition (p_i = a_i / Σ a_j, symmetric Kullback-Leibler
  divergence) and its brightness invariance.
- Spectral response convolution: Gaussian SRFs are an approximation of real
  responses. The integration is clipped to the measured range, and the NaN
  rule (more than half the response area on missing data) is stated exactly.
- Continuum removal: hull vertices are local maxima, but not every local
  maximum is a hull vertex. Band depth is not linear in abundance (grain size
  and moisture matter). The page explains the difference between a global
  hull and a local continuum.
- Normalization: it removes multiplicative brightness (illumination,
  shading), not moisture or grain-size shape changes. A new note gives the
  exact L2 and SAM relation (distance = 2 sin(θ/2)).
- Savitzky-Golay: the filter assumes evenly spaced bands. The page now
  explains the trade-off between window and polynomial order, and gives the
  defaults (w = 11, p = 2).
- Window averaging: the √N noise gain only holds for uncorrelated noise, and
  neighbouring pixels share signal through the point-spread function. The
  envelope shows heterogeneity, not measurement uncertainty.
- Indices:
  - NDMI is now credited to Hardisky et al. (1983) and Wilson & Sader (2002),
    not Gao (1996), whose NDWI uses 1240 nm.
  - The NBR "dry soil" claim is removed.
  - Missing references are added for NBR, BSI, NDSI, ExG and VARI.
  - The REP display conditions and the sparse-band (40 nm) rule now match
    the code, and so does the low-reflectance cut-off (2 %).
- Sample-type suggestion: the order of tests and the thresholds now match
  the code, including the RGB branch. The flowchart gained the "NIR
  measured?" step.
- Also corrected: the import unit-detection rules, the soil and leaf
  absorption features of the examples, the plot's water-vapour bands (weaker
  bands near 940 and 1140 nm are now mentioned), the nominal hyperspectral
  sensor grids, and what online mode sends.

## 1.6.0

### Help assistant

- **Natural-language help** (F1, Help ▸ Ask the help assistant, or
  Plugins ▸ Spectral Manager ▸ Spectral Manager Help Assistant): ask
  anything in your own words.
  - The offline engine (`core/help_engine.py`) corrects spelling, maps domain
    synonyms, stems words, and ranks a 34-topic user guide
    (`core/help_kb.py`) with BM25.
  - It detects whether you asked how or why, and answers off-topic
    questions with suggestions instead of a guess.
- **Every processing answer includes the theory, the steps and a flowchart
  of the process chain** (`widgets/flowchart.py`). The flowchart shows
  typed nodes (input, process, decision with its side branch, output,
  interface action) and step numbers, in light and dark variants.
- **Optional online answers from Claude** (`core/help_llm.py`) for questions
  beyond the guide. Modes are *Automatic* (guide first) or *Claude online*.
  - The request uses the official `anthropic` SDK with `claude-opus-5-5`,
    the guide as a cached system prompt, a strict JSON answer schema
    (explanation, steps, flowchart) and server-side refusal fallbacks.
  - Only the question, the recent conversation and the guide are sent.
  - `anthropic` is a new optional dependency.
- The help window is a resizable, maximisable window that remembers its
  size. It has a searchable topic browser, related-topic links, Copy answer,
  Save flowchart (PNG) and Save conversation (PDF).
- **Context help everywhere**: every dialog has a Help button and F1, which
  open the assistant on that dialog's topic.

### Windows and menus

- A **Help** menu in the dock: the assistant, the user guide, "How do I…"
  shortcuts to the main tasks, **Pop out into a resizable window**
  (floats the dock as a free window), and About.
- Every dialog is now freely resizable, with a size grip.

### Fixed

- After leaving the pixel view, "Closest library spectra" kept showing the
  previous pixel's matches next to unrelated library spectra. They are now
  cleared and hidden.
- In help answers, Qt placed the flowchart above its "Process chain" heading.

### Documentation

- The README was rewritten with ten screenshots taken from the real plugin
  on real data, a feature reference, supported formats and sensors, and
  shortcuts.
- Em dashes were removed from the interface, the documentation and the
  code, and a test keeps them out.

## 1.5.0

The revamp release: works with any image QGIS can open, a new pixel
workflow, and a redesigned, responsive interface. Tested end to end in
QGIS 4.0.3 on real data:
- **Soil:** 40 OSSL VisNIR lab spectra (KSSL and ICRAF-ISRIC).
- **Hyperspectral imagery:** an EnMAP L2A scene of Potsdam (DLR, 24 Jul 2022, 224 bands), with land-cover-labelled ground points.
- **Multispectral imagery:** a Sentinel-2 L2A scene of California's Central Valley (29 Jul 2024), both as a stacked GeoTIFF and as per-band product files.

### Any image format

- One raster engine (`core/raster_metadata.py`, a pure and unit-tested
  module, plus `gis/pixel_extraction.py`) reads band wavelengths from GDAL's
  IMAGERY domain, ENVI band items and header lists, the SENTINEL2 driver,
  NetCDF/HDF wavelength dimensions, band names (`"wavelength=450 (nm)"`) and
  sensor band codes (`B04`, `B8A`, `SR_B4`). It covers GeoTIFF/COG, ENVI,
  ERDAS IMG, JPEG2000, NetCDF, GeoPackage, VRT and PNG/JPEG photos.
- **Alpha bands** (RGBA photos and orthomosaics) are no longer read as a
  spectral band. **ENVI bad bands** (`bbl`, including EnMAP-Box per-band
  flags) are excluded. Paletted (classified) rasters are refused with a
  clear message.
- **Per-band file scenes** are assembled into one spectrum automatically:
  Landsat `…_SR_B1…B7.TIF`, Sentinel-2 SAFE `…_B04_10m.jp2` (finest
  resolution kept), and STAC downloads (`B04.tif`, `red.tif`).
- **RGB photos and drone images** are placed on the wavelength axis from
  their Red/Green/Blue colour bands. New sensor profiles: Sentinel-2 10-band
  and 4-band stacks, Landsat 4-5 TM and 7 ETM+, MODIS bands 1-7, PlanetScope
  4/8-band, MicaSense RedEdge, DJI P4 Multispectral, and an approximate RGB
  camera.
- **Reflectance scaling is decided once per layer**, from the file's
  metadata or the product id. Before, it was decided per pixel, so a dark
  water pixel (DN ~100) of an integer image was scaled as "percent" while
  bright soil in the same image was scaled ÷ 10000. Product rules:
  - ENVI `reflectance scale factor`.
  - Landsat C2 L2 (× 0.0000275 − 0.2).
  - Sentinel-2 L2A baseline 04.00+ (DN − 1000) ÷ 10000. This offset is
    checked against the data: in the real earth-search COGs it is already
    removed, so applying it would have produced negative red reflectance.
- **Raster settings** (Map ▸ Raster settings, or the sliders button on a
  picked pixel) lets you set any layer's band wavelengths (from the file, a
  sensor, or typed per band), switch bands off (one click for the
  water-vapour bands), and set the scaling (automatic, or manual with
  presets). Settings are saved in the QGIS project.

### Pixel workflow

- 1×1, 3×3 or 5×5 **window averaging**, with the ±1σ envelope on the plot.
- **Save pixels to a library** with their WGS84 location, window
  statistics and provenance, to build image-endmember and training
  libraries. Codes are made unique automatically.
- **Pin** up to six pixels and compare them, with matching markers on the
  map canvas.
- **Spectral indices** (NDVI, NDWI, NDMI, NBR, BSI, NDSI, CAI, red-edge
  position, ExG/VARI for RGB) and a transparent **sample-type
  suggestion**, calibrated on the real OSSL soils (40/40 suggested as
  soil). Indices are not reported for near-black pixels, where they are
  noise.
- Picking works without a library selected, so you can just inspect a
  pixel. Double-click a match to show it in the table. Repeat clicks
  reuse cached library spectra and sensor convolutions.

### Interface

- Responsive dock: three columns when wide, libraries above spectra when
  medium, everything stacked (icon-only toolbar, compact lists, secondary
  columns hidden) in a narrow side dock.
- New plot:
  - spectral-region bands (VIS/NIR/SWIR), a visible-light colour strip and
    hatched water-vapour absorption bands;
  - a live hover readout of every curve;
  - a legend placed below the axes;
  - a first-derivative display mode;
  - a toolbar to reset, zoom, pan, copy or save the image, and export the
    plotted values as CSV.
- A refreshed stylesheet with translucent teal accents that work in both
  QGIS's light and dark themes. The plot now follows the dark theme too:
  matplotlib's canvas forced a white palette before. Secondary text now has
  readable contrast in both themes.
- A new welcome page with a four-step "How it works" guide. Library
  New/Delete actions moved into the panel header.

## 1.4.0

Bug-fix and usability release, driven by running the plugin inside QGIS 4
against real data: OSSL soil spectra (KSSL, LUCAS, ICRAF-ISRIC), EcoSIS leaf
and canopy spectra, and a Sentinel-2 L2A scene of irrigated fields and bare
soil in California's Central Valley.

### Fixed: results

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
- **Sentinel-2 "L2A" profile had 13 bands** (L2A has 12: no B10); both L1C
  (13) and L2A (12) are now built in, plus Landsat 8/9 surface reflectance
  (7). EMIT, EnMAP and PRISMA grids now have their published band counts
  (285, 224, 239).
- **EcoSIS** spectra labelled "Percent" but stored as fractions were divided
  by 100 again; units are now decided from the data. Case variants of field
  names (`Latin genus`/`Latin Genus`) are recognised.
- **Savitzky-Golay smoothing spread each missing band across the whole
  window** (6 NaN bands became 66 on real OSSL spectra); gaps now stay put.
  Area normalization no longer fails on spectra with masked bands.

### Fixed: imports

- Standard **ENVI spectral libraries** (`samples` = wavelengths, `bands` = 1,
  as written by ENVI and the `spectral` package) were rejected outright.
- Files with **descending or duplicated wavelengths** (most ECOSTRESS files,
  many exports) failed: or, for ECOSTRESS, aborted the whole archive import.
- `wavelength units = Unknown` (ENVI) and "Wavelength (nanometers)"
  (ECOSTRESS, read as micrometres) are handled; micrometres and percent
  reflectance are auto-detected, with a note in the import report.
- Sample-type mapping read "pumice" as snow/ice; the USGS tab offered
  "Rocks" and "Mixtures" chapters splib07 doesn't have.
- Re-importing a sample code dropped genuine repeat measurements; now an
  identical spectrum is skipped and a new one is kept as a repeat.
- Cancelling the Import dialog didn't stop the import: its results were
  added anyway.

### Fixed: interface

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

Visual redesign: the plugin previously only styled the dock itself, so
every dialog (Import, Export, Sensor Editor, External Libraries, Resample,
Settings) was plain, unstyled Qt even where the dock looked reasonable. A
new `widgets/theme.py` is now the single source of the plugin's visual
identity: a shared stylesheet (`resources/style.qss`, substantially
rewritten: buttons, inputs, tables, lists, tabs, progress bars, scrollbars
and tooltips all styled consistently, following QGIS's active light/dark
theme via `palette(...)` roles) and a hand-authored line-icon set
(`resources/icons/`): applied to the dock *and* every dialog, so the
whole plugin now reads as one designed surface.

- Every toolbar button has an icon and a tooltip explaining what it does;
  the two toolbar rows are grouped with subtle separators (Import/External
  libraries · Link/Add-to-map · Export, then Sensors/Resample/Pixel-pick)
  instead of one undifferentiated wall of text buttons.
- The empty-state page (no store open) now has an icon, a clear heading,
  and, new, a "reopen last store" chip when a previously-used store path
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
sqlite connection on *every* dock close: but a `QDockWidget`'s own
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
QGIS process at all: no amount of `sys.modules` purging can safely force
a second copy in once anything else (another plugin's own isolated-venv
installer, or a plugin that simply imports numpy early via a project-load
hook, such as SemiAutomaticClassificationPlugin) has already loaded one.
`venv_manager.ensure_venv_packages_available()` no longer touches
`sys.modules` at all: it only ever prepends to `sys.path` (harmless and
idempotent), and a new `resident_conflicts()`/`describe_loaded_scientific_modules()`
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
module more than once per process`: a hard CPython restriction on
reinitializing an already-loaded *compiled* extension (e.g.
`matplotlib.ft2font`) within the same process; there is no way to safely
"reload" one once it's been initialized. `venv_manager._refresh_module`
now only ever drops pure-Python submodules from `sys.modules`, and
`plugin.py` no longer retries the dock import after a purge: if a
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
Python environment is never modified: including Windows-specific handling
so numpy/scipy's compiled DLLs resolve correctly when imported from QGIS's
process. If required packages are missing, the toolbar icon now opens this
dialog instead of the dock.

## 1.1.0

Added external reference libraries and cross-library resampling:

- **ecosis.org live search** (`core/ecosis_client.py`): a genuine on-demand
  connector against ecosis.org's public JSON API: search, preview, and
  selectively import spectra, nothing bundled or pre-downloaded.
- **JHU / ASTER / ECOSTRESS** and **USGS Spectral Library (SP07)**
  local-archive importers (`core/external_libraries.py`): point the plugin
  at an archive you've downloaded once through the publisher's own site
  (both gate their bulk downloads, with an email-request flow for JPL and a
  bot-challenge for USGS's ScienceBase, so neither can be auto-downloaded
  from inside a plugin) and it indexes + imports every matching spectrum,
  with category/chapter filtering. Uses the `spectral` package's own
  tested parsers for these two intricate ASCII formats (optional
  dependency, only needed for this feature).
- **Resample library to another library's grid**
  (`core/processing.resample_pairs_to_grid`): linearly interpolate every
  spectrum in one library onto another library's (or one of its reference
  spectra's) native wavelength grid, for direct cross-library/cross-
  instrument comparison: saved as new spectra in a new or the same
  library.

## 1.0.0

Initial release: GeoPackage-backed spectral library store; CSV/TSV, ENVI
and ASD-text importers; spatial linkage wizard; raster pixel-spectrum
extraction with similarity ranking; sensor bandpass resampling (Sentinel-2,
Landsat 8/9, EnMAP, PRISMA, EMIT) plus continuum removal, normalization and
Savitzky-Golay smoothing; class-balanced CSV/Parquet ML export; soil &
vegetation quick-start examples.
