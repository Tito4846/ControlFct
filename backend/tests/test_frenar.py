"""Frenar un control y reanudarlo: lo hecho no se repite y lo que falta se hace."""

from __future__ import annotations

import threading
import time

import pytest

from backend.app.services import ejecuciones as srv

from .test_web import _GestorFalso, _SesionArcaFalsa, _SesionXubioFalsa, sin_pausa, usar_xubio  # noqa: F401

NOMBRES = ["Uno", "Dos", "Tres", "Cuatro", "Cinco"]


@pytest.fixture(autouse=True)
def _historial_limpio():
    yield
    _olvidar()


def _olvidar() -> None:
    """Como si la app se cerrara: queda solo lo que está en el disco."""
    with srv._lock:
        srv._ejecuciones.clear()
        srv._orden.clear()
        srv._historial_de = None


@pytest.fixture
def control(cliente_demo, sin_pausa, tmp_path, monkeypatch):
    """Un control de cinco clientes con bots falsos. `bajados`: qué cliente hizo Xubio;
    `en_el_medio(nombre)` corre adentro de ese paso."""

    class Control:
        client = cliente_demo
        bajados: list[str] = []
        arca: list[str] = []
        auditados: list[tuple[str, str]] = []
        en_el_medio = staticmethod(lambda nombre: None)

    c = Control()
    c.bajados, c.arca, c.auditados = [], [], []

    class _Xubio(_SesionXubioFalsa):
        def descargar(self, cliente, *a, **k):
            c.bajados.append(cliente)
            c.en_el_medio(cliente)
            return super().descargar(cliente, *a, **k)

    class _Arca(_SesionArcaFalsa):
        def descargar(self, pagina, tipo, desde, hasta, cliente, *a, **k):
            c.arca.append(cliente)
            return super().descargar(pagina, tipo, desde, hasta, cliente, *a, **k)

    class _Gestor(_GestorFalso):
        def arca(self, cuit_login, clave):
            return _Arca()

    def _cruce(cliente, operacion, *a, **k):
        c.auditados.append((cliente, operacion))
        return {"ok": True}

    monkeypatch.setattr(srv, "GestorSesiones", _Gestor)
    usar_xubio(monkeypatch, _Xubio)
    monkeypatch.setattr(srv, "procesar_cruce", _cruce)
    for n in NOMBRES:
        r = cliente_demo.post("/api/clientes", json=_cliente(n))
        assert r.status_code < 300, r.text

    def iniciar(nombres=NOMBRES, **pasos):
        r = cliente_demo.post(
            "/api/ejecuciones",
            json={
                "clientes": list(nombres),
                "desde": "01/03/2025",
                "hasta": "31/03/2025",
                "ventas": True,
                "compras": False,
                "pasos": {"arca": False, "xubio": True, "auditoria": True, **pasos},
                "carpeta": str(tmp_path / "salidas"),
            },
        )
        assert r.status_code == 201, r.text
        return r.json()["id"]

    c.iniciar = iniciar
    c.post = lambda id_, que: cliente_demo.post(f"/api/ejecuciones/{id_}/{que}")
    c.ver = lambda id_: cliente_demo.get(f"/api/ejecuciones/{id_}").json()

    def esperar(id_, *estados):
        limite = time.monotonic() + 15
        while time.monotonic() < limite:
            d = c.ver(id_)
            if d["estado"] in (estados or srv.ESTADOS_FINALES):
                return d
            time.sleep(0.02)
        pytest.fail(f"quedó en {d['estado']}: {[x['texto'] for x in d['log'][-5:]]}")

    c.esperar = esperar

    def frenar_en(nombre, que="frenar"):
        """El pedido llega mientras el bot está en ese cliente."""
        def en_el_medio(n):
            if n == nombre:
                c.en_el_medio = lambda _n: None
                assert c.post(srv.activa().id, que).status_code == 200
        c.en_el_medio = en_el_medio

    c.frenar_en = frenar_en
    return c


def _cliente(nombre: str) -> dict:
    arca = {"cuit_login": "20111111112", "clave": "secreto", "cuit_representado": "20222222223"}
    return {"nombre": nombre, "arca": arca, "xubio": {"client_id": f"app-{nombre}", "secret_id": "secreto-xubio"}}


def _estados(detalle: dict) -> list[str]:
    return [c["estado"] for c in detalle["detalle_clientes"]]


def test_frena_y_al_reanudar_sigue_solo_con_lo_que_falta(control):
    control.frenar_en("Tres")
    id_ = control.iniciar()
    d = control.esperar(id_)
    assert d["estado"] == "frenada" and d["frenar_pedido"] is False
    assert control.bajados == ["Uno", "Dos", "Tres"]
    # El tercero terminó el paso en curso y le quedó la auditoría.
    assert _estados(d) == ["ok", "ok", "pendiente", "pendiente", "pendiente"]
    assert d["totales"] == {"ok": 2, "con_errores": 0, "pendientes": 3}
    assert srv.activa() is None

    assert control.post(id_, "reanudar").status_code == 200
    d = control.esperar(id_)
    assert d["estado"] == "finalizada" and _estados(d) == ["ok"] * 5
    # Nadie se bajó ni se auditó dos veces.
    assert control.bajados == NOMBRES
    assert [n for n, _ in control.auditados] == NOMBRES


def test_se_puede_frenar_y_reanudar_mas_de_una_vez(control):
    control.frenar_en("Dos")
    id_ = control.iniciar()
    control.esperar(id_, "frenada")
    control.frenar_en("Cuatro")
    control.post(id_, "reanudar")
    control.esperar(id_, "frenada")
    control.post(id_, "reanudar")
    assert control.esperar(id_)["estado"] == "finalizada"
    assert control.bajados == NOMBRES


def test_el_cliente_que_quedo_por_la_mitad_usa_la_misma_carpeta(control):
    control.frenar_en("Uno")
    id_ = control.iniciar(["Uno", "Dos"], arca=True)
    antes = control.esperar(id_, "frenada")["detalle_clientes"][0]
    assert antes["archivos"]
    control.post(id_, "reanudar")
    despues = control.esperar(id_, "finalizada")["detalle_clientes"][0]
    assert despues["carpeta"] == antes["carpeta"]
    assert {a["nombre"] for a in antes["archivos"]} <= {a["nombre"] for a in despues["archivos"]}
    assert control.bajados == ["Uno", "Dos"] and control.arca == ["Uno", "Dos"]


def test_si_borraron_los_archivos_ese_cliente_se_hace_de_nuevo(control):
    from pathlib import Path

    control.frenar_en("Uno")
    id_ = control.iniciar(["Uno", "Dos"])
    uno = control.esperar(id_, "frenada")["detalle_clientes"][0]
    for a in uno["archivos"]:
        (Path(uno["carpeta"]) / a["nombre"]).unlink()
    control.post(id_, "reanudar")
    assert _estados(control.esperar(id_, "finalizada")) == ["ok", "ok"]
    assert control.bajados == ["Uno", "Uno", "Dos"]


def test_frenar_en_la_pausa_entre_clientes_no_espera(control, monkeypatch):
    monkeypatch.setattr(srv.config, "PAUSA_ENTRE_CLIENTES_S", 60)
    id_ = control.iniciar(["Uno", "Dos"])
    control.esperar(id_, "esperando")
    r = control.client.post(f"/api/ejecuciones/{id_}/respuesta", json={"accion": "frenar"})
    assert r.status_code == 200
    d = control.esperar(id_, "frenada")
    assert _estados(d) == ["ok", "pendiente"] and d["pausa"] is None


def test_se_reanuda_despues_de_cerrar_la_app(control):
    control.frenar_en("Uno")
    id_ = control.iniciar(["Uno", "Dos"])
    control.esperar(id_, "frenada")
    srv._ejecuciones[id_]._hilo.join(5)
    _olvidar()
    assert control.ver(id_)["estado"] == "frenada"
    r = control.post(id_, "reanudar")
    assert r.status_code == 200, r.text
    assert control.esperar(id_)["estado"] == "finalizada"
    assert control.bajados == ["Uno", "Dos"]


def test_la_clave_no_queda_en_el_disco(control):
    control.frenar_en("Uno")
    id_ = control.iniciar(["Uno", "Dos"])
    control.esperar(id_, "frenada")
    srv._ejecuciones[id_]._hilo.join(5)
    texto = (srv._carpeta_historial() / f"{id_}.json").read_text(encoding="utf-8")
    assert "secreto-xubio" not in texto and '"frenada"' in texto


def test_un_libro_que_fallo_antes_de_frenar_no_se_audita_vacio(control):
    """Xubio no pudo bajar Ventas: al reanudar no se cruza contra un libro que no está."""
    control.frenar_en("Uno")
    id_ = control.iniciar(["Uno", "Dos"])
    control.esperar(id_, "frenada")
    srv._ejecuciones[id_].clientes[0].xubio_fallidos = ["Ventas"]
    control.post(id_, "reanudar")
    d = control.esperar(id_, "finalizada")
    auditoria = next(p for p in d["detalle_clientes"][0]["pasos"] if p["id"] == "auditoria_ventas")
    assert auditoria["estado"] == "omitido" and "Xubio" in auditoria["mensaje"]
    assert [n for n, _ in control.auditados] == ["Dos"]


def test_no_se_reanuda_con_otro_control_corriendo(control):
    control.frenar_en("Uno")
    frenado = control.iniciar(["Uno", "Dos"])
    control.esperar(frenado, "frenada")
    sigue = threading.Event()
    control.en_el_medio = lambda _n: sigue.wait(10)
    # Con uno frenado se puede empezar otro.
    otro = control.iniciar(["Tres"])
    try:
        assert control.post(frenado, "reanudar").status_code == 409
    finally:
        sigue.set()
    assert control.esperar(otro)["estado"] == "finalizada"
    control.en_el_medio = lambda _n: None
    assert control.post(frenado, "reanudar").status_code == 200
    assert control.esperar(frenado)["estado"] == "finalizada"


def test_frenar_o_reanudar_cuando_no_corresponde(control):
    id_ = control.iniciar(["Uno"])
    assert control.esperar(id_)["estado"] == "finalizada"
    assert control.post(id_, "frenar").status_code == 409
    assert control.post(id_, "reanudar").status_code == 409


def test_cancelar_gana_si_ya_se_habia_pedido_frenar(control):
    def en_el_medio(_n):
        id_ = srv.activa().id
        control.post(id_, "frenar")
        control.post(id_, "cancelar")
    control.en_el_medio = en_el_medio
    d = control.esperar(control.iniciar(["Uno", "Dos"]))
    assert d["estado"] == "cancelada" and _estados(d) == ["cancelado", "cancelado"]


def test_frenar_mientras_espera_para_reintentar(control, monkeypatch):
    """Todo hecho, con una falla por volver a probar: se frena y al reanudar se prueba."""
    monkeypatch.setattr(srv.config, "REINTENTO_ESPERA_S", 30)
    veces = []

    def falla_una_vez(_n):
        veces.append(1)
        if len(veces) == 1:
            raise TimeoutError("Timeout 30000ms exceeded.")

    control.en_el_medio = falla_una_vez
    id_ = control.iniciar(["Uno"])
    limite = time.monotonic() + 10
    while not any("[REINTENTO]" in x["texto"] for x in control.ver(id_)["log"]) and time.monotonic() < limite:
        time.sleep(0.02)
    control.post(id_, "frenar")
    assert _estados(control.esperar(id_, "frenada")) == ["con_errores"]
    monkeypatch.setattr(srv.config, "REINTENTO_ESPERA_S", 0)
    control.post(id_, "reanudar")
    d = control.esperar(id_)
    assert d["estado"] == "finalizada" and _estados(d) == ["ok"]
    assert not [a for a in d["advertencias"] if a["tipo"] == "paso_error"]
