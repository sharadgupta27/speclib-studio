"""QGIS plugin entry point: toolbar/menu registration and dock lifecycle."""

from __future__ import annotations

import os

from qgis.PyQt.QtCore import Qt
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
        self.dock_widget = None
        self.settings_dialog = None

    def initGui(self) -> None:
        icon_path = os.path.join(PLUGIN_DIR, "resources", "icon.svg")
        self.action = QAction(QIcon(icon_path), "Spectral Manager", self.iface.mainWindow())
        self.action.setCheckable(True)
        self.action.triggered.connect(self._toggle_dock)
        self.iface.addToolBarIcon(self.action)
        self.iface.addPluginToMenu("Spectral Manager", self.action)

        self.settings_action = QAction("Spectral Manager Settings…", self.iface.mainWindow())
        self.settings_action.triggered.connect(self._open_settings)
        self.iface.addPluginToMenu("Spectral Manager", self.settings_action)

        help_icon = QIcon(os.path.join(PLUGIN_DIR, "resources", "icons", "sparkle.svg"))
        self.help_action = QAction(help_icon, "Spectral Manager Help Assistant…", self.iface.mainWindow())
        self.help_action.setToolTip("Ask questions in plain language; answers include theory and process flowcharts")
        self.help_action.triggered.connect(self._open_help)
        self.iface.addPluginToMenu("Spectral Manager", self.help_action)

        # If a previous session already built the isolated venv, make its
        # packages importable now, before anything tries to import scipy/etc.
        venv_manager.ensure_venv_packages_available()

    def _open_help(self) -> None:
        from .widgets.help_assistant import show_help

        show_help(self.iface.mainWindow())

    def _open_settings(self) -> None:
        from .widgets.settings_dialog import SpectralManagerSettingsDialog

        if self.settings_dialog is None:
            self.settings_dialog = SpectralManagerSettingsDialog(self.iface.mainWindow())
        else:
            self.settings_dialog.refresh()
        self.settings_dialog.show()
        self.settings_dialog.raise_()
        self.settings_dialog.activateWindow()

    def _toggle_dock(self, checked: bool) -> None:
        missing = venv_manager.missing_required_packages()
        if missing:
            self.action.setChecked(False)
            self._open_settings()
            return

        if self.dock_widget is None:
            # Prepends our venv to sys.path if it exists (harmless/
            # idempotent): but never touches sys.modules: numpy/scipy/
            # pandas/matplotlib cannot have two different installations
            # coexist in one process (see venv_manager.resident_conflicts's
            # docstring), so if any of them is already loaded by another
            # plugin or QGIS itself, this can't retroactively fix that.
            venv_manager.ensure_venv_packages_available()
            try:
                from .dockwidget import SpectralManagerDockWidget
            except Exception as exc:
                # Once something else in this QGIS session has already
                # loaded a conflicting numpy/scipy/pandas/matplotlib, there
                # is no in-process fix: only a fresh QGIS process resets
                # the C-level state these packages rely on. Never let this
                # surface as a raw traceback.
                self.action.setChecked(False)
                self.iface.messageBar().pushCritical(
                    "Spectral Manager",
                    f"Could not load required packages ({exc}). Currently loaded: "
                    f"{venv_manager.describe_loaded_scientific_modules()}. Another plugin (or "
                    "QGIS's own bundled Python) already loaded a conflicting copy of one of "
                    "these in this session: restart QGIS, then open Spectral Manager before "
                    "loading a project or other plugins that use these packages.",
                )
                return

            self.dock_widget = SpectralManagerDockWidget(self.iface, self.iface.mainWindow())
            self.dock_widget.visibilityChanged.connect(self.action.setChecked)
            self.iface.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock_widget)

        self.dock_widget.setVisible(checked)

    def unload(self) -> None:
        if self.dock_widget is not None:
            self.dock_widget.shutdown()
            self.iface.removeDockWidget(self.dock_widget)
            self.dock_widget.deleteLater()
            self.dock_widget = None
        if self.settings_dialog is not None:
            self.settings_dialog.close()
            self.settings_dialog.deleteLater()
            self.settings_dialog = None
        if self.action is not None:
            self.iface.removePluginMenu("Spectral Manager", self.action)
            self.iface.removeToolBarIcon(self.action)
        if self.settings_action is not None:
            self.iface.removePluginMenu("Spectral Manager", self.settings_action)
        if getattr(self, "help_action", None) is not None:
            self.iface.removePluginMenu("Spectral Manager", self.help_action)
            self.help_action = None
        from .widgets.help_assistant import close_help

        close_help()
