#!/usr/bin/env bash
# Empaqueta FarmaCruce.app (dist/FarmaCruce.app). Ejecutar después de build_rust.sh, EN un Mac
# (PyInstaller no hace compilación cruzada). Para Apple Silicon + Intel use un Python universal2
# y compile Rust con: maturin develop --release --target universal2-apple-darwin
set -euo pipefail
cd "$(dirname "$0")/.."
source .venv/bin/activate
pyinstaller --noconfirm --clean --windowed --name FarmaCruce \
    --osx-bundle-identifier co.farmacruce.app \
    --collect-submodules farmacruce \
    --hidden-import rust_grid_core \
    --exclude-module tkinter --exclude-module matplotlib \
    main.py
# Firma ad-hoc (para distribución externa: codesign con Developer ID + notarytool)
codesign --force --deep --sign - dist/FarmaCruce.app
echo "Listo: dist/FarmaCruce.app"
