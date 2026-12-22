"""Los mails a los clientes, guardados como borrador en el Gmail del estudio.

El mismo sistema que «Reporte de monotributo»: la API oficial de Gmail, con el
cliente OAuth «App de escritorio» de Google Cloud que viene con la app (o el que se
cargue a mano en ``DATA_DIR/gmail-credenciales.json``, que manda).

- La persona conecta su casilla una vez: elige la cuenta en Google y toca
  «Permitir». La app nunca ve la contraseña.
- El permiso queda cifrado en ``DATA_DIR/gmail_borrador.json``. Alcanza para crear
  borradores y leer la firma (la API no la agrega sola); no lee el correo.
- La app nunca manda nada: la persona revisa el borrador y lo envía desde Gmail.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Sequence
from email import policy
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr
from pathlib import Path
from urllib.parse import quote, urlencode

from . import config
from .crypto import cifrar, descifrar
from .storage import JsonStore

URL_PERMISO = "https://accounts.google.com/o/oauth2/v2/auth"
URL_TOKEN = "https://oauth2.googleapis.com/token"
URL_GMAIL = "https://gmail.googleapis.com"
_CREAR_BORRADORES = "https://www.googleapis.com/auth/gmail.compose"
_LEER_FIRMA = "https://www.googleapis.com/auth/gmail.settings.basic"

ARCHIVO_CREDENCIALES = "gmail-credenciales.json"
ESPERA_S = 30
PEDIDO_VENCE_S = 10 * 60

_MAIL = re.compile(r"[^@\s,<>]+@[^@\s,<>]+\.[^@\s,<>]+")

# Pedidos de permiso en curso: state → (verificador PKCE, dirección de vuelta, cuándo vence).
_pendientes: dict[str, tuple[str, str, float]] = {}
# El acceso de Google dura una hora: queda en memoria y se renueva con el permiso guardado.
_acceso: dict[str, tuple[str, float]] = {}
_candado = threading.RLock()


class ErrorBorrador(Exception):
    """Con un mensaje para mostrar. ``status`` es el código HTTP que corresponde."""

    def __init__(self, mensaje: str, status: int = 502):
        super().__init__(mensaje)
        self.mensaje = mensaje
        self.status = status


def es_mail(texto: str) -> bool:
    return bool(_MAIL.fullmatch(texto))


# --- Lo guardado -------------------------------------------------------------------


def _archivo() -> JsonStore:
    return JsonStore(Path(config.DATA_DIR) / "gmail_borrador.json")


def _credenciales() -> tuple[str, str] | None:
    """Las cargadas a mano en esta PC o, si no hay, las que trae la app instalada."""
    for ruta in (Path(config.DATA_DIR) / ARCHIVO_CREDENCIALES, config.GMAIL_CREDENCIALES_INCLUIDAS):
        instalada = JsonStore(ruta).read().get("installed") if ruta else None
        if isinstance(instalada, dict) and instalada.get("client_id") and instalada.get("client_secret"):
            return str(instalada["client_id"]), str(instalada["client_secret"])
    return None


def _credenciales_obligatorias() -> tuple[str, str]:
    credenciales = _credenciales()
    if credenciales is None:
        raise ErrorBorrador("Falta configurar Gmail en esta PC: cargá el archivo de credenciales de Google.", 409)
    return credenciales


def guardar_credenciales(datos: dict) -> dict:
    """El JSON que se descarga de Google Cloud (Clientes › App de escritorio › Descargar JSON)."""
    if datos.get("web"):
        raise ErrorBorrador("Ese cliente es de tipo «Aplicación web». Creá uno de tipo «App de escritorio» y cargá su JSON.", 400)
    instalada = datos.get("installed")
    if not isinstance(instalada, dict) or not instalada.get("client_id") or not instalada.get("client_secret"):
        raise ErrorBorrador("Ese archivo no es el JSON de un cliente OAuth de Google.", 400)
    JsonStore(Path(config.DATA_DIR) / ARCHIVO_CREDENCIALES).write(
        {"installed": {c: str(instalada[c]) for c in ("client_id", "client_secret")}}
    )
    return estado()


def estado() -> dict:
    """La casilla conectada y con qué dirección salen los mails. Nunca el permiso."""
    datos = _archivo().read()
    conectada = bool(datos.get("cuenta") and datos.get("permiso"))
    return {
        "credenciales": _credenciales() is not None,
        "configurado": conectada,
        "cuenta": str(datos["cuenta"]) if conectada else "",
        "remitente": str(datos.get("remitente", "")) if conectada else "",
        # Cambia con cada «Permitir»: así la pantalla sabe que Google ya volvió.
        "conectado_en": datos.get("conectado_en", 0) if conectada else 0,
    }


def borrar() -> dict:
    """Olvida la casilla en esta PC. No se revoca en Google: el permiso es del cliente
    OAuth, que se comparte con «Reporte de monotributo», y cortaría también el de ahí."""
    with _candado:
        _acceso.clear()
        _archivo().write({})
    return estado()


# --- Google ------------------------------------------------------------------------


def _pedir(url: str, token: str = "", datos: bytes | None = None, tipo: str = "", espera: float = ESPERA_S) -> tuple[int, dict]:
    pedido = urllib.request.Request(url, data=datos)
    if token:
        pedido.add_header("Authorization", f"Bearer {token}")
    if tipo:
        pedido.add_header("Content-Type", tipo)
    try:
        try:
            with urllib.request.urlopen(pedido, timeout=espera) as r:
                codigo, cuerpo = r.status, r.read()
        except urllib.error.HTTPError as exc:
            with exc:
                codigo, cuerpo = exc.code, exc.read()
    except OSError as exc:
        raise ErrorBorrador("Gmail no respondió: revisá la conexión a internet y volvé a intentar.") from exc
    try:
        respuesta = json.loads(cuerpo)
    except ValueError:
        respuesta = {}
    return codigo, respuesta if isinstance(respuesta, dict) else {}


def _motivo(codigo: int, respuesta: dict) -> str:
    error = respuesta.get("error")
    if isinstance(error, dict) and error.get("message"):
        return str(error["message"])
    return str(respuesta.get("error_description") or error or f"respondió {codigo}")


def _pedir_token(**datos: str) -> tuple[int, dict]:
    client_id, client_secret = _credenciales_obligatorias()
    cuerpo = urlencode({**datos, "client_id": client_id, "client_secret": client_secret}).encode()
    return _pedir(URL_TOKEN, datos=cuerpo, tipo="application/x-www-form-urlencoded")


def url_permiso(puerto: int, sugerida: str = "") -> str:
    """La página de Google donde se elige la casilla y se toca «Permitir»."""
    client_id, _ = _credenciales_obligatorias()
    verificador, pedido = secrets.token_urlsafe(48), secrets.token_urlsafe(24)
    # Los clientes «App de escritorio» aceptan cualquier puerto de esta PC.
    vuelta = f"http://127.0.0.1:{puerto}/api/gmail/callback"
    with _candado:
        ahora = time.time()
        for viejo in [k for k, v in _pendientes.items() if v[2] < ahora]:
            del _pendientes[viejo]
        _pendientes[pedido] = (verificador, vuelta, ahora + PEDIDO_VENCE_S)
    desafio = base64.urlsafe_b64encode(hashlib.sha256(verificador.encode()).digest()).rstrip(b"=").decode()
    consulta = {
        "client_id": client_id,
        "redirect_uri": vuelta,
        "response_type": "code",
        "scope": f"{_CREAR_BORRADORES} {_LEER_FIRMA}",
        "access_type": "offline",
        "prompt": "consent select_account",
        "state": pedido,
        "code_challenge": desafio,
        "code_challenge_method": "S256",
    }
    if es_mail(sugerida):
        consulta["login_hint"] = sugerida
    return f"{URL_PERMISO}?{urlencode(consulta)}"


def completar_permiso(codigo: str, pedido: str) -> str:
    """Google volvió con el código: se cambia por el permiso. Devuelve la casilla que lo dio."""
    with _candado:
        verificador, vuelta, vence = _pendientes.pop(pedido, ("", "", 0.0))
    if vence < time.time():
        raise ErrorBorrador("El pedido venció o no salió de esta app.", 400)
    estado_http, r = _pedir_token(
        code=codigo, redirect_uri=vuelta, grant_type="authorization_code", code_verifier=verificador
    )
    if estado_http != 200 or not r.get("access_token"):
        raise ErrorBorrador(f"Google no dio el permiso: {_motivo(estado_http, r)}", 400)
    # En la pantalla de Google se puede destildar cada permiso por separado.
    if _CREAR_BORRADORES not in str(r.get("scope", _CREAR_BORRADORES)).split():
        raise ErrorBorrador("Faltó tildar el permiso para crear borradores en la pantalla de Google.", 400)
    if not r.get("refresh_token"):
        raise ErrorBorrador("Google no devolvió un permiso permanente.", 400)
    estado_http, perfil = _pedir(f"{URL_GMAIL}/gmail/v1/users/me/profile", r["access_token"])
    cuenta = str(perfil.get("emailAddress", "")).lower()
    if estado_http != 200 or not cuenta:
        raise ErrorBorrador(f"No se pudo leer la casilla: {_motivo(estado_http, perfil)}")
    with _candado:
        previa = _archivo().read()
        _archivo().write({
            "cuenta": cuenta,
            "permiso": cifrar(str(r["refresh_token"])),
            "conectado_en": int(time.time() * 1000),
            # «Enviar como» es de cada casilla: con otra se vuelve a elegir.
            "remitente": previa.get("remitente", "") if previa.get("cuenta") == cuenta else "",
        })
        _recordar_acceso(cuenta, r)
    return cuenta


def _recordar_acceso(cuenta: str, r: dict) -> None:
    _acceso.clear()
    _acceso[cuenta] = (str(r["access_token"]), time.time() + float(r.get("expires_in", 3600)) - 60)


def _casilla() -> tuple[str, str, str]:
    """(casilla, acceso vigente, «Enviar como»)."""
    with _candado:
        datos = _archivo().read()
        cuenta = str(datos.get("cuenta", ""))
        if not cuenta or not datos.get("permiso"):
            raise ErrorBorrador("Todavía no conectaste tu Gmail: tocá «Conectar Gmail».", 409)
        remitente = str(datos.get("remitente", ""))
        acceso, vence = _acceso.get(cuenta, ("", 0.0))
        if vence > time.time():
            return cuenta, acceso, remitente
        permiso = descifrar(str(datos["permiso"]), credencial="permiso de Gmail")
        estado_http, r = _pedir_token(refresh_token=permiso, grant_type="refresh_token")
        if r.get("error") == "invalid_grant":
            borrar()
            raise ErrorBorrador(f"El permiso de {cuenta} venció o se quitó: volvé a tocar «Conectar Gmail».", 409)
        if estado_http != 200 or not r.get("access_token"):
            raise ErrorBorrador(f"Google no renovó el acceso: {_motivo(estado_http, r)}")
        _recordar_acceso(cuenta, r)
        return cuenta, _acceso[cuenta][0], remitente


# --- «Enviar como» -------------------------------------------------------------------


def _enviar_como(acceso: str, direccion: str) -> tuple[int, dict]:
    return _pedir(f"{URL_GMAIL}/gmail/v1/users/me/settings/sendAs/{quote(direccion, safe='')}", acceso)


def guardar_remitente(direccion: str) -> dict:
    """De qué dirección salen los mails (p. ej. un grupo). Vacía: de la casilla.
    Solo se guarda si la casilla puede mandar desde ahí."""
    direccion = direccion.strip().lower()
    cuenta, acceso, _ = _casilla()
    if direccion == cuenta:
        direccion = ""
    if direccion:
        if not es_mail(direccion):
            raise ErrorBorrador(f"«{direccion}» no es una dirección válida.", 400)
        codigo, r = _enviar_como(acceso, direccion)
        if codigo == 404:
            raise ErrorBorrador(
                f"{cuenta} no puede mandar desde {direccion}. Agregala en Gmail › Configuración › Cuentas › «Enviar como».", 400
            )
        if codigo == 403:
            raise ErrorBorrador("No se pudo comprobar: volvé a conectar Gmail y tildá todos los permisos.", 400)
        if codigo != 200:
            raise ErrorBorrador(f"No se pudo comprobar esa dirección: {_motivo(codigo, r)}")
        if r.get("verificationStatus") == "pending":
            raise ErrorBorrador(f"Falta confirmar {direccion}: abrí el mail de verificación que Gmail mandó ahí.", 400)
    with _candado:
        _archivo().write({**_archivo().read(), "remitente": direccion})
    return estado()


# --- Borradores ----------------------------------------------------------------------


def armar(
    de: str, para: Sequence[str], asunto: str, html: str, texto: str, adjuntos: Sequence[tuple[str, bytes]] = ()
) -> EmailMessage:
    mail = EmailMessage(policy=policy.SMTP)
    mail["From"] = de
    if para:
        mail["To"] = ", ".join(para)
    mail["Subject"] = " ".join(asunto.split())
    mail["Date"] = formatdate(localtime=True)
    mail["Message-ID"] = make_msgid(domain=de.rsplit("@", 1)[-1])
    mail.set_content(texto)
    mail.add_alternative(html, subtype="html")
    for nombre, contenido in adjuntos:
        mail.add_attachment(
            contenido,
            maintype="application",
            subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            filename=" ".join(nombre.split()),
        )
    return mail


def _firma(acceso: str, direcciones: Sequence[str]) -> tuple[str, str]:
    """(firma, aviso). La primera que tenga firma; si no se puede leer, el mail va igual."""
    for direccion in direcciones:
        try:
            codigo, r = _enviar_como(acceso, direccion)
        except ErrorBorrador:
            return "", "Va sin tu firma: no se pudo leer de Gmail."
        if codigo == 403:
            return "", "Va sin tu firma: volvé a conectar Gmail y tildá todos los permisos."
        if codigo == 200 and str(r.get("signature", "")).strip():
            return str(r["signature"]), ""
    return "", ""


def _quedo_de(acceso: str, borrador: str) -> str:
    """Con qué dirección lo dejó Gmail: si no es un «Enviar como» suyo, la cambia sin avisar."""
    url = f"{URL_GMAIL}/gmail/v1/users/me/drafts/{quote(borrador, safe='')}?format=metadata"
    try:
        _, r = _pedir(url, acceso)
        encabezados = r["message"]["payload"]["headers"]
        return next(parseaddr(h["value"])[1].lower() for h in encabezados if h["name"].lower() == "from")
    except (ErrorBorrador, KeyError, TypeError, StopIteration):
        return ""


def crear(para: str, asunto: str, html: str, texto: str, adjuntos: Sequence[tuple[str, bytes]] = ()) -> dict:
    """Deja el mail en «Borradores», con la firma. Devuelve la casilla y un aviso, si hay."""
    destinos = [m.strip() for m in para.split(",") if m.strip()]
    malos = [m for m in destinos if not es_mail(m)]
    if malos:
        raise ErrorBorrador(f"El email del cliente no es válido: «{malos[0]}». Corregilo en Clientes.", 422)
    cuenta, acceso, remitente = _casilla()
    de = remitente or cuenta
    firma, aviso = _firma(acceso, dict.fromkeys((de, cuenta)))
    if firma:
        html += f'<br><div class="gmail_signature">{firma}</div>'
    mail = armar(de, destinos, asunto, html, texto, adjuntos).as_bytes()
    codigo, r = _pedir(
        f"{URL_GMAIL}/upload/gmail/v1/users/me/drafts?uploadType=media", acceso, mail, "message/rfc822", espera=90
    )
    if codigo != 200 or not r.get("id"):
        if codigo == 401:
            _acceso.clear()
        raise ErrorBorrador(f"Gmail no guardó el borrador: {_motivo(codigo, r)}")
    if remitente:
        quedo = _quedo_de(acceso, str(r["id"]))
        if quedo != remitente:
            aviso = f"Quedó De {quedo or 'otra dirección'}, no De {remitente}: revisalo en Gmail antes de mandarlo. {aviso}".strip()
    return {"cuenta": cuenta, "aviso": aviso}
