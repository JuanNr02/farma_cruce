"""Pruebas de humo de la UI (sin pantalla: plataforma offscreen de Qt)."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402

from farmacruce.core.price_engine import MODO_COMPLETO, Opcion, ejecutar_cruce  # noqa: E402
from farmacruce.ui import theme  # noqa: E402


@pytest.fixture(scope="module")
def app():
    a = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    a.setStyle("Fusion")
    theme.aplicar(a, theme.CLARO)
    return a


@pytest.fixture
def ventana(app):
    from farmacruce.ui.main_window import MainWindow
    w = MainWindow()
    yield w
    w.close()
    w.deleteLater()


def test_sin_selector_und_pres_y_botones_sin_foco(ventana):
    assert not hasattr(ventana, "cmb_precio")
    combos = ventana.findChildren(QtWidgets.QComboBox)
    textos = [c.itemText(i) for c in combos for i in range(c.count())]
    assert not any("precio unidad" in t.lower() or "precio presentación" in t.lower() for t in textos)
    botones = ventana.findChildren(QtWidgets.QPushButton)
    assert botones
    assert all(b.focusPolicy() == Qt.FocusPolicy.NoFocus for b in botones)
    assert "outline: none" in QtWidgets.QApplication.instance().styleSheet()


def test_ventana_cabe_en_el_area_util(ventana):
    util = QGuiApplication.primaryScreen().availableGeometry()
    assert ventana.width() <= util.width()
    assert ventana.height() <= util.height()
    assert ventana.minimumWidth() <= 1280 and ventana.minimumHeight() <= 720
    # La barra superior no impone su ancho a la ventana: se reacomoda en dos filas.
    assert ventana.barra.sizePolicy().horizontalPolicy() == QtWidgets.QSizePolicy.Policy.Ignored


def test_barra_superior_pasa_a_dos_filas_si_no_cabe(ventana):
    barra = ventana.barra
    ventana.resize(1024, 640)
    ventana.show()
    QtWidgets.QApplication.processEvents()
    if barra.width() < barra.ancho_una_fila():
        assert barra._lay.direction() == QtWidgets.QBoxLayout.Direction.TopToBottom
    ventana.resize(max(barra.ancho_una_fila() + 40, 1700), 900)
    QtWidgets.QApplication.processEvents()
    if barra.width() >= barra.ancho_una_fila():
        assert barra._lay.direction() == QtWidgets.QBoxLayout.Direction.LeftToRight


def test_resultados_resaltan_ganador_de_cada_metrica(app):
    import pandas as pd

    from farmacruce.core.schema import COLUMNAS
    from farmacruce.ui.results_model import ResultsModel

    base = pd.DataFrame([["AMOXICILINA 500MG", "1234-01", "", "100", "3000"]], columns=COLUMNAS)
    a = pd.DataFrame([["AMOXICILINA", "1234-01", "", "", "2500"]], columns=COLUMNAS)
    b = pd.DataFrame([["AMOXICILINA", "1234-01", "", "90", "3200"]], columns=COLUMNAS)
    res = ejecutar_cruce([Opcion("A", "Proveedor", a), Opcion("B", "Proveedor", b)], base=base, modo=MODO_COMPLETO)
    m = ResultsModel()
    m.set_resultado(res)
    cols = list(res.tabla.columns)
    verde = theme.color("win_bg")
    for c in ("B · UND", "A · PRES", "MEJOR OPCIÓN UND", "MEJOR OPCIÓN PRES"):
        assert m.data(m.index(0, cols.index(c)), Qt.ItemDataRole.BackgroundRole) == verde, c
    for c in ("A · UND", "B · PRES"):
        assert m.data(m.index(0, cols.index(c)), Qt.ItemDataRole.BackgroundRole) is None, c
