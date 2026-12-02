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
from farmacruce.io import excel_handler
from farmacruce.ui import theme
from farmacruce.ui.panels import BasePanel, QuotesPanel, ResultsPanel, boton, etiqueta
from farmacruce.ui.workers import CruceWorker, TareaWorker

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
        self._resultado = None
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
        self.base_panel = BasePanel()
        self.quotes_panel = QuotesPanel()
        self.results_panel = ResultsPanel()
        self.tabs.addTab(self.base_panel, "Base Interna")
        self.tabs.addTab(self.quotes_panel, "Cotizaciones")
        self.tabs.addTab(self.results_panel, "Resultados")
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
        self.btn_modo_completo.setProperty("segPos", "left")
        self.btn_modo_externo.setProperty("segPos", "right")
        self.btn_modo_completo.setToolTip("Cruza mi catálogo interno contra todas las opciones cargadas")
        self.btn_modo_externo.setToolTip("Compara opciones entre sí, sin necesidad de base interna")
        self.grupo_modo = QButtonGroup(self)
        for b in (self.btn_modo_completo, self.btn_modo_externo):
            b.setCheckable(True)
            self.grupo_modo.addButton(b)
        self.btn_modo_completo.setChecked(True)
        self.grupo_modo.buttonClicked.connect(lambda _: self._modo_cambiado())
        seg = QHBoxLayout()
        seg.setSpacing(0)
        seg.addWidget(self.btn_modo_completo)
        seg.addWidget(self.btn_modo_externo)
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
        return MODO_COMPLETO if self.btn_modo_completo.isChecked() else MODO_EXTERNO

    def _modo_cambiado(self) -> None:
        completo = self._modo() == MODO_COMPLETO
        self.cmb_pivote.setVisible(not completo)
        self.barra.reacomodar()  # el combo de pivote cambia el ancho necesario
        self.base_panel.set_requerida(completo)
        self.tabs.setTabText(0, "Base Interna" if completo else "Base Interna (no requerida)")
        self._marcar_desactualizado()

    def _marcar_desactualizado(self, *_):
        if self._resultado is not None and not self._desactualizado:
            self._desactualizado = True
            self.lbl_estado.setText("Los datos cambiaron: vuelva a comparar para actualizar resultados.")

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
        base = self.base_panel.dataframe() if modo == MODO_COMPLETO else None
        if modo == MODO_COMPLETO and (base is None or base.empty):
            self._aviso("Cargue o pegue su Base Interna, o cambie al modo «Proveedor vs Proveedor».", 0)
            return
        if not opciones:
            self._aviso("Cargue o pegue al menos una cotización en la pestaña Cotizaciones.", 1)
            return
        pivote = self.cmb_pivote.currentData()
        if modo == MODO_EXTERNO and len(opciones) < 2:
            self._aviso("El modo comparativo externo necesita al menos dos opciones con datos.", 1)
            return

        self._ocupado(True, "Coincidencia IA / Molécula…" if usar_ia else "Comparando precios…")
        # Se cruzan siempre ambas métricas (PRECIO UND y PRECIO PRESENTACION) a la vez.
        worker = CruceWorker(opciones, base, modo, pivote, usar_ia)
        worker.progreso.connect(self._on_progreso)
        self._lanzar(worker, self._on_terminado, self._on_error)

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

    def _aviso(self, texto: str, pestaña: int) -> None:
        self.tabs.setCurrentIndex(pestaña)
        QMessageBox.information(self, "FarmaCruce", texto)

    def _ocupado(self, ocupado: bool, texto: str = "") -> None:
        for b in (self.btn_comparar, self.btn_ia, self.btn_exportar):
            b.setEnabled(not ocupado and (b is not self.btn_exportar or self._resultado is not None))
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
    def _exportar(self) -> None:
        if self._resultado is None or self._hilo is not None:
            return
        carpeta = Path(str(QSettings().value("ultima_carpeta", str(Path.home()))))
        sugerido = carpeta / f"Cruce_Precios_{datetime.now():%Y%m%d_%H%M}.xlsx"
        ruta, _ = QFileDialog.getSaveFileName(self, "Exportar resultado", str(sugerido), "Excel (*.xlsx)")
        if not ruta:
            return
        QSettings().setValue("ultima_carpeta", str(Path(ruta).parent))
        filas = self.results_panel.filas_visibles()
        todas = len(filas) == len(self._resultado.tabla)
        alcance = "todas las filas" if todas else f"{len(filas):,} filas del filtro activo".replace(",", ".")
        self._ocupado(True, f"Exportando {alcance}…")

        def ok(_):
            self._ocupado(False)
            self.lbl_estado.setText(f"Exportado ({alcance}): {ruta}")

        def fallo(msg):
            self._ocupado(False)
            self.lbl_estado.setText("La exportación no se completó.")
            QMessageBox.critical(self, "Exportar",
                                 f"No se pudo guardar el archivo (¿está abierto en Excel?):\n{msg}")

        worker = TareaWorker(excel_handler.exportar_resultado, self._resultado, ruta, None if todas else filas)
        self._lanzar(worker, ok, fallo)

    # ------------------------------------------------------------ tema
    def _alternar_tema(self) -> None:
        nueva = theme.OSCURO if theme.actual().nombre == "claro" else theme.CLARO
        theme.aplicar(QApplication.instance(), nueva)
        QSettings().setValue("tema", nueva.nombre)
        self.btn_tema.setText("Oscuro" if nueva.nombre == "claro" else "Claro")
        self.base_panel.modelo.refrescar_tema()
        for p in self.quotes_panel.paneles():
            p.modelo.refrescar_tema()
        self.results_panel.refrescar_tema()

    def closeEvent(self, ev):
        if self._hilo is not None:
            self._hilo.quit()
            self._hilo.wait(3000)
        super().closeEvent(ev)
