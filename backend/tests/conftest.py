"""Fixtures comunes de los tests del backend."""

from __future__ import annotations

import logging
import threading

import pytest
from fastapi.testclient import TestClient

from backend.app.core import config
from backend.app.main import create_app


@pytest.fixture
def entorno(tmp_path, monkeypatch):
    """Backend con datos, salidas y logs dentro de `tmp_path`."""
    data = tmp_path / "data"
    salidas = tmp_path / "salidas"
    logs = tmp_path / "logs"

    monkeypatch.setattr(config, "DATA_DIR", data)
    monkeypatch.setattr(config, "OUTPUT_DIR", salidas)
    monkeypatch.setattr(config, "LOG_DIR", logs)
    monkeypatch.setattr(config, "CONFIG_PATH", data / "config.json")
    monkeypatch.setattr(config, "XUBIO_CRED_PATH", data / "xubio_credenciales.json")

    # configure_logging() solo agrega handlers una vez: se limpian para que
    # cada test escriba en su propio directorio temporal.
    logger = logging.getLogger("modulonuevo")
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

    app = create_app()
    # En Windows el backend solo atiende pedidos a 127.0.0.1/localhost (SOLO_LOCAL).
    with TestClient(app, base_url="http://127.0.0.1") as client:
        yield client, app

    # Los controles corren en su propio hilo y se guardan al terminar. Si el test
    # termina antes, monkeypatch devuelve DATA_DIR a la carpeta real y el control
    # de prueba («Acme») aparecía en el historial de verdad: se espera a que terminen.
    for hilo in threading.enumerate():
        if hilo.name.startswith("control-"):
            hilo.join(timeout=30)


@pytest.fixture
def cliente_demo(entorno):
    client, _ = entorno
    respuesta = client.post(
        "/api/clientes",
        json={
            "nombre": "Acme",
            "arca": {
                "cuit_login": "20111111112",
                "clave": "secreto",
                "cuit_representado": "20222222223",
            },
            "xubio": {"client_id": "app-acme", "secret_id": "secreto-acme"},
        },
    )
    assert respuesta.status_code == 201, respuesta.text
    return client


@pytest.fixture(autouse=True)
def _sin_bot_de_xubio(monkeypatch, tmp_path):
    """Ningún test abre Xubio de verdad ni escribe en su base real."""
    from backend.app.core import base_xubio
    from backend.app.xubio_api import tokens

    original = base_xubio._conexion

    def conexion():
        if not config.DATABASE_URL and tmp_path not in config.DATA_DIR.parents:
            monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
        return original()

    monkeypatch.setattr(base_xubio, "_conexion", conexion)
    monkeypatch.setattr(tokens.compartidos, "_memoria", {})


@pytest.fixture(autouse=True)
def _gemini_con_tres_modelos(monkeypatch):
    """Los tests de Gemini cuentan con tres modelos (el principal y dos de respaldo) y
    sin memoria de cupos agotados ni de saturados entre un test y otro."""
    from backend.app.extraccion import gemini

    monkeypatch.setattr(gemini, "RESPALDOS", ("gemini-3.5-flash", "gemini-3.1-flash-lite"))
    monkeypatch.setattr(gemini, "RAPIDO", "gemini-3.1-flash-lite")
    monkeypatch.setattr(gemini, "_sin_cupo_hasta", {})
    monkeypatch.setattr(gemini, "_saturado_hasta", {})
    monkeypatch.setattr(gemini, "_ultimo_que_contesto", None)


@pytest.fixture(autouse=True)
def _gemini_sin_memoria_de_opciones(monkeypatch):
    from backend.app.extraccion import gemini

    monkeypatch.setattr(gemini, "_sin_presupuesto_cero", set())


@pytest.fixture(autouse=True)
def _nunca_xubio_de_verdad(monkeypatch):
    """Un test que se olvide de su Xubio falso falla acá, en vez de cargar algo de verdad."""
    from backend.app.xubio_api import cliente

    monkeypatch.setattr(cliente, "BASE", "http://127.0.0.1:9/xubio-de-verdad-prohibido-en-tests")


@pytest.fixture(autouse=True)
def _internet_sin_salir_a_la_red(monkeypatch):
    """El control prueba si la PC tiene internet: en los tests no se sale a la red."""
    from backend.app.core import mensajes_bot

    monkeypatch.setattr(mensajes_bot, "hay_internet", lambda timeout=2.5: True)


@pytest.fixture(autouse=True)
def _reintentos_sin_espera(monkeypatch):
    """El reintento del control espera unos segundos entre vueltas: en los tests, no."""
    from backend.app.core import config

    monkeypatch.setattr(config, "REINTENTO_ESPERA_S", 0)
