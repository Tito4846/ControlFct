"""Punto de entrada del backend.

    uvicorn backend.app.main:app --reload --port 8000
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from starlette.concurrency import run_in_threadpool

from .api.router import api_router
from .core import acceso_clientes, base_datos, config, ingreso
from .core.errors import BotError
from .core.logging import configure_logging, get_logger
from .core.storage import ClientesRepository, CredencialesXubioRepository
from .services.credenciales import ServicioCredenciales
from .services.jobs import JobManager
from .version import VERSION


def _servir_front(app: FastAPI, carpeta: Path) -> None:
    """Sirve el build de Angular en el mismo dominio que la API (sin CORS).

    El front usa `apiUrl: '/api'` en producción, así que alcanza con montar el
    `dist` del frontend. Si no hay build, la API sigue funcionando sola.
    """
    raiz = carpeta.resolve()
    indice = raiz / "index.html"
    if not indice.is_file():
        get_logger().warning(
            "No hay build del frontend en %s: se sirve solo la API.", raiz
        )
        return

    @app.get("/{ruta:path}", include_in_schema=False)
    def front(ruta: str) -> FileResponse:
        if ruta == "api" or ruta.startswith("api/"):
            raise HTTPException(status_code=404)
        archivo = (raiz / ruta).resolve()
        if ruta and archivo.is_file() and archivo.is_relative_to(raiz):
            return FileResponse(archivo)
        return FileResponse(indice, headers={"Cache-Control": "no-cache"})


def _proteger(app: FastAPI) -> None:
    """Autenticación básica opcional (`MODULONUEVO_BASIC_AUTH=usuario:clave`).

    En modo local no hay autenticación. Para un despliegue público conviene
    definirla: el frontend y la API piden usuario y clave una sola vez.
    """

    # Con inicio de sesión no va: las dos cosas usan el encabezado Authorization.
    if not config.BASIC_AUTH or config.LOGIN:
        return

    @app.middleware("http")
    async def _auth(request: Request, call_next):
        # El health check de Render tiene que quedar abierto.
        if request.url.path == "/health":
            return await call_next(request)
        cabecera = request.headers.get("authorization", "")
        if cabecera.startswith("Basic "):
            try:
                credenciales = base64.b64decode(cabecera[6:], validate=True).decode(
                    "utf-8"
                )
            except Exception:
                credenciales = ""
            if secrets.compare_digest(credenciales, config.BASIC_AUTH):
                return await call_next(request)
        return Response(
            status_code=401,
            content="Autenticación requerida",
            headers={"WWW-Authenticate": 'Basic realm="Control de Facturas"'},
        )


_HOSTS_LOCALES = frozenset({"127.0.0.1", "localhost", "[::1]"})
_HOST = re.compile(r"^(\[[^\]]*\]|[^:]+)(?::\d+)?$")
_ORIGEN_LOCAL = re.compile(r"^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$", re.IGNORECASE)
_METODOS_SEGUROS = frozenset({"GET", "HEAD", "OPTIONS"})


def _host_de(cabecera: str) -> str:
    m = _HOST.match(cabecera.strip().lower())
    return m.group(1) if m else ""


def _solo_esta_pc(app: FastAPI) -> None:
    """Con el backend en la PC (`config.SOLO_LOCAL`), rechaza pedidos dirigidos a
    otro nombre de host (DNS rebinding) y los que cambian algo desde una página
    de otro origen (un formulario de internet que hace POST a 127.0.0.1)."""

    @app.middleware("http")
    async def _local(request: Request, call_next):
        if not config.SOLO_LOCAL:
            return await call_next(request)
        host = _host_de(request.headers.get("host", ""))
        if host not in _HOSTS_LOCALES and host not in config.HOSTS_EXTRA:
            return Response("Host no permitido", status_code=400, media_type="text/plain")
        origen = request.headers.get("origin")
        if (
            request.method not in _METODOS_SEGUROS
            and origen is not None
            and not _ORIGEN_LOCAL.match(origen)
            and origen not in config.cors_origins()
        ):
            return Response("Origen no permitido", status_code=403, media_type="text/plain")
        return await call_next(request)


def _rechazo(estado: int, codigo: str, mensaje: str) -> JSONResponse:
    return JSONResponse(status_code=estado, content={"detail": {"code": codigo, "mensaje": mensaje}})


def _version_web(app: FastAPI) -> None:
    """Con ``config.LOGIN`` / ``config.DATABASE_URL``: sesión obligatoria, permisos por
    perfil y copia en la base de lo que cambió. En la PC no hace nada."""
    scripts = _scripts_del_indice() if config.LOGIN else ""

    @app.middleware("http")
    async def _web(request: Request, call_next):
        ruta = request.url.path
        de_api = ruta == "/api" or ruta.startswith("/api/")
        if config.LOGIN and de_api and (request.method, ruta) not in ingreso.PUBLICAS and request.method != "OPTIONS":
            esquema, _, token = request.headers.get("authorization", "").partition(" ")
            usuario = None
            if esquema.lower() == "bearer":
                usuario = await run_in_threadpool(ingreso.usuario_del_token, token.strip())
            if usuario is None:
                return _rechazo(401, "sin_sesion", "Tu sesión terminó. Volvé a ingresar.")
            if not ingreso.permitido(usuario, request.method, ruta):
                return _rechazo(403, "sin_permiso", f"Tu perfil ({usuario.nivel_nombre}) no puede hacer esto.")
            request.state.usuario = usuario
        respuesta = await call_next(request)
        if de_api and request.method not in _METODOS_SEGUROS and base_datos.activa():
            try:
                await run_in_threadpool(base_datos.guardar_datos)
            except Exception:
                get_logger().exception("No se pudo copiar DATA_DIR a la base")
                return _rechazo(503, "sin_base", "El cambio no se pudo guardar en la base de datos. Probá de nuevo en un rato.")
        if config.LOGIN:
            _cabeceras_de_seguridad(respuesta, de_api, scripts)
        return respuesta


def _scripts_del_indice() -> str:
    """Los <script> escritos adentro del index.html, por su huella: el resto no corre."""
    try:
        html = (config.FRONT_DIST / "index.html").read_text(encoding="utf-8")
    except OSError:
        return ""
    return "".join(
        f" 'sha256-{base64.b64encode(hashlib.sha256(s.encode()).digest()).decode()}'"
        for s in re.findall(r"<script>(.*?)</script>", html, re.DOTALL)
    )


def _cabeceras_de_seguridad(respuesta: Response, de_api: bool, scripts: str) -> None:
    contenedora = config.PAGINA_CONTENEDORA
    respuesta.headers.update({
        "Content-Security-Policy": "; ".join((
            "default-src 'self'",
            f"script-src 'self'{scripts}",
            # Angular pone los estilos de cada pantalla en <style>.
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
            "font-src 'self' https://fonts.gstatic.com",
            "img-src 'self' data: blob:",
            "media-src 'self' blob:",
            "frame-src 'self' blob:",
            "object-src 'none'",
            "base-uri 'self'",
            "form-action 'self'",
            f"frame-ancestors {contenedora or chr(39) + 'none' + chr(39)}",
        )),
        "Strict-Transport-Security": "max-age=31536000",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Permissions-Policy": "geolocation=(), microphone=(), payment=()",
    })
    if not contenedora:
        respuesta.headers["X-Frame-Options"] = "DENY"
    if de_api:
        respuesta.headers["Cache-Control"] = "no-store"


def create_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        config.ensure_dirs()
        configure_logging(config.LOG_DIR)
        logger = get_logger()
        logger.info("Iniciando backend. data=%s output=%s", config.DATA_DIR, config.OUTPUT_DIR)
        if base_datos.activa():
            # Antes que nada: lo demás crea archivos si no los encuentra.
            base_datos.preparar()
            logger.info("Base de datos: %s archivos de datos repuestos.", base_datos.traer_datos())
        if config.LOGIN:
            ingreso.preparar()
        clave_clientes = os.getenv("MODULONUEVO_CLIENTES_CLAVE", "")
        if clave_clientes and len(clave_clientes) < acceso_clientes.MIN_LARGO:
            logger.warning(
                "MODULONUEVO_CLIENTES_CLAVE es muy corta (mínimo %s caracteres): "
                "se puede adivinar probando.",
                acceso_clientes.MIN_LARGO,
            )

        clientes = ClientesRepository(config.CONFIG_PATH, config.XUBIO_CRED_PATH)
        credenciales_xubio = CredencialesXubioRepository(config.XUBIO_CRED_PATH)
        servicio_credenciales = ServicioCredenciales(clientes, credenciales_xubio)
        migradas = servicio_credenciales.migrar()
        if migradas:
            logger.info(
                "Se cifraron %s credenciales que estaban en texto plano.", migradas
            )
        manager = JobManager(
            clientes,
            credenciales_xubio,
            base_salida=config.OUTPUT_DIR,
            servicio=servicio_credenciales,
        )

        app.state.clientes = clientes
        app.state.credenciales_xubio = credenciales_xubio
        app.state.jobs = manager
        manager.start()
        base_datos.guardar_datos()

        try:
            yield
        finally:
            logger.info("Deteniendo backend...")
            manager.stop()

    app = FastAPI(
        title="Control de Facturas - Backend",
        description="Migración a web del motor de bots y auditoría.",
        version=VERSION,
        lifespan=lifespan,
        docs_url=None,     # Desactiva /docs (Swagger)
        redoc_url=None,    # Desactiva /redoc
        openapi_url=None,  # Desactiva /openapi.json
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=config.cors_origins(),
        # Cualquier puerto de localhost en desarrollo (ng serve elige uno libre).
        allow_origin_regex=None if config.LOGIN else r"http://(localhost|127\.0\.0\.1)(:\d+)?",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(BotError)
    async def _bot_error(_: Request, exc: BotError) -> JSONResponse:
        return JSONResponse(status_code=400, content=exc.to_dict())

    @app.exception_handler(Exception)
    async def _error_no_previsto(request: Request, exc: Exception) -> Response:
        # En la app instalada uvicorn escribe a nul (--noconsole): sin esto, un 500
        # no deja rastro. Se anota con el traceback en backend.log.
        get_logger().exception("Error no previsto en %s %s", request.method, request.url.path)
        return Response("Internal Server Error", status_code=500, media_type="text/plain")

    @app.exception_handler(ingreso.IngresoRechazado)
    async def _ingreso_rechazado(_: Request, exc: ingreso.IngresoRechazado) -> JSONResponse:
        return _rechazo(exc.estado, "ingreso", exc.mensaje)

    _version_web(app)
    _proteger(app)
    _solo_esta_pc(app)
    app.include_router(api_router)
    _servir_front(app, config.FRONT_DIST)
    return app


app = create_app()