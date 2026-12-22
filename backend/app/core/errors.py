"""Errores tipados del dominio.

Regla del proyecto: los bots nunca fallan con `Exception` genérica. Cada fallo
tiene un `code` estable que la API puede devolver al frontend y que el
frontend puede traducir a una acción concreta.
"""

from __future__ import annotations

from typing import Any


class BotError(Exception):
    """Base de todos los errores de negocio."""

    code = "bot_error"

    def __init__(self, mensaje: str, *, detalle: Any = None):
        super().__init__(mensaje)
        self.mensaje = mensaje
        self.detalle = detalle

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "mensaje": self.mensaje, "detalle": self.detalle}


class ConfigInvalida(BotError):
    code = "config_invalida"


class CredencialInvalida(BotError):
    """No se pudo descifrar una credencial guardada.

    El mensaje nunca incluye el valor cifrado ni la clave maestra: solo indica
    qué credencial falló y qué revisar.
    """

    code = "credencial_invalida"


class ConsentimientoRevocado(BotError):
    """El permiso para usar la credencial ya no está vigente (JIT).

    Se verifica justo antes de inyectar la credencial: si la ejecución se
    canceló, el consentimiento venció o se usó el botón de pánico, se aborta.
    """

    code = "consentimiento_revocado"


class LoginError(BotError):
    code = "login_error"


class SesionVencida(BotError):
    """La sesión del portal se venció y hay que volver a entrar."""

    code = "sesion_vencida"


class EmpresaNoEncontrada(BotError):
    code = "empresa_no_encontrada"


class PerfilNoEncontrado(EmpresaNoEncontrada):
    """El CUIT de ingreso a ARCA no representa al del cliente en Mis Comprobantes."""

    code = "perfil_no_encontrado"


class SelectorEmpresaNoDisponible(BotError):
    """No se pudo abrir el desplegable de compañías de Xubio."""

    code = "selector_empresa_no_disponible"


class TimeoutDescarga(BotError):
    code = "timeout_descarga"


class ArchivoNoEncontrado(BotError):
    code = "archivo_no_encontrado"


class ArchivoEnUso(BotError):
    """Windows no deja reemplazar un archivo abierto (típico: el Excel abierto)."""

    code = "archivo_en_uso"


class ArchivoIlegible(BotError):
    """El archivo está, pero no tiene las columnas que el control necesita."""

    code = "archivo_ilegible"


class SinDatos(BotError):
    """No es un fallo: el período no tiene comprobantes."""

    code = "sin_datos"


class Cancelado(BotError):
    code = "cancelado"

