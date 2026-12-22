# Backend - Control de Facturas

Motor de automatización migrado de la app de escritorio a un servicio HTTP.
No tiene GUI: expone una API y ejecuta los controles en un único hilo de trabajo.

```
backend/
├── app/
│   ├── api/
│   │   ├── deps.py              # repositorios y JobManager desde app.state
│   │   ├── router.py
│   │   └── routes/
│   │       ├── health.py
│   │       ├── jobs.py          # crear/consultar/cancelar/descargar
│   │       └── web.py           # contrato del frontend (clientes, ajustes, ejecuciones)
│   ├── auditor/
│   │   └── cruce_fo.py          # cruce ARCA <-> Xubio (FO 04-01)
│   ├── bots/
│   │   ├── arca.py              # "Mis Comprobantes" + sesión con keep-alive
│   │   ├── xubio.py             # importa en Xubio lo que la API no acepta (xubio_common: ingreso)
│   │   └── sesiones.py          # GestorSesiones: una sesión por credencial y job
│   ├── xubio_api/
│   │   ├── cliente.py           # HTTP: permiso (token), reintentos y páginas
│   │   ├── tokens.py            # permisos compartidos, con un candado por credencial
│   │   ├── enrutador.py         # por la API o por el bot
│   │   ├── sesion.py            # la empresa de un cliente: descargar, listas y cargar
│   │   ├── libro_iva.py         # arma el Libro IVA Ventas/Compras en Excel
│   │   ├── lectura.py           # lee el CSV de ARCA y el .xls del Conversor
│   │   └── carga.py             # crea los comprobantes sin repetir los que ya están
│   ├── core/
│   │   ├── base_xubio.py        # tablas: tokens, lotes, excepciones y eventos
│   │   ├── config.py            # rutas y CORS por variables de entorno
│   │   ├── errors.py            # errores tipados
│   │   ├── logging.py           # logging + JobLog
│   │   ├── models.py            # Pydantic: JobRequest, Job, BotResult...
│   │   ├── paths.py             # <base>/<Cliente>/<MMAAAA>/Control de Facturas
│   │   ├── storage.py           # config.json / xubio_credenciales.json
│   │   └── usuarios.py          # identidad local (X-Usuario-*)
│   ├── services/
│   │   ├── control_facturas.py  # orquestación (equivalente a _run_scrappy)
│   │   ├── ejecuciones.py       # ejecuciones web (pasos, pausa, archivos)
│   │   └── jobs.py              # cola + worker + cancelación
│   └── main.py                  # FastAPI + lifespan
├── tests/                       # pytest (incluye Excel sintético del auditor)
├── data/                        # config.json (no versionado)
├── logs/                        # backend.log
├── salidas/                     # salida por defecto de los jobs
├── requirements.txt
└── requirements-dev.txt
```

## Ejecutar

Desde la raíz del repositorio:

```powershell
python -m pip install -r backend/requirements-dev.txt
python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

- API: http://127.0.0.1:8000
- Health: http://127.0.0.1:8000/health
- Swagger desactivado (`docs_url=None` en `main.py`).

En Render/Docker: `uvicorn backend.app.main:app --host 0.0.0.0 --port $PORT`.

Se usa `uvicorn` base (sin `[standard]`): no hace falta compilar nada y
`--reload` funciona igual (usa `StatReload`).

## Configuración por entorno

| Variable | Default | Uso |
|---|---|---|
| `MODULONUEVO_DATA_DIR` | `backend/data` | `config.json` y `xubio_credenciales.json` |
| `MODULONUEVO_OUTPUT_DIR` | `backend/salidas` | carpeta raíz por defecto de los jobs |
| `MODULONUEVO_LOG_DIR` | `backend/logs` | `backend.log` |
| `MODULONUEVO_CORS` | `http://localhost:4200`, `:4210` y `127.0.0.1` en ambos | orígenes permitidos (Angular) |
| `MODULONUEVO_FRONT_DIST` | `frontend/dist/control-fct-frontend/browser` | build de Angular que sirve el backend |
| `MODULONUEVO_PAUSA_S` | `15` | pausa entre clientes |
| `MODULONUEVO_ARCA_PING_MIN` | `9` | cada cuántos minutos se consulta ARCA (keep-alive) |
| `MODULONUEVO_ARCA_RENOVAR_MIN` | `50` | a los cuántos minutos se renueva el login de ARCA |
| `MODULONUEVO_HEADLESS` | `1` | los bots corren sin ventana; `0` muestra Chrome |
| `MODULONUEVO_VIEWPORT` | `1366x768` | resolución fija de la página de los bots |
| `MODULONUEVO_CHROME_CHANNEL` | `chrome` | canal de Chromium; vacío = Chromium de Playwright |
| `MODULONUEVO_BASIC_AUTH` | vacío | `usuario:clave` para proteger un despliegue público |
| `MODULONUEVO_SOLO_LOCAL` | `1` en Windows sin `BASIC_AUTH` | solo atiende pedidos a `127.0.0.1`/`localhost` y rechaza los que cambian algo desde otro sitio |
| `MODULONUEVO_HOSTS` | vacío | hosts extra aceptados con `SOLO_LOCAL` (separados por coma) |

Si `config.json` todavía tiene la clave vieja `xubio_global`, se migra sola a `xubio_credenciales.json` la
primera vez que se lee.

## API

| Método | Ruta | Descripción |
|---|---|---|
| `GET` | `/health` | estado del backend y del worker |
| `GET/POST` | `/api/clientes` | listar / crear (la clave fiscal nunca se devuelve) |
| `GET/PUT/DELETE` | `/api/clientes/{nombre}` | detalle / editar / eliminar (conserva claves extra: AGIP, ARBA...) |
| `POST` | `/api/clientes/{nombre}/renombrar` | renombrar |
| `POST` | `/api/clientes/{nombre}/xubio/probar` | probar la credencial de la API de Xubio |
| `GET` | `/api/ajustes` | carpeta de salida y pausa |
| `PUT/DELETE` | `/api/ajustes/xubio` | guardar / borrar el usuario de Xubio del bot de excepciones |
| `GET` | `/api/xubio/lotes`, `/api/xubio/lotes/{id}` | cargas a Xubio con su resumen / qué pasó con cada comprobante |
| `GET/POST` | `/api/ejecuciones` | historial / iniciar un control (contrato del frontend) |
| `GET` | `/api/ejecuciones/activa` | ejecución en curso (o `null`) |
| `GET` | `/api/ejecuciones/{id}` | detalle, pasos, archivos y log (`?log_desde=N`) |
| `POST` | `/api/ejecuciones/{id}/respuesta` | responder la pausa |
| `POST` | `/api/ejecuciones/{id}/cancelar` | cancelar |
| `GET` | `/api/ejecuciones/{id}/clientes/{i}/archivos/{nombre}` | descargar un archivo |
| `GET` | `/api/yo` | identidad local (`X-Usuario-*`) |
| `POST` | `/api/sesion/entrar` | canje del pase de ContadorWeb |
| `POST` | `/api/jobs` | encolar un control de facturas |
| `GET` | `/api/jobs` | listar jobs (resumen) |
| `GET` | `/api/jobs/{id}` | detalle con logs y archivos |
| `GET` | `/api/jobs/{id}/logs?desde=N` | logs incrementales |
| `GET` | `/api/jobs/{id}/files` | archivos generados |
| `GET` | `/api/jobs/{id}/files/{nombre}` | descargar un archivo |
| `POST` | `/api/jobs/{id}/cancel` | cancelación cooperativa |
| `DELETE` | `/api/jobs/{id}` | borrar un job terminado |

### Crear un job

```json
{
  "clientes": ["Cliente Ejemplo SRL"],
  "fecha_desde": "01/03/2025",
  "fecha_hasta": "31/03/2025",
  "ventas": true,
  "compras": false,
  "pasos": ["arca", "xubio", "auditoria"],
  "carpeta_salida": null
}
```

- `pasos` acepta `arca`, `xubio`, `auditoria`. Si se omite, corren los tres.
- `carpeta_salida` es opcional; si no se manda, se usa `MODULONUEVO_OUTPUT_DIR`.
- La credencial de Xubio sale de cada cliente (`xubio.client_id` y `xubio.secret_id`).

### Estados del job

`queued` → `running` → `succeeded` | `partial` | `failed` | `cancelled`

- `partial`: se generaron archivos pero algún paso falló (por ejemplo, Xubio
  Ventas falló y Compras salió bien). Los errores quedan en `errores`.
- `failed`: no se pudo completar (credenciales, login, error interno).
- La cancelación se atiende **entre clientes y entre pasos**: no se puede
  cortar un `click` de Playwright a mitad de camino.
- Los jobs viven en memoria: al reiniciar el backend se pierde el historial
  (los archivos generados quedan en disco).

## Contrato de los bots

Cada bot:

1. Recibe `log: Callable[[str], None]` (nunca escribe en `stdout` ni en una GUI).
2. Devuelve un `BotResult` (`archivos`, `sin_datos`, `errores`, `detalle`);
   nunca `None`.
3. Falla con errores tipados de `core/errors.py`:
   `ConfigInvalida`, `LoginError`, `EmpresaNoEncontrada`, `TimeoutDescarga`,
   `ArchivoNoEncontrado`, `SinDatos`, `Cancelado`.
4. Cierra el navegador en un `finally`.
5. No usa emojis en logs.

`BotResult` y `JobError` son el contrato estable para el frontend Angular.

## Tests

```powershell
python -m pytest
```

Cubren rutas, storage, modelos, API (con un job simulado) y el auditor con
Excel sintéticos de ARCA y Xubio. Los tests **no** abren Chrome ni
llaman a Xubio: usan un servidor falso (`tests/xubio_falso.py`).

## Pendientes para producción

- **Autenticación**: hoy la API no tiene login. Pensada para correr en
  `127.0.0.1`; si se publica, hay que agregar auth y HTTPS.
- **Persistencia de jobs**: el historial está en memoria. Se puede volcar a
  SQLite/JSON sin tocar la API.
- **Selectores**: siguen dentro del bot. Si ARCA cambia el HTML, conviene moverlos a
  un módulo de selectores.
