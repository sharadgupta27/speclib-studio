"""Build the plugin zip for plugins.qgis.org and check it before uploading.

Usage (from the repository root)::

    python scripts/package_plugin.py            # build dist/ zip, then check it
    python scripts/package_plugin.py --offline  # skip the URL reachability check
    python scripts/package_plugin.py --check path/to/zip   # check an existing zip

The zip contains only the ``spectral_library_manager/`` package (no tests,
caches, hidden files or byte code), with entries in a fixed order so the
same sources always give the same archive.

The checks come in two groups:

1. **Upload validator.** Every rule that plugins.qgis.org applies when a
   zip is uploaded, mirroring ``qgis-app/plugins/validator.py`` of
   QGIS-Django: size, path safety, forbidden folders and ``.pyc`` files,
   CRC, one top-level folder with a PEP 8 name, ``__init__.py`` and
   ``metadata.txt`` with a ``[general]`` section, the required metadata,
   a readable icon, reachable tracker/repository/homepage URLs, a
   ``LICENSE`` file, and an author name without slashes.
2. **Security scan.** The two blocking checks of the plugins.qgis.org
   "Security Scanning" step, run on the unpacked zip: Bandit (any finding,
   any severity) and detect-secrets (any finding). Needs ``bandit`` and
   ``detect-secrets`` (``pip install -r requirements-dev.txt``). The Qt6
   enum check needs QGIS's Python: see ``scripts/check_qt6_enums.py``.
3. **Release hygiene.** What reviewers and users notice after the
   upload: a semantic version that matches CHANGELOG.md and the
   metadata changelog, a compatible QGIS version range, a one-line
   description, ``classFactory`` in ``__init__.py``, every module
   compiling, every icon resolving, no binaries, secrets or local paths,
   and a LICENSE identical to the repository's.

Exits with status 1 if any check fails.
"""

from __future__ import annotations

import argparse
import ast
import configparser
import hashlib
import io
import json
import re
import subprocess  # nosec B404
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "spectral_library_manager"
DIST = ROOT / "dist"

MAX_UPLOAD_BYTES = 25_000_000  # QGIS-Django PLUGIN_MAX_UPLOAD_SIZE
REQUIRED_METADATA = (
    "name", "description", "version", "qgisMinimumVersion", "author",
    "email", "about", "tracker", "repository",
)
FORBIDDEN_DIRS = ("__MACOSX", ".git", "__pycache__")
PLACEHOLDER_URLS = {"tracker": "http://bugs", "repository": "http://repo", "homepage": "http://homepage"}
ALLOWED_SUFFIXES = {".py", ".txt", ".svg", ".png", ".qss", ".ui", ".qml", ".json", ".csv", ".md"}
ALLOWED_NAMES = {"LICENSE"}
SECRET_PATTERNS = (
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}"),  # Anthropic API key
    re.compile(r"sk-[A-Za-z0-9]{32,}"),  # OpenAI-style key
    re.compile(r"AKIA[0-9A-Z]{16}"),  # AWS access key id
    re.compile(r"ghp_[A-Za-z0-9]{36}"),  # GitHub token
    re.compile(r"-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----"),
)
LOCAL_PATH = re.compile(r"[A-Za-z]:\\\\?Users\\\\?[A-Za-z]|/home/[a-z]+/|/Users/[A-Za-z]+/")


# ----------------------------------------------------------------- building
def _package_files() -> list[Path]:
    files = []
    for path in sorted((ROOT / PACKAGE).rglob("*")):
        rel = path.relative_to(ROOT)
        if not path.is_file():
            continue
        if any(part.startswith(".") or part in FORBIDDEN_DIRS for part in rel.parts):
            continue
        if path.suffix in (".pyc", ".pyo"):
            continue
        files.append(path)
    return files


def build() -> Path:
    meta = configparser.ConfigParser(interpolation=None)
    meta.optionxform = str
    meta.read(ROOT / PACKAGE / "metadata.txt", encoding="utf-8")
    version = meta["general"]["version"]
    DIST.mkdir(exist_ok=True)
    target = DIST / f"{PACKAGE}-{version}.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path in _package_files():
            info = zipfile.ZipInfo(path.relative_to(ROOT).as_posix(), date_time=(2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, path.read_bytes())
    return target


# ----------------------------------------------------------------- checking
class Report:
    def __init__(self) -> None:
        self.failed = 0
        self.warned = 0

    def check(self, ok: bool, label: str, detail: str = "") -> bool:
        print(f"  {'PASS' if ok else 'FAIL'}  {label}{f'  ({detail})' if detail else ''}")
        self.failed += not ok
        return ok

    def warn(self, label: str) -> None:
        print(f"  WARN  {label}")
        self.warned += 1


def _url_reachable(url: str) -> tuple[bool, str]:
    headers = {"User-Agent": "Mozilla/5.0 (plugin packaging check)"}
    for method in ("HEAD", "GET"):
        try:
            req = urllib.request.Request(url, headers=headers, method=method)
            with urllib.request.urlopen(req, timeout=20) as resp:  # nosec B310 - https metadata URLs
                return resp.status < 400, f"HTTP {resp.status}"
        except urllib.error.HTTPError as exc:
            if method == "GET":
                return exc.code < 400, f"HTTP {exc.code}"
        except Exception as exc:  # noqa: BLE001 - reported, not raised
            if method == "GET":
                return False, str(exc)
    return False, "unreachable"


def validate_upload(zip_path: Path, report: Report, offline: bool) -> dict[str, str]:
    """The checks plugins.qgis.org runs on upload (QGIS-Django validator.py)."""

    print("\nplugins.qgis.org upload validator")
    size = zip_path.stat().st_size
    report.check(size <= MAX_UPLOAD_BYTES, "size within 25 MB", f"{size / 1e6:.2f} MB")
    zf = zipfile.ZipFile(zip_path)
    names = zf.namelist()
    report.check(not any(".." in n or n.startswith(("/", "\\")) for n in names), "no path traversal or absolute paths")
    report.check(not any(".pyc" in n for n in names), "no .pyc files")
    bad_dirs = sorted({d for n in names for d in FORBIDDEN_DIRS if d in n.split("/")})
    report.check(not bad_dirs, "no __MACOSX, .git or __pycache__ folders", ", ".join(bad_dirs))
    report.check(zf.testzip() is None, "archive CRC intact")
    parents = sorted({n.split("/")[0] for n in names})
    report.check(len(parents) == 1, "exactly one top-level folder", ", ".join(parents))
    package = parents[0]
    report.check(bool(re.match(r"^[a-z_][a-z0-9_]*$", package)), "top-level folder name is PEP 8 (new plugins)", package)
    report.check(bool(re.match(r"^[A-Za-z][A-Za-z0-9-_]+$", package)), "top-level folder name is ASCII letters/digits/-/_")
    report.check(f"{package}/__init__.py" in names, "__init__.py present")
    report.check(f"{package}/metadata.txt" in names, "metadata.txt present")

    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    try:
        parser.read_file(io.StringIO(zf.read(f"{package}/metadata.txt").decode("utf-8")))
        parsed = report.check(parser.has_section("general"), "metadata.txt is UTF-8 with a [general] section")
    except Exception as exc:  # noqa: BLE001
        parsed = report.check(False, "metadata.txt parses", str(exc))
    meta = dict(parser.items("general")) if parsed else {}
    missing = [k for k in REQUIRED_METADATA if not meta.get(k, "").strip()]
    report.check(not missing, "required metadata present", ", ".join(missing) or ", ".join(REQUIRED_METADATA))

    icon = meta.get("icon", "")
    icon_path = f"{package}/{icon[2:] if icon.startswith('./') else icon}"
    report.check(bool(icon) and icon_path in names, "icon file present", icon)
    report.check("/" not in meta.get("author", "/"), "author name has no slashes")
    report.check(f"{package}/LICENSE" in names, "LICENSE inside the plugin folder")

    for key in ("tracker", "repository", "homepage"):
        url = meta.get(key)
        if not url:
            continue
        well_formed = url != PLACEHOLDER_URLS[key] and bool(re.match(r"^https?://[^/\s]+", url))
        report.check(well_formed, f"{key} URL well formed", url)
        if offline:
            report.warn(f"{key} URL reachability not checked (--offline)")
        else:
            ok, status = _url_reachable(url)
            report.check(ok, f"{key} URL reachable", status)
    return meta


def check_release(zip_path: Path, meta: dict[str, str], report: Report) -> None:
    """Beyond the validator: what reviewers and users will notice."""

    print("\nrelease hygiene")
    zf = zipfile.ZipFile(zip_path)
    names = zf.namelist()
    package = names[0].split("/")[0]

    version = meta.get("version", "")
    report.check(bool(re.fullmatch(r"\d+\.\d+\.\d+", version)), "version is MAJOR.MINOR.PATCH", version)
    changelog_md = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    top = re.search(r"^## (\S+)", changelog_md, re.M)
    report.check(bool(top) and top.group(1) == version, "CHANGELOG.md top entry matches version", top.group(1) if top else "none")
    report.check(meta.get("changelog", "").startswith(f"{version}:"), "metadata changelog starts with this version")
    vmin = tuple(int(x) for x in meta.get("qgisMinimumVersion", "0").split("."))
    vmax = tuple(int(x) for x in meta.get("qgisMaximumVersion", "99").split("."))
    report.check(vmin >= (3, 0) and vmin <= vmax, "QGIS version range valid", f"{meta.get('qgisMinimumVersion')} - {meta.get('qgisMaximumVersion')}")
    report.check(vmax >= (4, 0), "declared compatible with QGIS 4", meta.get("qgisMaximumVersion", ""))
    report.check(meta.get("supportsQt6", "").lower() == "true", "supportsQt6=True declared")
    desc = meta.get("description", "")
    report.check("\n" not in desc.strip(), "description is a single line", f"{len(desc)} chars")
    if len(desc) > 300:
        report.warn(f"description is long ({len(desc)} chars); the 'about' field holds the details")
    report.check(bool(re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", meta.get("email", ""))), "email well formed")
    report.check(meta.get("experimental", "False").lower() in ("false", "true"), "experimental flag is a boolean")
    report.check(bool(meta.get("tags")), "tags present")
    if meta.get("experimental", "").lower() == "true":
        report.warn("experimental=True: hidden unless users enable experimental plugins")

    init_src = zf.read(f"{package}/__init__.py").decode("utf-8")
    report.check("def classFactory(" in init_src, "__init__.py defines classFactory(iface)")

    syntax_errors = []
    for name in names:
        if name.endswith(".py"):
            try:
                ast.parse(zf.read(name).decode("utf-8"), filename=name, feature_version=(3, 9))
            except SyntaxError as exc:
                syntax_errors.append(f"{name}:{exc.lineno} {exc.msg}")
    report.check(not syntax_errors, "every module parses as Python 3.9 (QGIS 3.28)", "; ".join(syntax_errors[:3]))

    unexpected = [n for n in names if not n.endswith("/") and Path(n).suffix.lower() not in ALLOWED_SUFFIXES and Path(n).name not in ALLOWED_NAMES]
    report.check(not unexpected, "no binaries or unexpected file types", ", ".join(unexpected[:5]))
    hidden = [n for n in names if any(p.startswith(".") for p in n.split("/"))]
    report.check(not hidden, "no hidden files", ", ".join(hidden[:5]))
    report.check(not any("/tests/" in n or n.split("/")[-1].startswith("test_") for n in names), "no test files shipped")

    secrets, local_paths = [], []
    for name in names:
        if name.endswith("/"):
            continue
        text = zf.read(name).decode("utf-8", errors="ignore")
        secrets += [name for pat in SECRET_PATTERNS if pat.search(text)]
        if LOCAL_PATH.search(text):
            local_paths.append(name)
    report.check(not secrets, "no API keys, tokens or private keys", ", ".join(sorted(set(secrets))))
    report.check(not local_paths, "no developer-machine paths", ", ".join(local_paths[:5]))

    # Every icon the code asks the theme for must exist in the package.
    icon_names = set()
    for name in names:
        if name.endswith(".py"):
            icon_names |= set(re.findall(r"""\bicon\(\s*["']([a-z0-9\-]+)["']""", zf.read(name).decode("utf-8")))
    available = {Path(n).stem for n in names if n.startswith(f"{package}/resources/icons/")}
    missing_icons = sorted(icon_names - available)
    report.check(not missing_icons, f"all {len(icon_names)} icons used by the code are shipped", ", ".join(missing_icons))

    shipped = zf.read(f"{package}/LICENSE") if f"{package}/LICENSE" in names else b""
    repo_license = (ROOT / "LICENSE").read_bytes()
    report.check(hashlib.sha256(shipped).digest() == hashlib.sha256(repo_license).digest(), "packaged LICENSE identical to the repository's")
    report.check(b"GNU GENERAL PUBLIC LICENSE" in shipped, "license is GPL (required for plugins.qgis.org)")


def security_scan(zip_path: Path, report: Report) -> None:
    """Bandit and detect-secrets on the unpacked zip, as plugins.qgis.org runs them."""

    print("\nsecurity scan (blocking on plugins.qgis.org)")
    with tempfile.TemporaryDirectory() as tmp:
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(tmp)
        bandit = subprocess.run(  # nosec B603 - fixed argument list
            [sys.executable, "-m", "bandit", "-r", "-q", "-f", "json", tmp],
            capture_output=True, text=True,
        )
        try:
            results = json.loads(bandit.stdout)["results"]
        except (ValueError, KeyError):
            report.warn("bandit not available: pip install -r requirements-dev.txt")
        else:
            found = [f"{Path(r['filename']).name}:{r['line_number']} {r['test_id']}" for r in results]
            report.check(not found, "Bandit: no findings at any severity", ", ".join(found[:6]))
        # Scan "." from inside the folder: given an absolute temp path,
        # detect-secrets 1.5 silently skips every file.
        secrets = subprocess.run(  # nosec B603 - fixed argument list
            [sys.executable, "-c", "from detect_secrets.main import main; raise SystemExit(main())",
             "scan", "--all-files", "."],
            capture_output=True, text=True, cwd=tmp,
        )
        try:
            found_secrets = json.loads(secrets.stdout)["results"]
        except (ValueError, KeyError):
            report.warn("detect-secrets not available: pip install -r requirements-dev.txt")
        else:
            flagged = [f"{Path(f).name}:{x['line_number']} {x['type']}" for f, xs in found_secrets.items() for x in xs]
            report.check(not flagged, "detect-secrets: no findings", ", ".join(flagged[:6]))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", type=Path, help="check an existing zip instead of building one")
    ap.add_argument("--offline", action="store_true", help="skip the URL reachability check")
    args = ap.parse_args()

    zip_path = args.check or build()
    print(f"{'Checking' if args.check else 'Built'} {zip_path}")
    with zipfile.ZipFile(zip_path) as zf:
        files = [n for n in zf.namelist() if not n.endswith("/")]
    print(f"  {len(files)} files, {zip_path.stat().st_size / 1e6:.2f} MB, sha256 {hashlib.sha256(zip_path.read_bytes()).hexdigest()}")

    report = Report()
    meta = validate_upload(zip_path, report, args.offline)
    security_scan(zip_path, report)
    check_release(zip_path, meta, report)
    print(f"\n{report.failed} failed, {report.warned} warnings")
    return 1 if report.failed else 0


if __name__ == "__main__":
    sys.exit(main())
