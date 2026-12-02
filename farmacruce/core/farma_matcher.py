"""Motor de coincidencia farmacológica (botón "Coincidencia IA / Molécula").

Determinista: extracción de entidades (``EntidadesFarma``) + puntuación
ponderada (``InventoryMatcher``). Resuelve descripciones heterogéneas
(ACETAMINOFEN 500MG TAB GENFAR vs ACETAMINOFENO 500 MG TABLETAS ANGLOFARMA)
sin confundir concentraciones, formas ni combinaciones.

Escala del score: puntos obtenidos / puntos posibles para lo que trae la
consulta x 100. Se acepta con score >= ``UMBRAL_ACEPTACION`` (60.0) siempre que
no haya rechazo clínico (principio activo o concentración).
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from typing import NamedTuple, Sequence

from rapidfuzz import fuzz, process

from farmacruce.core import native
from farmacruce.core.farma_dicts import DISPOSITIVOS, MARCADORES_COSMETICO, MOLECULAS, SINONIMOS

# --------------------------------------------------------------------------- #
# Parámetros de scoring
# --------------------------------------------------------------------------- #
UMBRAL_ACEPTACION = 60.0
PTS_PRINCIPIO = 300.0
COBERTURA_MIN = 0.65
RATIO_TIPOGRAFICO = 90  # fuzz.ratio mínimo para tolerar typos (ACETAMINOFENO)
PEN_PRINCIPIO_EXTRA = -400.0
SIM_SAL = 0.90  # LOSARTAN POTASICO ~ LOSARTAN
PTS_CONCENTRACION = 350.0
PEN_CONCENTRACION = -300.0
PTS_FORMA = 100.0
PEN_FORMA = -50.0
PTS_PRESENTACION = 100.0
PTS_MARCA = 120.0
UMBRAL_MARCA = 60
# Fallback dispositivos / cosméticos (WRatio es generoso: umbral más alto)
UMBRAL_FUZZY_DISPOSITIVOS = 80.0

FARMA_MATCH = "FARMA_MATCH"
FUZZY_MATCH = "FUZZY_MATCH"

# --------------------------------------------------------------------------- #
# Diccionarios canónicos
# --------------------------------------------------------------------------- #
ABREVIATURAS_FARMA = {
    "UNG": "UNGUENTO", "TAB": "TABLETA", "TABS": "TABLETA", "TABLETAS": "TABLETA",
    "CAP": "CAPSULA", "CAPS": "CAPSULA", "CAPSULAS": "CAPSULA", "SOL": "SOLUCION",
    "SUSP": "SUSPENSION", "INY": "INYECTABLE", "OFT": "OFTALMICA", "OFTALMICO": "OFTALMICA",
    "TUB": "TUBO", "TUBOS": "TUBO", "FCO": "FRASCO", "FRASCOS": "FRASCO", "AMP": "AMPOLLA",
    "AMPOLLAS": "AMPOLLA", "JBE": "JARABE", "COMP": "COMPRIMIDO", "COMPRIMIDOS": "COMPRIMIDO",
    "REC": "RECUBIERTA", "RECUBIERTAS": "RECUBIERTA", "RECUBIERTO": "RECUBIERTA",
    "PROL": "PROLONGADA", "PRO": "PROLONGADA", "CREM": "CREMA", "LOC": "LOCION",
    "GTS": "GOTAS", "EFERV": "EFERVESCENTE", "EFERVESCENTES": "EFERVESCENTE",
    "LIOF": "LIOFILIZADO", "CJ": "CAJA", "CAJ": "CAJA", "CAJAS": "CAJA", "BLIST": "BLISTER",
    "JER": "JERINGA", "JERINGAS": "JERINGA", "GRAGEAS": "GRAGEA", "SOBRES": "SOBRE",
    "VIALES": "VIAL", "OVULOS": "OVULO", "SUPOSITORIOS": "SUPOSITORIO", "PARCHES": "PARCHE",
    "UNID": "UNIDAD", "UNIDADES": "UNIDAD", "UNDS": "UND",
    # unidades
    "GR": "G", "GRS": "G", "GRAMO": "G", "GRAMOS": "G", "MGS": "MG", "MILIGRAMOS": "MG",
    "CC": "ML", "MILILITROS": "ML", "MLS": "ML", "UG": "MCG", "MICROGRAMOS": "MCG",
    "LT": "L", "LTS": "L", "LITRO": "L", "LITROS": "L",
}

FORMA_CANONICA = {
    "COMPRIMIDO": "TABLETA", "GRAGEA": "TABLETA", "POMADA": "UNGUENTO",
    "INTRAVENOSA": "INYECTABLE", "INTRAMUSCULAR": "INYECTABLE", "SUBCUTANEA": "INYECTABLE",
    "INYECCION": "INYECTABLE",
}

SALES_FARMA = {
    "POTASICO", "POTASICA", "SODICO", "SODICA", "CALCICO", "CALCICA", "MAGNESICO", "MAGNESICA",
    "CLORHIDRATO", "HIDROCLORURO", "BESILATO", "MESILATO", "MALEATO", "SUCCINATO", "TARTRATO",
    "BITARTRATO", "CITRATO", "SULFATO", "FOSFATO", "ACETATO", "BROMHIDRATO", "BROMURO",
    "BUTILBROMURO", "FUMARATO", "MONOHIDRATO", "DIHIDRATO", "TRIHIDRATO", "HEMIHIDRATO",
    "SESQUIHIDRATO", "ANHIDRO", "ANHIDRA", "DISODICO", "DISODICA", "HICLATO", "PROPIONATO",
    "DIPROPIONATO", "VALERATO", "FUROATO", "BUTIRATO", "ESTOLATO", "ETILSUCCINATO", "LISINATO",
    "TROMETAMOL", "NITRATO", "DINITRATO", "MONONITRATO", "GLUCONATO", "CARBONATO", "DECANOATO",
    "ENANTATO", "PALMITATO", "OXALATO", "BASE",
}

FORMAS = {
    "TABLETA", "CAPSULA", "SOLUCION", "SUSPENSION", "UNGUENTO", "CREMA", "LOCION", "GEL",
    "JARABE", "GOTAS", "POLVO", "LIOFILIZADO", "OVULO", "SUPOSITORIO", "PARCHE", "AEROSOL",
    "INHALADOR", "SPRAY", "EMULSION", "ELIXIR", "GRANULADO", "ESPUMA", "PASTA", "INYECTABLE",
}
MODIFICADORES = {
    "RECUBIERTA", "PROLONGADA", "EFERVESCENTE", "MASTICABLE", "DISPERSABLE", "ORODISPERSABLE",
    "BLANDA", "DURA", "RETARD", "ENTERICA", "GASTRORRESISTENTE",
}
VIAS = {"INYECTABLE", "OFTALMICA", "OTICA", "NASAL", "VAGINAL", "RECTAL", "TOPICA", "ORAL", "SUBLINGUAL"}
TOKENS_FORMA = FORMAS | MODIFICADORES | VIAS
TOPICAS = {"CREMA", "UNGUENTO", "GEL", "LOCION", "PASTA", "EMULSION", "ESPUMA"}

PRESENTACION = {
    "CAJA", "FRASCO", "TUBO", "AMPOLLA", "BLISTER", "SOBRE", "JERINGA", "VIAL", "PLEGADIZA",
    "UNIDAD", "UND", "PRELLENADA", "POTE", "ENVASE", "SACHET", "BOTELLA", "GOTERO",
    "DISPENSADOR", "PEN", "LAPICERO", "CARTUCHO", "X", "POR", "DOSIS",
}
CONTEO = {
    "TABLETA", "CAPSULA", "SOBRE", "AMPOLLA", "UNIDAD", "UND", "JERINGA", "VIAL", "OVULO",
    "PARCHE", "SUPOSITORIO", "CARTUCHO", "PEN", "DOSIS",
}
MASA = {"MG": 1.0, "G": 1000.0, "MCG": 0.001}
UNIDADES = set(MASA) | {"UI", "ML", "L", "%"}
DENOMINADORES = {"ML": 1.0, "G": 1.0, "L": 1000.0}
STOPWORDS = {"DE", "DEL", "LA", "EL", "LOS", "LAS", "EN", "PARA", "A", "AL", "USO", "LIBERACION"}
SEPARADORES_PRINCIPIO = {"+", "/", "Y", "CON"}

_RE_NUM = re.compile(r"^\d+(?:\.\d+)?$")
_MOLECULAS_UNA_PALABRA = sorted(m for m in MOLECULAS if " " not in m)
_MAX_PALABRAS_MOLECULA = max(len(m.split()) for m in MOLECULAS)
_VOCAB_NO_MOLECULA = (
    TOKENS_FORMA | PRESENTACION | UNIDADES | STOPWORDS | SALES_FARMA | DISPOSITIVOS
    | set(ABREVIATURAS_FARMA.values())
)


def _es_num(tok: str) -> bool:
    return bool(_RE_NUM.match(tok))


def _f4(v: float) -> str:
    return f"{v:.4f}"


def _fmt_n(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else f"{v:g}"


# --------------------------------------------------------------------------- #
# Tokenización
# --------------------------------------------------------------------------- #
def _coma_decimal(m: re.Match) -> str:
    ent, frac = m.group(1), m.group(2)
    if len(frac) == 3 and 1 <= len(ent) <= 3 and not ent.startswith("0"):
        return ent + frac
    return f"{ent}.{frac}"


def tokenizar(texto) -> list[str]:
    """Texto -> tokens canónicos (abreviaturas expandidas, formas unificadas)."""
    t = native.normalize_text(texto)
    if not t:
        return []
    t = re.sub(r"\bU\s*\.\s*I\b\.?", "UI", t)
    t = re.sub(r"(\d+),(\d+)", _coma_decimal, t)
    t = re.sub(r"(?<=\d)(?=[A-Z%])", " ", t)
    t = re.sub(r"(?<=[A-Z])(?=\d)", " ", t)
    t = t.replace("-", " + ")
    t = re.sub(r"[^A-Z0-9./%+ ]", " ", t)
    t = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", t)
    t = re.sub(r"([/%+])", r" \1 ", t)
    salida: list[str] = []
    for tok in t.split():
        tok = ABREVIATURAS_FARMA.get(tok, tok)
        tok = FORMA_CANONICA.get(tok, tok)
        if tok in SINONIMOS:
            salida.extend(SINONIMOS[tok].split())
        else:
            salida.append(tok)
    return salida


@lru_cache(maxsize=4096)
def _molecula_por_similitud(tok: str) -> str | None:
    if len(tok) < 6 or tok in _VOCAB_NO_MOLECULA or tok in MOLECULAS:
        return None
    r = process.extractOne(tok, _MOLECULAS_UNA_PALABRA, scorer=fuzz.ratio, score_cutoff=RATIO_TIPOGRAFICO)
    return r[0] if r else None


def _buscar_moleculas(tokens: list[str]) -> tuple[list[str], list[str]]:
    """Separa moléculas conocidas (greedy, multi-palabra) del resto de tokens."""
    encontradas, resto = [], []
    i = 0
    while i < len(tokens):
        for largo in range(min(_MAX_PALABRAS_MOLECULA, len(tokens) - i), 0, -1):
            candidato = " ".join(tokens[i:i + largo])
            if candidato in MOLECULAS:
                encontradas.append(candidato)
                i += largo
                break
        else:
            por_similitud = _molecula_por_similitud(tokens[i])
            if por_similitud:
                encontradas.append(por_similitud)
            else:
                resto.append(tokens[i])
            i += 1
    return encontradas, resto


# --------------------------------------------------------------------------- #
# Entidades
# --------------------------------------------------------------------------- #
class Principio(NamedTuple):
    core: str            # molécula sin sal (LOSARTAN)
    sal: str = ""        # POTASICO
    conocido: bool = False


@dataclass(frozen=True)
class EntidadesFarma:
    texto: str
    principios: tuple[Principio, ...]
    concentraciones: frozenset   # {"A:500.0000", "R:35.0000", "U:100.0000", "RU:100.0000"}
    formas: frozenset            # formas + modificadores + vías
    vias: frozenset
    presentacion: frozenset      # {"N:30", "V:120", "P:30G"}
    residual: str                # marca / laboratorio / texto libre
    numeros: tuple[str, ...]     # firma numérica para dispositivos

    @property
    def es_farmaco(self) -> bool:
        return bool(self.principios)


def _abs(valor: float, unidad: str) -> str:
    if unidad == "UI":
        return "U:" + _f4(valor)
    return "A:" + _f4(valor * MASA[unidad])


def _rel(valor: float, unidad: str, den: float, unidad_den: str) -> str:
    divisor = den * DENOMINADORES[unidad_den]
    if divisor == 0:
        divisor = 1.0
    if unidad == "UI":
        return "RU:" + _f4(valor / divisor)
    return "R:" + _f4(valor * MASA[unidad] / divisor)


@lru_cache(maxsize=200_000)
def extraer_entidades(texto: str) -> EntidadesFarma:
    toks = tokenizar(texto)
    n = len(toks)
    formas = frozenset(t for t in toks if t in FORMAS or t in MODIFICADORES or t in VIAS)
    vias = frozenset(t for t in toks if t in VIAS)
    topico = bool(formas & TOPICAS)

    conc: set[str] = set()
    pres: set[str] = set()
    numeros: list[str] = []
    i = 0
    while i < n:
        tok = toks[i]
        if tok in ("X", "POR") and i + 1 < n and _es_num(toks[i + 1]):
            v = float(toks[i + 1])
            pres.add("N:" + _fmt_n(v))
            numeros.append(_fmt_n(v))
            i += 2
            continue
        if not _es_num(tok):
            i += 1
            continue

        # Combinaciones: 50/12.5 MG · 50+12.5 MG
        j = i
        valores = [float(tok)]
        while j + 2 < n and toks[j + 1] in ("/", "+") and _es_num(toks[j + 2]):
            valores.append(float(toks[j + 2]))
            j += 2
        numeros.extend(_fmt_n(v) for v in valores)
        sig = toks[j + 1] if j + 1 < n else ""
        if len(valores) > 1:
            if sig in MASA or sig == "UI":
                conc.update(_abs(v, sig) for v in valores)
                i = j + 2
            else:
                i = j + 1
            continue

        v = valores[0]
        if sig in MASA or sig == "UI":
            # Relativa: 125 MG / 5 ML · 100 UI / ML · 35 MG / G
            k = i + 2
            if k < n and toks[k] == "/":
                den, k2 = 1.0, k + 1
                if k2 < n and _es_num(toks[k2]):
                    den = float(toks[k2])
                    numeros.append(_fmt_n(den))
                    k2 += 1
                if k2 < n and toks[k2] in DENOMINADORES:
                    conc.add(_rel(v, sig, den, toks[k2]))
                    if den != 1.0:
                        conc.add(_abs(v, sig))  # dosis por unidad de volumen
                    i = k2 + 1
                    continue
            if sig == "G" and topico:
                pres.add(f"P:{_fmt_n(v)}G")  # contenido neto de crema/ungüento
            else:
                conc.add(_abs(v, sig))
            i += 2
            continue
        if sig == "%":
            conc.add("R:" + _f4(v * 10.0))  # 1 % = 10 mg/ml o mg/g
            i += 2
            continue
        if sig in ("ML", "L"):
            pres.add("V:" + _fmt_n(v * (1000.0 if sig == "L" else 1.0)))
            i += 2
            continue
        if sig in CONTEO:
            pres.add("N:" + _fmt_n(v))
            i += 1
            continue
        i += 1

    # ---- Grupo de principio activo: palabras iniciales antes del primer número/forma
    i = 0
    while i < n and (toks[i] in TOKENS_FORMA or toks[i] in PRESENTACION or toks[i] in STOPWORDS):
        i += 1
    ini_grupo = i
    while i < n:
        t = toks[i]
        if _es_num(t) or t in TOKENS_FORMA or t in PRESENTACION or t in UNIDADES:
            break
        i += 1
    grupo = toks[ini_grupo:i]
    en_grupo = set(range(ini_grupo, i))

    es_dispositivo = (
        (n > 0 and toks[0] in DISPOSITIVOS)
        or (bool(grupo) and grupo[0] in DISPOSITIVOS)
        or any(t in MARCADORES_COSMETICO for t in toks)
    )

    principios: list[Principio] = []
    residual_extra: list[str] = []
    if grupo and not es_dispositivo:
        partes: list[list[str]] = [[]]
        for t in grupo:
            if t in SEPARADORES_PRINCIPIO:
                partes.append([])
            elif t not in STOPWORDS:
                partes[-1].append(t)
        for parte in partes:
            if not parte:
                continue
            conocidas, resto = _buscar_moleculas(parte)
            sales = [t for t in resto if t in SALES_FARMA]
            no_sal = [t for t in resto if t not in SALES_FARMA]
            if conocidas:
                sal = " ".join(sales) if len(conocidas) == 1 else ""
                principios.extend(Principio(m, sal, True) for m in conocidas)
                residual_extra.extend(no_sal)
            elif no_sal:
                principios.append(Principio(" ".join(no_sal), " ".join(sales), False))
        # Sin molécula conocida ni concentración -> no es un fármaco reconocible
        if not any(p.conocido for p in principios) and not conc:
            principios = []
            residual_extra = []

    residual = [
        t for idx, t in enumerate(toks)
        if idx not in en_grupo
        and not _es_num(t)
        and t not in TOKENS_FORMA and t not in PRESENTACION and t not in UNIDADES
        and t not in STOPWORDS and t not in SALES_FARMA and t not in SEPARADORES_PRINCIPIO
    ]
    # Evita duplicados conservando orden
    vistos: set[str] = set()
    residual_txt = " ".join(t for t in residual_extra + residual if not (t in vistos or vistos.add(t)))

    return EntidadesFarma(
        texto=" ".join(toks),
        principios=tuple(dict.fromkeys(principios)),
        concentraciones=frozenset(conc),
        formas=formas,
        vias=vias,
        presentacion=frozenset(pres),
        residual=residual_txt,
        numeros=tuple(sorted(set(numeros))),
    )


# --------------------------------------------------------------------------- #
# Scoring
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Evaluacion:
    score: float
    puntos: float
    rechazo: str | None = None  # "PRINCIPIO" | "CONCENTRACION"


@lru_cache(maxsize=65536)
def _ratio_marca(a: str, b: str) -> float:
    return fuzz.token_set_ratio(a, b)


@lru_cache(maxsize=65536)
def similitud_principio(a: Principio, b: Principio) -> float:
    if a.core == b.core:
        if a.sal == b.sal:
            return 1.0
        if not a.sal or not b.sal:
            return SIM_SAL
        return 0.0  # sales distintas: METOPROLOL TARTRATO vs SUCCINATO
    if a.conocido and b.conocido:
        return 0.0  # dos moléculas conocidas distintas nunca se cruzan por parecido
    r = fuzz.ratio(a.core, b.core)
    return r / 100.0 if r >= RATIO_TIPOGRAFICO else 0.0


@lru_cache(maxsize=65536)
def _compuerta_principio(qps: tuple, cps: tuple) -> tuple[float, int]:
    """(cobertura de los principios pedidos, nº de principios extra en el candidato)."""
    sims = [max(similitud_principio(qp, cp) for cp in cps) for qp in qps]
    extras = sum(1 for cp in cps if max(similitud_principio(qp, cp) for qp in qps) < COBERTURA_MIN)
    return sum(sims) / len(sims), extras


@lru_cache(maxsize=65536)
def comparar_concentraciones(q: frozenset, c: frozenset) -> str:
    """'MATCH' | 'CONFLICTO' | 'NEUTRO' comparando por tipo (A, R, U, RU).

    Todos los tipos presentes en ambos lados deben coincidir: 40MG/0.4ML vs
    60MG/0.6ML comparten R:100 pero difieren en dosis absoluta -> CONFLICTO.
    """
    if not q or not c:
        return "NEUTRO"
    por_tipo_q: dict[str, set] = defaultdict(set)
    por_tipo_c: dict[str, set] = defaultdict(set)
    for k in q:
        por_tipo_q[k.split(":", 1)[0]].add(k)
    for k in c:
        por_tipo_c[k.split(":", 1)[0]].add(k)
    compartidos = set(por_tipo_q) & set(por_tipo_c)
    if not compartidos:
        return "NEUTRO"
    if all(por_tipo_q[t] == por_tipo_c[t] for t in compartidos):
        return "MATCH"
    return "CONFLICTO"


def evaluar(q: EntidadesFarma, c: EntidadesFarma) -> Evaluacion:
    # 1) Compuerta obligatoria de principio activo
    if not q.principios or not c.principios:
        return Evaluacion(0.0, 0.0, "PRINCIPIO")
    cobertura, extras = _compuerta_principio(q.principios, c.principios)
    if cobertura < COBERTURA_MIN:
        return Evaluacion(0.0, 0.0, "PRINCIPIO")
    puntos = PTS_PRINCIPIO * cobertura + PEN_PRINCIPIO_EXTRA * extras
    maximo = PTS_PRINCIPIO

    # 2) Concentración
    if q.concentraciones:
        maximo += PTS_CONCENTRACION
        estado = comparar_concentraciones(q.concentraciones, c.concentraciones)
        if estado == "MATCH":
            puntos += PTS_CONCENTRACION
        elif estado == "CONFLICTO":
            puntos += PEN_CONCENTRACION
            return Evaluacion(0.0, puntos, "CONCENTRACION")

    # 3) Forma farmacéutica (+ vía de administración)
    if q.formas:
        maximo += PTS_FORMA
        if c.formas:
            if q.vias and c.vias and not (q.vias & c.vias):
                puntos += PEN_FORMA
            elif q.formas == c.formas:
                puntos += PTS_FORMA
            elif q.formas & c.formas:
                puntos += PTS_FORMA / 2
            else:
                puntos += PEN_FORMA

    # 4) Presentación / contenido neto
    if q.presentacion:
        maximo += PTS_PRESENTACION
        if q.presentacion == c.presentacion:
            puntos += PTS_PRESENTACION
        elif q.presentacion & c.presentacion:
            puntos += PTS_PRESENTACION / 2

    # 5) Marca comercial / residual
    if q.residual:
        maximo += PTS_MARCA
        if c.residual:
            r = _ratio_marca(q.residual, c.residual)
            if r >= UMBRAL_MARCA:
                puntos += PTS_MARCA * r / 100.0

    score = max(0.0, min(100.0, puntos / maximo * 100.0))
    return Evaluacion(round(score, 2), puntos)


# --------------------------------------------------------------------------- #
# Matcher sobre un catálogo
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Coincidencia:
    indice: int
    score: float
    metodo: str


class InventoryMatcher:
    """Indexa un catálogo (lista de descripciones) y busca la mejor coincidencia.

    Rendimiento (15k+ filas):
      * descripciones con entidades idénticas se evalúan una sola vez;
      * índice principio -> concentración: los grupos con conflicto de
        concentración se descartan sin puntuar cada fila;
      * consultas repetidas se resuelven desde memoria.
    ``precios`` (opcional) desempata a favor de la fila más barata.
    """

    def __init__(self, descripciones: Sequence[str], precios: Sequence[float] | None = None):
        entidades = [extraer_entidades(native.as_text(d)) for d in descripciones]
        self._n = len(entidades)
        precios = list(precios) if precios is not None else [None] * self._n

        def _clave_precio(i: int) -> float:
            p = precios[i]
            return p if (p is not None and p == p and p > 0) else float("inf")

        # Entidades únicas -> fila representativa (la más barata)
        grupos: dict[EntidadesFarma, list[int]] = defaultdict(list)
        for i, e in enumerate(entidades):
            grupos[e].append(i)
        self._unicas: list[EntidadesFarma] = list(grupos)
        self._repr: list[int] = [min(filas, key=lambda i: (_clave_precio(i), i)) for filas in grupos.values()]
        self._precio_repr: list[float] = [_clave_precio(i) for i in self._repr]

        # principio -> concentraciones -> ids de entidades únicas
        self._indice: dict[str, dict[frozenset, list[int]]] = defaultdict(lambda: defaultdict(list))
        for u, e in enumerate(self._unicas):
            for p in e.principios:
                self._indice[p.core][e.concentraciones].append(u)
        self._vocab = list(self._indice)
        self._similares: dict[str, list[str]] = {}

        # Fallback: solo ítems no farmacológicos (dispositivos / cosméticos)
        self._no_farma = [u for u, e in enumerate(self._unicas) if not e.es_farmaco and e.texto]
        self._textos_no_farma = [self._unicas[u].texto for u in self._no_farma]
        # Bloqueo por primera palabra (BOLSA, SONDA, PROTECTOR…): reduce WRatio a su familia.
        self._bloques: dict[str, tuple[list[int], list[str]]] = {}
        for u in self._no_farma:
            primera = self._unicas[u].texto.split(" ", 1)[0]
            ids, textos = self._bloques.setdefault(primera, ([], []))
            ids.append(u)
            textos.append(self._unicas[u].texto)
        self._memo: dict[str, Coincidencia | None] = {}

    def __len__(self) -> int:
        return self._n

    def _cores_similares(self, core: str) -> list[str]:
        if core not in self._similares:
            encontrados = {core} if core in self._indice else set()
            if self._vocab:
                for nombre, _, _ in process.extract(
                    core, self._vocab, scorer=fuzz.ratio, score_cutoff=RATIO_TIPOGRAFICO, limit=None,
                ):
                    encontrados.add(nombre)
            self._similares[core] = sorted(encontrados)
        return self._similares[core]

    def _candidatos(self, q: EntidadesFarma) -> set[int]:
        ids: set[int] = set()
        for p in q.principios:
            for core in self._cores_similares(p.core):
                for conc, unicas in self._indice[core].items():
                    if comparar_concentraciones(q.concentraciones, conc) != "CONFLICTO":
                        ids.update(unicas)
        return ids

    def buscar(self, descripcion) -> Coincidencia | None:
        texto = native.as_text(descripcion)
        if texto in self._memo:
            return self._memo[texto]
        q = extraer_entidades(texto)
        if not q.texto:
            res = None
        elif q.es_farmaco:
            res = None
            mejor_clave = None
            for u in self._candidatos(q):
                ev = evaluar(q, self._unicas[u])
                if ev.rechazo or ev.score < UMBRAL_ACEPTACION:
                    continue
                clave = (-ev.score, self._precio_repr[u], self._repr[u])
                if mejor_clave is None or clave < mejor_clave:
                    mejor_clave = clave
                    res = Coincidencia(self._repr[u], ev.score, FARMA_MATCH)
        else:
            res = self._fallback_fuzzy(q)
        self._memo[texto] = res
        return res

    def _fallback_fuzzy(self, q: EntidadesFarma) -> Coincidencia | None:
        """Dispositivos médicos / cosméticos: RapidFuzz WRatio sobre el catálogo
        normalizado (``process.extract`` top-5 en lugar de ``extractOne`` para
        aplicar guardas: exige la misma firma numérica, 57 MM != 45 MM,
        FPS 50 != FPS 30)."""
        if not self._textos_no_farma:
            return None
        bloque = self._bloques.get(q.texto.split(" ", 1)[0])
        intentos = [bloque] if bloque else []
        intentos.append((self._no_farma, self._textos_no_farma))
        for ids, textos in intentos:
            for _, score, k in process.extract(
                q.texto, textos, scorer=fuzz.WRatio,
                score_cutoff=UMBRAL_FUZZY_DISPOSITIVOS, limit=5,
            ):
                u = ids[k]
                c = self._unicas[u]
                if (q.numeros or c.numeros) and q.numeros != c.numeros:
                    continue
                return Coincidencia(self._repr[u], round(float(score), 2), FUZZY_MATCH)
            if bloque is not None and ids is bloque[0]:
                # La familia existe pero nada pasó las guardas: no buscar en otras familias.
                return None
        return None
