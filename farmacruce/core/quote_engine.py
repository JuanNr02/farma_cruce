"""Motor de Cotización a Clientes: homologación, stock por bodega, abastecimiento y precios.

Dos etapas, para que la UI recalcule precios al instante sin volver a cruzar:

    cruce = cruzar_solicitud(solicitud, base, proveedores, usar_ia=False)   # pesado
    res = calcular_cotizacion(cruce, ConfigPrecios(...))                     # instantáneo

Etapa 1 · cruce (reutiliza ``MotorCruce``: CUM normalizado -> INVIMA exacto ->
IA/molécula opcional con ``InventoryMatcher``). La solicitud del cliente es el
pivote; la Base Interna y cada proveedor/laboratorio son "opciones".

Stock por bodega (las bodegas NO se suman: manejan distinta unidad de medida)
    Solicitud por UNIDAD        -> se cubre con la Bodega B (dispensación / unidad mínima)
    Solicitud por PRESENTACIÓN  -> se cubre con la Bodega A (empaque / cajas)
    Bodega C (adicional)        -> informativa: se muestra, no cubre automáticamente
    Estado: DISPONIBLE_INTERNO (stock >= cantidad) · PARCIAL_INTERNO (0 < stock < cantidad)
            · SIN_STOCK_COMPRAR (stock 0 o sin coincidencia en la base).

Etapa 2 · costo base y precios de venta
    Stock suficiente  -> costo propio de la Base Interna (o el mejor proveedor si
                         es más barato y la opción está activa).
    Stock insuficiente-> mejor proveedor/laboratorio (precio válido > 0 más bajo),
                         evaluado por separado en UND y en PRES.
    Fórmulas: MARGEN (margen bruto real sobre venta)  PVP = Costo / (1 - m)
              MARKUP (recargo directo sobre costo)    PVP = Costo × (1 + m)
    Escenarios 10 % / 15 % / 20 % + margen elegido (por defecto o por fila).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Callable

import numpy as np
import pandas as pd

from farmacruce.core import native
from farmacruce.core.price_engine import (
    CUM_EXACTO, FARMA_MATCH, FUZZY_MATCH, INVIMA_EXACTO, MODO_COMPLETO, PRIORIDAD, SIN_COINCIDENCIA,
    MotorCruce, Opcion, preparar_catalogo,
)
from farmacruce.core.schema import (
    C_CANT, C_DESC, C_TIPO, COLS_STOCK, COLUMNAS, COLUMNAS_CLIENTE, CUM, DESC, INVIMA, P_PRES, P_UND,
)

MODO_COTIZACION = "COTIZACION"

TIPO_UND = "UND"
TIPO_PRES = "PRES"
NOMBRE_TIPO = {TIPO_UND: "Unidad", TIPO_PRES: "Presentación"}

DISPONIBLE = "DISPONIBLE_INTERNO"
PARCIAL = "PARCIAL_INTERNO"
COMPRAR = "SIN_STOCK_COMPRAR"

ORIGEN_STOCK = "STOCK PROPIO"
ORIGEN_PROVEEDOR = "PROVEEDOR"
ORIGEN_PROPIO_SIN_PROV = "COSTO PROPIO (sin proveedor)"
ORIGEN_SIN_COSTO = "SIN COSTO"

FORMULA_MARGEN = "MARGEN"   # Costo / (1 - m): margen bruto real sobre el precio de venta
FORMULA_MARKUP = "MARKUP"   # Costo × (1 + m): recargo directo sobre el costo
ESCENARIOS = (0.10, 0.15, 0.20)
MARGEN_MAXIMO = 0.95        # con la fórmula de margen, m < 1 (m = 1 daría precio infinito)

NOMBRE_BASE = "MI BASE INTERNA"
SIN_DATO = "—"

# ----------------------------------------------------------------- columnas
COL_ITEM = "ÍTEM"
COL_DESC_CLI = "DESCRIPCIÓN CLIENTE"
COL_CUM_CLI = "CUM CLIENTE"
COL_CANT = "CANTIDAD"
COL_TIPO = "TIPO UNIDAD"
COL_DESC_SIS = "DESCRIPCIÓN SISTEMA"
COL_CUM_NORM = "CUM NORM"
COL_METODO = "MÉTODO CRUCE"
COL_SIMILITUD = "% SIMILITUD"
COL_HOMOLOGADO = "HOMOLOGADO EN"
COL_STOCK_A = "STOCK BODEGA A"
COL_STOCK_B = "STOCK BODEGA B"
COL_STOCK_C = "STOCK BODEGA C"
COL_ESTADO = "ESTADO STOCK"
COL_COMPRAR = "CANT. A COMPRAR"
COL_MEJOR_PROV = "MEJOR PROVEEDOR/LAB"
COL_ORIGEN = "ORIGEN COSTO"
COL_COSTO_UND = "COSTO UNITARIO BASE"
COL_COSTO_PRES = "COSTO PRESENTACIÓN BASE"
COL_COSTO_REF = "COSTO REFERENCIA"
COL_COSTO_COMPRA = "COSTO TOTAL COMPRA"
COL_MARGEN = "MARGEN ELEGIDO"
COL_PRECIO_VENTA = "PRECIO VENTA UNIT"
COL_TOTAL_VENTA = "VALOR TOTAL VENTA"
COL_UTILIDAD = "UTILIDAD ELEGIDA"

# Tabla comercial (cotización para el cliente): sin costos, márgenes ni proveedores.
CC_ITEM = "Ítem"
CC_DESC = "Descripción Producto"
CC_CUM = "CUM"
CC_INVIMA = "INVIMA"
CC_CANT = "Cantidad"
CC_PRECIO = "Precio Unitario Venta"
CC_TOTAL = "Valor Total"
COLUMNAS_COMERCIAL = [CC_ITEM, CC_DESC, CC_CUM, CC_INVIMA, CC_CANT, CC_PRECIO, CC_TOTAL]


def etiqueta_formula(formula: str) -> str:
    return "C/(1-m)" if formula == FORMULA_MARGEN else "C×(1+m)"


def col_pvp(m: float, formula: str) -> str:
    """Encabezado del escenario, con la fórmula visible: «PVP 10% [C/(1-m)]»."""
    signo = "" if formula == FORMULA_MARGEN else "+"
    return f"PVP {signo}{round(m * 100):d}% [{etiqueta_formula(formula)}]"


def col_utilidad(m: float) -> str:
    return f"UTILIDAD {round(m * 100):d}%"


# ----------------------------------------------------------------- tipo de unidad
_TIPOS_UND = {"UND", "UNIDAD", "UNIDADES", "U", "UN", "UNID", "UNIDAD MINIMA", "DISPENSACION", "TABLETA",
              "TAB", "CAPSULA", "AMPOLLA", "DOSIS"}
_TIPOS_PRES = {"PRES", "PRESENTACION", "CAJA", "CAJAS", "CJ", "CJA", "EMPAQUE", "PAQUETE", "PAQ",
               "COMERCIAL", "PRESENTACION COMERCIAL"}
_TIPOS_AUTO = {"", "AUTO", "AUTOMATICO", "AUTODETECCION", "AUTODETECTAR"}
_PISTA_PRES = re.compile(r"\b(CAJA|CAJAS|CJ|CJA|EMPAQUE|PAQUETE|PRESENTACION COMERCIAL)\b")


def _tipo_explicito(valor) -> str | None:
    t = " ".join(re.sub(r"[^A-Z ]", " ", native.normalize_text(valor)).split())
    if t in _TIPOS_UND:
        return TIPO_UND
    if t in _TIPOS_PRES:
        return TIPO_PRES
    return None


def tipo_reconocido(valor) -> bool:
    """True si el texto es un tipo válido (Unidad / Presentación) o vacío/AUTO."""
    t = " ".join(re.sub(r"[^A-Z ]", " ", native.normalize_text(valor)).split())
    return t in _TIPOS_AUTO or _tipo_explicito(valor) is not None


def resolver_tipo(valor, descripcion) -> tuple[str, bool]:
    """(UND|PRES, autodetectado). Vacío, AUTO o un valor no reconocido se
    autodetectan: PRES si la descripción pide caja/empaque, si no UND."""
    explicito = _tipo_explicito(valor)
    if explicito:
        return explicito, False
    desc = native.normalize_text(descripcion)
    return (TIPO_PRES if _PISTA_PRES.search(desc) else TIPO_UND), True


# ----------------------------------------------------------------- etapa 1
@dataclass
class CruceCotizacion:
    """Resultado de la homologación + stock + abastecimiento (sin precios de venta)."""

    n: int
    desc_cliente: np.ndarray
    cum_cliente: np.ndarray
    invima_cliente: np.ndarray
    cantidad: np.ndarray            # float
    tipo: np.ndarray                # UND | PRES
    tipo_auto: np.ndarray           # bool
    en_base: np.ndarray             # bool: homologado en mi base
    desc_sistema: np.ndarray
    cum_sistema: np.ndarray
    invima_sistema: np.ndarray
    metodo: np.ndarray
    similitud: np.ndarray           # 0-100 (nan sin coincidencia)
    homologado_en: np.ndarray
    stock: np.ndarray               # (n, 3): A, B, C — sin sumar
    estado: np.ndarray
    cant_comprar: np.ndarray
    propio_und: np.ndarray          # mi costo (base interna)
    propio_pres: np.ndarray
    prov_und: np.ndarray            # mejor precio de proveedor por métrica
    prov_pres: np.ndarray
    prov_und_nombre: np.ndarray
    prov_pres_nombre: np.ndarray
    sin_coincidencia: np.ndarray    # bool: ni base ni proveedores
    hay_base: bool
    proveedores: list[str]
    ia_ejecutada: bool
    duracion: float = 0.0

    def costo_propio(self) -> np.ndarray:
        return np.where(self.tipo == TIPO_UND, self.propio_und, self.propio_pres)

    def costo_proveedor(self) -> np.ndarray:
        return np.where(self.tipo == TIPO_UND, self.prov_und, self.prov_pres)

    def proveedor_tipo(self) -> np.ndarray:
        return np.where(self.tipo == TIPO_UND, self.prov_und_nombre, self.prov_pres_nombre)


def _validos(x: np.ndarray) -> np.ndarray:
    with np.errstate(invalid="ignore"):
        return np.where(x > 0, x, np.nan)


def _numeros(valores) -> np.ndarray:
    return np.array([np.nan if v is None else v for v in native.parse_number_batch(list(valores))], dtype=float)


def preparar_solicitud(solicitud: pd.DataFrame | None) -> pd.DataFrame:
    """Solicitud del cliente -> catálogo estándar (CUM/INVIMA normalizados) +
    cantidad numérica + tipo de unidad resuelto. Valida la cantidad obligatoria."""
    s = pd.DataFrame(columns=COLUMNAS_CLIENTE) if solicitud is None else solicitud.copy()
    for c in COLUMNAS_CLIENTE:
        if c not in s.columns:
            s[c] = ""
    cat = pd.DataFrame({DESC: s[C_DESC].to_numpy(), CUM: s[CUM].to_numpy(), INVIMA: s[INVIMA].to_numpy(),
                        P_UND: "", P_PRES: "", C_CANT: s[C_CANT].to_numpy(), C_TIPO: s[C_TIPO].to_numpy()})
    cat = preparar_catalogo(cat, extras=[C_CANT, C_TIPO])
    if cat.empty:
        raise ValueError("La solicitud del cliente está vacía: pegue o cargue los productos a cotizar.")
    cant = _numeros(cat[C_CANT])
    malas = [i for i, v in enumerate(cant) if not (v == v and v > 0)]
    if malas:
        ejemplos = ", ".join(f"{i + 1} ({cat.at[i, DESC][:30] or cat.at[i, CUM]})" for i in malas[:5])
        mas = f" y {len(malas) - 5} más" if len(malas) > 5 else ""
        raise ValueError(f"La CANTIDAD SOLICITADA es obligatoria y debe ser mayor que 0. "
                         f"Revise las filas: {ejemplos}{mas}.")
    cat["_CANT"] = cant
    tipos = [resolver_tipo(t, d) for t, d in zip(cat[C_TIPO], cat[DESC])]
    cat["_TIPO"] = [t for t, _ in tipos]
    cat["_TIPO_AUTO"] = [a for _, a in tipos]
    return cat


def cruzar_solicitud(
    solicitud: pd.DataFrame,
    base: pd.DataFrame | None,
    proveedores: list[Opcion],
    usar_ia: bool = False,
    progreso: Callable[[int, int], None] | None = None,
) -> CruceCotizacion:
    sol = preparar_solicitud(solicitud)
    n = len(sol)
    base_cat = None
    if base is not None and not base.empty:
        base_cat = preparar_catalogo(base, extras=COLS_STOCK)
        if base_cat.empty:
            base_cat = None
    provs = [o for o in proveedores if o.datos is not None and not o.datos.empty]
    opciones = ([Opcion(NOMBRE_BASE, "Base Interna", base_cat)] if base_cat is not None else []) + provs
    if not opciones:
        raise ValueError("Cargue la Base Interna (stock y costo propio) o al menos una cotización de "
                         "proveedor / laboratorio para poder cotizar.")

    motor = MotorCruce(opciones, base=sol[COLUMNAS], modo=MODO_COMPLETO)
    if len(motor.pivote) != n:  # preparar_catalogo es idempotente: las filas deben coincidir
        raise RuntimeError("La solicitud no quedó alineada con el pivote del motor de cruce.")
    motor.cruce_estandar()
    if usar_ia:
        motor.cruce_ia(progreso)
    idx, met, score = motor.coincidencias()
    k0 = 1 if base_cat is not None else 0          # primera columna de proveedores
    nombres = [o.nombre for o in motor.opciones]

    desc_cli = sol[DESC].to_numpy(dtype=object)
    tipo = sol["_TIPO"].to_numpy(dtype=object)
    cant = sol["_CANT"].to_numpy(dtype=float)

    # ---- Homologación en la base interna + stock por bodega
    stock = np.zeros((n, 3))
    propio_und = np.full(n, np.nan)
    propio_pres = np.full(n, np.nan)
    en_base = np.zeros(n, dtype=bool)
    desc_sis = np.full(n, "", dtype=object)
    cum_sis = np.full(n, "", dtype=object)
    inv_sis = np.full(n, "", dtype=object)
    metodo = np.full(n, SIN_COINCIDENCIA, dtype=object)
    similitud = np.full(n, np.nan)
    homologado = np.full(n, SIN_DATO, dtype=object)
    if base_cat is not None:
        b = motor.opciones[0].datos
        en_base = idx[:, 0] >= 0
        sel = idx[en_base, 0]
        stocks_base = np.column_stack([np.nan_to_num(_numeros(base_cat[c]), nan=0.0) for c in COLS_STOCK])
        stock[en_base] = np.clip(stocks_base[sel], 0, None)
        propio_und[en_base] = b["_PUND"].to_numpy()[sel]
        propio_pres[en_base] = b["_PPRES"].to_numpy()[sel]
        desc_sis[en_base] = b[DESC].to_numpy(dtype=object)[sel]
        cum_norm = b["CUM_NORM"].to_numpy(dtype=object)[sel]
        cum_sis[en_base] = np.where(cum_norm != "", cum_norm, b[CUM].to_numpy(dtype=object)[sel])
        inv_sis[en_base] = b[INVIMA].to_numpy(dtype=object)[sel]
        metodo[en_base] = met[en_base, 0]
        similitud[en_base] = score[en_base, 0]
        homologado[en_base] = "BASE INTERNA"

    # ---- Mejor proveedor por métrica (UND y PRES por separado; <= 0 no compite)
    kp = len(opciones) - k0
    p_und = np.full((n, max(kp, 1)), np.nan)
    p_pres = np.full((n, max(kp, 1)), np.nan)
    for j in range(kp):
        op = motor.opciones[k0 + j]
        ok = idx[:, k0 + j] >= 0
        if ok.any():
            p_und[ok, j] = op.datos["_PUND"].to_numpy()[idx[ok, k0 + j]]
            p_pres[ok, j] = op.datos["_PPRES"].to_numpy()[idx[ok, k0 + j]]
    nombres_prov = np.array(nombres[k0:] or [""], dtype=object)

    def mejor(precios: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        valido = np.where(np.nan_to_num(precios, nan=0.0) > 0, precios, np.inf)
        j = np.argmin(valido, axis=1)
        p = valido[np.arange(n), j]
        hay = np.isfinite(p)
        return np.where(hay, p, np.nan), np.where(hay, nombres_prov[j], "")

    prov_und, prov_und_nombre = mejor(p_und)
    prov_pres, prov_pres_nombre = mejor(p_pres)

    # Si no está en mi base, la homologación la aporta el proveedor que cruzó
    # (preferencia: el mejor de la métrica pedida; luego el de mayor prioridad).
    prov_match = idx[:, k0:] >= 0 if kp else np.zeros((n, 1), dtype=bool)
    for r in np.nonzero(~en_base & prov_match.any(axis=1))[0]:
        preferido = prov_und_nombre[r] if tipo[r] == TIPO_UND else prov_pres_nombre[r]
        candidatos = [j for j in range(kp) if prov_match[r, j]]
        candidatos.sort(key=lambda j: (nombres[k0 + j] != preferido, PRIORIDAD.get(met[r, k0 + j], 9), j))
        j = candidatos[0]
        d = motor.opciones[k0 + j].datos
        i = idx[r, k0 + j]
        desc_sis[r] = d[DESC].iat[i]
        cum_sis[r] = d["CUM_NORM"].iat[i] or d[CUM].iat[i]
        inv_sis[r] = d[INVIMA].iat[i]
        metodo[r] = met[r, k0 + j]
        similitud[r] = score[r, k0 + j]
        homologado[r] = nombres[k0 + j]
    # Coincidencias por código: similitud 100 %
    similitud = np.where(np.isin(metodo, [CUM_EXACTO, INVIMA_EXACTO]), 100.0, similitud)

    # ---- Disponibilidad: bodega según la unidad solicitada (A=cajas, B=unidades)
    cobertura = np.where(tipo == TIPO_UND, stock[:, 1], stock[:, 0])
    estado = np.where(cobertura >= cant, DISPONIBLE, np.where(cobertura > 0, PARCIAL, COMPRAR)).astype(object)
    cant_comprar = np.where(estado == DISPONIBLE, 0.0, cant - cobertura)

    return CruceCotizacion(
        n=n, desc_cliente=desc_cli, cum_cliente=sol[CUM].to_numpy(dtype=object),
        invima_cliente=sol[INVIMA].to_numpy(dtype=object), cantidad=cant, tipo=tipo,
        tipo_auto=sol["_TIPO_AUTO"].to_numpy(dtype=bool), en_base=en_base, desc_sistema=desc_sis,
        cum_sistema=cum_sis, invima_sistema=inv_sis, metodo=metodo, similitud=similitud,
        homologado_en=homologado, stock=stock, estado=estado, cant_comprar=cant_comprar,
        propio_und=_validos(propio_und), propio_pres=_validos(propio_pres), prov_und=prov_und,
        prov_pres=prov_pres, prov_und_nombre=prov_und_nombre, prov_pres_nombre=prov_pres_nombre,
        sin_coincidencia=(metodo == SIN_COINCIDENCIA), hay_base=base_cat is not None,
        proveedores=list(nombres[k0:]), ia_ejecutada=usar_ia,
    )


# ----------------------------------------------------------------- etapa 2
@dataclass
class ConfigPrecios:
    formula: str = FORMULA_MARGEN
    margen_defecto: float = 0.15
    margenes_fila: dict[int, float] = field(default_factory=dict)   # fila -> margen (override)
    preferir_proveedor: bool = False   # con stock suficiente, usar el proveedor si es más barato

    def validar(self) -> None:
        for m in (self.margen_defecto, *self.margenes_fila.values()):
            validar_margen(m, self.formula)


def validar_margen(m: float, formula: str) -> None:
    if not (m == m) or m < 0:
        raise ValueError("El margen debe ser un porcentaje mayor o igual a 0 %.")
    if formula == FORMULA_MARGEN and m > MARGEN_MAXIMO:
        raise ValueError(f"Con la fórmula de margen sobre venta, C/(1-m), el margen debe ser como máximo "
                         f"{MARGEN_MAXIMO:.0%}.")
    if formula == FORMULA_MARKUP and m > 10:
        raise ValueError("El markup no puede superar 1.000 %.")


def precio_venta(costo, m, formula: str):
    """PVP para un costo y un margen (escalares o arreglos)."""
    costo = np.asarray(costo, dtype=float)
    m = np.asarray(m, dtype=float)
    with np.errstate(all="ignore"):
        return costo / (1.0 - m) if formula == FORMULA_MARGEN else costo * (1.0 + m)


@dataclass
class ResultadoCotizacion:
    tabla: pd.DataFrame                 # vista interna (auditoría y compras)
    tipos: dict[str, str]               # columna -> text|cum|method|score|money|pct|qty|state|option
    comercial: pd.DataFrame             # tabla limpia para el cliente
    cruce: CruceCotizacion
    config: ConfigPrecios
    origen: np.ndarray
    margen: np.ndarray
    resumen: dict[str, float]
    bloques: dict[str, list[str]]
    col_margen: str = COL_MARGEN
    cols_pvp: list[str] = field(default_factory=list)

    @property
    def estado(self) -> np.ndarray:
        return self.cruce.estado

    @property
    def sin_coincidencia(self) -> np.ndarray:
        return self.cruce.sin_coincidencia


def calcular_cotizacion(cruce: CruceCotizacion, config: ConfigPrecios | None = None) -> ResultadoCotizacion:
    # Copia: el resultado documenta exactamente la configuración con la que se calculó.
    config = replace(config or ConfigPrecios(), margenes_fila=dict((config.margenes_fila if config else {})))
    config.validar()
    c, n, f = cruce, cruce.n, config.formula
    propio, prov = c.costo_propio(), c.costo_proveedor()
    hay_propio, hay_prov = np.isfinite(propio), np.isfinite(prov)
    suficiente = c.estado == DISPONIBLE

    # ---- Origen del costo base
    usa_prov_mas_barato = config.preferir_proveedor & hay_prov & hay_propio & (prov < np.where(hay_propio, propio, 0))
    origen = np.full(n, ORIGEN_SIN_COSTO, dtype=object)
    con_stock_propio = suficiente & hay_propio & ~usa_prov_mas_barato
    origen[con_stock_propio] = ORIGEN_STOCK
    origen[(suficiente & ~con_stock_propio & hay_prov)] = ORIGEN_PROVEEDOR
    origen[(~suficiente & hay_prov)] = ORIGEN_PROVEEDOR
    origen[(~suficiente & ~hay_prov & hay_propio)] = ORIGEN_PROPIO_SIN_PROV
    desde_propio = (origen == ORIGEN_STOCK) | (origen == ORIGEN_PROPIO_SIN_PROV)
    desde_prov = origen == ORIGEN_PROVEEDOR

    costo_und = np.where(desde_propio, c.propio_und, np.where(desde_prov, c.prov_und, np.nan))
    costo_pres = np.where(desde_propio, c.propio_pres, np.where(desde_prov, c.prov_pres, np.nan))
    costo_ref = np.where(desde_propio, propio, np.where(desde_prov, prov, np.nan))
    costo_compra = np.where(c.cant_comprar <= 0, 0.0, np.where(hay_prov, c.cant_comprar * prov, np.nan))

    # ---- Margen elegido: por defecto o por fila
    margen = np.full(n, float(config.margen_defecto))
    for r, m in config.margenes_fila.items():
        if 0 <= r < n:
            margen[r] = float(m)
    pvp_elegido = np.round(precio_venta(costo_ref, margen, f), 2)
    total_venta = pvp_elegido * c.cantidad
    utilidad = (pvp_elegido - costo_ref) * c.cantidad

    tipo_txt = np.array([NOMBRE_TIPO[t] + (" (auto)" if a else "") for t, a in zip(c.tipo, c.tipo_auto)], dtype=object)
    tabla = pd.DataFrame({
        COL_ITEM: np.arange(1, n + 1),
        COL_DESC_CLI: c.desc_cliente,
        COL_CUM_CLI: c.cum_cliente,
        COL_CANT: c.cantidad,
        COL_TIPO: tipo_txt,
        COL_DESC_SIS: c.desc_sistema,
        COL_CUM_NORM: c.cum_sistema,
        COL_METODO: c.metodo,
        COL_SIMILITUD: c.similitud,
        COL_HOMOLOGADO: c.homologado_en,
        COL_STOCK_A: c.stock[:, 0],
        COL_STOCK_B: c.stock[:, 1],
        COL_STOCK_C: c.stock[:, 2],
        COL_ESTADO: c.estado,
        COL_COMPRAR: c.cant_comprar,
        COL_MEJOR_PROV: c.proveedor_tipo(),
        COL_ORIGEN: origen,
        COL_COSTO_UND: costo_und,
        COL_COSTO_PRES: costo_pres,
        COL_COSTO_REF: costo_ref,
        COL_COSTO_COMPRA: costo_compra,
    })
    tipos = {
        COL_ITEM: "qty", COL_DESC_CLI: "text", COL_CUM_CLI: "cum", COL_CANT: "qty", COL_TIPO: "option",
        COL_DESC_SIS: "text", COL_CUM_NORM: "cum", COL_METODO: "method", COL_SIMILITUD: "score",
        COL_HOMOLOGADO: "option", COL_STOCK_A: "qty", COL_STOCK_B: "qty", COL_STOCK_C: "qty",
        COL_ESTADO: "state", COL_COMPRAR: "qty", COL_MEJOR_PROV: "option", COL_ORIGEN: "option",
        COL_COSTO_UND: "money", COL_COSTO_PRES: "money", COL_COSTO_REF: "money", COL_COSTO_COMPRA: "money",
    }
    cols_pvp = []
    rentabilidad = []
    for m in ESCENARIOS:
        pvp = np.round(precio_venta(costo_ref, m, f), 2)
        cp, cu = col_pvp(m, f), col_utilidad(m)
        tabla[cp] = pvp
        tabla[cu] = (pvp - costo_ref) * c.cantidad
        tipos[cp], tipos[cu] = "money", "money"
        cols_pvp.append(cp)
        rentabilidad += [cp, cu]
    tabla[COL_MARGEN] = margen
    tabla[COL_PRECIO_VENTA] = pvp_elegido
    tabla[COL_TOTAL_VENTA] = total_venta
    tabla[COL_UTILIDAD] = utilidad
    tipos.update({COL_MARGEN: "pct", COL_PRECIO_VENTA: "money", COL_TOTAL_VENTA: "money", COL_UTILIDAD: "money"})
    rentabilidad += [COL_MARGEN, COL_PRECIO_VENTA, COL_TOTAL_VENTA, COL_UTILIDAD]

    bloques = {
        "Solicitud del Cliente": [COL_ITEM, COL_DESC_CLI, COL_CUM_CLI, COL_CANT, COL_TIPO],
        "Homologación Interna": [COL_DESC_SIS, COL_CUM_NORM, COL_METODO, COL_SIMILITUD, COL_HOMOLOGADO],
        "Inventario por Bodega": [COL_STOCK_A, COL_STOCK_B, COL_STOCK_C, COL_ESTADO, COL_COMPRAR],
        "Abastecimiento": [COL_MEJOR_PROV, COL_ORIGEN, COL_COSTO_UND, COL_COSTO_PRES, COL_COSTO_REF,
                           COL_COSTO_COMPRA],
        "Simulador de Rentabilidad": rentabilidad,
    }

    # ---- Tabla comercial para el cliente: producto ofertado, sin datos internos
    cotizable = np.isfinite(pvp_elegido)
    desc_of = np.where(c.desc_sistema != "", c.desc_sistema, c.desc_cliente)
    cum_of = np.where(c.cum_sistema != "", c.cum_sistema, c.cum_cliente)
    inv_of = np.where(c.invima_sistema != "", c.invima_sistema, c.invima_cliente)
    comercial = pd.DataFrame({
        CC_ITEM: np.arange(1, n + 1),
        CC_DESC: desc_of,
        CC_CUM: cum_of,
        CC_INVIMA: inv_of,
        CC_CANT: c.cantidad,
        CC_PRECIO: np.where(cotizable, pvp_elegido, np.nan),
        CC_TOTAL: np.where(cotizable, total_venta, np.nan),
    })

    resumen = {
        "items": float(n),
        "disponibles": float((c.estado == DISPONIBLE).sum()),
        "parciales": float((c.estado == PARCIAL).sum()),
        "comprar": float(((c.estado != DISPONIBLE) & ~c.sin_coincidencia).sum()),
        "sin_coincidencia": float(c.sin_coincidencia.sum()),
        "sin_costo": float((~cotizable).sum()),
        "costo_total_compra": float(np.nansum(costo_compra)),
        "valor_total_venta": float(np.nansum(np.where(cotizable, total_venta, 0.0))),
        "utilidad_total": float(np.nansum(np.where(cotizable, utilidad, 0.0))),
    }
    return ResultadoCotizacion(
        tabla=tabla, tipos=tipos, comercial=comercial, cruce=c, config=config, origen=origen,
        margen=margen, resumen=resumen, bloques=bloques, cols_pvp=cols_pvp,
    )


def cotizar(
    solicitud: pd.DataFrame,
    base: pd.DataFrame | None,
    proveedores: list[Opcion],
    usar_ia: bool = False,
    config: ConfigPrecios | None = None,
    progreso: Callable[[int, int], None] | None = None,
) -> ResultadoCotizacion:
    """Atajo: cruce + precios en una sola llamada."""
    return calcular_cotizacion(cruzar_solicitud(solicitud, base, proveedores, usar_ia, progreso), config)


__all__ = [
    "MODO_COTIZACION", "TIPO_UND", "TIPO_PRES", "DISPONIBLE", "PARCIAL", "COMPRAR",
    "ORIGEN_STOCK", "ORIGEN_PROVEEDOR", "ORIGEN_PROPIO_SIN_PROV", "ORIGEN_SIN_COSTO",
    "FORMULA_MARGEN", "FORMULA_MARKUP", "ESCENARIOS", "ConfigPrecios", "CruceCotizacion",
    "ResultadoCotizacion", "cruzar_solicitud", "calcular_cotizacion", "cotizar", "precio_venta",
    "resolver_tipo", "tipo_reconocido", "validar_margen", "col_pvp", "col_utilidad", "COLUMNAS_COMERCIAL",
    "FARMA_MATCH", "FUZZY_MATCH",
]
