"""Integrity checks of the optional standalone-Python installer: an archive is
extracted and run only when its SHA-256 matches the pinned release table."""

from __future__ import annotations

import hashlib
import re

from tests import qgis_stub

qgis_stub.install()

from spectral_library_manager import python_manager as pm  # noqa: E402


def test_every_supported_python_and_platform_has_a_pinned_digest():
    platforms = (
        "x86_64-pc-windows-msvc",
        "x86_64-apple-darwin",
        "aarch64-apple-darwin",
        "x86_64-unknown-linux-gnu",
        "aarch64-unknown-linux-gnu",
    )
    for version in pm.PYTHON_VERSIONS.values():
        for tag in platforms:
            name = f"cpython-{version}+{pm.RELEASE_TAG}-{tag}-install_only.tar.gz"
            assert name in pm.PYTHON_SHA256, name
            assert re.fullmatch(r"[0-9a-f]{64}", pm.PYTHON_SHA256[name])


def test_qgis_python_download_is_pinned(monkeypatch):
    # QGIS 3.28 to 4.x ship Python 3.9 to 3.13 (QGIS 4.0 on Windows: 3.12).
    for qgis_python in pm.PYTHON_VERSIONS:
        monkeypatch.setattr(pm, "get_qgis_python_version", lambda v=qgis_python: v)
        assert pm.get_download_filename() in pm.PYTHON_SHA256
        assert pm.get_download_url().endswith("/" + pm.get_download_filename())


def test_unknown_python_version_is_not_installable(monkeypatch):
    monkeypatch.setattr(pm, "get_qgis_python_version", lambda: (3, 99))
    assert pm.get_download_filename() not in pm.PYTHON_SHA256


def test_matching_archive_is_accepted(monkeypatch):
    data = b"pretend archive"
    monkeypatch.setitem(pm.PYTHON_SHA256, "x.tar.gz", hashlib.sha256(data).hexdigest())
    ok, message = pm.verify_archive_digest("x.tar.gz", data)
    assert ok and "verified" in message


def test_tampered_archive_is_refused(monkeypatch):
    monkeypatch.setitem(pm.PYTHON_SHA256, "x.tar.gz", hashlib.sha256(b"original").hexdigest())
    ok, message = pm.verify_archive_digest("x.tar.gz", b"replaced")
    assert not ok and "mismatch" in message


def test_unpinned_archive_is_refused():
    ok, message = pm.verify_archive_digest("cpython-9.9.9-unknown.tar.gz", b"anything")
    assert not ok and "no pinned checksum" in message
