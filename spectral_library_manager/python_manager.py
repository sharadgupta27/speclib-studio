"""Downloads and verifies a standalone Python interpreter (from
`astral-sh/python-build-standalone <https://github.com/astral-sh/python-build-standalone>`_)
matched to the QGIS Python version currently running, so
:mod:`venv_manager` has a real interpreter to build an isolated venv
from: even when QGIS's own Python is a locked-down/externally-managed
install (a common case on macOS app bundles, Linux system packages, and
some Windows installs) that ``pip install`` can't touch directly.

Uses ``QgsBlockingNetworkRequest`` rather than ``urllib`` so the download
respects QGIS's own configured proxy settings.
"""

from __future__ import annotations

import hashlib
import os
import platform
import shutil
# subprocess is used only with argument lists, never a shell.
import subprocess  # nosec B404
import sys
import tarfile
import tempfile
from typing import Callable

from qgis.core import Qgis, QgsBlockingNetworkRequest, QgsMessageLog
from qgis.PyQt.QtCore import QUrl
from qgis.PyQt.QtNetwork import QNetworkRequest

LOG_TAG = "Speclib Studio"

# Scoped enum access: valid with sip on QGIS 3.28+ and required by Qt6/QGIS 4.
_NETWORK_NO_ERROR = QgsBlockingNetworkRequest.ErrorCode.NoError

CACHE_DIR = os.path.expanduser("~/.qgis_spectral_manager")
STANDALONE_DIR = os.path.join(CACHE_DIR, "python_standalone")

# A verified-working python-build-standalone release (confirmed reachable
# for Windows/Linux/macOS at the time this was written); pinning to a
# specific tag/patch-version table, rather than "latest", keeps the
# download URL stable and predictable.
RELEASE_TAG = "20241219"
PYTHON_VERSIONS: dict[tuple[int, int], str] = {
    (3, 9): "3.9.21",
    (3, 10): "3.10.16",
    (3, 11): "3.11.11",
    (3, 12): "3.12.8",
    (3, 13): "3.13.1",
}

# SHA-256 of every archive the installer may download, kept in the release's
# own SHA256SUMS format in resources/ (copied from the official file). An
# archive is extracted (and its interpreter run) only when its digest matches,
# so a corrupted download or a release asset replaced after this plugin was
# published is refused instead of executed.
CHECKSUMS_FILE = os.path.join(os.path.dirname(__file__), "resources", "python_standalone_SHA256SUMS.txt")


def _load_pinned_digests(path: str = CHECKSUMS_FILE) -> dict[str, str]:
    """Reads ``<sha256>  <filename>`` lines. A missing file gives an empty
    table, so every download is then refused."""

    if not os.path.isfile(path):
        return {}
    digests: dict[str, str] = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            parts = line.split()
            if len(parts) == 2 and not line.startswith("#") and len(parts[0]) == 64:
                digests[parts[1]] = parts[0].lower()
    return digests


PYTHON_SHA256: dict[str, str] = _load_pinned_digests()

ProgressCallback = Callable[[int, str], None]
CancelCheck = Callable[[], bool]


def _log(message: str, level=None) -> None:
    # `level` is resolved lazily (not as a `Qgis.MessageLevel.Info` default
    # argument value) so this module can be *imported* without touching the
    # real qgis.core enums: matters for the test stub, and is simply more
    # correct since a default argument is evaluated once at import time.
    QgsMessageLog.logMessage(str(message), LOG_TAG, level=level if level is not None else Qgis.MessageLevel.Info)


def _safe_extract_tar(tar: tarfile.TarFile, dest_dir: str) -> None:
    """Extracts ``tar`` into ``dest_dir``, refusing any member that would
    land outside it (a zip/tar-slip path-traversal guard)."""

    dest_dir = os.path.realpath(dest_dir)
    use_filter = sys.version_info >= (3, 12)
    for member in tar.getmembers():
        member_path = os.path.realpath(os.path.join(dest_dir, member.name))
        if member_path != dest_dir and not member_path.startswith(dest_dir + os.sep):
            raise ValueError(f"refusing to extract outside the destination: {member.name!r}")
        if use_filter:
            tar.extract(member, dest_dir, filter="data")
        else:
            tar.extract(member, dest_dir)


def get_qgis_python_version() -> tuple[int, int]:
    return (sys.version_info.major, sys.version_info.minor)


def get_python_full_version() -> str:
    return PYTHON_VERSIONS.get(get_qgis_python_version(), f"{sys.version_info.major}.{sys.version_info.minor}.0")


def get_standalone_python_path() -> str:
    python_dir = os.path.join(STANDALONE_DIR, "python")
    if sys.platform == "win32":
        return os.path.join(python_dir, "python.exe")
    return os.path.join(python_dir, "bin", "python3")


def standalone_python_exists() -> bool:
    return os.path.isfile(get_standalone_python_path())


def _platform_tag() -> str:
    machine = platform.machine().lower()
    if sys.platform == "darwin":
        return "aarch64-apple-darwin" if machine in ("arm64", "aarch64") else "x86_64-apple-darwin"
    if sys.platform == "win32":
        return "x86_64-pc-windows-msvc"
    return "aarch64-unknown-linux-gnu" if machine in ("arm64", "aarch64") else "x86_64-unknown-linux-gnu"


def get_download_filename() -> str:
    return f"cpython-{get_python_full_version()}+{RELEASE_TAG}-{_platform_tag()}-install_only.tar.gz"


def get_download_url() -> str:
    filename = get_download_filename()
    return f"https://github.com/astral-sh/python-build-standalone/releases/download/{RELEASE_TAG}/{filename}"


def verify_archive_digest(filename: str, data: bytes) -> tuple[bool, str]:
    """Checks ``data`` against the pinned SHA-256 for ``filename``.

    Returns ``(ok, message)``. An archive with no pinned digest is refused:
    only archives whose checksum was reviewed with this release may run."""

    expected = PYTHON_SHA256.get(filename)
    if expected is None:
        return False, f"no pinned checksum for {filename}; refusing to install an unverified interpreter"
    actual = hashlib.sha256(data).hexdigest()
    if actual != expected:
        return False, f"checksum mismatch for {filename} (expected {expected[:12]}..., got {actual[:12]}...)"
    return True, f"SHA-256 verified ({actual[:12]}...)"


def download_python_standalone(
    progress_callback: ProgressCallback | None = None, cancel_check: CancelCheck | None = None
) -> tuple[bool, str]:
    """Downloads and extracts the standalone Python into
    :data:`STANDALONE_DIR`. A no-op success if it's already there."""

    if standalone_python_exists():
        return True, "Standalone Python already installed"

    url = get_download_url()
    version = get_python_full_version()
    _log(f"Downloading standalone Python {version} from {url}")
    if progress_callback:
        progress_callback(0, f"Downloading Python {version}...")

    if cancel_check and cancel_check():
        return False, "Download cancelled"

    request = QgsBlockingNetworkRequest()
    error = request.get(QNetworkRequest(QUrl(url)))
    if error != _NETWORK_NO_ERROR:
        message = request.errorMessage()
        if "404" in message or "Not Found" in message:
            message = f"Python {version} is not available for this platform ({url})"
        _log(f"Standalone Python download failed: {message}", Qgis.MessageLevel.Warning)
        return False, message

    if cancel_check and cancel_check():
        return False, "Download cancelled"

    content = request.reply().content()
    payload = bytes(content.data())
    ok, digest_message = verify_archive_digest(get_download_filename(), payload)
    if not ok:
        _log(f"Standalone Python download rejected: {digest_message}", Qgis.MessageLevel.Critical)
        return False, digest_message
    _log(f"Standalone Python archive {digest_message}")
    if progress_callback:
        progress_callback(60, f"Downloaded {len(payload) / (1024 * 1024):.1f} MB, checksum verified, extracting...")

    fd, temp_path = tempfile.mkstemp(suffix=".tar.gz")
    os.close(fd)
    try:
        with open(temp_path, "wb") as fh:
            fh.write(payload)

        if os.path.isdir(STANDALONE_DIR):
            shutil.rmtree(STANDALONE_DIR)
        os.makedirs(STANDALONE_DIR, exist_ok=True)

        with tarfile.open(temp_path, "r:gz") as tar:
            _safe_extract_tar(tar, STANDALONE_DIR)

        if progress_callback:
            progress_callback(90, "Verifying Python installation...")
        ok, message = verify_standalone_python()
        if not ok:
            return False, f"Verification failed: {message}"

        if progress_callback:
            progress_callback(100, f"Python {version} installed")
        _log(f"Standalone Python {version} installed successfully")
        return True, f"Python {version} installed successfully"
    except Exception as exc:  # noqa: BLE001 - surfaced to the settings dialog
        _log(f"Standalone Python install failed: {exc}", Qgis.MessageLevel.Critical)
        return False, str(exc)
    finally:
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass


def verify_standalone_python() -> tuple[bool, str]:
    python_path = get_standalone_python_path()
    if not os.path.isfile(python_path):
        return False, f"Python executable not found at {python_path}"

    if sys.platform != "win32":
        import stat

        try:
            os.chmod(python_path, stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH)
        except OSError:
            pass

    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    kwargs = {}
    if sys.platform == "win32":
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        kwargs["startupinfo"] = startupinfo

    try:
        # Argument list, no shell: runs only the checksum-verified interpreter this module installed.
        result = subprocess.run(  # nosec B603
            [python_path, "-c", "import sys; print(sys.version)"],
            capture_output=True, text=True, timeout=30, env=env, **kwargs,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        return False, str(exc)

    if result.returncode != 0:
        return False, (result.stderr or "unknown error")[:200]
    return True, result.stdout.strip().split()[0]


def remove_standalone_python() -> tuple[bool, str]:
    if not os.path.isdir(STANDALONE_DIR):
        return True, "Standalone Python not installed"
    try:
        shutil.rmtree(STANDALONE_DIR)
        return True, "Standalone Python removed"
    except OSError as exc:
        return False, str(exc)
