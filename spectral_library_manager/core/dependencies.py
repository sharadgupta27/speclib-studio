"""The plugin's third-party package requirements, and pure version-checking
logic against whatever Python environment is currently running.

Deliberately has zero ``qgis`` dependency (like the rest of ``core/``) so
the version-parsing/comparison logic is unit-testable without a QGIS
install. The actual "download a standalone Python and build an isolated
venv" orchestration, which needs ``qgis.core.QgsBlockingNetworkRequest``
to respect QGIS's proxy settings, lives in ``python_manager.py`` and
``venv_manager.py`` at the plugin's top level.
"""

from __future__ import annotations

import importlib.metadata
import re
from dataclasses import dataclass

VersionTuple = tuple[int, ...]


@dataclass(frozen=True)
class PackageRequirement:
    import_name: str  # the name passed to `import`
    pip_name: str  # the name passed to `pip install`
    min_version: str  # e.g. "1.23.0"
    optional: bool = False
    reason: str = ""  # shown in the UI for optional packages, e.g. "Parquet ML export"


# numpy/scipy/pandas/matplotlib mirror requirements.txt; scipy and
# matplotlib are the two not reliably bundled with QGIS's own Python.
REQUIRED_PACKAGES: tuple[PackageRequirement, ...] = (
    PackageRequirement("numpy", "numpy", "1.23.0"),
    PackageRequirement("scipy", "scipy", "1.9.0"),
    PackageRequirement("pandas", "pandas", "1.5.0"),
    PackageRequirement("matplotlib", "matplotlib", "3.5.0"),
)

OPTIONAL_PACKAGES: tuple[PackageRequirement, ...] = (
    PackageRequirement("pyarrow", "pyarrow", "10.0.0", optional=True, reason="Parquet ML export"),
    PackageRequirement(
        "spectral", "spectral", "0.23", optional=True,
        reason="importing local JHU/ASTER/ECOSTRESS or USGS SP07 archives",
    ),
    PackageRequirement(
        "anthropic", "anthropic", "1.0.0", optional=True,
        reason="online answers in the help assistant (Claude); the offline help works without it",
    ),
)

ALL_PACKAGES: tuple[PackageRequirement, ...] = REQUIRED_PACKAGES + OPTIONAL_PACKAGES


def parse_version(version: str) -> VersionTuple:
    """``"1.23.0"`` -> ``(1, 23, 0)``. Non-numeric suffixes (``"0.23rc1"``)
    are truncated at the first non-digit run, which is enough for the
    simple ``>=`` comparisons this module needs."""

    return tuple(int(p) for p in re.findall(r"\d+", version))


def version_satisfies(installed: str, min_version: str) -> bool:
    try:
        return parse_version(installed) >= parse_version(min_version)
    except ValueError:
        return True  # an unparseable version string shouldn't block the user


def installed_version(import_name: str) -> str | None:
    """The installed version of a package in the *current* Python process,
    or ``None`` if it isn't usable here: either not installed, or
    installed but broken (dist-info metadata present yet the package
    itself fails to import, e.g. a mismatched/partially-upgraded native
    install). Deliberately verifies with a real ``import`` rather than
    trusting ``importlib.metadata`` alone: a QGIS-bundled numpy/scipy can
    have valid metadata while its compiled extensions and pure-Python
    files disagree (seen in the wild as ``AttributeError: module
    'numpy.dtypes' has no attribute 'BoolDType'``), which, left
    undetected here, would otherwise surface much later as a raw
    traceback deep inside this plugin's own modules instead of a clear
    "missing" status the Settings dialog can act on."""

    try:
        module = __import__(import_name)
    except Exception:
        return None
    version = getattr(module, "__version__", None)
    if version:
        return version
    try:
        return importlib.metadata.version(import_name)
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


@dataclass(frozen=True)
class PackageStatus:
    requirement: PackageRequirement
    installed: str | None
    status: str  # "ok", "outdated", or "missing"

    @property
    def needs_install(self) -> bool:
        return self.status != "ok"


def check_status(requirement: PackageRequirement, installed: str | None) -> PackageStatus:
    if installed is None:
        status = "missing"
    elif installed == "unknown" or version_satisfies(installed, requirement.min_version):
        status = "ok"
    else:
        status = "outdated"
    return PackageStatus(requirement=requirement, installed=installed, status=status)


def check_current_env(packages: tuple[PackageRequirement, ...] = ALL_PACKAGES) -> list[PackageStatus]:
    """Checks every package against the *currently running* Python
    environment only (no venv lookup: that needs ``venv_manager``)."""

    return [check_status(pkg, installed_version(pkg.import_name)) for pkg in packages]
