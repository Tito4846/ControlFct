import * as XLSX from 'xlsx';
import { ClienteEntrada } from '../../core/models';

/**
 * Lee un Excel (.xlsx/.xls/.csv) y saca clientes.
 *
 * No depende de un formato fijo: reconoce las columnas por nombre (sin importar
 * mayúsculas, acentos ni espacios). Con una fila por cliente alcanza.
 *
 * Columnas que entiende:
 * - nombre: "nombre", "cliente", "razon social", "empresa"
 * - cuit de ingreso: "cuit_login", "cuit login", "cuit de ingreso", "cuit ingreso"
 * - clave fiscal: "clave", "clave fiscal", "clave arca"
 * - cuit representado: "cuit_representado", "cuit representado", "cuit empresa", "cuit"
 * - mail: "email", "mail", "correo"
 */
export async function leerClientesExcel(archivo: File): Promise<ClienteEntrada[]> {
  const datos = await archivo.arrayBuffer();
  let libro: XLSX.WorkBook;
  try {
    libro = XLSX.read(datos, { type: 'array', cellDates: false });
  } catch {
    throw new Error('No se pudo leer el archivo. Tiene que ser un Excel (.xlsx o .xls) o un CSV.');
  }

  const hojaNombre = libro.SheetNames[0];
  if (!hojaNombre) throw new Error('El archivo no tiene hojas.');
  const hoja = libro.Sheets[hojaNombre];
  const filas = XLSX.utils.sheet_to_json<Record<string, unknown>>(hoja, { defval: '' });
  if (!filas.length) throw new Error('El archivo no tiene filas con datos.');

  const clientes: ClienteEntrada[] = [];
  for (const fila of filas) {
    const normal = normalizarFila(fila);
    const nombre = tomar(normal, ['nombre', 'cliente', 'razon social', 'razón social', 'empresa', 'denominacion', 'denominación']);
    // Fila vacía: se saltea.
    if (!nombre && !tieneAlgunDato(normal)) continue;
    if (!nombre) throw new Error('Hay una fila sin nombre de cliente.');

    const cuitLogin = digitos(tomar(normal, ['cuit_login', 'cuit login', 'cuit de ingreso', 'cuit ingreso', 'cuit ingreso arca']));
    const clave = tomar(normal, ['clave', 'clave fiscal', 'clave arca', 'password', 'contraseña', 'contrasena']);
    const cuitRepresentado = digitos(
      tomar(normal, ['cuit_representado', 'cuit representado', 'cuit empresa', 'cuit del cliente']),
    );
    const cuitGenerico = digitos(tomar(normal, ['cuit']));
    const xubio = {
      client_id: tomar(normal, ['client_id', 'client id', 'xubio client id']),
      secret_id: tomar(normal, ['secret_id', 'secret id', 'xubio secret id']),
    };
    const email = tomar(normal, ['email', 'mail', 'correo', 'correo electronico', 'correo electrónico']);

    // Monotributistas: si viene un solo CUIT, se usa para ingreso y representado.
    const cuitIngresoFinal = cuitLogin || cuitGenerico || cuitRepresentado;
    const cuitRepresentadoFinal = cuitRepresentado || cuitGenerico || cuitLogin;

    clientes.push({
      nombre,
      arca: { cuit_login: cuitIngresoFinal, clave, cuit_representado: cuitRepresentadoFinal },
      ...(xubio.client_id || xubio.secret_id ? { xubio } : {}),
      ...(email ? { email } : {}),
    });
  }

  if (!clientes.length) throw new Error('No se encontró ningún cliente en el archivo.');
  return clientes;
}

function normalizarClave(clave: string): string {
  return clave
    .trim()
    .toLocaleLowerCase('es')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '') // acentos
    .replace(/[^a-z0-9]+/g, ' ')
    .trim();
}

function normalizarFila(fila: Record<string, unknown>): Record<string, string> {
  const salida: Record<string, string> = {};
  for (const [k, v] of Object.entries(fila)) {
    salida[normalizarClave(k)] = texto(v);
  }
  return salida;
}

function tomar(fila: Record<string, string>, claves: string[]): string {
  for (const clave of claves) {
    const valor = fila[normalizarClave(clave)];
    if (valor) return valor;
  }
  return '';
}

function texto(v: unknown): string {
  if (v === undefined || v === null) return '';
  if (typeof v === 'number') return Number.isFinite(v) ? String(Math.trunc(v)) : '';
  return String(v).trim();
}

function digitos(v: string): string {
  return v.replace(/\D/g, '');
}

function tieneAlgunDato(fila: Record<string, string>): boolean {
  return Object.values(fila).some((v) => v.trim() !== '');
}
