"""Lanzador: python main.py  (también lo usa PyInstaller como script de entrada)."""
import sys

from farmacruce.app import main

if __name__ == "__main__":
    sys.exit(main())
