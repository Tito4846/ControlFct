"""Convertir AUX, comprobantes sueltos, Conversor de facturas (a Excel / Xubio) y el mail al cliente."""

from __future__ import annotations

import base64
import binascii
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from ...auditor.csv_arca import (
    convertir_auxiliares,
)
from ...core import base_xubio, gmail_borrador, pegado
from ...core.storage import ClientesRepository, CredencialesXubioRepository
from ...extraccion import a_excel
from ...extraccion import servicio as extraccion_srv
from ...extraccion.modelo import Comprobante
from ...services import importacion_xubio as importacion_srv
from ..deps import exigir_acceso_clientes, get_clientes, get_credenciales_xubio
from ._local import solo_local as _solo_local

router = APIRouter(tags=["web"])


# --- Convertir AUX ------------------------------------------------------------
#
# Pestaña aparte de los controles: se suben los AUX y vuelve, por cliente y
# período, un .zip con los CSV de Mis Comprobantes. No se guarda nada en disco.

MAX_AUX = 60
MAX_BYTES_AUX = 25 * 1024 * 1024


class ArchivoSubido(BaseModel):
    nombre: str = Field(min_length=1, max_length=260)
    contenido: str  # base64
    # Claves «CUIT|comprobante» que no se suben (destildadas en la pantalla del control).
    excluir: list[str] = Field(default_factory=list, max_length=5000)


class ConvertirAuxRequest(BaseModel):
    archivos: list[ArchivoSubido] = Field(min_length=1, max_length=MAX_AUX)


@router.post("/convertir-aux")
def convertir_aux(body: ConvertirAuxRequest) -> dict:
    """Pasa la hoja «Faltantes en Libro IVA» de cada AUX al CSV de Mis Comprobantes."""
    archivos: list[tuple[str, bytes]] = []
    excluir: dict[str, set[str]] = {}
    for a in body.archivos:
        if a.excluir:
            excluir[Path(a.nombre).name] = set(a.excluir)
        try:
            datos = base64.b64decode(a.contenido, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(status_code=422, detail={"mensaje": f"No se pudo leer «{a.nombre}»."}) from exc
        if len(datos) > MAX_BYTES_AUX:
            raise HTTPException(status_code=413, detail={"mensaje": f"«{a.nombre}» es demasiado grande."})
        archivos.append((a.nombre, datos))
    return {"resultados": _resultados_b64(convertir_auxiliares(archivos, excluir))}


def _resultados_b64(resultados: list[dict]) -> list[dict]:
    """Los .zip y el Excel de cada resultado, en base64 para el JSON."""
    def b64(archivo: dict) -> dict:
        return {"nombre": archivo["nombre"], "contenido": base64.b64encode(archivo["contenido"]).decode("ascii")}

    for r in resultados:
        r["zips"] = {op: b64(z) for op, z in r["zips"].items()}
        if r.get("excel"):
            r["excel"] = b64(r["excel"])
    return resultados


# --- Comprobantes desde PDF, fotos, CSV y planillas -----------------------------
#
# Mismo paso a Xubio que «Convertir AUX»: se extraen, la persona los revisa en la
# pantalla y /preparar devuelve el mismo ResultadoConversion (el .zip con el CSV
# de Mis Comprobantes) que después carga /convertir-aux/xubio.


class ArchivoComprobantes(BaseModel):
    nombre: str = Field(min_length=1, max_length=260)
    contenido: str  # base64


class ExtraerRequest(BaseModel):
    archivos: list[ArchivoComprobantes] = Field(min_length=1, max_length=MAX_AUX)


@router.post("/comprobantes/extraer")
def extraer_comprobantes(body: ExtraerRequest, clientes: ClientesRepository = Depends(get_clientes)) -> dict:
    """Lee los comprobantes de cada archivo y los devuelve normalizados para revisar.
    Los AUX del control vuelven marcados («aux») para que vayan por /convertir-aux."""
    archivos: list[tuple[str, bytes]] = []
    for a in body.archivos:
        if Path(a.nombre).suffix.lower() not in extraccion_srv.FORMATOS:
            raise HTTPException(status_code=422, detail={"mensaje": f"«{a.nombre}»: {extraccion_srv.NO_SOPORTADO}"})
        try:
            datos = base64.b64decode(a.contenido, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(status_code=422, detail={"mensaje": f"No se pudo leer «{a.nombre}»."}) from exc
        if len(datos) > MAX_BYTES_AUX:
            raise HTTPException(status_code=413, detail={"mensaje": f"«{a.nombre}» es demasiado grande."})
        archivos.append((a.nombre, datos))
    return extraccion_srv.extraer(archivos, clientes.listar_publico())


# --- Pasar a Excel: cualquier archivo a .xlsx, verificando lo leído ---------------


class LeerAExcelRequest(BaseModel):
    archivos: list[ArchivoComprobantes] = Field(min_length=1, max_length=20)
    # Para probar un motor solo con las imágenes (si no, OCR_MODE / FORCE_TESSERACT).
    motor: Literal["auto", "gemini", "paddle", "tesseract"] | None = None


@router.post("/a-excel/leer")
def leer_a_excel(body: LeerAExcelRequest) -> dict:
    """Lo leído de cada archivo (foto, captura, PDF, CSV, Excel), con la
    verificación, para revisarlo antes de armar el Excel."""
    lecturas: list[dict] = []
    for a in body.archivos:
        nombre = Path(a.nombre).name
        try:
            datos = base64.b64decode(a.contenido, validate=True)
        except (binascii.Error, ValueError):
            lecturas.append({"archivo": nombre, "error": f"No se pudo leer «{nombre}»."})
            continue
        if len(datos) > MAX_BYTES_AUX:
            lecturas.append({"archivo": nombre, "error": f"«{nombre}» es demasiado grande (más de 25 MB)."})
            continue
        try:
            lecturas.append(a_excel.leer(nombre, datos, body.motor).model_dump())
        except ValueError as exc:
            lecturas.append({"archivo": nombre, "error": str(exc)})
        except Exception as exc:  # que un archivo raro no corte los demás
            lecturas.append({"archivo": nombre, "error": f"No se pudo leer «{nombre}»: {exc}"})
    return {"lecturas": lecturas}


class LecturaRequest(BaseModel):
    lectura: a_excel.Lectura


@router.post("/a-excel/verificar")
def verificar_a_excel(body: LecturaRequest) -> dict:
    """La verificación otra vez, con lo que se corrigió en la pantalla."""
    return {"verificaciones": [v.model_dump() for v in a_excel.verificar(body.lectura)]}


class GenerarAExcelRequest(LecturaRequest):
    # Del panel «Para el estudio»: con esto la factura sale con las columnas de Xubio.
    operacion: Literal["Compras", "Ventas"] | None = None
    empresa: str = Field(default="", max_length=200)
    extras: a_excel.Extras | None = None


@router.post("/a-excel/generar")
def generar_a_excel(body: GenerarAExcelRequest, clientes: ClientesRepository = Depends(get_clientes)) -> dict:
    lectura = body.lectura
    lectura.verificaciones = a_excel.verificar(lectura)
    proveedor, conceptos = "", []
    if body.operacion and body.empresa:
        # Del maestro de Xubio del cliente: el proveedor con su nombre en Xubio (por CUIT)
        # y sus conceptos de percepción (para respetar los personalizados).
        from ...extraccion.conversor.revision_xubio import (
            catalogo_de,
            proveedor_de_xubio,
        )
        from ...services import productos_xubio as productos_srv

        maestro = productos_srv.guardados(body.empresa, clientes)
        conceptos = catalogo_de(maestro)
        if body.operacion == "Compras":
            proveedor = proveedor_de_xubio(lectura, maestro)
    contenido = a_excel.generar(lectura, body.operacion, body.extras, proveedor, conceptos)
    return {
        "nombre": a_excel.nombre_excel(lectura, body.operacion, body.empresa),
        "contenido": base64.b64encode(contenido).decode("ascii"),
    }


class ComprobanteParaXubio(BaseModel):
    lectura: a_excel.Lectura
    extras: a_excel.Extras | None = None


class GenerarVariosRequest(BaseModel):
    comprobantes: list[ComprobanteParaXubio] = Field(min_length=1, max_length=50)
    operacion: Literal["Compras", "Ventas"]
    empresa: str = Field(min_length=1, max_length=200)


@router.post("/a-excel/generar-varios")
def generar_varios_a_excel(body: GenerarVariosRequest, clientes: ClientesRepository = Depends(get_clientes)) -> dict:
    """Los comprobantes de una foto con varios tiques en un solo .xls de Xubio: una
    factura por cada uno (NUMERODECONTROL 1, 2, 3...), para subirlos de una vez."""
    from ...extraccion.conversor.revision_xubio import catalogo_de, proveedor_de_xubio
    from ...services import productos_xubio as productos_srv

    maestro = productos_srv.guardados(body.empresa, clientes)
    conceptos = catalogo_de(maestro)
    comprobantes = []
    for c in body.comprobantes:
        if c.lectura.tipo != "comprobante":
            raise HTTPException(status_code=422, detail={"mensaje": f"«{c.lectura.archivo}» no es un comprobante."})
        proveedor = proveedor_de_xubio(c.lectura, maestro) if body.operacion == "Compras" else ""
        comprobantes.append((c.lectura, c.extras, proveedor))
    contenido = a_excel.excel_importacion_varios(comprobantes, body.operacion, conceptos)
    return {
        "nombre": a_excel.nombre_excel_varios([c.lectura for c in body.comprobantes], body.operacion, body.empresa),
        "contenido": base64.b64encode(contenido).decode("ascii"),
    }


class VistaExcelRequest(BaseModel):
    nombre: str = Field(min_length=1, max_length=260)
    contenido: str = Field(min_length=1, max_length=40_000_000)  # base64 de lo que devolvió /a-excel/generar


@router.post("/a-excel/vista")
def ver_excel_armado(body: VistaExcelRequest) -> dict:
    """El Excel recién armado como tabla, para mirarlo antes de descargarlo."""
    from ...core import vista_archivo

    try:
        datos = base64.b64decode(body.contenido, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=422, detail={"mensaje": "No se pudo leer el Excel."}) from exc
    try:
        return vista_archivo.vista_de_datos(body.nombre, lambda: datos)
    except vista_archivo.SinVista as exc:
        raise HTTPException(status_code=415, detail={"mensaje": str(exc)}) from exc


class RevisarXubioRequest(LecturaRequest):
    operacion: Literal["Compras", "Ventas"]
    empresa: str = Field(min_length=1, max_length=200)
    extras: a_excel.Extras | None = None


@router.post("/a-excel/xubio/revisar")
def revisar_para_xubio(body: RevisarXubioRequest, clientes: ClientesRepository = Depends(get_clientes)) -> dict:
    """Dry-run antes de descargar o subir el .xls: número y tipo, y los nombres
    (proveedor por CUIT, productos y percepciones) contra lo que se trajo de Xubio."""
    from ...extraccion.conversor.revision_xubio import revisar
    from ...services import productos_xubio as productos_srv

    r = revisar(body.lectura, body.operacion, body.extras, productos_srv.guardados(body.empresa, clientes))
    return {"proveedor": r["proveedor"], "verificaciones": [v.model_dump() for v in r["verificaciones"]]}


class XubioAExcelRequest(LecturaRequest):
    operacion: Literal["Compras", "Ventas"]
    empresa: str = Field(min_length=1, max_length=200)


@router.post("/a-excel/xubio/preparar")
def preparar_xubio_a_excel(body: XubioAExcelRequest) -> dict:
    """El .zip para «Importar desde Mis Comprobantes (ARCA)» de Xubio. Solo lo arma:
    no abre Xubio (eso lo hace /convertir-aux/xubio con este .zip)."""
    from ...extraccion.conversor import xubio

    r = xubio.preparar(body.lectura, body.operacion, body.empresa)
    zip_ = r["zip"]
    return {
        "listo": r["listo"],
        "avisos": r["avisos"],
        "fila": r["fila"],
        "zip": {"nombre": zip_["nombre"], "contenido": base64.b64encode(zip_["contenido"]).decode("ascii")} if zip_ else None,
    }


@router.get("/a-excel/xubio/productos")
def productos_xubio(cliente: str, clientes: ClientesRepository = Depends(get_clientes)) -> dict:
    """Los productos de Xubio de la empresa (Compras y Ventas) que ya se trajeron."""
    from ...services import productos_xubio as productos_srv

    return productos_srv.guardados(cliente, clientes)


@router.get("/xubio/maestros/{cuit}")
def leer_maestro_xubio(cuit: str) -> dict:
    """El maestro de Xubio del cliente (proveedores, productos, percepciones) por su CUIT."""
    from ...services.maestros_xubio import limpiar_cuit
    from ...services.productos_xubio import maestros

    if not limpiar_cuit(cuit):
        raise HTTPException(status_code=422, detail={"mensaje": "El CUIT tiene que tener 11 dígitos."})
    return maestros.obtener(cuit).model_dump()


@router.put("/xubio/maestros/{cuit}", dependencies=[Depends(exigir_acceso_clientes)])
def guardar_maestro_xubio(cuit: str, body: dict) -> dict:
    """Reemplaza el maestro del cliente (para corregirlo a mano o cargarlo sin el bot)."""
    from pydantic import ValidationError

    from ...services.maestros_xubio import MaestroXubio, limpiar_cuit
    from ...services.productos_xubio import maestros

    if not limpiar_cuit(cuit):
        raise HTTPException(status_code=422, detail={"mensaje": "El CUIT tiene que tener 11 dígitos."})
    try:
        return maestros.guardar(cuit, MaestroXubio.model_validate(body)).model_dump()
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail={"mensaje": f"Maestro inválido: {str(exc)[:400]}"}) from exc


class TributosXubioRequest(BaseModel):
    empresa: str = Field(default="", max_length=200)
    descripciones: list[str] = Field(default_factory=list, max_length=200)


@router.post("/a-excel/xubio/tributos")
def tributos_xubio(body: TributosXubioRequest, clientes: ClientesRepository = Depends(get_clientes)) -> dict:
    """El catálogo de tributos de la empresa (fuente única de lo que se muestra y se
    exporta): `opciones` del desplegable y, para cada descripción leída, su concepto
    literal («» si no se reconoce y hay que elegirlo)."""
    from ...extraccion.conversor.percepciones import (
        opciones_tributo,
        resolver_tributo_xubio,
    )
    from ...extraccion.conversor.revision_xubio import catalogo_de
    from ...services import productos_xubio as productos_srv

    catalogo = catalogo_de(productos_srv.guardados(body.empresa, clientes)) if body.empresa else []
    return {
        "opciones": opciones_tributo(catalogo),
        "conceptos": [resolver_tributo_xubio(d[:200], catalogo) for d in body.descripciones],
    }


class ProductoXubioRequest(BaseModel):
    rubro: str = Field(default="", max_length=200)
    descripciones: list[str] = Field(default_factory=list, max_length=200)
    alicuotas: list[float] = Field(default_factory=list, max_length=200)
    lista: list[str] = Field(min_length=1, max_length=2000)


@router.post("/a-excel/xubio/elegir-producto")
def elegir_producto_xubio(body: ProductoXubioRequest) -> dict:
    """De la lista de Xubio de la empresa, el producto que corresponde a la factura
    (según su detalle y el rubro del emisor). Vacío si Gemini no está o no sabe."""
    from ...extraccion.conversor.rubro import elegir_producto

    return {"producto": elegir_producto(body.rubro, [d[:300] for d in body.descripciones], body.alicuotas, [p[:200] for p in body.lista])}


class ClienteXubioRequest(BaseModel):
    cliente: str = Field(min_length=1, max_length=200)


@router.post("/a-excel/xubio/productos")
def traer_productos_xubio(
    body: ClienteXubioRequest,
    clientes: ClientesRepository = Depends(get_clientes),
    creds: CredencialesXubioRepository = Depends(get_credenciales_xubio),
) -> dict:
    """Pide a la API de Xubio las listas de productos, proveedores y percepciones de la empresa."""
    from ...services import productos_xubio as productos_srv

    try:
        return productos_srv.traer(body.cliente, clientes, creds)
    except importacion_srv.ErrorImportacion as exc:
        raise HTTPException(status_code=exc.status, detail={"mensaje": exc.mensaje}) from exc


class SubirExcelXubioRequest(BaseModel):
    cliente: str = Field(min_length=1, max_length=200)
    operacion: Literal["Compras", "Ventas"]
    nombre: str = Field(default="", max_length=260)
    contenido: str = Field(min_length=1)  # base64 del .xls que devolvió /a-excel/generar
    # Volver a subir lo que el bot ya importó (o quizás): solo si la persona miró Xubio.
    repetir: bool = False


@router.post("/a-excel/xubio/subir")
def subir_excel_a_xubio(
    body: SubirExcelXubioRequest,
    clientes: ClientesRepository = Depends(get_clientes),
    creds: CredencialesXubioRepository = Depends(get_credenciales_xubio),
) -> dict:
    """Carga por la API de Xubio los comprobantes del .xls. La persona confirma antes, en la app."""
    try:
        datos = base64.b64decode(body.contenido, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=422, detail={"mensaje": "No se pudo leer el Excel."}) from exc
    try:
        return importacion_srv.subir_excel(body.cliente, body.operacion, body.nombre, datos, clientes, creds, repetir=body.repetir)
    except importacion_srv.ErrorImportacion as exc:
        raise HTTPException(status_code=exc.status, detail={"mensaje": exc.mensaje}) from exc


class PrepararRequest(BaseModel):
    comprobantes: list[Comprobante] = Field(min_length=1, max_length=5000)


@router.post("/comprobantes/preparar")
def preparar_comprobantes(body: PrepararRequest) -> dict:
    """Los comprobantes revisados, por cliente, como «Convertir AUX»: un .zip por operación."""
    return {"resultados": _resultados_b64(extraccion_srv.preparar(body.comprobantes))}


class CargarEnXubioRequest(BaseModel):
    cliente: str = Field(min_length=1)
    operacion: str
    zip: str  # base64 del .zip que devolvió /convertir-aux o /comprobantes/preparar
    # True: es el .zip que exportó ARCA en el control (csv-xubio): va sin tocar, con `nombre`.
    original: bool = False
    nombre: str | None = Field(default=None, max_length=300)
    repetir: bool = False


@router.post("/convertir-aux/xubio")
def cargar_en_xubio(
    body: CargarEnXubioRequest,
    clientes: ClientesRepository = Depends(get_clientes),
    creds: CredencialesXubioRepository = Depends(get_credenciales_xubio),
) -> dict:
    """Carga por la API de Xubio los comprobantes del CSV de ARCA que viene en el .zip."""
    try:
        datos = base64.b64decode(body.zip, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=422, detail={"mensaje": "No se pudo leer el .zip."}) from exc
    try:
        if body.original:
            return importacion_srv.subir_original(body.cliente, body.operacion, body.nombre or "", datos, clientes, creds, repetir=body.repetir)
        return importacion_srv.preparar(body.cliente, body.operacion, datos, clientes, creds, repetir=body.repetir)
    except importacion_srv.ErrorImportacion as exc:
        raise HTTPException(status_code=exc.status, detail={"mensaje": exc.mensaje}) from exc


@router.get("/xubio/lotes")
def lotes_xubio(cliente: str = "") -> list[dict]:
    """Las últimas cargas a Xubio, con el resumen de cada una."""
    return base_xubio.lotes(cliente)


@router.get("/xubio/lotes/{lote}")
def lote_xubio(lote: str) -> dict:
    """Una carga, con lo que pasó con cada comprobante."""
    if (datos := base_xubio.lote(lote)) is None:
        raise HTTPException(status_code=404, detail={"mensaje": "Esa carga no existe."})
    return datos


# --- Mail «Consultar al cliente» -----------------------------------------------


@router.post("/mail/pegar", status_code=status.HTTP_202_ACCEPTED)
def pegar_mail() -> dict:
    """Aprieta Ctrl+V en Gmail cuando se abre (el mail con la tabla ya está copiado).

    Solo con el backend en esta PC: en un servidor no hay teclado que apretar.
    """
    _solo_local()
    if not pegado.pegar_en_gmail():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"mensaje": "El pegado automático solo funciona en Windows."},
        )
    return {"ok": True}


class AdjuntoMail(BaseModel):
    nombre: str = Field(min_length=1, max_length=260)
    contenido: str = Field(max_length=20_000_000)  # base64


class BorradorMail(BaseModel):
    para: str = Field(default="", max_length=1000)
    asunto: str = Field(min_length=1, max_length=500)
    html: str = Field(min_length=1, max_length=5_000_000)
    texto: str = Field(default="", max_length=5_000_000)
    adjuntos: list[AdjuntoMail] = Field(default_factory=list, max_length=5)


@router.post("/mail/borrador", status_code=status.HTTP_201_CREATED)
def borrador_mail(body: BorradorMail) -> dict:
    """Deja el mail en «Borradores» de Gmail, con sus adjuntos. No lo manda."""
    _solo_local()
    try:
        adjuntos = [(a.nombre, base64.b64decode(a.contenido, validate=True)) for a in body.adjuntos]
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=422, detail={"mensaje": "El adjunto llegó dañado."}) from exc
    try:
        return gmail_borrador.crear(body.para, body.asunto, body.html, body.texto, adjuntos)
    except gmail_borrador.ErrorBorrador as exc:
        raise HTTPException(status_code=exc.status, detail={"mensaje": exc.mensaje}) from exc
