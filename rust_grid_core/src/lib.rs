//! rust_grid_core: núcleo nativo de FarmaCruce.
//!
//! * `GridStore`: almacén de celdas para la grilla virtualizada (Qt solo pide
//!   las celdas visibles; las operaciones masivas de pegado/copia/borrado se
//!   resuelven aquí sin cruzar la frontera Python por celda).
//! * Portapapeles TSV compatible con Excel (comillas, saltos de línea, CRLF).
//! * Normalización masiva de CUM, texto y números.
//!
//! La semántica es idéntica a `farmacruce/core/_py_native.py`; los tests de
//! Python verifican la paridad cuando el módulo está compilado.

use pyo3::prelude::*;

// --------------------------------------------------------------------------
// Texto
// --------------------------------------------------------------------------
fn upper_sin_tildes(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for ch in s.chars() {
        let mapeado = match ch {
            'á' | 'à' | 'ä' | 'â' | 'ã' | 'Á' | 'À' | 'Ä' | 'Â' | 'Ã' => 'A',
            'é' | 'è' | 'ë' | 'ê' | 'É' | 'È' | 'Ë' | 'Ê' => 'E',
            'í' | 'ì' | 'ï' | 'î' | 'Í' | 'Ì' | 'Ï' | 'Î' => 'I',
            'ó' | 'ò' | 'ö' | 'ô' | 'õ' | 'Ó' | 'Ò' | 'Ö' | 'Ô' | 'Õ' => 'O',
            'ú' | 'ù' | 'ü' | 'û' | 'Ú' | 'Ù' | 'Ü' | 'Û' => 'U',
            'ñ' | 'Ñ' => 'N',
            'ç' | 'Ç' => 'C',
            'µ' | 'μ' => 'U',
            otro => {
                out.extend(otro.to_uppercase());
                continue;
            }
        };
        out.push(mapeado);
    }
    out
}

fn normalize_text_impl(raw: &str) -> String {
    upper_sin_tildes(raw)
        .split_whitespace()
        .collect::<Vec<&str>>()
        .join(" ")
}

// --------------------------------------------------------------------------
// CUM
// --------------------------------------------------------------------------
const SEPARADORES: [char; 8] = [
    '-', '\u{2010}', '\u{2011}', '\u{2012}', '\u{2013}', '\u{2014}', '_', '/',
];
const NULOS: [&str; 7] = ["NAN", "NONE", "NULL", "N/A", "NA", "#N/A", "-"];

fn zfill(s: &str, ancho: usize) -> String {
    let largo = s.chars().count();
    if largo >= ancho {
        s.to_string()
    } else {
        format!("{}{}", "0".repeat(ancho - largo), s)
    }
}

fn quitar_sufijo_float(s: &str) -> String {
    if let Some((a, b)) = s.split_once('.') {
        if !a.is_empty()
            && a.chars().all(|c| c.is_ascii_digit())
            && !b.is_empty()
            && b.chars().all(|c| c == '0')
        {
            return a.to_string();
        }
    }
    s.to_string()
}

fn normalize_cum_impl(raw: &str) -> String {
    let s = raw.trim();
    if s.is_empty() || NULOS.contains(&s.to_uppercase().as_str()) {
        return String::new();
    }
    let s = quitar_sufijo_float(s);
    let chars: Vec<char> = s.chars().collect();

    let mut corridas: Vec<(usize, usize)> = Vec::new();
    let mut i = 0;
    while i < chars.len() {
        if chars[i].is_ascii_digit() {
            let ini = i;
            while i < chars.len() && chars[i].is_ascii_digit() {
                i += 1;
            }
            corridas.push((ini, i));
        } else {
            i += 1;
        }
    }
    if corridas.is_empty() {
        return String::new();
    }

    let expediente: String = chars[corridas[0].0..corridas[0].1].iter().collect();
    let mut consecutivo: Option<String> = None;
    if corridas.len() >= 2 {
        let hueco: Vec<char> = chars[corridas[0].1..corridas[1].0]
            .iter()
            .filter(|c| !c.is_whitespace())
            .cloned()
            .collect();
        if hueco.is_empty() || (hueco.len() == 1 && SEPARADORES.contains(&hueco[0])) {
            consecutivo = Some(chars[corridas[1].0..corridas[1].1].iter().collect());
        }
    }

    let exp = zfill(expediente.trim_start_matches('0'), 5);
    match consecutivo {
        None => exp,
        Some(c) => format!("{}-{}", exp, zfill(c.trim_start_matches('0'), 2)),
    }
}

// --------------------------------------------------------------------------
// Números ("$ 1.234,56", "2.500", "12,5", "1,234.56")
// --------------------------------------------------------------------------
fn parse_number_impl(raw: &str) -> Option<f64> {
    let kept: Vec<char> = raw
        .trim()
        .chars()
        .filter(|c| c.is_ascii_digit() || *c == '.' || *c == ',' || *c == '-')
        .collect();
    if !kept.iter().any(|c| c.is_ascii_digit()) {
        return None;
    }
    let negativo = kept.first() == Some(&'-');
    let t: String = kept.into_iter().filter(|c| *c != '-').collect();
    let tiene_punto = t.contains('.');
    let tiene_coma = t.contains(',');

    let normal: String = if tiene_punto && tiene_coma {
        let (dec, mil) = if t.rfind('.') > t.rfind(',') {
            ('.', ',')
        } else {
            (',', '.')
        };
        t.chars()
            .filter(|c| *c != mil)
            .map(|c| if c == dec { '.' } else { c })
            .collect()
    } else if tiene_punto || tiene_coma {
        let sep = if tiene_punto { '.' } else { ',' };
        let partes: Vec<&str> = t.split(sep).collect();
        if partes.len() > 2 {
            partes.concat()
        } else {
            let (ent, frac) = (partes[0], partes[1]);
            if frac.len() == 3 && !ent.is_empty() && ent.len() <= 3 && !ent.starts_with('0') {
                format!("{}{}", ent, frac)
            } else {
                format!("{}.{}", ent, frac)
            }
        }
    } else {
        t
    };

    normal
        .parse::<f64>()
        .ok()
        .filter(|v| v.is_finite())
        .map(|v| if negativo { -v } else { v })
}

// --------------------------------------------------------------------------
// TSV (portapapeles de Excel)
// --------------------------------------------------------------------------
fn parse_tsv_impl(text: &str) -> Vec<Vec<String>> {
    let chars: Vec<char> = text.chars().collect();
    let n = chars.len();
    let mut filas: Vec<Vec<String>> = Vec::new();
    let mut fila: Vec<String> = Vec::new();
    let mut campo = String::new();
    let mut en_comillas = false;
    let mut al_inicio = true;
    let mut i = 0;
    while i < n {
        let ch = chars[i];
        if en_comillas {
            if ch == '"' {
                if i + 1 < n && chars[i + 1] == '"' {
                    campo.push('"');
                    i += 2;
                    continue;
                }
                en_comillas = false;
                i += 1;
                continue;
            }
            campo.push(ch);
            i += 1;
            continue;
        }
        if ch == '"' && al_inicio {
            en_comillas = true;
            al_inicio = false;
            i += 1;
            continue;
        }
        if ch == '\t' {
            fila.push(std::mem::take(&mut campo));
            al_inicio = true;
            i += 1;
            continue;
        }
        if ch == '\r' || ch == '\n' {
            fila.push(std::mem::take(&mut campo));
            filas.push(std::mem::take(&mut fila));
            al_inicio = true;
            if ch == '\r' && i + 1 < n && chars[i + 1] == '\n' {
                i += 1;
            }
            i += 1;
            continue;
        }
        campo.push(ch);
        al_inicio = false;
        i += 1;
    }
    if !campo.is_empty() || !fila.is_empty() {
        fila.push(campo);
        filas.push(fila);
    }
    filas
}

fn citar(v: &str) -> String {
    if v.contains(['\t', '\n', '\r', '"']) {
        format!("\"{}\"", v.replace('"', "\"\""))
    } else {
        v.to_string()
    }
}

fn to_tsv_impl(rows: &[Vec<String>]) -> String {
    rows.iter()
        .map(|f| f.iter().map(|c| citar(c)).collect::<Vec<_>>().join("\t"))
        .collect::<Vec<_>>()
        .join("\n")
}

// --------------------------------------------------------------------------
// Funciones expuestas
// --------------------------------------------------------------------------
#[pyfunction]
fn normalize_text(raw: &str) -> String {
    normalize_text_impl(raw)
}

#[pyfunction]
fn normalize_text_batch(py: Python<'_>, values: Vec<String>) -> Vec<String> {
    py.allow_threads(|| values.iter().map(|v| normalize_text_impl(v)).collect())
}

#[pyfunction]
fn normalize_cum(raw: &str) -> String {
    normalize_cum_impl(raw)
}

#[pyfunction]
fn normalize_cum_batch(py: Python<'_>, values: Vec<String>) -> Vec<String> {
    py.allow_threads(|| values.iter().map(|v| normalize_cum_impl(v)).collect())
}

#[pyfunction]
fn parse_number(raw: &str) -> Option<f64> {
    parse_number_impl(raw)
}

#[pyfunction]
fn parse_number_batch(py: Python<'_>, values: Vec<String>) -> Vec<Option<f64>> {
    py.allow_threads(|| values.iter().map(|v| parse_number_impl(v)).collect())
}

#[pyfunction]
fn parse_tsv(text: &str) -> Vec<Vec<String>> {
    parse_tsv_impl(text)
}

#[pyfunction]
fn to_tsv(rows: Vec<Vec<String>>) -> String {
    to_tsv_impl(&rows)
}

// --------------------------------------------------------------------------
// GridStore
// --------------------------------------------------------------------------
#[pyclass(module = "rust_grid_core")]
pub struct GridStore {
    cols: usize,
    data: Vec<Vec<String>>,
}

impl GridStore {
    fn fila_vacia(&self) -> Vec<String> {
        vec![String::new(); self.cols]
    }
}

#[pymethods]
impl GridStore {
    #[new]
    fn new(cols: usize) -> Self {
        GridStore { cols, data: Vec::new() }
    }

    fn row_count(&self) -> usize {
        self.data.len()
    }

    fn col_count(&self) -> usize {
        self.cols
    }

    fn get(&self, row: usize, col: usize) -> String {
        if row < self.data.len() && col < self.cols {
            self.data[row][col].clone()
        } else {
            String::new()
        }
    }

    fn set(&mut self, row: usize, col: usize, value: String) {
        if col >= self.cols {
            return;
        }
        while row >= self.data.len() {
            let f = self.fila_vacia();
            self.data.push(f);
        }
        self.data[row][col] = value;
    }

    fn insert_rows(&mut self, at: usize, count: usize) {
        let at = at.min(self.data.len());
        let nuevas: Vec<Vec<String>> = (0..count).map(|_| self.fila_vacia()).collect();
        self.data.splice(at..at, nuevas);
    }

    fn remove_rows(&mut self, at: usize, count: usize) {
        if at >= self.data.len() {
            return;
        }
        let fin = (at + count).min(self.data.len());
        self.data.drain(at..fin);
    }

    fn set_rows(&mut self, rows: Vec<Vec<String>>) {
        let cols = self.cols;
        self.data = rows
            .into_iter()
            .map(|mut r| {
                r.truncate(cols);
                r.resize(cols, String::new());
                r
            })
            .collect();
    }

    fn to_rows(&self) -> Vec<Vec<String>> {
        self.data.clone()
    }

    fn column(&self, col: usize) -> Vec<String> {
        if col >= self.cols {
            return Vec::new();
        }
        self.data.iter().map(|r| r[col].clone()).collect()
    }

    fn non_empty_count(&self) -> usize {
        self.data
            .iter()
            .filter(|r| r.iter().any(|c| !c.trim().is_empty()))
            .count()
    }

    fn paste_rows(&mut self, row: usize, col: usize, rows: Vec<Vec<String>>) -> (usize, usize) {
        if col >= self.cols || rows.is_empty() {
            return (0, 0);
        }
        let mut ancho = 0;
        let alto = rows.len();
        for (i, fila) in rows.into_iter().enumerate() {
            let largo = fila.len();
            for (j, v) in fila.into_iter().enumerate() {
                if col + j < self.cols {
                    self.set(row + i, col + j, v);
                }
            }
            ancho = ancho.max(largo.min(self.cols - col));
        }
        (alto, ancho)
    }

    fn paste_tsv(&mut self, row: usize, col: usize, text: &str) -> (usize, usize) {
        let filas = parse_tsv_impl(text);
        self.paste_rows(row, col, filas)
    }

    fn copy_tsv(&self, r0: usize, c0: usize, r1: usize, c1: usize) -> String {
        let filas: Vec<Vec<String>> = (r0..=r1)
            .map(|r| (c0..=c1).map(|c| self.get(r, c)).collect())
            .collect();
        to_tsv_impl(&filas)
    }

    fn clear_block(&mut self, r0: usize, c0: usize, r1: usize, c1: usize) {
        let r_fin = (r1 + 1).min(self.data.len());
        let c_fin = (c1 + 1).min(self.cols);
        for r in r0..r_fin {
            for c in c0..c_fin {
                self.data[r][c].clear();
            }
        }
    }

    fn __len__(&self) -> usize {
        self.data.len()
    }
}

#[pymodule]
fn rust_grid_core(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(normalize_text, m)?)?;
    m.add_function(wrap_pyfunction!(normalize_text_batch, m)?)?;
    m.add_function(wrap_pyfunction!(normalize_cum, m)?)?;
    m.add_function(wrap_pyfunction!(normalize_cum_batch, m)?)?;
    m.add_function(wrap_pyfunction!(parse_number, m)?)?;
    m.add_function(wrap_pyfunction!(parse_number_batch, m)?)?;
    m.add_function(wrap_pyfunction!(parse_tsv, m)?)?;
    m.add_function(wrap_pyfunction!(to_tsv, m)?)?;
    m.add_class::<GridStore>()?;
    m.add("__version__", env!("CARGO_PKG_VERSION"))?;
    Ok(())
}

// --------------------------------------------------------------------------
// Tests nativos (cargo test)
// --------------------------------------------------------------------------
#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cum_reglas_obligatorias() {
        for entrada in ["0123-01", "123-1", "0123-1", "123-01"] {
            assert_eq!(normalize_cum_impl(entrada), "00123-01");
        }
        assert_eq!(normalize_cum_impl("19912345-3"), "19912345-03");
        assert_eq!(normalize_cum_impl("19912345.0"), "19912345");
        assert_eq!(normalize_cum_impl(" nan "), "");
    }

    #[test]
    fn numeros() {
        assert_eq!(parse_number_impl("$ 1.234,56"), Some(1234.56));
        assert_eq!(parse_number_impl("2.500"), Some(2500.0));
        assert_eq!(parse_number_impl("12,5"), Some(12.5));
        assert_eq!(parse_number_impl("0.500"), Some(0.5));
        assert_eq!(parse_number_impl("abc"), None);
    }

    #[test]
    fn tsv_ida_y_vuelta() {
        let filas = vec![
            vec!["a".to_string(), "b\tc".to_string()],
            vec!["\"x\"".to_string(), "l1\nl2".to_string()],
        ];
        assert_eq!(parse_tsv_impl(&to_tsv_impl(&filas)), filas);
        assert_eq!(parse_tsv_impl("a\tb\r\nc\td\r\n").len(), 2);
    }
}
