"""Find unscoped enum access that breaks (or is flagged) on Qt6 / QGIS 4.

Run with QGIS's Python (it introspects the real qgis and PyQt6 modules)::

    & "C:\\Program Files\\QGIS 4.0.3\\bin\\python-qgis.bat" scripts\\check_qt6_enums.py spectral_library_manager

For every ``Class.Member`` in the plugin where ``Class`` is a Qt or QGIS
class and ``Member`` is a value of one of its nested enums (for example
``QgsRaster.IdentifyFormatValue``), it reports the scoped spelling
(``QgsRaster.IdentifyFormat.IdentifyFormatValue``), the same rule the
plugins.qgis.org Qt6 compatibility check applies. Exits 1 if any is found.
"""

from __future__ import annotations

import ast
import enum
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from qgis import core as qgis_core  # noqa: E402
from qgis import gui as qgis_gui  # noqa: E402
from qgis.PyQt import QtCore, QtGui, QtNetwork, QtWidgets  # noqa: E402

MODULES = (qgis_core, qgis_gui, QtCore, QtGui, QtWidgets, QtNetwork)


def _classes() -> dict[str, type]:
    found: dict[str, type] = {}
    for module in MODULES:
        for name, value in vars(module).items():
            if isinstance(value, type):
                found.setdefault(name, value)
    return found


def _nested_enum_members(cls: type) -> dict[str, str]:
    """Maps member name -> enum name for every enum nested in ``cls``."""
    members: dict[str, str] = {}
    for enum_name in dir(cls):
        try:
            value = getattr(cls, enum_name)
        except Exception:  # noqa: BLE001 - some sip attributes raise on access
            continue
        if isinstance(value, type) and issubclass(value, enum.Enum):
            # Official members plus compatibility aliases QGIS adds to the enum
            # (e.g. QgsRaster.IdentifyFormat.IdentifyFormatValue in QGIS 4).
            names = set(value.__members__) | {
                n for n in dir(value) if not n.startswith("_") and n not in dir(int) and n not in ("name", "value")
            }
            for member in names:
                members.setdefault(member, enum_name)
    return members


def main(root: str) -> int:
    classes = _classes()
    cache: dict[str, dict[str, str]] = {}
    problems: list[str] = []
    missing: list[str] = []
    for path in sorted(Path(root).rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)):
                continue
            cls = classes.get(node.value.id)
            if cls is None:
                continue
            if node.value.id not in cache:
                cache[node.value.id] = _nested_enum_members(cls)
            members = cache[node.value.id]
            attr = node.attr
            if attr not in members and not attr.startswith("_") and not isinstance(getattr(cls, attr, None), type):
                # Aliases resolved dynamically (absent from dir()): ask each nested enum.
                for enum_name in set(members.values()):
                    if hasattr(getattr(cls, enum_name), attr):
                        members[attr] = enum_name
                        break
            if attr in members and not (isinstance(getattr(cls, attr, None), type)):
                problems.append(
                    f"{path}:{node.lineno}:{node.col_offset} {node.value.id}.{attr} -> "
                    f"{node.value.id}.{members[attr]}.{attr}"
                )
            elif not attr.startswith("_") and not hasattr(cls, attr):
                # Not in this QGIS/Qt at all: fine only inside a fallback for older QGIS.
                missing.append(f"{path}:{node.lineno}:{node.col_offset} {node.value.id}.{attr}")
    for line in problems:
        print(line)
    for line in missing:
        print(f"info: not in this QGIS (check it is an older-QGIS fallback): {line}")
    print(f"{len(problems)} unscoped enum accesses, {len(missing)} names absent from this QGIS")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "spectral_library_manager"))
