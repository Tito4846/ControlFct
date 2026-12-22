"""Maestros de Xubio por cliente (XubioMaestrosService): proveedores, productos y
percepciones de cada empresa, indexados por el CUIT limpio (11 dígitos) del cliente.

Nada de esto está en el código: se trae por la API de Xubio («Traer de Xubio» en el
Conversor) o se edita por la API. Queda en ``data/xubio_maestros.json``:

    {
      "30710809883": {
        "razonSocialCliente": "PICCININI y ASOCIADOS S.A.",
        "proveedores": {"30717676269": "ABATE GROUP  S. R. L."},
        "productos": ["Equipos de Computacion 10,5", ...],        # los de Compras
        "percepciones": ["Percepción IIBB Buenos Aires", ...],
        "productosVentas": ["Honorarios", ...],                   # los de Ventas
        "actualizado": "2026-12-01T14:50:27"
      }
    }

El CUIT del cliente es el de Clientes (``arca.cuit_representado``). Lo que se había
traído antes por nombre de empresa (``xubio_productos.json``) se pasa acá la primera vez.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from pathlib import Path

from pydantic import BaseModel, Field, field_validator

from ..core import config
from ..core.storage import ClientesRepository

logger = logging.getLogger(__name__)


def limpiar_cuit(cuit: str) -> str:
    """«30-71080988-3» -> «30710809883»; "" si no son 11 dígitos."""
    digitos = re.sub(r"\D", "", str(cuit or ""))
    return digitos if len(digitos) == 11 else ""


class MaestroXubio(BaseModel):
    razonSocialCliente: str = Field(default="", max_length=200)
    proveedores: dict[str, str] = Field(default_factory=dict)  # CUIT limpio -> nombre exacto en Xubio
    productos: list[str] = Field(default_factory=list, max_length=5000)
    percepciones: list[str] = Field(default_factory=list, max_length=2000)
    productosVentas: list[str] = Field(default_factory=list, max_length=5000)
    actualizado: str | None = None

    @field_validator("proveedores", mode="before")
    @classmethod
    def _proveedores(cls, v: dict) -> dict:
        salida = {}
        for cuit, nombre in (v or {}).items():
            if (c := limpiar_cuit(cuit)) and str(nombre or "").strip():
                salida[c] = str(nombre).strip()
        return salida

    @field_validator("productos", "percepciones", "productosVentas", mode="before")
    @classmethod
    def _sin_repetidos(cls, v: list) -> list:
        return list(dict.fromkeys(str(x).strip() for x in (v or []) if str(x or "").strip()))


class XubioMaestrosService:
    def __init__(self, data_dir: str | Path | None = None) -> None:
        self._dir = Path(data_dir) if data_dir else None
        self._lock = threading.RLock()

    @property
    def dir(self) -> Path:
        return self._dir or Path(config.DATA_DIR)

    @property
    def ruta(self) -> Path:
        return self.dir / "xubio_maestros.json"

    @property
    def ruta_legado(self) -> Path:
        return self.dir / "xubio_productos.json"

    # --- lectura / escritura -------------------------------------------------
    def todos(self) -> dict[str, dict]:
        with self._lock:
            try:
                datos = json.loads(self.ruta.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {}
            return datos if isinstance(datos, dict) else {}

    def obtener(self, cuit: str) -> MaestroXubio:
        """El maestro del cliente (vacío si todavía no se trajo nada)."""
        return MaestroXubio.model_validate(self.todos().get(limpiar_cuit(cuit)) or {})

    def guardar(self, cuit: str, maestro: MaestroXubio | dict) -> MaestroXubio:
        if not (c := limpiar_cuit(cuit)):
            raise ValueError(f"CUIT de cliente inválido: «{cuit}».")
        maestro = MaestroXubio.model_validate(maestro if isinstance(maestro, dict) else maestro.model_dump())
        with self._lock:
            todo = self.todos()
            todo[c] = maestro.model_dump()
            self.ruta.parent.mkdir(parents=True, exist_ok=True)
            temporal = self.ruta.with_suffix(".tmp")
            temporal.write_text(json.dumps(todo, ensure_ascii=False, indent=1), encoding="utf-8")
            temporal.replace(self.ruta)
        return maestro

    # --- clientes ------------------------------------------------------------
    @staticmethod
    def cuit_del_cliente(nombre: str, clientes: ClientesRepository) -> str:
        datos = clientes.obtener_publico(nombre) or {}
        return limpiar_cuit((datos.get("arca") or {}).get("cuit_representado", ""))

    def del_cliente(self, nombre: str, clientes: ClientesRepository) -> MaestroXubio:
        """El maestro de la empresa elegida en el Conversor (por su nombre en Clientes)."""
        self.migrar_legado(clientes)
        cuit = self.cuit_del_cliente(nombre, clientes)
        return self.obtener(cuit) if cuit else MaestroXubio()

    def migrar_legado(self, clientes: ClientesRepository) -> None:
        """Pasa lo traído antes por nombre de empresa (xubio_productos.json) a este
        archivo por CUIT. Una sola vez: no pisa lo que ya está acá."""
        with self._lock:
            if not self.ruta_legado.exists():
                return
            try:
                legado = json.loads(self.ruta_legado.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return
            todo = self.todos()
            for nombre, datos in (legado or {}).items():
                cuit = self.cuit_del_cliente(nombre, clientes)
                if cuit and cuit not in todo and isinstance(datos, dict):
                    self.guardar(cuit, desde_bot(nombre, datos))
            # Se archiva solo si pasaron todas las empresas (una sin CUIT en Clientes espera).
            if all(self.cuit_del_cliente(n, clientes) in self.todos() for n in legado or {}):
                self.ruta_legado.replace(self.ruta_legado.with_name(self.ruta_legado.name + ".migrado"))
                logger.info("Maestros de Xubio pasados a %s.", self.ruta.name)


def desde_bot(razon_social: str, datos: dict) -> MaestroXubio:
    """Lo que trae el bot ({Compras, Ventas, Proveedores, Percepciones, actualizado}) -> maestro."""
    def nombres(lista):
        return [p["nombre"] if isinstance(p, dict) else p for p in lista or []]

    return MaestroXubio(
        razonSocialCliente=razon_social,
        proveedores={p.get("cuit", ""): p.get("nombre", "") for p in datos.get("Proveedores") or [] if isinstance(p, dict)},
        productos=nombres(datos.get("Compras")),
        percepciones=nombres(datos.get("Percepciones")),
        productosVentas=nombres(datos.get("Ventas")),
        actualizado=datos.get("actualizado"),
    )


def como_listas(maestro: MaestroXubio) -> dict:
    """El maestro con la forma que usan el Conversor y la revisión previa."""
    return {
        "Compras": [{"nombre": n, "codigo": ""} for n in maestro.productos],
        "Ventas": [{"nombre": n, "codigo": ""} for n in maestro.productosVentas],
        "Proveedores": [{"nombre": n, "cuit": c} for c, n in maestro.proveedores.items()],
        "Percepciones": [{"nombre": n} for n in maestro.percepciones],
        "actualizado": maestro.actualizado,
    }
