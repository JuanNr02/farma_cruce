"""Importación con previsualización y mapeo interactivo de columnas."""
import os

import pytest
from openpyxl import Workbook

from farmacruce.core.schema import C_CANT, C_DESC, C_TIPO, COLUMNAS_CLIENTE, CUM, INVIMA
from farmacruce.io import excel_handler as xh

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _libro_cliente(ruta):
    """Excel heterogéneo de un cliente: título combinado, fila vacía, encabezados en
    la fila 3 empezando en la columna B, subencabezado y columnas en otro orden."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Pedido"
    ws["A1"] = "HOSPITAL SAN RAFAEL · SOLICITUD DE COTIZACIÓN"
    ws.merge_cells("A1:F1")
    #        A     B               C            D         E              F
    ws.append([])
    ws.append([None, "Descripción", "Laboratorio", "Código CUM", "Reg. Sanitario", "Cantidad"])
    ws.append([None, "(nombre genérico)", None, "(expediente)", None, "(unidades)"])   # subencabezado
    ws.append([None, "ACETAMINOFEN 500 MG TAB", "GENFAR", "123-1", "INVIMA 2015M-001", 200])
    ws.append([None, "LOSARTAN 50 MG", "MK", "456-01", None, 60])
    ws.append([])
    ws.append([None, "ENOXAPARINA 40 MG", "SANOFI", None, "2019M-0099", 3])
    for r, fila in ((9, ["AMOXICILINA 500 CAJA", None, "777-1", None, 5]),
                    (10, ["AMPICILINA 1G", None, "888-1", None, 10])):
        for j, v in enumerate(fila, start=2):
            if v is not None:
                ws.cell(row=r, column=j, value=v)
    ws["C9"] = "Cajas"   # celda combinada vertical: la unidad aplica a 2 filas
    ws.merge_cells("C9:C10")
    otra = wb.create_sheet("Notas")
    otra.append(["Notas internas del cliente"])
    wb.save(ruta)
    return ruta


ESPERADO = [
    ["ACETAMINOFEN 500 MG TAB", "123-1", "INVIMA 2015M-001", "200", ""],
    ["LOSARTAN 50 MG", "456-01", "", "60", ""],
    ["ENOXAPARINA 40 MG", "", "2019M-0099", "3", ""],
]


def test_celdas_combinadas_se_resuelven_como_excel():
    matriz = [["TITULO", None, None], [None, "x", None], ["a", None, "c"]]
    rangos = [(0, 0, 0, 2), (1, 2, 1, 1)]   # A1:C1 y B2:B3
    assert xh.obtener_valor_celda(matriz, rangos, 0, 2) == "TITULO"
    assert xh.obtener_valor_celda(matriz, rangos, 2, 1) == "x"
    assert xh.obtener_valor_celda(matriz, rangos, 2, 2) == "c"
    resuelta = xh.resolver_combinadas([list(f) for f in matriz], rangos)
    assert resuelta == [["TITULO", "TITULO", "TITULO"], [None, "x", None], ["a", "x", "c"]]


def test_extraccion_con_encabezados_desplazados(tmp_path):
    libro = xh.LibroCrudo(_libro_cliente(tmp_path / "cliente.xlsx"))
    assert libro.hojas == ["Pedido", "Notas"]
    raw = libro.hoja("Pedido")
    # Título combinado A1:F1 resuelto en todas sus celdas; C9:C10 vertical también
    assert raw.iat[0, 5] == raw.iat[0, 0]
    assert raw.iat[9, 2] == "Cajas"

    fila_enc, mapeo = xh.detectar_encabezado(raw, COLUMNAS_CLIENTE)
    assert fila_enc == 2                                     # fila 3 del archivo
    assert mapeo == {C_DESC: 1, CUM: 3, INVIMA: 4, C_CANT: 5}  # B, D, E, F
    assert xh.letra_columna(3) == "D" and xh.letra_columna(26) == "AA"

    # Inicia en la fila 5 (base 0: 4) para saltar el subencabezado; las filas vacías se descartan
    df = xh.extraer_mapeado(raw, COLUMNAS_CLIENTE, mapeo, fila_inicio=4)
    assert list(df.columns) == COLUMNAS_CLIENTE
    assert df.head(3).values.tolist() == ESPERADO
    assert len(df) == 5
    # Mapeo manual: la columna C (laboratorio / unidad combinada) como TIPO UNIDAD
    df = xh.extraer_mapeado(raw, COLUMNAS_CLIENTE, {**mapeo, C_TIPO: 2}, fila_inicio=4)
    assert df[C_TIPO].tolist()[-2:] == ["Cajas", "Cajas"]
    # Rango acotado
    assert len(xh.extraer_mapeado(raw, COLUMNAS_CLIENTE, mapeo, 4, 6)) == 2


def test_csv_con_titulo_y_encabezado_en_fila_3(tmp_path):
    ruta = tmp_path / "pedido.csv"
    ruta.write_text("PEDIDO CLINICA NORTE;;;\n;;;\nProducto;Cant;CUM;Unidad\n"
                    "IBUPROFENO 400;30;999-1;Unidad\n", encoding="utf-8")
    raw = xh.LibroCrudo(ruta).hoja()
    fila, mapeo = xh.detectar_encabezado(raw, COLUMNAS_CLIENTE)
    assert fila == 2 and mapeo[C_CANT] == 1 and mapeo[C_TIPO] == 3
    df = xh.extraer_mapeado(raw, COLUMNAS_CLIENTE, mapeo, fila + 1)
    assert df.values.tolist() == [["IBUPROFENO 400", "999-1", "", "30", "Unidad"]]


def test_leer_archivo_sigue_funcionando_con_combinadas(tmp_path):
    df = xh.leer_archivo(_libro_cliente(tmp_path / "c.xlsx"), COLUMNAS_CLIENTE)
    # Sin el diálogo, el subencabezado entra como fila de datos (por eso existe el mapeo interactivo)
    assert df.iloc[1].tolist()[:3] == ESPERADO[0][:3]


# --------------------------------------------------------------- diálogo
@pytest.fixture(scope="module")
def app():
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    from farmacruce.ui import theme
    a = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    theme.aplicar(a, theme.CLARO)
    return a


def test_dialogo_mapeo_interactivo(app, tmp_path):
    from PySide6.QtCore import Qt

    from farmacruce.ui.import_mapper_dialog import ImportMapperDialog

    libro = xh.LibroCrudo(_libro_cliente(tmp_path / "cliente.xlsx"))
    dlg = ImportMapperDialog(libro, COLUMNAS_CLIENTE, "la Solicitud del Cliente", {C_CANT})
    # Autodetección: encabezados en la fila 3, datos desde la 4
    assert dlg.spin_enc.value() == 3 and dlg.spin_ini.value() == 4
    assert dlg.mapeo == {C_DESC: 1, CUM: 3, INVIMA: 4, C_CANT: 5, C_TIPO: None}
    assert dlg.cmb_hoja.isVisibleTo(dlg) and dlg.cmb_hoja.count() == 2
    assert dlg.cmb_campo[CUM].currentText() == "Col D · Código CUM"
    # Clic derecho -> "Iniciar datos desde aquí" (fila 5) salta el subencabezado
    dlg.set_fila_inicio(4)
    assert dlg.datos_mapeados().head(3).values.tolist() == ESPERADO
    # Campo activo + clic en el encabezado de la columna C -> TIPO UNIDAD
    dlg.btn_campo[C_TIPO].setChecked(True)
    dlg._clic_columna(2)
    assert dlg.mapeo[C_TIPO] == 2 and dlg.modelo.campo_de_col[2] == C_TIPO
    assert 2 in dlg.encabezado.mapeadas
    assert dlg.modelo.headerData(2, Qt.Orientation.Horizontal) == "C  →  " + C_TIPO
    # Una columna alimenta un solo campo: asignar D a DESCRIPCION la quita de CUM
    dlg.asignar(C_DESC, 3)
    assert dlg.mapeo[CUM] is None and dlg.mapeo[C_DESC] == 3
    dlg.asignar(C_DESC, 1)
    dlg.asignar(CUM, 3)
    # Sin CANTIDAD (obligatoria) no se puede importar
    dlg.asignar(C_CANT, None)
    assert not dlg.btn_importar.isEnabled() and C_CANT in dlg.lbl_resumen.text()
    dlg.asignar(C_CANT, 5)
    assert dlg.btn_importar.isEnabled()
    dlg._importar()
    res = dlg.resultado()
    # La columna C quedó mapeada a TIPO UNIDAD: viaja tal cual, alineada en su campo
    assert res is not None and res.iloc[0].tolist() == ESPERADO[0][:4] + ["GENFAR"]
    assert res[C_TIPO].tolist()[-2:] == ["Cajas", "Cajas"]
    # Cambiar de hoja recarga la vista previa
    dlg.cmb_hoja.setCurrentText("Notas")
    assert dlg.modelo.rowCount() == 1 and not dlg.btn_importar.isEnabled()
    dlg.close()


def test_dialogo_responsivo(app, tmp_path):
    from PySide6.QtGui import QGuiApplication

    from farmacruce.ui.import_mapper_dialog import ImportMapperDialog
    dlg = ImportMapperDialog(xh.LibroCrudo(_libro_cliente(tmp_path / "c.xlsx")), COLUMNAS_CLIENTE)
    util = QGuiApplication.primaryScreen().availableGeometry()
    assert dlg.width() <= util.width() and dlg.height() <= util.height()
    dlg.close()
