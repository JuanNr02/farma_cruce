"""Lectura de cotizaciones (.xlsx/.xls/.xlsm/.csv), plantilla y exportación.

* Detecta la fila de encabezados aunque el archivo traiga títulos o logos arriba
  (busca en las primeras 25 filas) y reconoce encabezados alternativos
  ("PRECIO UNITARIO", "REGISTRO SANITARIO", "PRODUCTO"...).
* Devuelve SIEMPRE texto en las 5 columnas estándar: la normalización y el
  parseo numérico los hace el motor.
"""
from __future__ import annotations

import io
import math
import numbers
from datetime import datetime
from pathlib import Path

import pandas as pd
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from rapidfuzz import fuzz

from farmacruce.core import native
from farmacruce.core.schema import COLS_CODIGO, COLS_NUMERICAS, COLUMNAS, CUM, SINONIMOS_ENCABEZADO

EXTENSIONES = (".xlsx", ".xlsm", ".xls", ".csv")

_SINONIMOS_NORM = {
    col: [" ".join(s.split()) for s in sins] for col, sins in SINONIMOS_ENCABEZADO.items()
}


# --------------------------------------------------------------------------- #
# Encabezados
# --------------------------------------------------------------------------- #
def _norm_encabezado(valor) -> str:
    t = native.normalize_text(valor)
    t = "".join(c if c.isalnum() else " " for c in t)
    return " ".join(t.split())


def _sinonimos(columnas: list[str] | None) -> dict[str, list[str]]:
    if columnas is None:
        columnas = COLUMNAS
    return {c: _SINONIMOS_NORM.get(c, [_norm_encabezado(c)]) for c in columnas}


def mapear_encabezado(valor, columnas: list[str] | None = None) -> str | None:
    """Encabezado libre -> columna estándar de ``columnas`` (o None).

    La búsqueda se limita a las columnas de la grilla destino (proveedor, base
    con stock o solicitud de cliente) para que sinónimos compartidos no choquen.
    """
    h = _norm_encabezado(valor)
    if not h:
        return None
    sinonimos = _sinonimos(columnas)
    for col, sins in sinonimos.items():
        if h in sins:
            return col
    mejor, mejor_score = None, 0.0
    for col, sins in sinonimos.items():
        for s in sins:
            sc = fuzz.ratio(h, s)
            if sc > mejor_score:
                mejor, mejor_score = col, sc
    return mejor if mejor_score >= 85 else None


def mapear_fila_encabezado(fila, columnas: list[str] | None = None) -> dict[int, str]:
    """{índice de columna en el archivo: columna estándar}, sin repetir destinos."""
    mapa: dict[int, str] = {}
    usados: set[str] = set()
    for i, v in enumerate(fila):
        col = mapear_encabezado(v, columnas)
        if col and col not in usados:
            mapa[i] = col
            usados.add(col)
    return mapa


def _detectar_encabezado(raw: pd.DataFrame, columnas: list[str],
                         max_filas: int = 25) -> tuple[int, dict[int, str]] | None:
    for r in range(min(max_filas, len(raw))):
        mapa = mapear_fila_encabezado(raw.iloc[r].tolist(), columnas)
        destinos = set(mapa.values())
        if len(mapa) >= 2 and destinos & {columnas[0], CUM}:
            return r, mapa
    return None


# --------------------------------------------------------------------------- #
# Conversión de celdas a texto de grilla
# --------------------------------------------------------------------------- #
def formatear_numero_grid(v: float) -> str:
    """Número -> texto sin ambigüedad para la grilla.

    Evita exactamente 3 decimales ('123.456' se leería como miles en formato
    colombiano) agregando un cero: '123.4560'.
    """
    if v is None or not math.isfinite(v):
        return ""
    if float(v).is_integer():
        return str(int(v))
    s = f"{v:.6f}".rstrip("0")
    if len(s.split(".")[1]) == 3:
        s += "0"
    return s


def _celda_texto(v, columna: str) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and math.isnan(v):
        return ""
    if isinstance(v, (datetime, pd.Timestamp)):
        return str(v)
    if isinstance(v, numbers.Real) and not isinstance(v, bool):
        if columna in COLS_NUMERICAS:
            return formatear_numero_grid(float(v))
        return native.as_text(float(v)) if not isinstance(v, numbers.Integral) else str(int(v))
    return native.as_text(v)


def extraer_mapeado(raw: pd.DataFrame, columnas: list[str], mapeo: dict[str, int | None],
                    fila_inicio: int = 0, fila_fin: int | None = None) -> pd.DataFrame:
    """Extrae del archivo crudo solo las columnas mapeadas, desde ``fila_inicio``.

    ``mapeo``: {columna destino: índice de columna en el archivo (base 0) o None}.
    ``fila_inicio``/``fila_fin``: base 0, fin exclusivo. Devuelve SIEMPRE texto en
    ``columnas`` (en ese orden), con nulos limpios y sin filas totalmente vacías,
    así ninguna columna queda desalineada.
    """
    datos = raw.iloc[max(0, fila_inicio):fila_fin]
    salida = {col: [""] * len(datos) for col in columnas}
    for col, i_src in mapeo.items():
        if col in salida and i_src is not None and 0 <= i_src < datos.shape[1]:
            salida[col] = [_celda_texto(v, col) for v in datos.iloc[:, i_src].tolist()]
    df = pd.DataFrame(salida, columns=columnas)
    if not len(df):
        return df
    no_vacias = df.apply(lambda f: any(str(x).strip() for x in f), axis=1)
    return df[no_vacias].reset_index(drop=True)


def _a_estandar(raw: pd.DataFrame, fila_enc: int | None, mapa: dict[int, str],
                columnas: list[str]) -> pd.DataFrame:
    inicio = (fila_enc + 1) if fila_enc is not None else 0
    return extraer_mapeado(raw, columnas, {col: i for i, col in mapa.items()}, inicio)


def detectar_encabezado(raw: pd.DataFrame, columnas: list[str]) -> tuple[int | None, dict[str, int]]:
    """(fila de encabezados base 0 o None, {columna destino: índice de columna})."""
    det = _detectar_encabezado(raw, columnas)
    if det is None:
        return None, {}
    return det[0], {col: i for i, col in det[1].items()}


def letra_columna(i: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA."""
    return get_column_letter(i + 1)


# --------------------------------------------------------------------------- #
# Lectura
# --------------------------------------------------------------------------- #
def _leer_csv(path: Path) -> pd.DataFrame:
    crudo = path.read_bytes()
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            texto = crudo.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    lineas = [ln for ln in texto.splitlines() if ln.strip()][:20]
    muestra = "\n".join(lineas)
    conteos = {sep: muestra.count(sep) for sep in (";", ",", "\t", "|")}
    sep = max(conteos, key=conteos.get) if any(conteos.values()) else ","
    return pd.read_csv(io.StringIO(texto), sep=sep, header=None, dtype=str,
                       keep_default_na=False, engine="python", on_bad_lines="skip")


Rango = tuple[int, int, int, int]  # (fila0, fila1, col0, col1) inclusivos, base 0


def obtener_valor_celda(matriz: list[list], rangos: list[Rango], fila: int, col: int):
    """Valor visible de una celda: si pertenece a un rango combinado, el de su
    celda superior izquierda (así lo muestra Excel); si no, el propio."""
    for r0, r1, c0, c1 in rangos:
        if r0 <= fila <= r1 and c0 <= col <= c1:
            return matriz[r0][c0] if r0 < len(matriz) and c0 < len(matriz[r0]) else None
    if fila < len(matriz) and col < len(matriz[fila]):
        return matriz[fila][col]
    return None


def resolver_combinadas(matriz: list[list], rangos: list[Rango]) -> list[list]:
    """Rellena cada rango combinado con el valor de su celda superior izquierda."""
    for r0, r1, c0, c1 in rangos:
        valor = obtener_valor_celda(matriz, [], r0, c0)
        for r in range(r0, min(r1, len(matriz) - 1) + 1):
            fila = matriz[r]
            if len(fila) <= c1:
                fila.extend([None] * (c1 + 1 - len(fila)))
            for c in range(c0, c1 + 1):
                fila[c] = valor
    return matriz


def _a_dataframe(matriz: list[list]) -> pd.DataFrame:
    ancho = max((len(f) for f in matriz), default=0)
    filas = [list(f) + [None] * (ancho - len(f)) for f in matriz]
    df = pd.DataFrame(filas, dtype=object)
    df = df.replace({"": None})
    # Descarta columnas y filas finales totalmente vacías (formato sin datos).
    if not df.empty:
        con_dato = df.notna()
        filas_ok = con_dato.any(axis=1).to_numpy().nonzero()[0]
        cols_ok = con_dato.any(axis=0).to_numpy().nonzero()[0]
        if len(filas_ok) == 0:
            return pd.DataFrame(dtype=object)
        df = df.iloc[: filas_ok[-1] + 1, : cols_ok[-1] + 1]
    df.columns = range(df.shape[1])
    return df.reset_index(drop=True)


class LibroCrudo:
    """Archivo abierto una sola vez: nombres de hoja y contenido crudo de cada
    hoja (``DataFrame`` sin encabezado, celdas combinadas resueltas)."""

    def __init__(self, ruta: str | Path):
        self.ruta = Path(ruta)
        self.ext = self.ruta.suffix.lower()
        if self.ext not in EXTENSIONES:
            raise ValueError(f"Formato no soportado: {self.ext}. Use {', '.join(EXTENSIONES)}")
        self._cache: dict[str, pd.DataFrame] = {}
        self._libro = None
        if self.ext == ".csv":
            self.hojas = ["CSV"]
        elif self.ext == ".xls":
            import xlrd
            try:
                self._libro = xlrd.open_workbook(str(self.ruta), formatting_info=True)
            except (NotImplementedError, xlrd.XLRDError):
                self._libro = xlrd.open_workbook(str(self.ruta))
            self.hojas = self._libro.sheet_names()
        else:
            from openpyxl import load_workbook
            self._libro = load_workbook(self.ruta, data_only=True)
            self.hojas = list(self._libro.sheetnames)

    def hoja(self, nombre: str | None = None) -> pd.DataFrame:
        nombre = nombre or self.hojas[0]
        if nombre not in self._cache:
            self._cache[nombre] = self._leer(nombre)
        return self._cache[nombre]

    def _leer(self, nombre: str) -> pd.DataFrame:
        if self.ext == ".csv":
            return _a_dataframe(_leer_csv(self.ruta).to_numpy(dtype=object).tolist())
        if self.ext == ".xls":
            sh = self._libro.sheet_by_name(nombre)
            matriz = [sh.row_values(r) for r in range(sh.nrows)]
            rangos = [(r0, r1 - 1, c0, c1 - 1) for r0, r1, c0, c1 in getattr(sh, "merged_cells", [])]
        else:
            ws = self._libro[nombre]
            matriz = [list(f) for f in ws.iter_rows(values_only=True)]
            rangos = [(m.min_row - 1, m.max_row - 1, m.min_col - 1, m.max_col - 1) for m in ws.merged_cells.ranges]
        return _a_dataframe(resolver_combinadas(matriz, rangos))


def leer_archivo(ruta: str | Path, columnas: list[str] | None = None) -> pd.DataFrame:
    """Lee una cotización, base o solicitud y la devuelve en ``columnas`` (texto).

    Por defecto, las 5 columnas de proveedor. Las columnas que el archivo no
    trae quedan vacías (p. ej. stock por bodega -> el motor las toma como 0).
    Recorre las hojas hasta encontrar encabezados reconocibles.
    """
    columnas = list(columnas or COLUMNAS)
    libro = LibroCrudo(ruta)
    hojas = [libro.hoja(h) for h in libro.hojas]
    for raw in hojas:
        if raw.empty:
            continue
        det = _detectar_encabezado(raw, columnas)
        if det:
            return _a_estandar(raw, det[0], det[1], columnas)
    # Sin encabezados reconocibles: se asume el orden de la plantilla.
    for raw in hojas:
        if not raw.empty:
            return _a_estandar(raw, None, {i: c for i, c in enumerate(columnas)}, columnas)
    return pd.DataFrame(columns=columnas)


# --------------------------------------------------------------------------- #
# Estilos comunes
# --------------------------------------------------------------------------- #
_SLATE = "0F172A"
_BORDE = Side(style="thin", color="E2E8F0")
_ENC_FONT = Font(name="Calibri", bold=True, color="FFFFFF", size=10)
_ENC_FILL = PatternFill("solid", fgColor=_SLATE)
_ENC_ALIGN = Alignment(horizontal="center", vertical="center", wrap_text=True)
# Verde esmeralda para la celda ganadora de cada métrica (UND y PRES).
_FILL_GANADOR = PatternFill("solid", fgColor="D1FAE5")
_FONT_GANADOR = Font(name="Calibri", bold=True, color="065F46", size=10)
# Encabezados de los bloques de análisis, para distinguirlos a simple vista.
_FILL_BLOQUE = {"UND": PatternFill("solid", fgColor="0F766E"), "PRES": PatternFill("solid", fgColor="1E40AF")}
_FONT_POS = Font(name="Calibri", color="15803D", size=10)
_FONT_NEG = Font(name="Calibri", color="B91C1C", size=10)
_FONT_MONO = Font(name="Consolas", size=10)
_FMT_MONEDA = "$#,##0.00"
_FMT_PCT = "0.00%"


def _encabezados(ws, headers: list[str]) -> None:
    for j, h in enumerate(headers, start=1):
        c = ws.cell(row=1, column=j, value=h)
        c.font, c.fill, c.alignment = _ENC_FONT, _ENC_FILL, _ENC_ALIGN
        c.border = Border(bottom=_BORDE, right=_BORDE)
    ws.row_dimensions[1].height = 30
    ws.freeze_panes = "A2"


# --------------------------------------------------------------------------- #
# Plantilla
# --------------------------------------------------------------------------- #
def generar_plantilla(ruta: str | Path, columnas: list[str] | None = None, hoja: str = "Precios") -> Path:
    """Excel limpio con los encabezados exactos de la grilla.

    Por defecto la de proveedores: A1 DESCRIPCION MOLECULA | B1 CUM | C1 INVIMA |
    D1 PRECIO UND | E1 PRECIO PRESENTACION. También sirve para la base con stock
    (``COLUMNAS_BASE``) y la solicitud de cliente (``COLUMNAS_CLIENTE``).
    """
    columnas = list(columnas or COLUMNAS)
    wb = Workbook()
    ws = wb.active
    ws.title = hoja
    _encabezados(ws, columnas)
    for j, col in enumerate(columnas, start=1):
        if j == 1:
            ancho = 52
        elif col in COLS_CODIGO:
            ancho = 14 if col == CUM else 24
        else:
            ancho = max(16, min(len(col) + 4, 34))
        ws.column_dimensions[get_column_letter(j)].width = ancho
    # CUM e INVIMA como texto para que Excel no borre los ceros a la izquierda.
    formatos = {}
    for j, col in enumerate(columnas, start=1):
        if col in COLS_CODIGO:
            formatos[j] = "@"
        elif col.startswith("PRECIO"):
            formatos[j] = _FMT_MONEDA
        elif col in COLS_NUMERICAS:
            formatos[j] = "#,##0"
    for fila in range(2, 2002):
        for j, fmt in formatos.items():
            ws.cell(row=fila, column=j).number_format = fmt
    path = Path(ruta)
    wb.save(path)
    return path


# --------------------------------------------------------------------------- #
# Exportación de resultados
# --------------------------------------------------------------------------- #
def _valor_num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _celda(ws, valor, fmt: str | None = None, font=None, fill=None) -> WriteOnlyCell:
    c = WriteOnlyCell(ws, value=valor)
    if fmt:
        c.number_format = fmt
    if font is not None:
        c.font = font
    if fill is not None:
        c.fill = fill
    return c


def _encabezado_wo(ws, headers: list[str], anchos: list[float], fills: dict[str, PatternFill] | None = None) -> None:
    """Encabezado + anchos + paneles fijos en una hoja write-only."""
    for j, ancho in enumerate(anchos, start=1):
        ws.column_dimensions[get_column_letter(j)].width = ancho
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}1"
    fila = []
    fills = fills or {}
    for h in headers:
        c = _celda(ws, h, font=_ENC_FONT, fill=fills.get(h, _ENC_FILL))
        c.alignment = _ENC_ALIGN
        fila.append(c)
    ws.append(fila)


def exportar_resultado(res, ruta: str | Path, filas: list[int] | None = None) -> Path:
    """Libro formateado: Resultado + Detalle de cruce + Parámetros.

    ``filas``: índices (de ``res.tabla``) a exportar, p. ej. los visibles con el
    filtro activo. None = todas. Usa el modo write-only de openpyxl (rápido y
    con poca memoria para 15k+ filas).
    """
    tabla = res.tabla if filas is None else res.tabla.iloc[filas]
    indices = list(range(len(res.tabla))) if filas is None else list(filas)
    headers = list(tabla.columns)
    tipos = [res.tipos.get(h, "text") for h in headers]
    col_pos = {h: j for j, h in enumerate(headers)}
    fmt_tipo = {"money": _FMT_MONEDA, "pct": _FMT_PCT, "score": "0.0"}
    anchos_tipo = {"text": 48, "cum": 14, "method": 18, "score": 10, "money": 16, "pct": 12, "option": 24}

    wb = Workbook(write_only=True)
    ws = wb.create_sheet("Resultado")
    fills_bloque = {c: _FILL_BLOQUE.get(m, _ENC_FILL) for m, cols in res.bloques.items() for c in cols}
    _encabezado_wo(ws, headers, [max(anchos_tipo[t], min(len(h) + 4, 34)) for h, t in zip(headers, tipos)],
                   fills_bloque)
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{len(tabla) + 1}"
    colorear = {col_pos[c] for c in (*res.cols_diferencia, *res.cols_porcentaje) if c in col_pos}
    j_mejor = {col_pos[c] for c in res.cols_mejor if c in col_pos}

    for r_orig, fila in zip(indices, tabla.to_numpy(dtype=object)):
        j_gan = {col_pos[c] for c in res.ganadores[r_orig] if c in col_pos}
        celdas = []
        for j, (v, tipo) in enumerate(zip(fila, tipos)):
            if tipo in fmt_tipo:
                num = _valor_num(v)
                font = (_FONT_POS if num > 0 else _FONT_NEG) if (j in colorear and num) else None
                c = _celda(ws, num, fmt_tipo[tipo], font)
            elif tipo == "cum":
                c = _celda(ws, native.as_text(v), "@", _FONT_MONO)
            else:
                c = _celda(ws, native.as_text(v))
            if j in j_gan or (j in j_mejor and v):
                c.fill, c.font = _FILL_GANADOR, _FONT_GANADOR
            celdas.append(c)
        ws.append(celdas)

    # ---- Detalle de cruce
    det = res.detalle
    wd = wb.create_sheet("Detalle Cruce")
    cols_det = list(det.columns)
    _encabezado_wo(wd, cols_det, [46 if ("DESCRIP" in h or h == "PRODUCTO") else 18 for h in cols_det])
    wd.auto_filter.ref = f"A1:{get_column_letter(len(cols_det))}{len(det) + 1}"
    tipos_det = {"SCORE IA": "0.0", "PRECIO UND": _FMT_MONEDA, "PRECIO PRESENTACION": _FMT_MONEDA}
    for fila in det.to_numpy(dtype=object):
        celdas = []
        for h, v in zip(cols_det, fila):
            if h in tipos_det:
                celdas.append(_celda(wd, _valor_num(v), tipos_det[h]))
            elif h == "FILA":
                celdas.append(int(v))
            elif h.startswith("CUM") or h.startswith("INVIMA"):
                celdas.append(_celda(wd, native.as_text(v), "@"))
            else:
                celdas.append(native.as_text(v))
        wd.append(celdas)

    # ---- Parámetros
    wp = wb.create_sheet("Parámetros")
    modo = "Mi Base vs Proveedores/Laboratorios" if res.modo == "COMPLETO" else "Comparativo externo"
    filas_p = [
        ("Generado", datetime.now().strftime("%Y-%m-%d %H:%M")),
        ("Modo", modo),
        ("Métricas", "Precio unidad (UND) y precio presentación (PRES), simultáneas"),
        ("Coincidencia IA / Molécula", "Sí" if res.ia_ejecutada else "No"),
        ("Ítems", int(res.resumen["items"])),
        ("Con coincidencia", int(res.resumen["con_coincidencia"])),
        ("Sin coincidencia", int(res.resumen["sin_coincidencia"])),
        ("Ahorro / margen potencial UND", res.resumen["ahorro_und"]),
        ("Ahorro / margen potencial PRES", res.resumen["ahorro_pres"]),
    ]
    for nombre, tipo in res.opciones:
        filas_p.append((f"Opción · {tipo}", nombre))
    wp.column_dimensions["A"].width = 30
    wp.column_dimensions["B"].width = 44
    negrita = Font(bold=True)
    for k, v in filas_p:
        wp.append([_celda(wp, k, font=negrita),
                   _celda(wp, v, _FMT_MONEDA if k.startswith("Ahorro") else None)])

    path = Path(ruta)
    wb.save(path)
    return path


# --------------------------------------------------------------------------- #
# Cotización a clientes
# --------------------------------------------------------------------------- #
_FILL_ESTADO = {
    "DISPONIBLE_INTERNO": (PatternFill("solid", fgColor="D1FAE5"), Font(name="Calibri", bold=True, color="065F46", size=10)),
    "PARCIAL_INTERNO": (PatternFill("solid", fgColor="FEF3C7"), Font(name="Calibri", bold=True, color="92400E", size=10)),
    "SIN_STOCK_COMPRAR": (PatternFill("solid", fgColor="FEE2E2"), Font(name="Calibri", bold=True, color="991B1B", size=10)),
}
_FILL_GRUPO = PatternFill("solid", fgColor="E2E8F0")
_FONT_GRUPO = Font(name="Calibri", bold=True, color=_SLATE, size=10)
_ACENTO = "0D9488"


def _fmt_cantidad(v: float) -> str:
    return "#,##0" if float(v).is_integer() else "#,##0.00"


def exportar_analisis_interno(res, ruta: str | Path, filas: list[int] | None = None) -> Path:
    """Hoja «Análisis Interno y Compras»: solicitud, homologación, inventario por
    bodega, abastecimiento y simulador de rentabilidad (uso interno)."""
    tabla = res.tabla if filas is None else res.tabla.iloc[filas]
    headers = list(tabla.columns)
    tipos = [res.tipos.get(h, "text") for h in headers]
    anchos_tipo = {"text": 44, "cum": 14, "method": 18, "score": 12, "money": 16, "pct": 12, "option": 20,
                   "qty": 12, "state": 22}

    wb = Workbook()
    ws = wb.active
    ws.title = "Análisis Interno y Compras"
    # Fila 1: bloques (agrupación); fila 2: encabezados.
    pos = {h: j for j, h in enumerate(headers, start=1)}
    for titulo, cols in res.bloques.items():
        js = sorted(pos[c] for c in cols if c in pos)
        if not js:
            continue
        c = ws.cell(row=1, column=js[0], value=titulo.upper())
        c.font, c.fill, c.alignment = _FONT_GRUPO, _FILL_GRUPO, _ENC_ALIGN
        for j in js[1:]:
            ws.cell(row=1, column=j).fill = _FILL_GRUPO
        if len(js) > 1:
            ws.merge_cells(start_row=1, start_column=js[0], end_row=1, end_column=js[-1])
    for j, (h, t) in enumerate(zip(headers, tipos), start=1):
        c = ws.cell(row=2, column=j, value=h)
        c.font, c.fill, c.alignment = _ENC_FONT, _ENC_FILL, _ENC_ALIGN
        ws.column_dimensions[get_column_letter(j)].width = max(anchos_tipo.get(t, 16), min(len(h) + 4, 30))
    ws.row_dimensions[2].height = 32
    ws.freeze_panes = "C3"
    ws.auto_filter.ref = f"A2:{get_column_letter(len(headers))}{len(tabla) + 2}"

    fmt_tipo = {"money": _FMT_MONEDA, "pct": _FMT_PCT, "score": "0.0"}
    j_utilidad = {pos[h] for h in headers if h.startswith("UTILIDAD")}
    for i, fila in enumerate(tabla.to_numpy(dtype=object), start=3):
        for j, (v, t) in enumerate(zip(fila, tipos), start=1):
            if t in fmt_tipo:
                num = _valor_num(v)
                c = ws.cell(row=i, column=j, value=num)
                c.number_format = fmt_tipo[t]
                if j in j_utilidad and num:
                    c.font = _FONT_POS if num > 0 else _FONT_NEG
            elif t == "qty":
                num = _valor_num(v)
                c = ws.cell(row=i, column=j, value=num)
                if num is not None:
                    c.number_format = _fmt_cantidad(num)
            elif t == "cum":
                c = ws.cell(row=i, column=j, value=native.as_text(v))
                c.number_format, c.font = "@", _FONT_MONO
            else:
                c = ws.cell(row=i, column=j, value=native.as_text(v))
                if t == "state" and v in _FILL_ESTADO:
                    c.fill, c.font = _FILL_ESTADO[v]
        if "PRECIO VENTA UNIT" in pos:
            c = ws.cell(row=i, column=pos["PRECIO VENTA UNIT"])
            c.fill, c.font = _FILL_GANADOR, _FONT_GANADOR

    wp = wb.create_sheet("Parámetros")
    cfg, r = res.config, res.resumen
    formula = ("Margen bruto real sobre venta: PVP = Costo / (1 - m)" if cfg.formula == "MARGEN"
               else "Markup directo sobre costo: PVP = Costo × (1 + m)")
    filas_p = [
        ("Generado", datetime.now().strftime("%Y-%m-%d %H:%M")),
        ("Modo", "Cotización a Clientes"),
        ("Fórmula de precio", formula),
        ("Margen por defecto", cfg.margen_defecto),
        ("Márgenes ajustados por fila", len(cfg.margenes_fila)),
        ("Con stock suficiente, usar proveedor si es más barato", "Sí" if cfg.preferir_proveedor else "No"),
        ("Coincidencia IA / Molécula", "Sí" if res.cruce.ia_ejecutada else "No"),
        ("Cobertura de stock", "Unidad -> Bodega B · Presentación -> Bodega A · Bodega C informativa"),
        ("Ítems", int(r["items"])),
        ("Disponibles en stock", int(r["disponibles"])),
        ("Parciales", int(r["parciales"])),
        ("A comprar a proveedor", int(r["comprar"])),
        ("Sin coincidencia", int(r["sin_coincidencia"])),
        ("Costo total compra", r["costo_total_compra"]),
        ("Valor total venta", r["valor_total_venta"]),
        ("Utilidad estimada", r["utilidad_total"]),
    ]
    for nombre in res.cruce.proveedores:
        filas_p.append(("Proveedor / Laboratorio", nombre))
    wp.column_dimensions["A"].width = 50
    wp.column_dimensions["B"].width = 60
    for k, v in filas_p:
        wp.append([k, v])
        c = wp.cell(row=wp.max_row, column=2)
        if k.startswith(("Costo", "Valor", "Utilidad")):
            c.number_format = _FMT_MONEDA
        elif k == "Margen por defecto":
            c.number_format = _FMT_PCT
        wp.cell(row=wp.max_row, column=1).font = Font(bold=True)

    path = Path(ruta)
    wb.save(path)
    return path


def exportar_cotizacion_cliente(
    res,
    ruta: str | Path,
    cliente: str,
    fecha: datetime | None = None,
    validez_dias: int = 30,
    empresa: str = "",
    numero: str | None = None,
) -> Path:
    """Cotización comercial limpia para enviar al cliente.

    Solo expone: Ítem, Descripción Producto, CUM, INVIMA, Cantidad, Precio
    Unitario Venta y Valor Total. Nunca costos, márgenes, utilidades, stock ni
    nombres de proveedores/laboratorios.
    """
    from datetime import timedelta

    fecha = fecha or datetime.now()
    numero = numero or f"COT-{fecha:%Y%m%d-%H%M}"
    vence = fecha + timedelta(days=int(validez_dias))
    com = res.comercial
    headers = list(com.columns)

    wb = Workbook()
    ws = wb.active
    ws.title = "Cotización"
    ws.sheet_view.showGridLines = False
    anchos = [7, 56, 14, 22, 12, 20, 20]
    for j, a in enumerate(anchos, start=1):
        ws.column_dimensions[get_column_letter(j)].width = a
    ultima = get_column_letter(len(headers))

    titulo = ws.cell(row=1, column=1, value=(empresa.strip() or "COTIZACIÓN"))
    titulo.font = Font(name="Calibri", bold=True, size=16, color=_SLATE)
    ws.merge_cells(f"A1:{ultima}1")
    if empresa.strip():
        sub = ws.cell(row=2, column=1, value="COTIZACIÓN")
        sub.font = Font(name="Calibri", bold=True, size=12, color=_ACENTO)
        ws.merge_cells(f"A2:{ultima}2")
    datos = [
        ("Cliente / Institución:", cliente.strip() or "—"),
        ("Cotización N.º:", numero),
        ("Fecha de cotización:", f"{fecha:%d/%m/%Y}"),
        ("Validez de la oferta:", f"{int(validez_dias)} días (hasta el {vence:%d/%m/%Y})"),
    ]
    fila = 4
    for k, v in datos:
        ws.cell(row=fila, column=1, value=k).font = Font(name="Calibri", bold=True, size=10, color="475569")
        ws.merge_cells(start_row=fila, start_column=1, end_row=fila, end_column=2)
        c = ws.cell(row=fila, column=3, value=v)
        c.font = Font(name="Calibri", size=10, color=_SLATE)
        ws.merge_cells(start_row=fila, start_column=3, end_row=fila, end_column=len(headers))
        fila += 1

    fila += 1
    enc = fila
    for j, h in enumerate(headers, start=1):
        c = ws.cell(row=enc, column=j, value=h)
        c.font, c.fill, c.alignment = _ENC_FONT, _ENC_FILL, _ENC_ALIGN
    ws.row_dimensions[enc].height = 28
    borde = Border(bottom=_BORDE)

    total = 0.0
    sin_oferta = 0
    for i, f in enumerate(com.to_numpy(dtype=object), start=enc + 1):
        reg = dict(zip(headers, f))
        precio, valor = _valor_num(reg["Precio Unitario Venta"]), _valor_num(reg["Valor Total"])
        valores = [
            (int(reg["Ítem"]), "0"),
            (native.as_text(reg["Descripción Producto"]), None),
            (native.as_text(reg["CUM"]), "@"),
            (native.as_text(reg["INVIMA"]), "@"),
            (_valor_num(reg["Cantidad"]), _fmt_cantidad(_valor_num(reg["Cantidad"]) or 0)),
            (precio if precio is not None else "No disponible", _FMT_MONEDA if precio is not None else None),
            (valor, _FMT_MONEDA),
        ]
        for j, (v, fmt) in enumerate(valores, start=1):
            c = ws.cell(row=i, column=j, value=v)
            if fmt:
                c.number_format = fmt
            c.border = borde
            c.font = Font(name="Calibri", size=10, color=_SLATE if precio is not None else "94A3B8")
            if j in (1, 3, 4, 5):
                c.alignment = Alignment(horizontal="center" if j in (1, 3, 4) else "right")
        if valor is None:
            sin_oferta += 1
        else:
            total += valor

    fila_total = enc + len(com) + 1
    etiqueta = ws.cell(row=fila_total, column=len(headers) - 1, value="TOTAL COTIZACIÓN")
    etiqueta.font = Font(name="Calibri", bold=True, size=11, color=_SLATE)
    etiqueta.alignment = Alignment(horizontal="right")
    c = ws.cell(row=fila_total, column=len(headers), value=round(total, 2))
    c.number_format = _FMT_MONEDA
    c.font = Font(name="Calibri", bold=True, size=11, color="FFFFFF")
    c.fill = PatternFill("solid", fgColor=_ACENTO)
    for j in range(1, len(headers) + 1):
        ws.cell(row=fila_total, column=j).border = Border(top=Side(style="medium", color=_SLATE))

    notas = [f"Oferta válida hasta el {vence:%d/%m/%Y}. Valores en pesos colombianos (COP).",
             "Precios sujetos a disponibilidad de inventario al momento de confirmar el pedido."]
    if sin_oferta:
        notas.append(f"{sin_oferta} ítem(s) marcados como «No disponible» no tienen oferta en esta cotización.")
    for k, nota in enumerate(notas, start=fila_total + 2):
        n = ws.cell(row=k, column=1, value=nota)
        n.font = Font(name="Calibri", italic=True, size=9, color="64748B")
        ws.merge_cells(start_row=k, start_column=1, end_row=k, end_column=len(headers))

    ws.print_title_rows = f"{enc}:{enc}"
    ws.page_setup.orientation = "portrait"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.freeze_panes = ws.cell(row=enc + 1, column=1)

    path = Path(ruta)
    wb.save(path)
    return path
