"""Motor de cruce: modos, métodos, cálculos financieros y exportación."""
import math

import pandas as pd
import pytest
from openpyxl import load_workbook

from farmacruce.core.price_engine import (
    CUM_EXACTO, INVIMA_EXACTO, MODO_COMPLETO, MODO_EXTERNO, PIVOTE_OPCION1,
    SIN_COINCIDENCIA, MotorCruce, Opcion, ejecutar_cruce,
)
from farmacruce.core.schema import COLUMNAS
from farmacruce.io import excel_handler


def df(filas):
    return pd.DataFrame(filas, columns=COLUMNAS)


BASE = df([
    ["ACETAMINOFEN 500MG TAB GENFAR", "0123-1", "INVIMA 2015M-001", "100", "10.000"],
    ["LOSARTAN POTASICO 50 MG TAB", "456-01", "", "300", "9.000"],
    ["ENOXAPARINA 40MG/0.4ML JER", "", "2019M-0099", "25.000", "50.000"],
    ["BOLSA COLOSTOMIA 57MM COLOPLAST", "", "", "8.000", "80.000"],
])
GENFAR = df([
    ["ACETAMINOFEN 500 MG TABLETAS", "00123-01", "", "90", "9.000"],
    ["LOSARTAN 50MG X 30", "00456-1", "", "320", "9.600"],
])
COPI = df([
    ["ACETAMINOFENO 500 MG TAB ANGLOFARMA", "99999-01", "", "80", "8.000"],
    ["ENOXAPARINA SODICA 40 MG JERINGA 0.4 ML", "", "2019M-0099", "27.000", "54.000"],
    ["BOLSA COLOSTOMIA 57 MM CONVATEC", "", "", "7.500", "75.000"],
    ["LOSARTAN + HCTZ 50/12.5MG", "77777-01", "", "100", "3.000"],
])


def opciones():
    return [Opcion("Genfar", "Laboratorio", GENFAR), Opcion("Copidrogas", "Proveedor", COPI)]


def test_cruce_estandar_solo_codigos():
    res = ejecutar_cruce(opciones(), base=BASE, modo=MODO_COMPLETO)
    t = res.tabla
    assert t["CUM"].tolist()[:2] == ["00123-01", "00456-01"]
    assert t.loc[0, "MÉTODO"] == CUM_EXACTO
    assert t.loc[2, "MÉTODO"] == INVIMA_EXACTO           # sin CUM -> INVIMA exacto
    assert t.loc[3, "MÉTODO"] == SIN_COINCIDENCIA        # el estándar NO usa fuzzy
    assert not res.ia_ejecutada and not res.tiene_ia.any()
    # Acetaminofén: solo Genfar por CUM -> mejor Genfar en ambas métricas
    assert t.loc[0, "MEJOR OPCIÓN UND"] == "Genfar"
    assert t.loc[0, "PRECIO MIN UND"] == 90
    assert t.loc[0, "DIF UND ($)"] == pytest.approx(10)
    assert t.loc[0, "% RENT UND"] == pytest.approx(0.10)
    assert t.loc[0, "MEJOR OPCIÓN PRES"] == "Genfar"
    assert t.loc[0, "PRECIO MIN PRES"] == 9000
    assert t.loc[0, "DIF PRES ($)"] == pytest.approx(1000)
    assert t.loc[0, "% RENT PRES"] == pytest.approx(0.10)
    # Losartán: proveedor más caro que mi precio -> diferencia negativa (sobrecosto) en ambas
    assert t.loc[1, "DIF UND ($)"] == pytest.approx(-20)
    assert t.loc[1, "DIF PRES ($)"] == pytest.approx(-600)


def test_ambos_bloques_de_columnas_presentes():
    res = ejecutar_cruce(opciones(), base=BASE, modo=MODO_COMPLETO)
    cols = list(res.tabla.columns)
    und = ["MEJOR OPCIÓN UND", "PRECIO MIN UND", "DIF UND ($)", "% RENT UND"]
    pres = ["MEJOR OPCIÓN PRES", "PRECIO MIN PRES", "DIF PRES ($)", "% RENT PRES"]
    assert res.bloques == {"UND": und, "PRES": pres}
    assert cols[-8:] == und + pres
    assert res.cols_mejor == ["MEJOR OPCIÓN UND", "MEJOR OPCIÓN PRES"]
    assert res.cols_diferencia == ["DIF UND ($)", "DIF PRES ($)"]
    assert res.cols_porcentaje == ["% RENT UND", "% RENT PRES"]
    assert res.resumen["ahorro_und"] == pytest.approx(10)
    assert res.resumen["ahorro_pres"] == pytest.approx(1000)


def test_metricas_independientes_und_y_pres():
    """Cada métrica tiene su propio ganador; un precio vacío o <= 0 solo se
    excluye de su métrica y no daña la otra."""
    base = df([["AMOXICILINA 500MG CAP X 30", "1234-01", "", "100", "3.000"]])
    solo_pres = df([["AMOXICILINA 500 MG CAPSULAS", "1234-1", "", "", "2.500"]])     # no cotizó UND
    solo_und = df([["AMOXICILINA 500MG", "01234-01", "", "90", "3.200"]])
    ceros = df([["AMOXICILINA 500", "1234-01", "", "0", "-5"]])                       # no compite
    ops = [Opcion("Caja", "Proveedor", solo_pres), Opcion("Unidad", "Proveedor", solo_und),
           Opcion("Ceros", "Proveedor", ceros)]
    res = ejecutar_cruce(ops, base=base, modo=MODO_COMPLETO)
    f = res.tabla.iloc[0]
    assert f["MEJOR OPCIÓN UND"] == "Unidad"
    assert f["PRECIO MIN UND"] == 90
    assert f["DIF UND ($)"] == pytest.approx(10)
    assert f["% RENT UND"] == pytest.approx(0.10)
    assert f["MEJOR OPCIÓN PRES"] == "Caja"
    assert f["PRECIO MIN PRES"] == 2500
    assert f["DIF PRES ($)"] == pytest.approx(500)
    assert f["% RENT PRES"] == pytest.approx(500 / 3000)
    assert set(res.ganadores[0]) == {"Unidad · UND", "Caja · PRES"}

    # Modo externo con las mismas cotizaciones: 2ª opción y ahorro por métrica
    res = ejecutar_cruce(ops, modo=MODO_EXTERNO, pivote=PIVOTE_OPCION1)
    f = res.tabla.iloc[0]
    assert f["MEJOR OPCIÓN UND"] == "Unidad" and f["2ª OPCIÓN UND"] == ""      # nadie más cotizó UND > 0
    assert math.isnan(f["AHORRO UND ($)"])
    assert f["MEJOR OPCIÓN PRES"] == "Caja" and f["2ª OPCIÓN PRES"] == "Unidad"
    assert f["AHORRO PRES ($)"] == pytest.approx(700)
    assert f["% AHORRO PRES"] == pytest.approx(700 / 3200)

    # Sin ningún precio válido en una métrica: celdas vacías, sin ganador
    res = ejecutar_cruce([Opcion("Caja", "Proveedor", solo_pres)], base=base, modo=MODO_COMPLETO)
    f = res.tabla.iloc[0]
    assert f["MEJOR OPCIÓN UND"] == "" and math.isnan(f["PRECIO MIN UND"]) and math.isnan(f["DIF UND ($)"])
    assert f["MEJOR OPCIÓN PRES"] == "Caja"
    assert res.ganadores[0] == ("Caja · PRES",)


def test_cruce_ia_completa_lo_no_cruzado():
    res = ejecutar_cruce(opciones(), base=BASE, modo=MODO_COMPLETO, usar_ia=True)
    t = res.tabla
    # Acetaminofén Anglofarma (otro CUM) entra por molécula y gana con 80 / 8.000
    assert t.loc[0, "Copidrogas · UND"] == 80
    assert t.loc[0, "MEJOR OPCIÓN UND"] == "Copidrogas"
    assert t.loc[0, "MEJOR OPCIÓN PRES"] == "Copidrogas"
    assert t.loc[0, "MÉTODO"] == CUM_EXACTO and res.tiene_ia[0]
    # Losartán NO cruza con Losartán + HCTZ
    assert math.isnan(t.loc[1, "Copidrogas · UND"])
    # Dispositivo por fuzzy
    assert t.loc[3, "MÉTODO"] == "FUZZY_MATCH"
    assert res.ganadores[0] == ("Copidrogas · UND", "Copidrogas · PRES")


def test_modo_externo_union_y_ahorro():
    res = ejecutar_cruce(opciones(), modo=MODO_EXTERNO, usar_ia=True)
    t = res.tabla
    fila = t[t["PRODUCTO"] == "ACETAMINOFEN 500 MG TABLETAS"].iloc[0]
    assert fila["MEJOR OPCIÓN UND"] == "Copidrogas"
    assert fila["2ª OPCIÓN UND"] == "Genfar"
    assert fila["AHORRO UND ($)"] == pytest.approx(10)
    assert fila["% AHORRO UND"] == pytest.approx(10 / 90)
    assert fila["MEJOR OPCIÓN PRES"] == "Copidrogas"
    assert fila["AHORRO PRES ($)"] == pytest.approx(1000)
    assert fila["% AHORRO PRES"] == pytest.approx(1000 / 9000)
    assert res.cols_diferencia == ["AHORRO UND ($)", "AHORRO PRES ($)"]
    # El acetaminofén de Copidrogas ya quedó emparejado: no se duplica como fila propia
    assert "ACETAMINOFENO 500 MG TAB ANGLOFARMA" not in t["PRODUCTO"].tolist()


def test_modo_externo_pivote_opcion1():
    res = ejecutar_cruce(opciones(), modo=MODO_EXTERNO, pivote=PIVOTE_OPCION1)
    assert len(res.tabla) == len(GENFAR)
    assert res.ganadores[0] == ("Genfar · UND", "Genfar · PRES")


def test_validaciones():
    with pytest.raises(ValueError):
        MotorCruce(opciones(), base=None, modo=MODO_COMPLETO)
    with pytest.raises(ValueError):
        MotorCruce([Opcion("A", "Proveedor", GENFAR)], modo=MODO_EXTERNO)


def test_nombres_duplicados_y_cum_repetido_toma_mas_barato():
    dup = df([["X", "123-1", "", "50", ""], ["X barato", "0123-01", "", "40", ""]])
    res = ejecutar_cruce([Opcion("Genfar", "Laboratorio", dup), Opcion("genfar", "Laboratorio", dup)],
                         base=BASE, modo=MODO_COMPLETO)
    assert "genfar (2) · UND" in res.tabla.columns
    assert res.tabla.loc[0, "Genfar · UND"] == 40


def test_exportacion_y_plantilla(tmp_path):
    res = ejecutar_cruce(opciones(), base=BASE, modo=MODO_COMPLETO, usar_ia=True)
    ruta = excel_handler.exportar_resultado(res, tmp_path / "r.xlsx")
    wb = load_workbook(ruta)
    ws = wb["Resultado"]
    enc = [c.value for c in ws[1]]
    j_cum = enc.index("CUM") + 1
    assert ws.cell(row=2, column=j_cum).value == "00123-01"
    assert ws.cell(row=2, column=j_cum).number_format == "@"
    for h in ("MEJOR OPCIÓN UND", "PRECIO MIN UND", "DIF UND ($)", "% RENT UND",
              "MEJOR OPCIÓN PRES", "PRECIO MIN PRES", "DIF PRES ($)", "% RENT PRES"):
        assert h in enc
    # Celda ganadora de cada métrica en verde esmeralda
    for h in ("Copidrogas · UND", "Copidrogas · PRES", "MEJOR OPCIÓN UND", "MEJOR OPCIÓN PRES"):
        assert ws.cell(row=2, column=enc.index(h) + 1).fill.fgColor.rgb.endswith("D1FAE5"), h
    assert not ws.cell(row=2, column=enc.index("Genfar · PRES") + 1).fill.fgColor.rgb.endswith("D1FAE5")
    j_gan = enc.index("Copidrogas · UND") + 1
    assert ws.cell(row=2, column=enc.index("% RENT UND") + 1).number_format == "0.00%"
    assert ws.cell(row=2, column=enc.index("% RENT PRES") + 1).number_format == "0.00%"
    assert ws.cell(row=2, column=j_gan).number_format == "$#,##0.00"
    # Encabezados de bloque diferenciados
    assert ws.cell(row=1, column=enc.index("DIF UND ($)") + 1).fill.fgColor.rgb.endswith("0F766E")
    assert ws.cell(row=1, column=enc.index("DIF PRES ($)") + 1).fill.fgColor.rgb.endswith("1E40AF")
    parametros = {r[0].value: r[1].value for r in wb["Parámetros"].iter_rows()}
    assert "Ahorro / margen potencial UND" in parametros and "Ahorro / margen potencial PRES" in parametros
    assert {"Detalle Cruce", "Parámetros"} <= set(wb.sheetnames)

    p = excel_handler.generar_plantilla(tmp_path / "p.xlsx")
    wp = load_workbook(p).active
    assert [wp[f"{c}1"].value for c in "ABCDE"] == COLUMNAS


def test_lectura_con_titulos_y_encabezados_alternativos(tmp_path):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(["COTIZACIÓN COPIDROGAS 2026"])
    ws.append([])
    ws.append(["Código CUM", "Producto", "Valor Unitario", "Registro Sanitario"])
    ws.append(["123-1", "ACETAMINOFEN 500", 1234.567, "INVIMA X"])
    ws.append([19912345, "LOSARTAN 50", 2500, ""])
    wb.save(tmp_path / "c.xlsx")
    d = excel_handler.leer_archivo(tmp_path / "c.xlsx")
    assert d["DESCRIPCION MOLECULA"].tolist() == ["ACETAMINOFEN 500", "LOSARTAN 50"]
    assert d["CUM"].tolist() == ["123-1", "19912345"]
    assert d["PRECIO UND"].tolist() == ["1234.5670", "2500"]

    (tmp_path / "c.csv").write_text("CUM;DESCRIPCION;PRECIO UND\n0123-01;ACETAMINOFEN;1.500\n", encoding="utf-8")
    d = excel_handler.leer_archivo(tmp_path / "c.csv")
    assert d.loc[0, "PRECIO UND"] == "1.500" and d.loc[0, "CUM"] == "0123-01"
