"""Clientes y la contraseña de la sección Clientes."""

from __future__ import annotations

import re

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from ...core import acceso_clientes, config
from ...core.storage import ClientesRepository, CredencialesXubioRepository
from ...services import precarga as precarga_srv
from ..deps import exigir_acceso_clientes, get_clientes, get_credenciales_xubio

router = APIRouter(tags=["web"])


# --- Clientes -----------------------------------------------------------------


class DatosArca(BaseModel):
    model_config = ConfigDict(extra="allow")

    cuit_login: str = ""
    clave: str = ""
    cuit_representado: str = ""


class DatosXubio(BaseModel):
    """La credencial de la API de Xubio («App Cliente»): entra a una sola empresa."""

    client_id: str = Field(default="", max_length=500)
    secret_id: str = Field(default="", max_length=500)


class ClienteEntrada(BaseModel):
    model_config = ConfigDict(extra="allow")

    nombre: str = ""
    arca: DatosArca = Field(default_factory=DatosArca)
    xubio: DatosXubio = Field(default_factory=DatosXubio)


class RenombrarCliente(BaseModel):
    nuevo: str = ""


def _solo_digitos(texto: str) -> str:
    return re.sub(r"\D", "", texto or "")


def _faltantes(datos: dict) -> list[str]:
    arca = datos.get("arca") or {}
    falta = []
    if not str(arca.get("cuit_login") or "").strip():
        falta.append("CUIT de ingreso a ARCA")
    if not arca.get("tiene_clave"):
        falta.append("Clave fiscal")
    if not str(arca.get("cuit_representado") or "").strip():
        falta.append("CUIT representado")
    xubio = datos.get("xubio") or {}
    if not datos.get("libro_propio") and not (xubio.get("client_id") and xubio.get("tiene_secreto")):
        falta.append("Credencial de la API de Xubio")
    return falta


def _publico(nombre: str, datos: dict) -> dict:
    """Lo que ve el front: nunca la clave fiscal ni el secreto de Xubio, solo si están."""
    arca = datos.get("arca") or {}
    xubio = datos.get("xubio") or {}
    salida = {
        "nombre": nombre,
        "arca": {
            "cuit_login": str(arca.get("cuit_login") or "").strip(),
            "cuit_representado": str(arca.get("cuit_representado") or "").strip(),
            "tiene_clave": bool(arca.get("tiene_clave")),
        },
        "xubio": {
            "client_id": str(xubio.get("client_id") or "").strip(),
            "tiene_secreto": bool(xubio.get("tiene_secreto")),
        },
        "faltantes": _faltantes(datos),
    }
    # Se conservan claves extra (AGIP, ARBA, categoría...) para la app de escritorio.
    for clave, valor in datos.items():
        if clave not in ("arca", "xubio", "nombre"):
            salida[clave] = valor
    return salida


def _combinar(previo: dict, body: ClienteEntrada) -> dict:
    arca_previo = previo.get("arca") or {}

    arca = {
        # `previo` es la vista pública: no trae `clave` ni `tiene_clave`.
        **{k: v for k, v in arca_previo.items() if k != "tiene_clave"},
        "cuit_login": _solo_digitos(body.arca.cuit_login)
        or str(arca_previo.get("cuit_login") or ""),
        "cuit_representado": _solo_digitos(body.arca.cuit_representado)
        or str(arca_previo.get("cuit_representado") or ""),
        # Una clave vacía al editar deja la que había (lo resuelve el repositorio).
        "clave": (body.arca.clave or "").strip(),
    }
    # Si hay una dirección vieja en config.json (app de escritorio, DRLiqui) queda como está.
    xubio_previo = {k: v for k, v in (previo.get("xubio") or {}).items() if k != "tiene_secreto"}
    xubio = {
        **xubio_previo,
        "client_id": body.xubio.client_id.strip() or str(xubio_previo.get("client_id") or ""),
        # Vacío deja el que había (lo resuelve el repositorio).
        "secret_id": body.xubio.secret_id.strip(),
    }
    datos = dict(previo)
    datos.pop("nombre", None)
    datos.pop("faltantes", None)
    datos["arca"] = arca
    datos["xubio"] = xubio
    datos.update(body.model_extra or {})
    return datos


def _validar_nombre(nombre: str) -> str:
    nombre = (nombre or "").strip()
    if not nombre:
        raise HTTPException(
            status_code=422, detail={"mensaje": "Poné el nombre del cliente."}
        )
    if re.search(r'[\\/*?:"<>|]', nombre):
        raise HTTPException(
            status_code=422,
            detail={
                "mensaje": 'El nombre no puede tener \\ / * ? : " < > | '
                "(se usa como nombre de carpeta)."
            },
        )
    return nombre


# --- Contraseña de la sección Clientes ---------------------------------------------


class EntrarClientes(BaseModel):
    clave: str = ""


@router.get("/clientes/acceso")
def estado_acceso_clientes(
    x_clientes_token: str | None = Header(default=None),
) -> dict:
    return {
        "configurada": config.LOGIN or acceso_clientes.configurada(),
        "desbloqueado": acceso_clientes.autorizado(x_clientes_token),
    }


@router.post("/clientes/acceso")
def entrar_clientes(body: EntrarClientes) -> dict:
    try:
        token, vence, creada = acceso_clientes.entrar(body.clave)
    except acceso_clientes.AccesoDenegado as exc:
        raise HTTPException(
            status_code=exc.estado, detail={"mensaje": exc.mensaje}
        ) from None
    return {"token": token, "expira": int(vence), "creada": creada}


@router.delete("/clientes/acceso", status_code=status.HTTP_204_NO_CONTENT)
def salir_clientes(x_clientes_token: str | None = Header(default=None)) -> None:
    acceso_clientes.salir(x_clientes_token)


@router.post("/clientes/precargar", dependencies=[Depends(exigir_acceso_clientes)])
def precargar_clientes(
    repo: ClientesRepository = Depends(get_clientes),
) -> dict:
    """Agrega los clientes del estudio que falten (ver services/precarga.py)."""
    resultado = precarga_srv.precargar(repo).a_dict()
    resultado["clientes"] = [
        _publico(nombre, datos) for nombre, datos in repo.listar_publico().items()
    ]
    return resultado


@router.get("/clientes")
def listar_clientes(
    repo: ClientesRepository = Depends(get_clientes),
) -> list[dict]:
    return [
        _publico(nombre, datos)
        for nombre, datos in repo.listar_publico().items()
    ]


@router.post(
    "/clientes",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(exigir_acceso_clientes)],
)
def crear_cliente(
    body: ClienteEntrada,
    repo: ClientesRepository = Depends(get_clientes),
) -> dict:
    nombre = _validar_nombre(body.nombre)
    if repo.obtener_publico(nombre) is not None:
        raise HTTPException(
            status_code=409, detail={"mensaje": f"Ya hay un cliente llamado «{nombre}»."}
        )
    datos = _combinar({}, body)
    repo.guardar(nombre, datos)
    return _publico(nombre, repo.obtener_publico(nombre) or {})


@router.get("/clientes/{nombre}")
def obtener_cliente(
    nombre: str, repo: ClientesRepository = Depends(get_clientes)
) -> dict:
    datos = repo.obtener_publico(nombre)
    if datos is None:
        raise HTTPException(
            status_code=404, detail={"mensaje": f"No existe el cliente «{nombre}»."}
        )
    return _publico(nombre, datos)


@router.put("/clientes/{nombre}", dependencies=[Depends(exigir_acceso_clientes)])
def editar_cliente(
    nombre: str,
    body: ClienteEntrada,
    repo: ClientesRepository = Depends(get_clientes),
) -> dict:
    previo = repo.obtener_publico(nombre)
    if previo is None:
        raise HTTPException(
            status_code=404, detail={"mensaje": f"No existe el cliente «{nombre}»."}
        )
    nuevo = _validar_nombre(body.nombre or nombre)
    datos = _combinar(previo, body)
    if nuevo != nombre:
        if repo.obtener_publico(nuevo) is not None:
            raise HTTPException(
                status_code=409,
                detail={"mensaje": f"Ya hay un cliente llamado «{nuevo}»."},
            )
        repo.renombrar(nombre, nuevo)
    repo.guardar(nuevo, datos)
    return _publico(nuevo, repo.obtener_publico(nuevo) or {})


@router.post(
    "/clientes/{nombre}/renombrar", dependencies=[Depends(exigir_acceso_clientes)]
)
def renombrar_cliente(
    nombre: str,
    body: RenombrarCliente,
    repo: ClientesRepository = Depends(get_clientes),
) -> dict:
    nuevo = _validar_nombre(body.nuevo)
    if nuevo != nombre and repo.obtener_publico(nuevo) is not None:
        raise HTTPException(
            status_code=409, detail={"mensaje": f"Ya hay un cliente llamado «{nuevo}»."}
        )
    try:
        repo.renombrar(nombre, nuevo)
    except Exception as exc:
        raise HTTPException(status_code=404, detail={"mensaje": str(exc)}) from exc
    return _publico(nuevo, repo.obtener_publico(nuevo) or {})


@router.post("/clientes/{nombre}/xubio/probar", dependencies=[Depends(exigir_acceso_clientes)])
def probar_xubio(
    nombre: str,
    repo: ClientesRepository = Depends(get_clientes),
    creds: CredencialesXubioRepository = Depends(get_credenciales_xubio),
) -> dict:
    """Entra a la API de Xubio con la credencial guardada y verifica que sea de su empresa."""
    from ...services.importacion_xubio import ErrorImportacion
    from ...services.productos_xubio import probar

    if repo.obtener_publico(nombre) is None:
        raise HTTPException(status_code=404, detail={"mensaje": f"No existe el cliente «{nombre}»."})
    try:
        return {"empresa": probar(nombre, repo, creds)}
    except ErrorImportacion as exc:
        raise HTTPException(status_code=exc.status, detail={"mensaje": exc.mensaje}) from exc


@router.delete(
    "/clientes/{nombre}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(exigir_acceso_clientes)],
)
def borrar_cliente(
    nombre: str, repo: ClientesRepository = Depends(get_clientes)
) -> None:
    if not repo.eliminar(nombre):
        raise HTTPException(
            status_code=404, detail={"mensaje": f"No existe el cliente «{nombre}»."}
        )
