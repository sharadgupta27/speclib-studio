"""Builds and maintains an isolated virtual environment for this plugin's
Python dependencies (``~/.qgis_spectral_manager/venv``), so packages don't
need to be pip-installed into QGIS's own (sometimes locked-down or
externally-managed) Python.

Checks the *currently running* environment first (see
``core.dependencies.check_current_env``): most QGIS installs already ship
``numpy``/``pandas``, so there's no need to duplicate those into a venv:
and only falls back to the isolated venv for whatever's still missing.
Packages actually installed in the venv are made importable by prepending
its ``site-packages`` to ``sys.path`` (see :func:`ensure_venv_packages_available`).
"""

from __future__ import annotations

import importlib
import os
import platform
# subprocess is used only with argument lists, never a shell.
import subprocess  # nosec B404
import sys
import tempfile
import time
from typing import Callable

from qgis.core import Qgis, QgsMessageLog

from .core.dependencies import ALL_PACKAGES, PackageRequirement, PackageStatus, check_status, installed_version
from .python_manager import (
    CACHE_DIR,
    download_python_standalone,
    get_standalone_python_path,
    standalone_python_exists,
)

LOG_TAG = "Speclib Studio"
VENV_DIR = os.path.join(CACHE_DIR, "venv")

ProgressCallback = Callable[[int, str], None]
CancelCheck = Callable[[], bool]


def _log(message: str, level=None) -> None:
    QgsMessageLog.logMessage(str(message), LOG_TAG, level=level if level is not None else Qgis.MessageLevel.Info)


# ---------------------------------------------------------------------------
# Conda short-circuit
# ---------------------------------------------------------------------------
def is_conda_env() -> bool:
    return bool(os.environ.get("CONDA_PREFIX")) or os.path.isdir(os.path.join(sys.prefix, "conda-meta"))


# ---------------------------------------------------------------------------
# venv paths
# ---------------------------------------------------------------------------
def get_venv_python_path() -> str:
    if platform.system() == "Windows":
        return os.path.join(VENV_DIR, "Scripts", "python.exe")
    return os.path.join(VENV_DIR, "bin", "python3")


def get_venv_site_packages() -> str | None:
    if platform.system() == "Windows":
        sp = os.path.join(VENV_DIR, "Lib", "site-packages")
        return sp if os.path.isdir(sp) else None
    lib_dir = os.path.join(VENV_DIR, "lib")
    if not os.path.isdir(lib_dir):
        return None
    for entry in sorted(os.listdir(lib_dir), reverse=True):
        if entry.startswith("python"):
            sp = os.path.join(lib_dir, entry, "site-packages")
            if os.path.isdir(sp):
                return sp
    return None


def venv_exists() -> bool:
    return os.path.isfile(get_venv_python_path())


def _clean_subprocess_env() -> dict:
    env = os.environ.copy()
    for var in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"):
        env.pop(var, None)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _subprocess_kwargs() -> dict:
    if platform.system() == "Windows":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def _find_system_python_fallback() -> str | None:
    """Used only if downloading the standalone Python fails: falls back to
    QGIS's own interpreter (``sys.executable`` is often a GUI launcher, not
    a real interpreter, on Windows: the actual interpreter lives under
    ``sys.exec_prefix``)."""

    exe_name = os.path.basename(sys.executable).lower()
    if "python" in exe_name:
        return sys.executable
    for candidate in (
        os.path.join(sys.exec_prefix, "python.exe"),
        os.path.join(sys.exec_prefix, "python3.exe"),
        os.path.join(sys.base_exec_prefix, "python.exe"),
        os.path.join(sys.base_exec_prefix, "python3.exe"),
        os.path.join(sys.exec_prefix, "bin", "python3"),
        os.path.join(sys.base_exec_prefix, "bin", "python3"),
    ):
        if os.path.isfile(candidate):
            return candidate
    return None


# ---------------------------------------------------------------------------
# Package status
# ---------------------------------------------------------------------------
def _get_version_from_site_packages(import_name: str, site_packages: str) -> str | None:
    for dist_dir in os.listdir(site_packages):
        lower = dist_dir.lower().replace("_", "-")
        if not (lower.startswith(f"{import_name.lower()}-") and lower.endswith(".dist-info")):
            continue
        # e.g. "scipy-1.11.4.dist-info" -> "1.11.4"
        stem = dist_dir[: -len(".dist-info")]
        return stem.split("-", 1)[1] if "-" in stem else None
    return None


def check_packages(packages: tuple[PackageRequirement, ...] = ALL_PACKAGES) -> list[PackageStatus]:
    """Checks every package against the current Python process first, then
    (for whatever's missing there) against the venv's site-packages."""

    site_packages = get_venv_site_packages()
    results = []
    for pkg in packages:
        version = installed_version(pkg.import_name)
        if version is None and site_packages:
            version = _get_version_from_site_packages(pkg.import_name, site_packages)
        results.append(check_status(pkg, version))
    return results


def missing_required_packages(packages: tuple[PackageRequirement, ...] = ALL_PACKAGES) -> list[PackageStatus]:
    return [r for r in check_packages(packages) if r.needs_install and not r.requirement.optional]


# ---------------------------------------------------------------------------
# venv creation
# ---------------------------------------------------------------------------
def create_venv(progress_callback: ProgressCallback | None = None) -> tuple[bool, str]:
    if progress_callback:
        progress_callback(10, "Creating virtual environment...")

    python_path = get_standalone_python_path() if standalone_python_exists() else _find_system_python_fallback()
    if not python_path:
        return False, "No usable Python interpreter found to create the virtual environment."

    try:
        # Argument list, no shell: the plugin's own interpreter creating its private venv.
        result = subprocess.run(  # nosec B603
            [python_path, "-m", "venv", VENV_DIR],
            capture_output=True, text=True, timeout=120,
            env=_clean_subprocess_env(), **_subprocess_kwargs(),
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        return False, str(exc)

    if result.returncode != 0:
        return False, (result.stderr or result.stdout or f"venv creation exited with code {result.returncode}")[:300]

    if progress_callback:
        progress_callback(30, "Virtual environment created")
    return True, "Virtual environment created"


# ---------------------------------------------------------------------------
# Installing packages
# ---------------------------------------------------------------------------
def _run_pip_install(pkg_specs: list[str], progress_callback: ProgressCallback | None, cancel_check: CancelCheck | None) -> tuple[bool, str]:
    python_path = get_venv_python_path()
    if not os.path.isfile(python_path):
        return False, "Virtual environment Python not found"

    cmd = [
        python_path, "-m", "pip", "install", "--upgrade", "--prefer-binary",
        "--disable-pip-version-check", "--no-warn-script-location", *pkg_specs,
    ]
    env = _clean_subprocess_env()
    kwargs = _subprocess_kwargs()

    # stdout/stderr go to temp files (not pipes): pip's output for several
    # binary wheels can exceed a pipe's buffer, which would otherwise
    # deadlock the subprocess on Windows.
    stdout_file = tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace")
    stderr_file = tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace")
    timeout = 300 * max(len(pkg_specs), 1)
    try:
        # Argument list, no shell: pip of the private venv installing the plugin's declared dependencies.
        proc = subprocess.Popen(cmd, stdout=stdout_file, stderr=stderr_file, env=env, **kwargs)  # nosec B603
        start = time.time()
        while True:
            try:
                proc.wait(timeout=2)
                break
            except subprocess.TimeoutExpired:
                pass
            if cancel_check and cancel_check():
                proc.terminate()
                return False, "Installation cancelled."
            elapsed = time.time() - start
            if elapsed >= timeout:
                proc.terminate()
                return False, f"Installation timed out after {timeout // 60} minutes."
            if progress_callback:
                fraction = min(elapsed / timeout, 1.0)
                progress_callback(40 + int(fraction * 45), f"Installing {', '.join(pkg_specs[:3])}...")

        stdout_file.seek(0)
        stderr_file.seek(0)
        stdout, stderr = stdout_file.read(), stderr_file.read()
    finally:
        stdout_file.close()
        stderr_file.close()

    if proc.returncode == 0:
        return True, ""
    message = stderr or stdout or f"pip exited with code {proc.returncode}"
    if "permission" in message.lower() or "denied" in message.lower():
        message = "Permission denied installing dependencies.\n\n" + message[:300]
    return False, message[:500]


def install_dependencies(
    progress_callback: ProgressCallback | None = None, cancel_check: CancelCheck | None = None
) -> tuple[bool, str]:
    to_install = [r for r in check_packages() if r.needs_install]
    if not to_install:
        return True, "Everything already installed"

    specs = [f"{r.requirement.pip_name}>={r.requirement.min_version}" for r in to_install]
    if progress_callback:
        progress_callback(40, f"Installing {len(specs)} package(s)...")
    success, message = _run_pip_install(specs, progress_callback, cancel_check)
    if not success:
        return False, message
    if progress_callback:
        progress_callback(90, "Packages installed")
    return True, f"Installed {len(specs)} package(s)"


# ---------------------------------------------------------------------------
# Runtime integration: make venv packages importable
# ---------------------------------------------------------------------------
_ADDED_DLL_DIRS: set[str] = set()
_DLL_DIR_HANDLES: list = []


def _configure_windows_dll_paths(site_packages: str) -> None:
    if platform.system() != "Windows":
        return
    add_dll_directory = getattr(os, "add_dll_directory", None)
    if add_dll_directory is None:
        return

    # numpy/scipy wheels bundle their compiled DLLs in these directories
    # (delvewheel-mangled filenames); without this, importing them from a
    # different process (QGIS's) than the one pip ran in can fail with
    # "DLL load failed" even though the package is fully installed.
    for directory in (
        os.path.join(VENV_DIR, "Scripts"),
        os.path.join(site_packages, "numpy.libs"),
        os.path.join(site_packages, "scipy.libs"),
    ):
        if not os.path.isdir(directory) or directory in _ADDED_DLL_DIRS:
            continue
        try:
            _DLL_DIR_HANDLES.append(add_dll_directory(directory))
            _ADDED_DLL_DIRS.add(directory)
        except OSError as exc:
            _log(f"Could not add DLL directory {directory}: {exc}", Qgis.MessageLevel.Warning)


SCIENTIFIC_MODULES = ("numpy", "scipy", "pandas", "matplotlib")


def resident_conflicts(site_packages: str | None = None) -> dict[str, str]:
    """Which of numpy/scipy/pandas/matplotlib are already imported in this
    process from somewhere *other* than our own venv, mapped to their
    ``__file__``.

    numpy (and scipy/pandas/matplotlib, all pure-Python layers wrapped
    around a compiled core) cannot have two different installations
    coexist in one process: the compiled core is single-phase-init and
    can't be reinitialized, and dropping only the pure-Python wrapper
    layers from ``sys.modules`` to force a fresh reimport just produces a
    hybrid of the new wrapper and the old compiled core, e.g. ``RuntimeError:
    concatenate method already has a different docstring`` (seen in the
    wild via another installed plugin, e.g. SemiAutomaticClassificationPlugin,
    or QGIS's own bundled Python, importing numpy before this plugin gets a
    chance to). There is no safe in-process fix once one of these is
    already loaded from elsewhere: see :func:`ensure_venv_packages_available`."""

    site_packages = site_packages if site_packages is not None else get_venv_site_packages()
    conflicts = {}
    for name in SCIENTIFIC_MODULES:
        module = sys.modules.get(name)
        if module is None:
            continue
        module_file = getattr(module, "__file__", "") or ""
        if site_packages and os.path.normcase(site_packages) in os.path.normcase(module_file):
            continue  # already ours
        conflicts[name] = module_file or "unknown location"
    return conflicts


def describe_loaded_scientific_modules() -> str:
    """Where each of numpy/scipy/pandas/matplotlib is currently loaded
    from, if at all: a diagnostic for reporting a version/environment
    conflict to the user in an actionable way."""

    parts = []
    for name in SCIENTIFIC_MODULES:
        module = sys.modules.get(name)
        if module is None:
            continue
        parts.append(f"{name} from {getattr(module, '__file__', None) or 'unknown location'}")
    return "; ".join(parts) if parts else "no scientific-package module currently loaded"


def ensure_venv_packages_available() -> bool:
    """Prepends the venv's site-packages to ``sys.path`` (if the venv
    exists) so its packages become importable, and configures Windows DLL
    search paths. Safe to call repeatedly; returns ``False`` (without
    raising) if there's no venv yet.

    Deliberately never touches ``sys.modules``: numpy/scipy/pandas/
    matplotlib cannot have two different installations coexist in one
    process (see :func:`resident_conflicts`), so if one of them is already
    imported from somewhere else by the time this runs, prepending our
    venv's path can't retroactively fix that: it only helps for whichever
    of these packages nothing has imported yet."""

    if not venv_exists():
        return False
    site_packages = get_venv_site_packages()
    if site_packages is None:
        return False

    _configure_windows_dll_paths(site_packages)

    if site_packages not in sys.path:
        sys.path.insert(0, site_packages)  # ahead of QGIS's own site-packages
        _log(f"Added venv site-packages to sys.path: {site_packages}")
        importlib.invalidate_caches()
    return True


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------
def create_venv_and_install(
    progress_callback: ProgressCallback | None = None, cancel_check: CancelCheck | None = None
) -> tuple[bool, str]:
    """Full flow: download a standalone Python if needed, create the venv
    if needed, install whatever's missing, then make it importable.
    Progress: 0-35% Python download, 35-40% venv creation, 40-85% install,
    85-100% verify/activate."""

    start = time.time()

    if not standalone_python_exists():

        def _python_progress(percent, message):
            if progress_callback:
                progress_callback(int(percent * 0.35), message)

        success, message = download_python_standalone(_python_progress, cancel_check)
        if not success:
            if not _find_system_python_fallback():
                return False, f"Could not obtain a Python interpreter: {message}"
            _log(f"Standalone Python download failed ({message}); falling back to system Python.", Qgis.MessageLevel.Warning)
    elif progress_callback:
        progress_callback(35, "Standalone Python ready")

    if cancel_check and cancel_check():
        return False, "Installation cancelled"

    if not venv_exists():

        def _venv_progress(percent, message):
            if progress_callback:
                progress_callback(35 + int(percent * 0.05), message)

        success, message = create_venv(_venv_progress)
        if not success:
            return False, message
    elif progress_callback:
        progress_callback(40, "Virtual environment ready")

    if cancel_check and cancel_check():
        return False, "Installation cancelled"

    success, message = install_dependencies(progress_callback, cancel_check)
    if not success:
        return False, message

    if progress_callback:
        progress_callback(95, "Finalizing...")
    ensure_venv_packages_available()

    elapsed = time.time() - start
    if progress_callback:
        progress_callback(100, f"All dependencies ready ({elapsed:.0f}s)")
    return True, f"All dependencies installed successfully in {elapsed:.0f}s"


def remove_venv() -> tuple[bool, str]:
    if not os.path.isdir(VENV_DIR):
        return True, "Virtual environment not installed"
    import shutil

    try:
        shutil.rmtree(VENV_DIR)
        return True, "Virtual environment removed"
    except OSError as exc:
        return False, str(exc)
