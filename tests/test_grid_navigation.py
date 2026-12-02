"""Navegación y selección tipo Excel en la grilla (Ctrl/Cmd + Flechas, Shift, Espacio, Ctrl+A, Supr)."""
import os

import pytest

from farmacruce.ui.grid import rect_desde_ancla, salto_excel, ultima_celda_con_datos

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

#            0  1  2  3  4  5  6  7  8  9 10 11
LINEA = [1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 1, 1] + [0] * 8   # 20 celdas


def salto(pos, paso, linea=LINEA):
    return salto_excel(lambda i: bool(linea[i]), pos, paso, len(linea))


# --------------------------------------------------------------- lógica pura
def test_ctrl_abajo_recorre_bloques_como_excel():
    assert salto(0, 1) == 4          # dentro del bloque -> última celda con datos consecutiva
    assert salto(2, 1) == 4
    assert salto(4, 1) == 10         # fin de bloque, la siguiente vacía -> próxima con datos
    assert salto(10, 1) == 11
    assert salto(11, 1) == 19        # no hay más datos -> final de la tabla
    assert salto(19, 1) == 19        # ya en el borde: no se mueve
    assert salto(6, 1) == 10         # desde una vacía -> próxima con datos


def test_ctrl_arriba_y_laterales():
    assert salto(19, -1) == 11       # desde vacía -> primera con datos hacia arriba
    assert salto(11, -1) == 10
    assert salto(10, -1) == 4
    assert salto(4, -1) == 0         # inicio del bloque
    assert salto(0, -1) == 0
    assert salto(7, -1) == 4
    vacia = [0] * 6
    assert salto(2, -1, vacia) == 0 and salto(2, 1, vacia) == 5   # sin datos -> extremos
    fila = [1, 0, 0, 1, 1]
    assert salto(0, 1, fila) == 3 and salto(3, 1, fila) == 4 and salto(4, -1, fila) == 3


def test_rect_desde_ancla_y_ultima_celda():
    assert rect_desde_ancla((5, 3), (1, 0)) == (1, 0, 5, 3)
    assert rect_desde_ancla((0, 0), (4, 0)) == (0, 0, 4, 0)
    cols = [["a", "b", "", ""], ["", "", "x", ""], ["", "", "", ""]]
    assert ultima_celda_con_datos(cols) == (2, 1)
    assert ultima_celda_con_datos([["", " "], [""]]) == (0, 0)


# --------------------------------------------------------------- con teclado real
@pytest.fixture
def vista():
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    from farmacruce.ui import theme
    from farmacruce.ui.grid import ExcelGridView, GridModel
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    theme.aplicar(app, theme.CLARO)
    m = GridModel()
    filas = [["x"] * 3 + ["", ""] if (i < 5 or 10 <= i <= 12) else [""] * 5 for i in range(13)]
    m.pegar_filas(0, 0, filas)                 # col 0-2 con datos en 0-4 y 10-12
    v = ExcelGridView(m)
    v.resize(800, 600)
    v.show()
    v.setCurrentIndex(m.index(0, 0))
    yield v
    v.close()


def tecla(v, key, *mods):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    mod = Qt.KeyboardModifier.NoModifier
    for x in mods:
        mod |= x
    QTest.keyClick(v, key, mod)


def pos(v):
    c = v.currentIndex()
    return c.row(), c.column()


def test_ctrl_flechas_en_la_grilla(vista):
    from PySide6.QtCore import Qt
    K, CTRL = Qt.Key, Qt.KeyboardModifier.ControlModifier
    tecla(vista, K.Key_Down, CTRL)
    assert pos(vista) == (4, 0)
    tecla(vista, K.Key_Down, CTRL)
    assert pos(vista) == (10, 0)
    tecla(vista, K.Key_Down, CTRL)
    assert pos(vista) == (12, 0)
    tecla(vista, K.Key_Down, CTRL)
    assert pos(vista) == (vista.model().rowCount() - 1, 0)   # final de la tabla
    tecla(vista, K.Key_Up, CTRL)
    assert pos(vista) == (12, 0)
    tecla(vista, K.Key_Right, CTRL)
    assert pos(vista) == (12, 2)                              # fin del bloque en la fila
    tecla(vista, K.Key_Right, CTRL)
    assert pos(vista) == (12, 4)                              # extremo de la fila
    tecla(vista, K.Key_Home, CTRL)
    assert pos(vista) == (0, 0)
    tecla(vista, K.Key_End, CTRL)
    assert pos(vista) == (12, 2)                              # última fila y columna con datos


def test_ctrl_shift_flechas_selecciona_el_bloque(vista):
    from PySide6.QtCore import Qt
    K = Qt.Key
    CTRL, SHIFT = Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.ShiftModifier
    tecla(vista, K.Key_Down, CTRL, SHIFT)
    assert vista._rangos() == [(0, 0, 4, 0)] and pos(vista) == (4, 0)
    tecla(vista, K.Key_Right, CTRL, SHIFT)                    # combina: bloque A1:C5
    assert vista._rangos() == [(0, 0, 4, 2)]
    tecla(vista, K.Key_Down, CTRL, SHIFT)                     # sigue extendiendo hasta el próximo bloque
    assert vista._rangos() == [(0, 0, 10, 2)]
    tecla(vista, K.Key_Up, SHIFT)                             # Shift+Flecha contrae una fila
    assert vista._rangos() == [(0, 0, 9, 2)]
    tecla(vista, K.Key_Left, SHIFT)
    assert vista._rangos() == [(0, 0, 9, 1)]
    tecla(vista, K.Key_Down)                                  # flecha sola: colapsa la selección
    assert vista._rangos() == [(10, 1, 10, 1)]


def test_espacio_ctrl_a_y_supr(vista):
    from PySide6.QtCore import Qt
    K = Qt.Key
    CTRL, SHIFT = Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.ShiftModifier
    m = vista.model()
    n = m.rowCount()
    vista.mover_a(3, 1)
    tecla(vista, K.Key_Space, CTRL)
    assert vista._rangos() == [(0, 1, n - 1, 1)]               # columna completa
    tecla(vista, K.Key_Space, SHIFT)
    assert vista._rangos() == [(3, 0, 3, 4)]                   # fila completa
    tecla(vista, K.Key_A, CTRL)
    assert vista._rangos() == [(0, 0, 12, 2)]                  # rango con datos
    tecla(vista, K.Key_A, CTRL)
    assert vista._rangos() == [(0, 0, n - 1, 4)]               # segunda vez: toda la grilla
    # Supr limpia todo el bloque seleccionado en una sola operación de deshacer
    vista.mover_a(0, 0)
    tecla(vista, K.Key_Down, CTRL, SHIFT)
    tecla(vista, K.Key_Right, CTRL, SHIFT)
    tecla(vista, K.Key_Delete)
    assert all(m.store.get(r, c) == "" for r in range(5) for c in range(3))
    assert m.store.get(10, 0) == "x"
    m.deshacer()
    assert all(m.store.get(r, c) == "x" for r in range(5) for c in range(3))


def test_shift_clic_conserva_la_ancla(vista):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    m = vista.model()
    centro = lambda r, c: vista.visualRect(m.index(r, c)).center()  # noqa: E731
    QTest.mouseClick(vista.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, centro(1, 1))
    QTest.mouseClick(vista.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, centro(3, 2))
    tecla(vista, Qt.Key.Key_Down, Qt.KeyboardModifier.ShiftModifier)
    assert vista._rangos() == [(1, 1, 4, 2)]
