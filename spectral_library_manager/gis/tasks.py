"""Background ``QgsTask`` wrappers so importing large spectral libraries or
ranking a large library against a pixel spectrum never blocks the QGIS UI
thread.
"""

from __future__ import annotations

from typing import Callable

from qgis.core import Qgis, QgsMessageLog, QgsTask

from ..core import ecosis_client
from ..core.importers import ImportDefaults, ImportResult, import_file
from ..core.models import Sample, SensorProfile, Spectrum
from ..core.similarity import RankedMatch, rank_library

LOG_TAG = "Spectral Manager"


class ImportFilesTask(QgsTask):
    """Imports one or more files, one after another, tolerating individual
    file failures (a single malformed ENVI header shouldn't lose every
    other file in the batch)."""

    def __init__(self, paths: list[str], defaults: ImportDefaults):
        super().__init__(f"Importing {len(paths)} spectral file(s)", QgsTask.Flag.CanCancel)
        self._paths = paths
        self._defaults = defaults
        self.results: dict[str, ImportResult] = {}
        self.errors: dict[str, str] = {}

    def run(self) -> bool:
        n = max(len(self._paths), 1)
        for i, path in enumerate(self._paths):
            if self.isCanceled():
                return False
            try:
                self.results[path] = import_file(path, self._defaults)
            except Exception as exc:  # noqa: BLE001 - one bad file must not abort the batch
                self.errors[path] = str(exc)
                QgsMessageLog.logMessage(f"Import failed for {path}: {exc}", LOG_TAG, level=Qgis.MessageLevel.Warning)
            self.setProgress((i + 1) / n * 100.0)
        return True

    def finished(self, result: bool) -> None:
        if not result and not self.isCanceled():
            QgsMessageLog.logMessage("Import task finished with no results.", LOG_TAG, level=Qgis.MessageLevel.Warning)


class RankLibraryTask(QgsTask):
    """Ranks a (possibly large) library against a query spectrum off the UI
    thread."""

    def __init__(
        self,
        query_w,
        query_v,
        pairs: list[tuple[Sample, Spectrum]],
        metric: str = "spectral_angle_deg",
        top_n: int | None = 25,
        sensor: SensorProfile | None = None,
        cache: dict | None = None,
    ):
        super().__init__("Ranking library against query spectrum", QgsTask.Flag.CanCancel)
        self._query_w = query_w
        self._query_v = query_v
        self._pairs = pairs
        self._top_n = top_n
        self._cache = cache
        self.metric = metric
        self.sensor = sensor
        self.ranked: list[RankedMatch] = []
        self.error: str | None = None

    def run(self) -> bool:
        if self.isCanceled():
            return False
        try:
            self.ranked = rank_library(
                self._query_w, self._query_v, self._pairs, self.metric, self._top_n, sensor=self.sensor, cache=self._cache
            )
        except Exception as exc:  # noqa: BLE001 - surfaced to the user via self.error
            self.error = str(exc)
            return False
        return True

    def finished(self, result: bool) -> None:
        if not result and not self.isCanceled():
            QgsMessageLog.logMessage("Ranking task produced no matches.", LOG_TAG, level=Qgis.MessageLevel.Info)


class EcosisSearchTask(QgsTask):
    """Runs one ecosis.org search off the UI thread. ``self.error`` is set
    (and ``self.search_result``/``self.import_result`` left ``None``) on
    any network/parsing failure, so the caller can show a clear message
    instead of a stack trace."""

    def __init__(self, query: str, start: int, stop: int, defaults: ImportDefaults | None = None):
        super().__init__(f"Searching ecosis.org for {query!r}", QgsTask.Flag.CanCancel)
        self._query = query
        self._start = start
        self._stop = stop
        self._defaults = defaults or ImportDefaults()
        self.search_result: ecosis_client.EcosisSearchResult | None = None
        self.import_result: ImportResult | None = None
        self.error: str | None = None

    def run(self) -> bool:
        if self.isCanceled():
            return False
        try:
            self.search_result = ecosis_client.search_spectra(self._query, self._start, self._stop)
            self.import_result = ecosis_client.results_to_import_result(self.search_result.items, self._defaults)
        except ecosis_client.EcosisError as exc:
            self.error = str(exc)
            return False
        return True

    def finished(self, result: bool) -> None:
        if not result and self.error:
            QgsMessageLog.logMessage(f"ecosis.org search failed: {self.error}", LOG_TAG, level=Qgis.MessageLevel.Warning)


class ExternalArchiveImportTask(QgsTask):
    """Runs a local-archive importer (JHU/ASTER/ECOSTRESS or USGS SP07 —
    see :mod:`core.external_libraries`) off the UI thread, since indexing
    thousands of files can take real time.
    """

    def __init__(self, description: str, import_fn: Callable[[], ImportResult]):
        super().__init__(description, QgsTask.Flag.CanCancel)
        self._import_fn = import_fn
        self.result: ImportResult | None = None
        self.error: str | None = None

    def run(self) -> bool:
        if self.isCanceled():
            return False
        try:
            self.result = self._import_fn()
        except Exception as exc:  # noqa: BLE001 - surfaced to the user via self.error
            self.error = str(exc)
            return False
        return True

    def finished(self, result: bool) -> None:
        if not result and self.error:
            QgsMessageLog.logMessage(f"External library import failed: {self.error}", LOG_TAG, level=Qgis.MessageLevel.Warning)
