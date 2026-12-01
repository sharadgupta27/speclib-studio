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
import subprocess
import sys
import tarfile
import tempfile
from typing import Callable

from qgis.core import Qgis, QgsBlockingNetworkRequest, QgsMessageLog
from qgis.PyQt.QtCore import QUrl
from qgis.PyQt.QtNetwork import QNetworkRequest

LOG_TAG = "Speclib Studio"

try:
    # QGIS 3.28+/4: QgsBlockingNetworkRequest.ErrorCode.NoError (scoped enum).
    _NETWORK_NO_ERROR = QgsBlockingNetworkRequest.ErrorCode.NoError
except AttributeError:  # pragma: no cover - older API fallback
    _NETWORK_NO_ERROR = QgsBlockingNetworkRequest.NoError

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

# SHA-256 of every archive the installer may download, copied from the
# release's official SHA256SUMS file. An archive is extracted (and its
# interpreter run) only when its digest matches this pinned table, so a
# corrupted download or a release asset replaced after this plugin was
# published is refused instead of executed.
PYTHON_SHA256: dict[str, str] = {
    "cpython-3.10.16+20241219-aarch64-apple-darwin-install_only.tar.gz":
        "73af24f647b5cef9b9786bc140fca4b5615175a04a6f20a1726c3c19d27e9469",
    "cpython-3.10.16+20241219-aarch64-unknown-linux-gnu-install_only.tar.gz":
        "1dd971c620e50f2d3ad72ddc58cc79cd01e5b83c6e653e4548f1aac1a52d9842",
    "cpython-3.10.16+20241219-x86_64-apple-darwin-install_only.tar.gz":
        "a79edcd14cb4a48e1ec096eaa8160b35a6b03ba01f3c6f0dd724d5319771fe9a",
    "cpython-3.10.16+20241219-x86_64-pc-windows-msvc-install_only.tar.gz":
        "10f7221c5eaa1bb78c24aeff00a4a34234ca8ec8ae038c4052acfdd65ab71966",
    "cpython-3.10.16+20241219-x86_64-unknown-linux-gnu-install_only.tar.gz":
        "3e4538e9a57a23a16645748113dd173ccaaf17c456b3985a0995f1939ec22206",
    "cpython-3.11.11+20241219-aarch64-apple-darwin-install_only.tar.gz":
        "8c12ffb8c5b98ee0bd7ab2d422b6a69a0a341bad0b8958f7ae119cd2ee954902",
    "cpython-3.11.11+20241219-aarch64-unknown-linux-gnu-install_only.tar.gz":
        "4f8131bc1471f3fcde830d6cec789f009410cbf082be92942c029f62d1deff26",
    "cpython-3.11.11+20241219-x86_64-apple-darwin-install_only.tar.gz":
        "9220f526950936a6306f19392584e3dac7033b60467a09f86cff6b9c1d970841",
    "cpython-3.11.11+20241219-x86_64-pc-windows-msvc-install_only.tar.gz":
        "4b85ede0b442d7832a97f592843b51d8e7e4ecc7c4723914b391289bed321cf7",
    "cpython-3.11.11+20241219-x86_64-unknown-linux-gnu-install_only.tar.gz":
        "579aa5409eb2d10df075baa9b4d53fef52a6e3f8b991907a54a25525f1f1151c",
    "cpython-3.12.8+20241219-aarch64-apple-darwin-install_only.tar.gz":
        "f6a470078ddebdecfc94c8de65d4cab8ac06ef0d78e5388d3499463c0dccca93",
    "cpython-3.12.8+20241219-aarch64-unknown-linux-gnu-install_only.tar.gz":
        "a62471474659e7aed1f96a5526d535f5b04fe0db631992974b5c10ee7c0e2999",
    "cpython-3.12.8+20241219-x86_64-apple-darwin-install_only.tar.gz":
        "ab7a99c78c8afaf74e4ee2d2c696bb47b08ac76836608279729665a9162feb46",
    "cpython-3.12.8+20241219-x86_64-pc-windows-msvc-install_only.tar.gz":
        "de7e417d1abc46f187790a06a1a691532793f509e0b7f8be79cec25c5fb5f108",
    "cpython-3.12.8+20241219-x86_64-unknown-linux-gnu-install_only.tar.gz":
        "e172c063cdad4ab016f78834b1ef9fedfac80aae08918188fe6ebb3b325ce347",
    "cpython-3.13.1+20241219-aarch64-apple-darwin-install_only.tar.gz":
        "a67dd58f6290f7b932620b955145f39eaad0d240328164233a63583edccb78cb",
    "cpython-3.13.1+20241219-aarch64-unknown-linux-gnu-install_only.tar.gz":
        "c991fe7da0fdcdc35738169c02b966d23e69dbf3e33a6dd73d157fc9d14325ad",
    "cpython-3.13.1+20241219-x86_64-apple-darwin-install_only.tar.gz":
        "ca0a5df026b84cb93a57bad021ff0fdc7c877cc0ce7e47b49a718689148a6067",
    "cpython-3.13.1+20241219-x86_64-pc-windows-msvc-install_only.tar.gz":
        "d465fea3da068a0de9161abcd2ef2a9ae16c3d15fe3655a533b60fb6ac1732c6",
    "cpython-3.13.1+20241219-x86_64-unknown-linux-gnu-install_only.tar.gz":
        "a5b258f032085bd4bd5c7c5265b52144991051ef77048a0405de80e2608ec2ec",
    "cpython-3.9.21+20241219-aarch64-apple-darwin-install_only.tar.gz":
        "9d54cf4a7367ae0f87d273d61a44f89315b85981e7d53d60fbbe96e9b73d874d",
    "cpython-3.9.21+20241219-aarch64-unknown-linux-gnu-install_only.tar.gz":
        "4cc3eb044592b3543da21934c3464492bef976998a6fc341822e60a42368f777",
    "cpython-3.9.21+20241219-x86_64-apple-darwin-install_only.tar.gz":
        "6985f0c0428629600782b7a0c7917b1e07730f7b2e99f0b49b949dbed82a285d",
    "cpython-3.9.21+20241219-x86_64-pc-windows-msvc-install_only.tar.gz":
        "58a2dee926d2ab9c7189d44133a19fd549ce34da0c0e69d833eb57c21e56b27d",
    "cpython-3.9.21+20241219-x86_64-unknown-linux-gnu-install_only.tar.gz":
        "561a97bd53303ea6c1e6d4e8fc8b736e584d6950d502331ff9d03ca5446ce744",
}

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
        result = subprocess.run(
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
