"""La versión web: ingreso, perfiles y base de datos (con SQLite en lugar de PostgreSQL)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import shutil
import time
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.core import base_datos, config, ingreso
from backend.app.core.errors import ConfigInvalida
from backend.app.main import create_app
from backend.app.services import ejecuciones as srv

MAESTRA = "clave-maestra-de-prueba-0123456789abcdef"
SECRETO = "secreto-de-contadorweb-de-prueba-0123456789"
CLAVE = "clave-larga-de-prueba"


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LOGIN", True)
    monkeypatch.setattr(config, "SOLO_LOCAL", False)
    monkeypatch.setattr(config, "DIALOGOS_LOCALES", False)
    monkeypatch.setattr(config, "DATABASE_URL", f"sqlite:///{(tmp_path / 'base.sqlite').as_posix()}")
    monkeypatch.setenv("MODULONUEVO_MASTER_KEY", MAESTRA)
    monkeypatch.setenv("MODULONUEVO_ADMIN_USUARIO", "jefa")
    monkeypatch.setenv("MODULONUEVO_ADMIN_CLAVE", CLAVE)
    monkeypatch.setenv("CONTROL_FCT_MODULO_SECRETO", SECRETO)
    monkeypatch.delenv("MODULONUEVO_CLIENTES_CLAVE", raising=False)
    monkeypatch.setattr(ingreso, "_fallos", {})
    monkeypatch.setattr(ingreso, "_cache", {})
    monkeypatch.setattr(base_datos, "_copiados", None)
    monkeypatch.setattr(srv, "_ejecuciones", {})
    monkeypatch.setattr(srv, "_orden", [])

    @contextmanager
    def servidor(disco: str = "a"):
        """Cada `disco` es un deploy: la carpeta de datos empieza vacía."""
        raiz = tmp_path / disco
        for nombre, valor in (
            ("DATA_DIR", raiz), ("OUTPUT_DIR", tmp_path / "salidas"), ("LOG_DIR", tmp_path / "logs"),
            ("CONFIG_PATH", raiz / "config.json"), ("XUBIO_CRED_PATH", raiz / "xubio_credenciales.json"),
        ):
            monkeypatch.setattr(config, nombre, valor)
        srv._ejecuciones.clear()
        srv._orden.clear()
        srv._historial_de = None
        with TestClient(create_app(), base_url="https://control.test") as c:
            yield c

    return servidor


def _entrar(c, usuario="jefa", clave=CLAVE) -> dict:
    r = c.post("/api/sesion/ingresar", json={"usuario": usuario, "clave": clave})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _pase(secreto=SECRETO, alg="HS256", **cambios) -> str:
    datos = {"sub": "77", "nombre": "Ana", "nivel": "100", "aud": "control-facturas", "jti": "uno", "exp": int(time.time()) + 60, **cambios}
    b64 = lambda d: base64.urlsafe_b64encode(d).rstrip(b"=").decode()
    cuerpo = b64(json.dumps({"alg": alg, "typ": "JWT"}).encode()) + "." + b64(json.dumps(datos).encode())
    return cuerpo + "." + b64(hmac.new(secreto.encode(), cuerpo.encode(), hashlib.sha256).digest())


def _rutas_de_la_api(c) -> list[tuple[str, str]]:
    """Todas las rutas registradas, con los parámetros completados."""
    import re

    return [
        (metodo.upper(), re.sub(r"\{[^}]+\}", "1", ruta))
        for ruta, metodos in c.app.openapi()["paths"].items()
        if ruta.startswith("/api/")
        for metodo in metodos
    ]


# --- Ingreso --------------------------------------------------------------------


def test_sin_sesion_no_contesta_ninguna_ruta(web):
    with web() as c:
        rutas = _rutas_de_la_api(c)
        assert len(rutas) > 50
        for metodo, ruta in rutas:
            if (metodo, ruta) not in ingreso.PUBLICAS:
                r = c.request(metodo, ruta)
                assert r.status_code == 401 and r.json()["detail"]["code"] == "sin_sesion", (metodo, ruta, r.status_code)
        # Los encabezados del modo local no sirven para hacerse pasar por nadie.
        assert c.get("/api/yo", headers={"X-Usuario-Nivel": "200", "X-Usuario-Id": "1"}).status_code == 401
        assert c.get("/api/yo", headers={"Authorization": "Bearer inventado"}).status_code == 401
        assert c.get("/health").json() == {"status": "ok"}
        assert c.get("/api/sesion/modo").json().items() >= {"login": True, "contadorweb": True}.items()


def test_entrar_y_salir(web):
    with web() as c:
        h = _entrar(c, " JEFA ")
        yo = c.get("/api/yo", headers=h).json()
        assert (yo["nombre"], yo["nivel_nombre"], yo["conectado"]) == ("Administrador", "Administrador", True)
        assert c.post("/api/sesion/salir", headers=h).status_code == 204
        assert c.get("/api/yo", headers=h).status_code == 401


def test_la_sesion_vence(web, monkeypatch):
    with web() as c:
        h = _entrar(c)
        ahora = time.time()
        monkeypatch.setattr(ingreso.time, "time", lambda: ahora + ingreso.DURACION_S + 1)
        assert c.get("/api/yo", headers=h).status_code == 401


def test_frena_a_quien_prueba_contrasenas(web):
    with web() as c:
        for _ in range(ingreso.MAX_FALLOS):
            assert c.post("/api/sesion/ingresar", json={"usuario": "jefa", "clave": "no es"}).status_code == 401
        r = c.post("/api/sesion/ingresar", json={"usuario": "jefa", "clave": CLAVE})
        assert r.status_code == 429 and "Esperá" in r.json()["detail"]["mensaje"]
        # Un usuario que no existe contesta igual que uno que sí.
        assert c.post("/api/sesion/ingresar", json={"usuario": "nadie", "clave": "no es"}).status_code == 401


def test_pase_de_contadorweb(web):
    with web() as c:
        def canjear(p):
            return c.post("/api/sesion/entrar", json={"pase": p})

        r = canjear(_pase())
        assert r.status_code == 200 and r.json()["usuario"]["nivel_nombre"] == "Operador"
        assert c.get("/api/yo", headers={"Authorization": f"Bearer {r.json()['token']}"}).json()["nombre"] == "Ana"
        assert "ya se usó" in canjear(_pase()).json()["detail"]["mensaje"]
        for malo in (
            _pase(secreto="otro-secreto-cualquiera-0123456789abcd", jti="2"),
            _pase(alg="none", jti="3"),
            _pase(aud="otro-modulo", jti="4"),
            _pase(exp=int(time.time()) - 1, jti="5"),
            _pase(exp=int(time.time()) + 86400, jti="6"),
            "cualquier.cosa.acá", "nada",
        ):
            assert canjear(malo).status_code == 401, malo
        assert canjear(_pase(jti="7", nivel="10")).status_code == 403
        r = canjear(_pase(jti="8", nivel="10", modulos=["Impuestos/Control de facturas"]))
        assert r.json()["usuario"]["roles"] == ["mira"]


@pytest.mark.parametrize(
    ("variable", "valor"),
    [("MODULONUEVO_MASTER_KEY", ""), ("MODULONUEVO_ADMIN_CLAVE", "corta"), ("CONTROL_FCT_MODULO_SECRETO", "corto")],
)
def test_mal_configurado_no_arranca(web, monkeypatch, variable, valor):
    monkeypatch.setenv(variable, valor)
    with pytest.raises((ConfigInvalida, ingreso.IngresoRechazado)), web() as c:
        c.get("/health")


def test_sin_nadie_que_pueda_entrar_no_arranca(web, monkeypatch):
    monkeypatch.delenv("MODULONUEVO_ADMIN_USUARIO")
    monkeypatch.delenv("CONTROL_FCT_MODULO_SECRETO")
    with pytest.raises(ConfigInvalida, match="Nadie podría entrar"), web():
        pass


# --- Perfiles -------------------------------------------------------------------


def test_cada_perfil_puede_lo_suyo(web):
    with web() as c:
        jefa = _entrar(c)
        for usuario, perfil in (("opera", "operador"), ("mira", "supervisor")):
            r = c.put(f"/api/usuarios/{usuario}", headers=jefa, json={"nombre": usuario, "perfil": perfil, "clave": CLAVE})
            assert r.status_code == 200, r.text
        assert "clave" not in r.json()[0]
        opera, mira = _entrar(c, "opera"), _entrar(c, "mira")

        for h in (opera, mira):
            assert c.get("/api/usuarios", headers=h).status_code == 403
            assert c.put("/api/usuarios/mira", headers=h, json={"perfil": "administrador"}).status_code == 403
            assert c.get("/api/ejecuciones", headers=h).status_code == 200
            assert c.post("/api/controles", headers=h, json={"clientes": [], "desde": "01/11/2026"}).status_code == 200

        # El supervisor no cambia nada: solo mira y descarga.
        se_puede = {
            "/api/sesion/salir", "/api/sesion/entrar", "/api/sesion/ingresar", "/api/controles",
            "/api/ejecuciones/1/hallazgos-excel", "/api/ejecuciones/1/clientes/1/csv-xubio",
        }
        for metodo, ruta in _rutas_de_la_api(c):
            if metodo != "GET" and ruta not in se_puede:
                assert c.request(metodo, ruta, headers=mira).status_code == 403, (metodo, ruta)
        cliente = {"nombre": "Acme", "arca": {"cuit_login": "20111111112", "clave": "x", "cuit_representado": "20222222223"}}
        assert c.post("/api/clientes", headers=opera, json=cliente).status_code == 201
        # La contraseña de Clientes es de la app de escritorio: acá manda el perfil.
        assert c.get("/api/clientes/acceso", headers=mira).json() == {"configurada": True, "desbloqueado": True}

        # Darlo de baja le corta la sesión en el momento.
        c.put("/api/usuarios/mira", headers=jefa, json={"nombre": "mira", "perfil": "supervisor", "activo": False})
        assert c.get("/api/ejecuciones", headers=mira).status_code == 401
        assert c.post("/api/sesion/ingresar", json={"usuario": "mira", "clave": CLAVE}).status_code == 401
        # No se puede quedar sin administradores.
        assert c.put("/api/usuarios/jefa", headers=jefa, json={"perfil": "supervisor"}).status_code == 409
        assert c.get("/api/usuarios", headers=jefa).status_code == 200


def test_en_la_web_no_se_elige_la_carpeta_del_servidor(web, monkeypatch):
    pedidos = []

    def iniciar(_u, datos, *_):
        pedidos.append(datos)
        raise srv.ErrorEjecucion("hasta acá", 422)

    monkeypatch.setattr(srv, "iniciar", iniciar)
    with web() as c:
        h = _entrar(c)
        c.post("/api/ejecuciones", headers=h, json={"clientes": ["A"], "desde": "01/11/2026", "hasta": "30/11/2026", "carpeta": "/etc"})
    assert pedidos[0]["carpeta"] == ""


def test_cabeceras_de_seguridad(web, monkeypatch):
    with web() as c:
        r = c.get("/api/sesion/modo")
        assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
        assert r.headers["x-frame-options"] == "DENY" and r.headers["cache-control"] == "no-store"
        monkeypatch.setattr(config, "PAGINA_CONTENEDORA", "https://contadorweb.ar")
        r = c.get("/api/sesion/modo")
        assert "frame-ancestors https://contadorweb.ar" in r.headers["content-security-policy"]
        assert "x-frame-options" not in r.headers


# --- Base de datos --------------------------------------------------------------


def test_los_clientes_sobreviven_a_un_deploy(web, tmp_path):
    cliente = {"nombre": "Acme", "arca": {"cuit_login": "20111111112", "clave": "fiscal-secreta", "cuit_representado": "20222222223"}}
    with web("a") as c:
        h = _entrar(c)
        assert c.post("/api/clientes", headers=h, json=cliente).status_code == 201
    # En la base no queda nada legible: ni la clave fiscal, ni el llavero, ni el CUIT.
    crudo = (tmp_path / "base.sqlite").read_bytes()
    assert b"20222222223" not in crudo and b"versiones" not in crudo and b"fiscal-secreta" not in crudo
    with web("b") as c:
        # La misma sesión sigue valiendo después del deploy.
        (guardado,) = c.get("/api/clientes", headers=h).json()
        assert guardado["nombre"] == "Acme" and guardado["arca"]["tiene_clave"]
        # El llavero también volvió: la clave fiscal se puede usar.
        from backend.app.core.crypto import descifrar

        assert descifrar(c.app.state.clientes.obtener_cifrado("Acme")["arca"]["clave"]) == "fiscal-secreta"
        assert c.delete("/api/clientes/Acme", headers=h).status_code == 204
    with web("c") as c:
        assert c.get("/api/clientes", headers=h).json() == []


def test_con_otra_clave_maestra_no_arranca_ni_pisa_nada(web, monkeypatch):
    with web("a") as c:
        h = _entrar(c)
        c.post("/api/clientes", headers=h, json={"nombre": "Acme", "arca": {}})
    monkeypatch.setenv("MODULONUEVO_MASTER_KEY", "otra-clave-maestra-0123456789-abcdefghij")
    with pytest.raises(ConfigInvalida, match="no se puede abrir"), web("b"):
        pass
    monkeypatch.setenv("MODULONUEVO_MASTER_KEY", MAESTRA)
    with web("c") as c:
        assert [x["nombre"] for x in c.get("/api/clientes", headers=h).json()] == ["Acme"]


def test_si_la_base_no_guarda_se_avisa(web, monkeypatch):
    with web() as c:
        h = _entrar(c)

        def falla():
            raise OSError("base caída")

        monkeypatch.setattr(base_datos, "guardar_datos", falla)
        r = c.post("/api/clientes", headers=h, json={"nombre": "Acme", "arca": {}})
        assert r.status_code == 503 and "base de datos" in r.json()["detail"]["mensaje"]
        monkeypatch.undo()


def _control(carpeta: Path) -> srv.Ejecucion:
    carpeta.mkdir(parents=True)
    (carpeta / "AUX - x.xlsx").write_bytes(b"contenido del excel")
    cli = srv.ClienteEnCurso("Acme", [], estado="ok", carpeta=str(carpeta), archivos=srv.listar_archivos(carpeta))
    return srv.Ejecucion(
        id="abc123", usuario="jefa", estado="finalizada", terminada="2026-11-30T10:00:00", clientes=[cli],
        parametros={"desde": "01/11/2026", "hasta": "30/11/2026", "ventas": True, "compras": False, "pasos": {"auditoria": True}},
    )


def test_los_controles_y_sus_excel_sobreviven_a_un_deploy(web, tmp_path):
    carpeta = tmp_path / "salidas" / "Acme" / "112026" / "Control de facturas" / "1er control"
    with web("a") as c:
        h = _entrar(c)
        srv._guardar(_control(carpeta))
        assert not (tmp_path / "a" / "ejecuciones").exists()  # va a la base, no a un .json
    assert b"contenido del excel" not in (tmp_path / "base.sqlite").read_bytes()
    shutil.rmtree(tmp_path / "salidas")

    with web("b") as c:
        (control,) = c.get("/api/ejecuciones", headers=h).json()
        assert control["id"] == "abc123" and control["usuario"] == "jefa"
        # Aunque los archivos todavía no se bajaron, ese número de control está ocupado.
        pedido = {"clientes": ["Acme"], "desde": "01/11/2026"}
        c.post("/api/clientes", headers=h, json={"nombre": "Acme", "arca": {}})
        assert c.post("/api/controles", headers=h, json=pedido).json()["Acme"]["ventas"]["proximo"] == 2
        r = c.get("/api/ejecuciones/abc123/clientes/0/archivos/AUX - x.xlsx", headers=h)
        assert r.status_code == 200 and r.content == b"contenido del excel"
        # Lo que se corrige después también queda.
        (carpeta / "AUX - x.xlsx").write_bytes(b"corregido")
        srv._guardar(srv.obtener("abc123"))
    shutil.rmtree(tmp_path / "salidas")

    with web("c") as c:
        assert c.get("/api/ejecuciones/abc123/clientes/0/archivos/AUX - x.xlsx", headers=h).content == b"corregido"
        assert c.delete("/api/ejecuciones/abc123", headers=h).status_code == 204
    with web("d") as c:
        assert c.get("/api/ejecuciones", headers=h).json() == []
        with base_datos.conexion() as b:
            assert b.ejecutar("SELECT COUNT(*) FROM archivos").fetchone()[0] == 0


def test_un_control_no_escribe_fuera_de_la_carpeta_de_salidas(web, tmp_path):
    afuera = tmp_path / "afuera"
    with web("a") as c:
        h = _entrar(c)
        srv._guardar(_control(afuera))
    shutil.rmtree(afuera)
    with web("b") as c:
        assert c.get("/api/ejecuciones/abc123/clientes/0/archivos/AUX - x.xlsx", headers=h).status_code == 404
    assert not afuera.exists()


# --- En la PC no cambia nada ----------------------------------------------------


def test_en_la_pc_no_hay_login_ni_base(entorno):
    c, _ = entorno
    assert c.get("/api/sesion/modo").json().items() >= {"login": False, "contadorweb": False}.items()
    assert c.get("/api/yo").json()["roles"] == ["opera", "mira"]
    assert c.get("/api/usuarios").status_code == 404
    assert c.post("/api/sesion/ingresar", json={"usuario": "a", "clave": "b"}).status_code == 404
    assert "content-security-policy" not in c.get("/api/yo").headers
