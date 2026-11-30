"""The help assistant's knowledge base: one :class:`Topic` per feature or
concept of the plugin.

Each topic carries:

- ``summary``: one or two sentences, used as the lead of an answer;
- ``theory``: the scientific background (simple HTML: p, b, i, ul, li);
- ``steps``: how to do it in the plugin, in order;
- ``flow``: the process chain as flowchart nodes ``(kind, text[, note])``,
  where kind is one of ``start``, ``input``, ``process``, ``decision``,
  ``output``, ``ui``; a decision's ``note`` labels its side branch;
- ``tips``, ``references`` and ``related`` topic ids.

Pure Python (no Qt/QGIS), so the retrieval engine in :mod:`help_engine`
and the knowledge base itself are unit tested without QGIS.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Topic:
    id: str
    title: str
    category: str
    keywords: tuple[str, ...]
    summary: str
    theory: str = ""
    steps: tuple[str, ...] = ()
    flow: tuple[tuple[str, ...], ...] = ()
    tips: tuple[str, ...] = ()
    references: tuple[str, ...] = ()
    related: tuple[str, ...] = ()
    is_processing: bool = False
    questions: tuple[str, ...] = field(default=())  # example phrasings, also used for matching


CATEGORIES = (
    "Getting started",
    "Libraries and import",
    "Images and pixels",
    "Processing",
    "Comparison and indices",
    "Map and export",
    "Settings and troubleshooting",
)

TOPICS: tuple[Topic, ...] = (
    # ------------------------------------------------------------------ getting started
    Topic(
        id="getting_started",
        title="Getting started",
        category="Getting started",
        keywords=("start", "begin", "first", "overview", "tutorial", "introduction", "workflow", "what can", "features"),
        questions=("how do I start", "what does this plugin do", "give me an overview"),
        summary=(
            "Spectral Manager keeps field and lab spectra in one GeoPackage store, reads pixel spectra from any "
            "image QGIS opens, compares them with your libraries, and exports ML-ready tables."
        ),
        theory=(
            "<p>A <b>spectral library</b> is a collection of reflectance spectra of known materials (soils, "
            "vegetation, minerals, water). Comparing an unknown spectrum, for example an image pixel, with such a "
            "library is the basis of spectral identification, endmember selection and training-data preparation "
            "for classification.</p>"
            "<p>The plugin organises data as <b>store</b> (one .gpkg file) &gt; <b>libraries</b> (campaigns or "
            "reference sets) &gt; <b>samples</b> (a physical target, optionally with a location) &gt; "
            "<b>spectra</b> (one or more measurements of a sample).</p>"
        ),
        steps=(
            "Click the Spectral Manager toolbar icon to open the dock.",
            "Create a new store (or open one) on the welcome page.",
            "Import spectra: Import > Spectra files, External libraries, or Example soil & vegetation spectra.",
            "Click spectra in the table to plot them; right-click for processing.",
            "Turn on Pick pixel and click an image on the map to compare its spectrum with your library.",
            "Save useful pixels to a library, then Export an ML-ready table.",
        ),
        flow=(
            ("start", "Open the Spectral Manager dock"),
            ("ui", "Create or open a store (.gpkg)"),
            ("input", "Import spectra (files, external libraries, examples)"),
            ("process", "Explore: plot, process, compare"),
            ("input", "Pick pixels from imagery"),
            ("process", "Rank library matches, save pixels"),
            ("output", "Export ML dataset / map samples"),
        ),
        related=("store", "import_files", "pick_pixel", "ml_export"),
    ),
    Topic(
        id="store",
        title="Spectral library store (GeoPackage)",
        category="Getting started",
        keywords=("store", "geopackage", "gpkg", "database", "sqlite", "open", "create", "change store", "file", "save data"),
        questions=("how do I create a store", "where is my data saved", "open an existing store"),
        summary=(
            "A store is one GeoPackage file holding all your libraries, samples and spectra. It also opens in "
            "QGIS's Browser like any GeoPackage."
        ),
        theory=(
            "<p>Spectra are variable-length arrays (a few bands for Sentinel-2, thousands for an ASD). They are "
            "stored as packed float64 arrays in attribute tables registered in <i>gpkg_contents</i>, so the file "
            "stays a valid, portable GeoPackage. Every change is written immediately; there is no separate save "
            "step.</p>"
        ),
        steps=(
            "On the welcome page click Create new store... and choose a .gpkg file name.",
            "Or click Open existing store... to reopen a .gpkg/.sqlite/.db store.",
            "The last store you used is offered with a Reopen button.",
            "Use Change store... in the header to switch to another store.",
        ),
        flow=(
            ("start", "Welcome page"),
            ("decision", "Do you already have a store?", "no: Create new store"),
            ("ui", "Open existing store / Reopen last"),
            ("process", "Plugin validates and opens the GeoPackage"),
            ("output", "Libraries, samples and spectra shown in the dock"),
        ),
        tips=("Keep one store per project and back it up like any data file.",),
        related=("getting_started", "libraries"),
    ),
    Topic(
        id="libraries",
        title="Libraries: create, select, delete",
        category="Libraries and import",
        keywords=("library", "libraries", "new library", "delete library", "campaign", "rename", "select library"),
        questions=("how do I create a new library", "delete a library"),
        summary="Libraries group samples, for example one field campaign or one reference collection.",
        steps=(
            "Click + in the Libraries header to create a library (name and optional description).",
            "Select a library to show its spectra in the table.",
            "Click the bin icon to delete the selected library and everything in it (asks first).",
        ),
        flow=(
            ("ui", "Libraries panel"),
            ("decision", "Need a new one?", "yes: click + and name it"),
            ("ui", "Select the library"),
            ("output", "Its spectra appear in the Spectra table"),
        ),
        related=("store", "spectra_table", "import_files"),
    ),
    Topic(
        id="quick_start",
        title="Example soil and vegetation spectra",
        category="Getting started",
        keywords=("example", "examples", "demo", "sample data", "quick start", "test data", "synthetic"),
        questions=("is there example data", "how do I try the plugin without data"),
        summary=(
            "Import > Example soil & vegetation spectra adds eight physically plausible synthetic spectra "
            "(four crops, four soils) to explore the plugin."
        ),
        theory=(
            "<p>The examples are synthetic but built from documented spectral features: chlorophyll absorption "
            "near 450 and 670 nm, the red edge near 700-750 nm, the NIR plateau, leaf-water absorption near 1450 "
            "and 1940 nm, and for soils an iron-oxide feature near 880 nm and clay/water features near 1400, 1900 "
            "and 2200 nm. They are not measurements.</p>"
        ),
        steps=("Open a store.", "Choose Import > Example soil & vegetation spectra.", "Select spectra in the table to plot them."),
        flow=(("ui", "Import menu"), ("process", "Create 'Quick start' library"), ("output", "8 example spectra ready to plot")),
        related=("getting_started", "import_files"),
    ),
    # ------------------------------------------------------------------ import
    Topic(
        id="import_files",
        is_processing=True,
        title="Import spectra files (CSV, ENVI, ASD)",
        category="Libraries and import",
        keywords=("import", "csv", "tsv", "envi", "sli", "esl", "asd", "viewspecpro", "spectrometer", "load spectra", "file", "drag", "drop", "field spectra", "lab spectra"),
        questions=("how do I import my ASD spectra", "import a csv of spectra", "load an ENVI spectral library"),
        summary=(
            "Import > Spectra files reads CSV/TSV (two-column or matrix layout), ENVI spectral libraries "
            "(.hdr + .sli/.esl) and ASD ViewSpecPro/Indico text exports, with automatic unit clean-up."
        ),
        theory=(
            "<p>Every importer produces (sample, spectrum) pairs and then runs the same data-driven clean-up: "
            "wavelengths are sorted and duplicates averaged, micrometres are converted to nanometres when the "
            "values are below 30, percent reflectance (values above 1.5) is converted to 0-1, and edge bands that "
            "were never measured are trimmed. Every change is listed in the import report.</p>"
            "<p>Re-importing the same file is safe: identical spectra are skipped, while a new measurement of an "
            "existing sample code is kept as a repeat measurement.</p>"
        ),
        steps=(
            "Select (or create) the target library.",
            "Choose Import > Spectra files (CSV, ENVI, ASD)...",
            "Add files with the button or drag and drop them onto the dialog.",
            "Set the sample type and instrument if the files do not say; wavelength units are detected automatically.",
            "Click Import and read the summary (Show Details for per-file notes).",
        ),
        flow=(
            ("input", "CSV / ENVI / ASD files"),
            ("process", "Parse with the matching importer"),
            ("process", "Clean: sort, de-duplicate, nm and 0-1 conversion"),
            ("decision", "Sample code already in the library?", "yes: repeat measurement or skipped duplicate"),
            ("process", "Store pairs in one transaction"),
            ("output", "Import report + spectra in the table"),
        ),
        tips=(
            "Matrix CSV: first column wavelength, one column per spectrum, header = sample codes.",
            "For ENVI binary libraries, add the .hdr; the plugin finds the paired .sli/.esl.",
        ),
        related=("import_external", "libraries", "spectra_table"),
    ),
    Topic(
        id="import_external",
        title="External libraries (ecosis.org, ECOSTRESS/ASTER/JHU, USGS)",
        category="Libraries and import",
        keywords=("ecosis", "ecostress", "aster", "jhu", "usgs", "splib07", "sp07", "external", "online", "reference library", "download", "speclib"),
        questions=("how do I get USGS spectra", "search ecosis", "import ECOSTRESS library"),
        summary=(
            "Import > External libraries searches ecosis.org live, and indexes JHU/ASTER/ECOSTRESS or USGS "
            "SP07 archives you downloaded once from the publisher."
        ),
        theory=(
            "<p>ecosis.org has a public JSON API, so searches are live. The JPL (ECOSTRESS/ASTER/JHU) and USGS "
            "libraries gate their bulk downloads behind forms, so the plugin imports from your downloaded folder "
            "using the <i>spectral</i> package's parsers, with category filters.</p>"
        ),
        steps=(
            "Choose Import > External libraries...",
            "ecosis.org tab: type a search, preview results, tick the spectra and import them into a library.",
            "ECOSTRESS or USGS tab: point to the unzipped archive folder, filter categories, import.",
        ),
        flow=(
            ("decision", "Which source?", "ECOSTRESS/USGS: downloaded archive folder"),
            ("input", "ecosis.org live search"),
            ("process", "Preview and select spectra"),
            ("process", "Convert units, map sample types"),
            ("output", "Spectra added to the chosen library"),
        ),
        tips=("The JHU/ECOSTRESS/USGS tabs need the optional 'spectral' package (Settings > Install Dependencies).",),
        related=("import_files", "dependencies"),
    ),
    Topic(
        id="spectra_table",
        title="Spectra table: search, filter, select, delete",
        category="Libraries and import",
        keywords=("table", "search", "filter", "select", "delete spectra", "sort", "type filter", "right click", "context menu", "shortcut"),
        questions=("how do I plot several spectra", "delete spectra", "filter by type"),
        summary="The table lists the selected library's spectra; select rows to plot them and right-click for actions.",
        steps=(
            "Click a row to plot it; Ctrl/Shift-click to plot several.",
            "Type in the search box to filter by code, instrument or notes; use the type filter for one sample type.",
            "Right-click selected rows for Process, Link, Export and Delete.",
            "Press Delete to delete the selected spectra (asks first).",
        ),
        flow=(("ui", "Select rows"), ("output", "Plot updates"), ("ui", "Right-click"), ("process", "Process / Link / Export / Delete")),
        related=("display_modes", "resample_sensor", "continuum_removal", "smoothing", "normalization"),
    ),
    # ------------------------------------------------------------------ images and pixels
    Topic(
        id="pick_pixel",
        is_processing=True,
        title="Pick pixel: read a spectrum from an image",
        category="Images and pixels",
        keywords=("pick", "pixel", "click", "image", "raster", "map", "spectrum from image", "identify", "endmember", "compare pixel", "hyperspectral", "multispectral"),
        questions=("how do I get the spectrum of a pixel", "compare an image pixel with my library", "click on the map"),
        summary=(
            "Turn on Pick pixel and click any raster on the map: the plugin reads the pixel's spectrum, plots it, "
            "shows indices and ranks the closest library spectra."
        ),
        theory=(
            "<p>The click arrives in the map CRS and is transformed into the raster's CRS. The plugin finds the "
            "raster under the click (the active layer, otherwise the topmost visible raster), works out which bands "
            "are spectral and their wavelengths, reads a pixel window through the QGIS data provider, scales the "
            "values to reflectance once per layer, and then ranks library spectra (see Similarity metrics).</p>"
        ),
        steps=(
            "Add an image to the project (any format QGIS opens).",
            "Select a library to compare with, or tick 'Search all libraries'.",
            "Click Pick pixel in the toolbar (it turns teal).",
            "Click the image on the map. The Spectrum panel shows the pixel, its indices and ranked matches.",
            "Optionally change the window (1, 3x3, 5x5), pin the pixel, or save it to a library.",
        ),
        flow=(
            ("start", "Pick pixel on, click the map"),
            ("process", "Find the raster under the click, reproject the point"),
            ("decision", "Band wavelengths known?", "no: Raster settings (choose sensor or type wavelengths)"),
            ("process", "Read the pixel window (1x1/3x3/5x5), mask no-data"),
            ("process", "Scale to reflectance (per layer)"),
            ("process", "Convolve library to the image bands, rank by metric"),
            ("output", "Plot, index chips, ranked matches"),
        ),
        tips=(
            "You do not need to select the layer in the Layers panel.",
            "Picking works without a library; you then just inspect the pixel.",
        ),
        related=("supported_formats", "raster_settings", "window_averaging", "similarity_metrics", "save_pixel", "pins"),
    ),
    Topic(
        id="supported_formats",
        is_processing=True,
        title="Supported image formats",
        category="Images and pixels",
        keywords=("format", "formats", "geotiff", "cog", "envi", "netcdf", "hdf", "jpeg2000", "jp2", "png", "jpg", "jpeg", "vrt", "gpkg", "img", "erdas", "drone", "photo", "rgb", "orthomosaic", "any image", "wavelength metadata", "band names"),
        questions=("which image formats work", "does it work with drone images", "can I use NetCDF"),
        summary=(
            "Any raster QGIS opens as a georeferenced layer: GeoTIFF/COG, ENVI, ERDAS IMG, JPEG2000, NetCDF, "
            "GeoPackage, VRT, PNG/JPEG photos with world files, WCS and more."
        ),
        theory=(
            "<p>Wavelengths are taken, in order of trust, from: GDAL's IMAGERY domain "
            "(CENTRAL_WAVELENGTH_UM/FWHM_UM); per-band ENVI items (wavelength, fwhm); the SENTINEL2 driver "
            "(WAVELENGTH, BANDWIDTH); NetCDF wavelength dimensions (NETCDF_DIM_wavelength); ENVI header lists; "
            "wavelengths written in band names; sensor band codes such as B04, B8A or SR_B4; and, for photos, "
            "the Red/Green/Blue colour bands. Alpha bands and ENVI bad bands (bbl = 0) are never used. "
            "Paletted (classified) rasters are refused because their values are class codes.</p>"
            "<p>When nothing documents the wavelengths, the band count is matched against 20+ sensor profiles; "
            "if several match, Raster settings asks you to choose.</p>"
        ),
        steps=("Load the image into QGIS as usual.", "Use Pick pixel; if asked, choose the sensor in Raster settings."),
        flow=(
            ("input", "Raster layer"),
            ("decision", "Paletted / single band?", "yes: refused, or assembled from per-band files"),
            ("process", "Drop alpha and bad bands"),
            ("decision", "Wavelengths in metadata, names or codes?", "no: sensor by band count or Raster settings"),
            ("output", "Spectral bands with wavelengths and FWHM"),
        ),
        related=("raster_settings", "per_band_scenes", "reflectance_scaling", "sensor_profiles"),
    ),
    Topic(
        id="raster_settings",
        is_processing=True,
        title="Raster settings: wavelengths, bands used, scaling",
        category="Images and pixels",
        keywords=("raster settings", "settings", "wavelength", "band wavelengths", "custom wavelengths", "sensor choice", "exclude bands", "switch off bands", "water vapour bands", "scale", "offset", "override"),
        questions=("how do I set band wavelengths", "my image has no wavelength metadata", "exclude noisy bands", "change the scale factor"),
        summary=(
            "Raster settings tells the plugin how to read one layer: where its wavelengths come from, which bands "
            "to use and how to scale the values. Settings are saved in the QGIS project."
        ),
        steps=(
            "Select the raster in the Layers panel and choose Map > Raster settings for the active layer, or click "
            "the sliders button on a picked pixel.",
            "Take wavelengths from: the file itself, a sensor with the same band count, or Custom (type centre and "
            "optional FWHM per band).",
            "Untick bands to switch them off, or click 'Switch off water-vapour bands'.",
            "Reflectance scaling: keep Automatic, or choose a Preset / Manual factor and offset.",
            "Click Save settings; the last pixel is read again immediately.",
        ),
        flow=(
            ("ui", "Open Raster settings"),
            ("decision", "Wavelength source?", "Custom: type centres (and FWHM)"),
            ("process", "Choose bands to use"),
            ("decision", "Automatic scaling correct?", "no: preset or manual factor/offset"),
            ("process", "Save to layer custom properties"),
            ("output", "Pixel re-read with the new settings"),
        ),
        tips=("With FWHM values, library spectra are convolved to your bands before comparison (more accurate).",),
        related=("supported_formats", "reflectance_scaling", "sensor_profiles"),
    ),
    Topic(
        id="reflectance_scaling",
        is_processing=True,
        title="Reflectance scaling (DN to reflectance)",
        category="Images and pixels",
        keywords=("scale", "scaling", "reflectance", "dn", "digital number", "10000", "offset", "boa", "-1000", "landsat scale", "0.0000275", "percent", "negative reflectance", "8-bit", "255", "calibration"),
        questions=("why are my reflectance values wrong", "how is DN converted to reflectance", "sentinel-2 offset", "negative reflectance"),
        summary=(
            "Values are scaled to 0-1 reflectance once per layer: from file metadata, ENVI scale factors, "
            "published product rules, or (as a flagged guess) from the image's value range."
        ),
        theory=(
            "<p><b>Order of rules:</b> (1) GDAL scale/offset in the file (applied by QGIS itself); (2) ENVI "
            "'reflectance scale factor'; (3) product rules recognised from the product id: Landsat Collection-2 "
            "Level-2 SR = DN x 0.0000275 - 0.2; Sentinel-2 L2A from baseline 04.00 (25 Jan 2022) = (DN - 1000) / "
            "10000; (4) 8-bit images = DN / 255, flagged as relative brightness; (5) otherwise the 99th "
            "percentile of a decimated read decides: above 150 means DN / 10000, 1.5-150 means percent.</p>"
            "<p><b>Offset check:</b> many distributors (for example the earth-search COGs) have already removed "
            "the Sentinel-2 -1000 offset. If applying it would make the 1st percentile of the image clearly "
            "negative, the offset is dropped and the note says so.</p>"
            "<p>Deciding per layer (not per pixel) matters: per-pixel guessing scales a dark water pixel (DN about "
            "100) as 'percent' and a bright soil pixel as DN / 10000 in the same image.</p>"
        ),
        steps=(
            "Pick a pixel and read the scaling note in the pixel card.",
            "A 'Scaling assumed' chip means it was a guess: confirm or change it in Raster settings.",
        ),
        flow=(
            ("input", "Layer values (as QGIS returns them)"),
            ("decision", "Scale/offset in the file?", "yes: already applied by QGIS"),
            ("decision", "ENVI factor or known product id?", "yes: published rule (offset verified on data)"),
            ("decision", "8-bit image?", "yes: / 255, relative brightness"),
            ("process", "Infer from the 99th percentile of a decimated read"),
            ("output", "factor and offset used for every pixel of the layer"),
        ),
        references=(
            "USGS (2021) Landsat 8-9 Collection 2 Level 2 Science Product Guide.",
            "ESA (2022) Sentinel-2 L2A processing baseline 04.00, BOA_ADD_OFFSET.",
        ),
        related=("raster_settings", "per_band_scenes", "troubleshooting"),
    ),
    Topic(
        id="per_band_scenes",
        is_processing=True,
        title="Per-band files (Landsat, Sentinel-2 SAFE, STAC downloads)",
        category="Images and pixels",
        keywords=("single band", "per band", "band files", "landsat", "sr_b4", "safe", "jp2", "b04", "stac", "earth-search", "planetary computer", "scene", "separate layers"),
        questions=("my Landsat bands are separate files", "single-band raster error", "Sentinel-2 SAFE"),
        summary=(
            "When each band is a separate file, load all of them as layers; one click on any of them assembles "
            "the full spectrum automatically."
        ),
        theory=(
            "<p>Recognised names: Landsat Collection-2 <i>LC09_..._SR_B4.TIF</i> (thermal ST_B10 ignored), "
            "Sentinel-2 SAFE <i>T11SKA_..._B04_10m.jp2</i> (if a band exists at several resolutions, the finest "
            "is used), and STAC downloads named <i>B04.tif</i> or <i>red.tif</i> in one folder per scene. Each "
            "band is sampled at the click in its own resolution and CRS.</p>"
        ),
        steps=("Load all band files of the scene into QGIS.", "Turn on Pick pixel and click any of them."),
        flow=(
            ("input", "Single-band layer clicked"),
            ("process", "Parse product id and band code from the file name"),
            ("process", "Collect layers of the same scene, keep finest resolution"),
            ("process", "Read each band at the click"),
            ("output", "One multi-band spectrum"),
        ),
        related=("supported_formats", "reflectance_scaling"),
    ),
    Topic(
        id="window_averaging",
        title="Window averaging (1x1, 3x3, 5x5) and the 1-sigma envelope",
        category="Images and pixels",
        keywords=("window", "3x3", "5x5", "average", "mean", "noise", "std", "standard deviation", "envelope", "sigma", "neighbourhood"),
        questions=("average several pixels", "reduce noise of a pixel spectrum", "what is the grey band around the pixel"),
        summary=(
            "The pixel card's Window setting averages a 3x3 or 5x5 block around the click; the plot shows the "
            "mean and a +/- 1 standard deviation envelope."
        ),
        theory=(
            "<p>Averaging N independent pixels reduces random sensor noise by about the square root of N (3x3 "
            "gives about 3x better SNR), at the cost of spatial detail and the risk of mixing materials at "
            "edges. The standard deviation shows within-window heterogeneity: a wide envelope means a mixed or "
            "edge window. No-data pixels are ignored.</p>"
        ),
        steps=("Pick a pixel.", "Choose 3x3 or 5x5 in the Window box of the pixel card (remembered for next time)."),
        flow=(
            ("input", "Click position"),
            ("process", "Read the N x N window per band"),
            ("process", "Mask no-data, compute mean and std per band"),
            ("output", "Mean spectrum + 1-sigma envelope, valid-pixel count"),
        ),
        related=("pick_pixel", "save_pixel"),
        is_processing=True,
    ),
    Topic(
        id="pins",
        title="Pin pixels to compare them",
        category="Images and pixels",
        keywords=("pin", "pins", "compare pixels", "keep", "overlay", "markers", "clear pins"),
        questions=("compare two pixels", "keep a pixel on the plot"),
        summary="Pin keeps up to six pixels on the plot (dashed lines) with matching markers on the map.",
        steps=("Pick a pixel and click Pin.", "Pick more pixels; pinned ones stay.", "Clear pins removes them all."),
        flow=(("input", "Picked pixel"), ("ui", "Pin"), ("output", "Dashed curve + map marker"), ("ui", "Clear pins")),
        related=("pick_pixel", "save_pixel"),
    ),
    Topic(
        id="save_pixel",
        is_processing=True,
        title="Save pixels to a library (image endmembers, training data)",
        category="Images and pixels",
        keywords=("save pixel", "save to library", "endmember", "training", "labels", "build library from image", "store pixel", "location", "coordinates"),
        questions=("how do I save a pixel to a library", "build a training library from imagery"),
        summary=(
            "Save to library stores the picked spectrum as a new sample with its WGS84 location, window "
            "statistics and provenance."
        ),
        theory=(
            "<p>Image endmembers are pure-pixel spectra taken from the image itself; they share the image's "
            "sensor, atmosphere and calibration, so they often match other pixels of the same image better than "
            "lab spectra. Saved samples can be mapped, compared and exported like any measured spectrum.</p>"
        ),
        steps=(
            "Pick a pixel (consider a 3x3 window).",
            "Click Save to library... in the pixel card.",
            "Check the library, sample code and suggested sample type; edit the notes if needed.",
            "Optionally tick 'Also save the pinned pixels'. Click Save.",
        ),
        flow=(
            ("input", "Picked pixel (and pins)"),
            ("process", "Suggest sample type from indices"),
            ("ui", "Confirm library, code, type"),
            ("process", "Make codes unique, store location + window stats"),
            ("output", "New samples in the library"),
        ),
        related=("pick_pixel", "sample_suggestion", "ml_export", "show_on_map"),
    ),
    # ------------------------------------------------------------------ processing
    Topic(
        id="resample_sensor",
        title="Resample to a sensor's bands (spectral response convolution)",
        category="Processing",
        keywords=("resample", "resampling", "convolve", "convolution", "srf", "spectral response", "bandpass", "simulate sensor", "sentinel-2", "landsat", "sensor bands", "fwhm", "gaussian"),
        questions=("how do I resample spectra to Sentinel-2", "simulate Landsat bands", "convolve my spectra with a sensor"),
        is_processing=True,
        summary=(
            "Simulates what a sensor would measure over each spectrum by integrating it against each band's "
            "Gaussian spectral response function. Results are saved as new spectra."
        ),
        theory=(
            "<p>A sensor band does not sample one wavelength; it integrates reflectance R(λ) weighted by its "
            "relative spectral response S(λ):</p>"
            "<p><b>R_band = ∫ S(λ) R(λ) dλ / ∫ S(λ) dλ</b></p>"
            "<p>S is modelled as a Gaussian with the band's FWHM (σ = FWHM / 2.355). The integral is evaluated "
            "with the trapezoidal rule on a dense grid (step ≤ σ/10) over ± 4σ, onto which the source is linearly "
            "interpolated, so the result does not depend on how evenly the source is sampled. Bands whose centre "
            "lies outside the measured range, or whose response falls mostly on missing data, return NaN rather "
            "than an extrapolated value.</p>"
        ),
        steps=(
            "Select the spectra in the table.",
            "Right-click > Process > Resample to a sensor's bands...",
            "Choose a sensor (built-in or custom) and click Use this sensor.",
            "New spectra tagged '-> sensor' are added to the same samples.",
        ),
        flow=(
            ("input", "Selected spectra (fine wavelength grid)"),
            ("ui", "Choose sensor profile"),
            ("process", "For each band: build Gaussian SRF (σ = FWHM/2.355)"),
            ("process", "Interpolate spectrum on dense grid within ±4σ"),
            ("decision", "Band centre inside measured range?", "no: NaN (not extrapolated)"),
            ("process", "Trapezoidal integral of SRF x R / ∫ SRF"),
            ("output", "New spectra at the sensor's band centres"),
        ),
        tips=("Use custom sensors (Tools > Sensor profiles) for official SRF-derived band tables.",),
        references=("Trishchenko et al. (2002) Effects of spectral response function on surface reflectance, Remote Sens. Environ. 81.",),
        related=("sensor_profiles", "cross_library_resample", "similarity_metrics"),
    ),
    Topic(
        id="continuum_removal",
        title="Continuum removal",
        category="Processing",
        keywords=("continuum", "continuum removal", "convex hull", "hull", "absorption", "band depth", "absorption feature", "clay", "2200"),
        questions=("how do I run continuum removal", "what is continuum removal", "compare absorption features"),
        is_processing=True,
        summary=(
            "Divides each spectrum by its convex-hull envelope so absorption features can be compared by depth "
            "and shape regardless of overall brightness."
        ),
        theory=(
            "<p>The <b>continuum</b> is the upper convex hull of the spectrum: straight segments connecting local "
            "maxima so that no point lies above it. Continuum-removed reflectance is</p>"
            "<p><b>R_cr(λ) = R(λ) / C(λ)</b></p>"
            "<p>which equals 1 on the hull and dips below 1 inside absorption features. <b>Band depth</b> = 1 - "
            "R_cr at the band centre is linked to the abundance of the absorber (Clark & Roush 1984), for example "
            "clay minerals near 2200 nm, iron oxides near 900 nm and chlorophyll near 670 nm.</p>"
        ),
        steps=(
            "Select the spectra.",
            "Right-click > Process > Continuum removal (saved as new spectra), or",
            "just view it: Spectrum panel > Show: Continuum removed (display only).",
        ),
        flow=(
            ("input", "Spectrum R(λ)"),
            ("process", "Upper convex hull of (λ, R) points"),
            ("process", "Interpolate hull to every band: C(λ)"),
            ("process", "R_cr = R / C"),
            ("output", "Continuum-removed spectrum (1 = no absorption)"),
        ),
        references=("Clark, R.N. & Roush, T.L. (1984) Reflectance spectroscopy: quantitative analysis techniques, J. Geophys. Res. 89.",),
        related=("display_modes", "normalization", "spectral_indices"),
    ),
    Topic(
        id="normalization",
        title="Normalization (max, L2, min-max, area)",
        category="Processing",
        keywords=("normalize", "normalise", "normalization", "scale", "brightness", "l2", "unit vector", "minmax", "area", "divide by max"),
        questions=("how do I normalize spectra", "remove brightness differences"),
        is_processing=True,
        summary="Rescales each spectrum to remove brightness (albedo/illumination) differences while keeping shape.",
        theory=(
            "<ul><li><b>Divide by maximum</b>: R / max(R); the peak becomes 1.</li>"
            "<li><b>Unit vector (L2)</b>: R / sqrt(Σ R²); makes Euclidean distance equivalent to angle-based "
            "comparison.</li>"
            "<li><b>Min-max</b>: (R - min) / (max - min); spans exactly 0-1, removes offset too.</li>"
            "<li><b>Unit area</b>: R / ∫ R dλ (trapezoidal, over measured bands); compares spectra as "
            "distributions.</li></ul>"
            "<p>Normalization removes multiplicative brightness effects (shadow, moisture darkening, grain size "
            "in part); use it before shape-based comparisons or ML on mixed-illumination data.</p>"
        ),
        steps=("Select spectra.", "Right-click > Process > Normalize > choose a method.", "Normalized copies are saved as new spectra."),
        flow=(
            ("input", "Spectrum R"),
            ("decision", "Method?", "L2 / min-max / area"),
            ("process", "Divide by maximum (default)"),
            ("output", "Normalized spectrum saved as new"),
        ),
        related=("continuum_removal", "similarity_metrics", "display_modes"),
    ),
    Topic(
        id="smoothing",
        title="Savitzky-Golay smoothing",
        category="Processing",
        keywords=("smooth", "smoothing", "savitzky", "golay", "savgol", "denoise", "noise", "filter", "polynomial", "window length"),
        questions=("how do I smooth noisy spectra", "run savitzky golay", "reduce noise in ASD spectra"),
        is_processing=True,
        summary=(
            "Fits a low-order polynomial in a moving window to each spectrum, reducing noise while preserving "
            "the shape of absorption features."
        ),
        theory=(
            "<p>For each band, a polynomial of order p is least-squares fitted to the w neighbouring bands (w "
            "odd, w &gt; p) and its value at the centre replaces the original. This is equivalent to convolution "
            "with fixed coefficients (Savitzky & Golay 1964). Compared with a moving average it preserves peak "
            "height and width much better. Larger w smooths more; p = 2-3 preserves features.</p>"
            "<p>Missing (NaN) bands are bridged linearly for the fit and restored afterwards, so a gap stays a "
            "gap instead of spreading across the window.</p>"
        ),
        steps=(
            "Select spectra.",
            "Right-click > Process > Smooth (Savitzky-Golay)...",
            "Set window length (odd, in bands; the dialog shows the width in nm) and polynomial order.",
            "Click Smooth; smoothed copies are saved as new spectra.",
        ),
        flow=(
            ("input", "Noisy spectrum"),
            ("ui", "Choose window w (odd) and order p < w"),
            ("process", "Bridge NaN gaps temporarily"),
            ("process", "Local polynomial fit in each window"),
            ("process", "Restore NaN gaps"),
            ("output", "Smoothed spectrum saved as new"),
        ),
        tips=("For a 1 nm ASD spectrum, w = 11-21 and p = 2 are typical.",),
        references=("Savitzky, A. & Golay, M.J.E. (1964) Smoothing and differentiation of data by simplified least squares procedures, Anal. Chem. 36.",),
        related=("display_modes", "import_files"),
    ),
    Topic(
        id="cross_library_resample",
        title="Resample a library onto another library's wavelengths",
        category="Processing",
        keywords=("cross library", "resample library", "common grid", "interpolate", "different instruments", "match wavelengths"),
        questions=("compare two libraries with different wavelengths", "put a library on another's grid"),
        is_processing=True,
        summary=(
            "Tools > Resample a library linearly interpolates every spectrum of one library onto another "
            "library's (or one reference spectrum's) wavelength grid, creating a new library."
        ),
        theory=(
            "<p>Linear interpolation is appropriate when the target is an observed grid rather than a sensor "
            "with known band responses; it makes no claim about spectral response shape. Values outside the "
            "source range become NaN (or edge values if chosen). For sensor simulation use Resample to a "
            "sensor's bands instead.</p>"
        ),
        steps=(
            "Tools > Resample a library onto another's wavelengths...",
            "Choose the source library and the target library (and optionally a target spectrum).",
            "Run; a new library is created and selected.",
        ),
        flow=(
            ("input", "Source library + target grid"),
            ("process", "Linear interpolation of each spectrum"),
            ("decision", "Outside source range?", "yes: NaN or edge value"),
            ("output", "New resampled library"),
        ),
        related=("resample_sensor",),
    ),
    Topic(
        id="display_modes",
        title="Display modes: reflectance, continuum removed, normalized, 1st derivative",
        category="Processing",
        keywords=("display", "show", "view", "derivative", "first derivative", "dr/dλ", "red edge", "mode"),
        questions=("what does the derivative view show", "change the plot display"),
        is_processing=True,
        summary="The Show box transforms the plotted curves only (nothing is saved): reflectance, continuum removed, ÷ max, or dR/dλ.",
        theory=(
            "<p>The <b>first derivative</b> dR/dλ (central differences, shown per µm) peaks where reflectance "
            "rises fastest: on vegetation the main peak is the red edge (about 700-740 nm), whose position "
            "shifts with chlorophyll. Derivatives also remove constant offsets and sharpen absorption shoulders, "
            "but amplify noise, so smooth first if needed.</p>"
        ),
        steps=("In the Spectrum panel choose Show: Reflectance / Continuum removed / Normalized / 1st derivative.",),
        flow=(("input", "Plotted spectra"), ("decision", "Mode?", "derivative: np.gradient x 1000"), ("output", "Transformed curves on the plot")),
        related=("continuum_removal", "normalization", "smoothing", "plot_tools"),
    ),
    Topic(
        id="quality_flags",
        title="Quality flags",
        category="Processing",
        keywords=("quality", "flag", "snr", "view angle", "sun angle", "good", "warn", "bad", "unverified"),
        questions=("what does the quality column mean",),
        summary="Each spectrum has a quality flag (good / warn / bad / unverified) from an SNR and geometry heuristic.",
        theory=(
            "<p>Worst-of-three rule: SNR &lt; 15 bad, &lt; 40 warn; view zenith &gt; 50° bad, &gt; 30° warn; sun "
            "zenith &gt; 75° bad, &gt; 60° warn. With none of these known the flag is 'unverified'. It is a "
            "transparent default, not instrument-specific QA.</p>"
        ),
        flow=(("input", "SNR, view and sun zenith"), ("process", "Threshold each, keep the worst"), ("output", "good / warn / bad / unverified")),
        related=("spectra_table",),
    ),
    # ------------------------------------------------------------------ comparison
    Topic(
        id="similarity_metrics",
        title="Similarity metrics: SAM, correlation, RMSE, SID",
        category="Comparison and indices",
        keywords=("sam", "spectral angle", "angle", "correlation", "pearson", "rmse", "sid", "divergence", "similarity", "match", "matching", "rank", "ranking", "closest", "classify", "identify", "metric"),
        questions=("how are matches ranked", "what is spectral angle mapper", "which metric should I use", "identify a material"),
        is_processing=True,
        summary=(
            "The picked spectrum is compared with every library spectrum and ranked by the chosen metric "
            "(Match by): spectral angle, correlation, RMSE or spectral information divergence."
        ),
        theory=(
            "<ul><li><b>Spectral Angle Mapper (SAM)</b>: θ = arccos( a·b / (|a||b|) ), in degrees. Insensitive "
            "to a constant brightness factor (illumination, albedo). Lower is closer (Kruse et al. 1993).</li>"
            "<li><b>Correlation (r)</b>: Pearson correlation of the two spectra; insensitive to gain and offset. "
            "Higher is closer.</li>"
            "<li><b>RMSE</b>: sqrt(mean((a-b)²)); sensitive to absolute brightness. Lower is closer.</li>"
            "<li><b>SID</b>: spectra as probability distributions p, q; SID = Σ p log(p/q) + Σ q log(q/p) "
            "(Chang 2000). Lower is closer.</li></ul>"
            "<p><b>Alignment:</b> when the image's band FWHMs are known (or a sensor was chosen), each library "
            "spectrum is first convolved to the image bands, the physically correct comparison. Otherwise both "
            "are compared at the coarser spectrum's own bands within their overlap; values are never invented "
            "between a multispectral pixel's few bands.</p>"
        ),
        steps=(
            "Pick a pixel (or rank happens automatically after each pick).",
            "Choose Match by in the Closest library spectra section.",
            "Tick 'Search all libraries' to compare with everything.",
            "Double-click a match to find it in the table.",
        ),
        flow=(
            ("input", "Query spectrum (pixel)"),
            ("decision", "Image band FWHMs known?", "no: compare at the coarser grid in the overlap"),
            ("process", "Convolve each library spectrum to the image bands (cached)"),
            ("process", "Compute SAM / r / RMSE / SID"),
            ("process", "Sort, keep the top 25"),
            ("output", "Ranked list + top 5 drawn on the plot"),
        ),
        tips=(
            "SAM is the safest default for imagery (illumination differences).",
            "Use RMSE when absolute reflectance matters (e.g. calibrated targets).",
        ),
        references=(
            "Kruse, F.A. et al. (1993) The Spectral Image Processing System (SIPS), Remote Sens. Environ. 44.",
            "Chang, C.-I. (2000) An information-theoretic approach to spectral variability, IEEE TIT 46.",
        ),
        related=("pick_pixel", "resample_sensor", "normalization"),
    ),
    Topic(
        id="spectral_indices",
        title="Spectral indices (NDVI, NDWI, NDMI, NBR, BSI, NDSI, CAI, REP, ExG, VARI)",
        category="Comparison and indices",
        keywords=("index", "indices", "ndvi", "ndwi", "ndmi", "nbr", "bsi", "ndsi", "cai", "rep", "red edge", "exg", "vari", "vegetation index", "chips", "moisture", "burn", "snow", "residue"),
        questions=("what is NDVI", "what do the chips mean", "how are indices computed", "red edge position"),
        is_processing=True,
        summary=(
            "Chips under the pixel card (and for a single selected spectrum) show the indices the spectrum "
            "supports, computed from broadband equivalents so hyperspectral and multispectral data agree."
        ),
        theory=(
            "<p>Broadband equivalents are mean reflectance in windows: blue 450-510, green 540-580, red 640-680, "
            "NIR 780-880, SWIR1 1550-1750, SWIR2 2080-2350 nm (sparse sensors use the band inside the window, "
            "never a value interpolated across a gap).</p>"
            "<ul><li>NDVI = (NIR - red)/(NIR + red), Rouse 1974: vegetation vigour.</li>"
            "<li>NDWI = (green - NIR)/(green + NIR), McFeeters 1996: open water &gt; 0.</li>"
            "<li>NDMI = (NIR - SWIR1)/(NIR + SWIR1): canopy and soil water.</li>"
            "<li>NBR = (NIR - SWIR2)/(NIR + SWIR2): burn severity, dry soil.</li>"
            "<li>BSI = ((SWIR1 + red) - (NIR + blue)) / (sum): bare soil &gt; 0.</li>"
            "<li>NDSI = (green - SWIR1)/(green + SWIR1): snow &gt; 0.4.</li>"
            "<li>CAI = 100 x (0.5(R2.0 + R2.2) - R2.1 µm), Nagler 2003: crop residue vs soil (hyperspectral only).</li>"
            "<li>REP = 700 + 40 ((R670 + R780)/2 - R700)/(R740 - R700), Guyot & Baret 1988: red-edge position.</li>"
            "<li>ExG = 2g - r - b (chromatic coordinates) and VARI = (G - R)/(G + R - B): RGB-only greenness.</li></ul>"
            "<p>Ratios are not reported when both terms are below about 1 % reflectance (deep water, shadow), "
            "where they are noise.</p>"
        ),
        flow=(
            ("input", "Spectrum (any sensor)"),
            ("process", "Broadband means in fixed windows"),
            ("decision", "All windows of an index measured?", "no: index not shown"),
            ("process", "Normalized differences / narrow-band formulas"),
            ("output", "Index chips with tooltips"),
        ),
        references=(
            "Rouse et al. (1974) NASA SP-351.",
            "McFeeters (1996) Int. J. Remote Sens. 17.",
            "Nagler et al. (2003) Remote Sens. Environ. 87.",
            "Guyot & Baret (1988) Proc. 4th Int. Coll. Spectral Signatures.",
        ),
        related=("sample_suggestion", "pick_pixel"),
    ),
    Topic(
        id="sample_suggestion",
        title="Sample-type suggestion ('Looks like ...')",
        category="Comparison and indices",
        keywords=("looks like", "suggest", "suggestion", "sample type", "classify pixel", "vegetation or soil", "water detection"),
        questions=("how does it decide vegetation or soil", "why does it say looks like soil"),
        is_processing=True,
        summary=(
            "A transparent rule on the indices pre-fills the sample type when saving a pixel. It is a "
            "suggestion, not a classification."
        ),
        theory=(
            "<p>Order of tests: snow (NDSI &gt; 0.4 and bright green); water (near-black NIR &lt; 0.06 and SWIR "
            "&lt; 0.04, or NDWI &gt; 0.2 with dark NIR and SWIR); vegetation (NDVI ≥ 0.5, or 0.3-0.5 without "
            "soil signs); soil (BSI &gt; 0.1 or NDMI &lt; -0.1 or NDVI &lt; 0.3), unless CAI &gt; 3 indicates "
            "dry crop residue. RGB photos use excess green. Calibrated on 40 real OSSL lab soils (all suggested "
            "as soil). Mixed 30 m pixels (urban with trees) are correctly called 'vegetation' by NDVI, so treat "
            "the suggestion as a hint.</p>"
        ),
        flow=(
            ("input", "Index values"),
            ("decision", "Snow or water signature?", "yes: snow_ice / water"),
            ("decision", "NDVI ≥ 0.5, or 0.3-0.5 without soil signs?", "yes: vegetation"),
            ("decision", "CAI > 3?", "yes: vegetation (residue)"),
            ("output", "soil"),
        ),
        related=("spectral_indices", "save_pixel"),
    ),
    # ------------------------------------------------------------------ map and export
    Topic(
        id="link_features",
        is_processing=True,
        title="Link samples to vector layer features",
        category="Map and export",
        keywords=("link", "linking", "vector", "feature", "attribute", "join", "sample code", "points layer", "plots"),
        questions=("link my samples to field plots", "join spectra to a shapefile"),
        summary=(
            "Map > Link samples to layer features matches sample codes to an attribute of any vector layer and "
            "can copy each feature's location to the sample."
        ),
        steps=(
            "Select the library.",
            "Map > Link samples to layer features...",
            "Choose the layer; the key field matching the most samples is pre-selected.",
            "Review the preview, optionally copy locations, and finish.",
        ),
        flow=(
            ("input", "Samples + vector layer"),
            ("process", "Match sample codes to a key field (101 = 101.0)"),
            ("ui", "Review preview"),
            ("output", "Samples linked (and located)"),
        ),
        related=("show_on_map",),
    ),
    Topic(
        id="show_on_map",
        title="Show sample locations on the map",
        category="Map and export",
        keywords=("show on map", "map", "points", "locations", "layer", "symbology", "add layer"),
        questions=("show my samples on the map",),
        summary="Map > Show sample locations adds a point layer of the library's located samples, coloured by sample type.",
        steps=("Select the library.", "Map > Show sample locations on the map."),
        flow=(("input", "Samples with lon/lat"), ("process", "Build GeoJSON point layer"), ("output", "Categorised layer in the 'Spectral Manager' group")),
        related=("link_features", "save_pixel"),
    ),
    Topic(
        id="ml_export",
        title="Export an ML-ready dataset (CSV / Parquet)",
        category="Map and export",
        keywords=("export", "ml", "machine learning", "training", "csv", "parquet", "dataset", "balance", "balanced", "class", "table", "random forest"),
        questions=("export spectra for machine learning", "balanced training dataset", "export as parquet"),
        is_processing=True,
        summary=(
            "Export... writes one row per spectrum with metadata columns and one column per wavelength, "
            "optionally class-balanced and optionally simulating a sensor's bands."
        ),
        theory=(
            "<p>Spectra on different grids cannot share columns, so the export either keeps the first "
            "spectrum's native grid (others interpolated onto it) or convolves every spectrum to a sensor "
            "(recommended for models applied to imagery). <b>Balanced sampling</b> randomly subsamples each "
            "class to the size of the smallest (or a chosen size), avoiding classifiers biased to the majority "
            "class. Parquet needs the optional pyarrow package.</p>"
        ),
        steps=(
            "Select a library and click Export... (or right-click selected spectra > Export).",
            "Choose the grid: native or Simulate <sensor>.",
            "Optionally enable class balancing.",
            "Choose CSV or Parquet and the file, then Export.",
        ),
        flow=(
            ("input", "Library or selected spectra"),
            ("decision", "Grid?", "sensor: SRF convolution"),
            ("decision", "Balance classes?", "yes: subsample each class"),
            ("process", "Build table: metadata + one column per band"),
            ("output", "CSV or Parquet file"),
        ),
        related=("resample_sensor", "save_pixel"),
    ),
    Topic(
        id="plot_tools",
        title="Plot tools: zoom, pan, regions, hover, copy, save, CSV",
        category="Map and export",
        keywords=("plot", "zoom", "pan", "hover", "readout", "regions", "vis", "nir", "swir", "water vapour", "save image", "copy image", "png", "svg", "pdf", "export csv", "legend"),
        questions=("save the plot as an image", "what are the grey hatched bands", "export plotted values"),
        summary=(
            "The plot toolbar resets, zooms and pans the view, toggles spectral regions, copies or saves the image "
            "(PNG/SVG/PDF) and exports the plotted values as CSV. Hover to read every curve's value."
        ),
        theory=(
            "<p>Shaded regions mark VIS (400-700), NIR (700-1300), SWIR-1 (1300-1900) and SWIR-2 (1900-2500 nm). "
            "Hatched bands at about 1340-1460 and 1790-1960 nm are atmospheric water-vapour absorption windows, "
            "where field and airborne spectra are unreliable. The colour strip shows the visible spectrum.</p>"
        ),
        flow=(("ui", "Plot toolbar"), ("decision", "Action?", "zoom / pan / regions"), ("output", "Image or CSV file")),
        related=("display_modes",),
    ),
    Topic(
        id="sensor_profiles",
        title="Sensor profiles (built-in and custom)",
        category="Settings and troubleshooting",
        keywords=("sensor", "profile", "profiles", "custom sensor", "band table", "planetscope", "micasense", "dji", "modis", "enmap", "prisma", "emit", "srf file"),
        questions=("add my own sensor", "which sensors are built in"),
        summary=(
            "Tools > Sensor profiles lists 20+ built-in sensors and lets you create, import (CSV) and export "
            "custom band tables (name, centre nm, FWHM nm)."
        ),
        theory=(
            "<p>Built-in: Sentinel-2 L1C/L2A (+10-band and 4-band stacks), Landsat 4-5 TM, 7 ETM+, 8/9 OLI "
            "(SR and TOA), MODIS 1-7, PlanetScope 4/8-band, MicaSense RedEdge, DJI P4 Multispectral, RGB camera, "
            "and approximate EnMAP/PRISMA/EMIT grids. Multispectral values are the agencies' published centres "
            "and widths.</p>"
        ),
        steps=("Tools > Sensor profiles...", "Pick a sensor to view it, or create one and enter/import rows.", "Save as custom."),
        flow=(("ui", "Sensor profiles"), ("input", "Band rows or CSV"), ("output", "Custom sensor usable everywhere")),
        related=("resample_sensor", "raster_settings"),
    ),
    Topic(
        id="dependencies",
        title="Dependencies and the Settings dialog",
        category="Settings and troubleshooting",
        keywords=("install", "dependencies", "dock does not open", "does not open", "won't open", "cannot load", "scipy", "matplotlib", "pyarrow", "spectral", "anthropic", "package", "pip", "venv", "settings", "missing package"),
        questions=("install missing packages", "the dock does not open"),
        summary=(
            "Plugins > Spectral Manager > Spectral Manager Settings shows package status and installs missing "
            "packages into an isolated environment, never into QGIS's own Python."
        ),
        steps=("Open the Settings dialog.", "Click Install Dependencies.", "Restart QGIS when advised."),
        flow=(("ui", "Settings"), ("process", "Check packages"), ("process", "Download standalone Python, build venv"), ("output", "Packages available after restart")),
        related=("troubleshooting", "help_assistant"),
    ),
    Topic(
        id="troubleshooting",
        is_processing=True,
        title="Troubleshooting common problems",
        category="Settings and troubleshooting",
        keywords=("error", "problem", "not working", "wrong", "no matches", "empty", "fails", "bug", "issue", "outside", "no data", "single-band", "paletted", "negative", "slow"),
        questions=("why are there no matches", "pixel is no-data", "values look too high", "it says single-band raster"),
        summary="Common messages and what to do about them.",
        theory=(
            "<ul><li><b>No library spectrum overlaps</b>: library and image cover different wavelengths; check "
            "units or choose another library.</li>"
            "<li><b>Outside this raster</b>: click inside the image footprint.</li>"
            "<li><b>No-data in every band</b>: the pixel is masked; pick elsewhere.</li>"
            "<li><b>Single-band raster</b>: load all band files of the scene, or use a multi-band image.</li>"
            "<li><b>Paletted image</b>: class codes, not a spectrum.</li>"
            "<li><b>Reflectance looks 10x/100x off or negative</b>: open Raster settings and fix the scaling.</li>"
            "<li><b>Scaling assumed chip</b>: the factor was guessed; confirm it.</li>"
            "<li><b>Matches feel wrong</b>: try SAM, a 3x3 window, and switch off water-vapour bands.</li></ul>"
        ),
        flow=(
            ("input", "Problem message"),
            ("decision", "About wavelengths or scaling?", "yes: Raster settings"),
            ("decision", "About location or no-data?", "yes: click inside valid image area"),
            ("output", "Fixed, or ask the help assistant"),
        ),
        related=("raster_settings", "reflectance_scaling", "per_band_scenes"),
    ),
    Topic(
        id="interface",
        title="Interface, layout and keyboard shortcuts",
        category="Settings and troubleshooting",
        keywords=("interface", "layout", "dock", "resize", "narrow", "wide", "dark theme", "shortcut", "keyboard", "f1", "delete key", "float", "window", "undock"),
        questions=("keyboard shortcuts", "make the window bigger", "undock the panel"),
        summary=(
            "The dock adapts to its width (three columns, two columns, or stacked). Float it with the Pop out "
            "button to get a free, resizable window. F1 opens the help assistant."
        ),
        steps=(
            "Drag the dock edge to resize; the layout switches automatically.",
            "Help > Pop out into a window to float the dock (resize it freely); double-click its title to dock it again.",
            "Shortcuts: F1 help, Delete deletes selected spectra, Ctrl+A selects visible rows.",
        ),
        flow=(("ui", "Dock width"), ("decision", "≥ 1050 px?", "640-1050: two columns; < 640: stacked"), ("output", "Three-column layout")),
        related=("help_assistant",),
    ),
    Topic(
        id="help_assistant",
        title="Using the help assistant",
        category="Settings and troubleshooting",
        keywords=("help", "assistant", "ask", "question", "chat", "online", "claude", "api key", "offline", "nlp"),
        questions=("how does the help work", "can I ask questions", "use claude for help"),
        summary=(
            "Ask any question in plain language. The built-in engine answers offline from this guide with theory, "
            "steps and a flowchart; optional online mode lets Claude answer anything, grounded in this guide."
        ),
        theory=(
            "<p>The offline engine normalises your question (spelling tolerance, synonyms, stemming), scores every "
            "topic with BM25 over titles, keywords, example questions and text, and composes the answer. For "
            "processing questions it always includes the theory and a flowchart of the process chain.</p>"
            "<p>Online mode (optional) sends your question and the most relevant guide sections to Claude "
            "(Anthropic) and draws the flowchart it returns. It needs the optional 'anthropic' package and an "
            "API key; only your question and guide text are sent.</p>"
        ),
        steps=("Press F1 or click Help > Ask the help assistant.", "Type a question and press Enter, or browse topics on the left.", "Click related topics to follow up."),
        flow=(
            ("input", "Your question"),
            ("process", "Normalise: spelling, synonyms, stems"),
            ("process", "Score topics (BM25)"),
            ("decision", "Confident match?", "no: online Claude (if enabled) or suggestions"),
            ("output", "Answer: theory, steps, flowchart, related"),
        ),
        related=("getting_started", "interface"),
    ),
)

TOPICS_BY_ID: dict[str, Topic] = {t.id: t for t in TOPICS}
