# Compila el núcleo Rust e instálalo en el .venv del proyecto (Windows).
# Requiere Rust (https://rustup.rs) y Visual Studio Build Tools (C++).
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
if (-not (Test-Path .venv)) { python -m venv .venv }
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
# PyO3 0.23 + abi3: permite compilar contra intérpretes más nuevos que los que conoce PyO3.
$env:PYO3_USE_ABI3_FORWARD_COMPATIBILITY = "1"
$env:VIRTUAL_ENV = (Resolve-Path .venv).Path
.\.venv\Scripts\maturin.exe develop --release -m rust_grid_core\Cargo.toml
.\.venv\Scripts\python.exe -c "from farmacruce.core import native; print('Núcleo activo:', native.BACKEND)"
.\.venv\Scripts\python.exe -m pytest -q
