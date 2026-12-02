"""Modelo de la vista interna de Cotización a Clientes (auditoría y compras).

Solo lectura salvo la columna MARGEN ELEGIDO, editable por fila: el usuario
escribe un porcentaje («12», «12,5 %»); vacío restablece el margen por defecto.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt, Signal

from farmacruce.core import native
from farmacruce.core import quote_engine as q
from farmacruce.ui import theme
from farmacruce.ui.results_model import ROL_ORDEN, fmt_cop, fmt_pct

FILTRO_TODOS = "TODOS"
FILTRO_STOCK = "STOCK"
FILTRO_COMPRAR = "COMPRAR"
FILTRO_SIN = "SIN"
FILTROS = [
    (FILTRO_TODOS, "Todos"),
    (FILTRO_STOCK, "En Stock"),
    (FILTRO_COMPRAR, "Comprar a Proveedor"),
    (FILTRO_SIN, "Sin Coincidencia"),
]
_ESTADO_TXT = {q.DISPONIBLE: "Disponible", q.PARCIAL: "Parcial", q.COMPRAR: "Comprar"}


def _vacio(v) -> bool:
    return v is None or (isinstance(v, float) and math.isnan(v)) or v == ""


def fmt_cantidad(v: float) -> str:
    v = float(v)
    s = f"{v:,.0f}" if v.is_integer() else f"{v:,.2f}"
    return s.replace(",", "§").replace(".", ",").replace("§", ".")


def leer_porcentaje(texto) -> float | None:
    """«15», «15 %», «12,5» -> 0.15 / 0.125. Vacío -> None."""
    t = native.as_text(texto).replace("%", "").strip()
    if not t:
        return None
    v = native.parse_number(t)
    if v is None:
        raise ValueError(f"«{texto}» no es un porcentaje válido.")
    return v / 100.0


class QuoteModel(QAbstractTableModel):
    margen_editado = Signal(int, object)   # fila, margen (float) o None = por defecto

    def __init__(self, parent=None):
        super().__init__(parent)
        self.res: q.ResultadoCotizacion | None = None
        self._cols: list[str] = []
        self._tipos: list[str] = []
        self._valores: list[list] = []
        self._texto: list[list[str]] = []
        self._j_margen = self._j_estado = self._j_precio = -1
        self._j_utilidad: set[int] = set()
        self._j_costos: set[int] = set()
        self._fuentes()

    def _fuentes(self):
        self._mono = theme.fuente_mono()
        self._mono_b = theme.fuente_mono(negrita=True)
        self._ui_b = theme.fuente_ui(10, negrita=True)

    # ------------------------------------------------------------ datos
    def set_resultado(self, res: q.ResultadoCotizacion | None) -> None:
        """Reemplaza el resultado. Si las columnas no cambian (p. ej. al editar un
        margen) se actualizan los valores en sitio, sin perder orden ni scroll."""
        mismas = res is not None and self.res is not None and list(res.tabla.columns) == self._cols \
            and len(res.tabla) == len(self._valores)
        if not mismas:
            self.beginResetModel()
        self.res = res
        if res is None:
            self._cols, self._tipos, self._valores, self._texto = [], [], [], []
        else:
            t = res.tabla
            self._cols = list(t.columns)
            self._tipos = [res.tipos.get(c, "text") for c in self._cols]
            self._valores = t.to_numpy(dtype=object).tolist()
            self._texto = [[self._formatear(v, tp) for v, tp in zip(f, self._tipos)] for f in self._valores]
            pos = {c: j for j, c in enumerate(self._cols)}
            self._j_margen = pos[q.COL_MARGEN]
            self._j_estado = pos[q.COL_ESTADO]
            self._j_precio = pos[q.COL_PRECIO_VENTA]
            self._j_utilidad = {j for c, j in pos.items() if c.startswith("UTILIDAD")}
            self._j_costos = {pos[q.COL_COSTO_UND], pos[q.COL_COSTO_PRES], pos[q.COL_COSTO_REF]}
        if mismas:
            self.dataChanged.emit(self.index(0, 0), self.index(self.rowCount() - 1, self.columnCount() - 1))
        else:
            self.endResetModel()

    @staticmethod
    def _formatear(v, tipo: str) -> str:
        if _vacio(v):
            return ""
        if tipo == "money":
            return fmt_cop(float(v))
        if tipo == "pct":
            return fmt_pct(float(v))
        if tipo == "score":
            return f"{float(v):.1f}"
        if tipo == "qty":
            return fmt_cantidad(v)
        if tipo == "state":
            return _ESTADO_TXT.get(v, str(v))
        return str(v)

    # ------------------------------------------------------------ Qt
    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._valores)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._cols)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and self.res is not None:
            col = self._cols[section]
            if role == Qt.ItemDataRole.DisplayRole:
                return col  # la columna editable se distingue por su fondo y su tooltip
            if role == Qt.ItemDataRole.ToolTipRole:
                for bloque, cols in self.res.bloques.items():
                    if col in cols:
                        extra = ""
                        if col.startswith("PVP"):
                            extra = ("\nMargen bruto real sobre venta: PVP = Costo / (1 - m)"
                                     if self.res.config.formula == q.FORMULA_MARGEN
                                     else "\nMarkup directo sobre costo: PVP = Costo × (1 + m)")
                        if section == self._j_margen:
                            extra = "\nDoble clic para ajustar el margen de una fila (vacío = margen por defecto)."
                        return bloque + extra
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return str(section + 1) if orientation == Qt.Orientation.Vertical else None
        return None

    def flags(self, index):
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        f = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if index.column() == self._j_margen:
            f |= Qt.ItemFlag.ItemIsEditable
        return f

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if role != Qt.ItemDataRole.EditRole or index.column() != self._j_margen:
            return False
        self.margen_editado.emit(index.row(), value)
        return True

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or self.res is None:
            return None
        r, c = index.row(), index.column()
        tipo = self._tipos[c]
        v = self._valores[r][c]
        if role == Qt.ItemDataRole.DisplayRole:
            return self._texto[r][c]
        if role == Qt.ItemDataRole.EditRole:
            return "" if _vacio(v) else f"{float(v) * 100:g}".replace(".", ",")
        if role == ROL_ORDEN:
            if tipo in ("money", "pct", "score", "qty"):
                return -math.inf if _vacio(v) else float(v)
            return "" if _vacio(v) else str(v)
        if role == Qt.ItemDataRole.TextAlignmentRole:
            if tipo in ("money", "pct", "score", "cum", "qty"):
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        ajustado = c == self._j_margen and r in self.res.config.margenes_fila
        if role == Qt.ItemDataRole.FontRole:
            if c == self._j_precio or ajustado:
                return self._mono_b
            if tipo in ("money", "pct", "score", "cum", "qty"):
                return self._mono
            if tipo == "state":
                return self._ui_b
            return None
        if role == Qt.ItemDataRole.BackgroundRole:
            if c == self._j_estado:
                return theme.color({q.DISPONIBLE: "win_bg", q.PARCIAL: "warn_bg", q.COMPRAR: "neg_bg"}[v])
            if c == self._j_precio and not _vacio(v):
                return theme.color("win_bg")
            if c == self._j_margen:
                return theme.color("header_bg")
            return None
        if role == Qt.ItemDataRole.ForegroundRole:
            if c == self._j_estado:
                return theme.color({q.DISPONIBLE: "win_text", q.PARCIAL: "warn", q.COMPRAR: "neg"}[v])
            if c == self._j_precio:
                return theme.color("win_text")
            if c in self._j_utilidad and not _vacio(v):
                return theme.color("pos") if float(v) > 0 else (theme.color("neg") if float(v) < 0 else None)
            if tipo == "method" and v == q.SIN_COINCIDENCIA:
                return theme.color("muted")
            return None
        if role == Qt.ItemDataRole.ToolTipRole:
            return self._tooltip(r, c)
        return None

    def _tooltip(self, r: int, c: int) -> str | None:
        cr = self.res.cruce
        if c in self._j_costos:
            origen = self.res.origen[r]
            if origen == q.ORIGEN_PROVEEDOR:
                return (f"Mejor proveedor por unidad: {cr.prov_und_nombre[r] or '—'}\n"
                        f"Mejor proveedor por presentación: {cr.prov_pres_nombre[r] or '—'}")
            return f"Origen del costo: {origen}"
        if c == self._j_estado:
            bodega = "B (unidades)" if cr.tipo[r] == q.TIPO_UND else "A (cajas)"
            return f"Cobertura evaluada con la Bodega {bodega}. La Bodega C es informativa."
        if c == self._j_margen:
            return ("Margen ajustado para esta fila (vacío = margen por defecto)"
                    if r in self.res.config.margenes_fila else "Margen por defecto · doble clic para ajustar")
        return None

    # ------------------------------------------------------------ filtros
    def acepta(self, r: int, filtro: str) -> bool:
        if self.res is None or filtro == FILTRO_TODOS:
            return True
        estado, sin = self.res.estado[r], bool(self.res.sin_coincidencia[r])
        if filtro == FILTRO_STOCK:
            return estado == q.DISPONIBLE
        if filtro == FILTRO_COMPRAR:
            return estado != q.DISPONIBLE and not sin
        if filtro == FILTRO_SIN:
            return sin
        return True

    def texto_busqueda(self, r: int) -> str:
        t = self._texto[r]
        return " ".join((t[1], t[2], t[5], t[6])).upper()

    def conteos(self) -> dict[str, int]:
        n = len(self._valores)
        return {f: sum(1 for r in range(n) if self.acepta(r, f)) for f, _ in FILTROS}

    def refrescar_tema(self):
        self._fuentes()
        if self._valores:
            self.dataChanged.emit(self.index(0, 0), self.index(self.rowCount() - 1, self.columnCount() - 1))


class QuoteFilter(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.filtro = FILTRO_TODOS
        self.busqueda = ""
        self.setSortRole(ROL_ORDEN)
        self.setDynamicSortFilter(False)

    def _refiltrar(self, cambio) -> None:
        if hasattr(self, "beginFilterChange"):
            self.beginFilterChange()
            cambio()
            self.endFilterChange()
        else:
            cambio()
            self.invalidateFilter()

    def set_filtro(self, filtro: str) -> None:
        self._refiltrar(lambda: setattr(self, "filtro", filtro))

    def set_busqueda(self, texto: str) -> None:
        self._refiltrar(lambda: setattr(self, "busqueda", " ".join(texto.upper().split())))

    def filterAcceptsRow(self, fila, parent):
        m: QuoteModel = self.sourceModel()  # type: ignore[assignment]
        if not m.acepta(fila, self.filtro):
            return False
        if self.busqueda:
            return all(p in m.texto_busqueda(fila) for p in self.busqueda.split())
        return True

    def filas_visibles(self) -> list[int]:
        return [self.mapToSource(self.index(i, 0)).row() for i in range(self.rowCount())]
