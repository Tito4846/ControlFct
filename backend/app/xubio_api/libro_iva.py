"""El Libro IVA de Ventas o Compras, armado con los comprobantes de la API.

Sale con la misma forma que el informe que exporta Xubio (hoja, renglones de arriba,
títulos en la fila 6, notas de crédito en negativo y una fila de totales al final): la
auditoría lo lee sin enterarse de que no lo bajó un navegador.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font

from ..core.archivos_excel import guardar_excel

ALICUOTAS = ("21", "10.5", "27", "2.5", "5")
IMPORTES = [
    *(t for a in ALICUOTAS for t in (f"Neto gravado {a}%", f"IVA {a}%")),
    "Retención IVA", "Percepción IVA", "Percepción IIBB", "Impuestos internos", "No gravado exento", "Total",
]

TIPOS = {
    "Compras": {1: "Factura", 2: "Nota Débito", 3: "Nota Crédito", 5: "Tique", 6: "Recibo", 99: "Otro Comprobante"},
    "Ventas": {
        1: "Factura", 2: "Nota Débito", 3: "Nota Crédito", 4: "Informe Diario de Cierre Z", 5: "Tique", 6: "Recibo",
        10: "Factura", 11: "Nota Débito", 12: "Nota Crédito",
    },
}
# Categorías de /percepcionBean. Ganancias y «otros» no tienen columna en el Libro IVA:
# como en el informe de Xubio, solo están en el total.
_COLUMNA_PERCEPCION = {3: "Percepción IVA", 10: "Percepción IIBB", 8: "Impuestos internos"}

Log = Callable[[str], None]


def num(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def ident(v) -> int | None:
    """El id de un objeto de la API ({ID, nombre, codigo, id})."""
    if not isinstance(v, dict):
        return None
    i = v.get("ID") if v.get("ID") is not None else v.get("id")
    return int(i) if i is not None else None


def cuit_con_guiones(cuit) -> str:
    texto = str(cuit or "").strip()
    d = re.sub(r"\D", "", texto)
    return f"{d[:2]}-{d[2:10]}-{d[10]}" if len(d) == 11 else texto


def tipo_de(c: dict, operacion: str) -> str:
    codigo = int(num(c.get("tipo")))
    if codigo in TIPOS[operacion]:
        return TIPOS[operacion][codigo]
    return "Otro Comprobante"


def cotizacion_de(c: dict) -> float:
    """Por cuánto multiplicar para tener pesos (1 si el comprobante ya está en pesos)."""
    cotizacion, total, en_pesos = num(c.get("cotizacion")), abs(num(c.get("importetotal"))), abs(num(c.get("importeMonPrincipal")))
    if cotizacion <= 0 or cotizacion == 1:
        return 1.0
    if total and en_pesos and abs(en_pesos - total) <= max(0.05, total * 0.0001):
        return 1.0
    return cotizacion


def _alicuota(neto: float, iva: float) -> str | None:
    if not neto:
        return None
    real = iva / neto * 100
    # Un renglón de pocos pesos tiene el IVA redondeado a centavos.
    margen = max(0.15, 1 / abs(neto))
    cerca = min(ALICUOTAS, key=lambda a: abs(float(a) - real))
    return cerca if abs(float(cerca) - real) <= margen else None


def importes_de(c: dict, percepciones: dict[int, dict]) -> tuple[dict[str, float], float]:
    """(columna -> importe en pesos con su signo, lo que no se pudo ubicar en ninguna)."""
    v = dict.fromkeys(IMPORTES, 0.0)
    sin_columna = 0.0
    total = num(c.get("importetotal"))
    items = [i for i in c.get("transaccionProductoItems") or [] if isinstance(i, dict)]
    for i in items:
        neto, iva, exento, suma = num(i.get("importe")), num(i.get("iva")), num(i.get("montoExento")), num(i.get("total"))
        if suma and iva:
            # «iva» viene en pesos; si las cuentas solo cierran tomándolo como %, es la alícuota.
            en_pesos = min(abs(neto + iva - suma), abs(neto + iva + exento - suma))
            como_pct = round(neto * iva / 100, 2)
            if en_pesos > 0.05 and min(abs(neto + como_pct - suma), abs(neto + como_pct + exento - suma)) <= 0.05:
                iva = como_pct
        if exento and suma and abs(neto + iva - suma) <= 0.05:
            neto -= exento  # el exento ya está adentro del importe
        v["No gravado exento"] += exento
        if not iva:
            v["No gravado exento"] += neto
        elif a := _alicuota(neto, iva):
            v[f"Neto gravado {a}%"] += neto
            v[f"IVA {a}%"] += iva
        # Con otra alícuota no hay columna: queda en `resto` y se avisa.
    if not items:
        iva = num(c.get("importeImpuestos"))
        if (a := _alicuota(num(c.get("importeGravado")), iva)) and iva:
            v[f"Neto gravado {a}%"], v[f"IVA {a}%"] = num(c.get("importeGravado")), iva
    for p in c.get("transaccionPercepcionItems") or []:
        concepto = (p or {}).get("percepcionImpuesto") or {}
        ficha = percepciones.get(ident(concepto) or 0, {})
        nombre = str(ficha.get("nombre") or concepto.get("nombre") or "").lower()
        columna = _COLUMNA_PERCEPCION.get(int(num(ficha.get("categoria"))))
        if columna == "Percepción IVA" and "retenc" in nombre:
            columna = "Retención IVA"
        if columna:
            v[columna] += num(p.get("importe"))
        else:
            sin_columna += num(p.get("importe"))  # está solo en el total: no es un error
    v["Total"] = total
    resto = total - sum(v[k] for k in IMPORTES if k != "Total") - sin_columna
    cambio = cotizacion_de(c)
    # El informe trae las notas de crédito en negativo.
    signo = -1 if int(num(c.get("tipo"))) in (3, 12) and total > 0 else 1
    return {k: round(x * cambio * signo, 2) + 0.0 for k, x in v.items()}, resto


def numero_de(c: dict) -> str:
    """«A-00001-00000005», como lo muestra Xubio."""
    numero = str(c.get("numeroDocumento") or "").strip()
    if m := re.fullmatch(r"([A-Za-z])\s*-?\s*(\d{1,5})\s*-\s*(\d{1,8})", numero):
        return f"{m[1].upper()}-{int(m[2]):05d}-{int(m[3]):08d}"
    return numero


def fecha_ar(v) -> str:
    try:
        return datetime.strptime(str(v or "")[:10], "%Y-%m-%d").strftime("%d/%m/%Y")
    except ValueError:
        return str(v or "")


def filas(comprobantes: list[dict], operacion: str, personas: dict[int, dict], percepciones: dict[int, dict], log: Log) -> list[list]:
    lado = "proveedor" if operacion == "Compras" else "cliente"
    salida, no_cierran, raros = [], [], set()
    for c in sorted(comprobantes, key=lambda c: (str(c.get("fecha") or ""), numero_de(c))):
        quien = c.get(lado) or {}
        ficha = personas.get(ident(quien) or 0, {})
        importes, resto = importes_de(c, percepciones)
        if abs(resto) > max(0.05, 0.01 * len(c.get("transaccionProductoItems") or [])):
            no_cierran.append(numero_de(c) or "sin número")
        if int(num(c.get("tipo"))) not in TIPOS[operacion]:
            raros.add(str(c.get("tipo")))
        salida.append([
            fecha_ar(c.get("fecha")), tipo_de(c, operacion), numero_de(c),
            str(quien.get("nombre") or ficha.get("nombre") or "").strip(),
            cuit_con_guiones(ficha.get("cuit") or ficha.get("CUIT")),
            str((ficha.get("categoriaFiscal") or {}).get("nombre") or ""),
            *(importes[k] for k in IMPORTES),
        ])
    if no_cierran:
        log(
            f"      [AVISO]: {operacion}: en {len(no_cierran)} comprobante(s) el detalle que dio Xubio no suma el total "
            f"({', '.join(no_cierran[:5])}{'…' if len(no_cierran) > 5 else ''}). Se usa el total; revisá el IVA de esos."
        )
    if raros:
        log(f"      [AVISO]: {operacion}: Xubio mandó tipos de comprobante desconocidos ({', '.join(sorted(raros))}): van como «Otro Comprobante».")
    return salida


def escribir(ruta: str | Path, operacion: str, desde: str, hasta: str, renglones: list[list]) -> None:
    persona = "Proveedor" if operacion == "Compras" else "Cliente"
    titulos = ["Fecha", "Tipo", "Comprobante", persona, "CUIT", "Condición IVA", *IMPORTES]
    wb = Workbook()
    ws = wb.active
    ws.title = f"Libro IVA {operacion}"
    ws.append(["Fecha desde:", desde])
    ws.append(["Fecha hasta:", hasta])
    ws.append(["Circuito contable:", "Todos"])
    ws.append(["Incluir pagos:" if operacion == "Compras" else "Incluir cobranzas:", "No"])
    ws.append([])
    ws.append(titulos)
    for celda in ws[6]:
        celda.font = Font(bold=True)
    for r in renglones:
        ws.append(r)
    ws.append([None] * 6 + [round(sum(r[i] for r in renglones), 2) for i in range(6, len(titulos))])
    for fila in ws.iter_rows(min_row=7, min_col=7):
        for celda in fila:
            celda.number_format = "#,##0.00"
    for celda in ws[ws.max_row]:
        celda.font = Font(bold=True)
    for letra, ancho in (("A", 18), ("B", 18), ("C", 20), ("D", 40), ("E", 16), ("F", 22)):
        ws.column_dimensions[letra].width = ancho
    guardar_excel(wb, ruta)
