"""Programa de un solo uso: crea la App Cliente de la API en cada empresa de Xubio
y anota su Client ID y Secret ID en un .txt.

    backend\\.venv\\Scripts\\python.exe herramientas\\crear_apps_xubio.py

Abre Chrome, espera a que inicies sesión y recorre todas las empresas de tu usuario. Saltea las
que ya están en el .txt y las que ya tienen la aplicación. Se puede cortar y volver a correr.
"""

from __future__ import annotations

import base64
import ctypes
import json
import re
import sys
import time
import unicodedata
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import urljoin, urlsplit

NOMBRE_APP = "Piccininiyasociados"
DESCRIPCION = "Piccinini Y Asociados"
SALIDA = Path(r"C:\Users\Admin\OneDrive\Desktop\leeme.txt")
# Ya tienen su aplicación, hecha a mano: un nombre por renglón. No se sube a git (son clientes).
_LISTA = Path(__file__).with_name("hechas_a_mano.txt")
HECHAS_A_MANO = [n.strip() for n in _LISTA.read_text(encoding="utf-8-sig").splitlines() if n.strip()] if _LISTA.exists() else []

INICIO = "https://xubio.com/NXV/ventas/comprobantes-de-venta"
URL_API = "https://xubio.com/NXV/configuracion/integraciones/api-de-xubio"
API = "https://xubio.com/API/1.1"
NUEVA = r"Nuev[ao](\s+App(\s+|-)Cliente|\s+Aplicaci[oó]n(-Cliente)?)?"
FALLAS_SEGUIDAS = 10  # algo general anda mal (Xubio caído): no tiene sentido seguir
PESTANA_CADA = 10
SIN_LEER_SEGUIDAS = 3  # se crean pero no se leen: seguir dejaría aplicaciones sin anotar

# Busca en la pantalla «Client ID» y «Secret ID» y lo que tienen al lado: en un campo o como texto.
_JS_CREDENCIALES = r"""() => {
  const valor = (re) => {
    const buenos = (s) => /^[A-Za-z0-9+\/=_.~!@#$%^&*-]{12,}$/.test(s || '');
    const visible = (e) => !!e.getClientRects().length;
    const todos = [...document.querySelectorAll('body *')].filter((e) => !/^(SCRIPT|STYLE)$/.test(e.tagName));
    for (const e of todos) {
      if (/^(INPUT|TEXTAREA)$/.test(e.tagName) && buenos(e.value.trim()) && re.test([e.name, e.id, e.placeholder, e.getAttribute('aria-label')].join(' '))) return e.value.trim();
    }
    for (let i = 0; i < todos.length; i++) {
      const e = todos[i];
      const propio = [...e.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent).join(' ').trim();
      if (!visible(e) || propio.length > 160 || !re.test(propio)) continue;
      const pegado = propio.slice(propio.search(re)).replace(re, '').replace(/^[\s:*=]+/, '').trim();
      if (buenos(pegado)) return pegado;
      for (const o of todos.slice(i + 1, i + 14)) {
        const t = (/^(INPUT|TEXTAREA)$/.test(o.tagName) ? o.value : o.children.length ? '' : o.textContent).trim();
        if (/(client|secret)[\s_-]*id/i.test(t)) break;
        if (buenos(t)) return t;
      }
    }
    return '';
  };
  return [valor(/client[\s_-]*id/i), valor(/secret[\s_-]*id/i)];
}"""


class NoSePuede(Exception):
    """Esta empresa no se pudo hacer."""


class SinOpcion(NoSePuede):
    """La empresa no tiene la pantalla de la API."""


class YaTiene(Exception):
    """La empresa ya tiene la aplicación."""


class CreadaSinLeer(NoSePuede):
    """Se guardó, pero no se pudieron leer sus credenciales."""


def preguntar(texto: str, si_no: bool = True) -> bool:
    """Una ventana de Windows por delante de todo: la consola puede estar minimizada."""
    print(f"\n>>> {texto}")
    # Sí/No con pregunta, o Aceptar con aviso; siempre al frente.
    estilo = (0x4 | 0x20 if si_no else 0x40) | 0x10000 | 0x40000
    return ctypes.windll.user32.MessageBoxW(None, texto, "Crear aplicaciones en Xubio", estilo) in (1, 6)


def norm(texto: str) -> str:
    plano = "".join(c for c in unicodedata.normalize("NFKD", texto or "") if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", plano.lower()).strip()


def hecha_a_mano(nombre: str) -> bool:
    """Con tolerancia a un error de tipeo (JIMENES / JIMENEZ)."""
    n = norm(nombre)
    return any(n == norm(h) or SequenceMatcher(None, n, norm(h)).ratio() >= 0.95 for h in HECHAS_A_MANO)


def anotadas(salida: Path) -> set[str]:
    if not salida.exists():
        return set()
    return {norm(e) for e in re.findall(r"^EMPRESA: (.+)$", salida.read_text(encoding="utf-8-sig"), re.M)}


def anotar(salida: Path, empresa: str, client_id: str, secret_id: str) -> None:
    texto = f"EMPRESA: {empresa}\nCLIENT ID: {client_id}\nSECRET ID: {secret_id}\n\n"
    for intento in range(10):  # OneDrive a veces lo tiene tomado un momento
        try:
            with salida.open("a", encoding="utf-8") as f:
                f.write(texto)
            return
        except PermissionError:
            time.sleep(1)
    # El Secret ID no se pierde: se muestra para copiarlo a mano.
    print(f"\n*** No se pudo escribir en {salida}. Copiá esto a mano:\n{texto}")


def probar(client_id: str, secret_id: str) -> str:
    """El nombre de la empresa a la que entra la credencial."""
    clave = base64.b64encode(f"{client_id}:{secret_id}".encode()).decode()
    pedido = urllib.request.Request(
        f"{API}/TokenEndpoint", data=b"grant_type=client_credentials",
        headers={"Authorization": f"Basic {clave}", "Content-Type": "application/x-www-form-urlencoded"},
    )
    with urllib.request.urlopen(pedido, timeout=30) as r:
        token = json.load(r)["access_token"]
    pedido = urllib.request.Request(f"{API}/miempresa", headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
    with urllib.request.urlopen(pedido, timeout=30) as r:
        return str(json.load(r).get("nombreEmpresa") or "").strip()


class Creador:
    def __init__(self, page, preguntar=preguntar, probar=probar, salida: Path = SALIDA, espera_s: float = 20) -> None:
        self.page = page
        self.preguntar = preguntar
        self.probar = probar
        self.salida = salida
        self.espera_s = espera_s
        self.pendientes: set = set()  # pedidos de datos de la página que no terminaron
        self.ultimo_pedido = 0.0
        self.usadas: set[str] = set()  # Client ID ya anotados: ninguno se repite entre empresas
        self._escuchar()

    def _escuchar(self) -> None:
        self.page.on("request", self._pedido)
        self.page.on("requestfinished", self._fin_pedido)
        self.page.on("requestfailed", self._fin_pedido)

    def _pestana_nueva(self) -> None:
        """La misma sesión en otra pestaña: tras muchas empresas, Chrome agota la que se usa."""
        vieja, self.page = self.page, self.page.context.new_page()
        self.pendientes.clear()
        self._escuchar()
        self._sin_imagenes()
        try:
            vieja.close()
        except Exception:  # ya se había caído
            pass

    def _sin_imagenes(self) -> None:
        self.page.route("**/*", lambda ruta: ruta.abort() if ruta.request.resource_type in ("image", "media", "font") else ruta.fallback())

    def _pedido(self, r) -> None:
        if r.resource_type in ("xhr", "fetch", "script") and "xubio.com" in (urlsplit(r.url).hostname or ""):
            self.pendientes.add(r)
            self.ultimo_pedido = time.monotonic()

    def _fin_pedido(self, r) -> None:
        if r in self.pendientes:
            self.pendientes.discard(r)
            self.ultimo_pedido = time.monotonic()

    def _abrir(self, url: str) -> None:
        self.pendientes.clear()
        self.ultimo_pedido = time.monotonic()
        self.page.goto(url, wait_until="domcontentloaded")

    # --- Buscar en la pantalla (también adentro de los marcos) ---

    def _visible(self, armar, segundos: float | None = None):
        """El primer elemento visible de ``armar(marco)``, o None."""
        fin = time.monotonic() + (self.espera_s if segundos is None else segundos)
        while True:
            for marco in self.page.frames:
                try:
                    opciones = armar(marco)
                    for i in range(min(opciones.count(), 10)):
                        if opciones.nth(i).is_visible():
                            return opciones.nth(i)
                except Exception:  # el marco se recargó en el medio
                    continue
            if time.monotonic() >= fin:
                return None
            self.page.wait_for_timeout(100)

    def _boton(self, texto: str, segundos: float | None = None):
        patron = re.compile(rf"^\s*\+?\s*{texto}\s*$", re.I)
        return self._visible(
            lambda m: m.locator("button, a, [role=button], input[type=button], input[type=submit]")
            .filter(has_text=patron).or_(m.get_by_role("button", name=patron)).or_(m.get_by_text(patron)),
            segundos,
        )

    # --- Empresas ---

    def activa(self) -> str:
        try:
            texto = self.page.locator("#resaltarCompania").first.text_content(timeout=1000) or ""
            return re.sub(r"^\s*Estudio\s*:", "", texto, flags=re.I).strip()  # así muestra al propio estudio
        except Exception:
            return ""

    def esperar_ingreso(self) -> None:
        avisado = False
        while not self.activa():
            if not avisado and "xubio.com" not in (urlsplit(self.page.url).hostname or ""):
                self.preguntar("Apretá Aceptar e iniciá sesión en Xubio, en la ventana de Chrome.\nCuando entres, sigo solo.", False)
                avisado = True
            self.page.wait_for_timeout(500)

    def empresas(self) -> list[tuple[str, str]]:
        pares = self.page.locator("#compania-lista li.licomp a").evaluate_all(
            "els => els.map(e => [(e.textContent || '').trim(), e.getAttribute('href') || ''])"
        )
        lista: list[tuple[str, str]] = []
        for nombre, href in pares:
            if nombre and href and (nombre, href) not in lista:
                lista.append((nombre, href))
        actual = self.activa()
        if actual and norm(actual) not in {norm(n) for n, _ in lista}:
            lista.insert(0, (actual, ""))
        return lista

    def _es_la_activa(self, nombre: str, segundos: float) -> bool:
        """Nombre exacto: crear la aplicación en otra empresa sería peor que saltearla."""
        fin = time.monotonic() + segundos
        while norm(self.activa()) != norm(nombre):
            if time.monotonic() > fin:
                return False
            self.page.wait_for_timeout(100)
        return True

    def entrar(self, nombre: str, href: str) -> None:
        """Deja abierta la pantalla de la API de esa empresa."""
        destino = urljoin("https://xubio.com", href) if href else ""
        if destino:
            partes = urlsplit(destino)
            if partes.scheme != "https" or not re.fullmatch(r"(.+\.)?xubio\.com", partes.hostname or ""):
                raise NoSePuede("el link de la empresa no es de Xubio")
            self._abrir(destino)
            self.esperar_ingreso()
        self._abrir(URL_API)
        if self._es_la_activa(nombre, 5):
            return
        # Xubio tardó en cambiar: de nuevo, esperando a que muestre la empresa.
        if destino:
            self._abrir(destino)
            self.esperar_ingreso()
        if not self._es_la_activa(nombre, self.espera_s * 1.5):
            raise NoSePuede(f"Xubio quedó en «{self.activa()}»")
        self._abrir(URL_API)
        if not self._es_la_activa(nombre, self.espera_s):
            raise NoSePuede(f"Xubio quedó en «{self.activa()}»")

    # --- La pantalla de la API ---

    def _ya_tiene(self) -> bool:
        """Si la lista muestra la aplicación. Espera a que termine de cargar, para no crear otra."""
        patron = re.compile(r"^\s*Piccinini\s*y\s*asociados\s*$", re.I)
        inicio = time.monotonic()
        while True:
            if self._visible(lambda m: m.get_by_text(patron), 0):
                return True
            ahora = time.monotonic()
            quieta = not self.pendientes and ahora - self.ultimo_pedido > 0.8
            if ahora - inicio > (1.2 if quieta else 8):
                return False
            self.page.wait_for_timeout(100)

    def _campo(self, etiqueta: str):
        patron = re.compile(rf"^\s*{etiqueta}\s*\*?\s*:?\s*$", re.I)
        return self._visible(
            lambda m: m.get_by_label(patron).or_(m.get_by_text(patron).locator("xpath=following::*[self::input or self::textarea][1]")), 8
        )

    def _leer(self, segundos: float) -> tuple[str, str]:
        fin = time.monotonic() + segundos
        while True:
            for marco in self.page.frames:
                try:
                    cid, sec = marco.evaluate(_JS_CREDENCIALES)
                except Exception:
                    continue
                if cid and sec and cid != sec:
                    return cid, sec
            if time.monotonic() >= fin:
                return "", ""
            self.page.wait_for_timeout(100)

    def crear(self, nombre: str) -> tuple[str, str]:
        nueva = self._boton(NUEVA, min(self.espera_s, 10))
        if self._ya_tiene():
            raise YaTiene
        if not nueva:
            raise SinOpcion("no aparece «Nueva App Cliente»: el plan o tu permiso no lo incluyen")
        nueva.click()
        campo, descripcion = self._campo("Nombre de la Aplicaci[oó]n"), self._campo("Descripci[oó]n")
        if not campo or not descripcion:
            raise NoSePuede("no se encontraron los campos Nombre y Descripción")
        campo.fill(NOMBRE_APP)
        descripcion.fill(DESCRIPCION)
        if campo.input_value() != NOMBRE_APP or descripcion.input_value() != DESCRIPCION:
            raise NoSePuede("los campos no quedaron bien completados: no se guardó")
        guardar = self._boton("Guardar", 5)
        if not guardar:
            raise NoSePuede("no se encontró el botón Guardar")
        if norm(self.activa()) != norm(nombre):
            raise NoSePuede(f"Xubio cambió solo a «{self.activa()}»: no se guardó")
        guardar.click()  # una sola vez: repetirlo podría crear dos
        try:
            cid, sec = self._leer(self.espera_s)
        except Exception:  # se cayó la pestaña: ya está guardada, no se puede tratar como si no
            cid = sec = ""
        if not cid or cid in self.usadas:
            raise CreadaSinLeer("se creó, pero no se pudieron leer sus datos: copialos a mano desde Xubio")
        self.usadas.add(cid)
        return cid, sec

    # --- Todo ---

    def correr(self) -> dict[str, list[str]]:
        r: dict[str, list[str]] = {"listas": [], "ya_tenian": [], "sin_opcion": [], "sin_leer": [], "fallaron": [], "revisar": []}
        self.page.goto(INICIO, wait_until="domcontentloaded")
        self.esperar_ingreso()
        # La lista de empresas puede llegar en partes: se espera a que deje de crecer.
        todas, igual = self.empresas(), 0
        while igual < 10:
            self.page.wait_for_timeout(200)
            otra = self.empresas()
            igual, todas = (igual + 1 if len(otra) == len(todas) else 0), otra
        # Ya adentro, sin imágenes ni letras: carga más rápido.
        self._sin_imagenes()
        ya = anotadas(self.salida)
        r["ya_tenian"] = [n for n, _ in todas if hecha_a_mano(n) and norm(n) not in ya]
        faltan = [(n, h) for n, h in todas if not hecha_a_mano(n) and norm(n) not in ya]
        print(f"\nEmpresas en tu usuario: {len(todas)}. Ya anotadas: {len(todas) - len(faltan) - len(r['ya_tenian'])}. "
              f"Hechas a mano: {len(r['ya_tenian'])}. Por revisar: {len(faltan)}")
        if not faltan:
            self.preguntar("No queda ninguna empresa por hacer.", False)
            return r
        if not self.preguntar(
            f"Tu usuario tiene {len(todas)} empresas. Voy a revisar {len(faltan)}:\n\n"
            f"- Si ya tiene «{NOMBRE_APP}», la salteo.\n- Si no, la creo y anoto sus credenciales en {self.salida.name}.\n\n"
            "¿Empiezo? Sigo solo hasta terminar."
        ):
            return r
        comienzo = time.monotonic()
        with ThreadPoolExecutor(2) as fondo:  # las credenciales se prueban sin frenar el recorrido
            pruebas: list = []
            repetir = self._vuelta(faltan, r, fondo, pruebas)
            if repetir:
                print(f"\n--- Segundo intento con las {len(repetir)} que fallaron ---")
                r["fallaron"] = []
                self._vuelta(repetir, r, fondo, pruebas)
            for nombre, prueba in pruebas:
                try:
                    empresa = prueba.result()
                    if norm(empresa) != norm(nombre):
                        r["revisar"].append(f"{nombre}: la credencial entra a «{empresa}»")
                except Exception as exc:
                    r["revisar"].append(f"{nombre}: la prueba no anduvo ({type(exc).__name__})")
        minutos, segundos = divmod(int(time.monotonic() - comienzo), 60)
        titulos = (("Creadas y anotadas", "listas"), ("Ya tenían la aplicación (salteadas)", "ya_tenian"), ("Sin la opción de API", "sin_opcion"),
                   ("Creadas pero sin leer: copialas a mano", "sin_leer"), ("Fallaron", "fallaron"), ("Anotadas, para revisar", "revisar"))
        print(f"\n===== RESUMEN ({minutos} min {segundos} s) =====")
        for titulo, clave in titulos:
            print(f"{titulo}: {len(r[clave])}")
            for n in r[clave] if clave != "listas" else ():
                print(f"   - {n}")
        self.preguntar(
            f"Terminé en {minutos} min {segundos} s.\n\n" + "\n".join(f"{t}: {len(r[c])}" for t, c in titulos if r[c])
            + f"\n\nLas credenciales están en {self.salida}.\nEl detalle de cada empresa quedó en la ventana negra.", False)
        return r

    def _vuelta(self, empresas, r, fondo, pruebas) -> list[tuple[str, str]]:
        """Recorre las empresas y devuelve las que conviene volver a intentar."""
        repetir: list[tuple[str, str]] = []
        fallas = sin_leer = 0
        cambiar = False
        for i, (nombre, href) in enumerate(empresas, 1):
            print(f"[{i}/{len(empresas)}] {nombre}: ", end="", flush=True)
            try:
                if i % PESTANA_CADA == 0 or cambiar:
                    self._pestana_nueva()
                cambiar = False
                self.entrar(nombre, href)
                cid, sec = self.crear(nombre)
                anotar(self.salida, nombre, cid, sec)
                pruebas.append((nombre, fondo.submit(self.probar, cid, sec)))
                r["listas"].append(nombre)
                print("creada y anotada")
            except YaTiene:
                r["ya_tenian"].append(nombre)
                print("ya tenía, salteada")
            except SinOpcion as exc:
                r["sin_opcion"].append(nombre)
                print(exc)
            except CreadaSinLeer as exc:
                r["sin_leer"].append(nombre)
                print(exc)
                sin_leer += 1
                cambiar = True
                if sin_leer >= SIN_LEER_SEGUIDAS:
                    print("\nVarias seguidas se crean pero no se leen: corto acá para no dejar más sin anotar.")
                    return []
                continue
            except Exception as exc:
                motivo = str(exc).splitlines()[0][:160] if str(exc) else type(exc).__name__
                r["fallaron"].append(f"{nombre}: {motivo}")
                repetir.append((nombre, href))
                cambiar = True
                print(f"FALLÓ: {motivo}")
                fallas += 1
                if fallas >= FALLAS_SEGUIDAS:
                    print(f"\nFallaron {fallas} seguidas: parece un problema de Xubio o de la conexión. Volvé a correrlo más tarde.")
                    return []
                continue
            fallas = sin_leer = 0
        return repetir


def main() -> None:
    from playwright.sync_api import sync_playwright

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    with sync_playwright() as pw:
        navegador = pw.chromium.launch(channel="chrome", headless=False, args=["--start-maximized"])
        page = navegador.new_context(no_viewport=True).new_page()
        try:
            Creador(page).correr()
        except KeyboardInterrupt:
            print("\nCortado. Lo ya anotado quedó en el txt.")
        except Exception as exc:
            preguntar(f"Se cortó: {str(exc).splitlines()[0] if str(exc) else type(exc).__name__}", False)
        navegador.close()


if __name__ == "__main__":
    main()
