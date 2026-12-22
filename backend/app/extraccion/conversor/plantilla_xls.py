"""Rellenar el modelo de importación de Xubio tal cual (Excel 97-2003, BIFF8).

Xubio rechaza un .xls armado de cero aunque tenga las mismas columnas, así que se
abre el archivo original (plantillas/) y se cambian solamente las filas de la hoja:
la tabla de textos (SST), las celdas y sus índices. El resto queda byte por byte
como lo bajó el estudio: los formatos, la hoja, las propiedades del documento y el
contenedor OLE.
"""

from __future__ import annotations

import struct
from datetime import date, datetime
from pathlib import Path

PLANTILLAS = Path(__file__).with_name("plantillas")
PLANTILLA_COMPRAS = PLANTILLAS / "ej-importacion-compras.xls"

# Registros BIFF8 que se tocan.
BOF, EOF, BOUNDSHEET, SST, EXTSST, CONTINUE = 0x809, 0x0A, 0x85, 0xFC, 0xFF, 0x3C
INDEX, DEFCOLWIDTH, DIMENSIONS, ROW, DBCELL = 0x20B, 0x55, 0x200, 0x208, 0xD7
CELDAS = {0x201, 0x203, 0x204, 0x205, 0x206, 0x27E, 0xBD, 0xBE, 0xFD, 0x207, 0x221, 0x4BC}
MAX_DATOS = 8224  # lo más que entra en un registro (el resto va en CONTINUE)

# Contenedor OLE (Compound File Binary).
LIBRE, FIN_CADENA, SECTOR_FAT = 0xFFFFFFFF, 0xFFFFFFFE, 0xFFFFFFFD


# --- Contenedor OLE ------------------------------------------------------------

def _leer_ole(datos: bytes) -> tuple[bytes, list[bytearray], dict[int, bytes]]:
    """(cabecera, entradas del directorio, contenido de cada stream por entrada)."""
    if datos[:8] != bytes.fromhex("d0cf11e0a1b11ae1"):
        raise ValueError("La plantilla no es un .xls (Excel 97-2003).")
    cab = datos[:512]
    tam = 1 << struct.unpack_from("<H", cab, 30)[0]
    n_fat, dir_ini = struct.unpack_from("<II", cab, 44)
    corte = struct.unpack_from("<I", cab, 56)[0]
    n_difat = struct.unpack_from("<I", cab, 72)[0]
    if tam != 512 or n_fat > 109 or n_difat:
        raise ValueError("Formato de plantilla no soportado.")

    def sector(i: int) -> bytes:
        return datos[512 + i * tam: 512 + (i + 1) * tam]

    fat: list[int] = []
    for s in struct.unpack_from(f"<{n_fat}I", cab, 76):
        fat += struct.unpack(f"<{tam // 4}I", sector(s))

    def cadena(i: int) -> bytes:
        partes, vistos = [], set()
        while i < 0xFFFFFFFA and i not in vistos:
            vistos.add(i)
            partes.append(sector(i))
            i = fat[i]
        return b"".join(partes)

    directorio = cadena(dir_ini)
    entradas = [bytearray(directorio[n:n + 128]) for n in range(0, len(directorio), 128)]
    streams = {}
    for n, e in enumerate(entradas):
        if e[66] == 2:  # stream
            inicio, largo = struct.unpack_from("<II", e, 116)
            if largo and largo < corte:
                raise ValueError("Formato de plantilla no soportado (mini stream).")
            streams[n] = cadena(inicio)[:largo] if largo else b""
    return cab, entradas, streams


def _escribir_ole(cab: bytes, entradas: list[bytearray], streams: dict[int, bytes]) -> bytes:
    """El mismo contenedor con los streams nuevos: misma cabecera y mismo directorio
    (nombres, árbol, CLSID, fechas); cambian solo dónde empieza y cuánto mide cada uno."""
    tam = 512
    sectores: list[bytes] = []
    cadenas: list[tuple[int, int]] = []  # (primer sector, cantidad)
    entradas = [bytearray(e) for e in entradas]
    for n, contenido in sorted(streams.items()):
        if len(contenido) < struct.unpack_from("<I", cab, 56)[0] and contenido:
            raise ValueError("Un stream quedó más chico que el mínimo de la plantilla.")
        cant = -(-len(contenido) // tam)
        inicio = len(sectores) if cant else FIN_CADENA
        relleno = contenido + b"\0" * (cant * tam - len(contenido))
        sectores += [relleno[i * tam:(i + 1) * tam] for i in range(cant)]
        if cant:
            cadenas.append((inicio, cant))
        struct.pack_into("<IIi", entradas[n], 116, inicio, len(contenido), 0)
    # La raíz sin mini stream (todos los streams superan el corte).
    struct.pack_into("<IIi", entradas[0], 116, FIN_CADENA, 0, 0)
    directorio = b"".join(entradas)
    directorio += b"\0" * (-len(directorio) % tam)
    dir_ini, n_dir = len(sectores), len(directorio) // tam
    cadenas.append((dir_ini, n_dir))
    sectores += [directorio[i * tam:(i + 1) * tam] for i in range(n_dir)]
    n_fat = 1
    while n_fat * (tam // 4) < len(sectores) + n_fat:
        n_fat += 1
    if n_fat > 109:
        raise ValueError("El archivo quedó demasiado grande para la plantilla.")
    fat = [LIBRE] * (n_fat * (tam // 4))
    for inicio, cant in cadenas:
        for i in range(cant):
            fat[inicio + i] = inicio + i + 1 if i < cant - 1 else FIN_CADENA
    primero_fat = len(sectores)
    for i in range(n_fat):
        fat[primero_fat + i] = SECTOR_FAT
    tabla = struct.pack(f"<{len(fat)}I", *fat)
    sectores += [tabla[i * tam:(i + 1) * tam] for i in range(n_fat)]
    cabecera = bytearray(cab)
    struct.pack_into("<II", cabecera, 44, n_fat, dir_ini)
    struct.pack_into("<II", cabecera, 60, FIN_CADENA, 0)  # sin mini FAT
    struct.pack_into("<II", cabecera, 68, FIN_CADENA, 0)  # sin DIFAT
    struct.pack_into("<109I", cabecera, 76, *([primero_fat + i for i in range(n_fat)] + [LIBRE] * (109 - n_fat)))
    return bytes(cabecera) + b"".join(sectores)


# --- Registros BIFF8 -----------------------------------------------------------

def _registros(stream: bytes) -> list[tuple[int, bytes]]:
    salida, p = [], 0
    while p + 4 <= len(stream):
        tipo, largo = struct.unpack_from("<HH", stream, p)
        salida.append((tipo, stream[p + 4:p + 4 + largo]))
        p += 4 + largo
    return salida


def _reg(tipo: int, datos: bytes) -> bytes:
    return struct.pack("<HH", tipo, len(datos)) + datos


def _sst(textos: list[str], total: int, base: int) -> tuple[bytes, bytes]:
    """SST (con sus CONTINUE) y EXTSST. `base`: dónde empieza el SST en el stream."""
    registros: list[bytearray] = [bytearray(struct.pack("<II", total, len(textos)))]
    posiciones: list[tuple[int, int]] = []  # (registro, offset en los datos) de cada texto

    def lugar() -> int:
        return MAX_DATOS - len(registros[-1])

    for texto in textos:
        compacto = all(ord(c) < 256 for c in texto)
        ancho = 1 if compacto else 2
        crudo = texto.encode("latin-1") if compacto else texto.encode("utf-16-le")
        if lugar() < 3 + ancho:  # la cabecera del texto no se parte
            registros.append(bytearray())
        posiciones.append((len(registros) - 1, len(registros[-1])))
        registros[-1] += struct.pack("<HB", len(texto), 0 if compacto else 1)
        while crudo:
            cabe = lugar() // ancho * ancho
            if cabe == 0:
                registros.append(bytearray([0 if compacto else 1]))
                continue
            registros[-1] += crudo[:cabe]
            crudo = crudo[cabe:]
    sst = b"".join(_reg(SST if n == 0 else CONTINUE, bytes(r)) for n, r in enumerate(registros))
    inicios, p = [], base
    for r in registros:
        inicios.append(p)
        p += 4 + len(r)
    por_cubo = max(8, -(-len(textos) // 128))
    ext = bytearray(struct.pack("<H", por_cubo))
    for i in range(0, len(textos), por_cubo):
        reg, off = posiciones[i]
        ext += struct.pack("<IHH", inicios[reg] + 4 + off, 4 + off, 0)
    return sst, _reg(EXTSST, bytes(ext))


def _serial(valor: datetime | date) -> float:
    """Fecha -> número de serie de Excel (sistema 1900)."""
    if not isinstance(valor, datetime):
        valor = datetime(valor.year, valor.month, valor.day)
    delta = valor - datetime(1899, 12, 30)
    return delta.days + delta.seconds / 86400


def _xf_de_la_plantilla(celdas: list[tuple[int, bytes]]) -> tuple[int, int]:
    """(formato general, formato fecha) que usa la primera fila de datos de la plantilla."""
    general = fecha = None
    for tipo, d in celdas:
        fila, col, xf = struct.unpack_from("<HHH", d)
        if fila != 1:
            continue
        if tipo == 0xBD:  # MULRK: fechas del modelo
            fecha = fecha if fecha is not None else xf
        elif general is None:
            general = xf
    return general if general is not None else 15, fecha if fecha is not None else general or 15


def rellenar(plantilla: Path | bytes, filas: list[list], columnas_fecha: set[int] = frozenset()) -> bytes:
    """La plantilla con su primera hoja reemplazada por `filas` (la primera es la
    cabecera). Textos, números y fechas (datetime) con los formatos del modelo."""
    original = plantilla if isinstance(plantilla, bytes) else Path(plantilla).read_bytes()
    cab, entradas, streams = _leer_ole(original)
    n_wb = next(n for n, e in enumerate(entradas)
                if e[66] == 2 and e[:struct.unpack_from("<H", e, 64)[0] - 2].decode("utf-16-le") in ("Workbook", "Book"))
    registros = _registros(streams[n_wb])

    # Globales: hasta el primer EOF. Hoja: desde el BOF que apunta el BOUNDSHEET.
    fin_globales = next(i for i, (t, _) in enumerate(registros) if t == EOF) + 1
    globales, resto = registros[:fin_globales], registros[fin_globales:]
    hojas = [i for i, (t, _) in enumerate(globales) if t == BOUNDSHEET]
    if len(hojas) != 1:
        raise ValueError("La plantilla tiene que tener una sola hoja.")
    if not resto or resto[0][0] != BOF:
        raise ValueError("No se encontró la hoja en la plantilla.")
    hoja = resto[:next(i for i, (t, _) in enumerate(resto) if t == EOF) + 1]
    despues = resto[len(hoja):]

    ancho = max((len(f) for f in filas), default=0)
    xf_general, xf_fecha = _xf_de_la_plantilla([(t, d) for t, d in hoja if t in CELDAS])
    plantilla_fila = next((d for t, d in hoja if t == ROW), struct.pack("<HHHHHHI", 0, 0, ancho, 0x13B, 0, 0, 0x0F0100))

    # Textos: uno por valor distinto, en orden de aparición.
    textos: dict[str, int] = {}
    total_textos = 0
    celdas_por_fila: list[list[bytes]] = []
    for r, fila in enumerate(filas):
        celdas = []
        for c in range(ancho):
            valor = fila[c] if c < len(fila) else None
            if isinstance(valor, (datetime, date)) and c in columnas_fecha:
                celdas.append(_reg(0x203, struct.pack("<HHHd", r, c, xf_fecha, _serial(valor))))
            elif isinstance(valor, bool) or valor is None or valor == "":
                celdas.append(_reg(0x201, struct.pack("<HHH", r, c, xf_general)))
            elif isinstance(valor, (int, float)):
                celdas.append(_reg(0x203, struct.pack("<HHHd", r, c, xf_general, float(valor))))
            else:
                texto = str(valor)[:32767]
                indice = textos.setdefault(texto, len(textos))
                total_textos += 1
                celdas.append(_reg(0xFD, struct.pack("<HHHI", r, c, xf_general, indice)))
        celdas_por_fila.append(celdas)

    def armar_globales(inicio_hoja: int) -> bytes:
        partes, p, i = [], 0, 0
        while i < len(globales):
            tipo, datos = globales[i]
            if tipo == SST:
                sst, ext = _sst(list(textos), total_textos, p)
                partes.append(sst)
                p += len(sst)
                i += 1
                while i < len(globales) and globales[i][0] in (CONTINUE, EXTSST):
                    i += 1
                partes.append(ext)
                p += len(ext)
                continue
            if tipo == BOUNDSHEET:
                datos = struct.pack("<I", inicio_hoja) + datos[4:]
            partes.append(_reg(tipo, datos))
            p += len(partes[-1])
            i += 1
        if SST not in (t for t, _ in globales):
            raise ValueError("La plantilla no tiene tabla de textos (SST).")
        return b"".join(partes)

    largo_globales = len(armar_globales(0))  # el SST no depende del offset de la hoja

    # La hoja: lo de antes de las celdas, las celdas nuevas (en bloques de 32 filas
    # con su DBCELL) y lo de después, igual que en la plantilla.
    pos_dim = next(i for i, (t, _) in enumerate(hoja) if t == DIMENSIONS)
    antes = [(t, d) for t, d in hoja[:pos_dim]]
    final = [(t, d) for t, d in hoja[pos_dim + 1:] if t not in CELDAS and t not in (ROW, DBCELL)]
    dimension = struct.pack("<IIHHH", 0, len(filas), 0, ancho, 0)

    base = largo_globales
    n_bloques = -(-len(filas) // 32)
    salida = bytearray()
    pos_defcol = pos_index = None
    for t, d in antes:
        if t == DEFCOLWIDTH:
            pos_defcol = base + len(salida)
        if t == INDEX:  # se completa al final, cuando se sabe dónde quedó cada DBCELL
            pos_index = len(salida)
            d = bytes(16 + 4 * n_bloques)
        salida += _reg(t, d)
    salida += _reg(DIMENSIONS, dimension)
    dbcells = []
    for bloque in range(0, len(filas), 32):
        inicio_bloque = len(salida)
        rangos = range(bloque, min(bloque + 32, len(filas)))
        for r in rangos:
            datos_fila = bytearray(plantilla_fila)
            struct.pack_into("<HHH", datos_fila, 0, r, 0, ancho)
            salida += _reg(ROW, bytes(datos_fila))
        # DBCELL: del DBCELL al primer ROW, y de una fila a la otra (la primera,
        # desde el segundo ROW del bloque).
        offsets, referencia = [], inicio_bloque + 4 + len(plantilla_fila)
        for r in rangos:
            offsets.append(len(salida) - referencia)
            referencia = len(salida)
            for celda in celdas_por_fila[r]:
                salida += celda
        dbcells.append(base + len(salida))
        salida += _reg(DBCELL, struct.pack(f"<I{len(offsets)}H", len(salida) - inicio_bloque, *offsets))
    for t, d in final:
        salida += _reg(t, d)
    if pos_index is not None:
        struct.pack_into(f"<IIII{n_bloques}I", salida, pos_index + 4, 0, 0, len(filas), pos_defcol or 0, *dbcells)
    workbook = armar_globales(base) + bytes(salida) + b"".join(_reg(t, d) for t, d in despues)
    return _escribir_ole(cab, entradas, {**streams, n_wb: workbook})
