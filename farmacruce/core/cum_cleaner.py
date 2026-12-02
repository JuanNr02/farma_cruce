"""Regla 1 · Normalización obligatoria del CUM (siempre activa).

    0123-01 -> 00123-01      123-1  -> 00123-01
    0123-1  -> 00123-01      123-01 -> 00123-01
    19912345-3 -> 19912345-03   (expedientes largos no se truncan)

La lógica vive en el núcleo nativo (Rust, con gemelo Python); aquí está la API
de dominio.
"""
from __future__ import annotations

import re

from farmacruce.core import native

_PATRON_VALIDO = re.compile(r"^\d{5,}-\d{2,}$")


def normalizar_cum(valor) -> str:
    """Devuelve el CUM en formato ``XXXXX-XX`` o ``""`` si no hay número."""
    return native.normalize_cum(valor)


def normalizar_cum_lote(valores) -> list[str]:
    """Normaliza miles de CUM en una sola llamada al núcleo nativo."""
    return native.normalize_cum_batch(valores)


def es_cum_completo(cum_normalizado: str) -> bool:
    """True si tiene expediente y consecutivo (``XXXXX-XX``)."""
    return bool(_PATRON_VALIDO.match(cum_normalizado))


def normalizar_invima(valor) -> str:
    """Registro sanitario comparable: sin prefijos, espacios ni guiones."""
    t = native.normalize_text(valor)
    t = re.sub(r"^(REGISTRO SANITARIO|REG\.? SANITARIO|INVIMA|RS)\s*[:#-]?\s*", "", t)
    return re.sub(r"[^A-Z0-9]", "", t)
