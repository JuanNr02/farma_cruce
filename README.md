# FarmaCruce

Aplicación de escritorio (Windows / macOS) para cruzar catálogos, auditar precios y calcular
rentabilidad entre la base de precios interna de una distribuidora farmacéutica y N cotizaciones
de proveedores y laboratorios, y para **cotizar solicitudes de clientes** con stock por bodega,
abastecimiento al mejor proveedor y precios de venta con margen.

**Stack:** PySide6 (Qt 6) · núcleo nativo Rust (`pyo3` + `maturin`) · pandas · openpyxl · xlrd · rapidfuzz.

## Arquitectura

```
farma_cruce/
├── main.py                        # lanzador (también entrada de PyInstaller)
├── rust_grid_core/                # núcleo nativo Rust → módulo Python `rust_grid_core`
│   ├── Cargo.toml / pyproject.toml
│   └── src/lib.rs                 # GridStore, TSV Excel, normalización CUM/texto/números
├── farmacruce/
│   ├── core/
│   │   ├── native.py              # puente: Rust si está compilado, si no gemelo Python
│   │   ├── _py_native.py          # implementación de referencia (misma API y semántica)
│   │   ├── schema.py              # columnas estándar y sinónimos de encabezados
│   │   ├── cum_cleaner.py         # Regla 1: CUM → XXXXX-XX
│   │   ├── farma_dicts.py         # moléculas, dispositivos, sinónimos
│   │   ├── farma_matcher.py       # EntidadesFarma + InventoryMatcher (botón IA)
│   │   ├── price_engine.py        # cruce estándar / IA, modos, cálculos financieros
│   │   └── quote_engine.py        # cotización a clientes: stock, abastecimiento, márgenes
│   ├── io/excel_handler.py        # plantillas, lectura .xlsx/.xls/.xlsm/.csv, exportaciones
│   └── ui/                        # PySide6: tema, grilla Excel, paneles, resultados, hilos
├── tests/                         # pytest (núcleo, matcher, motor, Excel)
└── scripts/                       # compilación Rust y empaquetado
```

`farmacruce/io` es un subpaquete (`farmacruce.io`), así que no tapa al módulo `io` de la
biblioteca estándar. Ejecute siempre desde la raíz (`python main.py`).

## Ejecutar

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python main.py          # funciona ya, con el núcleo Python
.\scripts\build_rust.ps1                # opcional: compila Rust (maturin develop --release)
```
En macOS: `./scripts/build_rust.sh` y `python main.py`. La barra de estado muestra
`Núcleo Rust` o `Núcleo Python`. Tests: `python -m pytest -q`. Cuando el núcleo Rust está
compilado, `test_paridad_rust_python` verifica que Rust y Python den resultados idénticos.

## Reglas de negocio implementadas

| Regla | Dónde |
|---|---|
| CUM `0123-1`, `123-01`… → `00123-01`; expedientes de 6 a 8 dígitos sin truncar | `cum_cleaner` / `lib.rs` |
| **Comparar Precios:** solo pandas sobre `CUM_NORM`; INVIMA exacto cuando falta el CUM en uno de los dos lados | `MotorCruce.cruce_estandar` |
| **Coincidencia IA / Molécula:** solo para lo que no cruzó por código | `MotorCruce.cruce_ia` |
| Compuerta de principio activo (300 pts, cobertura ≥ 0,65, `fuzz.ratio ≥ 90`), penalización −400 por principio extra, sal ≈ 0,90 | `evaluar` |
| Concentración (350 / −300 con rechazo `CONCENTRACION`), forma (100 / −50), presentación (100), marca (120 con `token_set_ratio ≥ 60`) | `evaluar` |
| Dispositivos y cosméticos → RapidFuzz `WRatio` | `_fallback_fuzzy` |

**Score IA** = puntos obtenidos / puntos posibles según lo que trae la descripción consultada × 100.
Se acepta si es ≥ 60 y no hay rechazo clínico.

Decisiones que van más allá de la especificación (todas conservadoras):
- Las concentraciones deben coincidir en **todos** los tipos comparables. Ejemplo: Enoxaparina
  40 mg/0,4 ml y 60 mg/0,6 ml tienen la misma concentración relativa (100 mg/ml), pero dosis
  distinta, así que no cruzan.
- Dos moléculas del diccionario nunca se cruzan por parecido ortográfico. Ejemplo:
  PREDNISONA y PREDNISOLONA dan 91 en `fuzz.ratio`, pero no cruzan.
- Sales distintas no cruzan (METOPROLOL TARTRATO ≠ SUCCINATO). Una sal frente a ninguna sal sí
  cruza, con similitud 0,90.
- El fallback de dispositivos usa umbral 80 (WRatio es generoso) y top‑5 en lugar de `extractOne`,
  para exigir la misma firma numérica: 57 mm ≠ 45 mm y FPS 50 ≠ FPS 30.
- Si un CUM se repite dentro de una cotización, se toma la fila más barata (por precio unidad y, a
  igualdad o si falta, por precio presentación). En los empates de la IA se aplica el mismo criterio.

**Cálculos.** No hay selector de precio: cada cruce evalúa a la vez y de forma independiente las dos
métricas, `UND` (`PRECIO UND`, p. ej. 1 tableta) y `PRES` (`PRECIO PRESENTACION`, p. ej. la caja x 30).
Para cada métrica M, en modo completo: `MEJOR OPCIÓN M`, `PRECIO MIN M`,
`DIF M ($) = MI PRECIO M − PRECIO MIN M` y `% RENT M = DIF M / MI PRECIO M` (verde si es positiva,
roja si es sobrecosto). En modo externo: `MEJOR OPCIÓN M`, `PRECIO MIN M`, `2ª OPCIÓN M`, `2º PRECIO M`,
`AHORRO M ($) = 2º PRECIO M − PRECIO MIN M` y `% AHORRO M = AHORRO M / 2º PRECIO M`. La celda ganadora de
cada métrica se resalta en verde esmeralda en pantalla y en el Excel. En el modo externo, el pivote es
la unión de las opciones (sin duplicar ítems ya emparejados) o la Opción 1. Los precios vacíos o ≤ 0
no compiten en su métrica: un proveedor que solo cotizó la presentación compite en `PRES` sin afectar
el cálculo `UND`.

## Cotización a Clientes

Tercer modo de la barra superior. Pestañas: **Solicitud Cliente** (grilla `DESCRIPCION`, `CUM`,
`INVIMA`, `CANTIDAD SOLICITADA`, `TIPO UNIDAD SOLICITADA`, más cliente, fecha, validez y empresa),
**Base Interna + Stock**, **Cotizaciones Proveedores** y **Cotización Cliente** (vista interna).

- **Base interna con stock:** `STOCK BODEGA A (EMPAQUE/CAJAS)`, `STOCK BODEGA B (DISPENSACIÓN/UNIDAD
  MÍNIMA)` y `STOCK BODEGA C (ADICIONAL - OPCIONAL)`. Las bodegas nunca se suman. Si el archivo no
  trae stock, se toma 0.
- **Homologación:** «Generar Cotización» cruza por CUM normalizado y luego INVIMA exacto contra la base
  y todos los proveedores. «Coincidencia IA / Molécula» agrega `InventoryMatcher` para lo que no
  cruzó por código (mismas reglas clínicas que la comparación de precios).
- **Disponibilidad:** una solicitud por *Unidad* se cubre con la Bodega B y una por *Presentación* con
  la Bodega A. La Bodega C es informativa. Si el tipo viene vacío, se autodetecta: *Presentación* si
  la descripción dice caja/empaque, si no *Unidad*. Estados: `DISPONIBLE_INTERNO`, `PARCIAL_INTERNO`
  (con la cantidad a comprar) y `SIN_STOCK_COMPRAR`.
- **Costo base:** con stock suficiente, el costo propio (o el mejor proveedor si es más barato y está
  activo «Preferir proveedor más barato»). Con stock insuficiente, el mejor proveedor (precio > 0 más
  bajo, evaluado por separado en UND y PRES). Si ningún proveedor lo ofrece, el costo propio, marcado
  `COSTO PROPIO (sin proveedor)`.
- **Precios:** escenarios 10 %, 15 % y 20 % con fórmula seleccionable y visible en el encabezado:
  margen sobre venta `PVP = C/(1-m)` o markup `PVP = C×(1+m)`. El margen por defecto se elige con
  10 % / 15 % / 20 % / Personalizado, y cada fila se puede ajustar con doble clic en `MARGEN ELEGIDO`.
  Cambiar márgenes o fórmula recalcula al instante sin repetir el cruce.
- **Salidas:** «Exportar Análisis Interno» (hoja *Análisis Interno y Compras* + *Parámetros*, con el
  filtro activo) y «Exportar Cotización Cliente (.xlsx)»: documento comercial con encabezado, validez,
  `Ítem`, `Descripción Producto`, `CUM`, `INVIMA`, `Cantidad`, `Precio Unitario Venta`, `Valor Total`
  y `TOTAL COTIZACIÓN`, sin costos, márgenes, stock ni nombres de proveedores.

## Importación con mapeo de columnas

«Cargar archivo» en cualquier grilla (Solicitud, Base, Proveedores) abre una vista previa antes de
importar:

- **Hoja:** selector si el libro tiene varias. Se muestran las primeras filas con números de fila y
  letras de columna. Las celdas combinadas se resuelven: cada celda cubierta toma el valor de la
  esquina superior izquierda (.xlsx, .xls y .csv).
- **Filas:** «Fila de encabezados» se autodetecta por sinónimos (0 = sin encabezado) e «Iniciar
  importación desde fila» permite saltar títulos y subencabezados. También con clic derecho sobre
  una fila: *Usar como encabezado* / *Iniciar datos desde aquí*.
- **Columnas:** cada campo destino tiene un combo «Col B · [encabezado]» o «No incluir». Atajo:
  active un campo y haga clic en el encabezado de la columna; se marca en esmeralda y pasa al
  siguiente campo sin asignar. Una columna alimenta un solo campo.
- «Importar Datos Mapeados» queda deshabilitado mientras falten campos obligatorios.

## Navegación tipo Excel en las grillas

En macOS, `Cmd` funciona igual que `Ctrl`.

| Atajo | Acción |
|---|---|
| `Ctrl + Flechas` | Salta al borde del bloque con datos (o al extremo de la tabla) |
| `Shift + Flechas` | Extiende la selección desde la celda ancla |
| `Ctrl + Shift + Flechas` | Extiende la selección hasta el borde del bloque |
| `Ctrl + Inicio` / `Ctrl + Fin` | Primera celda / última fila y columna con datos |
| `Ctrl + Espacio` / `Shift + Espacio` | Selecciona la columna / la fila completa |
| `Ctrl + A` | Rango con datos; una segunda vez, toda la grilla |
| `Supr` / `Retroceso` | Limpia toda la selección (se deshace en un solo `Ctrl + Z`) |
| `Shift + Clic` | Extiende la selección conservando la ancla |

## Empaquetado

**Windows (`.exe`):** `.\scripts\build_rust.ps1` y después `.\scripts\package_windows.ps1`. El
resultado queda en `dist\FarmaCruce\FarmaCruce.exe`. Para distribuir, comprima esa carpeta o cree
un instalador con Inno Setup. Firmar con un certificado de código evita la alerta de SmartScreen.

**macOS (`.app`):** debe generarse en un Mac. Ejecute `./scripts/build_rust.sh` y después
`./scripts/package_macos.sh`. Para Intel y Apple Silicon en una sola app, use un Python
`universal2` y `maturin ... --target universal2-apple-darwin`. Para distribuir fuera de su
equipo: `codesign` con un Developer ID, luego `xcrun notarytool submit` y `stapler`.

PyInstaller no hace compilación cruzada: cada sistema operativo se empaqueta en su propia máquina,
o en CI con GitHub Actions usando `windows-latest` y `macos-latest`.

`pyo3 0.23` se fijó por estabilidad de API. Con `abi3-py39`, la rueda sirve para Python ≥ 3.9;
los scripts definen `PYO3_USE_ABI3_FORWARD_COMPATIBILITY=1` para intérpretes más nuevos que esa
versión de PyO3.
