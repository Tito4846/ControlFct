"""El login de Xubio insiste si el ingreso rechaza datos que están bien.

Corre contra una copia mínima del ingreso de Visma servida por `route`: no sale a internet.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import sync_playwright

from backend.app.bots import xubio_common
from backend.app.bots.navegador import chrome_disponible, lanzar
from backend.app.core.errors import LoginError

EMAIL = """<form method="post" action="/"><input id="Username" name="Username">
<input type="submit" class="form-login-button-email" value="Continuar"></form>"""
CLAVE = """<form method="post" action="/clave"><div class="text-error">{error}</div>
<input id="Password" name="Password" type="password">
<input type="submit" class="form-login-button-password" value="Iniciar sesión"></form>"""
RECHAZO = "Email o contraseña incorrectos"


@pytest.fixture
def ingreso(monkeypatch):
    if not chrome_disponible():
        pytest.skip("Hace falta Google Chrome.")
    monkeypatch.setattr(xubio_common, "PAUSA_REINTENTO_MS", 0)
    with sync_playwright() as pw:
        navegador = lanzar(pw, visible=False)
        page = navegador.new_page()

        def entrar(rechazos: int, error: str = RECHAZO, vuelve_al_email: bool = False):
            enviados: list[str] = []

            def responder(route):
                pedido = route.request
                if pedido.method == "GET":
                    cuerpo = "<div id='resaltarCompania'>ACME</div>" if "xubio.com/NXV/" in pedido.url.split("?")[0] else EMAIL
                elif "/clave" not in pedido.url:
                    cuerpo = CLAVE.format(error="")
                else:
                    enviados.append(pedido.post_data or "")
                    if len(enviados) > rechazos:
                        cuerpo = "<script>location='https://xubio.com/NXV/inicio'</script>"
                    elif vuelve_al_email:
                        cuerpo = f"<div class='text-error'>{error}</div>" + EMAIL
                    else:
                        cuerpo = CLAVE.format(error=error)
                route.fulfill(body=cuerpo, content_type="text/html; charset=utf-8")

            page.route("**/*", responder)
            registro: list[str] = []
            try:
                xubio_common.login_xubio(page, "a@b.com", "clave-de-prueba", lambda: None, registro.append)
                return enviados, registro, None
            except LoginError as exc:
                return enviados, registro, exc

        yield entrar
        navegador.close()


def test_entra_a_la_primera_sin_reintentar(ingreso):
    enviados, registro, error = ingreso(0)
    assert error is None and len(enviados) == 1
    assert not any("AVISO" in x for x in registro)


@pytest.mark.parametrize("vuelve_al_email", [False, True])
def test_insiste_si_el_primer_intento_se_rechaza(ingreso, vuelve_al_email):
    enviados, _, error = ingreso(1, vuelve_al_email=vuelve_al_email)
    assert error is None
    assert enviados == ["Password=clave-de-prueba"] * 2


def test_con_la_clave_mal_corta_en_el_tope(ingreso):
    enviados, _, error = ingreso(99)
    assert len(enviados) == xubio_common.INTENTOS_CLAVE
    assert RECHAZO in error.mensaje


def test_cuenta_bloqueada_no_insiste(ingreso):
    enviados, _, error = ingreso(99, error="Su cuenta está bloqueada")
    assert len(enviados) == 1 and "bloqueada" in error.mensaje
