"""Inicio de sesión de la versión web (``MODULONUEVO_LOGIN=1``, ya puesto en el Dockerfile).

En la PC (app de escritorio) está apagado: no se pide nada y se puede todo.

Dos formas de entrar, que terminan en la misma sesión (un token que el frontend manda
en ``Authorization: Bearer``; en la base queda solo su hash):

- **Usuario y contraseña** de esta página. El primer administrador sale de
  ``MODULONUEVO_ADMIN_USUARIO`` y ``MODULONUEVO_ADMIN_CLAVE``; los demás los crea él.
- **Pase de ContadorWeb** (``?pase=…``): un JWT HS256 firmado con
  ``CONTROL_FCT_MODULO_SECRETO``, que dura 5 minutos como mucho y sirve una sola vez.
  Sin ese secreto, esta puerta está cerrada.

Los perfiles (perspectivas) se controlan acá, en el servidor, en :func:`permitido`:
que el frontend esconda un botón es comodidad, no seguridad.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time

from . import base_datos, config
from .errors import ConfigInvalida
from .usuarios import PERFILES, Usuario, usuario_de

DURACION_S = 12 * 3600
DURACION_PASE_S = 5 * 60
MIN_CLAVE = 10
MAX_FALLOS = 5
ESPERA_FALLOS_S = 60
# Cuánto se confía en una sesión ya mirada antes de volver a preguntarle a la base.
CACHE_S = 30
AUDIENCIA = "control-facturas"


class IngresoRechazado(Exception):
    def __init__(self, mensaje: str, estado: int = 401) -> None:
        super().__init__(mensaje)
        self.mensaje = mensaje
        self.estado = estado


_lock = threading.Lock()
_fallos: dict[str, tuple[int, float]] = {}
_cache: dict[str, tuple[float, int, Usuario]] = {}


def secreto_contadorweb() -> str:
    return os.getenv("CONTROL_FCT_MODULO_SECRETO", "").strip()


def preparar() -> None:
    """Al arrancar con login: revisa la configuración y crea el primer administrador.
    Si falta algo, el servidor no arranca: nunca queda publicado sin protección."""
    if not base_datos.activa():
        raise ConfigInvalida("Con MODULONUEVO_LOGIN=1 hace falta DATABASE_URL: ahí se guardan los usuarios y las sesiones.")
    secreto = secreto_contadorweb()
    if secreto and len(secreto) < 32:
        raise ConfigInvalida("CONTROL_FCT_MODULO_SECRETO tiene que tener 32 caracteres o más.")
    usuario = os.getenv("MODULONUEVO_ADMIN_USUARIO", "").strip().casefold()
    clave = os.getenv("MODULONUEVO_ADMIN_CLAVE", "")
    if usuario and clave:
        _validar(usuario, clave)
        with base_datos.conexion() as c:
            fila = c.ejecutar("SELECT clave FROM usuarios WHERE usuario = ?", usuario).fetchone()
        # Manda lo del panel del servidor: cambiarla ahí es la forma de recuperar el acceso.
        if not fila or not _coincide(clave, fila[0]):
            guardar_usuario(usuario, "Administrador", "administrador", clave)
    with base_datos.conexion() as c:
        hay = c.ejecutar("SELECT COUNT(*) FROM usuarios WHERE activo = 1").fetchone()[0]
    if not hay and not secreto:
        raise ConfigInvalida(
            "Nadie podría entrar: definí MODULONUEVO_ADMIN_USUARIO y MODULONUEVO_ADMIN_CLAVE "
            "(o CONTROL_FCT_MODULO_SECRETO para entrar desde ContadorWeb)."
        )


# --- Contraseñas ----------------------------------------------------------------


def _scrypt(clave: str, sal: bytes) -> bytes:
    return hashlib.scrypt(clave.encode(), salt=sal, n=2**15, r=8, p=1, maxmem=2**26, dklen=32)


def _hash(clave: str) -> str:
    sal = secrets.token_bytes(16)
    return f"{sal.hex()}${_scrypt(clave, sal).hex()}"


def _coincide(clave: str, guardado: str) -> bool:
    sal, _, esperado = guardado.partition("$")
    return hmac.compare_digest(_scrypt(clave, bytes.fromhex(sal)).hex(), esperado)


# Para que un usuario que no existe tarde lo mismo que uno que sí.
_DE_MENTIRA = "00" * 16 + "$" + "00" * 32


# --- Usuarios -------------------------------------------------------------------


def _validar(usuario: str, clave: str | None) -> None:
    if not re.fullmatch(r"[a-z0-9._@+\-]{3,80}", usuario):
        raise IngresoRechazado("El usuario lleva entre 3 y 80 letras, números o . _ - @ (sin espacios).", 422)
    if clave is not None and not MIN_CLAVE <= len(clave) <= 200:
        raise IngresoRechazado(f"La contraseña tiene que tener al menos {MIN_CLAVE} caracteres.", 422)


def listar_usuarios() -> list[dict]:
    with base_datos.conexion() as c:
        filas = c.ejecutar("SELECT usuario, nombre, perfil, activo FROM usuarios ORDER BY usuario").fetchall()
    return [{"usuario": u, "nombre": n, "perfil": p, "activo": bool(a)} for u, n, p, a in filas]


def guardar_usuario(usuario: str, nombre: str, perfil: str, clave: str | None = None, activo: bool = True) -> None:
    """Crea o cambia un usuario. Sin ``clave`` queda la que tenía. Cierra sus sesiones."""
    usuario = usuario.strip().casefold()
    _validar(usuario, clave)
    if perfil not in PERFILES:
        raise IngresoRechazado("Ese perfil no existe.", 422)
    with _lock, base_datos.conexion() as c:
        existe = c.ejecutar("SELECT clave FROM usuarios WHERE usuario = ?", usuario).fetchone()
        if not existe and not clave:
            raise IngresoRechazado("Poné una contraseña para el usuario nuevo.", 422)
        c.ejecutar(
            "INSERT INTO usuarios (usuario, nombre, clave, perfil, activo) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (usuario) DO UPDATE SET nombre = excluded.nombre, clave = excluded.clave, "
            "perfil = excluded.perfil, activo = excluded.activo",
            usuario, nombre.strip() or usuario, _hash(clave) if clave else existe[0], perfil, int(activo),
        )
        quedan = c.ejecutar("SELECT COUNT(*) FROM usuarios WHERE perfil = 'administrador' AND activo = 1").fetchone()[0]
        if not quedan:
            raise IngresoRechazado("Tiene que quedar al menos un administrador activo.", 409)
        c.ejecutar("DELETE FROM sesiones WHERE usuario = ? AND origen = 'propio'", usuario)
        _cache.clear()


# --- Entrar y salir -------------------------------------------------------------


def _abrir_sesion(usuario: str, nombre: str, perfil: str, origen: str) -> dict:
    token = secrets.token_urlsafe(32)
    ahora = int(time.time())
    expira = ahora + DURACION_S
    with base_datos.conexion() as c:
        c.ejecutar("DELETE FROM sesiones WHERE expira < ?", ahora)
        c.ejecutar(
            "INSERT INTO sesiones (token, usuario, nombre, perfil, origen, expira) VALUES (?, ?, ?, ?, ?, ?)",
            _hash_token(token), usuario, nombre, perfil, origen, expira,
        )
    return {"token": token, "expira": expira, "usuario": usuario_de(usuario, nombre, perfil).model_dump()}


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def entrar(usuario: str, clave: str) -> dict:
    """Usuario y contraseña. Tras 5 errores seguidos, ese usuario espera un minuto
    entre intento e intento (las sesiones ya abiertas siguen)."""
    usuario = usuario.strip().casefold()[:80]
    ahora = time.time()
    with _lock:
        cantidad, hasta = _fallos.get(usuario, (0, 0.0))
        if hasta > ahora:
            raise IngresoRechazado(f"Demasiados intentos. Esperá {int(hasta - ahora) + 1} segundos y probá de nuevo.", 429)
        # Se cuenta antes de probar: muchos pedidos a la vez no se saltean el límite.
        if len(_fallos) > 10_000:
            _fallos.clear()
        cantidad += 1
        _fallos[usuario] = (cantidad, ahora + ESPERA_FALLOS_S if cantidad >= MAX_FALLOS else 0.0)
    with base_datos.conexion() as c:
        fila = c.ejecutar("SELECT nombre, clave, perfil, activo FROM usuarios WHERE usuario = ?", usuario).fetchone()
    bien = _coincide(clave[:200], fila[1] if fila else _DE_MENTIRA)
    if not bien or not fila or not fila[3]:
        raise IngresoRechazado("El usuario o la contraseña no son correctos.")
    with _lock:
        _fallos.pop(usuario, None)
    return _abrir_sesion(usuario, fila[0], fila[2], "propio")


def _de_base64(texto: str) -> bytes:
    return base64.b64decode(texto + "=" * (-len(texto) % 4), altchars=b"-_", validate=True)


def entrar_con_pase(pase: str) -> dict:
    """Canjea el pase de ContadorWeb (formato en ``docs/PUBLICAR.md``)."""
    secreto = secreto_contadorweb()
    if not secreto:
        raise IngresoRechazado("Esta página todavía no está conectada con ContadorWeb.", 403)
    invalido = IngresoRechazado("El pase de ContadorWeb no es válido. Volvé a abrir Control de facturas desde el menú.")
    try:
        cabecera, cuerpo, firma = pase.strip().split(".")
        esperada = hmac.new(secreto.encode(), f"{cabecera}.{cuerpo}".encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(esperada, _de_base64(firma)):
            raise invalido
        if json.loads(_de_base64(cabecera)).get("alg") != "HS256":
            raise invalido
        datos = json.loads(_de_base64(cuerpo))
        ident, expira = str(datos["jti"]), int(datos["exp"])
        usuario, nivel = str(datos["sub"]), str(datos["nivel"])
        audiencia, modulos = datos["aud"], datos.get("modulos") or []
    except (ValueError, KeyError, TypeError, AttributeError, binascii.Error) as exc:
        raise invalido from exc
    ahora = int(time.time())
    if audiencia != AUDIENCIA or not ident or not usuario:
        raise invalido
    if not ahora < expira <= ahora + DURACION_PASE_S:
        raise IngresoRechazado("El pase de ContadorWeb venció. Volvé a abrir Control de facturas desde el menú.")
    perfil = {"200": "administrador", "100": "operador"}.get(nivel)
    if perfil is None:
        if "Impuestos/Control de facturas" not in modulos:
            raise IngresoRechazado("Tu usuario de ContadorWeb no tiene acceso a Control de facturas.", 403)
        perfil = "supervisor"
    with base_datos.conexion() as c:
        c.ejecutar("DELETE FROM pases WHERE expira < ?", ahora)
        nuevo = c.ejecutar("INSERT INTO pases (id, expira) VALUES (?, ?) ON CONFLICT (id) DO NOTHING", ident, expira).rowcount
    if nuevo != 1:
        raise IngresoRechazado("Ese pase de ContadorWeb ya se usó. Volvé a abrir Control de facturas desde el menú.")
    return _abrir_sesion(f"cw:{usuario}"[:120], str(datos.get("nombre") or usuario)[:120], perfil, "contadorweb")


def usuario_del_token(token: str) -> Usuario | None:
    if not token:
        return None
    clave, ahora = _hash_token(token), time.time()
    visto = _cache.get(clave)
    if visto and visto[0] > ahora and visto[1] > ahora:
        return visto[2]
    with base_datos.conexion() as c:
        fila = c.ejecutar("SELECT usuario, nombre, perfil, expira FROM sesiones WHERE token = ?", clave).fetchone()
    if not fila or fila[3] <= ahora:
        _cache.pop(clave, None)
        return None
    usuario = usuario_de(*fila[:3])
    if len(_cache) > 1000:
        _cache.clear()
    _cache[clave] = (ahora + CACHE_S, fila[3], usuario)
    return usuario


def salir(token: str) -> None:
    clave = _hash_token(token)
    with base_datos.conexion() as c:
        c.ejecutar("DELETE FROM sesiones WHERE token = ?", clave)
    _cache.pop(clave, None)


# --- Qué puede cada perfil ------------------------------------------------------

# Sin sesión: solo lo que hace falta para entrar.
PUBLICAS = {("GET", "/api/sesion/modo"), ("POST", "/api/sesion/entrar"), ("POST", "/api/sesion/ingresar")}

# POST que no cambian nada (consultas y descargas): también para quien solo mira.
_SOLO_LECTURA = re.compile(
    r"/api/(sesion/salir|controles|ejecuciones/[^/]+/hallazgos-excel|ejecuciones/[^/]+/clientes/\d+/csv-xubio)"
)


def permitido(usuario: Usuario, metodo: str, ruta: str) -> bool:
    """Lo que no está permitido a propósito, está prohibido."""
    if ruta == "/api/usuarios" or ruta.startswith("/api/usuarios/"):
        return usuario.tiene("administra")
    if usuario.tiene("opera"):
        return True
    return usuario.tiene("mira") and (metodo in ("GET", "HEAD") or bool(_SOLO_LECTURA.fullmatch(ruta)))
