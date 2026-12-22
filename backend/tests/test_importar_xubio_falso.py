"""El bot de «Subir a Xubio» contra una copia falsa de la pantalla de Xubio.

NUNCA entra a Xubio: Chrome corre oculto y cada pedido lo contesta esta prueba
(`page.route`), con una página que imita el camino «Compras > Comprobantes de
Compra > Acciones > Importar > Desde Mis Comprobantes (ARCA)» y el iframe de la
importación. Sirve para ver que el bot aprieta «Importar», acepta la
confirmación y lee el resultado. Si esta PC no tiene Chrome, se saltea.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from backend.app.bots import xubio

PRINCIPAL = """<!doctype html><html><meta charset="utf-8"><body>
<nav><a href="#" id="menu">Compras</a></nav>
<div id="sub" hidden><a href="#" id="listado">Comprobantes de Compra</a></div>
<div id="pantalla" hidden>
  <button id="acciones">Acciones</button>
  <div id="acc" hidden><a href="#" id="importar">Importar</a>
    <ul id="opciones" hidden><li id="desde">Desde Mis Comprobantes (ARCA)</li></ul></div>
  <div id="lugar"></div>
</div>
<script>
  menu.onclick = () => { sub.hidden = false; };
  listado.onclick = () => { pantalla.hidden = false; };
  acciones.onclick = () => { acc.hidden = false; };
  importar.onclick = () => { opciones.hidden = false; };
  desde.onclick = () => {
    lugar.innerHTML = '<iframe src="https://app.xubio.test/importacion-csv-afip/1" style="width:600px;height:400px"></iframe>';
  };
</script></body></html>"""

# Como la pantalla real (2026-12-21): abre el formulario, al rato lo cambia por la
# última importación, y «Nueva Importación» trae otro vacío. RESULTADO lo reemplaza
# cada prueba: un cartel, o «TABLA:estado,estado» para la tabla del final.
IFRAME = """<!doctype html><html><meta charset="utf-8"><body><div id="app"></div>
<div id="modal" role="dialog" hidden>¿Desea importar los comprobantes? <button id="si">Aceptar</button></div>
<div id="res" class="alert" hidden></div>
<script>
  const tabla = (estados) => `<h5 class="nroProgreso">${estados.length} / ${estados.length}</h5><h6>Importación finalizada</h6>
    <button id="nueva">Nueva Importación</button>` + estados.map((e, i) => `<div class="ag-row">
    <div col-id="numerodocumento">FC A-${i}</div><div col-id="estado"><span>${e}</span><br>icono</div></div>`).join('');
  const mostrar = (estados) => { app.innerHTML = tabla(estados); nueva.onclick = () => { history.pushState({}, '', '/importacion-csv-afip/-1'); formulario(); }; };
  function formulario() {
    app.innerHTML = `<input type="file" id="archivo"><span class="filename"></span>
      <label id="rotulo">Asignación de producto</label>
      <div role="combobox" id="asignacion" aria-labelledby="rotulo" aria-expanded="false">Producto genérico</div>
      <div id="ops" role="listbox" hidden><div role="option">Producto genérico</div><div role="option">Producto más usado</div></div>
      <button id="importar" disabled>Importar</button>`;
    archivo.onchange = () => { app.querySelector('.filename').textContent = archivo.files[0].name; importar.disabled = false; };
    asignacion.onclick = () => { ops.hidden = false; asignacion.setAttribute('aria-expanded', 'true'); };
    for (const o of ops.children) o.onclick = () => { asignacion.textContent = o.textContent; ops.hidden = true; asignacion.setAttribute('aria-expanded', 'false'); };
    importar.onclick = () => { modal.hidden = false; };
  }
  si.onclick = () => {
    modal.hidden = true;
    const r = 'RESULTADO';
    setTimeout(() => { if (r.startsWith('TABLA:')) mostrar(r.slice(6).split(',')); else { res.textContent = r; res.hidden = false; } }, 400);
  };
  formulario();
  setTimeout(() => mostrar(['Exitosa']), 1000);
</script></body></html>"""


def _servir(page, resultado: str) -> None:
    def contestar(route):
        url = route.request.url
        if "importacion-csv-afip" in url:
            route.fulfill(status=200, content_type="text/html", body=IFRAME.replace("RESULTADO", resultado))
        elif url.startswith("https://xubio.test/"):
            route.fulfill(status=200, content_type="text/html", body=PRINCIPAL)
        else:
            route.abort()  # nada sale a internet

    page.route("**/*", contestar)


@pytest.fixture
def pagina():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(channel="chrome", headless=True)
        except Exception as exc:
            pytest.skip(f"Sin Chrome para la prueba: {exc}")
        page = browser.new_page()
        yield page
        browser.close()


def _zip(tmp_path: Path) -> str:
    ruta = tmp_path / "Mis Comprobantes Compras - Acme - 10-26.zip"
    with zipfile.ZipFile(ruta, "w") as z:
        z.writestr("Mis Comprobantes Compras - Acme - 10-26.csv", "x")
    return str(ruta)


def test_aprieta_importar_confirma_y_lee_el_resultado(pagina, tmp_path):
    _servir(pagina, "Se importaron 2 comprobantes correctamente.")
    pagina.goto("https://xubio.test/NXV/")
    registro: list[str] = []
    r = xubio.importar_arca(pagina, "Compras", _zip(tmp_path), log=registro.append, espera_ms=15_000)
    assert r["archivo_cargado"] and r["boton_importar_habilitado"]
    assert r["importado"] is True
    assert r["mensaje"] == "Se importaron 2 comprobantes correctamente."
    assert any("pidió confirmar" in linea for linea in registro)
    marco = pagina.frame_locator("iframe")
    assert marco.locator("#asignacion").inner_text() == "Producto más usado"


@pytest.mark.parametrize("estados,importado", [("Exitosa,Exitosa", True), ("Exitosa,Fallida", None), ("Fallida", False)])
def test_lee_la_tabla_del_final(pagina, tmp_path, estados, importado):
    """El archivo va en «Nueva Importación», no en la pantalla de la importación anterior."""
    _servir(pagina, f"TABLA:{estados}")
    pagina.goto("https://xubio.test/NXV/")
    registro: list[str] = []
    r = xubio.importar_arca(pagina, "Compras", _zip(tmp_path), log=registro.append, espera_ms=15_000)
    assert r["importado"] is importado and "Importación finalizada" in r["mensaje"]
    assert any("Nueva Importación" in linea for linea in registro)


def test_sin_producto_mas_usado_no_importa(pagina, tmp_path, monkeypatch):
    monkeypatch.setattr(xubio, "ESPERA_ASIGNACION_S", 1)
    monkeypatch.setitem(globals(), "IFRAME", IFRAME.replace("Producto más usado", "Otro"))
    _servir(pagina, "Se importaron 2 comprobantes correctamente.")
    pagina.goto("https://xubio.test/NXV/")
    r = xubio.importar_arca(pagina, "Compras", _zip(tmp_path), log=lambda _: None, espera_ms=4_000)
    assert r["importado"] is False and "Producto más usado" in r["mensaje"]


def test_si_xubio_da_error_lo_dice(pagina, tmp_path):
    _servir(pagina, "Error: el archivo tiene comprobantes que ya existen.")
    pagina.goto("https://xubio.test/NXV/")
    r = xubio.importar_arca(pagina, "Compras", _zip(tmp_path), log=lambda _: None, espera_ms=15_000)
    assert r["importado"] is False and "ya existen" in r["mensaje"]


def test_respuesta_desconocida_no_se_da_por_buena(pagina, tmp_path):
    _servir(pagina, "Procesando lote 4471")
    pagina.goto("https://xubio.test/NXV/")
    r = xubio.importar_arca(pagina, "Compras", _zip(tmp_path), log=lambda _: None, espera_ms=4_000)
    assert r["importado"] is None and r["mensaje"] == "Procesando lote 4471"
