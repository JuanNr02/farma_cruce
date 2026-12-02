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
from farmacruce.core.schema import COLS_NUMERICAS, COLUMNAS, CUM, INVIMA, SINONIMOS_ENCABEZADO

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


def mapear_encabezado(valor) -> str | None:
    """Encabezado libre -> columna estándar (o None)."""
    h = _norm_encabezado(valor)
    if not h:
        return None
    for col, sins in _SINONIMOS_NORM.items():
        if h in sins:
            return col
    mejor, mejor_score = None, 0.0
    for col, sins in _SINONIMOS_NORM.items():
        for s in sins:
            sc = fuzz.ratio(h, s)
            if sc > mejor_score:
                mejor, mejor_score = col, sc
    return mejor if mejor_score >= 85 else None


def mapear_fila_encabezado(fila) -> dict[int, str]:
    """{índice de columna en el archivo: columna estándar}, sin repetir destinos."""
    mapa: dict[int, str] = {}
    usados: set[str] = set()
    for i, v in enumerate(fila):
        col = mapear_encabezado(v)
        if col and col not in usados:
            mapa[i] = col
            usados.add(col)
    return mapa


def _detectar_encabezado(raw: pd.DataFrame, max_filas: int = 25) -> tuple[int, dict[int, str]] | None:
    for r in range(min(max_filas, len(raw))):
        mapa = mapear_fila_encabezado(raw.iloc[r].tolist())
        destinos = set(mapa.values())
        if len(mapa) >= 2 and destinos & {COLUMNAS[0], CUM}:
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


def _a_estandar(raw: pd.DataFrame, fila_enc: int | None, mapa: dict[int, str]) -> pd.DataFrame:
    datos = raw.iloc[(fila_enc + 1) if fila_enc is not None else 0:]
    salida = {col: [""] * len(datos) for col in COLUMNAS}
    for i_src, col in mapa.items():
        if i_src < datos.shape[1]:
            salida[col] = [_celda_texto(v, col) for v in datos.iloc[:, i_src].tolist()]
    df = pd.DataFrame(salida, columns=COLUMNAS)
    no_vacias = df.apply(lambda f: any(str(x).strip() for x in f), axis=1) if len(df) else []
    return df[no_vacias].reset_index(drop=True) if len(df) else df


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


def leer_archivo(ruta: str | Path) -> pd.DataFrame:
    """Lee una cotización/base y la devuelve en las 5 columnas estándar (texto)."""
    path = Path(ruta)
    ext = path.suffix.lower()
    if ext not in EXTENSIONES:
        raise ValueError(f"Formato no soportado: {ext}. Use {', '.join(EXTENSIONES)}")
    if ext == ".csv":
        hojas = {"csv": _leer_csv(path)}
    else:
        motor = "xlrd" if ext == ".xls" else "openpyxl"
        hojas = pd.read_excel(path, sheet_name=None, header=None, dtype=object, engine=motor)

    for raw in hojas.values():
        if raw.empty:
            continue
        det = _detectar_encabezado(raw)
        if det:
            return _a_estandar(raw, det[0], det[1])
    # Sin encabezados reconocibles: se asume el orden de la plantilla.
    for raw in hojas.values():
        if not raw.empty:
            return _a_estandar(raw, None, {i: c for i, c in enumerate(COLUMNAS)})
    return pd.DataFrame(columns=COLUMNAS)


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
def generar_plantilla(ruta: str | Path) -> Path:
    """Excel limpio: A1 DESCRIPCION MOLECULA | B1 CUM | C1 INVIMA | D1 PRECIO UND | E1 PRECIO PRESENTACION."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Precios"
    _encabezados(ws, COLUMNAS)
    anchos = {"A": 52, "B": 14, "C": 24, "D": 16, "E": 22}
    for letra, ancho in anchos.items():
        ws.column_dimensions[letra].width = ancho
    # CUM e INVIMA como texto para que Excel no borre los ceros a la izquierda.
    for fila in range(2, 2002):
        ws.cell(row=fila, column=2).number_format = "@"
        ws.cell(row=fila, column=3).number_format = "@"
        ws.cell(row=fila, column=4).number_format = _FMT_MONEDA
        ws.cell(row=fila, column=5).number_format = _FMT_MONEDA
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
