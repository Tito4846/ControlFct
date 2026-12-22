"""Crear comprobantes en Xubio.

Reglas:
- Antes de crear se mira lo que ya hay en Xubio en esas fechas: lo que está no se repite,
  así que volver a subir el mismo archivo es seguro.
- Si algo no se puede resolver (proveedor, producto, percepción, punto de venta), ese
  comprobante no se carga y se dice por qué. Los demás siguen.
- Si se corta la conexión justo al guardar, no se repite: se busca si quedó.
- Nunca se pide CAE: son comprobantes que ARCA ya tiene.
- Lo que la API no soporta vuelve con ``limite``: lo importa el bot (ver
  ``services.carga_hibrida``). Un dato mal, no.
"""

from __future__ import annotations

import re
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from ..auditor.csv_arca import _norm
from ..core.errors import LoginError
from ..extraccion.conversor.tipos_xubio import OTROS, TIQUE
from .cliente import ClienteXubio, ErrorXubio, RespuestaDudosa
from .enrutador import API, BOT, clasificar, es_limitacion
from .lectura import TIPOS_API, Comprobante
from .libro_iva import cuit_con_guiones, ident, num, numero_de

# Un total que difiere en más de esto de lo mandado se avisa.
TOLERANCIA = 1.0
# Cuántos comprobantes se abren (de a uno, ~0,6 s cada uno) para saber el producto más usado.
MUESTRA_PERSONA, MUESTRA_EMPRESA = 8, 20
OTROS_TRIBUTOS = 13  # categoría «Otros» de /percepcionBean

Log = Callable[[str], None]


@dataclass
class Resultado:
    """estado: creado · ya_estaba · revisar (se creó con diferencias) · dudoso (no se sabe) ·
    error (no se creó) · pendiente (es para el bot y todavía no se pudo)."""

    numero: str
    nombre: str
    estado: str
    mensaje: str = ""
    carril: str = API
    motivo: str = ""  # por qué fue por el bot
    limite: bool = False  # no se creó porque la API no lo soporta
    repetible: bool = False  # el bot ya lo subió (o quizás): se vuelve a subir solo si la persona lo pide

    def a_dict(self) -> dict:
        return {
            "numero": self.numero, "nombre": self.nombre, "estado": self.estado, "mensaje": self.mensaje,
            "carril": self.carril, "motivo": self.motivo, "repetible": self.repetible,
        }


class NoSePuede(Exception):
    """Este comprobante no se puede cargar (el mensaje dice por qué)."""


class LimiteApi(NoSePuede):
    """No se puede por la API, pero sí desde la página de Xubio."""


# MiPyME es la misma factura; un tique factura ya cargado como «Tique» no se repite.
_BASE_TIPO = {5: 1, 10: 1, 11: 2, 12: 3}
_TIPOS = {**TIPOS_API, TIQUE: 5}
_OTRO_TIPO = 99


def _clave_numero(numero: str) -> tuple[str, int, int] | None:
    m = re.fullmatch(r"(?:([A-Z])-)?(\d+)-(\d+)", numero.strip().upper())
    return (m[1] or "", int(m[2]), int(m[3])) if m else None


class Cargador:
    def __init__(self, api: ClienteXubio, operacion: str, personas: list[dict], percepciones: list[dict], log: Log = print, cuit: str = "", empresa: str = ""):
        self.api = api
        self.cuit = cuit.lstrip("0")  # el de la propia empresa
        self.empresa = empresa
        self.operacion = operacion
        self.compras = operacion == "Compras"
        self.log = log
        self.personas = personas
        self.percepciones = percepciones
        self.avisos: list[str] = []
        self.creados: list[dict] = []  # proveedores o clientes dados de alta
        self._productos: dict[str, int] | None = None
        self._centros: dict[str, int] | None = None
        self._puntos: list[dict] | None = None
        self._circuito: int | None = None
        self._categorias: dict[str, int] | None = None
        self._documentos: dict[str, int] | None = None
        self._usados: dict[int | None, tuple[int | None, dict | None]] = {}
        self._cargados: list[dict] = []

    # -- nombres de los campos según la operación ------------------------------
    @property
    def _listado(self) -> str:
        return "/v2/comprobanteCompraBean" if self.compras else "/v2/comprobanteVentaBean"

    @property
    def _lado(self) -> str:
        return "proveedor" if self.compras else "cliente"

    def _id_persona(self, p: dict) -> int:
        return int(p["proveedorid" if self.compras else "cliente_id"])

    # -- lo que ya está en Xubio ------------------------------------------------
    def _detalle(self, x: dict) -> dict:
        """El comprobante entero: los listados de Xubio pueden venir sin los productos."""
        if not (i := x.get("transaccionid")):
            return x
        entero = self.api.obtener(f"/comprobante{'Compra' if self.compras else 'Venta'}Bean/{int(i)}")
        return {**x, **entero} if isinstance(entero, dict) else x

    def _traer_cargados(self, fechas: list[str]) -> list[dict]:
        """Con lo que hace falta para reconocerlos: si el listado no lo trae, se abre cada uno
        (sin eso, uno ya cargado no se reconocería y quedaría repetido)."""
        return [
            x if x.get("tipo") and _clave_numero(numero_de(x)) and (not self.compras or ident(x.get(self._lado))) else self._detalle(x)
            for x in self.api.paginas(self._listado, fechaDesde=min(fechas), fechaHasta=max(fechas))
        ]

    def _buscar(self, c: Comprobante, persona: int | None, donde: list[dict]) -> dict | None:
        tipo, clave = _TIPOS.get(c.tipo, _OTRO_TIPO), _clave_numero(c.numero)
        tipo = _BASE_TIPO.get(tipo, tipo)
        for x in donde:
            suyo = int(num(x.get("tipo")))
            suyo = _BASE_TIPO.get(suyo, suyo)
            # De extractos, despachos y liquidaciones no se sabe el número de tipo.
            if suyo != tipo and (tipo != _OTRO_TIPO or c.tipo == OTROS or suyo in TIPOS_API.values()):
                continue
            otra = _clave_numero(numero_de(x))
            if otra is None or clave is None or otra[1:] != clave[1:] or (otra[0] and clave[0] and otra[0] != clave[0]):
                continue
            # En Compras dos proveedores pueden tener el mismo número.
            if not self.compras or persona == ident(x.get(self._lado)):
                return x
        return None

    def ya_estan(self, comprobantes: list[Comprobante]) -> list[bool]:
        """Cuáles ya están en Xubio, preguntando de nuevo."""
        if not comprobantes:
            return []
        cargados = self._traer_cargados([c.fecha for c in comprobantes])
        salida = []
        for c in comprobantes:
            persona = self._persona(c)
            salida.append((persona is not None or not self.compras) and self._buscar(c, persona, cargados) is not None)
        return salida

    # -- proveedor / cliente ------------------------------------------------------
    def _con_cuit(self, documento: str) -> list[dict]:
        return [p for p in self.personas if re.sub(r"\D", "", str(p.get("cuit") or p.get("CUIT") or "")).lstrip("0") == documento]

    def _con_la_propia_empresa(self, c: Comprobante) -> bool:
        """Si ya está cargado, pero con la propia empresa como proveedor (hasta el 22/12/2026
        se leía mal el CUIT de «Recibidos»). Subirlo de nuevo lo dejaría dos veces."""
        return self.compras and bool(self.cuit) and any(
            self._buscar(c, self._id_persona(p), self._cargados) for p in self._con_cuit(self.cuit)
        )

    def _controlar_nombre(self, c: Comprobante, persona: int) -> None:
        """Que la ficha con ese CUIT tenga el nombre de quien es: el comprobante sale con ese."""
        def palabras(nombre) -> set[str]:
            return set(re.findall(r"\w{3,}", _norm(nombre or "")))

        ficha = next((p for p in self.personas if self._id_persona(p) == persona), {})
        en_xubio, en_arca = palabras(ficha.get("nombre")), palabras(c.nombre)
        if not c.documento or not en_xubio or not en_arca or en_xubio & en_arca:
            return
        que = f"la ficha del {self._lado} con CUIT {cuit_con_guiones(c.documento)} se llama «{ficha.get('nombre')}» en Xubio y en ARCA es «{c.nombre}»"
        if en_xubio == palabras(self.empresa):
            raise NoSePuede(f"{que}: corregile el nombre en Xubio y volvé a subirlo")
        self.avisos.append(f"{c.numero}: {que}. Revisá que sea el mismo.")

    def _persona(self, c: Comprobante) -> int | None:
        """Su id en Xubio, o None si no está."""
        if c.documento:
            iguales = self._con_cuit(c.documento)
        else:
            buscado = _norm(c.nombre) or ("" if self.compras else "consumidor final")
            iguales = [p for p in self.personas if buscado and buscado in (_norm(p.get("nombre") or ""), _norm(p.get("razonSocial") or ""))]
        if not iguales:
            return None
        activos = [p for p in iguales if p.get("activo") is not False]
        return self._id_persona((activos or iguales)[0])

    def _crear_persona(self, c: Comprobante) -> int:
        que = self._lado
        if not c.nombre:
            raise NoSePuede("no tiene nombre ni documento, y en Xubio no hay un «Consumidor Final» para usar")
        if not c.documento:
            raise NoSePuede(f"el {que} «{c.nombre}» no está en Xubio con ese nombre: crealo en Xubio (o corregí el nombre) y volvé a subirlo")
        if self._categorias is None:
            self._categorias = {_norm(x.get("nombre") or ""): ident(x) or 0 for x in self.api.lista("/categoriaFiscal")}
            self._documentos = {_norm(x.get("nombre") or ""): ident(x) or 0 for x in self.api.lista("/identificacionTributaria")}
        con_cuit = len(c.documento) == 11
        # Con el CUIT y la letra no siempre se sabe la condición: se avisa para revisarla.
        if self.compras:
            condicion = "monotribut" if c.letra == "C" else "responsable inscripto"
        else:
            condicion = "responsable inscripto" if c.letra in ("A", "M") else "consumidor final"
        categoria = next((i for n, i in self._categorias.items() if condicion in n and i), None)
        documento = next((i for n, i in (self._documentos or {}).items() if n == ("cuit" if con_cuit else "dni") and i), None)
        if categoria is None or documento is None:
            raise NoSePuede(f"el {que} «{c.nombre}» no está en Xubio: crealo en Xubio y volvé a subirlo")
        datos = {
            "nombre": c.nombre, "razonSocial": c.nombre,
            "cuit": cuit_con_guiones(c.documento),
            "identificacionTributaria": {"ID": documento},
            "categoriaFiscal": {"ID": categoria},
        }
        try:
            nuevo = self.api.crear("/ProveedorBean" if self.compras else "/clienteBean", datos)
        except RespuestaDudosa as exc:
            raise NoSePuede(f"no se pudo confirmar si se creó el {que} «{c.nombre}»: {exc} Volvé a subirlo en un rato") from exc
        except ErrorXubio as exc:
            raise NoSePuede(f"el {que} «{c.nombre}» no está en Xubio y no se pudo crear: {exc}") from exc
        clave = "proveedorid" if self.compras else "cliente_id"
        if not nuevo.get(clave):
            raise NoSePuede(f"Xubio no confirmó el alta del {que} «{c.nombre}»: revisalo en Xubio y volvé a subirlo")
        self.personas.append({**datos, **nuevo})
        self.avisos.append(f"Se creó el {que} «{c.nombre}» como {condicion if condicion != 'monotribut' else 'monotributista'}: revisá sus datos en Xubio.")
        self.creados.append({"tipo": que, "nombre": c.nombre, "documento": c.documento, "condicion": condicion})
        self.log(f"      Se creó el {que} «{c.nombre}» en Xubio.")
        return int(nuevo[clave])

    # -- producto -------------------------------------------------------------------
    def _mas_usado(self, persona: int | None) -> tuple[int | None, dict | None]:
        """(producto, depósito) más usados con ese proveedor o cliente (None: en toda la empresa)."""
        if persona not in self._usados:
            filtro = {} if persona is None else {f"{self._lado}Id": persona}
            desde = (datetime.now() - timedelta(days=365)).strftime("%Y-%m-%d")
            r = self.api.obtener(self._listado, fechaDesde=desde, pagina=1, limitePagina=100, **filtro)
            veces: Counter[int] = Counter()
            depositos: Counter[int] = Counter()
            registros = (r.get("registros") if isinstance(r, dict) else None) or []
            # Los más nuevos primero: es lo que se viene usando.
            registros = sorted(registros, key=lambda x: str(x.get("fecha") or ""), reverse=True)
            for x in registros[: MUESTRA_EMPRESA if persona is None else MUESTRA_PERSONA]:
                if not x.get("transaccionProductoItems"):
                    x = self._detalle(x)
                if persona is not None and ident(x.get(self._lado)) not in (None, persona):
                    continue
                for i in x.get("transaccionProductoItems") or []:
                    if p := ident(i.get("producto")):
                        veces[p] += 1
                if d := ident(x.get("deposito")):
                    depositos[d] += 1
            self._usados[persona] = (
                veces.most_common(1)[0][0] if veces else None,
                {"ID": depositos.most_common(1)[0][0]} if depositos else None,
            )
        return self._usados[persona]

    def _producto(self, nombre: str, persona: int | None, c: Comprobante) -> int:
        if nombre:
            if self._productos is None:
                camino = "/v2/ProductoCompraBean" if self.compras else "/v2/ProductoVentaBean"
                self._productos = {}
                for p in self.api.paginas(camino):
                    for n in (p.get("nombre"), p.get("codigo"), p.get("usrcode")):
                        if n and p.get("productoid") is not None:
                            self._productos.setdefault(_norm(n), int(p["productoid"]))
            if (i := self._productos.get(_norm(nombre))) is None:
                raise NoSePuede(f"el producto «{nombre}» no está en Xubio: elegí uno de la lista")
            return i
        if persona is not None and (i := self._mas_usado(persona)[0]) is not None:
            return i
        if (i := self._mas_usado(None)[0]) is None:
            raise NoSePuede("no hay comprobantes anteriores para saber qué producto usar: cargá el primero a mano en Xubio")
        self.avisos.append(f"{c.numero} ({c.nombre}): es el primero de ese {self._lado}, va con el producto más usado de la empresa. Revisá la imputación.")
        return i

    def _centro(self, nombre: str) -> dict | None:
        if not nombre:
            return None
        if self._centros is None:
            self._centros = {_norm(x.get("nombre") or ""): ident(x) or 0 for x in self.api.lista("/centroDeCostoBean")}
        if not (i := self._centros.get(_norm(nombre))):
            raise NoSePuede(f"el centro de costo «{nombre}» no está en Xubio")
        return {"ID": i}

    # -- percepciones -----------------------------------------------------------------
    def _percepcion(self, nombre: str, c: Comprobante) -> int:
        if nombre:
            for p in self.percepciones:
                if _norm(p.get("nombre") or "") == _norm(nombre):
                    return int(p["percepcionId"])
            if _norm(nombre) != "otros tributos":
                raise NoSePuede(f"la percepción o impuesto «{nombre}» no está en Xubio")
        otros = [p for p in self.percepciones if int(num(p.get("categoria"))) == OTROS_TRIBUTOS]
        if not otros:
            raise NoSePuede("tiene «Otros Tributos» y en Xubio no hay un concepto de la categoría «Otros»: cargalo a mano")
        elegida = next((p for p in otros if "otros" in _norm(p.get("nombre") or "")), otros[0])
        self.avisos.append(
            f"{c.numero} ({c.nombre}): ARCA no dice de qué son los «Otros Tributos», van como «{elegida.get('nombre')}». "
            "Si es una percepción, corregila en Xubio."
        )
        return int(elegida["percepcionId"])

    # -- punto de venta (Ventas) ---------------------------------------------------------
    def _punto_de_venta(self, c: Comprobante) -> int:
        if self._puntos is None:
            self._puntos = self.api.lista("/puntoVentaBean")
        pv = (_clave_numero(c.numero) or ("", 0, 0))[1]

        def numero(p: dict) -> int:
            d = re.sub(r"\D", "", str(p.get("puntoVenta") or p.get("codigo") or ""))
            return int(d) if d else -1

        suyos = [p for p in self._puntos if numero(p) == pv and p.get("activo") not in (0, False)]
        if not suyos:
            raise NoSePuede(f"el punto de venta {pv:05d} no está en Xubio: crealo ahí primero")
        editables = [p for p in suyos if "automat" not in _norm(p.get("modoNumeracion") or "")]
        if not editables:
            raise LimiteApi(f"el punto de venta {pv:05d} tiene numeración automática en Xubio y por la API quedaría con otro número")
        return int(editables[0]["puntoVentaId"])

    # -- armar y crear ----------------------------------------------------------------
    def _armar(self, c: Comprobante, persona: int) -> dict:
        items = []
        for r in c.renglones:
            cantidad = r.cantidad or 1.0
            precio = round(r.importe / cantidad, 2)
            descripcion = r.descripcion
            if abs(precio * cantidad - r.importe) > 0.005:
                descripcion, cantidad, precio = f"{cantidad:g}x {descripcion}".strip(), 1.0, r.importe
            item = {
                "producto": {"ID": self._producto(r.producto, persona, c)},
                "descripcion": descripcion[:500], "cantidad": cantidad, "precio": precio,
                "precioconivaincluido": round((r.importe + r.iva) / cantidad, 2),
                "iva": round(r.iva, 2), "importe": round(r.importe, 2), "montoExento": round(r.exento, 2),
                "total": round(r.importe + r.iva + r.exento, 2), "porcentajeDescuento": 0,
            }
            if centro := self._centro(r.centro):
                item["centroDeCosto"] = centro
            items.append(item)
        percepciones = [
            {"percepcionImpuesto": {"ID": self._percepcion(nombre, c)}, "descripcion": "", "importe": round(importe, 2)}
            for nombre, importe in c.percepciones
        ]
        if self._circuito is None:
            circuitos = self.api.lista("/circuitoContableBean")
            elegido = next((x for x in circuitos if _norm(x.get("nombre") or "") == "default"), circuitos[0] if circuitos else {})
            self._circuito = ident(elegido) or int(num(elegido.get("circuitoContable_id") or elegido.get("circuitoContableId"))) or 0
        tipo = _TIPOS.get(c.tipo, _OTRO_TIPO)
        datos = {
            "tipo": tipo, "nombre": "", "fecha": c.fecha, "fechaVto": max(c.vence or c.fecha, c.fecha),
            "numeroDocumento": c.numero, "condicionDePago": 1, "cotizacion": 1,
            "descripcion": c.descripcion[:500],
            self._lado: {"ID": persona},
            "transaccionProductoItems": items, "transaccionPercepcionItems": percepciones,
            "importetotal": c.total,
        }
        if self._circuito:
            datos["circuitoContable"] = {"ID": self._circuito}
        # El de la empresa solo si es el primero de ese proveedor o cliente.
        producto, deposito = self._mas_usado(persona)
        if deposito := deposito or (self._mas_usado(None)[1] if producto is None else None):
            datos["deposito"] = deposito
        if self.compras:
            datos["fechaFiscal"] = c.fecha_fiscal or c.fecha
            datos["fechaComprobante"] = c.fecha
            datos["puntoVenta"] = f"{(_clave_numero(c.numero) or ('', 0, 0))[1]:05d}"
        else:
            if c.mipyme:
                datos["tipo"] = {1: 10, 2: 11, 3: 12}.get(tipo, tipo)
            datos["puntoVenta"] = {"ID": self._punto_de_venta(c)}
            if c.cae:
                datos["CAE"] = c.cae
        return datos

    def _controlar(self, c: Comprobante, creado: dict, persona: int) -> Resultado:
        """¿Está en Xubio y como se mandó? Se vuelve a leer: que haya contestado sin error no
        alcanza para darlo por cargado (y puede renumerar o recalcular)."""
        try:
            if creado.get("transaccionid"):
                creado = self._detalle(creado)
            elif quedo := self._buscar(c, persona, self._traer_cargados([c.fecha])):
                creado = quedo
            else:
                return Resultado(c.numero, c.nombre, "dudoso", "Xubio no confirmó que lo guardó y no aparece en su lista: fijate en Xubio")
        except ErrorXubio as exc:
            return Resultado(c.numero, c.nombre, "dudoso", f"se mandó, pero no se pudo comprobar que quedó ({exc}): fijate en Xubio")
        diferencias = []
        if (suya := ident(creado.get(self._lado))) and suya != persona:
            diferencias.append(f"quedó con otro {self._lado}")
        if creado.get("numeroDocumento") and _clave_numero(numero_de(creado)) != _clave_numero(c.numero):
            diferencias.append(f"quedó con el número {numero_de(creado)}")
        if creado.get("importetotal") is not None and abs(abs(num(creado["importetotal"])) - abs(c.total)) > TOLERANCIA:
            diferencias.append(f"quedó con un total de {abs(num(creado['importetotal'])):.2f} en vez de {c.total:.2f}")
        if diferencias:
            return Resultado(c.numero, c.nombre, "revisar", f"se cargó, pero {' y '.join(diferencias)}: corregilo en Xubio")
        return Resultado(c.numero, c.nombre, "creado")

    def _cargar_uno(self, c: Comprobante) -> Resultado:
        if (ruta := clasificar(c, self.operacion)).carril == BOT:
            raise LimiteApi(ruta.motivo)
        if c.problema:
            raise NoSePuede(c.problema)
        if self.cuit and c.documento == self.cuit:
            raise NoSePuede(f"figura la propia empresa como {self._lado}: revisá el archivo")
        if self._con_la_propia_empresa(c):
            raise NoSePuede("ya está en Xubio, pero con la propia empresa como proveedor: abrilo en Xubio y cambiale el proveedor, no lo subas de nuevo")
        persona = self._persona(c)
        if persona is not None:
            self._controlar_nombre(c, persona)
        if (persona is not None or not self.compras) and self._buscar(c, persona, self._cargados):
            return Resultado(c.numero, c.nombre, "ya_estaba", "ya estaba en Xubio: no se repitió")
        if persona is None:
            persona = self._crear_persona(c)
        datos = self._armar(c, persona)
        try:
            creado = self.api.crear(f"/comprobante{'Compra' if self.compras else 'Venta'}Bean", datos)
        except RespuestaDudosa as exc:
            for espera in (2, 5):
                time.sleep(espera)
                try:
                    if quedo := self._buscar(c, persona, self._traer_cargados([c.fecha])):
                        return self._controlar(c, quedo, persona)
                except ErrorXubio:
                    continue
            return Resultado(c.numero, c.nombre, "dudoso", f"{exc} No se sabe si quedó cargado: fijate en Xubio")
        except ErrorXubio as exc:
            if es_limitacion(exc.status, str(exc)):
                raise LimiteApi(f"la API de Xubio lo rechazó: {exc}") from exc
            raise
        # Lo recién creado cuenta como cargado (el archivo puede traerlo dos veces).
        self._cargados.append({**datos, self._lado: {"ID": persona}})
        return self._controlar(c, creado, persona)

    def cargar(self, comprobantes: list[Comprobante]) -> list[Resultado]:
        resultados: list[Resultado] = []
        fechas = [c.fecha for c in comprobantes if c.fecha and not c.problema]
        if fechas:
            self._cargados = self._traer_cargados(fechas)
        corte = ""
        for n, c in enumerate(comprobantes, start=1):
            if corte:
                r = Resultado(c.numero, c.nombre, "error", f"no se mandó: {corte}")
            else:
                try:
                    r = self._cargar_uno(c)
                    if r.estado == "dudoso":
                        corte = "se cortó la conexión con Xubio antes"
                except NoSePuede as exc:
                    r = Resultado(c.numero, c.nombre, "error", str(exc), limite=isinstance(exc, LimiteApi))
                except LoginError as exc:
                    r, corte = Resultado(c.numero, c.nombre, "error", str(exc)), "Xubio dejó de aceptar la credencial"
                except ErrorXubio as exc:
                    r = Resultado(c.numero, c.nombre, "error", str(exc))
                    if not exc.status or exc.status >= 500 or exc.status == 429:
                        corte = "Xubio dejó de responder"
            self.log(f"      [{n}/{len(comprobantes)}] {c.numero}: {r.estado.replace('_', ' ')}{' · ' + r.mensaje if r.mensaje else ''}")
            resultados.append(r)
        return resultados
