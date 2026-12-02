"""Núcleo nativo: reglas de CUM, números, TSV y GridStore.

Se ejecuta contra el backend activo (Rust si está compilado) y, si Rust está
disponible, verifica paridad exacta con la implementación de referencia Python.
"""
import pytest

from farmacruce.core import _py_native, native

CUMS = [
    ("0123-01", "00123-01"), ("123-1", "00123-01"), ("0123-1", "00123-01"), ("123-01", "00123-01"),
    ("19912345-3", "19912345-03"), ("20012345-12", "20012345-12"), ("000123-001", "00123-01"),
    ("123 - 1", "00123-01"), ("123–1", "00123-01"), ("123/1", "00123-01"), ("CUM 123-1", "00123-01"),
    ("12345", "12345"), ("19912345.0", "19912345"), ("", ""), ("nan", ""), ("N/A", ""), ("abc", ""),
    ("123.1", "00123"),
]


@pytest.mark.parametrize("entrada,esperado", CUMS)
def test_normalizacion_cum(entrada, esperado):
    assert native.normalize_cum(entrada) == esperado


def test_cum_desde_numeros_y_nulos():
    assert native.normalize_cum(None) == ""
    assert native.normalize_cum(float("nan")) == ""
    assert native.normalize_cum(19912345.0) == "19912345"
    assert native.normalize_cum_batch(["123-1", None, "0123-01"]) == ["00123-01", "", "00123-01"]


NUMEROS = [
    ("$ 1.234,56", 1234.56), ("1,234.56", 1234.56), ("2.500", 2500.0), ("2,500", 2500.0),
    ("12,5", 12.5), ("12.5", 12.5), ("0.500", 0.5), ("1234.567", 1234.567), ("1.234.567", 1234567.0),
    ("-1.500,5", -1500.5), ("COP 15000", 15000.0), ("", None), ("N/A", None), ("123.4560", 123.456),
]


@pytest.mark.parametrize("entrada,esperado", NUMEROS)
def test_parse_number(entrada, esperado):
    v = native.parse_number(entrada)
    assert v == pytest.approx(esperado) if esperado is not None else v is None


def test_parse_number_directo():
    assert native.parse_number(1500) == 1500.0
    assert native.parse_number(float("nan")) is None
    assert native.parse_number_batch([1, "2.500", None, "x"]) == [1.0, 2500.0, None, None]


def test_normalize_text():
    assert native.normalize_text("  Acetaminofén   500 mg ") == "ACETAMINOFEN 500 MG"
    assert native.normalize_text("Niño µg") == "NINO UG"


def test_tsv_excel():
    texto = 'A\tB\r\n"con\ttab"\t"multi\nlinea"\r\n"comilla ""x"""\t\r\n'
    filas = native.parse_tsv(texto)
    assert filas == [["A", "B"], ["con\ttab", "multi\nlinea"], ['comilla "x"', ""]]
    assert native.parse_tsv(native.to_tsv(filas)) == filas
    assert native.parse_tsv("") == []


def test_gridstore_operaciones():
    g = native.GridStore(3)
    g.insert_rows(0, 2)
    assert g.row_count() == 2
    assert g.paste_tsv(1, 1, "a\tb\tc\nd\te") == (2, 2)  # recorta la 3ª columna, crece filas
    assert g.row_count() == 3
    assert g.to_rows() == [["", "", ""], ["", "a", "b"], ["", "d", "e"]]
    assert g.copy_tsv(1, 1, 2, 2) == "a\tb\nd\te"
    assert g.non_empty_count() == 2
    g.clear_block(1, 1, 1, 2)
    assert g.get(1, 1) == "" and g.get(2, 1) == "d"
    g.remove_rows(0, 1)
    assert g.row_count() == 2 and g.get(1, 2) == "e"
    g.set_rows([["x"], ["1", "2", "3", "4"]])
    assert g.to_rows() == [["x", "", ""], ["1", "2", "3"]]
    assert g.column(0) == ["x", "1"]
    assert g.get(99, 99) == ""


@pytest.mark.skipif(native.BACKEND != "Rust", reason="rust_grid_core no compilado")
def test_paridad_rust_python():
    import rust_grid_core as rs

    muestras = [e for e, _ in CUMS] + [e for e, _ in NUMEROS] + ["Ñandú  µg", "  ", "1,2,3", "5.", ".5"]
    for s in muestras:
        assert rs.normalize_cum(s) == _py_native.normalize_cum(s), s
        assert rs.parse_number(s) == _py_native.parse_number(s), s
        assert rs.normalize_text(s) == _py_native.normalize_text(s), s
    texto = 'A\tB\r\n"x\ty"\t"l1\nl2"\n\t\n"q ""z"""'
    assert rs.parse_tsv(texto) == _py_native.parse_tsv(texto)
