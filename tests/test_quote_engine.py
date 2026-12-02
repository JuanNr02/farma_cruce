"""Cotización a clientes: stock por bodega, abastecimiento, márgenes y Excel."""
import math
from datetime import datetime

import pandas as pd
import pytest
from openpyxl import load_workbook

from farmacruce.core import quote_engine as q
from farmacruce.core.price_engine import Opcion
from farmacruce.core.schema import COLS_STOCK, COLUMNAS, COLUMNAS_BASE, COLUMNAS_CLIENTE
from farmacruce.io import excel_handler


def tabla(filas, columnas):
    return pd.DataFrame(filas, columns=columnas)


# Bodega A = cajas, Bodega B = unidades, Bodega C = adicional
BASE = tabla([
    ["ACETAMINOFEN 500MG TAB X 100", "0123-1", "", "100", "10.000", "5", "300", "50"],
    ["LOSARTAN 50MG TAB X 30", "456-01", "", "300", "9.000", "0", "0", "0"],
    ["ENOXAPARINA 40MG JER", "", "2019M-0099", "25.000", "50.000", "", "", ""],
], COLUMNAS_BASE)
GENFAR = tabla([
    ["ACETAMINOFEN 500 MG", "00123-01", "", "90", "9.500"],
    ["LOSARTAN 50MG X 30", "00456-1", "", "280", ""],
], COLUMNAS)
COPI = tabla([
    ["LOSARTAN POTASICO 50 MG", "456-1", "", "0", "8.000"],     # UND = 0 no compite
    ["IBUPROFENO 400MG TAB", "999-1", "", "50", "1.500"],
], COLUMNAS)


def proveedores():
    return [Opcion("Genfar", "Laboratorio", GENFAR), Opcion("Copidrogas", "Proveedor", COPI)]


def solicitud(*filas):
    return tabla(list(filas), COLUMNAS_CLIENTE)


SOL = solicitud(
    ["ACETAMINOFEN 500MG", "123-01", "", "200", "Unidad"],          # B=300 cubre
    ["ACETAMINOFEN 500MG CAJA", "123-01", "", "10", ""],            # auto PRES, A=5 -> parcial
    ["LOSARTAN 50", "456-01", "", "60", "UND"],                     # stock 0 -> proveedor
    ["ENOXAPARINA", "", "INVIMA 2019M-0099", "3", "Presentación"],  # sin proveedor -> costo propio
    ["IBUPROFENO 400 MG", "", "", "100", ""],                       # solo por IA
    ["PRODUCTO INEXISTENTE XYZ", "", "", "1", ""],
)


def fila(res, i):
    return res.tabla.iloc[i]


# --------------------------------------------------------------- stock por bodega
def test_stock_por_bodega_separada_sin_sumar():
    res = q.cotizar(SOL, BASE, proveedores())
    f0, f1 = fila(res, 0), fila(res, 1)
    # Las tres bodegas se muestran por separado
    assert (f0[q.COL_STOCK_A], f0[q.COL_STOCK_B], f0[q.COL_STOCK_C]) == (5, 300, 50)
    # 200 unidades: Bodega B (300) cubre -> disponible, nada que comprar
    assert f0[q.COL_TIPO] == "Unidad"
    assert f0[q.COL_ESTADO] == q.DISPONIBLE and f0[q.COL_COMPRAR] == 0
    assert f0[q.COL_ORIGEN] == q.ORIGEN_STOCK and f0[q.COL_COSTO_REF] == 100
    # 10 cajas: solo cuenta la Bodega A (5); NO se suman las 300 unidades ni las 50 de C
    assert f1[q.COL_TIPO] == "Presentación (auto)"
    assert f1[q.COL_ESTADO] == q.PARCIAL and f1[q.COL_COMPRAR] == 5
    assert f1[q.COL_ORIGEN] == q.ORIGEN_PROVEEDOR and f1[q.COL_COSTO_REF] == 9500
    assert f1[q.COL_COSTO_COMPRA] == pytest.approx(5 * 9500)


def test_base_sin_columnas_de_stock_asume_cero():
    base = BASE[COLUMNAS]  # archivo sin stock
    res = q.cotizar(SOL, base, proveedores())
    assert (res.tabla[[q.COL_STOCK_A, q.COL_STOCK_B, q.COL_STOCK_C]].to_numpy() == 0).all()
    assert fila(res, 0)[q.COL_ESTADO] == q.COMPRAR
    assert fila(res, 0)[q.COL_COMPRAR] == 200


def test_sin_base_opera_solo_con_proveedores():
    res = q.cotizar(SOL, None, proveedores())
    f = fila(res, 0)
    assert f[q.COL_ESTADO] == q.COMPRAR
    assert f[q.COL_HOMOLOGADO] == "Genfar" and f[q.COL_MEJOR_PROV] == "Genfar"
    assert f[q.COL_ORIGEN] == q.ORIGEN_PROVEEDOR and f[q.COL_COSTO_REF] == 90


# --------------------------------------------------------------- abastecimiento
def test_fallback_a_mejor_proveedor_con_stock_cero():
    res = q.cotizar(SOL, BASE, proveedores())
    f = fila(res, 2)  # Losartán por unidad, stock 0
    assert f[q.COL_ESTADO] == q.COMPRAR and f[q.COL_COMPRAR] == 60
    # Copidrogas cotizó UND = 0 (no compite) -> gana Genfar 280 en UND
    assert f[q.COL_MEJOR_PROV] == "Genfar" and f[q.COL_ORIGEN] == q.ORIGEN_PROVEEDOR
    assert f[q.COL_COSTO_UND] == 280
    # La presentación se evalúa por separado: Copidrogas 8.000 (Genfar no cotizó PRES)
    assert f[q.COL_COSTO_PRES] == 8000
    assert f[q.COL_COSTO_COMPRA] == pytest.approx(60 * 280)
    # Sin proveedor que lo ofrezca: se usa el costo propio, marcado como tal
    f = fila(res, 3)
    assert f[q.COL_ORIGEN] == q.ORIGEN_PROPIO_SIN_PROV and f[q.COL_COSTO_REF] == 50000
    assert math.isnan(f[q.COL_COSTO_COMPRA])


def test_preferir_proveedor_mas_barato_con_stock_suficiente():
    cruce = q.cruzar_solicitud(SOL, BASE, proveedores())
    propio = q.calcular_cotizacion(cruce, q.ConfigPrecios())
    assert fila(propio, 0)[q.COL_ORIGEN] == q.ORIGEN_STOCK and fila(propio, 0)[q.COL_COSTO_REF] == 100
    alterno = q.calcular_cotizacion(cruce, q.ConfigPrecios(preferir_proveedor=True))
    assert fila(alterno, 0)[q.COL_ORIGEN] == q.ORIGEN_PROVEEDOR and fila(alterno, 0)[q.COL_COSTO_REF] == 90


def test_ia_homologa_lo_que_no_cruza_por_codigo():
    est = q.cotizar(SOL, BASE, proveedores())
    assert fila(est, 4)[q.COL_METODO] == q.SIN_COINCIDENCIA and est.sin_coincidencia[4]
    ia = q.cotizar(SOL, BASE, proveedores(), usar_ia=True)
    f = fila(ia, 4)
    assert f[q.COL_METODO] == q.FARMA_MATCH and f[q.COL_HOMOLOGADO] == "Copidrogas"
    assert f[q.COL_COSTO_REF] == 50 and 60 <= f[q.COL_SIMILITUD] <= 100
    assert ia.sin_coincidencia[5] and math.isnan(fila(ia, 5)[q.COL_PRECIO_VENTA])
    assert fila(ia, 0)[q.COL_SIMILITUD] == 100  # por código


# --------------------------------------------------------------- márgenes
def test_margenes_10_15_20_formula_margen_sobre_venta():
    res = q.cotizar(SOL, BASE, proveedores(), config=q.ConfigPrecios(formula=q.FORMULA_MARGEN))
    f = fila(res, 0)  # costo 100, cantidad 200
    for m, esperado in ((0.10, 111.11), (0.15, 117.65), (0.20, 125.00)):
        assert f[q.col_pvp(m, q.FORMULA_MARGEN)] == pytest.approx(esperado)
        assert f[q.col_utilidad(m)] == pytest.approx((esperado - 100) * 200)
    assert q.col_pvp(0.10, q.FORMULA_MARGEN) == "PVP 10% [C/(1-m)]"
    # Margen elegido por defecto: 15 %
    assert f[q.COL_MARGEN] == 0.15
    assert f[q.COL_PRECIO_VENTA] == pytest.approx(117.65)
    assert f[q.COL_TOTAL_VENTA] == pytest.approx(117.65 * 200)


def test_margenes_formula_markup_y_personalizado_por_fila():
    cruce = q.cruzar_solicitud(SOL, BASE, proveedores())
    cfg = q.ConfigPrecios(formula=q.FORMULA_MARKUP, margen_defecto=0.20, margenes_fila={2: 0.10})
    res = q.calcular_cotizacion(cruce, cfg)
    f = fila(res, 0)
    for m in q.ESCENARIOS:
        assert f[q.col_pvp(m, q.FORMULA_MARKUP)] == pytest.approx(100 * (1 + m))
    assert "PVP +10% [C×(1+m)]" in res.tabla.columns
    assert f[q.COL_PRECIO_VENTA] == pytest.approx(120)
    # Override de la fila 3 (Losartán, costo 280): 10 %
    assert fila(res, 2)[q.COL_MARGEN] == 0.10
    assert fila(res, 2)[q.COL_PRECIO_VENTA] == pytest.approx(308)
    # Margen personalizado global
    res = q.calcular_cotizacion(cruce, q.ConfigPrecios(margen_defecto=0.25))
    assert fila(res, 0)[q.COL_PRECIO_VENTA] == pytest.approx(133.33)


def test_validaciones():
    with pytest.raises(ValueError, match="CANTIDAD"):
        q.cotizar(solicitud(["ACETAMINOFEN", "123-01", "", "", ""]), BASE, proveedores())
    with pytest.raises(ValueError, match="CANTIDAD"):
        q.cotizar(solicitud(["ACETAMINOFEN", "123-01", "", "-3", ""]), BASE, proveedores())
    with pytest.raises(ValueError, match="vacía"):
        q.cotizar(solicitud(), BASE, proveedores())
    with pytest.raises(ValueError, match="Base Interna"):
        q.cotizar(SOL, None, [])
    with pytest.raises(ValueError):
        q.ConfigPrecios(formula=q.FORMULA_MARGEN, margen_defecto=1.0).validar()


def test_tipo_unidad_reconocido_y_autodeteccion():
    assert q.resolver_tipo("Unidad", "X") == (q.TIPO_UND, False)
    assert q.resolver_tipo("cajas", "X") == (q.TIPO_PRES, False)
    assert q.resolver_tipo("", "AMOXICILINA 500 CAJA X 30") == (q.TIPO_PRES, True)
    assert q.resolver_tipo("", "AMOXICILINA 500 MG") == (q.TIPO_UND, True)
    assert q.tipo_reconocido("") and q.tipo_reconocido("Presentación") and not q.tipo_reconocido("litros")


# --------------------------------------------------------------- Excel
def test_excel_cotizacion_cliente_limpia(tmp_path):
    res = q.cotizar(SOL, BASE, proveedores(), usar_ia=True)
    ruta = excel_handler.exportar_cotizacion_cliente(
        res, tmp_path / "cot.xlsx", cliente="Hospital San Rafael", fecha=datetime(2026, 12, 2), validez_dias=15)
    ws = load_workbook(ruta)["Cotización"]
    valores = [c.value for fila_ in ws.iter_rows() for c in fila_ if c.value is not None]
    texto = " ".join(str(v) for v in valores).upper()
    # Encabezado formal
    assert "HOSPITAL SAN RAFAEL" in texto and "02/12/2026" in texto and "15 DÍAS" in texto and "17/12/2026" in texto
    # Sin datos internos
    for prohibido in ("GENFAR", "COPIDROGAS", "COSTO", "MARGEN", "UTILIDAD", "STOCK", "PROVEEDOR", "BODEGA"):
        assert prohibido not in texto, prohibido
    # Tabla comercial exacta
    enc_fila = next(r for r in ws.iter_rows() if r[0].value == "Ítem")
    assert [c.value for c in enc_fila] == q.COLUMNAS_COMERCIAL
    r0 = enc_fila[0].row + 1
    assert ws.cell(row=r0, column=3).value == "00123-01" and ws.cell(row=r0, column=3).number_format == "@"
    assert ws.cell(row=r0, column=6).number_format == "$#,##0.00"
    assert ws.cell(row=r0, column=6).value == pytest.approx(117.65)
    assert ws.cell(row=r0, column=7).value == pytest.approx(117.65 * 200)
    # Ítem sin oferta: «No disponible», no suma
    r_ultimo = r0 + len(res.comercial) - 1
    assert ws.cell(row=r_ultimo, column=6).value == "No disponible"
    # Total
    fila_total = r_ultimo + 1
    assert ws.cell(row=fila_total, column=6).value == "TOTAL COTIZACIÓN"
    assert ws.cell(row=fila_total, column=7).value == pytest.approx(res.resumen["valor_total_venta"], abs=0.01)
    assert ws.cell(row=fila_total, column=7).number_format == "$#,##0.00"


def test_excel_analisis_interno(tmp_path):
    res = q.cotizar(SOL, BASE, proveedores())
    wb = load_workbook(excel_handler.exportar_analisis_interno(res, tmp_path / "int.xlsx"))
    assert wb.sheetnames == ["Análisis Interno y Compras", "Parámetros"]
    ws = wb["Análisis Interno y Compras"]
    grupos = [c.value for c in ws[1] if c.value]
    assert grupos == ["SOLICITUD DEL CLIENTE", "HOMOLOGACIÓN INTERNA", "INVENTARIO POR BODEGA",
                      "ABASTECIMIENTO", "SIMULADOR DE RENTABILIDAD"]
    enc = [c.value for c in ws[2]]
    for h in (q.COL_STOCK_A, q.COL_STOCK_B, q.COL_STOCK_C, q.COL_ESTADO, q.COL_COMPRAR, q.COL_MEJOR_PROV,
              q.COL_COSTO_UND, q.COL_COSTO_PRES, q.COL_COSTO_COMPRA, "UTILIDAD 10%", "UTILIDAD 20%", q.COL_MARGEN):
        assert h in enc, h
    assert ws.cell(row=3, column=enc.index(q.COL_CUM_NORM) + 1).number_format == "@"
    assert ws.cell(row=3, column=enc.index(q.COL_ESTADO) + 1).fill.fgColor.rgb.endswith("D1FAE5")
    assert ws.cell(row=4, column=enc.index(q.COL_ESTADO) + 1).fill.fgColor.rgb.endswith("FEF3C7")
    assert ws.cell(row=3, column=enc.index(q.COL_MARGEN) + 1).number_format == "0.00%"


def test_lectura_base_con_stock_y_solicitud(tmp_path):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(["Producto", "CUM", "Precio Unitario", "Stock Bodega A", "Stock Bodega B", "Bodega C"])
    ws.append(["ACETAMINOFEN", "123-1", 100, 4, 250, 1])
    wb.save(tmp_path / "b.xlsx")
    d = excel_handler.leer_archivo(tmp_path / "b.xlsx", COLUMNAS_BASE)
    assert d.loc[0, COLS_STOCK].tolist() == ["4", "250", "1"]

    wb = Workbook()
    ws = wb.active
    ws.append(["Descripción", "CUM", "Cantidad", "Unidad"])
    ws.append(["LOSARTAN 50", "456-1", 60, "Caja"])
    wb.save(tmp_path / "s.xlsx")
    d = excel_handler.leer_archivo(tmp_path / "s.xlsx", COLUMNAS_CLIENTE)
    assert d.iloc[0].tolist() == ["LOSARTAN 50", "456-1", "", "60", "Caja"]

    p = excel_handler.generar_plantilla(tmp_path / "pc.xlsx", COLUMNAS_CLIENTE, hoja="Solicitud")
    assert [c.value for c in load_workbook(p)["Solicitud"][1]] == COLUMNAS_CLIENTE
    p = excel_handler.generar_plantilla(tmp_path / "pb.xlsx", COLUMNAS_BASE)
    assert [c.value for c in load_workbook(p).active[1]] == COLUMNAS_BASE
