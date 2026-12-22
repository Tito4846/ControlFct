"""Los errores técnicos de Playwright no llegan crudos a la pantalla."""

from __future__ import annotations

import pytest

from backend.app.core.mensajes_bot import mensaje_legible, portal_de_paso
from backend.app.services.ejecuciones import Ejecucion, Paso, _acciones_de_paso


@pytest.mark.parametrize(
    ("crudo", "esperado"),
    [
        ("Page.click: Target page, context or browser has been closed", "Se cerró la ventana de Chrome"),
        ("Locator.fill: Target closed", "Se cerró la ventana de Chrome"),
        ("Page.goto: net::ERR_INTERNET_DISCONNECTED at https://xubio.com", "No hubo conexión con Xubio"),
        ("Page.wait_for_selector: Timeout 30000ms exceeded.", "Xubio no respondió a tiempo (se esperó 30 s)"),
        ("BrowserType.launch: Executable doesn't exist at C:\\x\\chrome.exe", "No se encontró el navegador"),
        (
            "BrowserType.launch: Chromium distribution 'chrome' is not found at C:\\x\\chrome.exe\n"
            'Run "npx playwright install chrome"',
            "no tiene Google Chrome instalado",
        ),
        ("Locator.click: Element is not visible", "El bot no encontró en Xubio lo que esperaba"),
    ],
)
def test_traduce_los_errores_de_playwright(crudo, esperado):
    texto = mensaje_legible(crudo, "Xubio")
    assert esperado in texto
    assert "Page." not in texto and "Locator." not in texto


def test_los_mensajes_en_castellano_quedan_igual():
    propio = "ARCA no respondió: la página no cargó en dos intentos de 60 s."
    assert mensaje_legible(propio, "ARCA") == propio
    assert mensaje_legible("", "ARCA") == ""


def test_sin_portal_habla_de_la_pagina():
    assert mensaje_legible("Page.click: Timeout 5000ms exceeded.").startswith("La página no respondió a tiempo")


def test_portal_de_paso():
    assert portal_de_paso("arca_ventas") == "ARCA"
    assert portal_de_paso("ARCA · Compras: falló") == "ARCA"
    assert portal_de_paso("xubio") == "Xubio"
    assert portal_de_paso("auditoria_ventas") is None


def test_un_timeout_traducido_sigue_sugiriendo_volver_a_correr():
    paso = Paso("xubio", "Xubio · Ventas", "error", mensaje_legible("Page.click: Timeout 30000ms exceeded.", "Xubio"))
    assert _acciones_de_paso(paso) == ("Xubio no respondió a tiempo.", ["Volver a correr"])


def test_un_control_guardado_con_el_error_crudo_se_ve_traducido():
    crudo = "Page.click: Target page, context or browser has been closed"
    ej = Ejecucion.desde_guardado(
        {
            "id": "abc",
            "parametros": {},
            "estado": "finalizada",
            "clientes": [
                {"nombre": "Acme", "pasos": [{"id": "xubio", "etiqueta": "Xubio · Ventas", "estado": "error", "mensaje": crudo}]}
            ],
            "advertencias": [
                {"tipo": "paso_error", "titulo": "Xubio · Ventas: falló", "detalle": crudo},
                {"tipo": "duplicado", "titulo": "Duplicado", "detalle": crudo},
            ],
        }
    )
    assert ej.clientes[0].pasos[0].mensaje.startswith("Se cerró la ventana de Chrome")
    assert ej.advertencias[0]["detalle"].startswith("Se cerró la ventana de Chrome")
    # Solo se tocan los hallazgos de pasos que fallaron.
    assert ej.advertencias[1]["detalle"] == crudo


def test_el_filtro_de_logs_no_rompe_el_registro_de_accesos_de_uvicorn():
    """Con ``args = None`` el AccessFormatter de uvicorn tiraba «Logging error» en cada pedido."""
    import logging

    from uvicorn.logging import AccessFormatter

    from backend.app.core.saneo import FiltroSaneado

    registro = logging.LogRecord(
        "uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:5000", "GET", "/api/ejecuciones", "1.1", 200), None,
    )
    assert FiltroSaneado().filter(registro)
    assert "GET /api/ejecuciones" in AccessFormatter('%(client_addr)s - "%(request_line)s" %(status_code)s').format(registro)


def test_arca_lenta_en_el_login_no_manda_a_corregir_el_cuit_primero():
    paso = Paso(
        "arca_ventas", "ARCA · Ventas", "error",
        "No se pudo iniciar sesión en ARCA: no apareció el campo de la clave (después del CUIT) en 45 s "
        "(puede ser un CUIT o una clave fiscal incorrectos, o ARCA muy lenta).",
    )
    detalle, acciones = _acciones_de_paso(paso)
    assert acciones == ["Volver a correr", "Revisar clave de ARCA"]
    assert "puede estar lenta" in detalle


def test_un_control_guardado_se_vuelve_a_diagnosticar_al_cargarlo():
    lento = (
        "No se pudo iniciar sesión en ARCA: no apareció el campo de la clave (después del CUIT) en 45 s "
        "(puede ser un CUIT o una clave fiscal incorrectos, o ARCA muy lenta)."
    )
    ej = Ejecucion.desde_guardado({
        "id": "x1", "parametros": {}, "estado": "finalizada",
        "clientes": [{"nombre": "Acme", "pasos": [{"id": "arca_ventas", "etiqueta": "ARCA · Ventas", "estado": "error", "mensaje": lento}]}],
        "advertencias": [{
            "tipo": "paso_error", "gravedad": "grave", "cliente": "Acme", "titulo": "ARCA · Ventas: falló",
            "detalle": "No se pudo entrar a ARCA.", "acciones": ["Corregir clave de ARCA"],
        }],
    })
    assert ej.advertencias[0]["acciones"] == ["Volver a correr", "Revisar clave de ARCA"]


# --- Errores de red, de la PC y del portal -------------------------------------------

from backend.app.core import mensajes_bot  # noqa: E402
from backend.app.core.mensajes_bot import causa_de, con_diagnostico_de_red, portal_del_texto  # noqa: E402
from backend.app.services import ejecuciones  # noqa: E402


@pytest.mark.parametrize(
    "crudo,clave",
    [
        ("Page.goto: net::ERR_INTERNET_DISCONNECTED at https://xubio.com", "sin_internet"),
        ("Page.goto: net::ERR_NAME_NOT_RESOLVED at https://auth.afip.gob.ar", "dns"),
        ("Page.goto: net::ERR_CONNECTION_RESET at https://xubio.com", "conexion"),
        ("Page.goto: net::ERR_TIMED_OUT", "conexion"),
        ("Page.goto: net::ERR_PROXY_CONNECTION_FAILED", "proxy"),
        ("Page.goto: net::ERR_CERT_DATE_INVALID", "certificado"),
        ("Page.goto: net::ERR_BLOCKED_BY_CLIENT", "bloqueado"),
        ("Page.goto: net::ERR_ABORTED", "interrumpida"),
        ("[Errno 13] Permission denied: 'C:\\control.xlsx'", "archivo_abierto"),
        ("[Errno 28] No space left on device", "disco_lleno"),
        ("MemoryError", "sin_memoria"),
        ("Page crashed", "chrome_colgado"),
        ("Chromium distribution 'chrome' is not found at C:\\chrome.exe", "sin_chrome"),
        ("Response status 503 Service Unavailable (HTTP 503)", "portal_con_error"),
    ],
)
def test_reconoce_cada_causa(crudo, clave):
    assert causa_de(crudo, "Xubio")[0] == clave


def test_un_mensaje_en_castellano_no_tiene_causa_tecnica():
    assert causa_de("No hay comprobantes en el período.", "ARCA") is None


def test_diagnostico_de_red_dice_si_la_pc_tiene_internet():
    _, msj = causa_de("net::ERR_CONNECTION_RESET", "Xubio")
    assert "la PC está sin internet" in con_diagnostico_de_red("conexion", msj, "Xubio", False)
    assert "el problema parece ser de Xubio" in con_diagnostico_de_red("conexion", msj, "Xubio", True)
    assert con_diagnostico_de_red("conexion", msj, "Xubio", None) == msj
    # Un certificado vencido no es falta de internet: no se toca.
    assert con_diagnostico_de_red("certificado", "x", "Xubio", False) == "x"


def test_portal_del_texto():
    assert portal_del_texto("net::ERR at https://app.xubio.com/x") == "Xubio"
    assert portal_del_texto("auth.afip.gob.ar") == "ARCA"
    assert portal_del_texto("algo") is None


def _ej():
    return Ejecucion.desde_guardado({"id": "t", "parametros": {}, "estado": "en_curso", "clientes": []})


def test_un_paso_sin_internet_queda_en_criollo_con_el_detalle_tecnico(monkeypatch):
    monkeypatch.setattr(mensajes_bot, "hay_internet", lambda timeout=2.5: False)
    ej = _ej()
    paso = Paso("xubio_ventas", "Xubio · Ventas", "pendiente", "")

    def falla():
        raise Exception("Page.goto: net::ERR_NAME_NOT_RESOLVED at https://xubio.com")

    ejecuciones._correr_paso(ej, paso, falla)
    assert paso.estado == "error"
    assert paso.mensaje.startswith("No hubo conexión con Xubio: la PC está sin internet")
    textos = [l["texto"] for l in ej.log]
    assert any(t.startswith(" [ERROR] Xubio · Ventas: No hubo conexión") for t in textos)
    assert any("Detalle técnico: Page.goto: net::ERR_NAME_NOT_RESOLVED" in t for t in textos)
    # La explicación no se repite debajo.
    assert not any("Qué pasó:" in t for t in textos)
    assert _acciones_de_paso(paso) == ("La PC se quedó sin internet.", ["Volver a correr"])


def test_un_error_de_red_con_internet_culpa_al_portal():
    ej = _ej()
    paso = Paso("arca_ventas", "ARCA · Ventas", "pendiente", "")

    def falla():
        raise Exception("Page.goto: net::ERR_CONNECTION_RESET")

    ejecuciones._correr_paso(ej, paso, falla)
    assert "el problema parece ser de ARCA" in paso.mensaje
    assert _acciones_de_paso(paso) == ("No hubo conexión con ARCA.", ["Volver a correr"])


def test_una_linea_tecnica_de_un_bot_se_explica_una_sola_vez():
    ej = _ej()
    linea = " [ERROR] Xubio: Page.goto: net::ERR_INTERNET_DISCONNECTED at https://xubio.com"
    ej.registrar(linea)
    ej.registrar(linea)
    explicaciones = [l for l in ej.log if "Qué pasó:" in l["texto"]]
    assert len(explicaciones) == 1
    assert "No hubo conexión con Xubio" in explicaciones[0]["texto"]
    assert explicaciones[0]["tipo"] == "info"


def test_un_aviso_de_timeout_no_suma_explicacion():
    ej = _ej()
    ej.registrar(" [AVISO] Xubio: Page.click: Timeout 30000ms exceeded. Reintento.")
    assert not any("Qué pasó:" in l["texto"] for l in ej.log)


def test_el_archivo_abierto_pide_cerrarlo():
    paso = Paso("xubio", "Xubio · Ventas", "error", mensaje_legible("[Errno 13] Permission denied: 'x.xlsx'"))
    assert _acciones_de_paso(paso) == ("Un archivo del control estaba abierto en otro programa.", ["Volver a correr"])
