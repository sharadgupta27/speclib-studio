"""A minimal fake ``qgis`` package so ``gis/`` and ``widgets/`` modules can be
imported (and, for pure-Qt widgets, actually constructed) without a real
QGIS installation.

Design: ``qgis.PyQt.*`` is mapped to a *real* Qt binding (PyQt5 or PyQt6,
whichever is installed: see ``_select_binding``), so widget code gets
genuine Qt behavior: real layouts, real signals/slots, real enum scoping
rules. Running this under both bindings is what catches PyQt5-vs-PyQt6
incompatibilities before a QGIS 4 user does. Only ``qgis.core`` and
``qgis.gui`` (the actual QGIS-specific API, which needs a running QGIS
process to be meaningful) are faked, with auto-generating classes that
accept any constructor arguments and silently no-op any method call.

Limitation (by design, matching the sibling time_series_planner plugin's
stub): because ``qgis.core``/``qgis.gui`` attribute access is unconditional
(via ``__getattr__``), a fake QGIS *class* is never a real ``QWidget``
subclass. Embedding one (e.g. ``QgsMapLayerComboBox``) directly into a real
Qt layout will raise a ``TypeError`` from PyQt's argument type-checking:
so tests construct widgets that only compose plain ``QtWidgets``, and treat
anything embedding a real QGIS GUI widget (e.g. the link wizard) as
import-checked only; see docs/MANUAL_TEST_CHECKLIST.md for the real-QGIS
smoke test that covers those.
"""

from __future__ import annotations

import importlib
import os
import sys
import types


class _AutoConst(int):
    """An int 0 that also allows scoped enum access, e.g.
    ``QgsBlockingNetworkRequest.ErrorCode.NoError`` (Qt6-style)."""

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return _AutoConst(0)


class _AutoMeta(type):
    def __getattr__(cls, name):  # class-level constants, e.g. QgsTask.CanCancel
        return _AutoConst(0)


class _AutoObject(metaclass=_AutoMeta):
    def __init__(self, *args, **kwargs):
        pass

    def __getattr__(self, name):
        return _AutoCallable(name)

    def __call__(self, *args, **kwargs):
        return _AutoObject()

    def __iter__(self):
        return iter([])

    def __bool__(self):
        return False


class _AutoCallable:
    """Stands in for any method/signal accessed on an ``_AutoObject``."""

    def __init__(self, name: str = ""):
        self._name = name

    def __call__(self, *args, **kwargs):
        return _AutoObject()

    def __getattr__(self, name):
        return _AutoCallable(name)

    def __bool__(self):
        return False


def _make_fake_module(fullname: str) -> types.ModuleType:
    mod = types.ModuleType(fullname)
    cache: dict[str, type] = {}

    def __getattr__(name):  # PEP 562 module __getattr__
        if name not in cache:
            cache[name] = _AutoMeta(name, (_AutoObject,), {})
        return cache[name]

    mod.__getattr__ = __getattr__
    return mod


def _select_binding() -> str:
    """Pick which real Qt binding to back ``qgis.PyQt`` with.

    ``SPECTRAL_MANAGER_QT_BINDING`` forces a choice (used to run the same
    test suite twice, once per binding); otherwise prefer whichever is
    already importable, trying PyQt6 first since that is what QGIS 4 ships.
    """

    forced = os.environ.get("SPECTRAL_MANAGER_QT_BINDING")
    if forced:
        return forced
    for candidate in ("PyQt6", "PyQt5"):
        if importlib.util.find_spec(candidate) is not None:
            return candidate
    raise ImportError("Neither PyQt6 nor PyQt5 is installed in this environment.")


def install() -> None:
    """Insert the fake ``qgis`` package tree into ``sys.modules``.

    Idempotent: calling it more than once is harmless.
    """

    if "qgis" in sys.modules and getattr(sys.modules["qgis"], "_spectral_manager_stub", False):
        return

    binding = _select_binding()
    QtCore = importlib.import_module(f"{binding}.QtCore")
    QtGui = importlib.import_module(f"{binding}.QtGui")
    QtWidgets = importlib.import_module(f"{binding}.QtWidgets")
    QtNetwork = importlib.import_module(f"{binding}.QtNetwork")

    qgis_pkg = types.ModuleType("qgis")
    qgis_pkg._spectral_manager_stub = True
    qgis_pkg.__path__ = []  # mark as a package

    qgis_pkg.core = _make_fake_module("qgis.core")
    qgis_pkg.gui = _make_fake_module("qgis.gui")

    pyqt_pkg = types.ModuleType("qgis.PyQt")
    pyqt_pkg.QtCore = QtCore
    pyqt_pkg.QtGui = QtGui
    pyqt_pkg.QtWidgets = QtWidgets
    pyqt_pkg.QtNetwork = QtNetwork
    qgis_pkg.PyQt = pyqt_pkg

    sys.modules["qgis"] = qgis_pkg
    sys.modules["qgis.core"] = qgis_pkg.core
    sys.modules["qgis.gui"] = qgis_pkg.gui
    sys.modules["qgis.PyQt"] = pyqt_pkg
    sys.modules["qgis.PyQt.QtCore"] = QtCore
    sys.modules["qgis.PyQt.QtGui"] = QtGui
    sys.modules["qgis.PyQt.QtWidgets"] = QtWidgets
    sys.modules["qgis.PyQt.QtNetwork"] = QtNetwork
