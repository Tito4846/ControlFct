"""Un Xubio de mentira: la API 1.1 en un servidor HTTP local, con los datos en memoria."""

from __future__ import annotations

import base64
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit

CUIT = "20-22222222-3"
CLIENT_ID, SECRETO = "id-de-prueba", "secreto-de-prueba"


class XubioFalso:
    def __init__(self) -> None:
        self.cuit = CUIT
        self.empresa = "Acme"
        self.por_pagina = 100
        self.tokens = 0
        self.vencidos: set[str] = set()
        self.creados: list[tuple[str, dict]] = []
        self.pedidos: list[str] = []
        # Lo que se contesta en vez de lo normal: {(método, camino): [estado, …]}; -1 guarda y corta.
        self.fallas: dict[tuple[str, str], list[int]] = {}
        self.numeracion_automatica = False
        # Campos que el listado no trae (hay que abrir el comprobante).
        self.ocultos: set[str] = set()
        self.proveedores = [
            {"proveedorid": 7, "nombre": "PROVEEDOR UNO SA", "razonSocial": "PROVEEDOR UNO SA", "cuit": "30-71234567-8",
             "categoriaFiscal": {"ID": 1, "nombre": "Responsable Inscripto"}, "activo": True},
        ]
        self.clientes = [
            {"cliente_id": 9, "nombre": "Consumidor Final", "cuit": "", "categoriaFiscal": {"ID": 3, "nombre": "Consumidor Final"}},
        ]
        self.percepciones = [
            {"percepcionId": 31, "nombre": "IVA (Percepción)", "categoria": 3},
            {"percepcionId": 32, "nombre": "Ingresos Brutos Buenos Aires (Percepción)", "categoria": 10},
            {"percepcionId": 33, "nombre": "Impuestos Internos", "categoria": 8},
            {"percepcionId": 34, "nombre": "Otros Impuestos", "categoria": 13},
        ]
        self.compras: list[dict] = []
        self.ventas: list[dict] = []
        self._id = 1000
        falso = self

        class Manejador(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                falso._atender(self, "GET")

            def do_POST(self):
                falso._atender(self, "POST")

        self._servidor = ThreadingHTTPServer(("127.0.0.1", 0), Manejador)
        self.base = f"http://127.0.0.1:{self._servidor.server_port}/API/1.1"
        threading.Thread(target=self._servidor.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def cerrar(self) -> None:
        self._servidor.shutdown()
        self._servidor.server_close()

    # -- ayudas para los tests ---------------------------------------------------
    def compra(self, **datos) -> dict:
        self._id += 1
        c = {
            "transaccionid": self._id, "tipo": 1, "fecha": "2026-11-05", "fechaFiscal": "2026-11-05",
            "numeroDocumento": "A-00003-00000010", "proveedor": {"ID": 7, "nombre": "PROVEEDOR UNO SA"},
            "cotizacion": 1, "importetotal": 1210.0,
            "transaccionProductoItems": [{"producto": {"ID": 51}, "importe": 1000.0, "iva": 210.0, "montoExento": 0, "total": 1210.0}],
            "transaccionPercepcionItems": [], **datos,
        }
        self.compras.append(c)
        return c

    # -- el servidor -------------------------------------------------------------------
    def _atender(self, h, metodo: str) -> None:
        partes = urlsplit(h.path)
        camino, q = partes.path.removeprefix("/API/1.1"), dict(parse_qsl(partes.query))
        cuerpo = h.rfile.read(int(h.headers.get("Content-Length") or 0))
        self.pedidos.append(f"{metodo} {h.path.removeprefix('/API/1.1')}")
        falla = (self.fallas.get((metodo, camino)) or [None]).pop(0) if self.fallas.get((metodo, camino)) else None
        if falla and falla > 0:
            return self._responder(h, falla, {"error": "error", "description": "falla de prueba"})
        if camino == "/TokenEndpoint":
            par = base64.b64decode(h.headers["Authorization"].split()[1]).decode()
            if par != f"{CLIENT_ID}:{SECRETO}" or cuerpo != b"grant_type=client_credentials":
                return self._responder(h, 401, {"error": "invalid_client"})
            self.tokens += 1
            return self._responder(h, 200, {"expires_in": "3600", "token_type": "Bearer", "access_token": f"t{self.tokens}"})
        token = (h.headers.get("Authorization") or "").removeprefix("Bearer ")
        if token in self.vencidos or token not in {f"t{n}" for n in range(1, self.tokens + 1)}:
            return self._responder(h, 401, {"error": "invalid_token", "error_description": "token died"})
        if metodo == "POST":
            creado = self._crear(camino, json.loads(cuerpo))
            if falla == -1:  # guardó, pero la respuesta no llega
                h.close_connection = True
                return h.connection.close()
            return self._responder(h, 200, creado)
        return self._responder(h, 200, self._leer(camino, q))

    def _leer(self, camino: str, q: dict):
        if camino == "/miempresa":
            return {"nombreEmpresa": self.empresa, "cuit": self.cuit}
        if camino == "/percepcionBean":
            return self.percepciones
        if camino == "/puntoVentaBean":
            return [{"puntoVentaId": 81, "puntoVenta": "00004", "activo": 1,
                     "modoNumeracion": "automatico" if self.numeracion_automatica else "editablesugerido"}]
        if camino == "/circuitoContableBean":
            return [{"ID": 61, "nombre": "default"}]
        if camino == "/categoriaFiscal":
            return [{"ID": 1, "nombre": "Responsable Inscripto"}, {"ID": 2, "nombre": "Monotributista"}, {"ID": 3, "nombre": "Consumidor Final"}]
        if camino == "/identificacionTributaria":
            return [{"ID": 21, "nombre": "CUIT"}, {"ID": 22, "nombre": "DNI"}]
        if m := re.fullmatch(r"/comprobante(Compra|Venta)Bean/(\d+)", camino):
            return next(c for c in (self.compras if m[1] == "Compra" else self.ventas) if c["transaccionid"] == int(m[2]))
        todos = {
            "/v2/ProveedorBean": self.proveedores, "/v2/clienteBean": self.clientes,
            "/v2/ProductoCompraBean": [{"productoid": 51, "nombre": "Mercaderías"}, {"productoid": 52, "nombre": "Fletes"}],
            "/v2/ProductoVentaBean": [{"productoid": 53, "nombre": "Honorarios", "activo": 1}],
            "/v2/comprobanteCompraBean": self.compras, "/v2/comprobanteVentaBean": self.ventas,
        }[camino]
        for campo, desde, hasta in (("fecha", "fechaDesde", "fechaHasta"), ("fechaFiscal", "fechaFiscalDesde", "fechaFiscalHasta")):
            todos = [x for x in todos if (desde not in q or x[campo] >= q[desde]) and (hasta not in q or x[campo] <= q[hasta])]
        for lado in ("proveedor", "cliente"):
            if f"{lado}Id" in q:
                todos = [x for x in todos if x[lado]["ID"] == int(q[f"{lado}Id"])]
        n, limite = int(q["pagina"]), min(int(q["limitePagina"]), self.por_pagina)
        pagina = todos[(n - 1) * limite: n * limite]
        if "comprobante" in camino:
            pagina = [{k: v for k, v in x.items() if k not in self.ocultos} for x in pagina]
        return {"paginado": {"registrosDevueltos": len(pagina), "limitePorPagina": limite, "totalDeRegistros": len(todos)}, "registros": pagina}

    def _crear(self, camino: str, datos: dict) -> dict:
        self.creados.append((camino, datos))
        self._id += 1
        if camino == "/ProveedorBean":
            nuevo = {**datos, "proveedorid": self._id}
            self.proveedores.append(nuevo)
        elif camino == "/clienteBean":
            nuevo = {**datos, "cliente_id": self._id}
            self.clientes.append(nuevo)
        else:
            nuevo = {**datos, "transaccionid": self._id}
            nuevo["importetotal"] = round(
                sum(i["total"] for i in datos["transaccionProductoItems"]) + sum(p["importe"] for p in datos["transaccionPercepcionItems"]), 2
            )
            (self.compras if "Compra" in camino else self.ventas).append(nuevo)
        return nuevo

    @staticmethod
    def _responder(h, estado: int, datos) -> None:
        crudo = json.dumps(datos).encode()
        h.send_response(estado)
        h.send_header("Content-Type", "application/json")
        h.send_header("Content-Length", str(len(crudo)))
        h.end_headers()
        h.wfile.write(crudo)
