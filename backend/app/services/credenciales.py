"""Servicio interno de descifrado de credenciales.

Este es el **único** punto del backend que descifra ``arca.clave`` y
``xubio.secret_id``. Los datos viven cifrados en disco (ver ``core.storage``) y solo
se abren en memoria cuando un bot autorizado los necesita.

Reglas de diseño:

- ``backend/app/api`` no importa este módulo: la API solo ve las vistas
  públicas de ``core.storage`` (``tiene_clave`` / ``tiene_secreto``).
- Los secretos descifrados son :class:`core.secreto.Secreto` (bytes bloqueados
  en RAM y borrables), nunca ``str`` sueltos; su ``repr`` es ``***``.
- **Just-In-Time**: los bots no reciben la contraseña al arrancar, reciben una
  *fuente* (:class:`FuenteCredencial`). Cada vez que van a escribirla en el
  formulario la piden: en ese instante se verifica el consentimiento
  (:class:`Consentimiento`), se descifra, se audita y se entrega. El bot la
  borra de la memoria apenas la inyectó.
- Cada descifrado queda en el registro de auditoría (``core.auditoria``) sin
  el dato sensible.
"""

from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from ..core import auditoria, config
from ..core.crypto import descifrar_secreto
from ..core.errors import ConfigInvalida, ConsentimientoRevocado
from ..core.secreto import Secreto
from ..core.storage import ClientesRepository, CredencialesXubioRepository

# --- Consentimiento (JIT) ---------------------------------------------------------

_revocacion_lock = threading.Lock()
_revocado_en = 0.0


def revocar_consentimientos() -> None:
    """Invalida todos los consentimientos otorgados hasta ahora (botón de pánico)."""
    global _revocado_en
    with _revocacion_lock:
        # time.time() puede repetirse en Windows: se fuerza a avanzar.
        _revocado_en = max(time.time(), _revocado_en + 1e-6)


@dataclass
class Consentimiento:
    """El permiso que da el usuario al iniciar una ejecución.

    Vence a los ``MODULONUEVO_CONSENTIMIENTO_MIN`` minutos (por defecto 240),
    se pierde si la ejecución se cancela y se revoca con el botón de pánico.
    """

    usuario: str
    ejecucion: str = ""
    cancelado: Callable[[], bool] = lambda: False
    otorgado: float = field(default_factory=time.time)
    vigencia_s: float = field(
        default_factory=lambda: config.CONSENTIMIENTO_MIN * 60
    )

    def verificar(self) -> None:
        if self.cancelado():
            raise ConsentimientoRevocado(
                "La ejecución se canceló: no se usa la credencial."
            )
        if time.time() > self.otorgado + self.vigencia_s:
            raise ConsentimientoRevocado(
                "El permiso para usar las credenciales venció. Iniciá el control de nuevo."
            )
        with _revocacion_lock:
            revocado = self.otorgado <= _revocado_en
        if revocado:
            raise ConsentimientoRevocado(
                "Las credenciales se borraron o el permiso fue revocado: se aborta."
            )


# --- Credenciales -----------------------------------------------------------------


@dataclass(frozen=True)
class CredencialesArca:
    """Credenciales de ARCA listas para usarse (solo en memoria)."""

    cuit_login: str = ""
    clave: Secreto | str = field(default="", repr=False)
    cuit_representado: str = ""


@dataclass(frozen=True)
class CredencialXubio:
    """La credencial de la API de Xubio de un cliente, sin el secreto."""

    client_id: str = ""
    cuit: str = ""


class FuenteCredencial:
    """Entrega la credencial *en el momento* de inyectarla (JIT).

    Cada llamada verifica el consentimiento, descifra (o copia la que vino en
    el pedido), audita y devuelve un :class:`Secreto` nuevo que el bot debe
    borrar después del ``fill``. ``cerrar()`` borra lo que quede en memoria.
    """

    def __init__(self, obtener: Callable[[], Secreto], al_cerrar: Callable[[], None] | None = None):
        self._obtener = obtener
        self._al_cerrar = al_cerrar

    def __call__(self) -> Secreto:
        return self._obtener()

    def cerrar(self) -> None:
        if self._al_cerrar is not None:
            self._al_cerrar()

    def __repr__(self) -> str:
        return "FuenteCredencial(***)"


class ProveedorCredenciales(Protocol):
    """Lo que necesita el pipeline de bots para pedir credenciales."""

    def arca(self, cliente: str) -> CredencialesArca: ...

    def sesion_xubio(self, cliente: str, log: Callable[[str], None]): ...


def _olvidar_permisos() -> None:
    from ..xubio_api.tokens import compartidos

    compartidos.olvidar()


class ServicioCredenciales:
    """Descifra credenciales y las entrega al componente que las pide."""

    def __init__(
        self,
        clientes: ClientesRepository,
        xubio: CredencialesXubioRepository,
    ):
        self._clientes = clientes
        self._xubio = xubio

    # -- datos sin secretos ------------------------------------------------------
    def datos_arca(self, cliente: str) -> CredencialesArca:
        """CUIT de ingreso y representado, **sin** descifrar la clave."""
        datos = self._clientes.obtener_cifrado(cliente)
        if datos is None:
            raise ConfigInvalida(f"El cliente '{cliente}' no existe en la configuración.")
        arca = datos.get("arca") or {}
        return CredencialesArca(
            cuit_login=str(arca.get("cuit_login") or "").strip(),
            cuit_representado=str(arca.get("cuit_representado") or "").strip(),
        )

    # -- descifrado ------------------------------------------------------------------
    @staticmethod
    def _auditar(
        objetivo: str,
        consentimiento: Consentimiento | None,
        cliente: str = "",
        resultado: str = "ok",
    ) -> None:
        auditoria.registrar(
            "consumo_credencial",
            usuario=consentimiento.usuario if consentimiento else "sistema",
            ejecucion=consentimiento.ejecucion if consentimiento else "",
            objetivo=objetivo,
            cliente=cliente,
            resultado=resultado,
        )

    def arca(
        self, cliente: str, *, consentimiento: Consentimiento | None = None
    ) -> CredencialesArca:
        if consentimiento is not None:
            try:
                consentimiento.verificar()
            except ConsentimientoRevocado:
                self._auditar("arca", consentimiento, cliente, "rechazado")
                raise
        datos = self._clientes.obtener_cifrado(cliente)
        if datos is None:
            raise ConfigInvalida(f"El cliente '{cliente}' no existe en la configuración.")
        arca = datos.get("arca") or {}
        clave = descifrar_secreto(
            arca.get("clave"),
            credencial=f"clave fiscal de ARCA de '{cliente}'",
        )
        self._auditar("arca", consentimiento, cliente)
        return CredencialesArca(
            cuit_login=str(arca.get("cuit_login") or "").strip(),
            clave=clave,
            cuit_representado=str(arca.get("cuit_representado") or "").strip(),
        )

    def datos_xubio(self, cliente: str) -> CredencialXubio:
        """Client ID y CUIT de la empresa, **sin** descifrar el secreto.

        Lanza ``ConfigInvalida`` si al cliente le falta la credencial de la API."""
        datos = self._clientes.obtener_cifrado(cliente)
        if datos is None:
            raise ConfigInvalida(f"El cliente '{cliente}' no existe en la configuración.")
        xubio = datos.get("xubio") or {}
        client_id = str(xubio.get("client_id") or "").strip()
        if not client_id or not xubio.get("secret_id"):
            raise ConfigInvalida(
                f"A «{cliente}» le falta la credencial de la API de Xubio: cargá su Client ID y su Secret ID en Clientes."
            )
        return CredencialXubio(
            client_id=client_id,
            cuit=str((datos.get("arca") or {}).get("cuit_representado") or "").strip(),
        )

    def secreto_xubio(self, cliente: str, *, consentimiento: Consentimiento | None = None) -> Secreto:
        """El Secret ID de la API de Xubio del cliente, recién descifrado."""
        if consentimiento is not None:
            try:
                consentimiento.verificar()
            except ConsentimientoRevocado:
                self._auditar("xubio", consentimiento, cliente, "rechazado")
                raise
        xubio = (self._clientes.obtener_cifrado(cliente) or {}).get("xubio") or {}
        secreto = descifrar_secreto(
            xubio.get("secret_id"), credencial=f"Secret ID de Xubio de '{cliente}'"
        )
        self._auditar("xubio", consentimiento, cliente)
        return secreto

    def sesion_xubio(self, cliente: str, log: Callable[[str], None], *, consentimiento: Consentimiento | None = None):
        """La empresa del cliente en Xubio, por la API. El secreto se descifra cada vez
        que hace falta pedir un permiso, y se borra enseguida."""
        from ..xubio_api import SesionXubio
        from ..xubio_api.tokens import compartidos

        datos = self.datos_xubio(cliente)
        # La huella cambia si se vuelve a guardar la credencial: nunca se usa el permiso de la anterior.
        cifrado = ((self._clientes.obtener_cifrado(cliente) or {}).get("xubio") or {}).get("secret_id") or ""
        cuenta = hashlib.sha256(f"{datos.client_id}|{cifrado}".encode()).hexdigest()
        return SesionXubio(
            cliente, datos.cuit, datos.client_id,
            lambda: Secreto.de(self.secreto_xubio(cliente, consentimiento=consentimiento)), log=log,
            tokens=compartidos, cuenta=cuenta,
        )

    def bot_xubio(self, log: Callable[[str], None]):
        """El bot que importa lo que la API no acepta. No abre el navegador hasta usarlo
        con ``with``. Lanza ``ConfigInvalida`` si falta el usuario de Xubio."""
        guardadas = self._xubio.obtener_cifrado()
        if not guardadas["user"] or not guardadas["pass"]:
            raise ConfigInvalida("falta el usuario y la contraseña de Xubio para el bot: cargalos en Clientes")

        def clave() -> Secreto:
            self._auditar("xubio_bot", None)
            return Secreto.de(descifrar_secreto(self._xubio.obtener_cifrado()["pass"], credencial="contraseña de Xubio"))

        from ..bots.xubio import SesionXubio as BotXubio

        return BotXubio(guardadas["user"], FuenteCredencial(clave), log=log)

    # -- fuentes JIT -------------------------------------------------------------
    def fuente_arca(self, cliente: str, consentimiento: Consentimiento) -> FuenteCredencial:
        return FuenteCredencial(
            lambda: Secreto.de(self.arca(cliente, consentimiento=consentimiento).clave)
        )

    # -- botón de pánico ------------------------------------------------------------
    def borrar_todo(self, usuario: str) -> dict[str, int]:
        """Borrado físico e inmediato de todas las credenciales y sus DEK."""
        revocar_consentimientos()
        arca = self._clientes.borrar_claves()
        xubio = self._clientes.borrar_claves(seccion="xubio") + int(self._xubio.borrar())
        _olvidar_permisos()
        auditoria.registrar(
            "borrado_credenciales",
            usuario=usuario,
            objetivo="todas",
            resultado=f"arca={arca} xubio={xubio}",
        )
        return {"arca": arca, "xubio": xubio}

    def borrar_arca(self, cliente: str, usuario: str) -> int:
        revocar_consentimientos()
        borradas = self._clientes.borrar_claves(cliente)
        auditoria.registrar(
            "borrado_credenciales",
            usuario=usuario,
            objetivo="arca",
            cliente=cliente,
            resultado=f"arca={borradas}",
        )
        return borradas

    def borrar_xubio(self, usuario: str) -> int:
        revocar_consentimientos()
        borradas = self._clientes.borrar_claves(seccion="xubio") + int(self._xubio.borrar())
        _olvidar_permisos()
        auditoria.registrar(
            "borrado_credenciales",
            usuario=usuario,
            objetivo="xubio",
            resultado=f"xubio={borradas}",
        )
        return borradas

    # -- mantenimiento ----------------------------------------------------------------
    def migrar(self) -> int:
        """Pasa a ``enc:v2`` lo que esté en texto plano o en ``enc:v1``."""
        return self._clientes.cifrar_pendientes() + self._xubio.cifrar_pendientes()

    def reenvolver(self, funcion: Callable[[str], str]) -> int:
        """Aplica ``funcion`` (re-envolver DEK) a todas las credenciales."""
        return self._clientes.transformar_secretos(funcion) + self._xubio.transformar_secretos(
            funcion
        )
