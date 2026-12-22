"""Aviso de versión nueva y actualización desde la app (GitHub Releases)."""

from __future__ import annotations

import hashlib
import io
import threading
import time

import pytest

from backend.app.services import actualizacion as act

URL = f"https://github.com/{act.REPO}/releases/download/1.5.0/{act.ASSET}"


@pytest.fixture(autouse=True)
def _limpio(monkeypatch):
    monkeypatch.setattr(act, "_cache", None)
    monkeypatch.setattr(act, "_estado", {"estado": "inactivo", "porcentaje": 0, "mensaje": ""})
    monkeypatch.setattr(act, "VERSION", "1.4.1")


CONTENIDO = b"MZ" + b"x" * 5000
SHA = hashlib.sha256(CONTENIDO).hexdigest()


def _release(monkeypatch, ultima: str = "1.5.0", descarga: str | None = URL, sha256: str = SHA) -> None:
    monkeypatch.setattr(act, "_ultimo_release", lambda: {
        "ultima": ultima, "notas": "- Algo nuevo", "publicada": "2026-12-01T10:00:00Z",
        "pagina": "https://github.com/x", "descarga": descarga, "tamano": 1234, "sha256": sha256,
    })


def test_compara_versiones_por_numero():
    assert act.es_mas_nueva("1.4.10", "1.4.9")
    assert act.es_mas_nueva("v1.5", "1.4.1")
    assert not act.es_mas_nueva("1.4.1", "1.4.1")
    assert not act.es_mas_nueva("1.4.0", "1.4.1")
    assert not act.es_mas_nueva("1.5.0", "dev")


def test_avisa_si_hay_una_mas_nueva(monkeypatch):
    _release(monkeypatch)
    info = act.buscar()
    assert info["hay_nueva"] and info["ultima"] == "1.5.0" and info["actual"] == "1.4.1"
    assert info["notas"] == "- Algo nuevo"


def test_sin_internet_no_avisa_nada(monkeypatch):
    def falla():
        raise OSError("sin conexión")

    monkeypatch.setattr(act, "_ultimo_release", falla)
    assert act.buscar()["hay_nueva"] is False


def test_sin_el_instalador_en_el_release_no_avisa(monkeypatch):
    _release(monkeypatch, descarga=None)
    assert act.buscar()["hay_nueva"] is False


def test_solo_baja_de_los_releases_del_repo():
    assert act._url_valida(URL)
    assert not act._url_valida("https://otro.com/ControlFCT-Setup.exe")
    assert not act._url_valida(f"https://github.com/otro/repo/releases/download/1/{act.ASSET}")


def test_no_instala_fuera_de_la_app_ni_con_un_control_corriendo(monkeypatch):
    _release(monkeypatch)
    monkeypatch.setattr(act, "puede_instalar", lambda: False)
    with pytest.raises(act.ErrorActualizacion):
        act.instalar(hay_control_corriendo=False)
    monkeypatch.setattr(act, "puede_instalar", lambda: True)
    with pytest.raises(act.ErrorActualizacion, match="control corriendo"):
        act.instalar(hay_control_corriendo=True)


def _descarga_falsa(monkeypatch, contenido: bytes = CONTENIDO):
    class _Respuesta(io.BytesIO):
        headers = {"Content-Length": str(len(contenido))}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.close()

    lanzados: list = []
    monkeypatch.setattr(act, "_pedir", lambda url, tiempo=8: _Respuesta(contenido))
    monkeypatch.setattr(act.subprocess, "Popen", lambda args, **k: lanzados.append(args))
    monkeypatch.setattr(act.time, "sleep", lambda s: None)
    return lanzados


def _esperar_fin():
    limite = time.monotonic() + 5
    while act.estado()["estado"] == "bajando" and time.monotonic() < limite:
        threading.Event().wait(0.01)


def test_lee_la_huella_que_publica_github():
    assert act._sha256_de("sha256:" + "AB" * 32) == "ab" * 32
    assert act._sha256_de(None) == ""
    assert act._sha256_de("md5:abc") == ""
    assert act._sha256_de("sha256:corto") == ""


def test_sin_huella_no_instala(monkeypatch):
    _release(monkeypatch, sha256="")
    monkeypatch.setattr(act, "puede_instalar", lambda: True)
    with pytest.raises(act.ErrorActualizacion, match="SHA-256"):
        act.instalar(hay_control_corriendo=False)


def test_no_ejecuta_un_instalador_que_no_coincide_con_la_huella(monkeypatch):
    _release(monkeypatch, sha256="0" * 64)
    monkeypatch.setattr(act, "puede_instalar", lambda: True)
    lanzados = _descarga_falsa(monkeypatch)
    cerrada: list = []
    act.instalar(hay_control_corriendo=False, salir=lambda: cerrada.append(True))
    _esperar_fin()
    assert act.estado()["estado"] == "error"
    assert "SHA-256" in act.estado()["mensaje"]
    assert not lanzados and not cerrada


def test_baja_ejecuta_el_instalador_en_silencio_y_cierra_la_app(monkeypatch):
    _release(monkeypatch)
    monkeypatch.setattr(act, "puede_instalar", lambda: True)
    contenido = CONTENIDO

    class _Respuesta(io.BytesIO):
        headers = {"Content-Length": str(len(contenido))}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.close()

    pedidos, lanzados, cerrada = [], [], []
    monkeypatch.setattr(act, "_pedir", lambda url, tiempo=8: pedidos.append(url) or _Respuesta(contenido))
    monkeypatch.setattr(act.subprocess, "Popen", lambda args, **k: lanzados.append(args))
    monkeypatch.setattr(act.time, "sleep", lambda s: None)

    act.instalar(hay_control_corriendo=False, salir=lambda: cerrada.append(True))
    limite = time.monotonic() + 5
    while not cerrada and time.monotonic() < limite:
        threading.Event().wait(0.01)
    assert pedidos == [URL]
    assert cerrada == [True]
    assert lanzados and lanzados[0][0].endswith(act.ASSET) and "/SILENT" in lanzados[0]
    assert act.estado()["estado"] == "instalando"
