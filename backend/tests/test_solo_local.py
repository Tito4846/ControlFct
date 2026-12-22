"""Con el backend en la PC, solo se atienden pedidos de esta misma PC."""

from __future__ import annotations

import pytest

from backend.app.core import config


@pytest.fixture
def local(entorno, monkeypatch):
    monkeypatch.setattr(config, "SOLO_LOCAL", True)
    monkeypatch.setattr(config, "HOSTS_EXTRA", ())
    client, _ = entorno
    return client


def test_atiende_a_127_y_localhost(local):
    assert local.get("/api/clientes").status_code == 200
    assert local.get("/api/clientes", headers={"host": "localhost:8000"}).status_code == 200
    assert local.get("/api/clientes", headers={"host": "[::1]:8000"}).status_code == 200


def test_rechaza_otro_nombre_de_host(local):
    # DNS rebinding: una página de internet que apunta su dominio a 127.0.0.1.
    r = local.get("/api/clientes", headers={"host": "malo.example.com:8000"})
    assert r.status_code == 400


def test_rechaza_post_desde_una_pagina_de_otro_origen(local):
    r = local.post("/api/mail/pegar", headers={"origin": "https://malo.example.com"})
    assert r.status_code == 403
    r = local.post("/api/mail/pegar", headers={"origin": "null"})
    assert r.status_code == 403


def test_acepta_post_de_la_propia_app_y_de_ng_serve(local):
    body = {"clientes": [], "desde": "01/01/2026"}
    for origen in ("http://127.0.0.1:8765", "http://localhost:4200"):
        assert local.post("/api/controles", json=body, headers={"origin": origen}).status_code == 200
    # Sin Origin (pedidos que no salen de un navegador) también.
    assert local.post("/api/controles", json=body).status_code == 200


def test_en_un_servidor_no_filtra(entorno, monkeypatch):
    monkeypatch.setattr(config, "SOLO_LOCAL", False)
    client, _ = entorno
    assert client.get("/api/clientes", headers={"host": "control.onrender.com"}).status_code == 200
