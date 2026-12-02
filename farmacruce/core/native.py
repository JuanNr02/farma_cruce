"""Puente al núcleo nativo.

Carga ``rust_grid_core`` (compilado con ``maturin develop``) y, si no está
disponible, usa la implementación de referencia en Python con la misma API.
El resto de la aplicación importa SIEMPRE desde aquí.
"""
from __future__ import annotations

import math
import numbers
import os

if os.environ.get("FARMACRUCE_FORCE_PYTHON") == "1":
    _impl = None
else:
    try:
        import rust_grid_core as _impl  # type: ignore[import-not-found]
    except ImportError:
        _impl = None
    # Sin compilar, la carpeta del crate se importa como paquete vacío (namespace).
    if _impl is not None and not hasattr(_impl, "GridStore"):
        _impl = None

if _impl is None:
    from farmacruce.core import _py_native as _impl  # noqa: F811

    BACKEND = "Python"
else:
    BACKEND = "Rust"

GridStore = _impl.GridStore
parse_tsv = _impl.parse_tsv
to_tsv = _impl.to_tsv


def as_text(value) -> str:
    """Convierte cualquier celda (None, NaN, pd.NA, números, texto) a str limpio."""
    if value is None:
        return ""
    if isinstance(value, float):
        if math.isnan(value):
            return ""
        if value.is_integer():
            return str(int(value))
        return repr(value)
    if type(value).__name__ in ("NAType", "NaTType"):
        return ""
    return str(value).strip()


def normalize_cum(value) -> str:
    return _impl.normalize_cum(as_text(value))


def normalize_cum_batch(values) -> list[str]:
    return _impl.normalize_cum_batch([as_text(v) for v in values])


def normalize_text(value) -> str:
    return _impl.normalize_text(as_text(value))


def normalize_text_batch(values) -> list[str]:
    return _impl.normalize_text_batch([as_text(v) for v in values])


def _numero_directo(value):
    if isinstance(value, bool):
        return None, True
    if isinstance(value, numbers.Real):
        v = float(value)
        return (v if math.isfinite(v) else None), True
    return None, False


def parse_number(value) -> float | None:
    v, directo = _numero_directo(value)
    if directo:
        return v
    return _impl.parse_number(as_text(value))


def parse_number_batch(values) -> list[float | None]:
    values = list(values)
    salida: list[float | None] = [None] * len(values)
    pendientes_idx, pendientes_txt = [], []
    for i, value in enumerate(values):
        v, directo = _numero_directo(value)
        if directo:
            salida[i] = v
        else:
            pendientes_idx.append(i)
            pendientes_txt.append(as_text(value))
    if pendientes_txt:
        for i, v in zip(pendientes_idx, _impl.parse_number_batch(pendientes_txt)):
            salida[i] = v
    return salida
