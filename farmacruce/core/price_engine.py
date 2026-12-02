"""Motor de cruce y cálculo de rentabilidad.

Flujo:
    motor = MotorCruce(opciones, base=df_base, modo=MODO_COMPLETO)
    motor.cruce_estandar()          # Pandas: CUM normalizado (+ INVIMA si falta CUM)
    motor.cruce_ia(progreso)        # opcional: Agentic-NLP + RapidFuzz para lo no cruzado
    res = motor.resultado()         # tabla unificada + detalle + resumen

Métricas simultáneas
    Cada cruce evalúa a la vez, de forma independiente, dos métricas sobre el
    mismo emparejamiento de productos:
        UND  -> PRECIO UND          (p. ej. 1 tableta)
        PRES -> PRECIO PRESENTACION (p. ej. la caja x 30)
    Un proveedor que solo cotizó la presentación compite en PRES y no afecta UND
    (y viceversa).

Fórmulas (por métrica M ∈ {UND, PRES})
    Modo completo (mi base vs opciones):
        DIF M ($)       = MI PRECIO M - PRECIO MIN M      (>0 = ahorro / margen a favor)
        % RENT M        = DIF M / MI PRECIO M
    Modo externo (opción vs opción):
        AHORRO M ($)    = 2º PRECIO M - PRECIO MIN M
        % AHORRO M      = AHORRO M / 2º PRECIO M
Los precios <= 0 o vacíos no compiten en su métrica.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import numpy as np
import pandas as pd

from farmacruce.core import native
from farmacruce.core.cum_cleaner import normalizar_cum_lote, normalizar_invima
from farmacruce.core.farma_matcher import FARMA_MATCH, FUZZY_MATCH, InventoryMatcher
from farmacruce.core.schema import COLUMNAS, CUM, DESC, INVIMA, P_PRES, P_UND

MODO_COMPLETO = "COMPLETO"
MODO_EXTERNO = "EXTERNO"
METRICA_UND = "UND"
METRICA_PRES = "PRES"
METRICAS = (METRICA_UND, METRICA_PRES)
PIVOTE_UNION = "UNION"
PIVOTE_OPCION1 = "OPCION1"

CUM_EXACTO = "CUM_EXACTO"
INVIMA_EXACTO = "INVIMA_EXACTO"
SIN_COINCIDENCIA = "SIN_COINCIDENCIA"
ORIGEN = "ORIGEN"  # el ítem pivote proviene de esta misma opción (modo externo)
METODOS_IA = {FARMA_MATCH, FUZZY_MATCH}
PRIORIDAD = {CUM_EXACTO: 0, INVIMA_EXACTO: 1, FARMA_MATCH: 2, FUZZY_MATCH: 3}

COL_PRODUCTO = "PRODUCTO"
COL_CUM = "CUM"
COL_INVIMA = "INVIMA"
COL_METODO = "MÉTODO"
COL_SCORE = "SCORE IA"
COL_MI_UND = "MI PRECIO UND"
COL_MI_PRES = "MI PRECIO PRES"


# Columnas de análisis por métrica (m = "UND" | "PRES")
def col_mejor(m: str) -> str:
    return f"MEJOR OPCIÓN {m}"


def col_min(m: str) -> str:
    return f"PRECIO MIN {m}"


def col_dif(m: str) -> str:
    return f"DIF {m} ($)"


def col_rent(m: str) -> str:
    return f"% RENT {m}"


def col_seg(m: str) -> str:
    return f"2ª OPCIÓN {m}"


def col_seg_p(m: str) -> str:
    return f"2º PRECIO {m}"


def col_ahorro(m: str) -> str:
    return f"AHORRO {m} ($)"


def col_pct_ahorro(m: str) -> str:
    return f"% AHORRO {m}"


def col_opcion(nombre: str, m: str) -> str:
    """Columna de precio de una opción en la métrica ``m``."""
    return f"{nombre} · {m}"


@dataclass
class Opcion:
    nombre: str
    tipo: str = "Proveedor"
    datos: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=COLUMNAS))


@dataclass
class ResultadoCruce:
    tabla: pd.DataFrame
    tipos: dict[str, str]              # columna -> text|cum|method|score|money|pct|option
    ganadores: list[tuple[str, ...]]   # por fila: columnas de precio ganadoras (una por métrica)
    tiene_ia: np.ndarray               # bool por fila
    tooltips: dict[tuple[int, str], str]
    detalle: pd.DataFrame
    opciones: list[tuple[str, str]]    # (nombre, tipo)
    modo: str
    ia_ejecutada: bool
    resumen: dict[str, float]
    bloques: dict[str, list[str]]      # métrica -> columnas de su bloque de análisis
    cols_mejor: list[str]              # MEJOR OPCIÓN UND / PRES
    cols_diferencia: list[str]         # DIF/AHORRO UND, DIF/AHORRO PRES
    cols_porcentaje: list[str]         # % RENT/AHORRO UND, % RENT/AHORRO PRES
    duracion: float = 0.0


def preparar_catalogo(df: pd.DataFrame | None, extras: list[str] | tuple[str, ...] = ()) -> pd.DataFrame:
    """Columnas estándar + CUM/INVIMA normalizados + precios numéricos.

    ``extras``: columnas adicionales que se conservan tal cual (p. ej. el stock
    por bodega de la base interna); si faltan se crean vacías. Las filas sin
    descripción, CUM ni INVIMA se descartan (la función es idempotente).
    """
    columnas = COLUMNAS + [c for c in extras if c not in COLUMNAS]
    df = pd.DataFrame(columns=columnas) if df is None else df.copy()
    for c in columnas:
        if c not in df.columns:
            df[c] = ""
    df = df[columnas].copy()
    for c in (DESC, CUM, INVIMA):
        df[c] = [native.as_text(v) for v in df[c]]
    df["_PUND"] = np.array([np.nan if v is None else v for v in native.parse_number_batch(df[P_UND])], dtype=float)
    df["_PPRES"] = np.array([np.nan if v is None else v for v in native.parse_number_batch(df[P_PRES])], dtype=float)
    df["CUM_NORM"] = normalizar_cum_lote(df[CUM])
    df["INVIMA_NORM"] = [normalizar_invima(v) for v in df[INVIMA]]
    vacio = (df[DESC] == "") & (df["CUM_NORM"] == "") & (df["INVIMA_NORM"] == "")
    return df[~vacio].reset_index(drop=True)


def _nombres_unicos(nombres: list[str]) -> list[str]:
    vistos: dict[str, int] = {}
    salida = []
    for i, n in enumerate(nombres):
        n = (n or "").strip() or f"OPCIÓN {i + 1}"
        base, k = n, 1
        while n.upper() in vistos:
            k += 1
            n = f"{base} ({k})"
        vistos[n.upper()] = i
        salida.append(n)
    return salida


class MotorCruce:
    def __init__(
        self,
        opciones: list[Opcion],
        base: pd.DataFrame | None = None,
        modo: str = MODO_COMPLETO,
        pivote: str = PIVOTE_UNION,
    ):
        if not opciones:
            raise ValueError("Cargue al menos una opción (proveedor o laboratorio).")
        self.modo = modo
        self.pivote_modo = pivote
        nombres = _nombres_unicos([o.nombre for o in opciones])
        self.opciones = [Opcion(n, o.tipo, preparar_catalogo(o.datos)) for n, o in zip(nombres, opciones)]
        if modo == MODO_COMPLETO:
            self.base = preparar_catalogo(base)
            if self.base.empty:
                raise ValueError("El modo completo requiere la Base Interna con datos.")
        else:
            self.base = None
            if sum(1 for o in self.opciones if not o.datos.empty) < 2 and pivote == PIVOTE_UNION:
                raise ValueError("El modo comparativo externo requiere al menos dos opciones con datos.")
        self.pivote = self._construir_pivote()
        n, k = len(self.pivote), len(self.opciones)
        self._idx = np.full((n, k), -1, dtype=np.int64)
        self._met = np.full((n, k), SIN_COINCIDENCIA, dtype=object)
        self._score = np.full((n, k), np.nan)
        self._src = self.pivote["_SRC"].to_numpy()
        self._ia = False

    # ------------------------------------------------------------------ pivote
    def _construir_pivote(self) -> pd.DataFrame:
        if self.modo == MODO_COMPLETO:
            p = self.base.copy()
            p["_SRC"] = -1
            p["_SRC_IDX"] = -1
            return p
        if self.pivote_modo == PIVOTE_OPCION1:
            p = self.opciones[0].datos.copy()
            p["_SRC"] = 0
            p["_SRC_IDX"] = np.arange(len(p))
            return p
        marcos = []
        for k, o in enumerate(self.opciones):
            if o.datos.empty:
                continue
            marcos.append(o.datos.assign(_SRC=k, _SRC_IDX=np.arange(len(o.datos))))
        p = pd.concat(marcos, ignore_index=True)
        desc_norm = native.normalize_text_batch(p[DESC])
        clave = np.where(
            p["CUM_NORM"] != "", "C:" + p["CUM_NORM"],
            np.where(p["INVIMA_NORM"] != "", "I:" + p["INVIMA_NORM"], "D:" + pd.Series(desc_norm)),
        )
        p["_CLAVE"] = clave
        return p.drop_duplicates("_CLAVE", keep="first").reset_index(drop=True)

    @staticmethod
    def _rango_precio(df: pd.DataFrame) -> np.ndarray:
        """Rango 1..n para desempatar filas candidatas (CUM repetido, IA): primero
        el PRECIO UND válido más bajo y, a igualdad o ausencia, el de presentación.
        Las filas sin ningún precio válido quedan al final."""
        n = len(df)
        und = df["_PUND"].to_numpy(dtype=float)
        pres = df["_PPRES"].to_numpy(dtype=float)
        with np.errstate(invalid="ignore"):
            und = np.where(und > 0, und, np.inf)
            pres = np.where(pres > 0, pres, np.inf)
        orden = np.lexsort((np.arange(n), pres, und))
        rango = np.empty(n, dtype=float)
        rango[orden] = np.arange(1, n + 1, dtype=float)
        return rango

    # ------------------------------------------------------- cruce estándar
    def cruce_estandar(self) -> None:
        """Regla 2.1: solo Pandas sobre CUM_NORM (+ INVIMA exacto si falta CUM)."""
        n = len(self.pivote)
        self._idx[:] = -1
        self._met[:] = SIN_COINCIDENCIA
        self._score[:] = np.nan
        piv = pd.DataFrame({
            "_pid": np.arange(n),
            "CUM_NORM": self.pivote["CUM_NORM"].to_numpy(),
            "INVIMA_NORM": self.pivote["INVIMA_NORM"].to_numpy(),
        })
        for k, op in enumerate(self.opciones):
            o = op.datos
            if o.empty:
                continue
            oc = o.assign(_oid=np.arange(len(o)), _ord=self._rango_precio(o)).sort_values(
                ["_ord", "_oid"], kind="stable")

            # 1) CUM exacto (si un CUM se repite en la cotización gana el más barato)
            oc_cum = oc.loc[oc["CUM_NORM"] != "", ["CUM_NORM", "_oid"]].drop_duplicates("CUM_NORM")
            m1 = piv[piv["CUM_NORM"] != ""].merge(oc_cum, on="CUM_NORM", how="inner")
            self._idx[m1["_pid"].to_numpy(), k] = m1["_oid"].to_numpy()
            self._met[m1["_pid"].to_numpy(), k] = CUM_EXACTO

            # 2) INVIMA exacto cuando el CUM viene vacío en alguno de los dos lados
            pend = piv[(self._idx[:, k] == -1) & (piv["INVIMA_NORM"] != "")]
            if not pend.empty:
                oi = oc.loc[oc["INVIMA_NORM"] != "", ["INVIMA_NORM", "CUM_NORM", "_oid", "_ord"]]
                oi = oi.rename(columns={"CUM_NORM": "_OCUM"})
                m2 = pend.merge(oi, on="INVIMA_NORM", how="inner")
                m2 = m2[(m2["CUM_NORM"] == "") | (m2["_OCUM"] == "")]
                m2 = m2.sort_values(["_pid", "_ord", "_oid"], kind="stable").drop_duplicates("_pid")
                self._idx[m2["_pid"].to_numpy(), k] = m2["_oid"].to_numpy()
                self._met[m2["_pid"].to_numpy(), k] = INVIMA_EXACTO

            # 3) En modo externo, el ítem pivote siempre se conoce en su opción de origen
            propios = (self._src == k) & (self._idx[:, k] == -1)
            if propios.any():
                self._idx[propios, k] = self.pivote["_SRC_IDX"].to_numpy()[propios]
                self._met[propios, k] = ORIGEN
        self._ia = False

    # ---------------------------------------------------------- cruce IA
    def cruce_ia(self, progreso: Callable[[int, int], None] | None = None) -> None:
        """Regla 2.2: Agentic-NLP + RapidFuzz solo para lo que no cruzó por código."""
        descripciones = self.pivote[DESC].to_numpy()
        tareas = []
        for k, op in enumerate(self.opciones):
            if op.datos.empty:
                continue
            filas = np.nonzero((self._idx[:, k] == -1) & (self._src != k))[0]
            filas = [r for r in filas if descripciones[r]]
            if filas:
                tareas.append((k, filas))
        total = sum(len(f) for _, f in tareas)
        hechos = 0
        if progreso:
            progreso(0, total)
        for k, filas in tareas:
            datos = self.opciones[k].datos
            matcher = InventoryMatcher(datos[DESC].tolist(), self._rango_precio(datos).tolist())
            for r in filas:
                c = matcher.buscar(descripciones[r])
                if c is not None:
                    self._idx[r, k] = c.indice
                    self._met[r, k] = c.metodo
                    self._score[r, k] = c.score
                hechos += 1
                if progreso and (hechos % 25 == 0 or hechos == total):
                    progreso(hechos, total)
        self._ia = True

    def coincidencias(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """(índice de fila en cada opción o -1, método, score IA) por fila del pivote.
        Matrices de forma (filas del pivote, opciones); copias de solo lectura."""
        return self._idx.copy(), self._met.copy(), self._score.copy()

    # ---------------------------------------------------------- resultado
    def _filas_visibles(self) -> np.ndarray:
        """En el pivote 'unión', oculta ítems que ya quedaron emparejados con
        una fila anterior (evita duplicar el mismo producto)."""
        n, k = self._idx.shape
        keep = np.ones(n, dtype=bool)
        if self.modo != MODO_EXTERNO or self.pivote_modo != PIVOTE_UNION:
            return keep
        reclamados: set[tuple[int, int]] = set()
        src_idx = self.pivote["_SRC_IDX"].to_numpy()
        for r in range(n):
            propio = (int(self._src[r]), int(src_idx[r]))
            if propio in reclamados:
                keep[r] = False
                continue
            for j in range(k):
                if j != self._src[r] and self._idx[r, j] >= 0:
                    reclamados.add((j, int(self._idx[r, j])))
        return keep

    def resultado(self) -> ResultadoCruce:
        keep = self._filas_visibles()
        piv = self.pivote[keep].reset_index(drop=True)
        idx, met, score, src = self._idx[keep], self._met[keep], self._score[keep], self._src[keep]
        n, k = idx.shape
        nombres = [o.nombre for o in self.opciones]
        nombres_arr = np.array(nombres, dtype=object)
        completo = self.modo == MODO_COMPLETO

        p_und = np.full((n, k), np.nan)
        p_pres = np.full((n, k), np.nan)
        for j, op in enumerate(self.opciones):
            ok = idx[:, j] >= 0
            if ok.any():
                p_und[ok, j] = op.datos["_PUND"].to_numpy()[idx[ok, j]]
                p_pres[ok, j] = op.datos["_PPRES"].to_numpy()[idx[ok, j]]
        precios = {METRICA_UND: p_und, METRICA_PRES: p_pres}
        ref_base = {METRICA_UND: "_PUND", METRICA_PRES: "_PPRES"}

        # Método y score por fila (excluye la opción de origen del propio ítem)
        externo = (idx >= 0) & (np.arange(k)[None, :] != src[:, None])
        prioridad = np.vectorize(lambda m: PRIORIDAD.get(m, 9), otypes=[int])(met) if n and k else np.zeros((n, k), int)
        prioridad = np.where(externo, prioridad, 99)
        mejor_prio = prioridad.min(axis=1) if k else np.full(n, 99)
        inverso = {v: m for m, v in PRIORIDAD.items()}
        metodo_fila = [inverso.get(int(p), SIN_COINCIDENCIA) for p in mejor_prio]
        es_ia = externo & ((met == FARMA_MATCH) | (met == FUZZY_MATCH))
        tiene_ia = es_ia.any(axis=1) if k else np.zeros(n, dtype=bool)
        with np.errstate(all="ignore"):
            score_fila = np.where(tiene_ia, np.nanmin(np.where(es_ia, score, np.inf), axis=1) if k else np.nan, np.nan)

        tabla = pd.DataFrame({
            COL_PRODUCTO: piv[DESC].to_numpy(),
            COL_CUM: np.where(piv["CUM_NORM"] != "", piv["CUM_NORM"], piv[CUM]),
            COL_INVIMA: piv[INVIMA].to_numpy(),
            COL_METODO: metodo_fila,
            COL_SCORE: score_fila,
        })
        tipos = {COL_PRODUCTO: "text", COL_CUM: "cum", COL_INVIMA: "cum", COL_METODO: "method", COL_SCORE: "score"}
        if completo:
            tabla[COL_MI_UND] = piv["_PUND"].to_numpy()
            tabla[COL_MI_PRES] = piv["_PPRES"].to_numpy()
            tipos[COL_MI_UND] = tipos[COL_MI_PRES] = "money"

        for j, nombre in enumerate(nombres):
            for m in METRICAS:
                tabla[col_opcion(nombre, m)] = precios[m][:, j]
                tipos[col_opcion(nombre, m)] = "money"

        # Análisis independiente por métrica: cada una tiene su propio ranking,
        # de modo que un precio vacío/<=0 en una métrica no afecta a la otra.
        ganadores: list[list[str]] = [[] for _ in range(n)]
        bloques: dict[str, list[str]] = {}
        cols_mejor, cols_dif, cols_pct = [], [], []
        ahorro: dict[str, float] = {}
        for m in METRICAS:
            with np.errstate(invalid="ignore"):
                valido = np.where(precios[m] > 0, precios[m], np.inf)
            orden = np.argsort(valido, axis=1, kind="stable")
            ordenado = np.take_along_axis(valido, orden, axis=1)
            p_min = ordenado[:, 0]
            hay_min = np.isfinite(p_min)
            mejor = orden[:, 0]

            c_mejor, c_min = col_mejor(m), col_min(m)
            tabla[c_mejor] = np.where(hay_min, nombres_arr[mejor], "")
            tabla[c_min] = np.where(hay_min, p_min, np.nan)
            tipos[c_mejor], tipos[c_min] = "option", "money"
            bloque = [c_mejor, c_min]

            with np.errstate(all="ignore"):
                if completo:
                    ref = piv[ref_base[m]].to_numpy(dtype=float)
                    ok = hay_min & (ref > 0)
                    dif = np.where(ok, ref - p_min, np.nan)
                    pct = np.where(ok, dif / np.where(ok, ref, 1), np.nan)
                    c_dif, c_pct = col_dif(m), col_rent(m)
                else:
                    p_seg = ordenado[:, 1] if k > 1 else np.full(n, np.inf)
                    hay_seg = hay_min & np.isfinite(p_seg)
                    seg = orden[:, 1] if k > 1 else np.zeros(n, dtype=int)
                    c_seg, c_seg_p = col_seg(m), col_seg_p(m)
                    tabla[c_seg] = np.where(hay_seg, nombres_arr[seg], "")
                    tabla[c_seg_p] = np.where(hay_seg, p_seg, np.nan)
                    tipos[c_seg], tipos[c_seg_p] = "option", "money"
                    bloque += [c_seg, c_seg_p]
                    dif = np.where(hay_seg, p_seg - p_min, np.nan)
                    pct = np.where(hay_seg, dif / np.where(hay_seg, p_seg, 1), np.nan)
                    c_dif, c_pct = col_ahorro(m), col_pct_ahorro(m)
            tabla[c_dif], tabla[c_pct] = dif, pct
            tipos[c_dif], tipos[c_pct] = "money", "pct"
            bloque += [c_dif, c_pct]
            bloques[m] = bloque
            cols_mejor.append(c_mejor)
            cols_dif.append(c_dif)
            cols_pct.append(c_pct)
            ahorro[m] = float(np.nansum(np.where(dif > 0, dif, 0.0)))
            for r in np.nonzero(hay_min)[0]:
                ganadores[r].append(col_opcion(nombres[mejor[r]], m))

        # Detalle (formato largo) + tooltips de cada celda de precio (vectorizado por opción)
        partes, tooltips = [], {}
        productos = piv[DESC].to_numpy(dtype=object)
        for j, op in enumerate(self.opciones):
            filas = np.nonzero(idx[:, j] >= 0)[0]
            if not len(filas):
                continue
            o = op.datos
            sel = idx[filas, j]
            cum_o = o["CUM_NORM"].to_numpy(dtype=object)[sel]
            desc_o = o[DESC].to_numpy(dtype=object)[sel]
            parte = pd.DataFrame({
                "FILA": filas + 1, "PRODUCTO": productos[filas], "OPCIÓN": op.nombre, "TIPO": op.tipo,
                "MÉTODO": met[filas, j], "SCORE IA": score[filas, j], "DESCRIPCIÓN EN OPCIÓN": desc_o,
                "CUM EN OPCIÓN": np.where(cum_o != "", cum_o, o[CUM].to_numpy(dtype=object)[sel]),
                "INVIMA EN OPCIÓN": o[INVIMA].to_numpy(dtype=object)[sel],
                "PRECIO UND": o["_PUND"].to_numpy()[sel], "PRECIO PRESENTACION": o["_PPRES"].to_numpy()[sel],
            })
            partes.append(parte)
            c_und, c_pres = col_opcion(op.nombre, METRICA_UND), col_opcion(op.nombre, METRICA_PRES)
            cab = f"{op.nombre} ({op.tipo})"
            for r, d, c, m, s in zip(filas, desc_o, cum_o, met[filas, j], score[filas, j]):
                txt = f"{cab}\n{d}\nCUM {c or '—'} · {m}" + ("" if s != s else f" · score {s:.1f}")
                tooltips[(int(r), c_und)] = txt
                tooltips[(int(r), c_pres)] = txt
        columnas_det = ["FILA", "PRODUCTO", "OPCIÓN", "TIPO", "MÉTODO", "SCORE IA", "DESCRIPCIÓN EN OPCIÓN",
                        "CUM EN OPCIÓN", "INVIMA EN OPCIÓN", "PRECIO UND", "PRECIO PRESENTACION"]
        detalle = (pd.concat(partes, ignore_index=True).sort_values(["FILA", "OPCIÓN"], kind="stable")
                   .reset_index(drop=True) if partes else pd.DataFrame(columns=columnas_det))

        metodos = np.array(metodo_fila, dtype=object)
        resumen = {
            "items": float(n),
            "con_coincidencia": float((metodos != SIN_COINCIDENCIA).sum()),
            "ia": float(tiene_ia.sum()),
            "sin_coincidencia": float((metodos == SIN_COINCIDENCIA).sum()),
            "ahorro_und": ahorro[METRICA_UND],
            "ahorro_pres": ahorro[METRICA_PRES],
        }
        return ResultadoCruce(
            tabla=tabla, tipos=tipos, ganadores=[tuple(g) for g in ganadores], tiene_ia=tiene_ia,
            tooltips=tooltips, detalle=detalle, opciones=[(o.nombre, o.tipo) for o in self.opciones],
            modo=self.modo, ia_ejecutada=self._ia, resumen=resumen, bloques=bloques,
            cols_mejor=cols_mejor, cols_diferencia=cols_dif, cols_porcentaje=cols_pct,
        )


def ejecutar_cruce(
    opciones: list[Opcion],
    base: pd.DataFrame | None = None,
    modo: str = MODO_COMPLETO,
    pivote: str = PIVOTE_UNION,
    usar_ia: bool = False,
    progreso: Callable[[int, int], None] | None = None,
) -> ResultadoCruce:
    motor = MotorCruce(opciones, base=base, modo=modo, pivote=pivote)
    motor.cruce_estandar()
    if usar_ia:
        motor.cruce_ia(progreso)
    return motor.resultado()


__all__ = [
    "Opcion", "MotorCruce", "ResultadoCruce", "ejecutar_cruce", "preparar_catalogo",
    "MODO_COMPLETO", "MODO_EXTERNO", "METRICA_UND", "METRICA_PRES", "METRICAS", "PIVOTE_UNION", "PIVOTE_OPCION1",
    "col_mejor", "col_min", "col_dif", "col_rent", "col_seg", "col_seg_p", "col_ahorro", "col_pct_ahorro",
    "col_opcion",
    "CUM_EXACTO", "INVIMA_EXACTO", "FARMA_MATCH", "FUZZY_MATCH", "SIN_COINCIDENCIA",
]
