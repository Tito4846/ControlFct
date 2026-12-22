"""Contraseña liviana para la sección Clientes.

No es un login de la app: solo protege ver y editar los clientes (que guardan
claves fiscales). «Nuevo control» sigue funcionando sin pedirla.

- La primera vez que se entra a Clientes, la contraseña que se escriba queda
  como la contraseña de la sección. Se guarda **solo su hash** (scrypt con sal)
  en ``DATA_DIR/acceso_clientes.json``.
- Si se define ``MODULONUEVO_CLIENTES_CLAVE`` (servidor), esa manda y no se
  puede crear otra desde la página.
- Entrar devuelve un token que el front guarda y manda en ``X-Clientes-Token``.
  Se pide **una sola vez** en cada computadora: el token no vence y sobrevive a
  reinicios del servidor (se guarda solo su hash en
  ``DATA_DIR/acceso_clientes_sesiones.json``). Deja de valer con «Bloquear» o si
  cambia la contraseña.
- Mientras no haya contraseña configurada, la sección queda abierta.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import stat
import threading
import time
from pathlib import Path

from . import config

# Sin vencimiento práctico: la contraseña se pide una vez y no se vuelve a pedir.
DURACION_S = 10 * 365 * 24 * 3600
MIN_LARGO = 8

_lock = threading.Lock()


class AccesoDenegado(Exception):
    def __init__(self, mensaje: str, estado: int = 401) -> None:
        super().__init__(mensaje)
        self.mensaje = mensaje
        self.estado = estado


def _ruta() -> Path:
    return Path(config.DATA_DIR) / "acceso_clientes.json"


def _ruta_sesiones() -> Path:
    return Path(config.DATA_DIR) / "acceso_clientes_sesiones.json"


def _clave_env() -> str:
    return os.getenv("MODULONUEVO_CLIENTES_CLAVE", "")


def _hash(clave: str, sal: bytes) -> str:
    return hashlib.scrypt(
        clave.encode("utf-8"), salt=sal, n=2**14, r=8, p=1, dklen=32
    ).hex()


def _guardado() -> dict | None:
    try:
        datos = json.loads(_ruta().read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return None
    return datos if isinstance(datos, dict) and datos.get("hash") else None


def configurada() -> bool:
    return bool(_clave_env()) or _guardado() is not None


def _verificar(clave: str) -> bool:
    env = _clave_env()
    if env:
        return hmac.compare_digest(clave.encode("utf-8"), env.encode("utf-8"))
    datos = _guardado()
    if datos is None:
        return False
    return hmac.compare_digest(_hash(clave, bytes.fromhex(datos["sal"])), datos["hash"])


def _crear(clave: str) -> None:
    sal = secrets.token_bytes(16)
    ruta = _ruta()
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_suffix(".tmp")
    temporal.write_text(json.dumps({"hash": _hash(clave, sal), "sal": sal.hex()}), encoding="utf-8")
    try:
        os.chmod(temporal, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass
    temporal.replace(ruta)


# --- Tokens guardados (solo su hash) -------------------------------------------


def _huella() -> str:
    """Identifica la contraseña vigente: si cambia, los tokens viejos dejan de valer."""
    env = _clave_env()
    base = "env:" + env if env else "archivo:" + ((_guardado() or {}).get("hash") or "")
    return hashlib.sha256(base.encode("utf-8")).hexdigest()


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _leer_tokens() -> dict[str, float]:
    try:
        datos = json.loads(_ruta_sesiones().read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}
    if not isinstance(datos, dict) or datos.get("de") != _huella():
        return {}
    tokens = datos.get("tokens")
    return tokens if isinstance(tokens, dict) else {}


def _guardar_tokens(tokens: dict[str, float]) -> None:
    ruta = _ruta_sesiones()
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_suffix(".tmp")
    temporal.write_text(json.dumps({"de": _huella(), "tokens": tokens}), encoding="utf-8")
    try:
        os.chmod(temporal, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass
    temporal.replace(ruta)


def _nuevo_token() -> tuple[str, float]:
    token = secrets.token_urlsafe(32)
    ahora = time.time()
    vence = ahora + DURACION_S
    tokens = {h: v for h, v in _leer_tokens().items() if v >= ahora}
    tokens[_hash_token(token)] = vence
    _guardar_tokens(tokens)
    return token, vence


def entrar(clave: str) -> tuple[str, float, bool]:
    """(token, vence, recien_creada). Crea la contraseña si todavía no hay."""
    clave = clave or ""
    with _lock:
        if not configurada():
            if len(clave) < MIN_LARGO:
                raise AccesoDenegado(
                    f"La contraseña tiene que tener al menos {MIN_LARGO} caracteres.", 422
                )
            _crear(clave)
            token, vence = _nuevo_token()
            return token, vence, True
        if not _verificar(clave):
            # Sin bloqueo por intentos: la app corre en cada PC y equivocarse no
            # tiene que dejar a nadie afuera.
            raise AccesoDenegado("Contraseña incorrecta.")
        token, vence = _nuevo_token()
        return token, vence, False


def token_valido(token: str | None) -> bool:
    if not token:
        return False
    with _lock:
        vence = _leer_tokens().get(_hash_token(token))
        return isinstance(vence, (int, float)) and vence >= time.time()


def salir(token: str | None) -> None:
    """«Bloquear»: ese token deja de valer (en esta computadora se vuelve a pedir)."""
    if not token:
        return
    with _lock:
        tokens = _leer_tokens()
        if tokens.pop(_hash_token(token), None) is not None:
            _guardar_tokens(tokens)


def autorizado(token: str | None) -> bool:
    """Sin contraseña configurada la sección está abierta. En la web no se pide: ya se
    ingresó, y quién edita clientes lo decide el perfil (:mod:`core.ingreso`)."""
    return config.LOGIN or not configurada() or token_valido(token)
