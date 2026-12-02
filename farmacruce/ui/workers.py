"""Ejecución del cruce fuera del hilo de la UI."""
from __future__ import annotations

import time
import traceback

from PySide6.QtCore import QObject, Signal, Slot

from farmacruce.core import quote_engine
from farmacruce.core.price_engine import MotorCruce


class TareaWorker(QObject):
    """Ejecuta una función cualquiera fuera del hilo de la UI (p. ej. exportar)."""

    terminado = Signal(object)
    error = Signal(str)

    def __init__(self, fn, *args, **kwargs):
        super().__init__()
        self._fn, self._args, self._kwargs = fn, args, kwargs

    @Slot()
    def run(self) -> None:
        try:
            self.terminado.emit(self._fn(*self._args, **self._kwargs))
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self.error.emit(f"{type(e).__name__}: {e}")


class CruceWorker(QObject):
    progreso = Signal(int, int, str)
    terminado = Signal(object)
    error = Signal(str)

    def __init__(self, opciones, base, modo, pivote, usar_ia):
        super().__init__()
        self._args = dict(opciones=opciones, base=base, modo=modo, pivote=pivote)
        self._usar_ia = usar_ia

    @Slot()
    def run(self) -> None:
        t0 = time.perf_counter()
        try:
            self.progreso.emit(0, 0, "Normalizando CUM y cruzando por código…")
            motor = MotorCruce(**self._args)
            motor.cruce_estandar()
            if self._usar_ia:
                motor.cruce_ia(lambda h, t: self.progreso.emit(h, t, "Coincidencia IA / Molécula"))
            res = motor.resultado()
            res.duracion = time.perf_counter() - t0
            self.terminado.emit(res)
        except ValueError as e:
            self.error.emit(str(e))
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self.error.emit(f"Error inesperado ({type(e).__name__}): {e}")


class CotizacionWorker(QObject):
    """Etapa pesada de la cotización (homologación + stock + abastecimiento).
    Los precios de venta se calculan luego en la UI, al instante."""

    progreso = Signal(int, int, str)
    terminado = Signal(object)
    error = Signal(str)

    def __init__(self, solicitud, base, proveedores, usar_ia):
        super().__init__()
        self._args = (solicitud, base, proveedores, usar_ia)

    @Slot()
    def run(self) -> None:
        t0 = time.perf_counter()
        try:
            self.progreso.emit(0, 0, "Homologando la solicitud por CUM / INVIMA…")
            solicitud, base, proveedores, usar_ia = self._args
            cruce = quote_engine.cruzar_solicitud(
                solicitud, base, proveedores, usar_ia,
                lambda h, t: self.progreso.emit(h, t, "Coincidencia IA / Molécula"))
            cruce.duracion = time.perf_counter() - t0
            self.terminado.emit(cruce)
        except ValueError as e:
            self.error.emit(str(e))
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self.error.emit(f"Error inesperado ({type(e).__name__}): {e}")
