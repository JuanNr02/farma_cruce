#!/usr/bin/env bash
# Compila el núcleo Rust e instálalo en el .venv del proyecto (macOS / Linux).
# Requiere Rust (https://rustup.rs) y Xcode Command Line Tools en macOS.
set -euo pipefail
cd "$(dirname "$0")/.."
[ -d .venv ] || python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export PYO3_USE_ABI3_FORWARD_COMPATIBILITY=1
maturin develop --release -m rust_grid_core/Cargo.toml
python -c "from farmacruce.core import native; print('Núcleo activo:', native.BACKEND)"
python -m pytest -q
