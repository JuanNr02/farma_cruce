"""Ventana principal."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QThread, Slot
from PySide6.QtGui import QCursor, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QBoxLayout, QButtonGroup, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel,
    QMainWindow, QMessageBox, QProgressBar, QSizePolicy, QTabWidget, QVBoxLayout, QWidget,
)

from farmacruce import __version__
from farmacruce.core import native
from farmacruce.core.price_engine import MODO_COMPLETO, MODO_EXTERNO, PIVOTE_OPCION1, PIVOTE_UNION, Opcion
from farmacruce.core.quote_engine import MODO_COTIZACION
from farmacruce.io import excel_handler
from farmacruce.ui import theme
from farmacruce.ui.panels import BasePanel, QuotesPanel, ResultsPanel, SolicitudPanel, boton, etiqueta
from farmacruce.ui.quote_panel import QuotePanel
from farmacruce.ui.workers import CotizacionWorker, CruceWorker, TareaWorker

# Tamaño mínimo razonable: cabe holgado en laptops de 1280x720 / 1366x768.
MIN_ANCHO, MIN_ALTO = 1024, 600
FRACCION_PANTALLA = 0.92


class BarraSuperior(QFrame):
    """Barra superior responsiva.

    Contiene dos grupos (marca + modo, y acciones). Si caben en una fila se
    muestran lado a lado; si la ventana es más angosta, el grupo de acciones
    baja a una segunda fila en lugar de forzar un ancho mayor que la pantalla.
    """

    def __init__(self, izquierda: QWidget, derecha: QWidget, parent=None):
        super().__init__(parent)
        self.setObjectName("TopBar")
        self._izq, self._der = izquierda, derecha
        self._lay = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self._lay.setContentsMargins(12, 6, 12, 6)
        self._lay.setSpacing(6)
        self._lay.addWidget(izquierda)
        self._lay.addWidget(derecha)
        derecha.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        # El ancho mínimo de la barra no limita el de la ventana: ella se adapta.
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def ancho_una_fila(self) -> int:
        m = self._lay.contentsMargins()
        return (self._izq.sizeHint().width() + self._der.sizeHint().width()
                + self._lay.spacing() + m.left() + m.right())

    def reacomodar(self) -> None:
        direccion = (QBoxLayout.Direction.LeftToRight if self.width() >= self.ancho_una_fila()
                     else QBoxLayout.Direction.TopToBottom)
        if self._lay.direction() != direccion:
            self._lay.setDirection(direccion)
            self.updateGeometry()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self.reacomodar()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("FarmaCruce · Auditoría de precios")
        self._hilo: QThread | None = None
        self._worker: CruceWorker | None = None
        self._resultado = None          # comparación de precios
        self._cruce_cot = None          # cotización a clientes (etapa de cruce)
        self._desactualizado = False

        central = QWidget()
        lay = QVBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.barra = self._barra_superior()
        lay.addWidget(self.barra, 0)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.solicitud_panel = SolicitudPanel()
        self.base_panel = BasePanel()
        self.quotes_panel = QuotesPanel()
        self.results_panel = ResultsPanel()
        self.quote_panel = QuotePanel()
        self.tabs.addTab(self.solicitud_panel, "Solicitud Cliente")
        self.tabs.addTab(self.base_panel, "Base Interna")
        self.tabs.addTab(self.quotes_panel, "Cotizaciones Proveedores")
        self.tabs.addTab(self.results_panel, "Resultados")
        self.tabs.addTab(self.quote_panel, "Cotización Cliente")
        cont = QWidget()
        cl = QVBoxLayout(cont)
        cl.setContentsMargins(8, 4, 8, 0)
        cl.addWidget(self.tabs, 1)
        lay.addWidget(cont, 1)
        self.setCentralWidget(central)

        # Barra de estado
        sb = self.statusBar()
        self.lbl_estado = QLabel("Listo")
        self.progreso = QProgressBar()
        self.progreso.setFixedWidth(220)
        self.progreso.setVisible(False)
        self.lbl_motor = QLabel(f"Núcleo {native.BACKEND} · v{__version__}")
        sb.addWidget(self.lbl_estado, 1)
        sb.addPermanentWidget(self.progreso)
        sb.addPermanentWidget(self.lbl_motor)

        self.base_panel.cambiado.connect(self._marcar_desactualizado)
        self.quotes_panel.cambiado.connect(self._marcar_desactualizado)
        self.solicitud_panel.cambiado.connect(self._marcar_desactualizado)
        self.quote_panel.exportar_cliente.connect(self._exportar_cliente)
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=lambda: self._ejecutar(False))
        QShortcut(QKeySequence("Ctrl+Shift+Return"), self, activated=lambda: self._ejecutar(True))
        self._modo_cambiado()
        self._ajustar_a_pantalla()

    # ------------------------------------------------------------ geometría
    def _ajustar_a_pantalla(self) -> None:
        """Tamaño inicial relativo al área útil de la pantalla activa (sin barra
        de tareas / dock) y centrado; nunca un tamaño fijo."""
        pantalla = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if pantalla is None:
            self.resize(1280, 720)
            return
        util = pantalla.availableGeometry()
        # El marco de la ventana (título + bordes) ocupa ~40 px fuera del área cliente.
        marco = 40
        self.setMinimumSize(min(MIN_ANCHO, util.width() - 16), min(MIN_ALTO, util.height() - marco))
        ancho = max(self.minimumWidth(), int(util.width() * FRACCION_PANTALLA))
        alto = max(self.minimumHeight(), int(util.height() * FRACCION_PANTALLA) - marco)
        self.resize(min(ancho, util.width()), min(alto, util.height() - marco))
        geo = self.frameGeometry()
        geo.moveCenter(util.center())
        self.move(max(util.left(), geo.left()), max(util.top(), geo.top()))

    # ------------------------------------------------------------ barra superior
    def _barra_superior(self) -> BarraSuperior:
        izq = QWidget()
        izq.setObjectName("TopBarGroup")
        lay = QHBoxLayout(izq)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        marca = QVBoxLayout()
        marca.setSpacing(0)
        marca.addWidget(etiqueta("FarmaCruce", nombre="Brand"))
        marca.addWidget(etiqueta("Auditoría de precios · rentabilidad", muted=True))
        lay.addLayout(marca)
        lay.addSpacing(12)

        # Selector de modo (segmentado)
        self.btn_modo_completo = boton("Mi Base vs Proveedores", "segment")
        self.btn_modo_externo = boton("Proveedor vs Proveedor", "segment")
        self.btn_modo_cotizacion = boton("Cotización a Clientes", "segment")
        self.btn_modo_completo.setProperty("segPos", "left")
        self.btn_modo_externo.setProperty("segPos", "mid")
        self.btn_modo_cotizacion.setProperty("segPos", "right")
        self.btn_modo_completo.setToolTip("Cruza mi catálogo interno contra todas las opciones cargadas")
        self.btn_modo_externo.setToolTip("Compara opciones entre sí, sin necesidad de base interna")
        self.btn_modo_cotizacion.setToolTip(
            "Cotiza la solicitud de un cliente: stock por bodega, mejor proveedor y precios de venta")
        self.grupo_modo = QButtonGroup(self)
        for b in (self.btn_modo_completo, self.btn_modo_externo, self.btn_modo_cotizacion):
            b.setCheckable(True)
            self.grupo_modo.addButton(b)
        self.btn_modo_completo.setChecked(True)
        self.grupo_modo.buttonClicked.connect(lambda _: self._modo_cambiado())
        seg = QHBoxLayout()
        seg.setSpacing(0)
        seg.addWidget(self.btn_modo_completo)
        seg.addWidget(self.btn_modo_externo)
        seg.addWidget(self.btn_modo_cotizacion)
        lay.addLayout(seg)

        self.cmb_pivote = QComboBox()
        self.cmb_pivote.addItem("Pivote: unión de opciones", PIVOTE_UNION)
        self.cmb_pivote.addItem("Pivote: Opción 1", PIVOTE_OPCION1)
        self.cmb_pivote.setToolTip("Qué ítems forman las filas del resultado en el modo comparativo externo")
        self.cmb_pivote.currentIndexChanged.connect(self._marcar_desactualizado)
        lay.addWidget(self.cmb_pivote)
        lay.addStretch(1)  # en modo de dos filas, mantiene los controles alineados a la izquierda

        der = QWidget()
        der.setObjectName("TopBarGroup")
        lay = QHBoxLayout(der)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addStretch(1)
        self.btn_comparar = boton("Comparar Precios", "primary", "Cruce estándar por CUM normalizado (Ctrl+Enter)")
        self.btn_ia = boton("Coincidencia IA / Molécula", None,
                            "Cruce estándar + motor farmacológico para lo que no cruzó por CUM (Ctrl+Shift+Enter)")
        self.btn_exportar = boton("Exportar Resultado", None, "Excel formateado con el filtro activo")
        self.btn_exportar.setEnabled(False)
        self.btn_tema = boton("Oscuro" if theme.actual().nombre == "claro" else "Claro", "ghost",
                              "Alternar modo claro / oscuro")
        self.btn_comparar.clicked.connect(lambda: self._ejecutar(False))
        self.btn_ia.clicked.connect(lambda: self._ejecutar(True))
        self.btn_exportar.clicked.connect(self._exportar)
        self.btn_tema.clicked.connect(self._alternar_tema)
        for b in (self.btn_comparar, self.btn_ia, self.btn_exportar, self.btn_tema):
            lay.addWidget(b)
        return BarraSuperior(izq, der)

    def _modo(self) -> str:
        if self.btn_modo_cotizacion.isChecked():
            return MODO_COTIZACION
        return MODO_COMPLETO if self.btn_modo_completo.isChecked() else MODO_EXTERNO

    def _modo_cambiado(self) -> None:
        modo = self._modo()
        cotizacion = modo == MODO_COTIZACION
        self.cmb_pivote.setVisible(modo == MODO_EXTERNO)
        idx = {w: self.tabs.indexOf(w) for w in (self.solicitud_panel, self.base_panel, self.results_panel,
                                                  self.quote_panel)}
        self.tabs.setTabVisible(idx[self.solicitud_panel], cotizacion)
        self.tabs.setTabVisible(idx[self.quote_panel], cotizacion)
        self.tabs.setTabVisible(idx[self.results_panel], not cotizacion)
        if cotizacion:
            self.base_panel.set_requerida(False, "Cotización a Clientes: la base interna aporta el stock por "
                                                 "bodega y el costo propio (opcional; sin stock se asume 0).")
            self.tabs.setTabText(idx[self.base_panel], "Base Interna + Stock")
            self.btn_comparar.setText("Generar Cotización")
            self.btn_comparar.setToolTip("Homologa la solicitud por CUM / INVIMA y calcula stock, "
                                         "abastecimiento y precios (Ctrl+Enter)")
            self.btn_exportar.setText("Exportar Análisis Interno")
            self.btn_exportar.setToolTip("Excel «Análisis Interno y Compras» con el filtro activo")
        else:
            completo = modo == MODO_COMPLETO
            self.base_panel.set_requerida(completo)
            self.tabs.setTabText(idx[self.base_panel], "Base Interna" if completo else "Base Interna (no requerida)")
            self.btn_comparar.setText("Comparar Precios")
            self.btn_comparar.setToolTip("Cruce estándar por CUM normalizado (Ctrl+Enter)")
            self.btn_exportar.setText("Exportar Resultado")
            self.btn_exportar.setToolTip("Excel formateado con el filtro activo")
        actual = self.tabs.currentWidget()
        if not self.tabs.isTabVisible(self.tabs.indexOf(actual)):
            self.tabs.setCurrentWidget(self.solicitud_panel if cotizacion else self.base_panel)
        self.btn_exportar.setEnabled(self._hay_resultado() and self._hilo is None)
        self.barra.reacomodar()  # el combo de pivote y los textos cambian el ancho necesario
        self._marcar_desactualizado()

    def _hay_resultado(self) -> bool:
        if self._modo() == MODO_COTIZACION:
            return self.quote_panel.res is not None
        return self._resultado is not None

    def _marcar_desactualizado(self, *_):
        hay = self._resultado is not None or self._cruce_cot is not None
        if hay and not self._desactualizado:
            self._desactualizado = True
            self.lbl_estado.setText("Los datos cambiaron: vuelva a ejecutar el cruce para actualizar resultados.")

    # ------------------------------------------------------------ ejecución
    def _ejecutar(self, usar_ia: bool) -> None:
        if self._hilo is not None:
            return
        modo = self._modo()
        opciones = []
        for p in self.quotes_panel.paneles():
            df = p.dataframe()
            if not df.empty:
                opciones.append(Opcion(p.nombre(), p.tipo(), df))
        if modo == MODO_COTIZACION:
            self._ejecutar_cotizacion(opciones, usar_ia)
            return
        base = self.base_panel.dataframe() if modo == MODO_COMPLETO else None
        if modo == MODO_COMPLETO and (base is None or base.empty):
            self._aviso("Cargue o pegue su Base Interna, o cambie al modo «Proveedor vs Proveedor».",
                        self.base_panel)
            return
        if not opciones:
            self._aviso("Cargue o pegue al menos una cotización en la pestaña Cotizaciones Proveedores.",
                        self.quotes_panel)
            return
        pivote = self.cmb_pivote.currentData()
        if modo == MODO_EXTERNO and len(opciones) < 2:
            self._aviso("El modo comparativo externo necesita al menos dos opciones con datos.", self.quotes_panel)
            return

        self._ocupado(True, "Coincidencia IA / Molécula…" if usar_ia else "Comparando precios…")
        # Se cruzan siempre ambas métricas (PRECIO UND y PRECIO PRESENTACION) a la vez.
        worker = CruceWorker(opciones, base, modo, pivote, usar_ia)
        worker.progreso.connect(self._on_progreso)
        self._lanzar(worker, self._on_terminado, self._on_error)

    def _ejecutar_cotizacion(self, opciones: list[Opcion], usar_ia: bool) -> None:
        solicitud = self.solicitud_panel.dataframe()
        if solicitud.empty:
            self._aviso("Pegue o cargue la solicitud del cliente en la pestaña «Solicitud Cliente».",
                        self.solicitud_panel)
            return
        base = self.base_panel.dataframe()
        if base.empty and not opciones:
            self._aviso("Cargue la Base Interna (stock y costo propio) o al menos una cotización de "
                        "proveedor / laboratorio.", self.base_panel)
            return
        self._ocupado(True, "Coincidencia IA / Molécula…" if usar_ia else "Generando cotización…")
        worker = CotizacionWorker(solicitud, None if base.empty else base, opciones, usar_ia)
        worker.progreso.connect(self._on_progreso)
        self._lanzar(worker, self._on_cotizacion, self._on_error)

    def _on_cotizacion(self, cruce) -> None:
        self._cruce_cot = cruce
        self._desactualizado = False
        self._ocupado(False)
        self.quote_panel.set_cruce(cruce)
        self.tabs.setCurrentWidget(self.quote_panel)
        self.btn_exportar.setEnabled(self.quote_panel.res is not None)
        r = self.quote_panel.res.resumen if self.quote_panel.res else None
        modo = "IA / Molécula" if cruce.ia_ejecutada else "estándar por CUM / INVIMA"
        if r:
            self.lbl_estado.setText(
                f"Cotización {modo}: {int(r['items']):,} ítems · {int(r['disponibles']):,} en stock · "
                f"{int(r['comprar']):,} a comprar · {int(r['sin_coincidencia']):,} sin coincidencia · "
                f"{cruce.duracion:.2f} s".replace(",", "."))

    def _lanzar(self, worker, al_terminar, al_fallar) -> None:
        # Las señales se conectan a métodos de la ventana (QObject del hilo de la
        # UI) para que Qt las encole; los callbacks nunca corren en el worker.
        self._al_terminar, self._al_fallar = al_terminar, al_fallar
        self._hilo = QThread(self)
        self._worker = worker
        worker.moveToThread(self._hilo)
        self._hilo.started.connect(worker.run)
        worker.terminado.connect(self._despachar_ok)
        worker.error.connect(self._despachar_error)
        worker.terminado.connect(self._hilo.quit)
        worker.error.connect(self._hilo.quit)
        self._hilo.finished.connect(self._limpiar_hilo)
        self._hilo.start()

    @Slot(object)
    def _despachar_ok(self, valor) -> None:
        self._al_terminar(valor)

    @Slot(str)
    def _despachar_error(self, msg: str) -> None:
        self._al_fallar(msg)

    def _aviso(self, texto: str, pestaña: QWidget) -> None:
        self.tabs.setCurrentWidget(pestaña)
        QMessageBox.information(self, "FarmaCruce", texto)

    def _ocupado(self, ocupado: bool, texto: str = "") -> None:
        for b in (self.btn_comparar, self.btn_ia, self.btn_exportar):
            b.setEnabled(not ocupado and (b is not self.btn_exportar or self._hay_resultado()))
        self.quote_panel.btn_exportar.setEnabled(not ocupado and self.quote_panel.res is not None)
        self.progreso.setVisible(ocupado)
        self.progreso.setRange(0, 0)
        if texto:
            self.lbl_estado.setText(texto)
        if ocupado:
            QGuiApplication.setOverrideCursor(Qt.CursorShape.BusyCursor)
        else:
            QGuiApplication.restoreOverrideCursor()

    def _on_progreso(self, hechos: int, total: int, texto: str) -> None:
        if total > 0:
            self.progreso.setRange(0, total)
            self.progreso.setValue(hechos)
            self.lbl_estado.setText(f"{texto}: {hechos:,} / {total:,}".replace(",", "."))
        else:
            self.lbl_estado.setText(texto)

    def _on_terminado(self, res) -> None:
        self._resultado = res
        self._desactualizado = False
        self._ocupado(False)
        self.results_panel.set_resultado(res)
        self.tabs.setCurrentWidget(self.results_panel)
        r = res.resumen
        modo = "IA / Molécula" if res.ia_ejecutada else "estándar por CUM"
        self.lbl_estado.setText(
            f"Cruce {modo}: {int(r['items']):,} ítems · {int(r['con_coincidencia']):,} con coincidencia · "
            f"{int(r['sin_coincidencia']):,} sin coincidencia · {res.duracion:.2f} s".replace(",", "."))

    def _on_error(self, msg: str) -> None:
        self._ocupado(False)
        self.lbl_estado.setText("El cruce no se completó.")
        QMessageBox.warning(self, "FarmaCruce", msg)

    def _limpiar_hilo(self) -> None:
        if self._worker is not None:
            self._worker.deleteLater()
        if self._hilo is not None:
            self._hilo.deleteLater()
        self._worker = None
        self._hilo = None

    # ------------------------------------------------------------ exportar
    def _pedir_ruta(self, titulo: str, nombre: str) -> str | None:
        carpeta = Path(str(QSettings().value("ultima_carpeta", str(Path.home()))))
        ruta, _ = QFileDialog.getSaveFileName(self, titulo, str(carpeta / nombre), "Excel (*.xlsx)")
        if not ruta:
            return None
        QSettings().setValue("ultima_carpeta", str(Path(ruta).parent))
        return ruta

    def _exportar_en_hilo(self, fn, args: tuple, ruta: str, alcance: str) -> None:
        self._ocupado(True, f"Exportando {alcance}…")

        def ok(_):
            self._ocupado(False)
            self.lbl_estado.setText(f"Exportado ({alcance}): {ruta}")

        def fallo(msg):
            self._ocupado(False)
            self.lbl_estado.setText("La exportación no se completó.")
            QMessageBox.critical(self, "Exportar",
                                 f"No se pudo guardar el archivo (¿está abierto en Excel?):\n{msg}")

        self._lanzar(TareaWorker(fn, *args), ok, fallo)

    def _exportar(self) -> None:
        if self._hilo is not None or not self._hay_resultado():
            return
        cotizacion = self._modo() == MODO_COTIZACION
        res = self.quote_panel.res if cotizacion else self._resultado
        panel = self.quote_panel if cotizacion else self.results_panel
        prefijo = "Analisis_Interno_Cotizacion" if cotizacion else "Cruce_Precios"
        ruta = self._pedir_ruta("Exportar resultado", f"{prefijo}_{datetime.now():%Y%m%d_%H%M}.xlsx")
        if not ruta:
            return
        filas = panel.filas_visibles()
        todas = len(filas) == len(res.tabla)
        alcance = "todas las filas" if todas else f"{len(filas):,} filas del filtro activo".replace(",", ".")
        fn = excel_handler.exportar_analisis_interno if cotizacion else excel_handler.exportar_resultado
        self._exportar_en_hilo(fn, (res, ruta, None if todas else filas), ruta, alcance)

    def _exportar_cliente(self) -> None:
        res = self.quote_panel.res
        if res is None or self._hilo is not None:
            return
        cliente = self.solicitud_panel.cliente()
        if not cliente:
            self._aviso("Escriba el nombre del cliente / institución en la pestaña «Solicitud Cliente» "
                        "antes de exportar la cotización.", self.solicitud_panel)
            self.solicitud_panel.txt_cliente.setFocus()
            return
        if self._desactualizado:
            r = QMessageBox.question(self, "Exportar cotización",
                                     "Los datos cambiaron desde la última cotización. ¿Exportar de todos modos?")
            if r != QMessageBox.StandardButton.Yes:
                return
        limpio = "".join(ch if ch.isalnum() else "_" for ch in cliente).strip("_")[:40]
        ruta = self._pedir_ruta("Exportar cotización para el cliente",
                                f"Cotizacion_{limpio}_{datetime.now():%Y%m%d}.xlsx")
        if not ruta:
            return
        p = self.solicitud_panel
        self._exportar_en_hilo(
            lambda: excel_handler.exportar_cotizacion_cliente(
                res, ruta, cliente=cliente, fecha=p.fecha(), validez_dias=p.validez(), empresa=p.empresa()),
            (), ruta, "cotización del cliente")

    # ------------------------------------------------------------ tema
    def _alternar_tema(self) -> None:
        nueva = theme.OSCURO if theme.actual().nombre == "claro" else theme.CLARO
        theme.aplicar(QApplication.instance(), nueva)
        QSettings().setValue("tema", nueva.nombre)
        self.btn_tema.setText("Oscuro" if nueva.nombre == "claro" else "Claro")
        self.base_panel.modelo.refrescar_tema()
        self.solicitud_panel.modelo.refrescar_tema()
        self.quote_panel.refrescar_tema()
        for p in self.quotes_panel.paneles():
            p.modelo.refrescar_tema()
        self.results_panel.refrescar_tema()

    def closeEvent(self, ev):
        if self._hilo is not None:
            self._hilo.quit()
            self._hilo.wait(3000)
        super().closeEvent(ev)
