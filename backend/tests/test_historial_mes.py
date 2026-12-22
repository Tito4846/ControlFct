"""El estado por cliente y operación que usa el historial por mes."""

from __future__ import annotations

import json

import pytest

from backend.app.services import ejecuciones as srv


@pytest.fixture(autouse=True)
def _memoria_limpia(entorno):
    _olvidar()
    yield
    _olvidar()


def _olvidar() -> None:
    with srv._lock:
        srv._ejecuciones.clear()
        srv._orden.clear()
        srv._historial_de = None


def _aviso(tipo, operacion, total=0, a_corregir=None, gravedad="corregir", titulo=""):
    return {"tipo": tipo, "gravedad": gravedad, "cliente": "Uno SA", "operacion": operacion, "titulo": titulo,
            "detalle": "", "acciones": [], "total": total, "a_corregir": a_corregir, "comprobantes": [], "hoja": None}


def _control(advertencias=(), hechas=("Ventas", "Compras"), estado="finalizada", **parametros) -> srv.Ejecucion:
    ej = srv.Ejecucion(
        id="c1", usuario="Ana", estado=estado, creada="2026-12-01T10:00:00",
        parametros={"desde": "01/11/2026", "hasta": "30/11/2026", "ventas": True, "compras": True,
                    "pasos": {"arca": True, "xubio": True, "auditoria": True}, "carpeta": "", **parametros},
        clientes=[srv.ClienteEnCurso("Uno SA", [], estado="ok")],
        advertencias=list(advertencias),
        resumenes=[{"cliente": "Uno SA", "operacion": op} for op in hechas],
    )
    return ej


def _por_op(ej):
    return {f["operacion"]: f for f in srv.estado_operaciones(ej)}


def test_cuenta_comprobantes_y_no_los_informativos():
    f = _por_op(_control([
        _aviso("faltante_en_xubio", "Compras", 13, 11),
        _aviso("importe_distinto", "Compras", 6, 3),
        _aviso("tipo_distinto", "Compras", 2),
        _aviso("faltante_en_arca", "Compras", 15, 1),
        _aviso("total_no_cierra", "Ventas", 1, 0, gravedad="info"),
    ]))
    c = f["Compras"]
    assert (c["termino"], c["faltan"], c["corregir"], c["consultar"], c["graves"]) == (True, 11, 4, 1, 0)
    v = f["Ventas"]
    assert (v["faltan"], v["corregir"], v["consultar"], v["graves"]) == (0, 0, 0, 0)


def test_un_paso_que_fallo_cuenta_solo_en_su_operacion():
    f = _por_op(_control([_aviso("paso_error", None, gravedad="grave", titulo="ARCA · Compras: falló")], hechas=("Ventas",)))
    assert (f["Ventas"]["termino"], f["Ventas"]["graves"]) == (True, 0)
    assert (f["Compras"]["termino"], f["Compras"]["graves"]) == (False, 1)
    # El de Xubio trae las dos.
    f = _por_op(_control([_aviso("paso_error", None, gravedad="grave", titulo="Xubio · Ventas y Compras: falló")]))
    assert f["Ventas"]["graves"] == f["Compras"]["graves"] == 1


def test_respeta_el_periodo_propio_y_saltea_lo_que_no_es_control():
    f = srv.estado_operaciones(_control(por_cliente={"Uno SA": {"desde": "01/10/2026", "hasta": "31/10/2026", "ventas": False}}))
    assert [(x["operacion"], x["desde"]) for x in f] == [("Compras", "01/10/2026")]
    assert srv.estado_operaciones(_control(pasos={"arca": True, "xubio": True, "auditoria": False})) == []


def test_marcar_subido_se_guarda_y_se_deshace(entorno):
    client, _ = entorno
    srv._guardar(_control([_aviso("faltante_en_xubio", "Compras", 3, 3)]))
    url = "/api/ejecuciones/c1/clientes/0/subido"
    r = client.post(url, json={"operacion": "Compras", "como": "manual"})
    assert r.status_code == 200, r.text
    _olvidar()  # reinicio
    ops = {o["operacion"]: o for o in client.get("/api/ejecuciones").json()[0]["operaciones"]}
    assert ops["Compras"]["subido"]["como"] == "manual" and ops["Compras"]["faltan"] == 3
    assert ops["Ventas"]["subido"] is None
    assert client.get("/api/ejecuciones/c1").json()["detalle_clientes"][0]["subidos"]["Compras"]["como"] == "manual"

    assert client.post(url, json={"operacion": "Compras", "como": None}).status_code == 200
    guardado = json.loads((srv._carpeta_historial() / "c1.json").read_text(encoding="utf-8"))
    assert guardado["clientes"][0]["subidos"] == {}


def test_marcar_subido_rechaza_lo_que_no_corresponde(entorno):
    client, _ = entorno
    srv._guardar(_control(ventas=False))
    url = "/api/ejecuciones/c1/clientes/{}/subido"
    assert client.post(url.format(5), json={"operacion": "Compras", "como": "manual"}).status_code == 404
    assert client.post(url.format(0), json={"operacion": "Ventas", "como": "manual"}).status_code == 422
    assert client.post(url.format(0), json={"operacion": "Compras", "como": "otro"}).status_code == 422
    with pytest.raises(srv.ErrorEjecucion):
        srv.marcar_subido(_control(estado="en_curso"), 0, "Compras", "manual")
