# Empaqueta FarmaCruce.exe (carpeta dist\FarmaCruce\). Ejecutar después de build_rust.ps1.
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
.\.venv\Scripts\pyinstaller.exe --noconfirm --clean --windowed --name FarmaCruce `
    --collect-submodules farmacruce `
    --hidden-import rust_grid_core `
    --exclude-module tkinter --exclude-module matplotlib `
    main.py
Write-Host "Listo: dist\FarmaCruce\FarmaCruce.exe"
