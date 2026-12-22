"""«Subir a Xubio»: lo que se controla del archivo antes de llamar a la API.

La carga en sí se prueba contra un Xubio falso en `test_xubio_api.py`.
"""

import base64
import io
import zipfile

import pytest

from backend.app.auditor.csv_arca import PREFIJO_CSV
from backend.app.services import importacion_xubio as srv


def _zip(*nombres: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        for n in nombres:
            z.writestr(n, f"contenido {n}")
    return buffer.getvalue()


def test_toma_solo_el_csv_de_la_operacion():
    datos = _zip(f"{PREFIJO_CSV} Ventas - Acme - 03-25.csv", f"{PREFIJO_CSV} Compras - Acme - 03-25.csv")
    nombre, contenido = srv.csv_de_operacion(datos, "Compras")
    assert nombre == f"{PREFIJO_CSV} Compras - Acme - 03-25.csv"
    assert contenido == f"contenido {nombre}".encode()


def test_sin_csv_de_la_operacion_avisa():
    with pytest.raises(srv.ErrorImportacion, match="no tiene el CSV de Ventas"):
        srv.csv_de_operacion(_zip(f"{PREFIJO_CSV} Compras - Acme.csv"), "Ventas")


def test_endpoint_rechaza_cliente_desconocido(cliente_demo):
    r = cliente_demo.post("/api/convertir-aux/xubio", json={
        "cliente": "No existe", "operacion": "Compras",
        "zip": base64.b64encode(_zip(f"{PREFIJO_CSV} Compras - X.csv")).decode(),
    })
    assert r.status_code == 404 and "no está en Clientes" in r.json()["detail"]["mensaje"]


class _Clientes:
    def listar_publico(self):
        return {"Acme": {}}


def test_subir_excel_pide_el_del_conversor(entorno):
    with pytest.raises(srv.ErrorImportacion, match="no es el .xls del Conversor"):
        srv.subir_excel("Acme", "Compras", "x.xlsx", b"PK\x03\x04", _Clientes(), None)
    with pytest.raises(srv.ErrorImportacion, match="no está en Clientes"):
        srv.subir_excel("Otra", "Compras", "x.xls", bytes.fromhex("D0CF11E0") + b"resto", _Clientes(), None)
