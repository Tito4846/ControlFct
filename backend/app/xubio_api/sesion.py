"""La empresa de un cliente en Xubio, por la API: bajar el Libro IVA, traer sus listas y
cargar comprobantes."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from ..auditor.csv_arca import _norm
from ..core.errors import EmpresaNoEncontrada
from ..core.models import BotResult
from ..core.secreto import Secreto
from . import libro_iva
from .carga import Cargador, Resultado
from .cliente import ClienteXubio
from .lectura import Comprobante
from .tokens import Tokens

Log = Callable[[str], None]


def _digitos(v) -> str:
    return re.sub(r"\D", "", str(v or ""))


class SesionXubio:
    def __init__(
        self, cliente: str, cuit: str, client_id: str, secreto: str | Secreto | Callable[[], Secreto], log: Log = print,
        tokens: Tokens | None = None, cuenta: str = "",
    ):
        self.cliente = cliente
        self.cuit = _digitos(cuit)
        self.log = log
        self.api = ClienteXubio(client_id, secreto, log, tokens, cuenta)
        # Los proveedores o clientes que dio de alta la última carga.
        self.creados: list[dict] = []
        self._verificada = False
        self._listas: dict[str, list[dict]] = {}

    def verificar_empresa(self) -> str:
        """Que la credencial sea de la empresa de este cliente. Sin esto, una credencial
        pegada en el cliente equivocado bajaría o cargaría datos en otra empresa."""
        empresa = self.api.obtener("/miempresa")
        empresa = empresa if isinstance(empresa, dict) else {}
        nombre, cuit = str(empresa.get("nombreEmpresa") or "").strip(), _digitos(empresa.get("cuit"))
        coincide = cuit == self.cuit if cuit and self.cuit else bool(nombre) and _norm(nombre) == _norm(self.cliente)
        if not coincide:
            raise EmpresaNoEncontrada(
                f"La credencial de la API de Xubio cargada en «{self.cliente}» es de otra empresa"
                f"{f' («{nombre}»)' if nombre else ''}: corregila en Clientes."
            )
        self._verificada = True
        return nombre or self.cliente

    def asegurar(self) -> None:
        if not self._verificada:
            self.log(f"      Empresa en Xubio: {self.verificar_empresa()}")

    def _lista(self, camino: str, paginada: bool = True) -> list[dict]:
        if camino not in self._listas:
            self._listas[camino] = list(self.api.paginas(camino)) if paginada else self.api.lista(camino)
        return self._listas[camino]

    def _personas(self, operacion: str) -> list[dict]:
        return self._lista("/v2/ProveedorBean" if operacion == "Compras" else "/v2/clienteBean")

    # -- Libro IVA ---------------------------------------------------------------
    def comprobantes(self, operacion: str, desde: str, hasta: str) -> list[dict]:
        """Los del período (dd/mm/aaaa). Compras, por fecha fiscal: es la del Libro IVA."""
        d, h = (datetime.strptime(x, "%d/%m/%Y").strftime("%Y-%m-%d") for x in (desde, hasta))
        compras = operacion == "Compras"
        filtro = {"fechaFiscalDesde": d, "fechaFiscalHasta": h} if compras else {"fechaDesde": d, "fechaHasta": h}
        camino = "comprobanteCompraBean" if compras else "comprobanteVentaBean"
        # Por id: si alguien carga uno mientras se recorren las páginas, puede venir dos veces.
        unicos: dict[object, dict] = {}
        for n, c in enumerate(self.api.paginas(f"/v2/{camino}", **filtro)):
            i = c.get("transaccionid")
            if i and not c.get("transaccionProductoItems") and libro_iva.num(c.get("importetotal")):
                detalle = self.api.obtener(f"/{camino}/{int(i)}")
                c = detalle if isinstance(detalle, dict) and detalle else c
            unicos[i or f"sin-id-{n}"] = c
        return list(unicos.values())

    def descargar(self, cliente: str, desde: str, hasta: str, ventas: bool, compras: bool, carpeta: str) -> BotResult:
        """El Libro IVA de cada operación, en Excel, en `carpeta`. Si uno falla, sigue con el otro."""
        self.asegurar()
        resultado = BotResult()
        seguro = "".join(c for c in cliente if c.isalnum() or c in "._- ").strip()
        elegidas = [op for op, si in (("Ventas", ventas), ("Compras", compras)) if si]
        for op in elegidas:
            self.log(f"      Pidiendo a Xubio los comprobantes de {op}...")
            try:
                encontrados = self.comprobantes(op, desde, hasta)
                if not encontrados:
                    self.log(f"      [INFO]: Sin registros de {op} en el período.")
                    continue
                fichas = {self._id(p, op): p for p in self._personas(op)}
                percepciones = {int(p["percepcionId"]): p for p in self._lista("/percepcionBean", False) if p.get("percepcionId") is not None}
                filas = libro_iva.filas(encontrados, op, fichas, percepciones, self.log)
                ruta = Path(carpeta) / f"IVA {op.upper()} - {seguro} - {desde.replace('/', '-')} al {hasta.replace('/', '-')}.xlsx"
                libro_iva.escribir(ruta, op, desde, hasta, filas)
                resultado.archivos.append(str(ruta))
                self.log(f"      [OK]: Libro IVA {op}: {len(filas)} comprobante(s).")
            except Exception as exc:
                if len(elegidas) == 1:
                    raise
                self.log(f"      [ERROR]: Libro IVA {op}: {exc}")
                resultado.errores.append({
                    "code": getattr(exc, "code", "bot_error"), "mensaje": str(exc), "paso": "xubio",
                    "detalle": {"tipo": op, "cliente": cliente},
                })
        if len(elegidas) > 1 and len(resultado.errores) == len(elegidas):
            # Fallaron todas: que el paso figure como fallado y se reintente.
            from .cliente import ErrorXubio

            raise ErrorXubio(resultado.errores[0]["mensaje"], detalle={"cliente": cliente})
        resultado.sin_datos = not resultado.archivos and not resultado.errores
        return resultado

    @staticmethod
    def _id(p: dict, operacion: str) -> int:
        return int(p.get("proveedorid" if operacion == "Compras" else "cliente_id") or 0)

    # -- listas para el Conversor --------------------------------------------------
    def listas(self) -> dict:
        """{Compras, Ventas, Proveedores, Percepciones}, como las guarda el maestro."""
        self.asegurar()

        def productos(camino: str) -> list[dict]:
            return [
                {"nombre": str(p["nombre"]).strip(), "codigo": str(p.get("usrcode") or p.get("codigo") or "")}
                for p in self._lista(camino) if p.get("nombre") and p.get("activo") not in (0, False)
            ]

        datos = {"Compras": productos("/v2/ProductoCompraBean"), "Ventas": productos("/v2/ProductoVentaBean")}
        # Para la revisión previa: si fallan quedan vacías (no frenan los productos).
        for clave, traer in (
            ("Proveedores", lambda: [{"nombre": p.get("nombre") or "", "cuit": p.get("cuit") or ""} for p in self._personas("Compras") if p.get("activo") is not False]),
            ("Percepciones", lambda: [{"nombre": p["nombre"]} for p in self._lista("/percepcionBean", False) if p.get("nombre")]),
        ):
            try:
                datos[clave] = traer()
            except Exception as exc:
                self.log(f"No se pudo traer {clave.lower()} de Xubio: {exc}")
                datos[clave] = []
        return datos

    # -- subir -----------------------------------------------------------------------
    def cargar(self, operacion: str, comprobantes: list[Comprobante]) -> tuple[list[Resultado], list[str]]:
        self.asegurar()
        cargador = self._cargador(operacion)
        self.creados = cargador.creados
        return cargador.cargar(comprobantes), list(dict.fromkeys(cargador.avisos))

    def _cargador(self, operacion: str) -> Cargador:
        return Cargador(self.api, operacion, self._personas(operacion), self._lista("/percepcionBean", False), self.log, self.cuit, self.cliente)

    def ya_estan(self, operacion: str, comprobantes: list[Comprobante]) -> list[bool]:
        """Cuáles están en Xubio ahora (el bot puede haber creado también proveedores)."""
        self.asegurar()
        self._listas.pop("/v2/ProveedorBean" if operacion == "Compras" else "/v2/clienteBean", None)
        return self._cargador(operacion).ya_estan(comprobantes)
