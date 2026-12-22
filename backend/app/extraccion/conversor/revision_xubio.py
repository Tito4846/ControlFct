"""Revisión previa (dry-run) del .xls de importación, antes de descargarlo o subirlo.

Lo que Xubio rechaza o carga mal y se puede ver sin abrirlo:
- el número: punto de venta en 00000 y la letra que no coincide con el tipo;
- el tipo: Xubio solo importa 1 factura, 2 nota de débito, 3 nota de crédito (5 tique en compras);
- los nombres contra los maestros que se trajeron de Xubio (data/xubio_productos.json):
  el proveedor (cruzado por CUIT), los productos/servicios y las percepciones.
  Si un maestro no se trajo, se avisa que no se pudo revisar (no se da por bueno).
"""

from __future__ import annotations

import difflib
import re
import unicodedata

from .datos import Lectura, Verificacion
from .exportar import (
    PUNTO_DE_VENTA_DEFECTO,
    Extras,
    _codigo_arca,
    filas_compras,
    filas_importacion,
    letra_del_tipo,
    partes_numero,
    tributos_compras,
    tributos_xubio,
)
from .percepciones import catalogo_cliente, es_internos, opciones_tributo
from .tipos_xubio import DESPACHO, TIPOS_XUBIO, tipo_xubio


def _clave(x: str) -> str:
    x = unicodedata.normalize("NFD", (x or "").lower())
    return re.sub(r"\s+", " ", "".join(c for c in x if not unicodedata.combining(c))).strip()


def _cuit(x: str) -> str:
    return re.sub(r"\D", "", x or "")


def _parecido(nombre: str, lista: list[str]) -> str | None:
    """El nombre de la lista que es el mismo salvo mayúsculas/acentos, o uno muy parecido."""
    por_clave = {_clave(n): n for n in lista}
    if (igual := por_clave.get(_clave(nombre))) is not None:
        return igual
    cerca = difflib.get_close_matches(_clave(nombre), list(por_clave), n=1, cutoff=0.85)
    return por_clave[cerca[0]] if cerca else None


def _nombres(maestro: dict, clave: str) -> list[str]:
    return [p["nombre"] for p in maestro.get(clave) or [] if p.get("nombre")]


def catalogo_de(maestro: dict) -> list[str]:
    """Los tributos del cliente en Xubio: sus percepciones y los productos (de compras o
    ventas) que son percepciones o impuestos internos; nunca retenciones."""
    return catalogo_cliente(_nombres(maestro, "Percepciones") + _nombres(maestro, "Compras") + _nombres(maestro, "Ventas"))


def proveedor_de_xubio(lectura: Lectura, maestro: dict) -> str:
    """El nombre del proveedor tal cual está en Xubio, buscado por el CUIT del emisor; "" si no está."""
    cuit = _cuit(lectura.encabezado.get("emisor_cuit", ""))
    if len(cuit) != 11:
        return ""
    return next((p["nombre"] for p in maestro.get("Proveedores") or [] if _cuit(p.get("cuit", "")) == cuit), "")


def _v(campo: str, nivel: str, titulo: str, mensaje: str, opciones: list[str] | None = None) -> Verificacion:
    return Verificacion(campo=campo, nivel=nivel, titulo=titulo, mensaje=mensaje, opciones=opciones or [])


def revisar_numero_y_tipo(lectura: Lectura, operacion: str) -> list[Verificacion]:
    e = lectura.encabezado
    salida: list[Verificacion] = []
    tipo = e.get("tipo", "")
    elegido = (e.get("tipo_xubio") or "").strip()
    if elegido and elegido not in TIPOS_XUBIO:
        salida.append(_v("tipo_xubio", "error", "Tipo no válido para Xubio",
                         f"«{elegido}» no es un tipo de Xubio: elegí uno del desplegable."))
    if tipo_xubio(lectura) == DESPACHO:
        # El número es el del despacho aduanero (26001IC04012345A): sin letra ni punto de venta.
        if not e.get("numero", "").strip():
            salida.append(_v("numero", "error", "Falta el número", "Falta el número del despacho de importación."))
        return salida
    partes = partes_numero(e.get("numero", ""))
    if not partes:
        salida.append(_v("numero", "error", "Número inválido",
                         f"El número «{e.get('numero', '')}» no tiene la forma 00001-00000001."))
    else:
        pv, nro = partes
        if int(pv) == 0:
            salida.append(_v("numero", "aviso", "Punto de venta en 0",
                             f"El punto de venta vino en 00000: se exporta como {PUNTO_DE_VENTA_DEFECTO}. Revisalo en la factura."))
        if int(nro) == 0:
            salida.append(_v("numero", "error", "Número en 0", "El número de comprobante vino en 00000000."))
    # La letra: la del código de ARCA, la del texto del tipo y la que trae el número tienen que ser la misma.
    letras = {}
    if _codigo_arca(tipo) is not None and (l := letra_del_tipo(tipo)):
        letras["el código del tipo"] = l
    if m := re.search(r"\b([ABCEM])\s*$", tipo or ""):
        letras["el nombre del tipo"] = m.group(1)
    if m := re.match(r"\s*([A-Z])\s*-", e.get("numero", "")):
        letras["el número"] = m.group(1)
    if len(set(letras.values())) > 1:
        detalle = ", ".join(f"{d}: {l}" for d, l in letras.items())
        salida.append(_v("tipo", "error", "Letra y tipo no coinciden",
                         f"La letra del comprobante no coincide ({detalle}). Corregí el tipo o el número antes de exportar."))
    elif not letras:
        salida.append(_v("tipo", "aviso", "Sin letra", "No se sabe la letra del comprobante (A, B, C o M): el número sale sin letra."))
    return salida


def revisar(lectura: Lectura, operacion: str, extras: Extras | None, maestro: dict) -> dict:
    """{"proveedor": nombre en Xubio o "", "verificaciones": [...]} — lo que falta o no coincide."""
    extras = extras or Extras()
    salida = revisar_numero_y_tipo(lectura, operacion)
    proveedor = ""

    if operacion == "Compras":
        emisor = lectura.encabezado.get("emisor", "")
        if not maestro.get("Proveedores"):
            salida.append(_v("emisor", "aviso", "Proveedores sin revisar",
                             "No se trajo la lista de proveedores de Xubio: no se pudo revisar el proveedor. Actualizá la lista de Xubio."))
        elif proveedor := proveedor_de_xubio(lectura, maestro):
            if proveedor != emisor:
                salida.append(_v("emisor", "ok", "Proveedor de Xubio",
                                 f"El CUIT es de «{proveedor}» en Xubio: se exporta con ese nombre (la factura dice «{emisor}»)."))
        else:
            cuit = lectura.encabezado.get("emisor_cuit", "") or "sin CUIT"
            salida.append(_v("emisor", "error", "Proveedor no está en Xubio",
                             f"No hay ningún proveedor con CUIT {cuit} en Xubio: dalo de alta antes de importar «{emisor}»."))
        conceptos = catalogo_de(maestro)
        filas = filas_compras(lectura, extras, proveedor, conceptos)
        tributos = {n for n, _ in tributos_compras(lectura, conceptos)}
    else:
        conceptos = catalogo_de(maestro)
        filas = filas_importacion(lectura, operacion, extras)
        tributos = {n for n, _ in tributos_xubio(lectura, conceptos) if not es_internos(n)}

    productos = _nombres(maestro, operacion)
    nombres = list(dict.fromkeys(f[10] for f in filas[1:] if f[10] and f[10] not in tributos))
    if not productos:
        salida.append(_v("items", "aviso", "Productos sin revisar",
                         f"No se trajo la lista de productos de {operacion} de Xubio: no se pudieron revisar."))
    else:
        for nombre in nombres:
            if nombre in productos:
                continue
            similar = _parecido(nombre, productos)
            mensaje = f"«{nombre}» no está en los productos de {operacion} de Xubio."
            salida.append(_v("items", "error", "Producto no está en Xubio",
                             mensaje + (f" ¿Es «{similar}»? Tiene que ir escrito igual." if similar else ""),
                             [similar] if similar else []))

    # Cada tributo tiene que ser un concepto válido: del catálogo del cliente o estándar
    # de Xubio. Si no, no se deja exportar (la pantalla marca la fila en rojo).
    validos = opciones_tributo(conceptos)
    for nombre in sorted(tributos):
        if nombre not in validos:
            salida.append(_v("tributos", "error", "Concepto de tributo no válido",
                             f"«{nombre}» no es un concepto de Xubio: elegilo en el desplegable de Otros tributos."))
    if tributos and not conceptos:
        salida.append(_v("tributos", "aviso", "Tributos con nombres estándar",
                         "No se trajo el catálogo del cliente de Xubio: los tributos van con los nombres estándar de Xubio."))
    return {"proveedor": proveedor, "verificaciones": salida}
