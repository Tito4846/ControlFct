"""Con más de unos 500 comprobantes ARCA no muestra «Excel»: el período se pide en tramos."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest
from openpyxl import Workbook

from backend.app.bots.arca import SesionArca
from backend.app.core.errors import TimeoutDescarga


class _Servicio:
    """Mis Comprobantes: `por_dia` comprobantes por día y el botón «Excel» solo hasta `tope`."""

    url = "https://fes.afip.gob.ar/mcmp/jsp/comprobantesEmitidos.do"

    def __init__(self, por_dia: dict[str, int], tope: int = 500) -> None:
        self.por_dia, self.tope, self.rango = por_dia, tope, ""
        self.first = self
        self.value = self
        self.suggested_filename = "Mis Comprobantes Emitidos.xlsx"

    def _dias(self) -> list[str]:
        desde, hasta = (datetime.strptime(f, "%d/%m/%Y") for f in self.rango.split(" - "))
        return [(desde + timedelta(days=i)).strftime("%d/%m/%Y") for i in range((hasta - desde).days + 1)]

    def locator(self, *_):
        return self

    def count(self) -> int:
        return 0

    def click(self, *_, **__) -> None:
        pass

    scroll_into_view_if_needed = wait_for_timeout = wait_for_load_state = click

    def content(self) -> str:
        return "<html></html>"

    def wait_for_selector(self, selector: str, **_):
        if "excel" in selector and sum(self.por_dia.get(d, 0) for d in self._dias()) > self.tope:
            raise RuntimeError("Timeout 30000ms exceeded")
        return self

    @contextmanager
    def expect_download(self, **_):
        yield self

    def save_as(self, ruta: str) -> None:
        wb = Workbook()
        wb.active.append(["Mis Comprobantes Emitidos"])
        wb.active.append(["Fecha", "Tipo", "Número Desde"])
        for dia in self._dias():
            for n in range(self.por_dia.get(dia, 0)):
                wb.active.append([dia, "1 - Factura A", n])
        wb.save(ruta)


def _sesion(monkeypatch) -> tuple[SesionArca, list[str]]:
    pedidos: list[str] = []
    sesion = SesionArca("20111111112", "x", log=lambda _m: None)

    def escribir(servicio, _caja, rango):
        servicio.rango = rango
        pedidos.append(rango)

    monkeypatch.setattr(sesion, "_apretar_tipo", lambda *_: None)
    monkeypatch.setattr(sesion, "_escribir_rango", escribir)
    monkeypatch.setattr(sesion, "_es_sesion_vencida", lambda _p: False)
    return sesion, pedidos


def test_sigue_partiendo_por_debajo_de_15_dias(monkeypatch, tmp_path: Path):
    sesion, pedidos = _sesion(monkeypatch)
    por_dia = {f"{d:02d}/04/2026": (30 if d <= 15 else 35) for d in range(1, 31)}  # 450 + 525

    resultado = sesion.descargar(_Servicio(por_dia), "Emitidos", "01/04/2026", "30/04/2026", "CLIENTE", str(tmp_path))

    assert pedidos == [
        "01/04/2026 - 30/04/2026", "01/04/2026 - 15/04/2026", "16/04/2026 - 30/04/2026",
        "16/04/2026 - 23/04/2026", "24/04/2026 - 30/04/2026",
    ]
    # Están todos, una sola vez, y no quedan archivos parciales.
    tabla = pd.read_excel(resultado.archivos[0], skiprows=1)
    assert tabla["Fecha"].value_counts().to_dict() == por_dia
    assert [f.name for f in tmp_path.iterdir()] == [Path(resultado.archivos[0]).name]


def test_si_no_entrega_ni_un_dia_corta_con_un_error_claro(monkeypatch, tmp_path: Path):
    sesion, pedidos = _sesion(monkeypatch)
    with pytest.raises(TimeoutDescarga, match="del 01/04/2026, ni pidiendo ese día solo"):
        sesion.descargar(_Servicio({"01/04/2026": 1}, tope=0), "Emitidos", "01/04/2026", "30/04/2026", "C", str(tmp_path))
    assert pedidos[-1] == "01/04/2026 - 01/04/2026" and len(pedidos) == 6


def test_un_anio_con_muchos_comprobantes_no_vuelve_a_pedir_todo_lo_que_falta(monkeypatch, tmp_path: Path):
    """Un monotributista con ~20 por día: tras achicar, los tramos siguen de un largo parecido."""
    sesion, pedidos = _sesion(monkeypatch)
    inicio = datetime(2025, 1, 1)
    por_dia = {(inicio + timedelta(days=i)).strftime("%d/%m/%Y"): 20 for i in range(365)}

    resultado = sesion.descargar(_Servicio(por_dia), "Emitidos", "01/01/2025", "31/12/2025", "CLIENTE", str(tmp_path))

    tabla = pd.read_excel(resultado.archivos[0], skiprows=1)
    assert tabla["Fecha"].value_counts().to_dict() == por_dia
    assert len(pedidos) < 45


def test_con_resultados_y_sin_excel_no_espera_el_tiempo_entero():
    from backend.app.bots import arca
    from backend.app.core import config

    esperas: list[int] = []

    class Resultados:
        def wait_for_selector(self, selector, *, timeout, **_):
            if selector == arca.BOTON_EXCEL:
                esperas.append(timeout)
                raise RuntimeError("Timeout")
            return self

    sesion = SesionArca("20111111112", "x", log=lambda _m: None)
    for dias in (30, 1):
        with pytest.raises(arca.DemasiadosComprobantes):
            sesion._esperar_excel(Resultados(), dias)
    assert esperas == [arca.ESPERA_EXCEL_MS, config.PLAYWRIGHT_ESPERA_MS]


def test_perfil_que_no_esta_no_se_reintenta_y_manda_a_corregir_el_ingreso():
    from backend.app.core.errors import PerfilNoEncontrado
    from backend.app.services.ejecuciones import _NO_SE_REINTENTA, Paso, _acciones_de_paso

    assert issubclass(PerfilNoEncontrado, _NO_SE_REINTENTA)
    paso = Paso(id="arca_ventas", etiqueta="ARCA · Ventas", estado="error",
                mensaje="ARCA no muestra el CUIT 20-11111111-2 entre los perfiles del CUIT de ingreso.")
    assert _acciones_de_paso(paso)[1] == ["Corregir clave de ARCA"]
