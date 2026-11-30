"""Settings dialog: shows every required/optional package's install status
and, on request, downloads a standalone Python + builds an isolated venv
for whatever's missing (see ``python_manager.py``/``venv_manager.py``)."""

from __future__ import annotations

from qgis.PyQt.QtCore import Qt, QThread, pyqtSignal
from qgis.PyQt.QtGui import QColor, QFont
from qgis.PyQt.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from .. import venv_manager
from . import theme

_STATUS_COLORS = {"ok": QColor(46, 125, 50), "outdated": QColor(239, 108, 0), "missing": QColor(211, 47, 47)}
_STATUS_TEXT = {"ok": "OK", "outdated": "Outdated", "missing": "Missing"}


class _InstallWorker(QThread):
    progress = pyqtSignal(int, str)
    finished_ = pyqtSignal(bool, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        try:
            success, message = venv_manager.create_venv_and_install(
                progress_callback=lambda percent, msg: self.progress.emit(percent, msg),
                cancel_check=lambda: self._cancelled,
            )
        except Exception as exc:  # noqa: BLE001 - surfaced to the dialog
            success, message = False, str(exc)
        self.finished_.emit(success, message)


class SpectralManagerSettingsDialog(QDialog):
    dependenciesInstalled = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Spectral Manager Settings")
        theme.apply_stylesheet(self)
        from .help_assistant import install_context_help

        install_context_help(self, "dependencies")
        self.resize(560, 480)
        self._worker: _InstallWorker | None = None
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        header = QLabel("Spectral Manager Settings")
        font = QFont()
        font.setPointSize(13)
        font.setBold(True)
        header.setFont(font)
        header.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(header)

        info = QLabel(
            "This plugin needs a few Python packages not always bundled with "
            "QGIS. Click 'Install Dependencies' to install them in an isolated "
            "virtual environment (~/.qgis_spectral_manager/): QGIS's own Python "
            "is left untouched. A standalone Python interpreter is downloaded "
            "on first install."
        )
        info.setWordWrap(True)
        info.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(info)

        layout.addWidget(QLabel("<b>Package Status</b>"))
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Package", "Required", "Installed", "Status"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in (1, 2, 3):
            self.table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.table.verticalHeader().setVisible(False)
        layout.addWidget(self.table, stretch=1)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.status_label)

        self.install_button = QPushButton(theme.icon("import-white"), "Install Dependencies")
        self.install_button.setObjectName("PrimaryButton")
        self.install_button.clicked.connect(self._on_install_clicked)
        layout.addWidget(self.install_button)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setVisible(False)
        layout.addWidget(self.progress_bar)

        self.progress_label = QLabel("")
        self.progress_label.setWordWrap(True)
        self.progress_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.progress_label.setVisible(False)
        layout.addWidget(self.progress_label)

        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setVisible(False)
        self.cancel_button.clicked.connect(self._on_cancel_clicked)
        layout.addWidget(self.cancel_button)

        button_row = QHBoxLayout()
        self.refresh_button = QPushButton(theme.icon("refresh"), "Refresh Status")
        self.refresh_button.clicked.connect(self.refresh)
        button_row.addWidget(self.refresh_button)
        self.close_button = QPushButton("Close")
        self.close_button.clicked.connect(self.close)
        button_row.addWidget(self.close_button)
        layout.addLayout(button_row)

    # -- status table -----------------------------------------------------
    def refresh(self) -> None:
        """Re-checks package status and updates the table/labels. Safe to
        call any time, including right before showing an already-built dialog."""

        self._check_packages()

    def _check_packages(self) -> None:
        results = venv_manager.check_packages()
        self.table.setRowCount(len(results))
        for row, r in enumerate(results):
            name = r.requirement.pip_name + (" (optional)" if r.requirement.optional else "")
            self.table.setItem(row, 0, QTableWidgetItem(name))

            required_item = QTableWidgetItem(f">={r.requirement.min_version}")
            required_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(row, 1, required_item)

            installed_item = QTableWidgetItem(r.installed or "Not installed")
            installed_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(row, 2, installed_item)

            status_item = QTableWidgetItem(_STATUS_TEXT[r.status])
            status_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            status_item.setForeground(_STATUS_COLORS[r.status])
            bold_font = status_item.font()
            bold_font.setBold(True)
            status_item.setFont(bold_font)
            self.table.setItem(row, 3, status_item)

        missing_required = [r for r in results if r.needs_install and not r.requirement.optional]
        missing_optional = [r for r in results if r.needs_install and r.requirement.optional]
        total_missing = len(missing_required) + len(missing_optional)

        if total_missing == 0:
            self.status_label.setText("All packages are installed and up to date.")
            self.status_label.setStyleSheet("color: #2e7d32; font-weight: bold;")
            self.install_button.setText("Re-install Dependencies")
        else:
            detail = f"{len(missing_required)} required, {len(missing_optional)} optional" if missing_optional else f"{len(missing_required)} required"
            self.status_label.setText(f"{total_missing} package(s) need to be installed ({detail}).")
            self.status_label.setStyleSheet("color: #d32f2f; font-weight: bold;")
            self.install_button.setText(f"Install Dependencies ({total_missing} missing)")
        self.install_button.setEnabled(True)

    # -- install ------------------------------------------------------------
    def _on_install_clicked(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        reply = QMessageBox.question(
            self,
            "Install Dependencies",
            "This downloads a standalone Python interpreter (first time only) and "
            "installs the required packages into an isolated environment. This can "
            "take a few minutes.\n\nContinue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        self.install_button.setEnabled(False)
        self.refresh_button.setEnabled(False)
        self.status_label.setText("Installing dependencies...")
        self.status_label.setStyleSheet("font-weight: bold;")
        self.progress_bar.setVisible(True)
        self.progress_bar.setValue(0)
        self.progress_label.setVisible(True)
        self.progress_label.setText("Starting installation...")
        self.cancel_button.setVisible(True)
        self.cancel_button.setEnabled(True)

        self._worker = _InstallWorker(self)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_.connect(self._on_finished)
        self._worker.start()

    def _on_cancel_clicked(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel()
            self.cancel_button.setEnabled(False)
            self.progress_label.setText("Cancelling...")

    def _on_progress(self, percent: int, message: str) -> None:
        self.progress_bar.setValue(percent)
        self.progress_label.setText(message)

    def _on_finished(self, success: bool, message: str) -> None:
        self.progress_bar.setVisible(False)
        self.cancel_button.setVisible(False)
        self.refresh_button.setEnabled(True)
        self.progress_label.setVisible(True)
        self.progress_label.setText(message)
        self.progress_label.setStyleSheet(f"color: {'#2e7d32' if success else '#d32f2f'};")

        self._check_packages()
        if success:
            QMessageBox.information(
                self,
                "Installation complete",
                "Dependencies installed successfully.\n\n"
                "Restart QGIS before opening the dock. numpy/scipy/pandas/matplotlib "
                "cannot have two different installations coexist in one QGIS session: if "
                "another plugin (or QGIS itself) already loaded one of these before this "
                "install finished, only a fresh QGIS process lets this plugin's own copies "
                "load cleanly.",
            )
            self.dependenciesInstalled.emit()
        else:
            self.install_button.setEnabled(True)
            QMessageBox.warning(self, "Installation issue", f"There was a problem installing dependencies:\n\n{message}")

    def closeEvent(self, event) -> None:
        if self._worker is not None and self._worker.isRunning():
            reply = QMessageBox.question(
                self, "Installation in progress",
                "An installation is still running. Cancel it and close?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self._worker.cancel()
            self._worker.wait(5000)
        super().closeEvent(event)
