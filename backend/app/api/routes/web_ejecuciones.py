"""Controles: 1er/2do control, ejecuciones, sus archivos, faltantes, hallazgos y «Aplicar cambios»."""

from __future__ import annotations

import base64
import binascii
import io
import re
import zipfile
from datetime import datetime
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from ...auditor.csv_arca import (
    PREFIJO_CSV,
    datos_del_nombre,
    excel_de,
    filas_para_mostrar,
    leer_faltantes_de_control,
    libro_sin_arca,
)
from ...core import config, dialogos
from ...core.controles import resumen_controles
from ...core.storage import ClientesRepository, CredencialesXubioRepository
from ...core.usuarios import Usuario, usuario_actual
from ...services import ejecuciones as ejecuciones_srv
from ...services import importacion_xubio as importacion_srv
from ...services import libros_propios as libros_propios_srv
from ..deps import get_clientes, get_credenciales_xubio
from ._local import solo_local as _solo_local

router = APIRouter(tags=["web"])


# --- Controles (1er / 2do control) ------------------------------------------------


class ControlesRequest(BaseModel):
    clientes: list[str] = Field(default_factory=list)
    desde: str = ""  # DD/MM/AAAA


@router.post("/controles")
def controles(
    body: ControlesRequest,
    clientes: ClientesRepository = Depends(get_clientes),
) -> dict:
    """Por cliente y operación: cuántos controles hubo en el período y cuál sigue."""
    try:
        datetime.strptime(body.desde, "%d/%m/%Y")
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail={"mensaje": "Fecha «desde» inválida (DD/MM/AAAA)."}
        ) from exc
    existentes = clientes.listar_publico()
    salida: dict[str, dict] = {}
    for nombre in dict.fromkeys(body.clientes):
        if nombre not in existentes:
            continue
        salida[nombre] = {
            op.lower(): resumen_controles(config.OUTPUT_DIR, nombre, body.desde, op)
            for op in ("Ventas", "Compras")
        }
    return salida




# --- Ejecuciones ---------------------------------------------------------------


class Pasos(BaseModel):
    arca: bool = True
    xubio: bool = True
    auditoria: bool = True


class PedidoEjecucion(BaseModel):
    clientes: list[str]
    desde: str
    hasta: str
    ventas: bool = True
    compras: bool = False
    pasos: Pasos = Field(default_factory=Pasos)
    carpeta: str = ""
    # Clientes sin Xubio (MATERIALES SAN FERNANDO): {cliente: {"Compras": id, "Ventas": id}}
    # con los Libros IVA que se cargaron a mano en /libros-propios.
    libros: dict[str, dict[str, str]] = Field(default_factory=dict)
    # Período u operaciones distintos para algunos clientes: {cliente: {"desde",
    # "hasta", "ventas", "compras"}}; lo que no viene sale del pedido general.
    por_cliente: dict[str, dict[str, str | bool]] = Field(default_factory=dict)


class LibroPropioRequest(BaseModel):
    nombre: str = Field(min_length=1)
    contenido: str = Field(min_length=1)  # base64 del Excel o CSV


@router.post("/libros-propios")
def subir_libro_propio(body: LibroPropioRequest) -> dict:
    """El Libro IVA del sistema del cliente (los que no usan Xubio), para el
    próximo control. Devuelve el id que va en ``libros`` del pedido."""
    try:
        datos = base64.b64decode(body.contenido, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=422, detail={"mensaje": "No se pudo leer el archivo."}) from exc
    try:
        return libros_propios_srv.guardar(body.nombre, datos)
    except libros_propios_srv.LibroPropioInvalido as exc:
        raise HTTPException(status_code=422, detail={"mensaje": exc.mensaje}) from exc


class Respuesta(BaseModel):
    accion: str


def _http_error(exc: ejecuciones_srv.ErrorEjecucion) -> HTTPException:
    return HTTPException(status_code=exc.estado, detail={"mensaje": exc.mensaje})


@router.get("/ejecuciones")
def listar_ejecuciones() -> list[dict]:
    return ejecuciones_srv.listar()


@router.get("/ejecuciones/activa")
def ejecucion_activa() -> dict | None:
    ej = ejecuciones_srv.activa()
    return ej.resumen() if ej else None


@router.post("/ejecuciones", status_code=status.HTTP_201_CREATED)
def iniciar_ejecucion(
    pedido: PedidoEjecucion,
    usuario: Usuario = Depends(usuario_actual),
    clientes: ClientesRepository = Depends(get_clientes),
    creds: CredencialesXubioRepository = Depends(get_credenciales_xubio),
) -> dict:
    datos = pedido.model_dump()
    if config.LOGIN:
        datos["carpeta"] = ""  # en el servidor no se elige dónde escribir
    try:
        ej = ejecuciones_srv.iniciar(usuario.nombre, datos, clientes, creds)
    except ejecuciones_srv.ErrorEjecucion as exc:
        raise _http_error(exc) from exc
    return ej.detalle()


@router.get("/ejecuciones/{ejecucion_id}")
def ver_ejecucion(ejecucion_id: str, log_desde: int = 0) -> dict:
    try:
        return ejecuciones_srv.obtener(ejecucion_id).detalle(log_desde)
    except ejecuciones_srv.ErrorEjecucion as exc:
        raise _http_error(exc) from exc


@router.delete("/ejecuciones/{ejecucion_id}", status_code=status.HTTP_204_NO_CONTENT)
def eliminar_ejecucion(ejecucion_id: str) -> Response:
    """Solo del historial: los archivos que generó quedan en sus carpetas."""
    try:
        ejecuciones_srv.eliminar(ejecucion_id)
    except ejecuciones_srv.ErrorEjecucion as exc:
        raise _http_error(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/ejecuciones/{ejecucion_id}/respuesta")
def responder_ejecucion(ejecucion_id: str, respuesta: Respuesta) -> dict:
    try:
        ej = ejecuciones_srv.obtener(ejecucion_id)
        ejecuciones_srv.responder_pausa(ej, respuesta.accion)
    except ejecuciones_srv.ErrorEjecucion as exc:
        raise _http_error(exc) from exc
    return ej.resumen()


@router.post("/ejecuciones/{ejecucion_id}/cancelar")
def cancelar_ejecucion(ejecucion_id: str) -> dict:
    try:
        ej = ejecuciones_srv.obtener(ejecucion_id)
        ejecuciones_srv.cancelar(ej)
    except ejecuciones_srv.ErrorEjecucion as exc:
        raise _http_error(exc) from exc
    return ej.resumen()


@router.post("/ejecuciones/{ejecucion_id}/frenar")
def frenar_ejecucion(ejecucion_id: str) -> dict:
    """Para al terminar el paso en curso; lo que falta se sigue con «reanudar»."""
    try:
        ej = ejecuciones_srv.obtener(ejecucion_id)
        ejecuciones_srv.frenar(ej)
    except ejecuciones_srv.ErrorEjecucion as exc:
        raise _http_error(exc) from exc
    return ej.resumen()


@router.post("/ejecuciones/{ejecucion_id}/reanudar")
def reanudar_ejecucion(
    ejecucion_id: str,
    usuario: Usuario = Depends(usuario_actual),
    clientes: ClientesRepository = Depends(get_clientes),
    creds: CredencialesXubioRepository = Depends(get_credenciales_xubio),
) -> dict:
    """Sigue un control frenado con los clientes y los pasos que le quedaron."""
    try:
        ej = ejecuciones_srv.reanudar(ejecucion_id, usuario.nombre, clientes, creds)
    except ejecuciones_srv.ErrorEjecucion as exc:
        raise _http_error(exc) from exc
    return ej.resumen()


@router.get("/ejecuciones/{ejecucion_id}/clientes/{indice}/archivos/{nombre}")
def descargar_archivo_ejecucion(
    ejecucion_id: str, indice: int, nombre: str
) -> FileResponse:
    try:
        ej = ejecuciones_srv.obtener(ejecucion_id)
        archivo = ejecuciones_srv.ruta_archivo(ej, indice, nombre)
    except ejecuciones_srv.ErrorEjecucion as exc:
        raise _http_error(exc) from exc
    return FileResponse(archivo, filename=archivo.name)


@router.get("/ejecuciones/{ejecucion_id}/clientes/{indice}/archivos/{nombre}/vista")
def ver_archivo_ejecucion(ejecucion_id: str, indice: int, nombre: str) -> dict:
    """El archivo como tabla (hojas y filas), para mirarlo sin descargarlo."""
    from ...core import vista_archivo

    try:
        ej = ejecuciones_srv.obtener(ejecucion_id)
        archivo = ejecuciones_srv.ruta_archivo(ej, indice, nombre)
    except ejecuciones_srv.ErrorEjecucion as exc:
        raise _http_error(exc) from exc
    try:
        return vista_archivo.vista(archivo)
    except vista_archivo.SinVista as exc:
        raise HTTPException(status_code=415, detail={"mensaje": str(exc)}) from exc


_AUX_CONTROL = re.compile(r"^(?:AUX - )?Control de facturas (Ventas|Compras)\b.*\.xlsx?$", re.IGNORECASE)


def _aux_activos(nombres: list[str]) -> dict[str, str]:
    """Por operación, el AUX que vale: el corregido («Aplicar cambios») si lo hay."""
    activos: dict[str, str] = {}
    for nombre in nombres:
        m = _AUX_CONTROL.match(nombre)
        if not m:
            continue
        op = m.group(1).capitalize()
        if op not in activos or ejecuciones_srv.es_corregido(nombre):
            activos[op] = nombre
    return activos


def _sin_total_cero(filas: list[dict]) -> list[dict]:
    """Un comprobante con total 0 no falta en ningún lado: no se muestra (también en
    los AUX armados antes de que el control los descartara)."""
    return [f for f in filas if not (isinstance(f.get("total"), (int, float)) and abs(f["total"]) <= 0.02)]


@router.get("/ejecuciones/{ejecucion_id}/clientes/{indice}/faltantes")
def faltantes_ejecucion(ejecucion_id: str, indice: int) -> dict:
    """Lo que no cruzó, tal como está en cada AUX del cliente:
    - «sin_libro»: partidas de ARCA no encontradas en el Libro IVA (hoja «Faltantes en
      Libro IVA …»; es lo mismo que sube «Subir a Xubio»).
    - «sin_arca»: partidas del Libro IVA no encontradas en ARCA (bloque al pie de la
      primera hoja).
    Cada uno: {«Compras»: [filas], …}."""
    try:
        ej = ejecuciones_srv.obtener(ejecucion_id)
        if not 0 <= indice < len(ej.clientes):
            raise ejecuciones_srv.ErrorEjecucion("Ese cliente no es de esta ejecución.", 404)
        salida: dict[str, dict[str, list[dict]]] = {"sin_libro": {}, "sin_arca": {}}
        for op, nombre in _aux_activos([a["nombre"] for a in ej.clientes[indice].archivos]).items():
            ruta = ejecuciones_srv.ruta_archivo(ej, indice, nombre)
            # Un AUX (o un bloque) ilegible no corta lo demás.
            try:
                salida["sin_libro"][op] = _sin_total_cero(filas_para_mostrar(ruta).get(op, []))
            except Exception:
                pass
            try:
                salida["sin_arca"][op] = _sin_total_cero(libro_sin_arca(ruta, op))
            except Exception:
                pass
    except ejecuciones_srv.ErrorEjecucion as exc:
        raise _http_error(exc) from exc
    return salida


@router.get("/ejecuciones/{ejecucion_id}/clientes/{indice}/faltantes-excel")
def faltantes_excel_ejecucion(ejecucion_id: str, indice: int, operacion: str | None = None) -> dict:
    """Las partidas de ARCA no encontradas en el Libro IVA en un .xlsx (una hoja por
    operación, columnas de «Mis Comprobantes»), para adjuntar al mail que le pide al
    cliente que las cargue. Con ``operacion``, solo esa. {nombre, contenido (base64)}."""
    if operacion is not None and operacion not in ("Ventas", "Compras"):
        raise HTTPException(status_code=422, detail={"mensaje": "Operación desconocida."})
    try:
        ej = ejecuciones_srv.obtener(ejecucion_id)
        if not 0 <= indice < len(ej.clientes):
            raise ejecuciones_srv.ErrorEjecucion("Ese cliente no es de esta ejecución.", 404)
        tablas = {}
        periodo = ""
        for op, nombre in _aux_activos([a["nombre"] for a in ej.clientes[indice].archivos]).items():
            if operacion and op != operacion:
                continue
            tabla = leer_faltantes_de_control(ejecuciones_srv.ruta_archivo(ej, indice, nombre), op)
            if len(tabla):
                tablas[op] = tabla
                periodo = periodo or datos_del_nombre(nombre)[1]
    except ejecuciones_srv.ErrorEjecucion as exc:
        raise _http_error(exc) from exc
    if not tablas:
        raise HTTPException(status_code=404, detail={"mensaje": "No hay partidas de ARCA no encontradas en el Libro IVA."})
    cliente = ej.clientes[indice].nombre
    nombre = f"{PREFIJO_CSV} - {cliente}" + (f" - {periodo}" if periodo else "") + ".xlsx"
    return {"nombre": nombre, "contenido": base64.b64encode(excel_de(tablas)).decode("ascii")}


class CsvXubioRequest(BaseModel):
    operacion: Literal["Ventas", "Compras"]
    # Destildadas en la pantalla («CUIT|comprobante»): no van a Xubio.
    excluir: list[str] = Field(default_factory=list, max_length=5000)


@router.post("/ejecuciones/{ejecucion_id}/clientes/{indice}/csv-xubio")
def csv_xubio_ejecucion(ejecucion_id: str, indice: int, body: CsvXubioRequest) -> dict:
    """«Subir a Xubio» desde un control: el .zip que exportó ARCA con «CSV» en ese
    control, con su nombre y su CSV de adentro tal cual, pero solo con las líneas de
    los comprobantes tildados (los que no están en el Libro IVA). Subir el período
    entero mandaba de nuevo lo que ya está en Xubio y la importación fallaba o quedaba
    a medias. Con ``MODULONUEVO_XUBIO_ARCHIVO_ENTERO=1`` va el archivo entero, como antes.
    Devuelve un ResultadoConversion, como /convertir-aux, con ``zips[op].original = True``."""
    import os

    from ...auditor.csv_arca import clave_fila, filas_de_tabla
    from ...auditor.csv_original import CsvArcaIlegible, claves_de_faltantes, filtrar_csv_arca, zip_como_arca

    op = body.operacion
    try:
        ej = ejecuciones_srv.obtener(ejecucion_id)
        if not 0 <= indice < len(ej.clientes):
            raise ejecuciones_srv.ErrorEjecucion("Ese cliente no es de esta ejecución.", 404)
        aux = _aux_activos([a["nombre"] for a in ej.clientes[indice].archivos]).get(op)
        rutas = ejecuciones_srv.originales_arca_de(ej, indice, op)
    except ejecuciones_srv.ErrorEjecucion as exc:
        raise _http_error(exc) from exc

    cliente = ej.clientes[indice].nombre
    periodo = datos_del_nombre(aux)[1] if aux else None
    item: dict = {"cliente": cliente, "periodo": periodo, "archivos": [r.name for r in rutas], "partidas": {}, "filas": {}, "zips": {}, "excel": None, "avisos": [], "error": None}
    if len(rutas) > 1:
        item["error"] = (
            f"ARCA entregó el CSV de {op} en {len(rutas)} partes (el período se pidió en tramos). "
            "Subilas a Xubio a mano desde la carpeta del control: " + ", ".join(r.name for r in rutas)
        )
        return {"resultados": [item]}
    ruta = rutas[0]
    try:
        contenido = ruta.read_bytes()
        nombre = importacion_srv.nombre_original(ruta.name, contenido)
        with zipfile.ZipFile(io.BytesIO(contenido)) as z:
            (csv_adentro,) = [n for n in z.namelist() if n.lower().endswith(".csv")]
            comprobantes = sum(1 for linea in z.read(csv_adentro).splitlines()[1:] if linea.strip())
    except (importacion_srv.ErrorImportacion, zipfile.BadZipFile, ValueError, OSError) as exc:
        item["error"] = f"No se pudo leer el archivo de ARCA «{ruta.name}»: {getattr(exc, 'mensaje', exc)}"
        return {"resultados": [item]}

    entero = os.getenv("MODULONUEVO_XUBIO_ARCHIVO_ENTERO", "").strip().lower() in ("1", "true", "si", "sí")
    if aux and not entero:
        tabla = leer_faltantes_de_control(ejecuciones_srv.ruta_archivo(ej, indice, aux), op)
        buscadas = claves_de_faltantes(tabla, op, set(body.excluir))
        if not buscadas:
            item["partidas"][op] = 0
            item["avisos"].append(f"{op}: no hay comprobantes para subir (se destildaron todos).")
            return {"resultados": [item]}
        try:
            filtrado, faltan = filtrar_csv_arca(contenido, op, buscadas)
        except CsvArcaIlegible as exc:
            item["error"] = f"No se pudo leer el archivo de ARCA «{ruta.name}»: {exc}"
            return {"resultados": [item]}
        nuevo = zip_como_arca(contenido, filtrado)
        if nuevo is None:
            item["error"] = f"El archivo de ARCA «{ruta.name}» no es el .zip de siempre: volvé a correr el control."
            return {"resultados": [item]}
        quedan = set(buscadas.values()) - set(faltan)
        van = [clave_fila(fila, op) in quedan for _, fila in tabla.iterrows()]
        # Las líneas que lleva el archivo (una factura y su NC con el mismo número
        # comparten «CUIT|comprobante» pero son dos líneas).
        n_van = len(buscadas) - len(faltan)
        item["partidas"][op] = n_van
        item["filas"][op] = filas_de_tabla(tabla[van], op)
        if n_van:
            item["zips"][op] = {"nombre": nombre, "contenido": base64.b64encode(nuevo).decode("ascii"), "original": True}
            item["avisos"].append(
                f"{op}: va el archivo de ARCA solo con los {n_van} comprobante(s) tildados "
                f"(de {comprobantes} del período); lo que ya está en Xubio no se vuelve a subir."
            )
        else:
            item["avisos"].append(f"{op}: ninguno de los tildados está en el archivo de ARCA: no hay nada para subir.")
        if faltan:
            item["avisos"].append(
                f"{op}: {len(faltan)} no están en el archivo de ARCA y no van ({', '.join(faltan[:5])}"
                + ("…" if len(faltan) > 5 else "") + "). Cargalos a mano o volvé a correr el control."
            )
        return {"resultados": [item]}

    item["partidas"][op] = comprobantes
    item["zips"][op] = {"nombre": nombre, "contenido": base64.b64encode(contenido).decode("ascii"), "original": True}
    if aux:
        tabla = leer_faltantes_de_control(ejecuciones_srv.ruta_archivo(ej, indice, aux), op)
        item["filas"][op] = filas_de_tabla(tabla, op)
        item["avisos"].append(
            f"{op}: va el archivo de ARCA completo, sin tocar: {comprobantes} comprobante(s) del período "
            f"({len(tabla)} no están en el Libro IVA)."
        )
    return {"resultados": [item]}


class BloqueHallazgo(BaseModel):
    """Un hallazgo tal como se ve en la ventana (lo arma el frontend)."""

    cliente: str = Field(default="", max_length=200)
    operacion: str = Field(default="", max_length=20)
    insignia: str = Field(default="", max_length=40)
    titulo: str = Field(default="", max_length=500)
    que_hacer: str = Field(default="", max_length=1000)
    detalle: str = Field(default="", max_length=5000)
    columnas: list[str] = Field(default_factory=list, max_length=60)
    filas: list[list[str | float | int | None]] = Field(default_factory=list, max_length=5000)


class HallazgosExcelRequest(BaseModel):
    cliente: str | None = Field(default=None, max_length=200)
    bloques: list[BloqueHallazgo] = Field(min_length=1, max_length=2000)


@router.post("/ejecuciones/{ejecucion_id}/hallazgos-excel")
def hallazgos_excel_ejecucion(ejecucion_id: str, pedido: HallazgosExcelRequest) -> dict:
    """Los hallazgos del control en un .xlsx, para guardarlos como registro: cada uno
    como se ve en la ventana, sin estilos. {nombre, contenido (base64)}."""
    from ...auditor.registro_hallazgos import excel_hallazgos

    try:
        ej = ejecuciones_srv.obtener(ejecucion_id)
    except ejecuciones_srv.ErrorEjecucion as exc:
        raise _http_error(exc) from exc
    desde, hasta = str(ej.parametros.get("desde") or ""), str(ej.parametros.get("hasta") or "")
    periodo = f"{desde} al {hasta}" if desde and hasta else desde or hasta
    mes = f"{hasta[3:5]}-{hasta[8:10]}" if len(hasta) == 10 else ""
    cliente = pedido.cliente
    nombre = "Hallazgos" + (f" - {cliente}" if cliente else "") + (f" - {mes}" if mes else "") + ".xlsx"
    contenido = excel_hallazgos([b.model_dump() for b in pedido.bloques], periodo)
    return {"nombre": nombre, "contenido": base64.b64encode(contenido).decode("ascii")}


class CambioElegido(BaseModel):
    """Un dato de ARCA para escribir en el Libro IVA (un par de «Error»)."""

    model_config = ConfigDict(populate_by_name=True)

    cliente: str = Field(min_length=1, max_length=200)
    operacion: str = Field(pattern="^(Ventas|Compras)$")
    campo: str = Field(pattern="^(letra|tipo|importe|cuit)$")
    # La CUIT y el comprobante como están en el Libro IVA (la fila a corregir).
    # Vacía en ventas a consumidor final (Xubio no siempre le pone CUIT).
    cuit: str = Field(default="", max_length=20)
    pv: int = Field(ge=0, le=99999)
    numero: int = Field(ge=0, le=99999999)
    comprobante: str = Field(default="", max_length=40)
    valor_arca: str | float = Field(alias="valorArca")


class AplicarCambiosRequest(BaseModel):
    cambios: list[CambioElegido] = Field(min_length=1, max_length=2000)


@router.post("/ejecuciones/{ejecucion_id}/aplicar-cambios")
def aplicar_cambios_ejecucion(
    ejecucion_id: str,
    pedido: AplicarCambiosRequest,
    _usuario: Usuario = Depends(usuario_actual),
) -> dict:
    """Escribe los datos de ARCA elegidos en el Libro IVA del control,
    vuelve a cruzar con ARCA sobre el mismo AUX y devuelve los hallazgos nuevos."""
    try:
        ej = ejecuciones_srv.obtener(ejecucion_id)
        return ejecuciones_srv.aplicar_cambios(ej, [c.model_dump() for c in pedido.cambios])
    except ejecuciones_srv.ErrorEjecucion as exc:
        raise _http_error(exc) from exc


class SubidoRequest(BaseModel):
    operacion: str = Field(pattern="^(Ventas|Compras)$")
    # «xubio»: lo cargó la app; «manual»: lo dijo la persona; null: deshacer.
    como: str | None = Field(default=None, pattern="^(xubio|manual)$")


@router.post("/ejecuciones/{ejecucion_id}/clientes/{indice}/subido")
def marcar_subido_ejecucion(
    ejecucion_id: str,
    indice: int,
    pedido: SubidoRequest,
    _usuario: Usuario = Depends(usuario_actual),
) -> dict:
    """Anota que los faltantes de esa operación ya se cargaron (o lo deshace)."""
    try:
        ej = ejecuciones_srv.obtener(ejecucion_id)
        return ejecuciones_srv.marcar_subido(ej, indice, pedido.operacion, pedido.como)
    except ejecuciones_srv.ErrorEjecucion as exc:
        raise _http_error(exc) from exc




@router.get("/ejecuciones/{ejecucion_id}/clientes/{indice}/archivos.zip")
def descargar_zip_ejecucion(ejecucion_id: str, indice: int) -> Response:
    """Todos los archivos del cliente en un .zip con <Cliente>/<mmaaaa>/(Ventas|Compras)/."""
    try:
        ej = ejecuciones_srv.obtener(ejecucion_id)
        nombre, datos = ejecuciones_srv.zip_de_archivos(ej, indice)
    except ejecuciones_srv.ErrorEjecucion as exc:
        raise _http_error(exc) from exc
    return Response(
        content=datos,
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename*=utf-8''{quote(nombre)}"},
    )


@router.post("/ejecuciones/{ejecucion_id}/clientes/{indice}/archivos/{nombre}/guardar")
def guardar_archivo_ejecucion(ejecucion_id: str, indice: int, nombre: str) -> dict:
    """Abre en la PC del servidor «Guardar como» y copia ahí ese archivo."""
    _solo_local()
    try:
        ej = ejecuciones_srv.obtener(ejecucion_id)
        ejecuciones_srv.ruta_archivo(ej, indice, nombre)  # que exista antes de abrir la ventana
        destino = dialogos.guardar_como(nombre)
        if destino is None:
            return {"cancelado": True}
        return ejecuciones_srv.guardar_archivo(ej, indice, nombre, destino)
    except ejecuciones_srv.ErrorEjecucion as exc:
        raise _http_error(exc) from exc


@router.post("/ejecuciones/{ejecucion_id}/clientes/{indice}/exportar")
def exportar_archivos_ejecucion(ejecucion_id: str, indice: int, ventana: bool = True) -> dict:
    """«Descargar todos»: abre en la PC del servidor la ventana para elegir carpeta y
    copia los archivos a `<elegida>/<mmaaaa>/` (si se elige Descargas misma, a
    `<Descargas>/<Cliente>/<mmaaaa>/`). Si se cierra sin elegir, no se copia nada
    (`cancelado`). Con `ventana=false` van directo a Descargas, sin preguntar."""
    _solo_local()
    try:
        ej = ejecuciones_srv.obtener(ejecucion_id)
        ejecuciones_srv.archivos_del_cliente(ej, indice)  # que haya algo antes de abrir la ventana
        destino = None
        if ventana:
            destino = dialogos.elegir_carpeta("Elegí la carpeta donde guardar los archivos del control")
            if destino is None:
                return {"cancelado": True}
        return ejecuciones_srv.exportar_archivos(ej, indice, destino)
    except ejecuciones_srv.ErrorEjecucion as exc:
        raise _http_error(exc) from exc
