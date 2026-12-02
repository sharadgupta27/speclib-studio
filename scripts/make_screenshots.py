"""README screenshots of the real plugin in QGIS 4, on real data, at 2x
resolution with the real UI font, plus end-to-end checks of the standalone
window. Data: EnMAP L2A Potsdam (DLR, 224 bands) with land-cover points,
Sentinel-2 L2A Central Valley (per-band COGs and a 12-band stack), OSSL
VisNIR soil spectra (KSSL + ICRAF-ISRIC).

usage: python-qgis.bat make_screenshots.py <plugin_root> <real_dir> <out_dir> <tmp_dir>

It starts and ends by clearing the ``spectral_manager/*`` keys of the
settings profile that standalone PyQGIS scripts use (not your normal QGIS
profile), so no local path (the "last used store") appears in a picture.
Exit status is non-zero if any behaviour check fails.
"""
import os
import sys
import time

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_QPA_FONTDIR"] = r"C:\Windows\Fonts"
os.environ["QT_SCALE_FACTOR"] = "2"  # device pixel ratio 2: crisp text, icons and plots
PLUGIN_ROOT, REAL, OUT, TMP = sys.argv[1:5]
sys.path.insert(0, PLUGIN_ROOT)

from qgis.core import QgsApplication, QgsPointXY, QgsProject, QgsRasterLayer, QgsVectorLayer

app = QgsApplication([], True)
app.initQgis()
from qgis.gui import QgsMapCanvas, QgsMessageBar
from qgis.PyQt.QtCore import QPointF, QRectF, Qt
from qgis.PyQt.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPalette, QPen
from qgis.PyQt.QtWidgets import QMainWindow, QMessageBox

app.setFont(QFont("Segoe UI", 9))
QMessageBox.exec = lambda self: 0
# Start from clean plugin settings: no "last used store" path (it would show
# a local path in the welcome screenshot) and no remembered window geometry.
from qgis.core import QgsSettings

_settings = QgsSettings()
for _key in [k for k in _settings.allKeys() if k.startswith("spectral_manager/")]:
    _settings.remove(_key)
os.makedirs(OUT, exist_ok=True)
CHECKS = []


def check(name, ok):
    CHECKS.append((name, bool(ok)))
    print(("PASS " if ok else "FAIL ") + name)


class Iface:
    def __init__(self):
        self.win = QMainWindow()
        self.canvas = QgsMapCanvas(self.win)
        self.bar = QgsMessageBar()
        self.active = None

    def mapCanvas(self):
        return self.canvas

    def messageBar(self):
        return self.bar

    def activeLayer(self):
        return self.active

    def mainWindow(self):
        return self.win


from spectral_library_manager.core.help_kb import TOPICS_BY_ID
from spectral_library_manager.core.importers import ImportDefaults, import_file
from spectral_library_manager.gis import pixel_extraction as px
from spectral_library_manager.main_window import SpectralManagerWindow
from spectral_library_manager.widgets.flowchart import render_flowchart


def pump(n=12):
    for _ in range(n):
        app.processEvents()


def framed(image: QImage) -> QImage:
    """Rounded corners, a hairline border and a soft shadow around a window
    capture (no fake title bar)."""

    dpr = image.devicePixelRatio()
    w, h = image.width() / dpr, image.height() / dpr
    m = 18.0
    out = QImage(int((w + 2 * m) * dpr), int((h + 2 * m) * dpr), QImage.Format.Format_ARGB32_Premultiplied)
    out.setDevicePixelRatio(dpr)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    for i in range(14, 0, -1):  # soft shadow, slightly offset downwards
        p.setBrush(QColor(15, 23, 42, int(5 + (14 - i) * 1.1)))
        p.drawRoundedRect(QRectF(m - i * 0.6, m - i * 0.4 + 3, w + i * 1.2, h + i * 1.2), 10 + i * 0.5, 10 + i * 0.5)
    path = QPainterPath()
    path.addRoundedRect(QRectF(m, m, w, h), 8, 8)
    p.setClipPath(path)
    p.drawImage(QPointF(m, m), image)
    p.setClipping(False)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(0, 0, 0, 60), 1))
    p.drawPath(path)
    p.end()
    return out


def save(widget, name, w, h):
    widget.resize(w, h)
    widget.show()
    pump()
    if hasattr(widget, "plot_panel"):
        widget.plot_panel.canvas.draw()
        pump()
    image = widget.grab().toImage()
    framed(image).save(os.path.join(OUT, name), "PNG")
    print(f"saved {name}: {image.width()}x{image.height()} px (dpr {image.devicePixelRatio():g})")


def wait(win):
    t0 = time.time()
    while win._rank_task is not None and time.time() - t0 < 90:
        app.processEvents()
        time.sleep(0.02)
    pump()


def build(store_name):
    iface = Iface()
    win = SpectralManagerWindow(iface)
    path = os.path.join(TMP, store_name)
    if os.path.exists(path):
        os.remove(path)
    win._open_store(path)
    soil = win._create_library("OSSL soils (KSSL + ICRAF-ISRIC)")
    res = import_file(os.path.join(REAL, "ossl_soil_vnir.csv"), ImportDefaults(sample_type="soil", instrument="OSSL VisNIR"))
    win._persist(list(zip(res.samples, res.spectra)), soil.id)
    win._on_quick_start_requested()
    return iface, win, soil


# ---------------------------------------------------------------- 1. welcome
welcome = SpectralManagerWindow(Iface())
check("standalone top-level window (no parent, not a dock)", welcome.parent() is None and welcome.isWindow())
check("minimise and maximise buttons", bool(welcome.windowFlags() & Qt.WindowType.WindowMinimizeButtonHint)
      and bool(welcome.windowFlags() & Qt.WindowType.WindowMaximizeButtonHint))
check("QGIS message bar embedded in the window", isinstance(welcome.message_bar, QgsMessageBar))
save(welcome, "01_welcome.png", 760, 640)

# ---------------------------------------------- 2. EnMAP pixel, wide window
iface, win, soil = build("shots_store.gpkg")
enmap = QgsRasterLayer(os.path.join(REAL, "enmap", "enmap_potsdam.tif"), "EnMAP L2A Potsdam", "gdal")
QgsProject.instance().addMapLayer(enmap)
iface.canvas.setDestinationCrs(enmap.crs())
iface.canvas.setLayers([enmap])
iface.active = enmap
pts = QgsVectorLayer(os.path.join(REAL, "enmap", "landcover_potsdam_point.gpkg"), "lc", "ogr")
by = {}
for f in pts.getFeatures():
    by.setdefault(f["level_2"], []).append(f.geometry().asPoint())
win.show()
pump()
win.plot_panel.all_libraries_check.setChecked(True)
win.plot_panel.set_window_size(3)
win._on_pixel_picked(QgsPointXY(by["tree"][3]))
wait(win)
check("tree pixel read and ranked", win._last_reading is not None and len(win.plot_panel._matches) > 0)
win._on_pin_requested()
win._on_pixel_picked(QgsPointXY(by["low vegetation"][2]))
wait(win)
top = win.plot_panel._matches[0].sample.sample_type if win.plot_panel._matches else None
check(f"low-vegetation pixel's best match is vegetation (got {top})", top == "vegetation")
save(win, "02_enmap_pixel_wide.png", 1180, 760)
check("1180x760 pixel view shows everything without window scrolling",
      win.scroll_area.verticalScrollBar().maximum() == 0 and win.scroll_area.horizontalScrollBar().maximum() == 0)
check(f"plot keeps at least its 150 px minimum at 1180x760 (got {win.plot_panel.canvas.height()} px)",
      win.plot_panel.canvas.height() >= 150)

# in-window notification: a click with no raster under it
win._on_pixel_picked(QgsPointXY(0, 0))
pump()
own = [item.text() for item in win.message_bar.items()]
check("notification shown inside the window", any("no visible raster" in t for t in own))
check("QGIS main window bar not used while visible", not iface.bar.items())
win.message_bar.clearWidgets()

# --------------------------- 3. Sentinel-2 bare field vs OSSL soils (per-band files)
prod = os.path.join(REAL, "S2A_10SGF_20240729_0_L2A")
layers = []
for name in sorted(os.listdir(prod)):
    if name.endswith(".tif"):
        lyr = QgsRasterLayer(os.path.join(prod, name), name, "gdal")
        QgsProject.instance().addMapLayer(lyr)
        layers.append(lyr)
b04 = next(lyr for lyr in layers if lyr.name() == "B04.tif")
from osgeo import gdal
import numpy as np

gdal.UseExceptions()
ds = gdal.Open(os.path.join(REAL, "s2", "s2_stack_12band.tif"))
arr = ds.ReadAsArray().astype(float)
ndvi = (arr[7] - arr[3]) / np.maximum(arr[7] + arr[3], 1)
mask = (ndvi < 0.15) & (arr[10] > np.percentile(arr[10], 60))
rc = np.argwhere(mask)
r, c = rc[len(rc) // 2]
gt = ds.GetGeoTransform()
iface.canvas.setDestinationCrs(b04.crs())
iface.canvas.setLayers(layers)
iface.active = b04
win.plot_panel.window_combo.setCurrentIndex(1)
win._clear_pins()
win._on_pixel_picked(QgsPointXY(gt[0] + (c + 0.5) * gt[1], gt[3] + (r + 0.5) * gt[5]))
wait(win)
top = win.plot_panel._matches[0].sample.sample_type if win.plot_panel._matches else None
check(f"bare-field Sentinel-2 pixel's best match is soil (got {top})", top == "soil")
save(win, "03_sentinel2_soil_match.png", 1180, 760)

# ------------------------------------------ 4. narrow window beside the map
win.resize(470, 860)
pump()
content = win.scroll_area.widget()
check("narrow window uses the stacked layout", win.layout_mode() == "narrow")
check(f"narrow content fits 470 px without horizontal scrolling (min {content.minimumSizeHint().width()})",
      content.minimumSizeHint().width() <= 470)
save(win, "04_narrow_window.png", 470, 860)

# -------------------------------- small laptop screen: everything reachable
win.resize(1280 - 16, 680 - 40)  # 1920x1080 at 150 %, minus frame and title bar
pump()
check(f"wide layout fits a 1280x680 screen without scrolling (content min {content.minimumSizeHint().height()} px)",
      content.minimumSizeHint().height() <= 680 - 40)
win.resize(900, 420)  # much smaller than any layout
pump()
check("tiny window scrolls instead of clipping", win.scroll_area.verticalScrollBar().maximum() > 0
      and content.height() >= content.minimumSizeHint().height())

# ------------------------------------------------- keep on top / minimise
win.resize(1180, 760)
win.on_top_action.setChecked(True)
pump()
check("keep on top sets the stays-on-top flag and keeps the window shown",
      bool(win.windowFlags() & Qt.WindowType.WindowStaysOnTopHint) and win.isVisible())
win.on_top_action.setChecked(False)
win.showMinimized()
pump()
win.bring_to_front()
pump()
check("toolbar icon restores a minimised window", win.isVisible() and not win.isMinimized())

# ---------------------------- 5. library spectra, continuum-removed display
win._close_pixel_view()
win.library_panel.select_library(soil.id)
pump()
win.spectra_table.table.selectRow(0)
sel = win.spectra_table.table.selectionModel()
for row in (1, 2, 3, 4):
    sel.select(win.spectra_table.table.model().index(row, 0), sel.SelectionFlag.Select | sel.SelectionFlag.Rows)
win.plot_panel.mode_combo.setCurrentIndex(1)
save(win, "05_library_continuum_removed.png", 1180, 720)
win.plot_panel.mode_combo.setCurrentIndex(0)

# -------------------------------------------- 6. raster settings (no metadata)
from spectral_library_manager.core.sensors import BUILTIN_SENSORS
from spectral_library_manager.widgets.raster_settings_dialog import RasterSettingsDialog

stack = QgsRasterLayer(os.path.join(REAL, "s2", "s2_stack_12band.tif"), "S2 stack (no metadata)", "gdal")
dlg = RasterSettingsDialog(
    stack.name(), px.inspect_layer(stack), px.RasterSettings(), list(BUILTIN_SENSORS.values()), parent=win,
    prompt="“S2 stack (no metadata)” has 12 spectral bands but no wavelength metadata: choose its sensor or enter the band wavelengths.",
)
dlg.show()
pump()
area, frame = dlg.screen().availableGeometry(), dlg.frameGeometry()
# the 2x offscreen screen is only 400x400 logical px, smaller than this
# dialog's minimum: it must still open with its title bar on screen
check("dialog larger than the screen keeps its title bar on screen",
      frame.top() >= area.top() and frame.left() >= area.left() and dlg.height() >= dlg.minimumHeight())
save(dlg, "06_raster_settings.png", 640, 660)
dlg.close()

# ---------------------------------------------- 7-9. help assistant + flowchart
from spectral_library_manager.widgets.help_assistant import show_help

hw = show_help(win)
check("help window is owned by the Speclib Studio window", hw.parentWidget() is win)
hw.resize(1180, 740)
pump()
hw.ask("How do I run continuum removal?")
pump()
hw._fit_answer_orientation()
pump()
framed(hw.grab().toImage()).save(os.path.join(OUT, "07_help_assistant.png"), "PNG")
hw.question_edit.setText("soil or vegetation")
hw._live_search()
pump()
framed(hw.grab().toImage()).save(os.path.join(OUT, "08_help_flowchart.png"), "PNG")
hw.question_edit.setText("keep the window on top of the map")
hw._live_search()
pump()
check("help answers window questions with the interface topic",
      "Keep on top" in hw.browser.toPlainText() or "on top" in hw.browser.toPlainText())
hw.close()
render_flowchart(TOPICS_BY_ID["pick_pixel"].flow, width=640, scale=3.0).save(os.path.join(OUT, "09_flowchart_pick_pixel.png"))

# ------------------------------------------------------------- 10. dark theme
pal = QPalette()
for role, col in ((QPalette.ColorRole.Window, "#2b2f36"), (QPalette.ColorRole.Base, "#1f2329"),
                  (QPalette.ColorRole.AlternateBase, "#262b31"), (QPalette.ColorRole.Text, "#e6e9ee"),
                  (QPalette.ColorRole.WindowText, "#e6e9ee"), (QPalette.ColorRole.Button, "#353b43"),
                  (QPalette.ColorRole.ButtonText, "#e6e9ee"), (QPalette.ColorRole.Mid, "#5c6470"),
                  (QPalette.ColorRole.Midlight, "#454c56"), (QPalette.ColorRole.Light, "#4a515b"),
                  (QPalette.ColorRole.Dark, "#15181c")):
    pal.setColor(role, QColor(col))
app.setPalette(pal)
iface2, dark, _soil2 = build("shots_dark.gpkg")
iface2.canvas.setDestinationCrs(enmap.crs())
iface2.canvas.setLayers([enmap])
iface2.active = enmap
dark.show()
pump()
dark.plot_panel.all_libraries_check.setChecked(True)
dark._on_pixel_picked(QgsPointXY(by["soil"][4]))
wait(dark)
save(dark, "10_dark_theme.png", 1180, 760)

for wdg in (win, dark, welcome):
    wdg.shutdown()
    wdg.close()
for _key in [k for k in _settings.allKeys() if k.startswith("spectral_manager/")]:
    _settings.remove(_key)
failed = [n for n, ok in CHECKS if not ok]
print(f"\n{len(CHECKS) - len(failed)}/{len(CHECKS)} checks passed")
for n in failed:
    print("FAILED:", n)
sys.exit(1 if failed else 0)
