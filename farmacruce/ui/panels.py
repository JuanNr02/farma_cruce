"""Paneles de trabajo: Base Interna, Cotizaciones (N opciones) y Resultados."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QComboBox, QFileDialog, QFrame, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QMessageBox, QPushButton, QSizePolicy, QTableView, QTabWidget, QVBoxLayout,
    QWidget,
)

from farmacruce.io import excel_handler
from farmacruce.ui.grid import ExcelGridView, GridModel
from farmacruce.ui.results_model import (
    FILTRO_AHORRO, FILTRO_CON, FILTRO_IA, FILTRO_SIN, FILTRO_TODOS, ResultsFilter, ResultsModel, fmt_cop,
)


def boton(texto: str, variante: str | None = None, tip: str | None = None) -> QPushButton:
    b = QPushButton(texto)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    # Sin foco por clic/Tab: evita el rectángulo de foco nativo que se dibuja por
    # fuera del borde redondeado. Las acciones principales tienen atajos de teclado.
    b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    b.setAutoDefault(False)
    if variante:
        b.setProperty("variant", variante)
    if tip:
        b.setToolTip(tip)
    return b


MARGENES_PANEL = (12, 8, 12, 8)


def etiqueta(texto: str, muted: bool = False, nombre: str | None = None) -> QLabel:
    lbl = QLabel(texto)
    if muted:
        lbl.setProperty("muted", True)
    if nombre:
        lbl.setObjectName(nombre)
    return lbl


def _ultima_carpeta() -> str:
    return str(QSettings().value("ultima_carpeta", str(Path.home())))


def _guardar_carpeta(ruta: str) -> None:
    QSettings().setValue("ultima_carpeta", str(Path(ruta).parent))


def descargar_plantilla(parent: QWidget) -> None:
    ruta, _ = QFileDialog.getSaveFileName(
        parent, "Guardar plantilla", str(Path(_ultima_carpeta()) / "Plantilla_Precios.xlsx"),
        "Excel (*.xlsx)")
    if not ruta:
        return
    _guardar_carpeta(ruta)
    try:
        excel_handler.generar_plantilla(ruta)
    except OSError as e:
        QMessageBox.critical(parent, "Plantilla", f"No se pudo guardar la plantilla:\n{e}")
        return
    QMessageBox.information(parent, "Plantilla", f"Plantilla guardada en:\n{ruta}")


# =========================================================================== #
class GridPanel(QWidget):
    """Barra de acciones + grilla editable + contador de filas."""

    cambiado = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.modelo = GridModel()
        self.vista = ExcelGridView(self.modelo)

        self.btn_plantilla = boton("Descargar Plantilla (.xlsx)", tip="Excel con los encabezados exactos A1:E1")
        self.btn_cargar = boton("Cargar Archivo", tip=".xlsx · .xls · .xlsm · .csv (separador ; o , autodetectado)")
        self.btn_fila = boton("+ Fila", "ghost", "Insertar fila debajo de la selección")
        self.btn_eliminar = boton("Eliminar filas", "ghost", "Eliminar las filas seleccionadas")
        self.btn_limpiar = boton("Limpiar", "ghost", "Vaciar la grilla (Ctrl+Z para deshacer)")
        self.lbl_filas = etiqueta("0 filas", muted=True)
        self.lbl_filas.setObjectName("Badge")

        self.btn_plantilla.clicked.connect(lambda: descargar_plantilla(self))
        self.btn_cargar.clicked.connect(self.cargar_archivo)
        self.btn_fila.clicked.connect(self._insertar_fila)
        self.btn_eliminar.clicked.connect(lambda: self.modelo.eliminar_filas(self.vista._filas_seleccionadas()))
        self.btn_limpiar.clicked.connect(self._limpiar)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self._actualizar_conteo)
        self.modelo.datos_cambiados.connect(self._timer.start)
        self.modelo.datos_cambiados.connect(self.cambiado)

    def _barra_acciones(self) -> QHBoxLayout:
        fila = QHBoxLayout()
        fila.setSpacing(6)
        for w in (self.btn_plantilla, self.btn_cargar, self.btn_fila, self.btn_eliminar, self.btn_limpiar):
            fila.addWidget(w)
        fila.addStretch(1)
        ayuda = etiqueta("Pegue desde Excel con Ctrl+V / ⌘V · Doble clic para editar", muted=True)
        # Con ajuste de línea la ayuda cede ancho en pantallas angostas en vez de
        # empujar la ventana fuera del área visible.
        ayuda.setWordWrap(True)
        ayuda.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        ayuda.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        ayuda.setToolTip(ayuda.text())
        fila.addWidget(ayuda, 1)
        fila.addSpacing(8)
        fila.addWidget(self.lbl_filas)
        return fila

    def _actualizar_conteo(self) -> None:
        n = self.modelo.filas_con_datos()
        self.lbl_filas.setText(f"{n:,} filas".replace(",", "."))

    def _insertar_fila(self) -> None:
        cur = self.vista.currentIndex()
        self.modelo.insertar_filas((cur.row() + 1) if cur.isValid() else self.modelo.rowCount(), 1)

    def _limpiar(self) -> None:
        if self.modelo.filas_con_datos() == 0:
            return
        r = QMessageBox.question(self, "Limpiar", "¿Vaciar todas las filas de esta grilla?")
        if r == QMessageBox.StandardButton.Yes:
            self.modelo.limpiar_todo()

    def cargar_archivo(self) -> None:
        ruta, _ = QFileDialog.getOpenFileName(
            self, "Cargar archivo", _ultima_carpeta(),
            "Hojas de cálculo (*.xlsx *.xlsm *.xls *.csv);;Todos (*.*)")
        if not ruta:
            return
        _guardar_carpeta(ruta)
        QGuiApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            df = excel_handler.leer_archivo(ruta)
        except Exception as e:  # noqa: BLE001 - se informa al usuario
            QGuiApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "Cargar archivo", f"No se pudo leer el archivo:\n{e}")
            return
        QGuiApplication.restoreOverrideCursor()
        if self.modelo.filas_con_datos() and df is not None:
            r = QMessageBox.question(
                self, "Cargar archivo",
                f"Se leyeron {len(df):,} filas. ¿Reemplazar el contenido actual de la grilla?".replace(",", "."))
            if r != QMessageBox.StandardButton.Yes:
                return
        self.modelo.cargar_dataframe(df)
        self.archivo_cargado(Path(ruta))

    def archivo_cargado(self, ruta: Path) -> None:  # para sobrescribir
        pass

    def dataframe(self):
        return self.modelo.a_dataframe()


# =========================================================================== #
class BasePanel(GridPanel):
    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(*MARGENES_PANEL)
        lay.setSpacing(8)
        cab = QHBoxLayout()
        cab.addWidget(etiqueta("Base Interna · Mi Distribuidora", nombre="SectionTitle"))
        cab.addStretch(1)
        lay.addLayout(cab)
        self.banner = etiqueta(
            "Modo comparativo externo activo: la base interna no se usa en el cruce.", nombre="Banner")
        self.banner.setVisible(False)
        lay.addWidget(self.banner)
        lay.addLayout(self._barra_acciones())
        lay.addWidget(self.vista, 1)

    def set_requerida(self, requerida: bool) -> None:
        self.banner.setVisible(not requerida)


# =========================================================================== #
class OptionPanel(GridPanel):
    nombre_cambiado = Signal()

    def __init__(self, numero: int, parent=None):
        super().__init__(parent)
        self.numero = numero
        lay = QVBoxLayout(self)
        lay.setContentsMargins(*MARGENES_PANEL)
        lay.setSpacing(8)

        cab = QHBoxLayout()
        cab.setSpacing(8)
        self.lbl_num = etiqueta(f"OPCIÓN {numero}", nombre="SectionTitle")
        self.txt_nombre = QLineEdit()
        self.txt_nombre.setPlaceholderText("Nombre del proveedor o laboratorio (ej. Genfar, Copidrogas, Lafrancol)")
        self.txt_nombre.setMinimumWidth(200)
        self.txt_nombre.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.cmb_tipo = QComboBox()
        self.cmb_tipo.addItems(["Proveedor", "Laboratorio"])
        cab.addWidget(self.lbl_num)
        cab.addSpacing(6)
        cab.addWidget(etiqueta("Nombre", muted=True))
        cab.addWidget(self.txt_nombre, 1)
        cab.addWidget(etiqueta("Tipo", muted=True))
        cab.addWidget(self.cmb_tipo)
        lay.addLayout(cab)
        lay.addLayout(self._barra_acciones())
        lay.addWidget(self.vista, 1)

        self.txt_nombre.textChanged.connect(self.nombre_cambiado)
        self.cmb_tipo.currentTextChanged.connect(self.nombre_cambiado)

    def nombre(self) -> str:
        return self.txt_nombre.text().strip() or f"OPCIÓN {self.numero}"

    def tipo(self) -> str:
        return self.cmb_tipo.currentText()

    def archivo_cargado(self, ruta: Path) -> None:
        if not self.txt_nombre.text().strip():
            self.txt_nombre.setText(ruta.stem.replace("_", " ").strip())


# =========================================================================== #
class QuotesPanel(QWidget):
    cambiado = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._siguiente = 1
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self.tabs.tabCloseRequested.connect(self._cerrar)
        self.btn_agregar = boton("+ Agregar Proveedor / Laboratorio", "ghost")
        self.btn_agregar.clicked.connect(lambda: self.agregar_opcion(seleccionar=True))
        self.tabs.setCornerWidget(self.btn_agregar, Qt.Corner.TopRightCorner)
        lay.addWidget(self.tabs)
        self.agregar_opcion()

    def agregar_opcion(self, seleccionar: bool = False) -> OptionPanel:
        panel = OptionPanel(self._siguiente)
        self._siguiente += 1
        panel.nombre_cambiado.connect(lambda p=panel: self._titulo(p))
        panel.cambiado.connect(self.cambiado)
        i = self.tabs.addTab(panel, "")
        self._titulo(panel)
        if seleccionar:
            self.tabs.setCurrentIndex(i)
            panel.txt_nombre.setFocus()
        self.cambiado.emit()
        return panel

    def _titulo(self, panel: OptionPanel) -> None:
        i = self.tabs.indexOf(panel)
        if i < 0:
            return
        nombre = panel.txt_nombre.text().strip()
        titulo = f"OPCIÓN {panel.numero}" + (f" · {nombre}" if nombre else "")
        self.tabs.setTabText(i, titulo)
        self.tabs.setTabToolTip(i, f"{panel.tipo()} · {panel.nombre()}")

    def _cerrar(self, i: int) -> None:
        if self.tabs.count() <= 1:
            QMessageBox.information(self, "Cotizaciones", "Debe existir al menos una opción.")
            return
        panel: OptionPanel = self.tabs.widget(i)  # type: ignore[assignment]
        if panel.modelo.filas_con_datos():
            r = QMessageBox.question(self, "Eliminar opción", f"¿Eliminar {panel.nombre()} y sus datos?")
            if r != QMessageBox.StandardButton.Yes:
                return
        self.tabs.removeTab(i)
        panel.deleteLater()
        self.cambiado.emit()

    def paneles(self) -> list[OptionPanel]:
        return [self.tabs.widget(i) for i in range(self.tabs.count())]  # type: ignore[misc]


# =========================================================================== #
class _Kpi(QFrame):
    def __init__(self, titulo: str, parent=None):
        super().__init__(parent)
        self.setProperty("card", True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 6, 10, 6)
        lay.setSpacing(1)
        self.lbl_t = QLabel(titulo)
        self.lbl_t.setProperty("kpiLabel", True)
        self.lbl_t.setWordWrap(True)  # el título cede ancho en pantallas angostas
        self.lbl_t.setMinimumWidth(60)
        self.lbl_v = QLabel("—")
        self.lbl_v.setProperty("kpiValue", True)
        lay.addWidget(self.lbl_t)
        lay.addWidget(self.lbl_v)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set(self, valor: str, titulo: str | None = None) -> None:
        self.lbl_v.setText(valor)
        if titulo:
            self.lbl_t.setText(titulo)


class ResultsPanel(QWidget):
    exportar = Signal()

    FILTROS = [
        (FILTRO_TODOS, "Todos"),
        (FILTRO_CON, "Con Coincidencia"),
        (FILTRO_IA, "Solo IA/Molécula"),
        (FILTRO_SIN, "Sin Coincidencia"),
        (FILTRO_AHORRO, "Mayor Ahorro"),
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(*MARGENES_PANEL)
        lay.setSpacing(8)

        kpis = QHBoxLayout()
        kpis.setSpacing(8)
        self.k_items = _Kpi("Ítems")
        self.k_con = _Kpi("Con coincidencia")
        self.k_ia = _Kpi("IA / Molécula")
        self.k_sin = _Kpi("Sin coincidencia")
        self.k_ahorro_und = _Kpi("Ahorro potencial UND")
        self.k_ahorro_pres = _Kpi("Ahorro potencial PRES")
        for k in (self.k_items, self.k_con, self.k_ia, self.k_sin, self.k_ahorro_und, self.k_ahorro_pres):
            kpis.addWidget(k, 1)
        lay.addLayout(kpis)

        fila = QHBoxLayout()
        fila.setSpacing(6)
        self.grupo = QButtonGroup(self)
        self.grupo.setExclusive(True)
        self.pills: dict[str, QPushButton] = {}
        for clave, texto in self.FILTROS:
            b = boton(texto, "pill")
            b.setCheckable(True)
            b.setProperty("clave", clave)
            self.grupo.addButton(b)
            self.pills[clave] = b
            fila.addWidget(b)
        self.pills[FILTRO_TODOS].setChecked(True)
        self.grupo.buttonClicked.connect(self._filtro)
        fila.addStretch(1)
        self.txt_buscar = QLineEdit()
        self.txt_buscar.setPlaceholderText("Buscar producto, CUM o INVIMA…")
        self.txt_buscar.setClearButtonEnabled(True)
        self.txt_buscar.setMinimumWidth(180)
        self.txt_buscar.setMaximumWidth(320)
        self.txt_buscar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        fila.addWidget(self.txt_buscar)
        lay.addLayout(fila)

        self.modelo = ResultsModel(self)
        self.proxy = ResultsFilter(self)
        self.proxy.setSourceModel(self.modelo)
        self.vista = QTableView()
        self.vista.setModel(self.proxy)
        self.vista.setSortingEnabled(True)
        self.vista.setAlternatingRowColors(True)
        self.vista.setWordWrap(False)
        self.vista.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.vista.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.vista.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.vista.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.vista.verticalHeader().setDefaultSectionSize(24)
        self.vista.horizontalHeader().setHighlightSections(False)
        self.vista.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.vista.horizontalHeader().setSortIndicatorShown(True)

        self.vacio = etiqueta(
            "Cargue la base y las cotizaciones y presione «Comparar Precios».", muted=True)
        self.vacio.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.vacio, 1)
        lay.addWidget(self.vista, 1)
        self.vista.setVisible(False)

        self._timer_busqueda = QTimer(self)
        self._timer_busqueda.setSingleShot(True)
        self._timer_busqueda.setInterval(200)
        self._timer_busqueda.timeout.connect(lambda: self.proxy.set_busqueda(self.txt_buscar.text()))
        self.txt_buscar.textChanged.connect(self._timer_busqueda.start)

    def _filtro(self, b: QPushButton) -> None:
        clave = b.property("clave")
        self.proxy.set_filtro(clave)
        if clave == FILTRO_AHORRO and self.modelo.res is not None:
            # Ordena por el % de rentabilidad/ahorro unitario (comparable entre productos).
            j = list(self.modelo.res.tabla.columns).index(self.modelo.res.cols_porcentaje[0])
            self.vista.sortByColumn(j, Qt.SortOrder.DescendingOrder)

    def set_resultado(self, res) -> None:
        self.modelo.set_resultado(res)
        self.vacio.setVisible(res is None)
        self.vista.setVisible(res is not None)
        if res is None:
            return
        self.vista.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        self.proxy.sort(-1)
        for j, col in enumerate(res.tabla.columns):
            tipo = res.tipos.get(col, "text")
            ancho = {"text": 360, "cum": 104, "method": 132, "score": 78, "money": 128,
                     "pct": 104, "option": 170}[tipo]
            ancho = max(ancho, min(9 * len(col), 220))
            self.vista.setColumnWidth(j, ancho)
        r = res.resumen
        miles = lambda v: f"{int(v):,}".replace(",", ".")  # noqa: E731
        self.k_items.set(miles(r["items"]))
        self.k_con.set(miles(r["con_coincidencia"]))
        self.k_ia.set(miles(r["ia"]) if res.ia_ejecutada else "no ejecutada")
        self.k_sin.set(miles(r["sin_coincidencia"]))
        etiqueta_ahorro = "Margen potencial" if res.modo == "COMPLETO" else "Ahorro potencial"
        self.k_ahorro_und.set(fmt_cop(r["ahorro_und"]), f"{etiqueta_ahorro} UND")
        self.k_ahorro_pres.set(fmt_cop(r["ahorro_pres"]), f"{etiqueta_ahorro} PRES")
        conteos = self.modelo.conteos()
        for clave, texto in self.FILTROS:
            self.pills[clave].setText(f"{texto} · {conteos[clave]:,}".replace(",", "."))
        actual = self.grupo.checkedButton()
        if actual is not None:
            self.proxy.set_filtro(actual.property("clave"))

    def filas_visibles(self) -> list[int]:
        return self.proxy.filas_visibles()

    def refrescar_tema(self) -> None:
        self.modelo.refrescar_tema()
