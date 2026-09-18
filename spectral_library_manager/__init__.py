"""Spectral Library & Field Spectroscopy Manager — QGIS plugin entry point.

The ``classFactory`` import is deferred inside the function body (the
standard QGIS plugin pattern) so that importing this package, or any of its
``core`` submodules, never requires ``qgis``/``PyQt`` to be importable. That
is what lets ``core/`` be unit tested with plain ``pytest``.
"""


def classFactory(iface):
    from .plugin import SpectralManagerPlugin

    return SpectralManagerPlugin(iface)
