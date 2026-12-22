# Control de Facturas: build de Angular + backend FastAPI en una sola imagen.
# El backend sirve el dist del frontend en la raíz y la API queda en /api.

FROM node:22-slim AS frontend
WORKDIR /front
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1
WORKDIR /app

# libatomic1 es necesaria para que arranque el driver de Playwright y pueda
# instalar el resto de las dependencias de Chromium con --with-deps.
# tesseract: lee las fotos del conversor cuando Gemini no está. tzdata: «hoy» es el
# día de Argentina, no el de UTC (a la noche ARCA rechazaría la fecha de mañana).
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 tesseract-ocr tesseract-ocr-spa tzdata \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt backend/requirements-web.txt backend/
RUN pip install -r backend/requirements-web.txt

# Chromium y sus dependencias del sistema para los bots en modo headless.
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN playwright install --with-deps chromium

COPY . .
COPY --from=frontend /front/dist/control-fct-frontend ./frontend/dist/control-fct-frontend

# El disco de Render se borra en cada deploy: lo que hay que conservar va a la base
# (DATABASE_URL). MODULONUEVO_LOGIN=1: sin ingresar no se ve nada (docs/PUBLICAR.md).
ENV MODULONUEVO_LOGIN=1 \
    TZ=America/Argentina/Buenos_Aires \
    MODULONUEVO_DATA_DIR=/data \
    MODULONUEVO_OUTPUT_DIR=/data/salidas \
    MODULONUEVO_LOG_DIR=/data/logs \
    MODULONUEVO_FRONT_DIST=/app/frontend/dist/control-fct-frontend/browser \
    MODULONUEVO_HEADLESS=1 \
    MODULONUEVO_CHROME_CHANNEL=""
RUN useradd --create-home app && mkdir -p /data/salidas /data/logs && chown -R app /data
USER app

EXPOSE 8000
CMD ["sh", "-c", "uvicorn backend.app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
