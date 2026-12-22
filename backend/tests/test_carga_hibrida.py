"""«Subir a Xubio» en dos carriles: la API contra un Xubio de mentira y un bot de mentira."""

from __future__ import annotations

import io
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path

import pandas as pd
import pytest

from backend.app.core import base_xubio, config
from backend.app.core.errors import ConfigInvalida
from backend.app.extraccion.conversor.datos import Item, Lectura
from backend.app.extraccion.conversor.exportar import excel_importacion_varios
from backend.app.services.carga_hibrida import CargaHibrida
from backend.app.xubio_api import SesionXubio
from backend.app.xubio_api.enrutador import API, BOT, clasificar, es_limitacion
from backend.app.xubio_api.lectura import leer_csv_arca, leer_xls, recortar_csv_arca, recortar_xls
from backend.app.xubio_api.tokens import Tokens
from backend.tests.test_xubio_api import VENTA, csv, sesion, xubio  # noqa: F401
from backend.tests.xubio_falso import CLIENT_ID, SECRETO

TIQUE = {"Tipo de Comprobante": "83", "Número Desde": "30"}
DOLARES = {"Moneda": "DOL", "Tipo Cambio": "1000", "Número Desde": "31"}


class BotFalso:
    """Anota lo que se le pide. ``respuesta``: lo que contesta Xubio, o un error que se lanza."""

    def __init__(self, respuesta=None, antes=False):
        self.respuesta = respuesta or {"importado": True, "mensaje": "Importación finalizada"}
        self.antes = antes  # el error salta antes de apretar «Importar»
        self.abiertos = self.cerrados = 0
        self.archivos: list[tuple[str, bytes]] = []

    def __enter__(self):
        self.abiertos += 1
        return self

    def __exit__(self, *exc):
        self.cerrados += 1

    def importar(self, cliente, operacion, ruta, al_importar):
        self.archivos.append((ruta, Path(ruta).read_bytes()))
        if self.antes:
            raise self.respuesta
        al_importar()
        if isinstance(self.respuesta, Exception):
            raise self.respuesta
        return self.respuesta


@pytest.fixture
def subir(xubio, sesion):  # noqa: F811
    xubio.compra()

    def correr(datos: bytes, bot: BotFalso, operacion="Compras", **extra) -> dict:
        carga = CargaHibrida("Acme", operacion, "arca.csv", sesion, lambda: bot,
                             lambda origenes: recortar_csv_arca("arca.csv", datos, origenes), log=lambda m: None, **extra)
        return carga.correr(leer_csv_arca(datos))

    return correr


def estados(r: dict) -> list[tuple[str, str]]:
    return [(c["carril"], c["estado"]) for c in r["comprobantes"]]


# --- clasificar -----------------------------------------------------------------------


@pytest.mark.parametrize("fila, operacion, carril", [
    ({}, "Compras", API),
    ({"Tipo de Comprobante": "3"}, "Compras", API),
    ({"Tipo de Comprobante": "11"}, "Ventas", API),
    ({"Tipo de Comprobante": "99"}, "Compras", API),
    ({"Tipo de Comprobante": "99"}, "Ventas", BOT),
    (TIQUE, "Compras", BOT),
    (DOLARES, "Compras", BOT),
    ({"Tipo de Comprobante": "60"}, "Compras", BOT),
])
def test_clasifica(fila, operacion, carril):
    c, = leer_csv_arca(csv(fila))
    ruta = clasificar(c, operacion)
    assert ruta.carril == carril and bool(ruta.motivo) == (carril == BOT) and not c.problema


def test_los_tiques_se_pueden_pasar_a_la_api(monkeypatch):
    monkeypatch.setattr(config, "SOPORTA_TIQUES_API", True)
    assert clasificar(leer_csv_arca(csv(TIQUE))[0], "Compras").carril == API


def test_que_rechazo_es_una_limitacion():
    assert es_limitacion(400, "Tipo de comprobante no permitido") and es_limitacion(501, "")
    assert not es_limitacion(400, "La fecha es inválida") and not es_limitacion(400, "No admite valores negativos")


# --- los dos carriles ------------------------------------------------------------------


def test_sin_excepciones_el_bot_no_se_abre(subir):
    bot = BotFalso()
    r = subir(csv({}), bot)
    assert r["importado"] is True and estados(r) == [("api", "creado")]
    assert bot.abiertos == 0 and r["resumen"]["bot"]["total"] == 0


def test_las_excepciones_van_al_bot_despues_de_la_api(subir, xubio):  # noqa: F811
    bot = BotFalso()
    datos = csv(TIQUE, {}, DOLARES, {"Imp. Total": "9999,00", "Número Desde": "40"})
    r = subir(datos, bot)
    assert estados(r) == [("bot", "creado"), ("api", "creado"), ("bot", "creado"), ("api", "error")]
    assert (bot.abiertos, bot.cerrados) == (1, 1) and len(xubio.creados) == 1
    # Al bot le llega solo lo suyo, copiado tal cual.
    ruta, contenido = bot.archivos[0]
    assert ruta.endswith("arca.zip") and not Path(ruta).exists()
    with zipfile.ZipFile(io.BytesIO(contenido)) as z:
        lineas = datos.splitlines(keepends=True)
        assert z.read(z.namelist()[0]) == lineas[0] + lineas[1] + lineas[3]
    assert r["resumen"]["api"] == {"total": 2, "exitosos": 1, "ya_estaban": 0, "errores": 1, "sin_confirmar": 0, "pendientes": 0}
    assert r["resumen"]["bot"]["exitosos"] == 2
    assert [x["numero"] for x in r["resumen"]["rechazos"]] == ["A-00004-00000040"]
    assert r["importado"] is None and "2 por el bot" in r["mensaje"]

    guardado = base_xubio.lote(r["lote"])
    assert guardado["estado"] == "terminado" and guardado["resumen"] == r["resumen"]
    assert [e["carril"] for e in guardado["eventos"]] == ["bot", "api", "bot", "api"]
    assert base_xubio.lotes("Acme")[0]["id"] == r["lote"] and not base_xubio.lotes("Otra")


def test_volver_a_subir_no_repite_lo_del_bot(subir):
    subir(csv(TIQUE), BotFalso())
    bot = BotFalso()
    r = subir(csv(TIQUE), bot)
    assert bot.abiertos == 0 and estados(r) == [("bot", "ya_estaba")] and r["comprobantes"][0]["repetible"]
    subir(csv(TIQUE), bot, repetir=True)
    assert bot.abiertos == 1


def test_lo_que_ya_esta_en_xubio_no_va_al_bot(subir, xubio):  # noqa: F811
    xubio.compra(numeroDocumento="A-00004-00000031")
    bot = BotFalso()
    r = subir(csv(DOLARES), bot)
    assert bot.abiertos == 0 and estados(r) == [("bot", "ya_estaba")]


def test_si_se_corta_despues_de_importar_queda_dudoso(subir):
    bot = BotFalso(RuntimeError("se cerró Chrome"))
    r = subir(csv(TIQUE), bot)
    assert estados(r) == [("bot", "dudoso")] and bot.cerrados == 1
    r = subir(csv(TIQUE), bot)
    assert estados(r) == [("bot", "dudoso")] and bot.abiertos == 1


def test_si_falla_antes_de_importar_se_puede_reintentar(subir):
    r = subir(csv(TIQUE), BotFalso(RuntimeError("no entró"), antes=True))
    assert estados(r) == [("bot", "error")] and r["comprobantes"][0]["mensaje"] == "no entró"
    assert estados(subir(csv(TIQUE), BotFalso())) == [("bot", "creado")]


def test_respuesta_dudosa_se_confirma_con_la_api(subir, xubio):  # noqa: F811
    class Bot(BotFalso):
        def importar(self, *args):
            xubio.compra(numeroDocumento="A-00004-00000031")
            return super().importar(*args)

    r = subir(csv(DOLARES, TIQUE), Bot({"importado": None, "mensaje": "con problemas"}))
    assert estados(r) == [("bot", "creado"), ("bot", "dudoso")]


def test_sin_usuario_de_xubio_queda_pendiente(subir, sesion):  # noqa: F811
    def sin_usuario():
        raise ConfigInvalida("falta el usuario")

    datos = csv({}, TIQUE)
    r = CargaHibrida("Acme", "Compras", "a.csv", sesion, sin_usuario, lambda o: ("a.zip", b""), log=lambda m: None).correr(leer_csv_arca(datos))
    assert estados(r) == [("api", "creado"), ("bot", "pendiente")] and r["comprobantes"][1]["mensaje"] == "falta el usuario"
    # Al volver a subir, lo de la API ya está y solo va el pendiente.
    assert estados(subir(datos, BotFalso())) == [("api", "ya_estaba"), ("bot", "creado")]


def test_lo_que_la_api_rechaza_por_no_soportarlo_pasa_al_bot(subir, xubio):  # noqa: F811
    xubio.fallas[("POST", "/comprobanteCompraBean")] = [501, 400]
    r = subir(csv({}, {"Número Desde": "21"}), bot := BotFalso())
    assert estados(r) == [("bot", "creado"), ("api", "error")] and bot.abiertos == 1
    assert "501" in r["comprobantes"][0]["motivo"]


def test_venta_con_numeracion_automatica_va_al_bot(subir, xubio):  # noqa: F811
    xubio.numeracion_automatica = True
    xubio.ventas.append({"transaccionid": 1, "tipo": 1, "fecha": "2026-11-01", "numeroDocumento": "B-00004-00000001",
                         "cliente": {"ID": 9}, "importetotal": 1, "transaccionProductoItems": [{"producto": {"ID": 53}}]})
    assert estados(subir(csv(VENTA), BotFalso(), operacion="Ventas")) == [("bot", "creado")]


def test_el_resumen_dice_a_quien_se_dio_de_alta(subir):
    r = subir(csv({"Nro. Doc. Receptor": "30999999995", "Denominación Receptor": "NUEVO SA"}), BotFalso())
    assert [(x["tipo"], x["nombre"]) for x in r["resumen"]["creados"]] == [("proveedor", "NUEVO SA")]


# --- el archivo del bot ----------------------------------------------------------------


@pytest.mark.parametrize("operacion", ["Compras", "Ventas"])
def test_recorta_el_xls(operacion):
    def lectura(n: int) -> Lectura:
        return Lectura(archivo=f"{n}.pdf", tipo="comprobante", encabezado={
            "tipo": "001 - Factura A", "numero": f"00004-{n:08d}", "fecha": "05/11/2026", "emisor": "UNO SA", "receptor": "UNO SA"},
            items=[Item(descripcion=f"Item {n}", cantidad=1, precio=100.0 * n, importe=100.0 * n, alicuota=21.0)],
            totales={"neto_gravado": 100.0 * n, "iva": 21.0 * n, "total": 121.0 * n})

    xls = excel_importacion_varios([(lectura(n), None, "UNO SA") for n in (1, 2, 3)], operacion)
    todos = leer_xls(xls, operacion)
    assert recortar_xls("x.xls", xls, operacion, {1, 2, 3})[1] is xls
    _, corto = recortar_xls("x.xls", xls, operacion, {1, 3})
    quedaron = leer_xls(corto, operacion)
    assert [c.origen for c in quedaron] == [1, 2]
    for c, original in zip(quedaron, (todos[0], todos[2]), strict=True):
        c.origen = original.origen
        assert c == original
    assert isinstance(pd.read_excel(io.BytesIO(corto), dtype=object)["FECHA"].iloc[0], datetime)


# --- permisos ---------------------------------------------------------------------------


def test_varios_a_la_vez_piden_un_solo_token():
    pedidos = []

    def pedir():
        pedidos.append(1)
        time.sleep(0.05)
        return f"t{len(pedidos)}", time.time() + 3000

    tokens = Tokens()
    hilos = [threading.Thread(target=tokens.obtener, args=("a", pedir)) for _ in range(8)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    assert len(pedidos) == 1
    # Dos pedidos con el mismo token rechazado: se renueva una vez sola.
    assert [tokens.obtener("a", pedir, rechazado="t1") for _ in range(2)] == ["t2", "t2"]
    assert tokens.obtener("b", pedir) == "t3"


def test_el_token_sobrevive_al_reinicio_y_se_guarda_cifrado(entorno, xubio):  # noqa: F811
    def entrar():
        SesionXubio("Acme", "20222222223", CLIENT_ID, SECRETO, tokens=Tokens(guardar=True), cuenta="c1").verificar_empresa()

    entrar()
    entrar()
    assert xubio.tokens == 1
    with base_xubio._conexion() as c:
        assert c.ejecutar("SELECT token FROM xubio_tokens").fetchone()[0].startswith("enc:")
    Tokens(guardar=True).olvidar()
    entrar()
    assert xubio.tokens == 2


def test_token_por_vencer_se_renueva():
    tokens = Tokens()
    tokens.obtener("a", lambda: ("viejo", time.time() - 1))
    assert tokens.obtener("a", lambda: ("nuevo", time.time() + 100)) == "nuevo"


# --- desde la página ----------------------------------------------------------------------


def test_usuario_del_bot_cifrado_y_lotes(cliente_demo):
    assert cliente_demo.put("/api/ajustes/xubio", json={"usuario": "x@estudio.test", "clave": "clave-del-bot"}).status_code == 204
    ajustes = cliente_demo.get("/api/ajustes").json()["xubio"]
    assert ajustes["usuario"] == "x@estudio.test" and ajustes["tiene_clave"] and "clave-del-bot" not in str(ajustes)
    assert "clave-del-bot" not in config.XUBIO_CRED_PATH.read_text(encoding="utf-8")
    assert cliente_demo.get("/api/xubio/lotes").json() == []
    assert cliente_demo.get("/api/xubio/lotes/nada").status_code == 404
