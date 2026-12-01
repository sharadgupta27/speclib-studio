"""QGIS plugin entry point: toolbar/menu registration and the lifecycle of
the standalone Speclib Studio window."""

from __future__ import annotations

import os

from qgis.PyQt.QtCore import QCoreApplication
from qgis.PyQt.QtGui import QIcon

try:
    # Qt6/PyQt6 (QGIS 4): QAction moved from QtWidgets to QtGui.
    from qgis.PyQt.QtGui import QAction
except ImportError:
    # Qt5/PyQt5 (QGIS 3.28-3.4x): QAction lives in QtWidgets.
    from qgis.PyQt.QtWidgets import QAction

from . import venv_manager

PLUGIN_DIR = os.path.dirname(__file__)


class SpectralManagerPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.action: QAction | None = None
        self.settings_action: QAction | None = None
        self.help_action: QAction | None = None
        self.window = None
        self.settings_dialog = None
        self._quit_connected = False

    def initGui(self) -> None:
        icon_path = os.path.join(PLUGIN_DIR, "resources", "icon.svg")
        self.action = QAction(QIcon(icon_path), "Speclib Studio", self.iface.mainWindow())
        self.action.setToolTip("Open the Speclib Studio window (or bring it to the front)")
        self.action.triggered.connect(self._open_window)
        self.iface.addToolBarIcon(self.action)
        self.iface.addPluginToMenu("Speclib Studio", self.action)

        self.settings_action = QAction("Speclib Studio Settings…", self.iface.mainWindow())
        self.settings_action.triggered.connect(self._open_settings)
        self.iface.addPluginToMenu("Speclib Studio", self.settings_action)

        help_icon = QIcon(os.path.join(PLUGIN_DIR, "resources", "icons", "sparkle.svg"))
        self.help_action = QAction(help_icon, "Speclib Studio Help Assistant…", self.iface.mainWindow())
        self.help_action.setToolTip("Ask questions in plain language; answers include theory and process flowcharts")
        self.help_action.triggered.connect(self._open_help)
        self.iface.addPluginToMenu("Speclib Studio", self.help_action)

        # If a previous session already built the isolated venv, make its
        # packages importable now, before anything tries to import scipy/etc.
        venv_manager.ensure_venv_packages_available()

    def _open_help(self) -> None:
        from .widgets.help_assistant import show_help

        owner = self.window if self.window is not None and self.window.isVisible() else self.iface.mainWindow()
        show_help(owner)

    def _open_settings(self) -> None:
        from .widgets.settings_dialog import SpectralManagerSettingsDialog

        if self.settings_dialog is None:
            self.settings_dialog = SpectralManagerSettingsDialog(self.iface.mainWindow())
        else:
            self.settings_dialog.refresh()
        self.settings_dialog.show()
        self.settings_dialog.raise_()
        self.settings_dialog.activateWindow()

    def _open_window(self, _checked: bool = False) -> None:
        """Opens the Speclib Studio window, or brings it back to the front
        (restoring it if minimised) when it is already open."""

        missing = venv_manager.missing_required_packages()
        if missing:
            self._open_settings()
            return

        if self.window is None:
            # Prepends our venv to sys.path if it exists (harmless/
            # idempotent): but never touches sys.modules: numpy/scipy/
            # pandas/matplotlib cannot have two different installations
            # coexist in one process (see venv_manager.resident_conflicts's
            # docstring), so if any of them is already loaded by another
            # plugin or QGIS itself, this can't retroactively fix that.
            venv_manager.ensure_venv_packages_available()
            try:
                from .main_window import SpectralManagerWindow
            except Exception as exc:
                # Once something else in this QGIS session has already
                # loaded a conflicting numpy/scipy/pandas/matplotlib, there
                # is no in-process fix: only a fresh QGIS process resets
                # the C-level state these packages rely on. Never let this
                # surface as a raw traceback.
                self.iface.messageBar().pushCritical(
                    "Speclib Studio",
                    f"Could not load required packages ({exc}). Currently loaded: "
                    f"{venv_manager.describe_loaded_scientific_modules()}. Another plugin (or "
                    "QGIS's own bundled Python) already loaded a conflicting copy of one of "
                    "these in this session: restart QGIS, then open Speclib Studio before "
                    "loading a project or other plugins that use these packages.",
                )
                return

            # No parent on purpose: a standalone window with its own taskbar
            # button that minimises normally (see SpectralManagerWindow).
            self.window = SpectralManagerWindow(self.iface)
            if not self._quit_connected:
                # The window is not a child of the QGIS main window, so close
                # it (and save its geometry) explicitly when QGIS quits.
                QCoreApplication.instance().aboutToQuit.connect(self._close_window)
                self._quit_connected = True

        self.window.bring_to_front()

    def _close_window(self) -> None:
        if self.window is not None:
            self.window.shutdown()
            self.window.close()
            self.window.deleteLater()
            self.window = None

    def unload(self) -> None:
        if self._quit_connected:
            try:
                QCoreApplication.instance().aboutToQuit.disconnect(self._close_window)
            except (TypeError, RuntimeError):
                pass
            self._quit_connected = False
        self._close_window()
        if self.settings_dialog is not None:
            self.settings_dialog.close()
            self.settings_dialog.deleteLater()
            self.settings_dialog = None
        if self.action is not None:
            self.iface.removePluginMenu("Speclib Studio", self.action)
            self.iface.removeToolBarIcon(self.action)
        if self.settings_action is not None:
            self.iface.removePluginMenu("Speclib Studio", self.settings_action)
        if getattr(self, "help_action", None) is not None:
            self.iface.removePluginMenu("Speclib Studio", self.help_action)
            self.help_action = None
        from .widgets.help_assistant import close_help

        close_help()
