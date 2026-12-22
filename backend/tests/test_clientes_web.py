"""Clientes desde la web: Xubio no pide datos por cliente (la empresa se elige por nombre)."""

from __future__ import annotations

import json

from backend.app.core import config
from backend.app.core.crypto import descifrar

ARCA = {"cuit_login": "20-23510216-2", "clave": "secreta", "cuit_representado": "30-71080988-3"}


def test_cliente_nuevo_avisa_que_falta_la_credencial_de_xubio(entorno):
    client, _ = entorno
    r = client.post("/api/clientes", json={"nombre": "Nuevo SA", "arca": ARCA})

    assert r.status_code == 201, r.text
    datos = r.json()
    assert datos["faltantes"] == ["Credencial de la API de Xubio"]
    assert datos["xubio"] == {"client_id": "", "tiene_secreto": False}


def test_editar_conserva_la_direccion_vieja_de_xubio(entorno):
    client, _ = entorno
    config.CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    config.CONFIG_PATH.write_text(
        json.dumps({"clientes": {"Viejo SA": {"arca": {"cuit_login": "20235102162", "clave": "x", "cuit_representado": "30710809883"},
                                              "xubio": {"url": "https://xubio.com/NXV/viejo"}}}}),
        encoding="utf-8",
    )

    r = client.put("/api/clientes/Viejo SA", json={"nombre": "Viejo SA", "arca": {"cuit_representado": "30-71080988-3"}})

    assert r.status_code == 200, r.text
    guardado = json.loads(config.CONFIG_PATH.read_text(encoding="utf-8"))["clientes"]["Viejo SA"]
    assert guardado["xubio"]["url"] == "https://xubio.com/NXV/viejo"
    # La clave fiscal sigue siendo la misma (cifrada o no en disco, según la migración).
    assert descifrar(guardado["arca"]["clave"]) == "x"


def test_email_del_cliente_se_guarda_y_se_devuelve(entorno):
    """El mail del cliente (para «Consultar al cliente») se guarda con el resto."""
    client, _ = entorno
    r = client.post("/api/clientes", json={"nombre": "Con Mail SA", "arca": ARCA, "email": "contable@conmail.com"})
    assert r.status_code == 201, r.text
    datos = client.get("/api/clientes/Con Mail SA").json()
    assert datos["email"] == "contable@conmail.com"


def test_renombrar_a_un_nombre_que_ya_existe_no_pisa_al_otro(entorno):
    """Renombrar «A» como «B» con «B» ya cargado borraba los datos (y la clave) de «B»."""
    client, _ = entorno
    otro = {**ARCA, "cuit_representado": "30-70964896-5"}
    assert client.post("/api/clientes", json={"nombre": "A SA", "arca": ARCA}).status_code == 201
    assert client.post("/api/clientes", json={"nombre": "B SA", "arca": otro}).status_code == 201

    r = client.post("/api/clientes/A SA/renombrar", json={"nuevo": "B SA"})

    assert r.status_code == 409, r.text
    assert client.get("/api/clientes/A SA").status_code == 200
    assert client.get("/api/clientes/B SA").json()["arca"]["cuit_representado"] == "30709648965"
