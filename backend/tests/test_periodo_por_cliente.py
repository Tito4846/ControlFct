"""Varios clientes en un control, cada uno con su período y sus operaciones."""

from __future__ import annotations

import time
from pathlib import Path

from backend.app.services import ejecuciones as srv

from .test_libro_propio import _ArcaFalsa


class _Gestor:
    """ARCA anota qué período y operación pidió cada cliente; sin Xubio."""

    pedidos: list[tuple[str, str, str, str]] = []

    def __init__(self, log=print):
        pass

    def arca(self, cuit_login, clave):
        pedidos = self.pedidos

        class _Arca(_ArcaFalsa):
            def descargar(self, servicio, tipo, desde, hasta, cliente, carpeta, **kwargs):
                pedidos.append((cliente, tipo, desde, hasta))
                return super().descargar(servicio, tipo, desde, hasta, cliente, carpeta, **kwargs)

        return _Arca()

    def cerrar(self):
        pass


def _alta(client, nombre: str, cuit: str) -> None:
    r = client.post("/api/clientes", json={
        "nombre": nombre, "arca": {"cuit_login": "20111111112", "clave": "secreto", "cuit_representado": cuit},
    })
    assert r.status_code == 201, r.text


def test_cada_cliente_corre_con_su_periodo_y_sus_operaciones(entorno, tmp_path, monkeypatch):
    client, _ = entorno
    from backend.app.core import config

    monkeypatch.setattr(config, "PAUSA_ENTRE_CLIENTES_S", 0)
    _Gestor.pedidos = []
    monkeypatch.setattr(srv, "GestorSesiones", _Gestor)
    _alta(client, "ACME S.A.", "30710809883")
    _alta(client, "OTRA S.A.", "30716583097")

    pedido = {
        "clientes": ["ACME S.A.", "OTRA S.A."], "desde": "01/10/2026", "hasta": "31/10/2026",
        "ventas": True, "compras": True, "pasos": {"arca": True, "xubio": False, "auditoria": False},
        "carpeta": str(tmp_path / "salidas"),
        "por_cliente": {"OTRA S.A.": {"desde": "01/09/2026", "hasta": "15/09/2026", "ventas": True, "compras": False}},
    }
    r = client.post("/api/ejecuciones", json=pedido)
    assert r.status_code == 201, r.text
    for _ in range(300):
        detalle = client.get(f"/api/ejecuciones/{r.json()['id']}").json()
        if detalle["estado"] in {"finalizada", "cancelada", "error"}:
            break
        time.sleep(0.02)

    assert sorted(_Gestor.pedidos) == sorted([
        ("ACME S.A.", "Emitidos", "01/10/2026", "31/10/2026"),
        ("ACME S.A.", "Recibidos", "01/10/2026", "31/10/2026"),
        ("OTRA S.A.", "Emitidos", "01/09/2026", "15/09/2026"),
    ])
    pasos = {c["nombre"]: [p["id"] for p in c["pasos"]] for c in detalle["detalle_clientes"]}
    assert pasos["ACME S.A."] == ["arca_ventas", "arca_compras"]
    assert pasos["OTRA S.A."] == ["arca_ventas"]
    # La carpeta del control va al mes de su período.
    otra = next(c for c in detalle["detalle_clientes"] if c["nombre"] == "OTRA S.A.")
    assert "092026" in Path(otra["carpeta"]).parts
    assert detalle["parametros"]["por_cliente"] == {
        "OTRA S.A.": {"desde": "01/09/2026", "hasta": "15/09/2026", "compras": False},
    }


def test_un_cliente_sin_operaciones_no_arranca(entorno, tmp_path):
    client, _ = entorno
    _alta(client, "ACME S.A.", "30710809883")
    r = client.post("/api/ejecuciones", json={
        "clientes": ["ACME S.A."], "desde": "01/10/2026", "hasta": "31/10/2026",
        "ventas": True, "compras": False, "pasos": {"arca": True, "xubio": False, "auditoria": False},
        "carpeta": str(tmp_path / "salidas"),
        "por_cliente": {"ACME S.A.": {"ventas": False}},
    })
    assert r.status_code == 422
    assert "Ventas, Compras o las dos" in r.json()["detail"]["mensaje"]


def test_parametros_de_mezcla_lo_general_con_lo_del_cliente():
    p = {"desde": "01/10/2026", "hasta": "31/10/2026", "ventas": True, "compras": True,
         "por_cliente": {"B": {"compras": False}}}
    assert srv.parametros_de(p, "A")["compras"] is True
    assert srv.parametros_de(p, "B")["compras"] is False
    assert srv.parametros_de(p, "B")["desde"] == "01/10/2026"
