"""Los mails quedan como borrador en Gmail (contra un Google de mentira en esta PC)."""

from __future__ import annotations

import base64
import email
import hashlib
import json
import threading
from email import policy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

import pytest

from backend.app.core import config, gmail_borrador

CUENTA = "estudio@ejemplo.com"
GRUPO = "grupo@ejemplo.com"
CREDENCIALES = {"installed": {"client_id": "cliente", "client_secret": "secreto-del-cliente"}}
MAIL = {"para": "a@b.com", "asunto": "x", "html": "<p>x</p>"}


class GoogleFalso(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _Pedido)
        self.url = f"http://127.0.0.1:{self.server_address[1]}"
        self.desafio = ""
        self.alcance = f"{gmail_borrador._CREAR_BORRADORES} {gmail_borrador._LEER_FIRMA}"
        self.permiso_vigente = True
        self.renovaciones = 0
        self.enviar_como = {CUENTA: {"signature": "<b>Firma del estudio</b>"}, GRUPO: {"verificationStatus": "accepted"}}
        self.borradores: list[bytes] = []
        threading.Thread(target=self.serve_forever, daemon=True).start()


class _Pedido(BaseHTTPRequestHandler):
    server: GoogleFalso

    def log_message(self, *_):
        pass

    def _json(self, codigo: int, datos: dict) -> None:
        cuerpo = json.dumps(datos).encode()
        self.send_response(codigo)
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def _cuerpo(self) -> bytes:
        return self.rfile.read(int(self.headers.get("Content-Length", 0)))

    def do_POST(self) -> None:
        g, cuerpo = self.server, self._cuerpo()
        if self.path == "/token":
            d = {k: v[0] for k, v in parse_qs(cuerpo.decode()).items()}
            assert (d["client_id"], d["client_secret"]) == ("cliente", "secreto-del-cliente")
            if d["grant_type"] == "refresh_token":
                g.renovaciones += 1
                if not g.permiso_vigente:
                    return self._json(400, {"error": "invalid_grant"})
                return self._json(200, {"access_token": "acceso", "expires_in": 3600})
            huella = base64.urlsafe_b64encode(hashlib.sha256(d["code_verifier"].encode()).digest()).rstrip(b"=").decode()
            if d["code"] != "codigo" or huella != g.desafio:
                return self._json(400, {"error": "invalid_grant", "error_description": "Bad Request"})
            return self._json(200, {
                "access_token": "acceso", "refresh_token": "permiso-permanente", "expires_in": 3600, "scope": g.alcance,
            })
        assert self.headers["Authorization"] == "Bearer acceso"
        assert self.path.startswith("/upload/gmail/v1/users/me/drafts") and self.headers["Content-Type"] == "message/rfc822"
        g.borradores.append(cuerpo)
        self._json(200, {"id": "r1"})

    def do_GET(self) -> None:
        assert self.headers["Authorization"] == "Bearer acceso"
        ruta = unquote(urlsplit(self.path).path)
        if ruta.endswith("/profile"):
            return self._json(200, {"emailAddress": CUENTA})
        if "/sendAs/" in ruta:
            datos = self.server.enviar_como.get(ruta.rsplit("/", 1)[1])
            return self._json(200, datos) if datos else self._json(404, {"error": {"message": "Not Found"}})
        de = email.message_from_bytes(self.server.borradores[-1], policy=policy.default)["From"]
        self._json(200, {"message": {"payload": {"headers": [{"name": "From", "value": f"Estudio <{de}>"}]}}})


def permitir(client, google, codigo: str = "codigo"):
    """Lo que pasa en el navegador: «Conectar», elegir la casilla y «Permitir»."""
    r = client.post("/api/ajustes/gmail/conectar", json={})
    assert r.status_code == 200, r.text
    consulta = {k: v[0] for k, v in parse_qs(urlsplit(google.abiertas[-1]).query).items()}
    google.desafio = consulta["code_challenge"]
    vuelta = urlsplit(consulta["redirect_uri"])
    assert vuelta.hostname == "127.0.0.1"
    return client.get(vuelta.path, params={"code": codigo, "state": consulta["state"]})


@pytest.fixture
def google(entorno, monkeypatch):
    falso = GoogleFalso()
    falso.abiertas = []
    monkeypatch.setattr(gmail_borrador, "URL_TOKEN", f"{falso.url}/token")
    monkeypatch.setattr(gmail_borrador, "URL_GMAIL", falso.url)
    monkeypatch.setattr("webbrowser.open", lambda url: falso.abiertas.append(url) or True)
    monkeypatch.setattr(config, "DIALOGOS_LOCALES", True)
    monkeypatch.setattr(config, "GMAIL_CREDENCIALES_INCLUIDAS", None)
    gmail_borrador._acceso.clear()
    gmail_borrador.guardar_credenciales(CREDENCIALES)
    yield falso
    gmail_borrador._acceso.clear()
    falso.shutdown()
    falso.server_close()


def test_conecta_y_guarda_el_borrador_con_tabla_adjunto_y_firma(google, entorno):
    client, _ = entorno
    r = permitir(client, google)
    assert r.status_code == 200 and CUENTA in r.text
    e = client.get("/api/ajustes/gmail").json()
    assert (e["configurado"], e["cuenta"], e["credenciales"]) == (True, CUENTA, True)

    r = client.post(
        "/api/mail/borrador",
        json={
            "para": "a@b.com,c@d.com",
            "asunto": "Consulta de comprobantes · 10/2025 · Ñandú S.A.",
            "html": "<table><tr><td>1.234,56</td></tr></table>",
            "texto": "1.234,56",
            "adjuntos": [{"nombre": "Faltantes - Ñandú.xlsx", "contenido": base64.b64encode(b"PK-excel").decode()}],
        },
    )
    assert r.status_code == 201, r.text
    assert r.json() == {"cuenta": CUENTA, "aviso": ""}
    mail = email.message_from_bytes(google.borradores[0], policy=policy.default)
    assert (mail["From"], mail["To"]) == (CUENTA, "a@b.com, c@d.com")
    assert mail["Subject"] == "Consulta de comprobantes · 10/2025 · Ñandú S.A."
    html = mail.get_body(("html",)).get_content()
    assert "<table>" in html and "Firma del estudio" in html
    (adjunto,) = mail.iter_attachments()
    assert (adjunto.get_filename(), adjunto.get_content()) == ("Faltantes - Ñandú.xlsx", b"PK-excel")


def test_el_permiso_queda_cifrado_y_no_se_devuelve(google, entorno):
    client, _ = entorno
    permitir(client, google)
    guardado = gmail_borrador._archivo().path.read_text(encoding="utf-8")
    assert "permiso-permanente" not in guardado and "acceso" not in guardado
    assert "permiso" not in client.get("/api/ajustes/gmail").text
    assert client.delete("/api/ajustes/gmail").json()["configurado"] is False


def test_renueva_el_acceso_y_si_se_quito_el_permiso_pide_conectar(google, entorno):
    client, _ = entorno
    permitir(client, google)
    gmail_borrador._acceso.clear()  # como al reiniciar la app
    assert client.post("/api/mail/borrador", json=MAIL).status_code == 201
    assert client.post("/api/mail/borrador", json=MAIL).status_code == 201
    assert google.renovaciones == 1
    gmail_borrador._acceso.clear()
    google.permiso_vigente = False
    r = client.post("/api/mail/borrador", json=MAIL)
    assert r.status_code == 409 and "Conectar Gmail" in r.text
    assert gmail_borrador.estado()["configurado"] is False


def test_vueltas_de_google_que_no_conectan(google, entorno):
    client, _ = entorno
    assert client.get("/api/gmail/callback", params={"code": "codigo", "state": "inventado"}).status_code == 400
    assert "No se dio el permiso" in client.get("/api/gmail/callback", params={"error": "access_denied"}).text
    assert permitir(client, google, "otro").status_code == 400
    google.alcance = gmail_borrador._LEER_FIRMA
    assert "tildar" in permitir(client, google).text
    assert gmail_borrador.estado()["configurado"] is False


def test_enviar_como_un_grupo(google, entorno):
    client, _ = entorno
    permitir(client, google)
    r = client.put("/api/ajustes/gmail/remitente", json={"remitente": "otro@ejemplo.com"})
    assert r.status_code == 400 and "Enviar como" in r.text
    assert client.put("/api/ajustes/gmail/remitente", json={"remitente": GRUPO}).json()["remitente"] == GRUPO
    assert client.post("/api/mail/borrador", json=MAIL).json() == {"cuenta": CUENTA, "aviso": ""}
    mail = email.message_from_bytes(google.borradores[-1], policy=policy.default)
    # El grupo no tiene firma propia: va la de la casilla.
    assert mail["From"] == GRUPO and "Firma del estudio" in mail.get_body(("html",)).get_content()


def test_sin_conectar_o_con_el_mail_mal_avisa(google, entorno):
    client, _ = entorno
    assert client.post("/api/mail/borrador", json=MAIL).status_code == 409
    permitir(client, google)
    assert client.post("/api/mail/borrador", json={**MAIL, "para": "sin-arroba"}).status_code == 422
    # Sin destinatario se guarda igual: se completa en Gmail.
    assert client.post("/api/mail/borrador", json={**MAIL, "para": ""}).status_code == 201


def test_credenciales_incluidas_y_cargadas_a_mano(google, entorno, monkeypatch, tmp_path):
    client, _ = entorno
    (config.DATA_DIR / gmail_borrador.ARCHIVO_CREDENCIALES).unlink()
    assert client.get("/api/ajustes/gmail").json()["credenciales"] is False
    assert client.post("/api/ajustes/gmail/conectar", json={}).status_code == 409
    incluidas = tmp_path / "incluidas.json"
    incluidas.write_text(json.dumps(CREDENCIALES), encoding="utf-8")
    monkeypatch.setattr(config, "GMAIL_CREDENCIALES_INCLUIDAS", incluidas)
    assert gmail_borrador._credenciales() == ("cliente", "secreto-del-cliente")
    propias = {"installed": {"client_id": "propio", "client_secret": "s"}}
    assert client.put("/api/ajustes/gmail/credenciales", json=propias).status_code == 200
    assert gmail_borrador._credenciales() == ("propio", "s")
    assert client.put("/api/ajustes/gmail/credenciales", json={"web": {"client_id": "x"}}).status_code == 400


def test_en_un_servidor_no_esta(google, entorno, monkeypatch):
    monkeypatch.setattr(config, "DIALOGOS_LOCALES", False)
    client, _ = entorno
    assert client.get("/api/ajustes/gmail").json()["disponible"] is False
    assert client.post("/api/ajustes/gmail/conectar", json={}).status_code == 409
    assert client.get("/api/gmail/callback", params={"code": "x", "state": "x"}).status_code == 409
    assert client.post("/api/mail/borrador", json=MAIL).status_code == 409
