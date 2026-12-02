"""Grilla editable estilo Excel simplificado.

``GridModel`` es un ``QAbstractTableModel`` delgado sobre ``GridStore`` (Rust o
Python): Qt solo pide las celdas visibles, así que 15.000+ filas no congelan la
UI. ``ExcelGridView`` agrega portapapeles TSV (bloques rectangulares desde/hacia
Excel), deshacer, insertar/eliminar filas y menú contextual.
"""
from __future__ import annotations

import sys
from collections import deque
from typing import Callable

import pandas as pd
from PySide6.QtCore import QAbstractTableModel, QItemSelection, QItemSelectionModel, QModelIndex, Qt, Signal
from PySide6.QtGui import QAction, QColor, QKeySequence, QPainter, QPen
from PySide6.QtWidgets import QAbstractItemView, QApplication, QHeaderView, QMenu, QTableView

from farmacruce.core import native
from farmacruce.core.quote_engine import tipo_reconocido
from farmacruce.core.schema import C_TIPO, COLS_CODIGO, COLS_NUMERICAS, COLUMNAS, CUM
from farmacruce.io.excel_handler import mapear_fila_encabezado
from farmacruce.ui import theme

FILAS_INICIALES = 60
FILAS_COLA = 25  # filas vacías que siempre quedan al final para seguir pegando


def _cop(v: float) -> str:
    s = f"{v:,.2f}"
    return "$ " + s.replace(",", "§").replace(".", ",").replace("§", ".")


class GridModel(QAbstractTableModel):
    datos_cambiados = Signal()

    def __init__(self, columnas: list[str] | None = None, parent=None):
        super().__init__(parent)
        self.columnas = list(columnas or COLUMNAS)
        self.store = native.GridStore(len(self.columnas))
        self.store.insert_rows(0, FILAS_INICIALES)
        self._undo: deque[list[list[str]]] = deque(maxlen=25)
        self._num = {i for i, c in enumerate(self.columnas) if c in COLS_NUMERICAS}
        self._cod = {i for i, c in enumerate(self.columnas) if c in COLS_CODIGO}
        self._cum = self.columnas.index(CUM) if CUM in self.columnas else -1
        self._tipo = self.columnas.index(C_TIPO) if C_TIPO in self.columnas else -1
        self._mono = theme.fuente_mono()
        self._alin_der = int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._alin_izq = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

    # ------------------------------------------------------------ Qt API
    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else self.store.row_count()

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.columnas)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        r, c = index.row(), index.column()
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole):
            return self.store.get(r, c)
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return self._alin_der if (c in self._num or c in self._cod) else self._alin_izq
        if role == Qt.ItemDataRole.FontRole and (c in self._num or c in self._cod):
            return self._mono
        if role == Qt.ItemDataRole.ForegroundRole:
            v = self.store.get(r, c)
            if v and c in self._num and native.parse_number(v) is None:
                return theme.color("neg")
            if v and c == self._cum and not native.normalize_cum(v):
                return theme.color("neg")
            if v and c == self._tipo and not tipo_reconocido(v):
                return theme.color("neg")
            return None
        if role == Qt.ItemDataRole.ToolTipRole:
            v = self.store.get(r, c)
            if not v:
                return None
            if c == self._cum:
                n = native.normalize_cum(v)
                return f"CUM normalizado: {n}" if n else "CUM no reconocible"
            if c in self._num:
                p = native.parse_number(v)
                if self.columnas[c].startswith("PRECIO"):
                    return f"Valor leído: {_cop(p)}" if p is not None else "Precio no reconocible"
                return f"Número leído: {p:g}" if p is not None else "Número no reconocible"
            if c == self._tipo:
                return ("Tipo de unidad reconocido" if tipo_reconocido(v)
                        else "Use «Unidad», «Presentación» o deje vacío para autodetectar")
        return None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole:
            if orientation == Qt.Orientation.Horizontal:
                return self.columnas[section]
            return str(section + 1)
        if role == Qt.ItemDataRole.TextAlignmentRole and orientation == Qt.Orientation.Vertical:
            return self._alin_der
        return None

    def flags(self, index):
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEditable

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if role != Qt.ItemDataRole.EditRole or not index.isValid():
            return False
        texto = "" if value is None else str(value)
        if texto == self.store.get(index.row(), index.column()):
            return False
        self.snapshot()
        self.store.set(index.row(), index.column(), texto)
        self.dataChanged.emit(index, index)
        self._asegurar_cola()
        self.datos_cambiados.emit()
        return True

    # ------------------------------------------------------------ operaciones
    def snapshot(self) -> None:
        self._undo.append(self.store.to_rows())

    def puede_deshacer(self) -> bool:
        return bool(self._undo)

    def deshacer(self) -> None:
        if not self._undo:
            return
        filas = self._undo.pop()
        self.beginResetModel()
        self.store.set_rows(filas)
        self.endResetModel()
        self.datos_cambiados.emit()

    def _asegurar_cola(self) -> None:
        n = self.store.row_count()
        ultimas_vacias = 0
        for r in range(n - 1, max(-1, n - FILAS_COLA - 1), -1):
            if any(self.store.get(r, c) for c in range(len(self.columnas))):
                break
            ultimas_vacias += 1
        faltan = FILAS_COLA - ultimas_vacias
        if faltan > 0:
            self.beginInsertRows(QModelIndex(), n, n + faltan - 1)
            self.store.insert_rows(n, faltan)
            self.endInsertRows()

    def pegar_filas(self, fila: int, col: int, filas: list[list[str]]) -> tuple[int, int]:
        if not filas:
            return (0, 0)
        self.snapshot()
        necesarias = fila + len(filas) - self.store.row_count()
        if necesarias > 0:
            n = self.store.row_count()
            self.beginInsertRows(QModelIndex(), n, n + necesarias - 1)
            self.store.insert_rows(n, necesarias)
            self.endInsertRows()
        nr, nc = self.store.paste_rows(fila, col, filas)
        if nr and nc:
            self.dataChanged.emit(self.index(fila, col), self.index(fila + nr - 1, col + nc - 1))
        self._asegurar_cola()
        self.datos_cambiados.emit()
        return nr, nc

    def rellenar(self, celdas: list[tuple[int, int]], valor: str) -> None:
        self.snapshot()
        for r, c in celdas:
            self.store.set(r, c, valor)
        if celdas:
            rs = [r for r, _ in celdas]
            cs = [c for _, c in celdas]
            self.dataChanged.emit(self.index(min(rs), min(cs)), self.index(max(rs), max(cs)))
        self.datos_cambiados.emit()

    def limpiar_bloque(self, r0: int, c0: int, r1: int, c1: int) -> None:
        self.snapshot()
        self.store.clear_block(r0, c0, r1, c1)
        self.dataChanged.emit(self.index(r0, c0), self.index(r1, c1))
        self.datos_cambiados.emit()

    def insertar_filas(self, en: int, cantidad: int = 1) -> None:
        self.snapshot()
        en = max(0, min(en, self.store.row_count()))
        self.beginInsertRows(QModelIndex(), en, en + cantidad - 1)
        self.store.insert_rows(en, cantidad)
        self.endInsertRows()
        self.datos_cambiados.emit()

    def eliminar_filas(self, filas: list[int]) -> None:
        if not filas:
            return
        self.snapshot()
        # Agrupa en rangos contiguos (de abajo hacia arriba) para borrar en bloque.
        rangos: list[list[int]] = []
        for r in sorted(set(filas), reverse=True):
            if rangos and rangos[-1][0] == r + 1:
                rangos[-1][0] = r
            else:
                rangos.append([r, r])
        for ini, fin in rangos:
            self.beginRemoveRows(QModelIndex(), ini, fin)
            self.store.remove_rows(ini, fin - ini + 1)
            self.endRemoveRows()
        self._asegurar_cola()
        self.datos_cambiados.emit()

    def limpiar_todo(self) -> None:
        self.snapshot()
        self.beginResetModel()
        self.store.set_rows([[""] * len(self.columnas) for _ in range(FILAS_INICIALES)])
        self.endResetModel()
        self.datos_cambiados.emit()

    def cargar_dataframe(self, df: pd.DataFrame) -> None:
        self.snapshot()
        filas = [[native.as_text(df.at[i, c]) if c in df.columns else "" for c in self.columnas]
                 for i in df.index]
        self.beginResetModel()
        self.store.set_rows(filas)
        self.endResetModel()
        self._asegurar_cola()
        self.datos_cambiados.emit()

    def a_dataframe(self) -> pd.DataFrame:
        filas = [f for f in self.store.to_rows() if any(v.strip() for v in f)]
        return pd.DataFrame(filas, columns=self.columnas)

    def filas_con_datos(self) -> int:
        return self.store.non_empty_count()

    def refrescar_tema(self) -> None:
        self._mono = theme.fuente_mono()
        if self.store.row_count():
            self.dataChanged.emit(self.index(0, 0), self.index(self.rowCount() - 1, self.columnCount() - 1))


# --------------------------------------------------------------------------- #
# Navegación tipo Excel (lógica pura, sin Qt: se prueba de forma aislada)
# --------------------------------------------------------------------------- #
def salto_excel(lleno: Callable[[int], bool], pos: int, paso: int, n: int) -> int:
    """Destino de Ctrl+Flecha en una línea (fila o columna) de ``n`` celdas.

    * Si la celda actual y la siguiente tienen datos: avanza hasta la última
      celda del bloque consecutivo con datos.
    * Si la actual o la siguiente están vacías: avanza hasta la próxima celda con
      datos; si no hay ninguna, hasta el extremo de la tabla.
    """
    sig = pos + paso
    if not 0 <= sig < n:
        return pos
    if lleno(pos) and lleno(sig):
        while 0 <= sig + paso < n and lleno(sig + paso):
            sig += paso
        return sig
    i = sig
    while 0 <= i < n:
        if lleno(i):
            return i
        i += paso
    return n - 1 if paso > 0 else 0


def rect_desde_ancla(ancla: tuple[int, int], activo: tuple[int, int]) -> tuple[int, int, int, int]:
    """Rectángulo (fila0, col0, fila1, col1) entre la celda ancla y la activa."""
    (ra, ca), (rb, cb) = ancla, activo
    return min(ra, rb), min(ca, cb), max(ra, rb), max(ca, cb)


def ultima_celda_con_datos(columnas: list[list[str]]) -> tuple[int, int]:
    """(última fila, última columna) con algún dato; (0, 0) si la grilla está vacía.
    ``columnas``: lista de columnas, cada una con el texto de todas sus filas."""
    ultima_fila, ultima_col = 0, 0
    for c, valores in enumerate(columnas):
        for r in range(len(valores) - 1, -1, -1):
            if valores[r].strip():
                ultima_fila = max(ultima_fila, r)
                ultima_col = max(ultima_col, c)
                break
    return ultima_fila, ultima_col


# Cmd en macOS llega como ControlModifier; también se acepta la tecla Control
# física (MetaModifier en macOS).
_MOD_SALTO = (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier
              if sys.platform == "darwin" else Qt.KeyboardModifier.ControlModifier)
_FLECHAS = {Qt.Key.Key_Up: (-1, 0), Qt.Key.Key_Down: (1, 0), Qt.Key.Key_Left: (0, -1), Qt.Key.Key_Right: (0, 1)}


class ExcelGridView(QTableView):
    """QTableView con comportamiento de hoja de cálculo."""

    def __init__(self, model: GridModel, parent=None):
        super().__init__(parent)
        self.setModel(model)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
            | QAbstractItemView.EditTrigger.AnyKeyPressed
        )
        self.setAlternatingRowColors(True)
        self.setWordWrap(False)
        self.setCornerButtonEnabled(True)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        vh = self.verticalHeader()
        vh.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        vh.setDefaultSectionSize(24)
        vh.setMinimumWidth(44)
        hh = self.horizontalHeader()
        hh.setHighlightSections(False)
        hh.setStretchLastSection(True)
        for c, nombre in enumerate(model.columnas):
            if c == 0:
                ancho = 420
            elif nombre == CUM:
                ancho = 120
            elif nombre in COLS_CODIGO:
                ancho = 190
            else:
                ancho = max(140, min(8 * len(nombre), 300))
            self.setColumnWidth(c, ancho)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._ancla: tuple[int, int] = (0, 0)   # celda fija de la selección (como en Excel)

    def grid(self) -> GridModel:
        return self.model()  # type: ignore[return-value]

    # ---------------------------------------------------------- selección
    def _rangos(self) -> list[tuple[int, int, int, int]]:
        """Bloques rectangulares seleccionados (fila0, col0, fila1, col1); O(bloques)."""
        return [(rg.top(), rg.left(), rg.bottom(), rg.right()) for rg in self.selectionModel().selection()]

    def _rect_seleccion(self) -> tuple[int, int, int, int] | None:
        rangos = self._rangos()
        if not rangos:
            cur = self.currentIndex()
            if not cur.isValid():
                return None
            return cur.row(), cur.column(), cur.row(), cur.column()
        return (min(r[0] for r in rangos), min(r[1] for r in rangos),
                max(r[2] for r in rangos), max(r[3] for r in rangos))

    def _filas_seleccionadas(self) -> list[int]:
        filas: set[int] = set()
        for r0, _, r1, _ in self._rangos():
            filas.update(range(r0, r1 + 1))
        return sorted(filas)

    # ---------------------------------------------------------- navegación Excel
    def _celda_actual(self) -> tuple[int, int]:
        cur = self.currentIndex()
        return (cur.row(), cur.column()) if cur.isValid() else (0, 0)

    def _ancla_valida(self) -> tuple[int, int]:
        """La ancla debe seguir dentro de la selección; si la selección cambió por
        otra vía (Tab, Enter, edición), la ancla pasa a ser la celda actual."""
        r, c = self._ancla
        m = self.grid()
        if not (0 <= r < m.rowCount() and 0 <= c < m.columnCount()) or \
                not self.selectionModel().isSelected(m.index(r, c)):
            self._ancla = self._celda_actual()
        return self._ancla

    def destino_salto(self, r: int, c: int, dr: int, dc: int) -> tuple[int, int]:
        m = self.grid()
        if dr:
            valores = m.store.column(c)
            return salto_excel(lambda i: bool(valores[i].strip()), r, dr, len(valores)), c
        n = m.columnCount()
        return r, salto_excel(lambda j: bool(m.store.get(r, j).strip()), c, dc, n)

    def ultima_celda(self) -> tuple[int, int]:
        m = self.grid()
        return ultima_celda_con_datos([m.store.column(c) for c in range(m.columnCount())])

    def mover_a(self, r: int, c: int, extender: bool = False) -> None:
        """Mueve la celda activa; con ``extender`` selecciona el rectángulo ancla→activa."""
        m = self.grid()
        r = max(0, min(r, m.rowCount() - 1))
        c = max(0, min(c, m.columnCount() - 1))
        idx = m.index(r, c)
        sm = self.selectionModel()
        if extender:
            r0, c0, r1, c1 = rect_desde_ancla(self._ancla_valida(), (r, c))
            sm.setCurrentIndex(idx, QItemSelectionModel.SelectionFlag.NoUpdate)
            sm.select(QItemSelection(m.index(r0, c0), m.index(r1, c1)),
                      QItemSelectionModel.SelectionFlag.ClearAndSelect)
        else:
            sm.setCurrentIndex(idx, QItemSelectionModel.SelectionFlag.ClearAndSelect)
            self._ancla = (r, c)
        self.scrollTo(idx)
        self.viewport().update()

    def seleccionar_bloque(self, r0: int, c0: int, r1: int, c1: int) -> None:
        m = self.grid()
        sm = self.selectionModel()
        sm.select(QItemSelection(m.index(r0, c0), m.index(r1, c1)), QItemSelectionModel.SelectionFlag.ClearAndSelect)
        self.viewport().update()

    def seleccionar_todo_excel(self) -> None:
        """Ctrl+A: primero el rango con datos; si ya está seleccionado, toda la grilla."""
        m = self.grid()
        ur, uc = self.ultima_celda()
        if self._rangos() == [(0, 0, ur, uc)] or m.filas_con_datos() == 0:
            self.seleccionar_bloque(0, 0, m.rowCount() - 1, m.columnCount() - 1)
        else:
            self.seleccionar_bloque(0, 0, ur, uc)
        self._ancla = (0, 0)

    def _teclado_excel(self, ev) -> bool:
        """Atajos de navegación/selección de Excel. True si se atendió la tecla."""
        mods = ev.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        ctrl = bool(mods & _MOD_SALTO)
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        if mods & Qt.KeyboardModifier.AltModifier:
            return False
        key = ev.key()
        r, c = self._celda_actual()
        m = self.grid()
        if key in _FLECHAS:
            dr, dc = _FLECHAS[key]
            if ctrl:
                destino = self.destino_salto(r, c, dr, dc)
            else:
                destino = (r + dr, c + dc)
            self.mover_a(*destino, extender=shift)
            return True
        if key in (Qt.Key.Key_Home, Qt.Key.Key_End):
            if ctrl:
                destino = (0, 0) if key == Qt.Key.Key_Home else self.ultima_celda()
            elif key == Qt.Key.Key_Home:
                destino = (r, 0)
            else:
                return False
            self.mover_a(*destino, extender=shift)
            return True
        if key == Qt.Key.Key_Space and ctrl != shift:
            if ctrl:   # Ctrl+Espacio: columna completa
                self.seleccionar_bloque(0, c, m.rowCount() - 1, c)
            else:      # Shift+Espacio: fila completa
                self.seleccionar_bloque(r, 0, r, m.columnCount() - 1)
            return True
        if key == Qt.Key.Key_A and ctrl and not shift:
            self.seleccionar_todo_excel()
            return True
        return False

    def mousePressEvent(self, ev):
        if not ev.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            idx = self.indexAt(ev.position().toPoint())
            if idx.isValid():
                self._ancla = (idx.row(), idx.column())
        super().mousePressEvent(ev)

    def paintEvent(self, ev):
        """Borde nítido de 2 px en color de acento alrededor de cada bloque
        seleccionado (sin el rectángulo de foco punteado del sistema)."""
        super().paintEvent(ev)
        rangos = self._rangos()
        if not rangos:
            return
        m = self.grid()
        p = QPainter(self.viewport())
        pen = QPen(QColor(theme.actual().accent))
        pen.setWidth(2)
        pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        visible = self.viewport().rect()
        for r0, c0, r1, c1 in rangos:
            rect = self.visualRect(m.index(r0, c0)).united(self.visualRect(m.index(r1, c1)))
            if rect.intersects(visible.adjusted(-4, -4, 4, 4)):
                p.drawRect(rect.adjusted(1, 1, -1, -1))
        p.end()

    # ---------------------------------------------------------- portapapeles
    def copiar(self, cortar: bool = False) -> None:
        rect = self._rect_seleccion()
        if not rect:
            return
        r0, c0, r1, c1 = rect
        QApplication.clipboard().setText(self.grid().store.copy_tsv(r0, c0, r1, c1))
        if cortar:
            self.grid().limpiar_bloque(r0, c0, r1, c1)

    def pegar(self) -> None:
        texto = QApplication.clipboard().text()
        if not texto:
            return
        filas = native.parse_tsv(texto)
        if not filas:
            return
        rect = self._rect_seleccion() or (0, 0, 0, 0)
        r0, c0, r1, c1 = rect
        modelo = self.grid()

        # Un solo valor sobre varias celdas seleccionadas: rellena la selección (como Excel).
        if len(filas) == 1 and len(filas[0]) == 1:
            celdas = [(i.row(), i.column()) for i in self.selectionModel().selectedIndexes()]
            if len(celdas) > 1:
                modelo.rellenar(celdas, filas[0][0])
                return

        # Si el bloque trae encabezados reconocibles, se descartan y se reordenan columnas.
        mapa = mapear_fila_encabezado(filas[0], modelo.columnas)
        if len(mapa) >= 2:
            filas = filas[1:]
            if c0 == 0:
                destino = {col: j for j, col in enumerate(modelo.columnas)}
                ancho = len(modelo.columnas)
                reordenadas = []
                for f in filas:
                    nueva = [""] * ancho
                    for i_src, col in mapa.items():
                        if i_src < len(f):
                            nueva[destino[col]] = f[i_src]
                    reordenadas.append(nueva)
                filas = reordenadas
        if not filas:
            return
        nr, nc = modelo.pegar_filas(r0, c0, filas)
        if nr and nc:
            sel = QItemSelection(modelo.index(r0, c0), modelo.index(r0 + nr - 1, c0 + nc - 1))
            self.selectionModel().select(sel, QItemSelectionModel.SelectionFlag.ClearAndSelect)

    def limpiar_seleccion(self) -> None:
        """Supr/Retroceso: vacía todas las celdas seleccionadas en UNA operación de deshacer."""
        rangos = self._rangos()
        if not rangos:
            return
        if len(rangos) == 1:
            self.grid().limpiar_bloque(*rangos[0])
            return
        celdas = [(r, c) for r0, c0, r1, c1 in rangos for r in range(r0, r1 + 1) for c in range(c0, c1 + 1)]
        self.grid().rellenar(celdas, "")

    # ---------------------------------------------------------- teclado / menú
    def keyPressEvent(self, ev):
        if self.state() != QAbstractItemView.State.EditingState:
            if ev.matches(QKeySequence.StandardKey.Copy):
                self.copiar()
                return
            if ev.matches(QKeySequence.StandardKey.Cut):
                self.copiar(cortar=True)
                return
            if ev.matches(QKeySequence.StandardKey.Paste):
                self.pegar()
                return
            if ev.matches(QKeySequence.StandardKey.Undo):
                self.grid().deshacer()
                return
            if ev.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
                self.limpiar_seleccion()
                return
            if self._teclado_excel(ev):
                return
        super().keyPressEvent(ev)

    def _menu(self, pos):
        menu = QMenu(self)
        fila = self.indexAt(pos).row()
        if fila < 0:
            fila = self.grid().rowCount()
        acciones = [
            ("Copiar", QKeySequence.StandardKey.Copy, self.copiar),
            ("Pegar", QKeySequence.StandardKey.Paste, self.pegar),
            ("Limpiar celdas", QKeySequence.StandardKey.Delete, self.limpiar_seleccion),
            None,
            ("Insertar fila arriba", None, lambda: self.grid().insertar_filas(fila, 1)),
            ("Insertar fila abajo", None, lambda: self.grid().insertar_filas(fila + 1, 1)),
            ("Eliminar filas seleccionadas", None, lambda: self.grid().eliminar_filas(self._filas_seleccionadas())),
            None,
            ("Deshacer", QKeySequence.StandardKey.Undo, self.grid().deshacer),
        ]
        for a in acciones:
            if a is None:
                menu.addSeparator()
                continue
            texto, atajo, fn = a
            act = QAction(texto, menu)
            if atajo is not None:
                act.setShortcut(QKeySequence(atajo))
            act.triggered.connect(fn)
            if texto == "Deshacer":
                act.setEnabled(self.grid().puede_deshacer())
            menu.addAction(act)
        menu.exec(self.viewport().mapToGlobal(pos))
