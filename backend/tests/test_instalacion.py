"""La ayuda del «?» sale una vez por instalación: el instalador deja la fecha y hora."""

from __future__ import annotations

import sys

from backend.app import version


def test_desde_el_codigo_no_hay_instalacion(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert version.instalacion() is None


def test_la_app_instalada_lee_la_marca_del_instalador(monkeypatch, tmp_path):
    exe = tmp_path / "ControlFCT.exe"
    exe.write_bytes(b"")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    assert version.instalacion() is None  # sin instalacion.ini (copiada a mano)
    (tmp_path / "instalacion.ini").write_text("[Instalacion]\nMomento=20261201163655\n", encoding="utf-8")
    assert version.instalacion() == "20261201163655"
