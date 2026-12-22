"""Quién usa el módulo y qué puede hacer (las perspectivas).

- En la versión web (``config.LOGIN``) la identidad sale de la sesión que validó el
  servidor (ver :mod:`core.ingreso`). Los encabezados ``X-Usuario-*`` no cuentan.
- En la PC, sin login, sale de esos encabezados (o es un administrador por defecto):
  la app corre en la máquina de quien la usa y no hay de quién protegerla.
"""

from __future__ import annotations

from urllib.parse import unquote

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

from . import config


class Usuario(BaseModel):
    id: str
    nombre: str
    roles: list[str] = Field(default_factory=list)
    nivel: str = ""
    nivel_nombre: str = ""
    estudio_nombre: str = ""
    conectado: bool = False

    def tiene(self, rol: str) -> bool:
        return rol in self.roles


# perfil -> (nombre, qué puede). «opera»: correr controles, subir a Xubio, editar
# clientes. «mira»: ver y descargar. «administra»: además, los usuarios.
PERFILES: dict[str, tuple[str, list[str]]] = {
    "administrador": ("Administrador", ["administra", "opera", "mira"]),
    "operador": ("Operador", ["opera", "mira"]),
    "supervisor": ("Supervisor", ["mira"]),
}

# Los niveles de ContadorWeb, para el modo local.
NIVELES = {"200": "Administrador General", "100": "Administrador", "10": "Usuario"}


def _roles_para_nivel(nivel: str) -> list[str]:
    return ["opera", "mira"] if nivel in ("200", "100") else ["mira"]


def usuario_de(id_: str, nombre: str, perfil: str) -> Usuario:
    nombre_perfil, roles = PERFILES[perfil]
    return Usuario(id=id_, nombre=nombre, roles=list(roles), nivel=perfil, nivel_nombre=nombre_perfil, conectado=True)


def usuario_actual(request: Request) -> Usuario:
    """La identidad del pedido."""
    if config.LOGIN:
        usuario = getattr(request.state, "usuario", None)
        if usuario is None:  # no debería pasar: lo corta antes el middleware
            raise HTTPException(status_code=401, detail={"code": "sin_sesion", "mensaje": "Ingresá para seguir."})
        return usuario
    id_ = request.headers.get("X-Usuario-Id") or "local"
    nombre = unquote(request.headers.get("X-Usuario-Nombre") or "") or "Usuario local"
    nivel = request.headers.get("X-Usuario-Nivel") or "100"
    if nivel not in NIVELES:
        nivel = "10" if nivel.isdigit() else "100"
    return Usuario(
        id=id_,
        nombre=nombre,
        roles=_roles_para_nivel(nivel),
        nivel=nivel,
        nivel_nombre=NIVELES.get(nivel, ""),
        conectado=False,
    )


def usuario_por_defecto() -> Usuario:
    return Usuario(
        id="local",
        nombre="Usuario local",
        roles=_roles_para_nivel("100"),
        nivel="100",
        nivel_nombre=NIVELES["100"],
        conectado=False,
    )
