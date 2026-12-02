"""Implementación de referencia en Python puro del núcleo nativo.

Es el gemelo exacto de ``rust_grid_core`` (src/lib.rs): mismas funciones, misma
semántica y misma API de ``GridStore``. Se usa automáticamente cuando el módulo
Rust no está compilado, y los tests verifican que ambos se comporten igual.

Todas las funciones reciben ``str`` (la conversión de None/NaN/números se hace
en ``farmacruce.core.native``).
"""
from __future__ import annotations

# --------------------------------------------------------------------------- #
# Texto
# --------------------------------------------------------------------------- #
_MAPA_ACENTOS = {}
for _origen, _destino in (
    ("áàäâãÁÀÄÂÃ", "A"),
    ("éèëêÉÈËÊ", "E"),
    ("íìïîÍÌÏÎ", "I"),
    ("óòöôõÓÒÖÔÕ", "O"),
    ("úùüûÚÙÜÛ", "U"),
    ("ñÑ", "N"),
    ("çÇ", "C"),
    ("µμ", "U"),  # micro: "µG" -> "UG" -> MCG
):
    for _ch in _origen:
        _MAPA_ACENTOS[ord(_ch)] = _destino
_TABLA_ACENTOS = str.maketrans(_MAPA_ACENTOS)


def normalize_text(raw: str) -> str:
    """Mayúsculas, sin tildes, espacios colapsados."""
    return " ".join(raw.translate(_TABLA_ACENTOS).upper().split())


def normalize_text_batch(values: list[str]) -> list[str]:
    return [normalize_text(v) for v in values]


# --------------------------------------------------------------------------- #
# CUM
# --------------------------------------------------------------------------- #
_SEPARADORES = set("-‐‑‒–—_/")
_NULOS = {"NAN", "NONE", "NULL", "N/A", "NA", "#N/A", "-"}
_DIGITOS = "0123456789"


def _quitar_sufijo_float(s: str) -> str:
    """'19912345.0' (CUM leído como float desde Excel) -> '19912345'."""
    if "." in s:
        a, b = s.split(".", 1)
        if a and all(c in _DIGITOS for c in a) and b and all(c == "0" for c in b):
            return a
    return s


def normalize_cum(raw: str) -> str:
    """Estandariza un CUM a ``XXXXX-XX``.

    * Expediente: sin ceros a la izquierda sobrantes y rellenado a 5 dígitos
      (los expedientes largos de 6-8 dígitos se conservan completos).
    * Consecutivo: rellenado a 2 dígitos.
    * Sin consecutivo reconocible -> solo el expediente.
    * Vacío / no numérico -> ``""``.
    """
    s = raw.strip()
    if not s or s.upper() in _NULOS:
        return ""
    s = _quitar_sufijo_float(s)

    corridas: list[tuple[int, int]] = []
    i, n = 0, len(s)
    while i < n:
        if s[i] in _DIGITOS:
            ini = i
            while i < n and s[i] in _DIGITOS:
                i += 1
            corridas.append((ini, i))
        else:
            i += 1
    if not corridas:
        return ""

    expediente = s[corridas[0][0]:corridas[0][1]]
    consecutivo = None
    if len(corridas) >= 2:
        hueco = [c for c in s[corridas[0][1]:corridas[1][0]] if not c.isspace()]
        if not hueco or (len(hueco) == 1 and hueco[0] in _SEPARADORES):
            consecutivo = s[corridas[1][0]:corridas[1][1]]

    expediente = expediente.lstrip("0").zfill(5)
    if consecutivo is None:
        return expediente
    return f"{expediente}-{consecutivo.lstrip('0').zfill(2)}"


def normalize_cum_batch(values: list[str]) -> list[str]:
    return [normalize_cum(v) for v in values]


# --------------------------------------------------------------------------- #
# Números (formatos colombianos y anglosajones)
# --------------------------------------------------------------------------- #
def parse_number(raw: str) -> float | None:
    """'$ 1.234,56' -> 1234.56 · '2.500' -> 2500 · '12,5' -> 12.5 · '1,234.5' -> 1234.5."""
    kept = [c for c in raw.strip() if c in _DIGITOS or c in ".,-"]
    if not any(c in _DIGITOS for c in kept):
        return None
    negativo = bool(kept) and kept[0] == "-"
    t = "".join(c for c in kept if c != "-")
    tiene_punto, tiene_coma = "." in t, "," in t
    if tiene_punto and tiene_coma:
        dec, mil = (".", ",") if t.rfind(".") > t.rfind(",") else (",", ".")
        t = t.replace(mil, "").replace(dec, ".")
    elif tiene_punto or tiene_coma:
        sep = "." if tiene_punto else ","
        partes = t.split(sep)
        if len(partes) > 2:
            t = "".join(partes)
        else:
            ent, frac = partes
            if len(frac) == 3 and 1 <= len(ent) <= 3 and not ent.startswith("0"):
                t = ent + frac  # separador de miles
            else:
                t = ent + "." + frac
    try:
        v = float(t)
    except ValueError:
        return None
    if v != v or v in (float("inf"), float("-inf")):
        return None
    return -v if negativo else v


def parse_number_batch(values: list[str]) -> list[float | None]:
    return [parse_number(v) for v in values]


# --------------------------------------------------------------------------- #
# Portapapeles TSV (formato de Excel)
# --------------------------------------------------------------------------- #
def parse_tsv(text: str) -> list[list[str]]:
    filas: list[list[str]] = []
    fila: list[str] = []
    campo: list[str] = []
    i, n = 0, len(text)
    en_comillas = False
    al_inicio = True
    while i < n:
        ch = text[i]
        if en_comillas:
            if ch == '"':
                if i + 1 < n and text[i + 1] == '"':
                    campo.append('"')
                    i += 2
                    continue
                en_comillas = False
                i += 1
                continue
            campo.append(ch)
            i += 1
            continue
        if ch == '"' and al_inicio:
            en_comillas = True
            al_inicio = False
            i += 1
            continue
        if ch == "\t":
            fila.append("".join(campo))
            campo = []
            al_inicio = True
            i += 1
            continue
        if ch == "\r" or ch == "\n":
            fila.append("".join(campo))
            filas.append(fila)
            fila, campo = [], []
            al_inicio = True
            if ch == "\r" and i + 1 < n and text[i + 1] == "\n":
                i += 1
            i += 1
            continue
        campo.append(ch)
        al_inicio = False
        i += 1
    if campo or fila:
        fila.append("".join(campo))
        filas.append(fila)
    return filas


def _citar(v: str) -> str:
    if any(c in v for c in '\t\n\r"'):
        return '"' + v.replace('"', '""') + '"'
    return v


def to_tsv(rows: list[list[str]]) -> str:
    return "\n".join("\t".join(_citar(c) for c in fila) for fila in rows)


# --------------------------------------------------------------------------- #
# GridStore: almacén de celdas de la grilla virtualizada
# --------------------------------------------------------------------------- #
class GridStore:
    """Matriz de texto filas x columnas con operaciones de hoja de cálculo."""

    def __init__(self, cols: int):
        self._cols = cols
        self._data: list[list[str]] = []

    def row_count(self) -> int:
        return len(self._data)

    def col_count(self) -> int:
        return self._cols

    def get(self, row: int, col: int) -> str:
        if row < len(self._data) and col < self._cols:
            return self._data[row][col]
        return ""

    def set(self, row: int, col: int, value: str) -> None:
        if col >= self._cols:
            return
        while row >= len(self._data):
            self._data.append([""] * self._cols)
        self._data[row][col] = value

    def insert_rows(self, at: int, count: int) -> None:
        at = min(at, len(self._data))
        self._data[at:at] = [[""] * self._cols for _ in range(count)]

    def remove_rows(self, at: int, count: int) -> None:
        if at >= len(self._data):
            return
        del self._data[at:min(at + count, len(self._data))]

    def set_rows(self, rows: list[list[str]]) -> None:
        self._data = [
            (list(r[: self._cols]) + [""] * (self._cols - len(r)))
            for r in rows
        ]

    def to_rows(self) -> list[list[str]]:
        return [list(r) for r in self._data]

    def column(self, col: int) -> list[str]:
        if col >= self._cols:
            return []
        return [r[col] for r in self._data]

    def non_empty_count(self) -> int:
        return sum(1 for r in self._data if any(c.strip() for c in r))

    def paste_rows(self, row: int, col: int, rows: list[list[str]]) -> tuple[int, int]:
        if col >= self._cols or not rows:
            return (0, 0)
        ancho = 0
        for i, fila in enumerate(rows):
            for j, v in enumerate(fila):
                if col + j < self._cols:
                    self.set(row + i, col + j, v)
            ancho = max(ancho, min(len(fila), self._cols - col))
        return (len(rows), ancho)

    def paste_tsv(self, row: int, col: int, text: str) -> tuple[int, int]:
        return self.paste_rows(row, col, parse_tsv(text))

    def copy_tsv(self, r0: int, c0: int, r1: int, c1: int) -> str:
        return to_tsv([[self.get(r, c) for c in range(c0, c1 + 1)] for r in range(r0, r1 + 1)])

    def clear_block(self, r0: int, c0: int, r1: int, c1: int) -> None:
        for r in range(r0, min(r1 + 1, len(self._data))):
            for c in range(c0, min(c1 + 1, self._cols)):
                self._data[r][c] = ""
