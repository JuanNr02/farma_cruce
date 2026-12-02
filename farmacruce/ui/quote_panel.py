"""Panel de resultados de Cotización a Clientes (vista interna + controles de precio)."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDoubleSpinBox, QHBoxLayout, QHeaderView,
    QLineEdit, QMessageBox, QPushButton, QSizePolicy, QTableView, QVBoxLayout, QWidget,
)

from farmacruce.core import quote_engine as q
from farmacruce.ui.panels import MARGENES_PANEL, Kpi, boton, etiqueta
from farmacruce.ui.quote_model import FILTRO_TODOS, FILTROS, QuoteFilter, QuoteModel, leer_porcentaje
from farmacruce.ui.results_model import fmt_cop

PERSONALIZADO = "PERS"


class QuotePanel(QWidget):
    exportar_cliente = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cruce: q.CruceCotizacion | None = None
        self.res: q.ResultadoCotizacion | None = None
        self.config = q.ConfigPrecios()

        lay = QVBoxLayout(self)
        lay.setContentsMargins(*MARGENES_PANEL)
        lay.setSpacing(8)

        # ---- KPIs
        kpis = QHBoxLayout()
        kpis.setSpacing(8)
        self.k_items = Kpi("Ítems")
        self.k_stock = Kpi("En stock")
        self.k_comprar = Kpi("Comprar a proveedor")
        self.k_sin = Kpi("Sin coincidencia")
        self.k_compra = Kpi("Costo total compra")
        self.k_venta = Kpi("Valor total venta")
        self.k_utilidad = Kpi("Utilidad estimada")
        for k in (self.k_items, self.k_stock, self.k_comprar, self.k_sin, self.k_compra, self.k_venta,
                  self.k_utilidad):
            kpis.addWidget(k, 1)
        lay.addLayout(kpis)

        # ---- Controles de precio
        fila = QHBoxLayout()
        fila.setSpacing(6)
        fila.addWidget(etiqueta("Fórmula", muted=True))
        self.cmb_formula = QComboBox()
        self.cmb_formula.addItem("Margen s/venta · C/(1-m)", q.FORMULA_MARGEN)
        self.cmb_formula.addItem("Markup s/costo · C×(1+m)", q.FORMULA_MARKUP)
        self.cmb_formula.setToolTip("Margen bruto real: PVP = Costo / (1 - m)\nMarkup directo: PVP = Costo × (1 + m)")
        self.cmb_formula.currentIndexChanged.connect(self._formula_cambiada)
        fila.addWidget(self.cmb_formula)
        fila.addSpacing(6)
        fila.addWidget(etiqueta("Margen", muted=True))
        self.grupo_margen = QButtonGroup(self)
        self.btn_margen: dict[object, QPushButton] = {}
        opciones = [(m, f"{round(m * 100)}%") for m in q.ESCENARIOS] + [(PERSONALIZADO, "Personalizado")]
        seg = QHBoxLayout()
        seg.setSpacing(0)
        for i, (clave, texto) in enumerate(opciones):
            b = boton(texto, "segment", "Margen que se aplica por defecto a la cotización del cliente")
            b.setCheckable(True)
            b.setProperty("segPos", "left" if i == 0 else ("right" if i == len(opciones) - 1 else "mid"))
            b.setProperty("clave", clave)
            self.grupo_margen.addButton(b)
            self.btn_margen[clave] = b
            seg.addWidget(b)
        self.btn_margen[0.15].setChecked(True)
        self.grupo_margen.buttonClicked.connect(lambda _: self._margen_cambiado())
        fila.addLayout(seg)
        self.spin_margen = QDoubleSpinBox()
        self.spin_margen.setDecimals(2)
        self.spin_margen.setRange(0, q.MARGEN_MAXIMO * 100)
        self.spin_margen.setValue(18)
        self.spin_margen.setSuffix(" %")
        self.spin_margen.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        self.spin_margen.setFixedWidth(84)
        self.spin_margen.setToolTip("Margen personalizado (%)")
        self.spin_margen.setEnabled(False)
        self.spin_margen.setKeyboardTracking(False)
        self.spin_margen.valueChanged.connect(lambda _: self._margen_cambiado())
        fila.addWidget(self.spin_margen)
        fila.addSpacing(6)
        self.chk_proveedor = QCheckBox("Preferir proveedor más barato")
        self.chk_proveedor.setToolTip("Con stock interno suficiente, usar el costo del mejor proveedor\n"
                                      "cuando sea menor que mi costo propio.")
        self.chk_proveedor.toggled.connect(self._proveedor_cambiado)
        fila.addWidget(self.chk_proveedor)
        fila.addStretch(1)
        self.btn_reset = boton("Restablecer márgenes por fila", "ghost",
                               "Quita los márgenes ajustados fila por fila")
        self.btn_reset.clicked.connect(self._reset_filas)
        self.btn_reset.setVisible(False)
        fila.addWidget(self.btn_reset)
        lay.addLayout(fila)

        # ---- Filtros + búsqueda
        fila = QHBoxLayout()
        fila.setSpacing(6)
        self.grupo_filtro = QButtonGroup(self)
        self.pills: dict[str, QPushButton] = {}
        for clave, texto in FILTROS:
            b = boton(texto, "pill")
            b.setCheckable(True)
            b.setProperty("clave", clave)
            self.grupo_filtro.addButton(b)
            self.pills[clave] = b
            fila.addWidget(b)
        self.pills[FILTRO_TODOS].setChecked(True)
        self.grupo_filtro.buttonClicked.connect(lambda b: self.proxy.set_filtro(b.property("clave")))
        fila.addStretch(1)
        self.txt_buscar = QLineEdit()
        self.txt_buscar.setPlaceholderText("Buscar descripción o CUM…")
        self.txt_buscar.setClearButtonEnabled(True)
        self.txt_buscar.setMinimumWidth(160)
        self.txt_buscar.setMaximumWidth(300)
        self.txt_buscar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        fila.addWidget(self.txt_buscar)
        self.btn_exportar = boton("Exportar Cotización Cliente (.xlsx)", "primary",
                                  "Documento comercial limpio: sin costos, márgenes ni proveedores")
        self.btn_exportar.setEnabled(False)
        self.btn_exportar.clicked.connect(self.exportar_cliente)
        fila.addWidget(self.btn_exportar)
        lay.addLayout(fila)

        # ---- Tabla
        self.modelo = QuoteModel(self)
        self.modelo.margen_editado.connect(self._margen_fila)
        self.proxy = QuoteFilter(self)
        self.proxy.setSourceModel(self.modelo)
        self.vista = QTableView()
        self.vista.setModel(self.proxy)
        self.vista.setSortingEnabled(True)
        self.vista.setAlternatingRowColors(True)
        self.vista.setWordWrap(False)
        self.vista.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked
                                   | QAbstractItemView.EditTrigger.EditKeyPressed)
        self.vista.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.vista.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.vista.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.vista.verticalHeader().setDefaultSectionSize(24)
        self.vista.horizontalHeader().setHighlightSections(False)
        self.vista.horizontalHeader().setSortIndicatorShown(True)
        self.vacio = etiqueta("Pegue la solicitud del cliente y presione «Generar Cotización».", muted=True)
        self.vacio.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.vacio, 1)
        lay.addWidget(self.vista, 1)
        self.vista.setVisible(False)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(200)
        self._timer.timeout.connect(lambda: self.proxy.set_busqueda(self.txt_buscar.text()))
        self.txt_buscar.textChanged.connect(self._timer.start)

    # ------------------------------------------------------------ entrada
    def set_cruce(self, cruce: q.CruceCotizacion | None) -> None:
        self.cruce = cruce
        self.config.margenes_fila = {}   # las filas cambiaron
        self._recalcular(nuevo=True)

    def _recalcular(self, nuevo: bool = False) -> bool:
        if self.cruce is None:
            self.res = None
            self.modelo.set_resultado(None)
            self.vacio.setVisible(True)
            self.vista.setVisible(False)
            self.btn_exportar.setEnabled(False)
            return True
        try:
            res = q.calcular_cotizacion(self.cruce, self.config)
        except ValueError as e:
            QMessageBox.warning(self, "Cotización", str(e))
            return False
        self.res = res
        if nuevo:
            self.modelo.set_resultado(None)
            # Orden natural de la solicitud (ítem 1, 2, 3…) hasta que el usuario ordene.
            self.vista.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
            self.proxy.sort(-1)
        self.modelo.set_resultado(res)
        self.vacio.setVisible(False)
        self.vista.setVisible(True)
        self.btn_exportar.setEnabled(True)
        self.btn_reset.setVisible(bool(self.config.margenes_fila))
        if nuevo or self.vista.columnWidth(0) == 0:
            self._anchos()
        self._kpis()
        return True

    def _anchos(self) -> None:
        anchos = {"text": 300, "cum": 104, "method": 128, "score": 92, "money": 128, "pct": 112,
                  "option": 150, "qty": 96, "state": 110}
        for j, col in enumerate(self.res.tabla.columns):
            ancho = anchos[self.res.tipos.get(col, "text")]
            self.vista.setColumnWidth(j, max(ancho, min(8 * len(col), 220)))
        self.vista.setColumnWidth(0, 52)

    def _kpis(self) -> None:
        r = self.res.resumen
        miles = lambda v: f"{int(v):,}".replace(",", ".")  # noqa: E731
        self.k_items.set(miles(r["items"]))
        self.k_stock.set(miles(r["disponibles"]))
        self.k_comprar.set(miles(r["comprar"]))
        self.k_sin.set(miles(r["sin_coincidencia"]))
        self.k_compra.set(fmt_cop(r["costo_total_compra"]))
        self.k_venta.set(fmt_cop(r["valor_total_venta"]))
        self.k_utilidad.set(fmt_cop(r["utilidad_total"]))
        conteos = self.modelo.conteos()
        for clave, texto in FILTROS:
            self.pills[clave].setText(f"{texto} · {conteos[clave]:,}".replace(",", "."))
        actual = self.grupo_filtro.checkedButton()
        if actual is not None:
            self.proxy.set_filtro(actual.property("clave"))

    # ------------------------------------------------------------ controles
    def _margen_seleccionado(self) -> float:
        b = self.grupo_margen.checkedButton()
        clave = b.property("clave") if b is not None else 0.15
        return self.spin_margen.value() / 100.0 if clave == PERSONALIZADO else float(clave)

    def _margen_cambiado(self) -> None:
        b = self.grupo_margen.checkedButton()
        self.spin_margen.setEnabled(b is not None and b.property("clave") == PERSONALIZADO)
        self.config.margen_defecto = self._margen_seleccionado()
        self._recalcular()

    def _formula_cambiada(self) -> None:
        anterior = self.config.formula
        self.config.formula = self.cmb_formula.currentData()
        tope = q.MARGEN_MAXIMO * 100 if self.config.formula == q.FORMULA_MARGEN else 1000
        self.spin_margen.setRange(0, tope)
        self.config.margen_defecto = self._margen_seleccionado()
        if not self._recalcular(nuevo=True):  # cambian los encabezados de PVP
            self.config.formula = anterior
            self.cmb_formula.blockSignals(True)
            self.cmb_formula.setCurrentIndex(self.cmb_formula.findData(anterior))
            self.cmb_formula.blockSignals(False)

    def _proveedor_cambiado(self, activo: bool) -> None:
        self.config.preferir_proveedor = activo
        self._recalcular()

    def _margen_fila(self, fila: int, valor) -> None:
        try:
            m = leer_porcentaje(valor)
            if m is not None:
                q.validar_margen(m, self.config.formula)
        except ValueError as e:
            QMessageBox.warning(self, "Margen", str(e))
            return
        if m is None:
            self.config.margenes_fila.pop(fila, None)
        else:
            self.config.margenes_fila[fila] = m
        self._recalcular()

    def _reset_filas(self) -> None:
        self.config.margenes_fila = {}
        self._recalcular()

    # ------------------------------------------------------------ otros
    def filas_visibles(self) -> list[int]:
        return self.proxy.filas_visibles()

    def refrescar_tema(self) -> None:
        self.modelo.refrescar_tema()
