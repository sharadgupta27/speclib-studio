# Manual test checklist (inside real QGIS)

The automated test suite (`pytest tests/`) covers every pure-Python
algorithm and import/construction-checks every QGIS-dependent module. It
cannot exercise real `QgsVectorLayer`/`QgsRasterLayer` behavior, the
Browser panel, or a real map canvas. Run through this list inside an actual
QGIS install (ideally once on QGIS 3.28-3.4x/PyQt5 and once on QGIS
4.x/PyQt6) before a release.

## 0. Install and dependency installer

- [ ] `scripts/dev_install.ps1` symlinks (or copies) the plugin into your
      QGIS profile; it appears and enables cleanly in the Plugin Manager.
- [ ] On a QGIS Python missing `scipy`/`matplotlib`, clicking the toolbar
      icon opens **Speclib Studio Settings** (not the main window); the package
      table correctly shows each required/optional package's installed
      version (or "Not installed") and a red "Missing"/orange "Outdated"/
      green "OK" status.
- [ ] Clicking "Install Dependencies" downloads a standalone Python
      interpreter (first run only: watch `~/.qgis_spectral_manager/python_standalone/`
      appear) then builds a venv and installs the missing packages, with
      the progress bar and status text updating throughout (download %,
      "Extracting Python...", "Creating virtual environment...",
      "Installing X, Y, Z...").
- [ ] "Cancel" during a download/install actually stops it (check the
      QGIS message log for "Installation cancelled") without leaving a
      half-extracted `python_standalone/` or partial venv that breaks the
      next install attempt.
- [ ] After a successful install, "Refresh Status" shows every required
      package as OK, and closing/reopening the Settings dialog (or
      restarting QGIS) still shows them as OK: confirming the venv
      persists and `ensure_venv_packages_available()` re-activates it on
      the next QGIS session.
- [ ] With dependencies satisfied, the toolbar icon now opens the actual
      Speclib Studio window instead of Settings.
- [ ] **Plugins → Speclib Studio → Speclib Studio Settings…** opens
      the same dialog on demand, even when nothing is missing (useful for
      re-installing/inspecting versions).
- [ ] On Windows specifically: after a fresh isolated-venv install (no
      prior scipy/matplotlib in QGIS's own Python), opening the window and
      plotting a spectrum (which imports `matplotlib`/`numpy` from the
      venv) does **not** raise a `DLL load failed` error: this is the
      scenario `_configure_windows_dll_paths` exists for.

## 1. Store lifecycle

- [ ] "Create new store…" creates a `.gpkg`; opening it in QGIS's Browser
      panel shows `libraries`, `samples`, `spectra`, `sensors`,
      `sensor_bands` as native (non-spatial) tables.
- [ ] Close and reopen QGIS, "Open existing store…" on that same file
      restores every library/sample/spectrum.
- [ ] The header shows the store's file name and library/sample/spectrum
      counts; "Change store…" cleanly returns to the empty-state page and
      turns Pick pixel off.

## 2. Quick start (soil & vegetation, per CLAUDE.md)

- [ ] Import ▸ "Example soil & vegetation spectra" (or the button shown
      while the store is empty) creates the quick-start
      library with 8 spectra (4 vegetation, 4 soil); plotting all 8
      together shows the expected shapes: a vegetation red-edge/NIR
      plateau, and soils rising smoothly from VIS to NIR.
- [ ] Clicking it again does not duplicate entries (message-bar note).

## 3. Import: every format in the plan

- [ ] Generic 2-column CSV (`wavelength,reflectance`) imports as one
      spectrum named after the file.
- [ ] Matrix CSV (`wavelength` + N named columns) imports N spectra.
- [ ] An ENVI spectral library (`.hdr` + `.sli`): e.g. export one from
      ENVI or build one from a real hyperspectral scene's ROI mean
      spectra: imports every named spectrum with correct wavelengths.
- [ ] An ASD ViewSpecPro/Indico text export imports correctly (metadata
      preamble parsed, sample code taken from "File name" when present).
- [ ] Selecting a raw `.asd` binary file shows the "export to text first"
      error rather than crashing or silently misreading it.
- [ ] A batch of 20+ mixed-format files (drag them onto the file list)
      imports with a progress bar and one summary whose "Show Details…"
      lists per-file notes (sorted wavelengths, percent conversion, ...).
- [ ] Cancel during a long import adds nothing.
- [ ] Re-importing the same files adds nothing; a changed file with the same
      sample codes adds its spectra as repeat measurements.

## 4. Real-use-case datasets (plan section 2 / CLAUDE.md)

Use whatever field/lab spectra or public reference libraries you have
access to (e.g. your own ASD exports, or public soil/vegetation reference
spectra such as USGS Spectral Library / ECOSTRESS Spectral Library entries
exported to CSV):

- [ ] **Agriculture / vegetation**: import a real crop canopy time series
      (e.g. several dates of the same field). Resample to Sentinel-2 MSI
      and confirm the red-edge bands (B5/B6/B7) shift sensibly with
      phenology.
- [ ] **Soil**: import real soil spectra across a moisture/organic-matter
      gradient; run continuum removal and confirm the 1400/1900/2200 nm
      absorption features become visible as dips to <1.0.

## 5. Spatial linkage

- [ ] Load a real point vector layer of field-plot locations with a
      sample-ID field. Run Map ▸ "Link samples to layer features…": the
      key field that matches most codes is pre-selected; confirm the
      preview's green/orange rows look right, and finish.
- [ ] The linked samples' longitude/latitude got populated from the
      feature; Map ▸ "Show sample locations on the map" places a correctly-styled
      point layer at those locations.
- [ ] Re-running the wizard with case-sensitivity toggled changes the
      match count as expected on a dataset with mixed-case codes.

## 6. Image-pixel interaction (plan section 3)

- [ ] Load a real hyperspectral cube (ENVI format with a `wavelength`
      field in its `.hdr`) or an EnMAP/PRISMA/EMIT product. Toggle "Pick
      pixel", click a pixel (the layer need not be selected): the plot overlays the pixel spectrum
      against the top-N ranked library matches, wavelengths read
      correctly from band metadata (no sensor-picker prompt).
- [ ] Load a Sentinel-2 L2A (12-band) or Landsat 8/9 SR (7-band) stack
      with **no** wavelength metadata: clicking a pixel uses the matching
      profile automatically (message-bar note) and never asks again for that
      layer; digital numbers (0-10000) are rescaled to reflectance.
- [ ] Set the project CRS to EPSG:3857 while the raster is in UTM: the
      clicked pixel's values match QGIS's Identify tool.
- [ ] Changing "Match by" or "Search all libraries" re-ranks the last pixel.
- [ ] Switching the display mode (Raw / Continuum-removed / Normalized)
      updates both the pixel curve and the library curves consistently.
- [ ] Clicking outside the raster's extent, or on a fully no-data pixel,
      shows a clear message rather than a traceback.

### 6b. Any image format (1.5)

The headless harness covers these. Re-check them by hand in the real GUI.

- [ ] RGBA PNG/GeoTIFF or a drone orthomosaic: 3 bands are read (alpha
      excluded) at RGB-camera wavelengths. The chips warn "8-bit image:
      relative values".
- [ ] Landsat C2 L2 `…_SR_B1…B7.TIF` loaded as 7 separate layers: one
      click on any of them shows a 7-band spectrum scaled × 0.0000275 − 0.2.
- [ ] Sentinel-2 SAFE `R10m/R20m` jp2 files loaded as layers: one
      12-band spectrum is read, using the 10 m file where a band exists
      twice.
- [ ] A 4/5/6/8-band stack without metadata (several sensors match):
      Raster settings opens with a prompt. Choose a sensor, Save, click
      again: no prompt. Save and reopen the project: still no prompt (the
      settings are stored in the layer).
- [ ] Raster settings: switch off the water-vapour bands, set a manual
      scaling preset, Save. The pixel is re-read immediately, and the
      inspector shows "switched off in Raster settings".
- [ ] A paletted land-cover raster or a single-band DEM: a clear message,
      no traceback.

### 6c. Pixel workflow (1.5)

- [ ] Window 3×3 / 5×5: the ±1σ envelope appears and the inspector reports
      the number of valid pixels. The choice is remembered across sessions.
- [ ] Pin two pixels: dashed curves appear, coloured circle markers appear
      on the map canvas, and "Clear pins (2)" removes both.
- [ ] Save to library…: the code, suggested type and location are
      pre-filled. The saved sample appears in the table, and "Show sample
      locations on the map" puts it at the clicked pixel.
- [ ] Double-click a ranked match: its library is selected and its row
      highlighted.
- [ ] Window width: drag the window narrow, medium and wide. The layout
      switches between stacked, two-column and three-column, and the
      toolbar becomes icon-only below ~760 px; at ~470 px there is no
      horizontal scroll bar.
- [ ] QGIS dark theme (Settings ▸ Options ▸ General ▸ UI theme = Night
      Mapping): the plot background, text, chips and table are all
      readable.

### 6d. Help assistant (1.6, question database 1.7)

- [ ] F1 in the main window and in each dialog opens the help window on the right topic; the Help button in each dialog does the same.
- [ ] Ask "How do I run continuum removal?": the answer shows Theory and How to do it, and the Process chain panel shows the flowchart; Save flowchart writes a PNG.
- [ ] Type keywords slowly ("smo", "band dep", "sentinel offs"): the question list re-ranks as you type and the best answer opens without pressing Enter.
- [ ] Click another question in the list: only that answer is shown (no transcript to scroll).
- [ ] Ask with a typo ("smoth spectra") and an off-topic question: the typo is understood; the off-topic question shows "No confident answer" and no matches.
- [ ] Flowchart text is sharp at 100 %, 125 % and 150 % Windows display scaling; in a narrow window the answer and flowchart stack and decision notes move inside their boxes.
- [ ] Save answer as PDF: the PDF contains the answer text and the flowchart.
- [ ] Resize, maximise and close the help window; it reopens at the same size.
- [ ] Optional: with the anthropic package and an API key, set Answers from to Claude online and ask a general question; the answer has a flowchart when it is about a process.

### 6e. Standalone window (1.8)

- [ ] The toolbar icon opens Speclib Studio in its own window with its
      own taskbar button; it cannot be docked into the QGIS main window.
- [ ] Minimise it, then click the toolbar icon: it comes back. Maximise
      and restore work; the window can be moved to a second monitor.
- [ ] Close and reopen it (and restart QGIS): it reopens at the same size
      and place. Unplug the monitor it was on (or change the resolution):
      it reopens on a visible screen.
- [ ] On a 1366×768 screen, or 1920×1080 at 150 % scaling, with a picked
      pixel: header, toolbar, pixel card, chips, plot and match list are
      all visible without scrolling. Make the window very small: scroll
      bars appear and every control stays reachable.
- [ ] Keep on top of QGIS: the window stays above the map while you click
      pixels; switching it off lets QGIS cover it again. Without it, a
      picked pixel still brings the window forward and the next map click
      works without first clicking the map.
- [ ] Click a map point with no raster: the message appears in the
      Speclib Studio window (in the QGIS message bar when the window is
      minimised).
- [ ] Help ▸ Reset window size and position fits it to the current screen.
- [ ] F1 / Help opens the help window above Speclib Studio, also with
      Keep on top switched on.
- [ ] Every dialog opens fully on screen at 125 % and 150 % scaling.
- [ ] Closing QGIS with the window open closes it too (no lingering
      process), and disabling the plugin closes it.

## 7. Processing (plan section 4)

- [ ] Resample selected spectra to each built-in sensor in turn
      (Sentinel-2, Landsat 8/9, EnMAP, PRISMA, EMIT); bands outside the
      source spectrum's range come back `NaN` and plot as gaps, not zeros.
- [ ] Continuum removal, normalization (all 4 methods), and Savitzky-Golay
      smoothing each save as a *new* spectrum under the same sample
      (originals stay untouched) and refresh the table/counts correctly.
- [ ] Tools ▸ Sensor profiles: built-ins are read-only; add/edit/remove bands, import/export a
      CSV round-trip, save as a custom sensor, and confirm it then shows
      up (and is usable for resampling) after reopening the store.

## 8. ML export (plan section 4)

- [ ] Export a library to CSV with the native grid; open it and confirm
      one row per spectrum, one `b_<nm>` column per wavelength.
- [ ] Export with "Simulate Sentinel-2 MSI L2A (12 bands)"; confirm 12
      `b_*` columns regardless of the source spectra's native sampling.
- [ ] Export with class-balanced sampling on a library with an uneven
      soil/vegetation split; confirm equal counts per class in the output.
- [ ] Export to Parquet (`pip install pyarrow` first) and confirm it loads
      back with `pandas.read_parquet`.

## 9. External libraries (ecosis.org / JHU-ASTER-ECOSTRESS / USGS SP07)

- [ ] Import ▸ "External libraries…" opens a non-modal dialog; the main window and map
      canvas stay usable while it's open.
- [ ] **ecosis.org tab**: search a real term (e.g. "quercus"); results
      populate with a total count and taxon/location text; Next/Previous
      page work; ticking a few (or "Select all") and importing adds them to the
      chosen library with sensible sample codes and, where present,
      lon/lat populated.
- [ ] **JHU/ASTER/ECOSTRESS tab**: after requesting and extracting the
      official archive from <https://speclib.jpl.nasa.gov/download>, point
      the folder picker at it, check one or two categories (e.g. Soil,
      Vegetation), "Index & Import"; confirm only those categories landed
      in the target library and `sample_type` was mapped sensibly.
- [ ] **USGS SP07 tab**: after downloading `ASCIIdata_splib07b` from
      <https://www.sciencebase.gov/catalog/item/5807a2a2e4b0841e59e3a18d>,
      point the folder picker at it, filter to a chapter (e.g.
      "SoilsAndMixtures"), "Index & Import"; spot-check a few imported
      spectra's wavelength range (~350-2500 nm) and values against the
      same sample viewed in another tool (e.g. ENVI, or the USGS's own
      viewer) to confirm the wavelength-pairing heuristic picked the right
      spectrometer file.
- [ ] Without the optional `spectral` package installed, both local-
      archive tabs show the "pip install spectral" message instead of
      crashing.

## 10. Cross-library resampling

- [ ] With two libraries open (e.g. quick-start + an imported ecosis.org
      set), Tools ▸ "Resample a library…" lets you pick a source library, a target
      library, and a specific reference spectrum in it; the grid preview
      label updates correctly when the target selection changes.
- [ ] Resampling into a *new* library preserves sample metadata
      (type/location/notes) and leaves the source library's spectra
      untouched; the new library's spectra all share the target's exact
      wavelength grid.
- [ ] Resampling "into the same library" adds new spectra under the
      existing samples without disturbing the originals.

## 11. Cross-version sanity

- [ ] Everything above on QGIS 3.28 (PyQt5) and QGIS 4.x (PyQt6): no
      enum-related crashes (`Qt.AlignmentFlag.AlignCenter` vs. flattened
      `Qt.AlignCenter`, `QAction` import location, etc.).
- [ ] The window closes/reopens without leaking the map tool (pixel
      picking un-toggles itself if you switch to QGIS's own pan/zoom tool).
