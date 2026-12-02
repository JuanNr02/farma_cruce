"""Punto de entrada de la aplicación de escritorio."""
from __future__ import annotations

import sys


def main() -> int:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from farmacruce.ui import theme
    from farmacruce.ui.main_window import MainWindow

    QApplication.setOrganizationName("FarmaCruce")
    QApplication.setApplicationName("FarmaCruce")
    app = QApplication(sys.argv)
    app.setStyle("Fusion")  # render idéntico en Windows y macOS
    paleta = theme.OSCURO if QSettings().value("tema", "claro") == "oscuro" else theme.CLARO
    theme.aplicar(app, paleta)
    ventana = MainWindow()
    ventana.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
