"""Diálogo modal de previsualización y mapeo interactivo de columnas al importar.

Flujo: el usuario elige la hoja, revisa las filas crudas (números de fila y
letras de columna como en Excel), ajusta la fila de encabezados y la fila de
inicio de datos (spinbox o clic derecho sobre una fila) y asigna cada campo
destino a una columna del archivo: con el desplegable del campo o eligiendo el
campo y haciendo clic en el encabezado de la columna en la vista previa.
"""
from __future__ import annotations

import pandas as pd
from PySide6.QtCore import QAbstractTableModel, QModelIndex, QRect, Qt, Signal
from PySide6.QtGui import QAction, QColor, QGuiApplication, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QHeaderView,
    QLabel, QMenu, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QSplitter, QTableView,
    QVBoxLayout,
)

from farmacruce.core import native
from farmacruce.core.schema import CUM
from farmacruce.io.excel_handler import (
    LibroCrudo, detectar_encabezado, extraer_mapeado, letra_columna, mapear_fila_encabezado,
)
from farmacruce.ui import theme
from farmacruce.ui.panels import boton, etiqueta

FILAS_PREVIA = 50


def _texto(v) -> str:
    return native.as_text(v)


# =========================================================================== #
class ModeloPrevia(QAbstractTableModel):
    """Filas crudas del archivo; resalta encabezado, filas omitidas y columnas mapeadas."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._raw = pd.DataFrame()
        self._n = 0
        self.fila_enc: int | None = None   # base 0
        self.fila_ini = 0                  # base 0
        self.campo_de_col: dict[int, str] = {}

    def set_datos(self, raw: pd.DataFrame, filas: int) -> None:
        self.beginResetModel()
        self._raw = raw
        self._n = min(filas, len(raw))
        self.endResetModel()

    def refrescar(self) -> None:
        if self._n and self._raw.shape[1]:
            self.dataChanged.emit(self.index(0, 0), self.index(self._n - 1, self._raw.shape[1] - 1))
        self.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, max(0, self._raw.shape[1] - 1))
        self.headerDataChanged.emit(Qt.Orientation.Vertical, 0, max(0, self._n - 1))

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else self._n

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else self._raw.shape[1]

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole:
            if orientation == Qt.Orientation.Horizontal:
                campo = self.campo_de_col.get(section)
                return f"{letra_columna(section)}  →  {campo}" if campo else letra_columna(section)
            marca = " ▸" if section == self.fila_enc else ""
            return f"{section + 1}{marca}"
        if role == Qt.ItemDataRole.ToolTipRole and orientation == Qt.Orientation.Horizontal:
            campo = self.campo_de_col.get(section)
            return (f"Columna {letra_columna(section)} → {campo}" if campo
                    else f"Columna {letra_columna(section)} · clic para asignarla al campo activo")
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        r, c = index.row(), index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return _texto(self._raw.iat[r, c])
        mapeada = c in self.campo_de_col
        es_enc = r == self.fila_enc
        omitida = r < self.fila_ini and not es_enc
        if role == Qt.ItemDataRole.BackgroundRole:
            if es_enc:
                return theme.color("header_bg")
            if mapeada and not omitida:
                return theme.color("win_bg")
            return None
        if role == Qt.ItemDataRole.ForegroundRole:
            if omitida:
                return theme.color("muted")
            if mapeada or es_enc:
                return theme.color("win_text") if mapeada and not es_enc else None
            return None
        if role == Qt.ItemDataRole.FontRole and es_enc:
            return theme.fuente_ui(10, negrita=True)
        return None


class EncabezadoMapeo(QHeaderView):
    """Encabezado horizontal que marca con una barra esmeralda las columnas mapeadas."""

    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.mapeadas: set[int] = set()
        self.setSectionsClickable(True)
        self.setHighlightSections(False)

    def paintSection(self, painter: QPainter, rect: QRect, logical: int) -> None:
        painter.save()
        super().paintSection(painter, rect, logical)
        painter.restore()
        if logical in self.mapeadas:
            painter.fillRect(QRect(rect.left(), rect.bottom() - 2, rect.width(), 3), QColor(theme.actual().accent))


# =========================================================================== #
class ImportMapperDialog(QDialog):
    """Previsualiza un archivo y devuelve sus datos alineados a ``columnas``."""

    mapeo_cambiado = Signal()

    def __init__(self, libro: LibroCrudo, columnas: list[str], destino: str = "",
                 requeridos: set[str] | None = None, parent=None):
        super().__init__(parent)
        self.libro = libro
        self.columnas = list(columnas)
        self.requeridos = set(requeridos or ())
        self.raw = pd.DataFrame()
        self.mapeo: dict[str, int | None] = {c: None for c in self.columnas}
        self._manual: set[str] = set()
        self._resultado: pd.DataFrame | None = None
        self._sincronizando = False

        self.setWindowTitle("Importar archivo")
        self.setModal(True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 12)
        lay.setSpacing(10)

        cab = QVBoxLayout()
        cab.setSpacing(0)
        cab.addWidget(etiqueta(f"Importar «{libro.ruta.name}»" + (f" en {destino}" if destino else ""),
                               nombre="SectionTitle"))
        cab.addWidget(etiqueta("Revise la vista previa, indique dónde están los encabezados y los datos, y "
                               "asigne cada campo a una columna del archivo.", muted=True))
        lay.addLayout(cab)

        # ---- Controles: hoja, fila de encabezados, fila de inicio
        fila = QHBoxLayout()
        fila.setSpacing(8)
        self.lbl_hoja = etiqueta("Hoja", muted=True)
        self.cmb_hoja = QComboBox()
        self.cmb_hoja.addItems(libro.hojas)
        self.cmb_hoja.currentTextChanged.connect(self._cargar_hoja)
        multiple = len(libro.hojas) > 1
        self.lbl_hoja.setVisible(multiple)
        self.cmb_hoja.setVisible(multiple)
        fila.addWidget(self.lbl_hoja)
        fila.addWidget(self.cmb_hoja)
        fila.addSpacing(8)
        fila.addWidget(etiqueta("Fila de encabezados", muted=True))
        self.spin_enc = QSpinBox()
        self.spin_enc.setSpecialValueText("Sin encabezado")
        self.spin_enc.setToolTip("Fila del archivo con los títulos de columna (0 = el archivo no tiene encabezados)")
        self.spin_enc.valueChanged.connect(self._enc_cambiado)
        fila.addWidget(self.spin_enc)
        fila.addWidget(etiqueta("Iniciar importación desde fila", muted=True))
        self.spin_ini = QSpinBox()
        self.spin_ini.setMinimum(1)
        self.spin_ini.setToolTip("Primera fila con datos (para saltar filas vacías o subencabezados)")
        self.spin_ini.valueChanged.connect(self._ini_cambiado)
        fila.addWidget(self.spin_ini)
        for sp in (self.spin_enc, self.spin_ini):
            sp.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
            sp.setMinimumWidth(110)
        self.btn_auto = boton("Autodetectar", "ghost", "Vuelve a detectar encabezados y columnas")
        self.btn_auto.clicked.connect(lambda: self._autodetectar(forzar=True))
        fila.addWidget(self.btn_auto)
        fila.addStretch(1)
        lay.addLayout(fila)

        # ---- Cuerpo: campos destino | vista previa
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)

        campos = QFrame()
        campos.setProperty("card", True)
        cl = QVBoxLayout(campos)
        cl.setContentsMargins(12, 10, 12, 10)
        cl.setSpacing(8)
        cl.addWidget(etiqueta("Campos destino", nombre="SectionTitle"))
        ayuda = etiqueta("Elija un campo y haga clic en el encabezado de una columna de la vista previa, "
                         "o use el desplegable.", muted=True)
        ayuda.setWordWrap(True)
        cl.addWidget(ayuda)
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        self.grupo_campo = QButtonGroup(self)
        self.btn_campo: dict[str, QPushButton] = {}
        self.cmb_campo: dict[str, QComboBox] = {}
        for i, col in enumerate(self.columnas):
            texto = col + (" *" if col in self.requeridos else "")
            b = boton(texto, "pill", "Campo activo: el próximo clic en un encabezado de columna se le asigna")
            b.setCheckable(True)
            b.setProperty("campo", col)
            self.grupo_campo.addButton(b)
            self.btn_campo[col] = b
            cmb = QComboBox()
            cmb.setMinimumContentsLength(16)
            cmb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            cmb.currentIndexChanged.connect(lambda _, c=col: self._combo_cambiado(c))
            self.cmb_campo[col] = cmb
            grid.addWidget(b, i, 0)
            grid.addWidget(cmb, i, 1)
        grid.setColumnStretch(1, 1)
        cl.addLayout(grid)
        if self.requeridos:
            cl.addWidget(etiqueta("* obligatorio", muted=True))
        cl.addStretch(1)
        self.btn_campo[self.columnas[0]].setChecked(True)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(campos)
        scroll.setMinimumWidth(300)
        split.addWidget(scroll)

        self.modelo = ModeloPrevia(self)
        self.vista = QTableView()
        self.encabezado = EncabezadoMapeo(self.vista)
        self.vista.setHorizontalHeader(self.encabezado)
        self.vista.setModel(self.modelo)
        self.vista.setWordWrap(False)
        self.vista.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.vista.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.vista.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.vista.verticalHeader().setDefaultSectionSize(24)
        self.vista.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.encabezado.setDefaultSectionSize(150)
        self.encabezado.sectionClicked.connect(self._clic_columna)
        self.encabezado.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.encabezado.customContextMenuRequested.connect(self._menu_columna)
        self.vista.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.vista.customContextMenuRequested.connect(
            lambda pos: self._menu_fila(self.vista.indexAt(pos).row(), self.vista.viewport().mapToGlobal(pos)))
        vh = self.vista.verticalHeader()
        vh.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        vh.customContextMenuRequested.connect(
            lambda pos: self._menu_fila(vh.logicalIndexAt(pos), vh.mapToGlobal(pos)))
        split.addWidget(self.vista)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([330, 900])
        lay.addWidget(split, 1)

        # ---- Pie
        pie = QHBoxLayout()
        self.lbl_resumen = etiqueta("", muted=True)
        self.lbl_resumen.setWordWrap(True)
        self.lbl_resumen.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        pie.addWidget(self.lbl_resumen, 1)
        self.btn_cancelar = boton("Cancelar")
        self.btn_importar = boton("Importar Datos Mapeados", "primary")
        self.btn_cancelar.clicked.connect(self.reject)
        self.btn_importar.clicked.connect(self._importar)
        pie.addWidget(self.btn_cancelar)
        pie.addWidget(self.btn_importar)
        lay.addLayout(pie)

        self._ajustar_a_pantalla()
        self._cargar_hoja(self.cmb_hoja.currentText())

    # ------------------------------------------------------------ geometría
    def _ajustar_a_pantalla(self) -> None:
        pantalla = (self.parent().screen() if self.parent() is not None else None) or \
            QGuiApplication.primaryScreen()
        if pantalla is None:
            self.resize(1100, 680)
            return
        util = pantalla.availableGeometry()
        self.setMinimumSize(min(760, util.width() - 40), min(480, util.height() - 60))
        self.resize(min(int(util.width() * 0.85), 1500), min(int(util.height() * 0.85), 950))

    # ------------------------------------------------------------ hoja / filas
    def _cargar_hoja(self, nombre: str) -> None:
        QGuiApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.raw = self.libro.hoja(nombre)
        except Exception as e:  # noqa: BLE001 - se informa al usuario
            QGuiApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "Importar", f"No se pudo leer la hoja «{nombre}»:\n{e}")
            self.raw = pd.DataFrame()
        else:
            QGuiApplication.restoreOverrideCursor()
        n = len(self.raw)
        self._sincronizando = True
        self.spin_enc.setRange(0, max(n, 1))
        self.spin_ini.setRange(1, max(n, 1))
        self._sincronizando = False
        self._manual.clear()
        self._autodetectar(forzar=True)

    def _autodetectar(self, forzar: bool = False) -> None:
        fila_enc, mapa = (detectar_encabezado(self.raw, self.columnas) if not self.raw.empty else (None, {}))
        if forzar:
            self._manual.clear()
        self._sincronizando = True
        self.spin_enc.setValue(0 if fila_enc is None else fila_enc + 1)
        self.spin_ini.setValue(1 if fila_enc is None else fila_enc + 2)
        self._sincronizando = False
        self.mapeo = {c: mapa.get(c) for c in self.columnas}
        self._aplicar_filas()

    def _fila_enc(self) -> int | None:
        v = self.spin_enc.value()
        return None if v == 0 else v - 1

    def _enc_cambiado(self, _=None) -> None:
        if self._sincronizando:
            return
        enc = self._fila_enc()
        self._sincronizando = True
        self.spin_ini.setValue(1 if enc is None else min(enc + 2, self.spin_ini.maximum()))
        self._sincronizando = False
        # Re-mapea por los títulos de la nueva fila los campos que el usuario no fijó a mano.
        if enc is not None and enc < len(self.raw):
            auto = {col: i for i, col in mapear_fila_encabezado(self.raw.iloc[enc].tolist(), self.columnas).items()}
            for col in self.columnas:
                if col not in self._manual:
                    self.mapeo[col] = auto.get(col)
        self._aplicar_filas()

    def _ini_cambiado(self, _=None) -> None:
        if not self._sincronizando:
            self._aplicar_filas()

    def set_fila_encabezado(self, fila: int | None) -> None:
        """Fila base 0 (None = sin encabezado)."""
        self.spin_enc.setValue(0 if fila is None else fila + 1)

    def set_fila_inicio(self, fila: int) -> None:
        self.spin_ini.setValue(fila + 1)

    def _aplicar_filas(self) -> None:
        enc = self._fila_enc()
        ini = self.spin_ini.value() - 1
        self.modelo.fila_enc, self.modelo.fila_ini = enc, ini
        visibles = max(FILAS_PREVIA, ini + 15, (enc or 0) + 15)
        if self.modelo.rowCount() != min(visibles, len(self.raw)) or self.modelo._raw is not self.raw:
            self.modelo.set_datos(self.raw, visibles)
        self._reconstruir_combos()
        self._actualizar_mapeo_visual()

    # ------------------------------------------------------------ mapeo
    def _etiqueta_columna(self, i: int) -> str:
        enc = self._fila_enc()
        titulo = ""
        if enc is not None and enc < len(self.raw):
            titulo = _texto(self.raw.iat[enc, i])
        if not titulo:  # sin encabezado: muestra un ejemplo de la primera fila de datos
            ini = self.spin_ini.value() - 1
            ejemplo = next((_texto(v) for v in self.raw.iloc[ini:ini + 5, i] if _texto(v)), "")
            titulo = f"ej. {ejemplo}" if ejemplo else "(vacía)"
        titulo = titulo if len(titulo) <= 28 else titulo[:27] + "…"
        return f"Col {letra_columna(i)} · {titulo}"

    def _reconstruir_combos(self) -> None:
        self._sincronizando = True
        etiquetas = [self._etiqueta_columna(i) for i in range(self.raw.shape[1])]
        for col, cmb in self.cmb_campo.items():
            cmb.blockSignals(True)
            cmb.clear()
            cmb.addItem("No incluir", None)
            for i, et in enumerate(etiquetas):
                cmb.addItem(et, i)
            actual = self.mapeo.get(col)
            cmb.setCurrentIndex(0 if actual is None else actual + 1)
            cmb.blockSignals(False)
        self._sincronizando = False

    def asignar(self, campo: str, columna: int | None, manual: bool = True) -> None:
        """Asigna ``columna`` (base 0, None = no incluir) a ``campo``. Una columna
        del archivo alimenta un solo campo: se quita de cualquier otro."""
        if columna is not None:
            for otro, i in self.mapeo.items():
                if otro != campo and i == columna:
                    self.mapeo[otro] = None
                    if manual:
                        self._manual.add(otro)
        self.mapeo[campo] = columna
        if manual:
            self._manual.add(campo)
        for col, cmb in self.cmb_campo.items():
            cmb.blockSignals(True)
            i = self.mapeo[col]
            cmb.setCurrentIndex(0 if i is None else i + 1)
            cmb.blockSignals(False)
        self._actualizar_mapeo_visual()

    def _combo_cambiado(self, campo: str) -> None:
        if self._sincronizando:
            return
        self.asignar(campo, self.cmb_campo[campo].currentData())

    def _campo_activo(self) -> str | None:
        b = self.grupo_campo.checkedButton()
        return b.property("campo") if b is not None else None

    def _clic_columna(self, columna: int) -> None:
        campo = self._campo_activo()
        if campo is None:
            return
        self.asignar(campo, columna)
        # Avanza al siguiente campo sin asignar para mapear con clics seguidos.
        pendientes = [c for c in self.columnas if self.mapeo[c] is None]
        siguiente = next((c for c in self.columnas[self.columnas.index(campo) + 1:] if c in pendientes),
                         pendientes[0] if pendientes else None)
        if siguiente:
            self.btn_campo[siguiente].setChecked(True)

    def _menu_columna(self, pos) -> None:
        columna = self.encabezado.logicalIndexAt(pos)
        if columna < 0:
            return
        menu = QMenu(self)
        menu.addSection(f"Columna {letra_columna(columna)}")
        for campo in self.columnas:
            act = QAction(f"Asignar a {campo}", menu)
            act.triggered.connect(lambda _=False, c=campo: self.asignar(c, columna))
            menu.addAction(act)
        if columna in self.modelo.campo_de_col:
            menu.addSeparator()
            act = QAction("No incluir esta columna", menu)
            act.triggered.connect(lambda: self.asignar(self.modelo.campo_de_col[columna], None))
            menu.addAction(act)
        menu.exec(self.encabezado.mapToGlobal(pos))

    def _menu_fila(self, fila: int, pos_global) -> None:
        if fila < 0:
            return
        menu = QMenu(self)
        a1 = QAction(f"Usar la fila {fila + 1} como encabezado", menu)
        a1.triggered.connect(lambda: self.set_fila_encabezado(fila))
        a2 = QAction(f"Iniciar datos desde la fila {fila + 1}", menu)
        a2.triggered.connect(lambda: self.set_fila_inicio(fila))
        menu.addAction(a1)
        menu.addAction(a2)
        menu.exec(pos_global)

    def _actualizar_mapeo_visual(self) -> None:
        self.modelo.campo_de_col = {i: c for c, i in self.mapeo.items() if i is not None}
        self.encabezado.mapeadas = set(self.modelo.campo_de_col)
        self.modelo.refrescar()
        self.encabezado.viewport().update()
        for col, b in self.btn_campo.items():
            i = self.mapeo[col]
            b.setToolTip(f"{col} ← columna {letra_columna(i)}" if i is not None else f"{col}: sin asignar")
        self._actualizar_resumen()
        self.mapeo_cambiado.emit()

    def _actualizar_resumen(self) -> None:
        cols = [i for i in self.mapeo.values() if i is not None]
        ini = self.spin_ini.value() - 1
        if cols and not self.raw.empty:
            n = int(self.raw.iloc[ini:, cols].notna().any(axis=1).sum())
        else:
            n = 0
        faltan = self._faltantes()
        texto = (f"Se importarán {n:,} filas con datos (desde la fila {ini + 1}) · "
                 f"{len(cols)} de {len(self.columnas)} campos asignados.").replace(",", ".")
        if faltan:
            texto += f"  Falta asignar: {', '.join(faltan)}."
        self.lbl_resumen.setText(texto)
        self.btn_importar.setEnabled(not faltan and n > 0)

    def _faltantes(self) -> list[str]:
        faltan = [c for c in self.columnas if c in self.requeridos and self.mapeo.get(c) is None]
        identificadores = [self.columnas[0], CUM]
        if all(self.mapeo.get(c) is None for c in identificadores if c in self.mapeo):
            faltan.insert(0, f"{self.columnas[0]} o {CUM}")
        return faltan

    # ------------------------------------------------------------ resultado
    def _importar(self) -> None:
        self._resultado = self.datos_mapeados()
        if self._resultado.empty:
            QMessageBox.information(self, "Importar", "No hay filas con datos en el rango elegido.")
            return
        self.accept()

    def datos_mapeados(self) -> pd.DataFrame:
        return extraer_mapeado(self.raw, self.columnas, self.mapeo, self.spin_ini.value() - 1)

    def resultado(self) -> pd.DataFrame | None:
        return self._resultado
