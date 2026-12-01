# Speclib Studio

**Spectral library and field spectroscopy manager for QGIS**

[![QGIS 3.28 – 4.x](https://img.shields.io/badge/QGIS-3.28%20%E2%80%93%204.x-589632?logo=qgis&logoColor=white)](https://qgis.org)
[![Version 1.8.2](https://img.shields.io/badge/version-1.8.2-2b6cb0)](CHANGELOG.md)
[![License: GPL-3.0](https://img.shields.io/badge/license-GPL--3.0-blue)](LICENSE)
[![Tests: 388 passing](https://img.shields.io/badge/tests-388%20passing-2f855a)](#tested-on-real-data)

Speclib Studio is a native QGIS plugin (QGIS 3.28 to 4.x) for soil,
vegetation and mineral spectroscopy. It keeps field and lab spectra in one GeoPackage store, reads
pixel spectra from any image QGIS can open, ranks them against your
libraries, and exports ML-ready datasets. A built-in help assistant answers
questions in plain language, with theory and process flowcharts.

![Main window: an EnMAP pixel compared with the library](docs/screenshots/02_enmap_pixel_wide.png)

*A real EnMAP L2A pixel over Potsdam (3×3 mean with its ±1σ envelope), a
pinned second pixel, spectral-index chips, and the closest library spectra
convolved to EnMAP's own bands and ranked by spectral angle.*

---

## Contents

- [What's new in 1.8](#whats-new-in-18)
- [Highlights](#highlights)
- [A tour of the plugin](#a-tour-of-the-plugin)
- [Help assistant](#help-assistant)
- [Feature reference](#feature-reference)
- [Supported images and sensors](#supported-images-and-sensors)
- [Keyboard shortcuts](#keyboard-shortcuts)
- [Tested on real data](#tested-on-real-data)
- [Installing](#installing)
- [Development](#development)
- [Contributing and support](#contributing-and-support)

## What's new in 1.8

- **New name**: the plugin is now called *Speclib Studio* (formerly
  *Spectral Library & Field Spectroscopy Manager*). Stores, settings and
  projects from earlier versions keep working unchanged.
- **Its own window instead of a dock**: resize, minimise, maximise, move to
  a second monitor, or keep it on top of QGIS while you pick pixels.
- **Fits small screens**: no scrolling on a 1280×680 laptop screen, and
  scroll bars instead of clipped options below that.
- **Sharper screenshots and dialogs**: every dialog opens on screen, and the
  pictures in this README are taken at 2× resolution.

See [CHANGELOG.md](CHANGELOG.md) for every release since 1.3.

## Highlights

- **One store for all spectra**: a GeoPackage file with libraries, samples
  (optionally located and linked to your vector features) and any number of
  spectra per sample. It opens in QGIS's Browser like any GeoPackage.
- **Pick pixel, from any image**: GeoTIFF/COG, ENVI, ERDAS IMG, JPEG2000,
  NetCDF, GeoPackage, VRT, drone images and RGB photos. Per-band Landsat and
  Sentinel-2 files are assembled into one spectrum automatically.
- **Scientifically careful**:
  - band wavelengths come from the file's own metadata, alpha and bad bands
    are excluded, and reflectance scaling is decided once per layer;
  - library spectra are convolved to the image's band responses before
    comparison;
  - every assumption is shown and can be changed.
- **Processing**: sensor simulation (spectral response convolution),
  continuum removal, four normalizations, Savitzky-Golay smoothing,
  cross-library resampling and spectral indices.
- **From image to training data**: save pixels with their location, pin and
  compare them, and export balanced CSV/Parquet tables.
- **Help assistant**: type a question or keywords and the best of 247
  answered questions opens as you type. Process answers include the theory,
  the steps and a flowchart of the process chain. It works offline, and can
  optionally use Claude online.
- **Its own window**: Speclib Studio opens beside QGIS, not docked inside
  it. Move it to a second monitor, resize, minimise or maximise it, or keep
  it on top of the map while you pick pixels. It fits small laptop screens
  (scrolling instead of hiding options), follows QGIS's light or dark theme,
  and every dialog has a Help button (F1).

## A tour of the plugin

### 1. Start: open or create a store

![Welcome page](docs/screenshots/01_welcome.png)

The welcome page creates a new store (a `.gpkg` file), opens an existing one,
or reopens the last one. A four-step guide shows the workflow.

### 2. Import and explore spectra

![Real OSSL soil spectra, continuum removed](docs/screenshots/05_library_continuum_removed.png)

Import CSV/TSV, ENVI spectral libraries and ASD exports (drag and drop,
units detected automatically), search ecosis.org live, or import ECOSTRESS
and USGS archives. The screenshot shows five real KSSL soil spectra from the
Open Soil Spectral Library, in the continuum-removed view. It reveals the
iron-oxide absorption near 480-900 nm, the water features at 1.4 and
1.9 µm, and the clay doublet near 2.2 µm.

The plot marks the VIS/NIR/SWIR regions, the visible colour range and the
atmospheric water-vapour bands, and shows every curve's value under the
mouse. Right-click selected spectra to process, link, export or delete them.

### 3. Pick a pixel from any image and find its closest match

![Sentinel-2 bare field matched to real soil spectra](docs/screenshots/03_sentinel2_soil_match.png)

Turn on **Pick pixel** and click the map. Here a bare field in a Sentinel-2
L2A scene of California's Central Valley is read from twelve separate band
files. The plugin assembles the files, detects that the BOA offset is
already removed, scales DN ÷ 10000, and matches the pixel to real ICRAF-ISRIC
soil spectra (SAM 3.5°). The pixel card shows where and how the spectrum was
read; the chips show indices and the suggested sample type.

From the pixel card you can:

- **Window**: average 1×1, 3×3 or 5×5 pixels (shown with ±1σ);
- **Pin**: keep the pixel on the plot to compare it with others (a coloured
  marker is placed on the map);
- **Save to library**: store the pixel as a located sample, to build image
  endmember or training libraries;
- **Raster settings** (sliders button): fix wavelengths, bands or scaling.

### 4. Tell the plugin about any image: Raster settings

![Raster settings](docs/screenshots/06_raster_settings.png)

When an image does not document its band wavelengths, the plugin offers the
sensors with the same band count, or lets you type the wavelengths band by
band. You can switch off bands (one click for the water-vapour bands) and
set the reflectance scaling: automatic, a preset (Sentinel-2, Landsat C2,
percent, 8-bit), or a manual factor and offset. Settings are saved in the
QGIS project.

### 5. A window of its own, on any screen size

| Narrow window beside the map | Dark theme |
| --- | --- |
| ![Narrow window](docs/screenshots/04_narrow_window.png) | ![Dark theme](docs/screenshots/10_dark_theme.png) |

Speclib Studio opens in its own window, separate from the QGIS main
window, with its own taskbar button:

- **Resize, minimise or maximise** it like any application window. Its size
  and position are remembered, and are checked against the screens you have
  the next time it opens (a window saved on a monitor you have since
  unplugged comes back on screen).
- **The layout follows the width**: three columns when wide, two columns,
  or everything stacked with an icon-only toolbar, narrow enough to sit
  beside the QGIS map.
- **Small screens**: the window fits a 1280×680 laptop screen (1920×1080 at
  150 % scaling) without scrolling. On anything smaller, scroll bars appear
  instead of options being squeezed or cut off, and the pixel details
  scroll in their own area so the plot keeps its space.
- **Keep on top of QGIS** (header button, or the Help menu) keeps the window
  above the map while you click pixels. Without it, each picked pixel still
  brings the window forward, without taking the keyboard focus from the map.
- Messages (for example "no raster under that point") appear inside the
  window, where you are looking.
- **Help ▸ Reset window size and position** fits the window to the current
  screen. The toolbar icon brings it back when it is minimised or hidden.

## Help assistant

![Help assistant answering a processing question](docs/screenshots/07_help_assistant.png)

Press **F1** (or **Help ▸ Ask the help assistant**, or **Plugins ▸ Speclib
Studio ▸ Speclib Studio Help Assistant**), then type a question in your
own words or just a few keywords:

- "How do I run continuum removal?"
- "band depth"
- "sentinel offset"
- "My Landsat bands are seperate files" (typos are fine)

The assistant searches a **database of 247 answered questions**. The list on
the left is re-ranked as you type, with a relevance bar for each question,
and the answer to the best match opens on the right. You see one answer at a
time, not a growing chat. Click any other question in the list to read its
answer instead, or browse the 34 topics under **Guide topics**.

For a processing question, the answer gives:

1. the **theory** (formulas and key references);
2. the **steps** in the plugin;
3. a **flowchart of the process chain** next to the text: inputs, processing
   steps, decisions with their side branches, and outputs.

![Typing keywords: the best question's answer and its decision flowchart](docs/screenshots/08_help_flowchart.png)

Flowcharts are drawn as vector graphics directly on screen, so they stay
sharp at any display scaling. In a narrow window the text and the chart
stack, and decision branches move inside their boxes.

**How it works.** The built-in engine runs offline:

- **Reading the query**: spelling mistakes are corrected ("smoth",
  "spectral angel mapper"), domain synonyms are understood ("denoise" means
  smoothing, "classify" means matching), words are reduced to their stems,
  and an unfinished last word is completed while you type ("smo" finds
  smoothing).
- **Ranking the questions**: each question scores its guide topic's BM25
  relevance plus how much of your query it covers itself (IDF-weighted
  overlap and string similarity). Each topic contributes at most three
  questions to the list.
- **Shaping the answer**: the query's intent (how-to or explanation) decides
  which parts are shown. A query the guide cannot answer gets "No confident
  answer" and topic suggestions, not a guess.

**Optional online answers.** Set "Answers from" to *Automatic* or *Claude
online* to answer questions beyond the guide. These answers use Claude
(Anthropic, `claude-opus-5-5`), grounded in the same guide, and the flowchart
it returns is drawn the same way. This needs the optional `anthropic`
package (Settings ▸ Install Dependencies) and an API key.

Only your question, your last few questions and answers, and the guide text
are sent; nothing from your data or project. The key is read from `ANTHROPIC_API_KEY`
or entered in the help window. It is stored only if you choose to remember
it, and then unencrypted in the QGIS settings.

You can also follow related topics, copy an answer, save a flowchart as
PNG, or save an answer (with its flowchart) as PDF.
Every dialog has a **Help** button that opens the assistant on that topic.

## Feature reference

### Libraries and import

| Feature | Where | What it does |
| --- | --- | --- |
| Store | Welcome page, header ▸ Change store | One GeoPackage holding libraries, samples and spectra; changes are saved immediately |
| Libraries | Libraries panel (+, bin) | Group samples by campaign or reference set |
| File import | Import ▸ Spectra files | CSV/TSV (two-column or matrix), ENVI `.hdr` + `.sli/.esl`, ASD ViewSpecPro/Indico text. Sorts and de-duplicates wavelengths, converts µm to nm and percent to 0-1, keeps repeat measurements, skips duplicates |
| External libraries | Import ▸ External libraries | Live ecosis.org search; JHU/ASTER/ECOSTRESS and USGS SP07 from a downloaded archive |
| Examples | Import ▸ Example soil & vegetation spectra | Eight physically plausible synthetic spectra to explore with |
| Spectra table | Centre panel | Search, type filter, multi-select to plot, right-click actions, Delete key |

### Processing (right-click ▸ Process; results are saved as new spectra)

| Tool | Theory in one line |
| --- | --- |
| Resample to a sensor's bands | Integrates each spectrum against every band's Gaussian spectral response, R_band = ∫S·R dλ / ∫S dλ, on a dense grid; bands outside the measured range give NaN, never an extrapolation |
| Continuum removal | Divides by the upper convex hull, R/C, so absorption features can be compared by depth (Clark & Roush 1984) |
| Normalize | Divide by maximum, unit vector (L2), min-max, or unit area: removes brightness differences |
| Smooth (Savitzky-Golay) | Local polynomial fit in a moving window (Savitzky & Golay 1964); missing bands stay missing |
| Resample a library (Tools) | Linear interpolation of a whole library onto another library's wavelength grid |
| Display modes (plot only) | Reflectance, continuum removed, ÷ max, first derivative dR/dλ |

### Comparison and indices

| Feature | Details |
| --- | --- |
| Similarity ranking | Spectral angle (SAM), Pearson correlation, RMSE or spectral information divergence (SID). The library is first convolved to the image bands when their widths are known; results are cached for fast repeat clicks |
| Spectral indices | NDVI, NDWI, NDMI, NBR, BSI, NDSI from broadband windows (consistent across sensors); CAI and red-edge position for imaging spectrometers; ExG and VARI for RGB photos |
| Sample-type suggestion | Transparent rules on the indices (water, snow, vegetation, soil, crop residue), calibrated on 40 real OSSL soils |
| Quality flags | Worst-of SNR, view zenith and sun zenith thresholds |

### Map and export

| Feature | Where | What it does |
| --- | --- | --- |
| Link to features | Map ▸ Link samples to layer features | Matches sample codes to a vector attribute, optionally copying locations |
| Show on map | Map ▸ Show sample locations | Point layer coloured by sample type |
| ML export | Export… | One row per spectrum, metadata columns plus one column per band; native grid or simulated sensor; optional class balancing; CSV or Parquet |
| Plot export | Plot toolbar | Copy or save the plot (PNG, SVG, PDF), export the plotted values as CSV |

## Supported images and sensors

**Image formats**: anything QGIS opens as a georeferenced raster, including
GeoTIFF/COG, ENVI, ERDAS IMG, JPEG2000, NetCDF/HDF cubes, GeoPackage
rasters, VRT, PNG/JPEG with world files and WCS.

**Where wavelengths come from** (in order of trust):

1. GDAL IMAGERY metadata;
2. ENVI band items and header lists;
3. the Sentinel-2 SAFE driver;
4. NetCDF wavelength dimensions;
5. wavelengths written in band names;
6. sensor band codes (`B04`, `B8A`, `SR_B4`, `red`, `nir08`);
7. RGB colour bands;
8. otherwise, a sensor profile chosen by band count, or typed in Raster settings.

**Reflectance scaling** (decided per layer, always shown):

- GDAL scale/offset (applied by QGIS);
- the ENVI reflectance scale factor;
- Landsat Collection-2 Level-2 (× 0.0000275 − 0.2);
- Sentinel-2 L2A from baseline 04.00 ((DN − 1000) ÷ 10000, verified
  against the data);
- 8-bit images (÷ 255, marked as relative brightness);
- otherwise inferred from the image's value range and marked as assumed.

**Built-in sensor profiles**:

- **Sentinel-2:** MSI L1C/L2A, plus 10-band and 4-band stacks.
- **Landsat:** 4-5 TM, 7 ETM+, 8/9 OLI (SR and TOA).
- **Other multispectral:** MODIS bands 1-7, PlanetScope 4- and 8-band.
- **Drones and cameras:** MicaSense RedEdge, DJI Phantom 4 Multispectral, an
  approximate RGB camera.
- **Imaging spectrometers (approximate grids):** EnMAP, PRISMA, EMIT.

Add your own in Tools ▸ Sensor profiles.

![Flowchart: reading a pixel spectrum](docs/screenshots/09_flowchart_pick_pixel.png)

## Keyboard shortcuts

| Key | Action |
| --- | --- |
| F1 | Help assistant (on the current dialog's topic inside a dialog) |
| Ctrl+F or Ctrl+L | Focus the search box in the help assistant |
| Delete | Delete the selected spectra (asks first) |
| Ctrl/Shift + click | Plot several spectra |
| Ctrl+A | Select all visible rows |

## Tested on real data

The plugin is exercised end to end inside QGIS 4.0.3 with real data:

- **Soil**: 40 OSSL VisNIR lab spectra (KSSL and ICRAF-ISRIC), imported with
  the plugin's CSV importer. All 40 were suggested as soil.
- **Hyperspectral imagery**: an EnMAP L2A scene of Potsdam (DLR, 24 July
  2022, 224 bands, 6 bad bands) with 120 land-cover-labelled ground points.
  - Image endmembers were saved from a third of the points.
  - SAM matching then gave the correct cover type for 57 % of 82 held-out
    30 m pixels, many of which mix several covers.
- **Multispectral imagery**: a Sentinel-2 L2A scene (29 July 2024), as a
  stacked GeoTIFF and as twelve per-band product files.
  - Both read identical reflectance (vegetation: red 0.040, NIR 0.575).
  - Bare fields matched real soil spectra.
- **Formats**: 13 synthetic files covering every supported format and
  metadata convention (ENVI with bad bands and scale factors, NetCDF
  wavelength cubes, RGBA photos, scaled UInt16, JPEG2000, COG, ERDAS IMG).

Automated tests: 388 unit and widget tests, run under both PyQt5 and PyQt6.
The window itself is checked headlessly in QGIS 4 with this data
(`scripts/make_screenshots.py`): no docking, minimise and restore, keep on
top, in-window messages, no scrolling at 1180×760 and on a 1280×680 laptop
screen, scrolling instead of clipping below that, and dialogs that open on
screen.

## Installing

**From a release zip**

1. Download `spectral_library_manager-<version>.zip` from the
   [Releases page](https://github.com/sharadgupta27/speclib-studio/releases).
2. In QGIS: **Plugins ▸ Manage and Install Plugins ▸ Install from ZIP**.
3. Enable **Speclib Studio** and click its toolbar icon.

**From source**

```powershell
git clone https://github.com/sharadgupta27/speclib-studio.git
cd speclib-studio
.\scripts\dev_install.ps1      # links spectral_library_manager/ into your QGIS 4 (or 3) profile
```

Or copy `spectral_library_manager/` into your QGIS profile's
`python/plugins/` folder by hand. The folder keeps its original name so
that updates replace earlier versions in place.

The plugin needs `scipy` and `matplotlib`. The following are optional:

- `pyarrow` for Parquet export;
- `spectral` for the JHU/ASTER/ECOSTRESS/USGS importers;
- `anthropic` for online help answers.

If any are missing, **Plugins ▸ Speclib Studio ▸ Speclib Studio
Settings** shows their status. Its **Install Dependencies** button installs
them into an isolated environment (`~/.qgis_spectral_manager/`), leaving
QGIS's own Python untouched.

## Development

```powershell
git clone https://github.com/sharadgupta27/speclib-studio.git
cd speclib-studio
python -m venv .venv
.\.venv\Scripts\pip install -r requirements-dev.txt
.\.venv\Scripts\pytest tests/                                        # core logic, help engine, widgets
$env:SPECTRAL_MANAGER_QT_BINDING="PyQt5"; .\.venv\Scripts\pytest tests/  # repeat under the other Qt binding
.\.venv\Scripts\pytest tests/ -m live                                 # hits the real ecosis.org API
```

See `docs/ARCHITECTURE.md` for how the code is organised and why, and
`docs/MANUAL_TEST_CHECKLIST.md` for the checks to run by hand inside QGIS.

To build the zip for the QGIS Plugin Repository and run every check its
upload validator and security scan apply (plus version, syntax, icon and
licence checks), then the Qt6 enum check with QGIS's own Python:

```powershell
python scripts/package_plugin.py      # writes dist/spectral_library_manager-<version>.zip
& "C:\Program Files\QGIS 4.0.3\bin\python-qgis.bat" scripts\check_qt6_enums.py spectral_library_manager
```

The README screenshots are taken from the real plugin running headlessly in
QGIS 4, at 2× resolution with the Segoe UI font, and the same run checks the
window's behaviour:

```powershell
& "C:\Program Files\QGIS 4.0.3\bin\python-qgis.bat" scripts\make_screenshots.py `
    <plugin folder> <real data folder> docs\screenshots <temp folder>
```

The real data folder holds `ossl_soil_vnir.csv` (OSSL VisNIR), `enmap/`
(EnMAP-Box example data: `enmap_potsdam.tif`, `landcover_potsdam_point.gpkg`),
`s2/s2_stack_12band.tif` and the per-band Sentinel-2 L2A COGs in
`S2A_10SGF_20240729_0_L2A/`.

## Contributing and support

Bug reports and feature requests are welcome on the
[issue tracker](https://github.com/sharadgupta27/speclib-studio/issues).
Please include your QGIS version, the image format or library file
involved, and, for display problems, a screenshot. Pull requests should
pass the test suite under both Qt bindings.

## License

GPL-3.0 (see `LICENSE`), as required for the QGIS Plugin Repository.
