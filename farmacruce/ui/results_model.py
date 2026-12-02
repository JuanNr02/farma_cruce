"""Modelo de solo lectura para la tabla de resultados unificada + filtros."""
from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt

from farmacruce.core.price_engine import COL_METODO, SIN_COINCIDENCIA, ResultadoCruce
from farmacruce.ui import theme

ROL_ORDEN = Qt.ItemDataRole.UserRole + 1

FILTRO_TODOS = "TODOS"
FILTRO_CON = "CON"
FILTRO_IA = "IA"
FILTRO_SIN = "SIN"
FILTRO_AHORRO = "AHORRO"


def fmt_cop(v: float) -> str:
    s = f"{abs(v):,.2f}".replace(",", "§").replace(".", ",").replace("§", ".")
    return f"-$ {s}" if v < 0 else f"$ {s}"


def fmt_pct(v: float) -> str:
    return f"{v * 100:,.2f} %".replace(".", ",")


def _vacio(v) -> bool:
    return v is None or (isinstance(v, float) and math.isnan(v)) or v == ""


class ResultsModel(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.res: ResultadoCruce | None = None
        self._cols: list[str] = []
        self._tipos: list[str] = []
        self._valores: list[list] = []
        self._texto: list[list[str]] = []
        self._ganador: list[set[int]] = []      # por fila: columnas ganadoras (UND y PRES)
        self._dif: np.ndarray = np.empty((0, 0))  # filas x métricas
        self._metodo: list[str] = []
        self._j_mejor: set[int] = set()
        self._j_color: set[int] = set()
        self._j_metodo = -1
        self._actualizar_fuentes()

    def _actualizar_fuentes(self):
        self._mono = theme.fuente_mono()
        self._mono_b = theme.fuente_mono(negrita=True)
        self._ui_b = theme.fuente_ui(10, negrita=True)

    def set_resultado(self, res: ResultadoCruce | None) -> None:
        self.beginResetModel()
        self.res = res
        if res is None:
            self._cols, self._tipos, self._valores, self._texto = [], [], [], []
            self._ganador, self._metodo, self._dif = [], [], np.empty((0, 0))
            self._j_mejor, self._j_color, self._j_metodo = set(), set(), -1
        else:
            t = res.tabla
            self._cols = list(t.columns)
            self._tipos = [res.tipos.get(c, "text") for c in self._cols]
            self._valores = t.to_numpy(dtype=object).tolist()
            self._texto = [[self._formatear(v, tp) for v, tp in zip(fila, self._tipos)] for fila in self._valores]
            pos = {c: j for j, c in enumerate(self._cols)}
            self._ganador = [{pos[g] for g in gs if g in pos} for gs in res.ganadores]
            self._metodo = t[COL_METODO].tolist()
            self._dif = t[res.cols_diferencia].to_numpy(dtype=float)
            self._j_color = {pos[c] for c in (*res.cols_diferencia, *res.cols_porcentaje) if c in pos}
            self._j_mejor = {pos[c] for c in res.cols_mejor if c in pos}
            self._j_metodo = pos[COL_METODO]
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
        return str(v)

    # ------------------------------------------------------------------ Qt
    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._valores)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._cols)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.ToolTipRole and orientation == Qt.Orientation.Horizontal and self.res:
            col = self._cols[section]
            if col in self.res.bloques.get("UND", ()):
                return "Análisis unitario · PRECIO UND (p. ej. 1 tableta)"
            if col in self.res.bloques.get("PRES", ()):
                return "Análisis por presentación · PRECIO PRESENTACION (p. ej. caja completa)"
            return None
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if orientation == Qt.Orientation.Horizontal:
            return self._cols[section]
        return str(section + 1)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        r, c = index.row(), index.column()
        tipo = self._tipos[c]
        if role == Qt.ItemDataRole.DisplayRole:
            return self._texto[r][c]
        if role == ROL_ORDEN:
            v = self._valores[r][c]
            if tipo in ("money", "pct", "score"):
                return -math.inf if _vacio(v) else float(v)
            return "" if _vacio(v) else str(v)
        if role == Qt.ItemDataRole.TextAlignmentRole:
            if tipo in ("money", "pct", "score", "cum"):
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        ganador = c in self._ganador[r]
        mejor = c in self._j_mejor and bool(self._texto[r][c])
        if role == Qt.ItemDataRole.FontRole:
            if tipo in ("money", "pct", "score", "cum"):
                return self._mono_b if ganador else self._mono
            if mejor or tipo == "method":
                return self._ui_b if mejor else None
            return None
        if role == Qt.ItemDataRole.BackgroundRole:
            if ganador or mejor:
                return theme.color("win_bg")
            return None
        if role == Qt.ItemDataRole.ForegroundRole:
            if ganador or mejor:
                return theme.color("win_text")
            if c in self._j_color:
                v = self._valores[r][c]
                if not _vacio(v):
                    return theme.color("pos") if float(v) > 0 else (theme.color("neg") if float(v) < 0 else None)
            if c == self._j_metodo:
                return theme.color("muted") if self._metodo[r] == SIN_COINCIDENCIA else theme.color("accent")
            return None
        if role == Qt.ItemDataRole.ToolTipRole and self.res is not None:
            return self.res.tooltips.get((r, self._cols[c]))
        return None

    # ------------------------------------------------------------ helpers
    def acepta(self, r: int, filtro: str) -> bool:
        if filtro == FILTRO_TODOS:
            return True
        if filtro == FILTRO_CON:
            return self._metodo[r] != SIN_COINCIDENCIA
        if filtro == FILTRO_SIN:
            return self._metodo[r] == SIN_COINCIDENCIA
        if filtro == FILTRO_IA:
            return bool(self.res is not None and self.res.tiene_ia[r])
        if filtro == FILTRO_AHORRO:
            # Ahorro/margen positivo en cualquiera de las dos métricas (UND o PRES).
            return bool((self._dif[r] > 0).any())
        return True

    def texto_busqueda(self, r: int) -> str:
        return " ".join(self._texto[r][:3]).upper()

    def conteos(self) -> dict[str, int]:
        n = len(self._valores)
        return {f: sum(1 for r in range(n) if self.acepta(r, f))
                for f in (FILTRO_TODOS, FILTRO_CON, FILTRO_IA, FILTRO_SIN, FILTRO_AHORRO)}

    def refrescar_tema(self):
        self._actualizar_fuentes()
        if self._valores:
            self.dataChanged.emit(self.index(0, 0), self.index(self.rowCount() - 1, self.columnCount() - 1))


class ResultsFilter(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.filtro = FILTRO_TODOS
        self.busqueda = ""
        self.setSortRole(ROL_ORDEN)
        self.setDynamicSortFilter(False)

    def _refiltrar(self, cambio) -> None:
        # Qt >= 6.9 recomienda begin/endFilterChange; invalidateFilter en versiones previas.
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
        m: ResultsModel = self.sourceModel()  # type: ignore[assignment]
        if not m.acepta(fila, self.filtro):
            return False
        if self.busqueda:
            return all(p in m.texto_busqueda(fila) for p in self.busqueda.split())
        return True

    def filas_visibles(self) -> list[int]:
        return [self.mapToSource(self.index(i, 0)).row() for i in range(self.rowCount())]
