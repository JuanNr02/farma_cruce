"""Motor farmacológico: entidades, compuertas clínicas y fallback de dispositivos."""
import pytest

from farmacruce.core.farma_matcher import (
    FARMA_MATCH, FUZZY_MATCH, InventoryMatcher, evaluar, extraer_entidades,
)


def ev(a, b):
    return evaluar(extraer_entidades(a), extraer_entidades(b))


def test_entidades_basicas():
    e = extraer_entidades("Acetaminofeno 500 mg tabletas x 100 Anglofarma")
    assert [p.core for p in e.principios] == ["ACETAMINOFEN"]
    assert e.concentraciones == {"A:500.0000"}
    assert "TABLETA" in e.formas
    assert e.presentacion == {"N:100"}
    assert e.residual == "ANGLOFARMA"


def test_concentraciones_relativas_y_porcentaje():
    assert "R:30.0000" in extraer_entidades("ACETAMINOFEN 150MG/5ML JBE").concentraciones
    assert extraer_entidades("CLOTRIMAZOL 1% CREMA 40G").concentraciones == {"R:10.0000"}
    assert "P:40G" in extraer_entidades("CLOTRIMAZOL 1% CREMA 40G").presentacion
    assert extraer_entidades("INSULINA GLARGINA 100 UI/ML").concentraciones == {"RU:100.0000"}
    assert extraer_entidades("AMOXICILINA 1 G TAB").concentraciones == {"A:1000.0000"}


def test_mismo_producto_distinto_laboratorio():
    r = ev("ACETAMINOFEN 500MG TAB GENFAR", "ACETAMINOFENO 500 MG TABLETAS ANGLOFARMA")
    assert r.rechazo is None and r.score >= 60


def test_sal_no_impide_cruce():
    r = ev("LOSARTAN POTASICO 50 MG TABLETAS", "LOSARTAN 50MG TAB")
    assert r.rechazo is None and r.score >= 60


def test_combinacion_no_cruza_con_monofarmaco():
    assert ev("LOSARTAN 50 MG TAB", "LOSARTAN + HIDROCLOROTIAZIDA 50/12.5 MG TAB").rechazo is not None
    assert ev("LOSARTAN + HCTZ 50/12.5 MG TAB", "LOSARTAN 50 MG TAB").rechazo == "PRINCIPIO"


def test_concentracion_distinta_rechazo_clinico():
    assert ev("LOSARTAN 50 MG TAB", "LOSARTAN 100 MG TAB").rechazo == "CONCENTRACION"
    assert ev("ACETAMINOFEN 500 MG TAB", "ACETAMINOFEN 150MG/5ML JARABE").rechazo == "CONCENTRACION"


def test_enoxaparina_formatos_distintos():
    r = ev("ENOXAPARINA SODICA 40MG/0.4ML JER PRELLENADA", "ENOXAPARINA 40 MG JERINGA 0.4ML")
    assert r.rechazo is None and r.score >= 60
    assert ev("ENOXAPARINA 40MG/0.4ML", "ENOXAPARINA 60MG/0.6ML").rechazo == "CONCENTRACION"


def test_moleculas_conocidas_parecidas_no_cruzan():
    assert ev("PREDNISONA 5 MG TAB", "PREDNISOLONA 5 MG TAB").rechazo == "PRINCIPIO"


def test_error_tipografico_tolerado():
    e = extraer_entidades("ACETAMINOFFEN 500 MG")
    assert [p.core for p in e.principios] == ["ACETAMINOFEN"]


def test_dispositivos_y_cosmeticos_van_a_fallback():
    for d in ["BOLSA COLOSTOMIA 57MM", "SONDA FOLEY 2 VIAS 16FR", "PROTECTOR SOLAR FPS 50",
              "PROTECTOR LABIAL FPS 30", "JERINGA INSULINA 1ML"]:
        assert not extraer_entidades(d).es_farmaco, d


@pytest.fixture
def catalogo():
    return InventoryMatcher([
        "ACETAMINOFENO 500 MG TABLETAS ANGLOFARMA",   # 0
        "LOSARTAN + HIDROCLOROTIAZIDA 50/12.5 MG",    # 1
        "LOSARTAN 50MG TAB MK",                       # 2
        "BOLSA COLOSTOMIA 57 MM CONVATEC",            # 3
        "BOLSA COLOSTOMIA 45 MM CONVATEC",            # 4
        "PROTECTOR SOLAR FPS 30 ISDIN 50ML",          # 5
        "INSULINA GLARGINA 100UI/ML X 3ML PEN",       # 6
    ])


def test_matcher_farmacos(catalogo):
    c = catalogo.buscar("ACETAMINOFEN 500MG TAB GENFAR")
    assert c and c.indice == 0 and c.metodo == FARMA_MATCH
    c = catalogo.buscar("LOSARTAN POTASICO 50 MG")
    assert c and c.indice == 2
    c = catalogo.buscar("INSULINA GLARGINA 100 U.I./ML PEN 3 ML")
    assert c and c.indice == 6
    assert catalogo.buscar("LOSARTAN 100MG TAB") is None


def test_matcher_dispositivos(catalogo):
    c = catalogo.buscar("BOLSA COLOSTOMIA 57MM COLOPLAST")
    assert c and c.indice == 3 and c.metodo == FUZZY_MATCH
    assert catalogo.buscar("PROTECTOR SOLAR FPS 50 ISDIN 50ML") is None  # FPS distinto
