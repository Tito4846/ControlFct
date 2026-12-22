# Publicar la versión web

La rama `main` está lista para Render: `render.yaml` crea el servicio y la base de
datos, y el `Dockerfile` arma la imagen (Angular, FastAPI, Chromium y Tesseract).

## 1. Crear todo en Render

1. **New > Blueprint** y elegir este repositorio (rama `main`).
2. Completar lo que pide:
   - `MODULONUEVO_ADMIN_USUARIO`: el usuario del primer administrador (por ejemplo, `oscar`).
   - `MODULONUEVO_ADMIN_CLAVE`: su contraseña, de 10 caracteres o más.
   - `GEMINI_API_KEY`: la clave de Gemini del estudio (opcional; sin ella, las fotos se
     leen con Tesseract, que lee peor). Con la clave acá, nadie la ve ni la carga en la página.
   - `CONTROL_FCT_MODULO_SECRETO`: vacío hasta conectar ContadorWeb (ver el punto 4).
3. **Guardar una copia de `MODULONUEVO_MASTER_KEY`** (la genera Render; está en
   *Environment*) en un lugar seguro. Con ella se cifran los clientes, las claves
   fiscales y los Excel: si se pierde o se cambia, no se pueden volver a abrir.
4. Entrar a la dirección del servicio con el administrador y crear los demás en **Usuarios**.

Si ya había un servicio creado a mano, hay que agregarle esas variables y
`DATABASE_URL`. Si falta algo, el servidor no arranca y el motivo queda en *Logs*: nunca
queda publicado sin contraseña.

### Los planes

`render.yaml` deja los planes **gratis**, que sirven para probar y no para trabajar:

- El servicio gratis se duerme a los 15 minutos sin uso y tiene 512 MB, poco para
  Chromium: un control se puede cortar. Para usarlo en serio, 2 GB o más.
- La base gratis **vence a los 30 días y se borra**. Pasarla a un plan pago antes de
  cargar datos de verdad, y con copias de seguridad.

### El bot de ARCA desde un servidor

ARCA puede pedir captcha o bloquear conexiones que salen de un centro de datos.
Hay que probarlo con un cliente antes de contar con eso. Si lo bloquea, la página sirve
igual para el historial, las descargas y el conversor, y los controles se corren desde
la app de escritorio.

El bot de Xubio se abre solo si hay tiques, moneda extranjera u otra cosa que la API no
acepte, de a un cliente por vez, y se cierra al terminar. Con poca memoria se puede apagar
con `MODULONUEVO_XUBIO_BOT=0`.

## 2. Qué puede cada perfil

| Perfil | Ver y descargar | Controles, Xubio, conversor y clientes | Usuarios |
|---|---|---|---|
| Supervisor | sí | no | no |
| Operador | sí | sí | no |
| Administrador | sí | sí | sí |

Lo controla el servidor en cada pedido (`permitido`, en `backend/app/core/ingreso.py`).
Que la pantalla esconda un botón es solo comodidad.

## 3. Qué se guarda en la base

| Tabla | Qué tiene |
|---|---|
| `controles` | El historial: una fila por control, con su detalle en JSON |
| `archivos` | Los Excel, CSV y ZIP de cada control (cifrados) |
| `datos_app` | Clientes, llavero, catálogos y ajustes (cifrados) |
| `usuarios`, `sesiones`, `pases` | El ingreso. De las contraseñas y las sesiones, solo su hash |

El disco de Render se borra en cada deploy: al arrancar, el servidor repone los datos
desde la base, y los Excel de un control cuando alguien lo abre. Tiene que haber **una
sola instancia** del servicio (los controles corren en la memoria del proceso).

## 4. Conectar ContadorWeb

ContadorWeb abre el módulo con un pase en la dirección:

    https://EL-SERVICIO.onrender.com/?pase=<JWT>

El pase es un JWT firmado con **HS256** y el secreto compartido
`CONTROL_FCT_MODULO_SECRETO` (32 caracteres o más, igual en los dos lados). Se arma en el
servidor de ContadorWeb, nunca en el navegador:

| Campo | Valor |
|---|---|
| `aud` | `control-facturas` |
| `sub` | el id del usuario en ContadorWeb |
| `nombre` | su nombre |
| `nivel` | `200` (administrador), `100` (operador) u otro (supervisor) |
| `modulos` | la lista de módulos; con otro nivel tiene que incluir `Impuestos/Control de facturas` |
| `jti` | un valor al azar distinto en cada pase (sirve una sola vez) |
| `exp` | el vencimiento, en segundos: hasta 5 minutos después de armarlo |

Ejemplo en Python:

```python
import jwt, secrets, time  # pip install pyjwt

pase = jwt.encode(
    {"aud": "control-facturas", "sub": "77", "nombre": "Ana", "nivel": "100", "modulos": [],
     "jti": secrets.token_urlsafe(16), "exp": int(time.time()) + 60},
    SECRETO, algorithm="HS256",
)
```

Para mostrarlo adentro de ContadorWeb (en un iframe), poner su dirección en
`MODULONUEVO_PAGINA_CONTENEDORA`, por ejemplo `https://contadorweb.ar`. Vacía, ninguna
página lo puede incrustar.

## 5. Lo que falta

- **Varios estudios:** todos los usuarios ven los mismos clientes y controles.
- **ContadorWeb:** falta su lado (armar el pase). El formato de arriba es una propuesta.
- **Gemini con la cuenta de Google de cada uno:** hoy es una clave del estudio en el servidor.

## Probarlo en la PC

```bash
docker network create cf
docker run -d --name cf-base --network cf -e POSTGRES_PASSWORD=prueba postgres:17
docker build -t control-facturas .
docker run --rm --network cf -p 8000:8000 \
  -e DATABASE_URL=postgresql://postgres:prueba@cf-base/postgres \
  -e MODULONUEVO_MASTER_KEY=solo-para-probar-0123456789-abcdef \
  -e MODULONUEVO_ADMIN_USUARIO=admin -e MODULONUEVO_ADMIN_CLAVE=demo-demo-demo \
  control-facturas
```
