"""Panel Folder: base + módulo Ventas (solo lectura en esta versión)."""
import datetime as dt
import hashlib
import html as html_mod
import json
import os
import re
import secrets
import time
from pathlib import Path

from fastapi import FastAPI, Request, HTTPException, Form
from fastapi.responses import Response, HTMLResponse, RedirectResponse, JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from .odoo import Odoo, DemoOdoo, OdooError
from . import odoo as _odoo_mod

BASE = Path(__file__).parent
DATA = Path(os.environ.get("PANEL_DATA", "/data"))
DATA.mkdir(parents=True, exist_ok=True)
USERS_FILE = DATA / "usuarios.json"
SECRET_FILE = DATA / "secreto.txt"
if not SECRET_FILE.exists():
    SECRET_FILE.write_text(secrets.token_hex(32))
ENV_USERS = [u.strip().lower() for u in os.environ.get("PANEL_USERS", "juan,almacen").split(",") if u.strip()]
EXTRA_FILE = DATA / "usuarios_extra.json"   # usuarios añadidos desde el panel (p. ej. Mayte)


def extra_users():
    try:
        return json.loads(EXTRA_FILE.read_text())
    except Exception:
        return {}


# Perfiles fijos del panel. "administrador" lo usan Juan y Mayte (hereda la contraseña del antiguo usuario "juan").
ADMIN = "administrador"
PERFILES = {
    ADMIN: {"empresas": ["*"], "modulos": None},
    # Mayte: ventas y clientes solo para consultar (facturado, pendiente, ORD), facturación, vencimientos, dashboard y cajas (solo ver), y Tareas para Juan
    "contabilidad": {"empresas": ["*"], "modulos": ["ventas", "compras", "facturacion", "vencimientos", "dashboard", "tareas", "cierres"], "solo_lectura": True},
    "almacen": {"empresas": ["DISTRIPLUS"], "modulos": ["ventas", "pedidos", "articulos", "ac", "compras", "tablero", "tienda", "etiquetas", "inventario", "correoalm", "tareas"], "sin_facturas": True},
    "compras": {"empresas": ["DISTRIPLUS", "LOGIPAPER"], "modulos": ["ventas", "pedidos", "articulos", "ac", "tablero"], "sin_facturas": True},
    # Marta (comercial): ventas de papelería (Distriplus y Logipaper), traspasos entre tiendas, inventario, estadísticas y tareas de Juan
    "comercial": {"empresas": ["DISTRIPLUS", "LOGIPAPER"], "modulos": ["comercial", "ventas", "pedidos", "articulos", "ac", "inventario", "tareas", "etiquetas", "cierres"],
                  "nombre": "MARTA (COMERCIAL)"},
    "tienda1": {"empresas": ["DISTRIPLUS"], "modulos": ["tienda", "etiquetas", "inventario", "tareas"], "tienda": "T1", "nombre": "TIENDA 1"},
    "tienda2": {"empresas": ["DISTRIPLUS"], "modulos": ["tienda", "etiquetas", "inventario", "tareas"], "tienda": "T2", "nombre": "TIENDA 2"},
    "tiendalogipaper": {"empresas": ["LOGIPAPER"], "modulos": ["tienda", "etiquetas", "inventario", "tareas"], "tienda": "T3", "nombre": "TIENDA LOGIPAPER"},
}


def tienda_de(u):
    return PERFILES.get(u, {}).get("tienda")


def nombre_usuario(u):
    return PERFILES.get(u, {}).get("nombre") or u.upper()
ANTIGUOS = {"juan": ADMIN}   # sesiones abiertas con el nombre viejo


def allowed_users():
    return list(PERFILES) + [u for u in extra_users() if u not in PERFILES and u not in ANTIGUOS and u not in ENV_USERS]


def sin_facturas(u):
    return bool(PERFILES.get(u, {}).get("sin_facturas"))


TODOS_MODULOS = ["ventas", "seguimiento", "web", "whatsapp", "presupuestos", "ac", "compras", "facturacion", "correo", "vencimientos", "etiquetas", "tablero", "tienda",
                 "pedidos", "articulos", "inventario", "dashboard", "correoalm", "cuadre", "tareas", "comercial", "cierres"]

# Usuarios «solo lectura» (contabilidad): solo pueden escribir en lo suyo; en el resto del panel solo consultan.
ESCRIBE_SOLO_LECTURA = ("/api/compras", "/api/facturar", "/api/entre_empresas", "/api/bancos", "/api/vencimientos", "/api/remesas",
                        "/api/cruce", "/api/fichas", "/api/tareas", "/api/face", "/api/mi_clave", "/api/ver_como", "/api/albt/cobros")


def solo_lectura(u):
    return bool(PERFILES.get(u, {}).get("solo_lectura"))


def modulos_de(u):
    if u in PERFILES:
        return list(PERFILES[u]["modulos"] or TODOS_MODULOS)
    mods = list(extra_users().get(u, {}).get("modulos") or TODOS_MODULOS)
    if "compras" in mods and "facturacion" not in mods:  # usuarios creados antes de separar Facturación (Mayte)
        mods.append("facturacion")
    if "compras" in mods and "vencimientos" not in mods:
        mods.append("vencimientos")
    if ("ac" in mods or "compras" in mods) and "etiquetas" not in mods:
        mods.append("etiquetas")
    if ("ac" in mods or "compras" in mods) and "tablero" not in mods:
        mods.append("tablero")
    return mods
DEMO = os.environ.get("PANEL_DEMO") == "1"
odoo = DemoOdoo() if DEMO else Odoo()
ODOO_URL = os.environ.get("ODOO_URL", "").rstrip("/")

app = FastAPI(title="Panel Folder", docs_url=None, redoc_url=None)
app.state.sin_facturas = sin_facturas   # Compras: almacén solo ve albaranes
app.state.modulos_de = modulos_de
app.add_middleware(SessionMiddleware, secret_key=SECRET_FILE.read_text(), max_age=60 * 60 * 24 * 30, same_site="lax")

# Permisos en el servidor (no solo en la pantalla): aunque a alguien le aparezca un menú que no es suyo,
# los datos de administración y de contabilidad no se le sirven.
SOLO_ADMIN = ("/api/seg", "/api/dashboard", "/api/odoo_estado", "/api/odoo_pausa", "/api/admin", "/api/actualizar", "/api/diag", "/api/fc/", "/api/dhl/")
SEG_ALMACEN = ("/api/seg/almacen", "/api/seg/hilo", "/api/seg/adjunto", "/api/seg/responder")
POR_MODULO = {"/api/bancos": "facturacion", "/api/entre_empresas": "facturacion", "/api/facturar": "facturacion",
              "/api/vencimientos": "vencimientos", "/api/correo": "correo"}


def _permiso_ruta(request: Request):
    p = request.url.path
    if p.startswith("/api/") and request.method not in ("GET", "HEAD", "OPTIONS") and request.session.get("user"):
        u = current_user(request)
        if solo_lectura(u) and not p.startswith(ESCRIBE_SOLO_LECTURA):
            raise HTTPException(403, "Solo puedes consultar: esto no se puede cambiar desde tu usuario")
    if p.startswith("/api/dashboard"):
        u = current_user(request)
        if not es_admin(u) and "dashboard" not in modulos_de(u):
            raise HTTPException(403, "No tienes permiso para esto")
        return
    if p.startswith(SEG_ALMACEN):   # bandeja de almacén: cada endpoint comprueba que el correo sea suyo
        u = current_user(request)
        if not es_admin(u) and "correoalm" not in modulos_de(u):
            raise HTTPException(403, "No tienes permiso para esto")
        return
    if p.startswith(SOLO_ADMIN):
        if not es_admin(current_user(request)):
            raise HTTPException(403, "No tienes permiso para esto")
        return
    for pre, mod in POR_MODULO.items():
        if p.startswith(pre):
            u = current_user(request)
            if not es_admin(u) and mod not in modulos_de(u):
                raise HTTPException(403, "No tienes permiso para esto")
            return


from fastapi import Depends  # noqa: E402

app.router.dependencies.append(Depends(_permiso_ruta))
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")


@app.middleware("http")
async def sin_cache_vieja(request, call_next):
    resp = await call_next(request)
    if request.url.path.startswith("/static/") or request.url.path == "/presupuestos":
        resp.headers["Cache-Control"] = "no-cache"
    return resp


# ---------- usuarios ----------
def load_users():
    return json.loads(USERS_FILE.read_text()) if USERS_FILE.exists() else {}


def save_users(u):
    USERS_FILE.write_text(json.dumps(u, indent=1))


def hash_pw(pw, salt):
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200_000).hex()


def usuario_real(request: Request):
    u = request.session.get("user")
    if not u:
        raise HTTPException(401, "No has entrado")
    if u in ANTIGUOS:
        u = ANTIGUOS[u]
        request.session["user"] = u
    return u


def current_user(request: Request):
    """El usuario con el que se ve el panel. El administrador puede «ver como» otro usuario para probar."""
    u = usuario_real(request)
    vc = request.session.get("ver_como")
    if vc and u == ADMIN and vc in allowed_users():
        _odoo_mod.USUARIO.set(f"{u} (viendo como {vc})")
        return vc
    _odoo_mod.USUARIO.set(u)   # se apunta en Odoo quién valida albaranes, recepciones y pedidos desde el panel
    return u


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    if not request.session.get("user"):
        return RedirectResponse("/entrar")
    html = (BASE / "static" / "index.html").read_text()
    html = re.sub(r'(/static/[\w.-]+\.(?:js|css))"', lambda m: f'{m.group(1)}?v={VERSION}"', html)
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


@app.get("/m", response_class=HTMLResponse)
def movil(request: Request):
    """Mini panel para el móvil de Juan: cajas, correo y WhatsApp."""
    if not request.session.get("user"):
        request.session["next"] = "/m"
        return RedirectResponse("/entrar")
    if not es_admin(current_user(request)):
        return RedirectResponse("/")
    return HTMLResponse((BASE / "static" / "movil.html").read_text(), headers={"Cache-Control": "no-cache"})


@app.get("/entrar", response_class=HTMLResponse)
def login_page(request: Request, error: str = "", next: str = ""):
    if next == "/m":
        request.session["next"] = "/m"
    html = (BASE / "static" / "login.html").read_text()
    opts = "".join(f'<option value="{u}">{nombre_usuario(u)}</option>' for u in allowed_users())
    users = load_users()
    nuevos = [u for u in allowed_users() if u not in users]
    aviso = ""
    if nuevos:   # sin decir qué usuarios: a quien no es administrador no se le enseña más que el nombre
        aviso = "Si es la primera vez que entras con tu usuario, la contraseña que escribas quedará guardada como la tuya."
    import html as h
    return html.replace("{{opts}}", opts).replace("{{error}}", h.escape(error)).replace("{{aviso}}", h.escape(aviso))


@app.post("/entrar")
def login(request: Request, usuario: str = Form(...), clave: str = Form(...)):
    usuario = ANTIGUOS.get(usuario.strip().lower(), usuario.strip().lower())
    if usuario not in allowed_users():
        return RedirectResponse("/entrar?error=Usuario+no+válido", 303)
    users = load_users()
    for viejo, nuevo in ANTIGUOS.items():   # el administrador entra con la contraseña que tenía "juan"
        if nuevo == usuario and usuario not in users and viejo in users:
            users[usuario] = users[viejo]
            save_users(users)
    if usuario not in users:
        if len(clave) < 6:
            return RedirectResponse("/entrar?error=La+contraseña+debe+tener+al+menos+6+caracteres", 303)
        salt = secrets.token_hex(16)
        users[usuario] = {"salt": salt, "hash": hash_pw(clave, salt)}
        save_users(users)
    elif not secrets.compare_digest(users[usuario]["hash"], hash_pw(clave, users[usuario]["salt"])):
        return RedirectResponse("/entrar?error=Contraseña+incorrecta", 303)
    request.session["user"] = usuario
    sig = request.session.pop("next", "/")
    return RedirectResponse(sig if sig == "/m" else "/", 303)


@app.get("/salir")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/entrar")


# ---------- API común ----------
_COMP = {"t": 0, "v": None}


def companies():
    # las empresas casi nunca cambian: se guardan 10 minutos para no preguntar a Odoo en cada clic
    import time as _t
    if not _COMP["v"] or _t.time() - _COMP["t"] > 600:
        _COMP["v"] = odoo.search_read("res.company", [], ["name"], order="id")
        _COMP["t"] = _t.time()
    return _COMP["v"]


# Empresas que ve cada usuario: PANEL_USER_COMPANIES="almacen=DISTRIPLUS;juan=*"
USER_COMPANIES = {}
for part in os.environ.get("PANEL_USER_COMPANIES", "almacen=DISTRIPLUS").split(";"):
    if "=" in part:
        u, v = part.split("=", 1)
        USER_COMPANIES[u.strip().lower()] = [x.strip().upper() for x in v.split(",") if x.strip()]


def regla_empresas(user):
    if user in PERFILES:
        return list(PERFILES[user]["empresas"])
    if user in extra_users():
        return [x.upper() for x in extra_users()[user].get("empresas", ["*"])]
    return USER_COMPANIES.get(user, ["*"])


def allowed_companies(user):
    rule = regla_empresas(user)
    comps = companies()
    if "*" in rule:
        return comps
    return [c for c in comps if any(k in c["name"].upper() for k in rule)]


def scope(user, company):
    """Devuelve (ids para el contexto de Odoo, dominio por empresa) respetando lo que el usuario puede ver."""
    allowed = [c["id"] for c in allowed_companies(user)]
    if not allowed:
        raise HTTPException(403, "Este usuario no tiene empresas asignadas")
    restricted = len(allowed) < len(companies())
    if company and company != "all" and int(company) in allowed:
        cid = int(company)
        return [cid] + [i for i in allowed if i != cid], [("company_id", "=", cid)]
    if restricted:
        return allowed, [("company_id", "in", allowed)]
    return allowed, []


def guard(fn):
    try:
        return fn()
    except HTTPException:
        raise
    except OdooError as e:
        raise HTTPException(502, f"Odoo respondió con un error: {e}")
    except Exception as e:  # red, etc.
        raise HTTPException(502, f"No se pudo hablar con Odoo: {e}")


VERSION = next((p.read_text().strip() for p in (BASE.parent / "VERSION", BASE / "VERSION") if p.exists()), "?")


def es_admin(u):
    return u == ADMIN


@app.get("/api/yo")
def yo(request: Request):
    u = current_user(request)
    real = usuario_real(request)
    return {"usuario": u, "nombre": nombre_usuario(u), "demo": DEMO, "odoo_url": ODOO_URL, "version": VERSION,
            "puede_actualizar": es_admin(u) and bool(os.environ.get("PANEL_REPO")), "admin": es_admin(u),
            "modulos": modulos_de(u), "viendo_como": u != real, "solo_lectura": solo_lectura(u), "real": real, "tienda": tienda_de(u),
            "empresas_ids": _empresas_ids_seguro(u)}


def _empresas_ids_seguro(u):
    """Si Odoo no contesta, /api/yo tiene que seguir funcionando: si falla, la pantalla enseñaba todos los menús."""
    try:
        return [c["id"] for c in allowed_companies(u)]
    except Exception:
        return []


@app.post("/api/ver_como")
async def ver_como(request: Request):
    """Solo el administrador: ver el panel como otro usuario (para probarlo). {usuario: ""} vuelve a administrador."""
    if usuario_real(request) != ADMIN:
        raise HTTPException(403, "Solo el administrador")
    b = await request.json()
    v = (b.get("usuario") or "").strip().lower()
    if v and v not in allowed_users():
        raise HTTPException(400, "Usuario no válido")
    if v and v != ADMIN:
        request.session["ver_como"] = v
    else:
        request.session.pop("ver_como", None)
    return {"ok": True}


@app.post("/api/mi_clave")
async def mi_clave(request: Request):
    """Cambiar la contraseña del usuario con el que se ha entrado (el real, no el de «ver como»)."""
    u = usuario_real(request)
    b = await request.json()
    n = b.get("nueva") or ""
    if len(n) < 6:
        raise HTTPException(400, "La contraseña debe tener al menos 6 caracteres")
    if n != (b.get("repetir") or ""):
        raise HTTPException(400, "Las dos contraseñas no coinciden")
    users = load_users()
    salt = secrets.token_hex(16)
    users[u] = {"salt": salt, "hash": hash_pw(n, salt)}
    save_users(users)
    return {"ok": True}


@app.post("/api/usuarios/borrar_clave")
async def borrar_clave(request: Request):
    """El administrador borra la contraseña de un usuario: la vuelve a elegir el primero que entre con él."""
    if usuario_real(request) != ADMIN:
        raise HTTPException(403, "Solo el administrador")
    b = await request.json()
    v = (b.get("usuario") or "").strip().lower()
    if v == ADMIN:
        raise HTTPException(400, "Para el administrador usa «Cambiar mi contraseña»")
    users = load_users()
    users.pop(v, None)
    save_users(users)
    return {"ok": True}


@app.get("/api/usuarios")
def api_usuarios(request: Request):
    if usuario_real(request) != ADMIN:
        raise HTTPException(403, "Solo el administrador")
    reg = load_users()
    return [{"usuario": u, "nombre": nombre_usuario(u), "extra": u in extra_users(), "empresas": regla_empresas(u), "modulos": modulos_de(u),
             "tiene_clave": u in reg} for u in allowed_users()]


@app.post("/api/usuarios")
async def api_usuario_nuevo(request: Request):
    if not es_admin(current_user(request)):
        raise HTTPException(403, "Solo el administrador")
    b = await request.json()
    u = re.sub(r"[^a-z0-9]", "", (b.get("usuario") or "").strip().lower())
    if not u or u in ENV_USERS or u in PERFILES or u in ANTIGUOS:
        raise HTTPException(400, "Nombre de usuario no válido")
    ex = extra_users()
    ex[u] = {"empresas": b.get("empresas") or ["*"], "modulos": [m for m in (b.get("modulos") or TODOS_MODULOS) if m in TODOS_MODULOS]}
    EXTRA_FILE.write_text(json.dumps(ex, indent=1, ensure_ascii=False))
    if b.get("reiniciar_clave"):
        reg = load_users(); reg.pop(u, None); save_users(reg)
    return {"ok": True}


@app.get("/api/claude/estado")
def claude_estado(request: Request):
    """Comprueba la clave de Claude del NAS sin enseñarla: fecha del archivo, si tiene formato de clave y si Anthropic la acepta."""
    u = current_user(request)
    if not es_admin(u):
        raise HTTPException(403)
    import datetime as _dt
    import httpx as _hx
    f = DATA / "claude_clave.txt"
    if not f.exists():
        return {"archivo": False, "mensaje": "No existe datos/claude_clave.txt en el NAS"}
    txt = f.read_text(errors="ignore")
    ks = re.findall(r"sk-ant-[A-Za-z0-9_\-]+", txt)
    out = {"archivo": True, "modificado": _dt.datetime.fromtimestamp(f.stat().st_mtime).strftime("%d/%m/%Y %H:%M"),
           "claves_en_archivo": len(ks), "longitud": len(ks[0]) if ks else 0, "otros_caracteres": len(txt.strip()) - (len(ks[0]) if ks else 0)}
    if not ks:
        out["mensaje"] = "El archivo no contiene ninguna clave que empiece por sk-ant-"
        return out
    try:
        r = _hx.get(os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com") + "/v1/models", timeout=20,
                    headers={"x-api-key": ks[0], "anthropic-version": "2023-06-01"})
        out["anthropic"] = r.status_code
        out["mensaje"] = "La clave funciona" if r.status_code == 200 else f"Anthropic la rechaza ({r.status_code}): {r.text[:150]}"
    except Exception as e:
        out["mensaje"] = f"No se pudo comprobar: {e}"
    return out


@app.post("/api/claude/clave")
async def claude_guardar_clave(request: Request):
    """Juan pega la clave nueva en el panel: se comprueba con Anthropic y, si vale, se guarda en datos/claude_clave.txt."""
    u = current_user(request)
    if not es_admin(u):
        raise HTTPException(403, "Solo Juan puede cambiar la clave")
    import httpx as _hx
    b = await request.json()
    ks = re.findall(r"sk-ant-[A-Za-z0-9_\-]+", b.get("clave") or "")
    if not ks:
        raise HTTPException(400, "Eso no parece una clave de Claude: tiene que empezar por sk-ant-")
    r = _hx.get(os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com") + "/v1/models", timeout=20,
                headers={"x-api-key": ks[0], "anthropic-version": "2023-06-01"})
    if r.status_code != 200:
        raise HTTPException(400, f"Anthropic no acepta esa clave ({r.status_code}). Revisa que la has copiado entera. No se ha cambiado nada.")
    f = DATA / "claude_clave.txt"
    if f.exists():
        (DATA / "claude_clave.anterior.txt").write_text(f.read_text(errors="ignore"))
    f.write_text(ks[0] + "\n")
    n = 0
    try:
        n = request.app.state.releer_fallidos()
    except Exception:
        pass
    return {"ok": True, "releyendo": n}


def _probar_clave_odoo(k):
    import httpx as _hx
    r = _hx.post(f"{odoo.url}/json/2/res.users/context_get", json={}, timeout=30,
                 headers={"Authorization": f"bearer {k}", "X-Odoo-Database": odoo.db, "User-Agent": "PanelFolder/0.1"})
    if r.status_code != 200:
        try:
            msg = r.json().get("message") or r.text
        except Exception:
            msg = r.text
        return False, f"Odoo no acepta la clave ({r.status_code}): {str(msg)[:200]}"
    uid = (r.json() or {}).get("uid")
    nombre = ""
    try:
        r2 = _hx.post(f"{odoo.url}/json/2/res.users/read", json={"ids": [uid], "fields": ["name", "login"]}, timeout=30,
                      headers={"Authorization": f"bearer {k}", "X-Odoo-Database": odoo.db, "User-Agent": "PanelFolder/0.1"})
        if r2.status_code == 200 and r2.json():
            nombre = f"{r2.json()[0]['name']} ({r2.json()[0]['login']})"
    except Exception:
        pass
    return True, nombre or f"usuario {uid}"


@app.get("/api/odoo/estado")
def odoo_estado(request: Request):
    """¿Funciona la clave de Odoo del panel? (sin enseñarla)"""
    if not es_admin(current_user(request)):
        raise HTTPException(403)
    if not odoo.key:
        return {"ok": False, "mensaje": "El panel no tiene clave de Odoo"}
    try:
        ok, txt = _probar_clave_odoo(odoo.key)
    except Exception as e:
        return {"ok": False, "mensaje": f"No se pudo conectar con Odoo: {e}"}
    return {"ok": ok, "mensaje": ("Conectado como " + txt) if ok else txt}


@app.post("/api/odoo/clave")
async def odoo_guardar_clave(request: Request):
    """Juan pega en el panel la clave API nueva de Odoo: se prueba y, si vale, se guarda en el NAS y se usa al momento."""
    if not es_admin(current_user(request)):
        raise HTTPException(403, "Solo Juan puede cambiar la clave")
    b = await request.json()
    ks = re.findall(r"[0-9a-f]{40}", (b.get("clave") or "").strip())
    if not ks:
        raise HTTPException(400, "Eso no parece una clave API de Odoo (son 40 letras y números)")
    ok, txt = _probar_clave_odoo(ks[0])
    if not ok:
        raise HTTPException(400, txt + ". No se ha cambiado nada.")
    f = Path(os.environ.get("ODOO_KEY_FILE") or (DATA / "clave_panel.txt"))
    if f.exists():
        f.with_name(f.stem + ".anterior" + f.suffix).write_text(f.read_text(errors="ignore"))
    f.write_text(ks[0] + "\n")
    odoo.key = ks[0]
    odoo._uid = None
    return {"ok": True, "usuario": txt}


@app.get("/clave-odoo", response_class=HTMLResponse)
def pagina_clave_odoo(request: Request):
    if not es_admin(current_user(request)):
        raise HTTPException(403)
    return """<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Clave de Odoo</title>
<style>body{font-family:system-ui,Arial;background:#f5f3fa;margin:0;padding:40px 16px;color:#1f2328}.c{max-width:600px;margin:auto;background:#fff;border-radius:14px;padding:24px;box-shadow:0 4px 20px rgba(0,0,0,.08)}
h1{color:#5b3ea8;font-size:20px;margin:0 0 6px}ol{padding-left:20px;line-height:1.6}input{width:100%;box-sizing:border-box;padding:12px;font-size:15px;border:2px solid #cfc6e6;border-radius:10px;margin:8px 0}
button{background:#5b3ea8;color:#fff;border:0;border-radius:10px;padding:12px 18px;font-size:15px;cursor:pointer}#m{margin-top:14px;padding:12px;border-radius:8px;display:none}.ok{background:#e7f6ec;color:#17643a}.mal{background:#fdecec;color:#9b1c1c}a{color:#5b3ea8}</style></head>
<body><div class="c"><h1>🔑 Conexión del panel con Odoo</h1><p id="est">Comprobando la conexión actual…</p>
<ol><li>En Odoo, arriba a la derecha pulsa tu nombre → <b>Mi perfil / Preferencias</b> → pestaña <b>Seguridad de la cuenta</b>.</li>
<li>Pulsa <b>Nueva clave API</b>, pon de nombre <b>Panel Folder</b> y como duración la más larga que te deje (o <b>Persistente</b>). Te pedirá tu contraseña de Odoo.</li>
<li>Copia la clave que sale (solo se ve una vez) y pégala aquí abajo. El panel la prueba antes de guardarla.</li></ol>
<input id="k" type="password" placeholder="clave API de Odoo" autocomplete="off"><button id="g">Guardar y comprobar</button><div id="m"></div>
<p style="margin-top:18px"><a href="/">← Volver al panel</a></p></div>
<script>
const m=document.getElementById('m'), est=document.getElementById('est');
const mira=()=>fetch('/api/odoo/estado').then(r=>r.json()).then(j=>{est.textContent=(j.ok?'✅ ':'❌ ')+j.mensaje});
mira();
document.getElementById('g').onclick=async()=>{const k=document.getElementById('k').value.trim(); if(!k) return; m.style.display='block'; m.className=''; m.textContent='Probando con Odoo…';
 const r=await fetch('/api/odoo/clave',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({clave:k})}); const j=await r.json().catch(()=>({}));
 document.getElementById('k').value='';
 if(r.ok){m.className='ok'; m.textContent='✅ Clave guardada. El panel ya está conectado como '+j.usuario+'.'; mira();}
 else {m.className='mal'; m.textContent='❌ '+(j.detail||'No se pudo guardar');}};
</script></body></html>"""


@app.get("/clave-claude", response_class=HTMLResponse)
def pagina_clave(request: Request):
    u = current_user(request)
    if not es_admin(u):
        raise HTTPException(403)
    return """<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Clave de Claude</title>
<style>body{font-family:system-ui,Arial;background:#f5f3fa;margin:0;padding:40px 16px;color:#1f2328}.c{max-width:560px;margin:auto;background:#fff;border-radius:14px;padding:24px;box-shadow:0 4px 20px rgba(0,0,0,.08)}
h1{color:#5b3ea8;font-size:20px;margin:0 0 6px}ol{padding-left:20px;line-height:1.6}input{width:100%;box-sizing:border-box;padding:12px;font-size:15px;border:2px solid #cfc6e6;border-radius:10px;margin:8px 0}
button{background:#5b3ea8;color:#fff;border:0;border-radius:10px;padding:12px 18px;font-size:15px;cursor:pointer}#m{margin-top:14px;padding:12px;border-radius:8px;display:none}.ok{background:#e7f6ec;color:#17643a}.mal{background:#fdecec;color:#9b1c1c}a{color:#5b3ea8}</style></head>
<body><div class="c"><h1>🔑 Clave de Claude del panel</h1><p id="est">Comprobando la clave actual…</p>
<ol><li>Abre <a href="https://console.anthropic.com/settings/keys" target="_blank" rel="noopener">console.anthropic.com → API Keys</a> y pulsa <b>Create Key</b> (nombre: Panel Folder NAS).</li>
<li>Copia la clave (empieza por <b>sk-ant-</b>).</li><li>Pégala aquí abajo y pulsa <b>Guardar</b>. El panel la prueba antes de guardarla.</li></ol>
<input id="k" type="password" placeholder="sk-ant-…" autocomplete="off"><button id="g">Guardar y comprobar</button><div id="m"></div>
<p style="margin-top:18px"><a href="/">← Volver al panel</a></p></div>
<script>
const m=document.getElementById('m');
fetch('/api/claude/estado').then(r=>r.json()).then(j=>{document.getElementById('est').innerHTML=(j.anthropic===200?'✅ La clave actual funciona.':'❌ La clave actual no funciona'+(j.modificado?' (guardada el '+j.modificado+')':'')+'.')});
document.getElementById('g').onclick=async()=>{const k=document.getElementById('k').value.trim(); if(!k) return; m.style.display='block'; m.className=''; m.textContent='Comprobando con Anthropic…';
 const r=await fetch('/api/claude/clave',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({clave:k})}); const j=await r.json().catch(()=>({}));
 document.getElementById('k').value='';
 if(r.ok){m.className='ok'; m.textContent='✅ Clave guardada y funcionando.'+(j.releyendo?' Estoy volviendo a leer '+j.releyendo+' documento(s) que habían fallado.':''); document.getElementById('est').textContent='✅ La clave actual funciona.';}
 else {m.className='mal'; m.textContent='❌ '+(j.detail||'No se pudo guardar');}};
</script></body></html>"""


@app.post("/api/actualizar")
def actualizar(request: Request):
    u = usuario_real(request)   # funciona aunque el administrador esté «viendo como» otro usuario
    if not es_admin(u):
        raise HTTPException(403, "Solo el administrador puede actualizar el panel")
    import threading
    # el contenedor se cierra y Docker lo vuelve a arrancar; al arrancar descarga la última versión
    threading.Timer(1.0, lambda: os._exit(0)).start()
    return {"ok": True}


@app.get("/api/empresas")
def api_empresas(request: Request):
    u = current_user(request)
    return guard(lambda: allowed_companies(u))


def short_company(name):
    n = (name or "").upper()
    for k in ["DISTRIPLUS", "LOGIPAPER", "INGRAF", "FERMASA 2025", "FERMASA INM"]:
        if k in n:
            return k.title().replace("Inm", "Inmuebles")
    return name


SO_FIELDS = ["name", "partner_id", "date_order", "validity_date", "amount_total", "state",
             "delivery_status", "invoice_status", "company_id", "user_id", "client_order_ref", "website_id", "write_date", "payment_term_id",
             "partner_shipping_id"]


def _entrega_corta(r):
    """Dirección de entrega en corto cuando no es la propia empresa: «FACSA ONDA» en vez de «FACSA Sociedad…, FACSA ONDA»."""
    sh, pa = r.get("partner_shipping_id"), r.get("partner_id")
    if not sh or not pa or sh[0] == pa[0]:
        return ""
    n = sh[1] or ""
    if n.startswith((pa[1] or "") + ", "):
        n = n[len(pa[1]) + 2:]
    return n.split("\n")[0].strip()


def so_card(r, kind):
    return {
        "id": r["id"], "model": "sale.order", "ref": r["name"],
        "cliente": r["partner_id"][1] if r.get("partner_id") else "",
        "pid": r["partner_id"][0] if r.get("partner_id") else None,
        "fecha": (r.get("date_order") or "")[:10],
        "caduca": r.get("validity_date") or "",
        "total": r.get("amount_total") or 0,
        "empresa": short_company(r["company_id"][1] if r.get("company_id") else ""),
        "cid": r["company_id"][0] if r.get("company_id") else None,
        "estado": kind, "entrega": r.get("delivery_status") or "",
        "su_ref": r.get("client_order_ref") or "",
        "web": bool(r.get("website_id")),
        "pago": (r.get("payment_term_id") or [0, ""])[1] if r.get("payment_term_id") else "",
        "entrega_a": _entrega_corta(r),
    }


def _gimeno_ids(cids):
    """Empresas (commercial partner) del Grupo Gimeno: etiqueta «e-Factura Gimeno», los 5 sin etiqueta o email pdf-facturas@nealis.com."""
    gim = set()
    try:
        dom = ["|", "|", ("email", "ilike", EMAIL_GIMENO), ("category_id.name", "ilike", "e-Factura Gimeno")]
        dom += ["|"] * (len(GIMENO_SIN_ETIQUETA) - 1) + [("name", "ilike", n) for n in GIMENO_SIN_ETIQUETA]
        for r in odoo.search_read("res.partner", dom + [("active", "in", [True, False])], ["commercial_partner_id"], cids, limit=2000):
            gim.add(r["commercial_partner_id"][0])
    except Exception:
        pass
    return gim


_DTO_WEB_HECHO = {"t": 0}


def convertir_descuento_web(order_ids=None, forzar=False):
    """El 3 % de la web entra como una línea de descuento («3% en su pedido», recompensa de la promoción) que no se sirve ni se factura
    con lo entregado. En los pedidos ya confirmados se pasa a un 3 % de descuento en cada línea de artículo y la línea de recompensa se deja a 0."""
    if not forzar and time.time() - _DTO_WEB_HECHO["t"] < 120:
        return []
    _DTO_WEB_HECHO["t"] = time.time()
    T = [1, 2, 3, 4, 5]
    dom = [("reward_id", "!=", False), ("product_uom_qty", ">", 0), ("order_id.state", "=", "sale")]
    if order_ids:
        dom.append(("order_id", "in", order_ids))
    rw = odoo.search_read("sale.order.line", dom, ["order_id", "price_unit", "product_uom_qty", "company_id", "name"], T, limit=200)
    hechos = []
    for r in rw:
        oid, c = r["order_id"][0], [r["company_id"][0]]
        m = re.search(r"(\d+(?:[.,]\d+)?)\s*%", r.get("name") or "")
        if not m:
            continue
        pct = float(m.group(1).replace(",", "."))
        dl = [("order_id", "=", oid), ("display_type", "=", False), ("reward_id", "=", False), ("is_downpayment", "=", False), ("price_unit", ">", 0)]
        try:
            ls = odoo.search_read("sale.order.line", dl, ["discount", "price_unit", "product_uom_qty", "is_delivery", "qty_invoiced"], c, limit=1000)
        except Exception:
            ls = odoo.search_read("sale.order.line", dl, ["discount", "price_unit", "product_uom_qty", "qty_invoiced"], c, limit=1000)
        ls = [l for l in ls if not l.get("is_delivery") and not l.get("qty_invoiced")]
        for l in ls:
            nuevo = round(100 - (100 - (l.get("discount") or 0)) * (1 - pct / 100), 4)   # se suma al descuento que ya tuviera
            odoo.call("sale.order.line", "write", c, ids=[l["id"]], vals={"discount": nuevo})
        odoo.call("sale.order.line", "write", c, ids=[r["id"]], vals={"product_uom_qty": 0})
        hechos.append({"pedido": r["order_id"][1], "lineas": len(ls), "pct": pct})
    # la línea «Entrega estándar» a 0 € de la web tampoco se sirve: se deja a 0 en los pedidos confirmados
    try:
        dd = [("is_delivery", "=", True), ("price_unit", "=", 0), ("product_uom_qty", ">", 0), ("qty_invoiced", "=", 0), ("order_id.state", "=", "sale")]
        if order_ids:
            dd.append(("order_id", "in", order_ids))
        for r in odoo.search_read("sale.order.line", dd, ["order_id", "company_id"], T, limit=200):
            odoo.call("sale.order.line", "write", [r["company_id"][0]], ids=[r["id"]], vals={"product_uom_qty": 0})
            hechos.append({"pedido": r["order_id"][1], "entrega": "quitada"})
    except Exception:
        pass
    return hechos


@app.post("/api/admin/factura_libre")
async def admin_factura_libre(request: Request):
    """Solo admin. Factura de cliente sin artículos de stock (no mueve inventario), en borrador:
    {company, partner_id, lineas:[{nombre, base, tax_id}], observaciones, fecha?}"""
    _solo_admin(request)
    b = await request.json()
    c = [int(b["company"])]

    def run():
        lineas = []
        for l in b["lineas"]:
            v = {"name": l["nombre"], "quantity": float(l.get("cant") or 1), "price_unit": float(l.get("precio", l.get("base"))),
                 "tax_ids": [[6, 0, [int(l["tax_id"])]]]}
            if l.get("product_id"):
                v["product_id"] = int(l["product_id"])
            lineas.append([0, 0, v])
        if b.get("move_id"):   # rehacer las líneas de un borrador
            m = int(b["move_id"])
            odoo.call("account.move", "write", c, ids=[m], vals={"invoice_line_ids": [[5, 0, 0]] + lineas, "narration": b.get("observaciones") or False})
        else:
            vals = {"move_type": "out_invoice", "partner_id": int(b["partner_id"]), "company_id": c[0],
                    "narration": b.get("observaciones") or False, "invoice_line_ids": lineas}
            if b.get("fecha"):
                vals["invoice_date"] = b["fecha"]
            m = odoo.call("account.move", "create", c, vals_list=[vals], context={"default_move_type": "out_invoice"})
            m = m[0] if isinstance(m, list) else m
        return odoo.search_read("account.move", [("id", "=", m)], ["name", "state", "amount_untaxed", "amount_tax", "amount_total", "partner_id"], c)[0]
    return guard(run)


def lanzar_compras_entre_empresas():
    """Las compras que Odoo crea en Logipaper (u otra empresa) a Distriplus por un pedido de venta (origen S0xxxx) se quedan en borrador
    y no salen para recibir. Cuando Distriplus ya ha servido ese pedido entero, se lanzan solas: la entrada aparece en Recepciones."""
    T = [1, 2, 3, 4, 5]
    cos = odoo.search_read("res.company", [], ["partner_id"], T)
    pids = [c["partner_id"][0] for c in cos]
    pos = odoo.search_read("purchase.order", [("state", "in", ["draft", "sent"]), ("partner_id", "in", pids), ("origin", "=like", "S0%")],
                           ["name", "origin", "company_id"], T, limit=100)
    hechos = []
    for p in pos:
        so = odoo.search_read("sale.order", [("name", "=", p["origin"]), ("state", "=", "sale"), ("delivery_status", "=", "full")], ["id"], T, limit=1)
        if so:
            odoo.call("purchase.order", "button_confirm", [p["company_id"][0]], ids=[p["id"]])
            hechos.append(p["name"])
    # pedidos de la web que el cliente ya ha aprobado (quedan «enviados»): se confirman para que salgan en Pedidos y en el Panel AC
    for s in odoo.search_read("sale.order", [("website_id", "!=", False), ("state", "=", "sent"), ("amount_total", ">", 0)], ["name", "company_id"], T, limit=50):
        try:
            odoo.call("sale.order", "action_confirm", [s["company_id"][0]], ids=[s["id"]])
            hechos.append(s["name"])
        except Exception:
            pass
    try:
        web_sin_stock(500)
    except Exception:
        pass
    return hechos


def web_sin_stock(maximo=2000):
    """Todo artículo vendible se puede comprar en la web aunque no haya stock, y la web no enseña el stock
    (los proveedores reponen en 24 h). Se repasa cada 5 min para los artículos nuevos."""
    T = [1, 2, 3, 4, 5]
    ids = [p["id"] for p in odoo.search_read("product.template", [("sale_ok", "=", True), "|", ("allow_out_of_stock_order", "=", False), ("show_availability", "=", True)],
                                             ["id"], T, limit=maximo)]
    for i in range(0, len(ids), 200):
        odoo.call("product.template", "write", T, ids=ids[i:i + 200], vals={"allow_out_of_stock_order": True, "show_availability": False})
    return len(ids)


@app.post("/api/admin/web_sin_stock")
def admin_web_sin_stock(request: Request):
    _solo_admin(request)
    return guard(lambda: {"cambiados": web_sin_stock(3000)})


@app.post("/api/admin/web_mensaje_pago")
async def admin_web_mensaje_pago(request: Request):
    """Solo admin: cambia el mensaje que ve el cliente en la web al terminar el pedido (payment.provider.pending_msg).
    {provider_id, html}"""
    _solo_admin(request)
    b = await request.json()
    pid, html = int(b.get("provider_id") or 0), (b.get("html") or "").strip()
    if not pid or not html:
        raise HTTPException(400, "Faltan provider_id o html")

    def run():
        odoo.call("payment.provider", "write", [1, 2, 3, 4, 5], ids=[pid], vals={"pending_msg": html})
        return {"ok": True}
    return guard(run)


NEUTRO_HTML = ('<div class="folder-neutro" style="line-height:1.35"><strong>Folder Castellón</strong><br/>Tel. 964 27 04 31<br/>'
               'info@foldercastellon.es<br/>www.foldercastellon.com</div>')
NEUTRO_PIE = '<div class="folder-neutro text-center">Folder Castellón · Tel. 964 27 04 31 · info@foldercastellon.es · www.foldercastellon.com</div>'


def _layout_neutro(arch, nuevo_nombre, blanco=False):
    """Copia de un layout de informe (boxed, wave…) sin datos de la empresa: solo el logo y el contacto de Folder."""
    import xml.etree.ElementTree as ET
    root = ET.fromstring(arch)
    root.set("t-name", nuevo_nombre)
    padres = {c: p for p in root.iter() for c in p}
    for el in list(root.iter()):
        tf = el.get("t-field") or el.get("t-esc") or el.get("t-out") or ""
        if not tf.startswith("company."):
            continue
        if tf.startswith(("company.logo", "company.report_header", "company.layout_background")):
            continue
        if "vat_label" in tf:   # la línea del NIF: fuera
            li = padres.get(el)
            if li is not None:
                li.attrib.clear()
                li.set("t-if", "False")
            continue
        pie = tf == "company.report_footer"
        nuevo = ET.fromstring(NEUTRO_PIE if pie else NEUTRO_HTML)
        el.attrib.clear(); el.text = None
        for c in list(el):
            el.remove(c)
        el.tag = "div"
        el.append(nuevo)
    if blanco:   # albaranes: se imprimen en papel con membrete → cabecera y pie vacíos
        for el in root.iter():
            cls = (el.get("t-attf-class") or el.get("class") or "").strip()
            if cls.startswith(("header", "footer")):
                el.text = None
                for c in list(el):
                    el.remove(c)
    return ET.tostring(root, encoding="unicode")


@app.post("/api/admin/documentos_neutros")
async def admin_documentos_neutros(request: Request):
    """Solo admin: pedidos, presupuestos y albaranes salen sin Distriplus (solo logo y contacto de Folder).
    Las facturas no se tocan. {informes: [ids de ir.ui.view a cambiar], probar: bool}"""
    _solo_admin(request)
    b = await request.json()
    T = [1, 2, 3, 4, 5]

    def vista(key):
        r = odoo.search_read("ir.ui.view", [("key", "=", key)], ["id", "arch_db"], T, limit=1)
        return r[0] if r else None

    def guardar(key, arch, inherit_id=None, nombre=None):
        v = vista(key)
        vals = {"arch_db": arch}
        if v:
            odoo.call("ir.ui.view", "write", T, ids=[v["id"]], vals=vals)
            return v["id"]
        vals.update({"name": nombre or key, "key": key, "type": "qweb"})
        if inherit_id:
            vals.update({"inherit_id": inherit_id, "mode": "extension"})
        return odoo.call("ir.ui.view", "create", T, vals_list=[vals])

    def run():
        hecho = {}
        hecho["boxed"] = guardar("folder_neutro.layout_boxed", _layout_neutro(vista("web.external_layout_boxed")["arch_db"], "folder_neutro.layout_boxed"),
                                 nombre="Folder neutro (web.external_layout_boxed)")
        # «wave» solo lo usan los albaranes valorados (las facturas van con «boxed»): se neutraliza en el propio diseño,
        # porque otras copias de Nextdoo (membrete) heredan del albarán y buscan su t-call original
        wave = vista("web.external_layout_wave")
        xs = []
        for campo, html in (("company.company_details", NEUTRO_HTML), ("company.partner_id", NEUTRO_HTML)):
            if f't-field="{campo}"' in wave["arch_db"]:
                xs.append(f'<xpath expr="//*[@t-field=\'{campo}\']" position="replace">{html}</xpath>')
        if "vat_label" in wave["arch_db"]:
            xs.append('<xpath expr="//*[*[contains(@t-esc, \'vat_label\')]]" position="replace"/>')
        hecho["wave"] = guardar("folder_neutro.inh_layout_wave", "<data>" + "".join(xs) + "</data>", inherit_id=wave["id"], nombre="Folder neutro: layout wave")
        hecho["blanco"] = guardar("folder_neutro.layout_blanco", _layout_neutro(vista("web.external_layout_boxed")["arch_db"], "folder_neutro.layout_blanco", blanco=True),
                                  nombre="Folder neutro: albarán en blanco (papel con membrete)")
        # el «elegidor» igual que web.external_layout pero llamando a la copia neutra; INGRAF (5) sigue con su propio diseño y logo
        base = vista("web.external_layout")["arch_db"]
        orig_if = 't-if="company.external_report_layout_id" t-call="{{company.external_report_layout_id.sudo().key}}"'
        orig_else = 't-else="else" t-call="web.external_layout_standard"'
        if orig_if not in base or orig_else not in base:
            raise HTTPException(500, "web.external_layout ha cambiado: no lo toco")
        for nombre, destino in (("folder_neutro.external_layout", "folder_neutro.layout_boxed"), ("folder_neutro.external_layout_blanco", "folder_neutro.layout_blanco")):
            ext = base.replace('t-name="web.external_layout"', f't-name="{nombre}"')
            cond = "True" if destino.endswith("blanco") else "company.id != 5"   # albaranes en blanco para todas
            ext = ext.replace(orig_if, f't-if="{cond}" t-call="{destino}"')
            ext = ext.replace(orig_else, 't-else="else" t-call="{{company.external_report_layout_id.sudo().key or \'web.external_layout_standard\'}}"')
            hecho[nombre] = guardar(nombre, ext, nombre=f"Folder neutro ({nombre})")
        # documentos no oficiales: pedidos/presupuestos con logo y contacto de Folder; albaranes en blanco
        for key, de, a in (("sale.report_saleorder_document", "web.external_layout", "folder_neutro.external_layout"),
                           ("stock.report_delivery_document", "web.external_layout", "folder_neutro.external_layout_blanco"),
                           ("stock.report_delivery_document_copy_1_copy_1", "web.external_layout", "folder_neutro.external_layout_blanco")):
            v = vista(key)
            if not v or f't-call="{de}"' not in v["arch_db"]:
                hecho[key] = "sin cambio"
                continue
            extra = ('<xpath expr="//*[contains(@t-if, \'_get_edi_builders\')]" position="replace"/>'
                     if "_get_edi_builders" in v["arch_db"] else '')   # «Conecte su software con DISTRIPLUS…»
            if key == "sale.report_saleorder_document":
                # la forma de pago solo va en la factura: en pedidos y presupuestos, «Forma de pago: habitual»
                if 'name="order_note"' in v["arch_db"]:
                    extra += ('<xpath expr="//span[@name=\'order_note\']" position="attributes">'
                              '<attribute name="t-if">doc.note and \'realice su pago\' not in str(doc.note) and \'transferencia\' not in str(doc.note).lower()</attribute></xpath>')
                if "doc.payment_term_id.note" in v["arch_db"]:
                    extra += ('<xpath expr="//p[span[@t-field=\'doc.payment_term_id.note\']]" position="replace">'
                              '<p name="forma_pago_habitual"><strong>Forma de pago:</strong> habitual</p></xpath>')
            arch = (f'<data><xpath expr="//*[@t-call=\'{de}\']" position="attributes">'
                    f'<attribute name="t-call">{a}</attribute></xpath>{extra}</data>')
            hecho[key] = guardar("folder_neutro.inh_" + key.replace(".", "_"), arch, inherit_id=v["id"], nombre=f"Folder neutro: {key}")
        # la página del pedido en la web («Mis pedidos»): fuera el «Conecte su software con DISTRIPLUS…»
        v = vista("sale.sale_order_portal_template")
        if v and "_get_edi_builders" in v["arch_db"]:
            hecho["portal"] = guardar("folder_neutro.inh_sale_portal", '<data><xpath expr="//*[contains(@t-if, \'_get_edi_builders\')]" position="replace"/></data>',
                                      inherit_id=v["id"], nombre="Folder neutro: portal pedido")
        return hecho
    return guard(run)


@app.post("/api/admin/web_acceso")
async def admin_web_acceso(request: Request):
    """Solo admin: cómo se entra en la tienda web. {checkout: optional|mandatory|disabled, registro: b2b|b2c}
    b2b = solo se registra quien invitamos; mandatory = hay que entrar con usuario para hacer el pedido."""
    _solo_admin(request)
    b = await request.json()
    vals = {}
    if b.get("checkout") in ("optional", "mandatory", "disabled"):
        vals["account_on_checkout"] = b["checkout"]
    if b.get("registro") in ("b2b", "b2c"):
        vals["auth_signup_uninvited"] = b["registro"]
    if not vals:
        raise HTTPException(400, "Nada que cambiar")

    def run():
        ws = odoo.search_read("website", [("company_id", "=", 1)], ["id"], [1, 2, 3, 4, 5])
        odoo.call("website", "write", [1, 2, 3, 4, 5], ids=[w["id"] for w in ws], vals=vals)
        return odoo.search_read("website", [("id", "in", [w["id"] for w in ws])], ["name", "account_on_checkout", "auth_signup_uninvited"], [1, 2, 3, 4, 5])
    return guard(run)


@app.post("/api/admin/vista_neutra_activa")
async def admin_vista_neutra_activa(request: Request):
    """Solo admin: activar/desactivar una de nuestras vistas folder_neutro.* (para comparar). {key, activa}"""
    _solo_admin(request)
    b = await request.json()
    key = b.get("key") or ""
    if not key.startswith("folder_neutro."):
        raise HTTPException(400, "Solo vistas folder_neutro.*")

    def run():
        v = odoo.search_read("ir.ui.view", [("key", "=", key), ("active", "in", [True, False])], ["id"], [1, 2, 3, 4, 5], limit=1)
        if not v:
            raise HTTPException(404, "No existe")
        odoo.call("ir.ui.view", "write", [1, 2, 3, 4, 5], ids=[v[0]["id"]], vals={"active": bool(b.get("activa"))})
        return {"ok": True}
    return guard(run)


@app.post("/api/admin/descuento_web")
async def admin_descuento_web(request: Request):
    _solo_admin(request)
    b = await request.json()
    return guard(lambda: convertir_descuento_web(b.get("pedidos"), forzar=True))


@app.get("/api/ventas")
def api_ventas(request: Request, company: str = "all", q: str = ""):
    u = current_user(request)
    return guard(lambda: ventas_datos(u, company, q))


def ventas_datos(u, company="all", q=""):
    """Lo que enseña el panel de Ventas (también lo usa el Dashboard para sus totales)."""

    def run():
        try:
            if convertir_descuento_web() is not None and time.time() - _DTO_WEB_HECHO.get("ee", 0) > 300:
                _DTO_WEB_HECHO["ee"] = time.time()
                lanzar_compras_entre_empresas()
        except Exception:
            pass
        cids, cd = scope(u, company)
        # cliente o dirección de entrega (FACSA SEGORBE, FACSA ONDA…) o nº de pedido / referencia del cliente
        # (también por población: la del cliente o la de la dirección de entrega)
        cli = ["|", "|", "|", "|", "|", ("partner_id", "ilike", q), ("partner_shipping_id", "ilike", q), ("name", "ilike", q),
               ("client_order_ref", "ilike", q), ("partner_id.city", "ilike", q), ("partner_shipping_id.city", "ilike", q)] if q else []
        today = dt.date.today().isoformat()
        so = odoo.search_read("sale.order", cd + cli + [("state", "in", ["draft", "sent", "sale"])],
                              SO_FIELDS, cids, limit=600, order="date_order desc")
        presu, caduc, pedidos, albaranes, carritos = [], [], [], [], []
        # pedidos ya cobrados en el TPV («recuperar» el pedido en la tienda): están cerrados aunque Odoo los deje como pedido
        cobrado_tpv = {}
        vivos = [r["id"] for r in so if r["state"] == "sale" and r.get("invoice_status") != "invoiced"]
        if vivos:
            try:
                for l in odoo.search_read("pos.order.line", [("sale_order_origin_id", "in", vivos)], ["sale_order_origin_id", "price_subtotal_incl"], cids, limit=20000):
                    k = l["sale_order_origin_id"][0]
                    cobrado_tpv[k] = cobrado_tpv.get(k, 0) + (l.get("price_subtotal_incl") or 0)
            except Exception:
                cobrado_tpv = {}
        # lo que queda de verdad en cada pedido «servido»: algo sin entregar → vuelve a Pedidos; nada que entregar ni facturar → fuera
        resto = {}
        llenos = [r["id"] for r in so if r["state"] == "sale" and r.get("delivery_status") == "full" and r.get("invoice_status") != "invoiced"]
        if llenos:
            try:
                for l in odoo.search_read("sale.order.line", [("order_id", "in", llenos), ("display_type", "=", False), ("is_downpayment", "=", False)],
                                          ["order_id", "product_uom_qty", "qty_delivered", "qty_to_invoice", "product_type", "price_unit"], cids, limit=50000):
                    x = resto.setdefault(l["order_id"][0], [0, 0])
                    # descuentos, portes y servicios no se «sirven»: no cuentan como pendiente de servir
                    if l.get("product_type") != "service" and (l.get("price_unit") or 0) >= 0:
                        x[0] += max(0, (l.get("product_uom_qty") or 0) - (l.get("qty_delivered") or 0))
                    x[1] += max(0, l.get("qty_to_invoice") or 0)
            except Exception:
                resto = {}
        # albaranes ya facturados aunque el pedido no lo sepa (factura hecha en otra empresa o duplicada a mano,
        # sin enlace a las líneas del pedido): si TODOS sus albaranes servidos están marcados «facturado», fuera
        alb_fact = set()
        if llenos:
            try:
                est = {}
                for p in odoo.search_read("stock.picking", [("sale_id", "in", llenos), ("picking_type_code", "=", "outgoing"), ("state", "=", "done")],
                                          ["sale_id", "invoice_state"], cids, limit=20000):
                    est.setdefault(p["sale_id"][0], []).append(p.get("invoice_state"))
                alb_fact = {k for k, v in est.items() if v and all(x == "invoiced" for x in v)}
            except Exception:
                alb_fact = set()
        for r in so:
            # (un pedido a 0 € —precio sin poner— no es «cobrado en el TPV»: antes se escondía)
            if r["state"] == "sale" and (r.get("invoice_status") == "invoiced" or (r["id"] in cobrado_tpv and cobrado_tpv[r["id"]] >= (r.get("amount_total") or 0) - 0.05)):
                continue
            if r["id"] in alb_fact:
                continue
            if r["id"] in resto:
                falta, por_fact = resto[r["id"]]
                if falta > 0.001:
                    c = so_card(r, "pedido"); c["entrega"] = "partial"; pedidos.append(c); continue
                if por_fact <= 0.001:
                    continue
            if r["state"] == "draft" and r.get("website_id"):   # carrito de la web sin terminar: no es un presupuesto nuestro
                carritos.append(so_card(r, "carrito")); continue
            if r["state"] in ("draft", "sent"):
                if r.get("validity_date") and r["validity_date"] < today:
                    caduc.append(so_card(r, "caducado"))
                else:
                    presu.append(so_card(r, "presupuesto"))
            elif r["state"] == "sale":
                ds, inv = r.get("delivery_status"), r.get("invoice_status")
                if ds == "full":
                    if inv != "invoiced":
                        albaranes.append(so_card(r, "servido"))
                else:
                    pedidos.append(so_card(r, "pedido"))
        inv = odoo.search_read(
            "account.move",
            cd + (["|", "|", "|", "|", ("partner_id", "ilike", q), ("partner_shipping_id", "ilike", q), ("name", "ilike", q), ("invoice_origin", "ilike", q),
                   ("partner_id.city", "ilike", q)] if q else []) + [("move_type", "=", "out_invoice"), ("state", "=", "posted"),
                                                          ("payment_state", "in", ["not_paid", "partial"]), ("amount_residual", ">", 0)],
            ["name", "partner_id", "invoice_date", "invoice_date_due", "amount_total", "amount_residual",
             "payment_state", "company_id", "invoice_origin", "is_move_sent", "ref", "partner_shipping_id"], cids, limit=300, order="invoice_date desc")
        facturas = [{
            "id": r["id"], "model": "account.move", "ref": r["name"],
            "cliente": r["partner_id"][1] if r.get("partner_id") else "",
            "fecha": r.get("invoice_date") or "", "vence": r.get("invoice_date_due") or "",
            "total": r.get("amount_total") or 0, "pendiente": r.get("amount_residual") or 0,
            "empresa": short_company(r["company_id"][1] if r.get("company_id") else ""),
            "origen": r.get("invoice_origin") or "",
            "cid": r["company_id"][0] if r.get("company_id") else None,
            "vencida": bool(r.get("invoice_date_due") and r["invoice_date_due"] < today),
            "fac_enviada": bool(r.get("is_move_sent")),
            "pid": r["partner_id"][0] if r.get("partner_id") else None, "su_ref": r.get("ref") or "",
            "entrega_a": _entrega_corta(r),
        } for r in inv]
        # facturas de varios pedidos sin dirección propia: el punto de entrega del pedido de origen
        try:
            sin = {f["origen"].split(",")[0].strip(): f for f in facturas if not f["entrega_a"] and f["origen"]}
            if sin:
                for s in odoo.search_read("sale.order", [("name", "in", list(sin))], ["name", "partner_id", "partner_shipping_id"], cids):
                    sin[s["name"]]["entrega_a"] = _entrega_corta(s)
        except Exception as ex:
            print("[ventas] entrega facturas:", ex, flush=True)
        # reclamaciones de pago enviadas desde el panel: fecha de la última y cuántas
        if facturas:
            try:
                rec = odoo.search_read("mail.message", [("model", "=", "account.move"), ("res_id", "in", [f["id"] for f in facturas]),
                                                        ("body", "ilike", "Reclamación de pago enviada desde el panel")],
                                       ["res_id", "date"], cids, limit=2000, order="date desc")
                rmap = {}
                for m in rec:
                    x = rmap.setdefault(m["res_id"], [m["date"][:10], 0])
                    x[1] += 1
                for f in facturas:
                    if f["id"] in rmap:
                        f["reclamada"], f["reclamaciones"] = rmap[f["id"]]
            except Exception:
                pass
        # facturas que se han quedado en borrador (normalmente por falta de la ORD / referencia del cliente): sin validar ni enviar
        bor = odoo.search_read(
            "account.move",
            cd + (["|", ("partner_id", "ilike", q), ("partner_shipping_id", "ilike", q)] if q else []) + [("move_type", "in", ["out_invoice", "out_refund"]), ("state", "=", "draft")],
            ["name", "partner_id", "invoice_date", "create_date", "amount_total", "company_id", "invoice_origin", "ref", "move_type"],
            cids, limit=300, order="create_date desc")
        borradores = [{
            "id": r["id"], "model": "account.move", "ref": (r["name"] if r.get("name") not in (False, "/") else "Borrador") + (" (abono)" if r.get("move_type") == "out_refund" else ""),
            "cliente": r["partner_id"][1] if r.get("partner_id") else "",
            "fecha": r.get("invoice_date") or (r.get("create_date") or "")[:10], "vence": "",
            "total": r.get("amount_total") or 0, "pendiente": r.get("amount_total") or 0,
            "empresa": short_company(r["company_id"][1] if r.get("company_id") else ""),
            "origen": r.get("invoice_origin") or "", "su_ref": r.get("ref") or "", "borrador": True,
            "cid": r["company_id"][0] if r.get("company_id") else None, "vencida": False,
        } for r in bor]
        # la ORD solo la piden las empresas del Grupo Gimeno
        gim = _gimeno_ids(cids) if bor else set()
        if bor:
            pc = {p["id"]: p["commercial_partner_id"][0] for p in odoo.search_read(
                "res.partner", [("id", "in", list({r["partner_id"][0] for r in bor if r.get("partner_id")}))], ["commercial_partner_id"], cids)}
            for c, r in zip(borradores, bor):
                com = pc.get(r["partner_id"][0]) if r.get("partner_id") else None
                c["pide_ord"] = com in gim
        borradores.sort(key=lambda c: (not (c.get("pide_ord") and (not c["su_ref"] or re.fullmatch(r"S\d{4,}", c["su_ref"].strip(), re.I))), c["fecha"]))   # primero las de Gimeno sin ORD
        # marcas de lo hecho con cada presupuesto: enviado al cliente y reclamado (sin confirmar)
        # carritos: quién es (visitante sin identificar o cliente con email) y si ya se le ha escrito
        if carritos:
            ppid = list({c["pid"] for c in carritos if c.get("pid")})
            ems = {p["id"]: p.get("email") or "" for p in odoo.search_read("res.partner", [("id", "in", ppid)], ["email"], cids)} if ppid else {}
            for c in carritos:
                c["anonimo"] = "public user" in (c["cliente"] or "").lower() or "usuario público" in (c["cliente"] or "").lower() or not c.get("pid")
                c["email"] = "" if c["anonimo"] else ems.get(c.get("pid"), "")
                if c["anonimo"]:
                    c["cliente"] = "Visitante sin identificar"
            # los carritos de visitantes sin identificar no se enseñan: no se puede hacer nada con ellos
            # (para comprar hay que entrar con usuario, y solo se registra quien invitamos)
            carritos[:] = [c for c in carritos if not c["anonimo"]]
        pids =[c["id"] for c in presu + caduc + carritos]
        if pids:
            try:
                msgs = odoo.search_read("mail.message", [("model", "=", "sale.order"), ("res_id", "in", pids), ("message_type", "in", ["email", "comment", "email_outgoing"]),
                                                         ("subject", "!=", False)], ["res_id", "subject", "date"], cids, limit=5000, order="date asc")
            except Exception:
                msgs = []
            marca = {}
            for m in msgs:
                sj = (m.get("subject") or "").lower()
                d = (m.get("date") or "")[:10]
                if "carrito sin terminar" in sj:
                    marca.setdefault(m["res_id"], {})["ayuda"] = d
                elif "seguimos adelante" in sj or "seguimiento de su presupuesto" in sj:
                    marca.setdefault(m["res_id"], {})["reclamado"] = d
                elif "presupuesto" in sj or "quotation" in sj or "cotizaci" in sj:
                    marca.setdefault(m["res_id"], {})["enviado"] = d
            st = {r["id"]: r["state"] for r in so}
            for c in carritos:
                c["avisado"] = marca.get(c["id"], {}).get("ayuda", "")
            for c in presu + caduc:
                mk = marca.get(c["id"], {})
                c["enviado"] = mk.get("enviado") or ("sí" if st.get(c["id"]) == "sent" else "")
                c["reclamado"] = mk.get("reclamado", "")
        # pedidos y albaranes: marcar cuándo se le escribió al cliente desde el panel y si fue para reclamar la ORD
        pa = [c["id"] for c in pedidos + albaranes + presu + caduc if c.get("model", "sale.order") == "sale.order"]
        if pa:
            try:
                notas = odoo.search_read("mail.message", [("model", "=", "sale.order"), ("res_id", "in", pa), ("message_type", "=", "comment"),
                                                          ("body", "ilike", "Email enviado desde el panel")], ["res_id", "body", "date"], cids, limit=5000, order="date asc")
            except Exception:
                notas = []
            esc = {}
            for m in notas:
                d = (m.get("date") or "")[:10]
                x = esc.setdefault(m["res_id"], {"escrito": "", "ord": "", "veces": 0})
                x["escrito"] = d
                x["veces"] += 1
                if re.search(r"\bORD\b|n[úu]mero de pedido", m.get("body") or "", re.I):
                    x["ord"] = d
            for c in pedidos + albaranes + presu + caduc:
                x = esc.get(c["id"])
                if x:
                    c["escrito"], c["ord_reclamada"], c["escritos"] = x["escrito"], x["ord"], x["veces"]
        # Grupo Gimeno (facturas por su plataforma): en todas las tarjetas se marca si llevan la ORD o si falta
        try:
            todas = presu + caduc + pedidos + albaranes + facturas
            pp = list({c["pid"] for c in todas if c.get("pid")})
            if pp:
                gim_ = _gimeno_ids(cids)
                pcm = {p["id"]: p["commercial_partner_id"][0] for p in odoo.search_read("res.partner", [("id", "in", pp)], ["commercial_partner_id"], cids)}
                for c in todas:
                    if pcm.get(c.get("pid")) in gim_:
                        c["pide_ord"] = True
        except Exception as ex:
            print("[ventas] gimeno:", ex, flush=True)
        # los de transferencia primero: se facturan nada más servirlos para que paguen
        albaranes.sort(key=lambda c: not re.fullmatch(r"\s*transferencia\s*", c.get("pago") or "", re.I))
        out = {"presupuestos": presu, "caducados": caduc, "pedidos": pedidos, "carritos": carritos,
               "albaranes": albaranes, "facturas": facturas, "borradores": borradores}
        ocul = _ventas_ocultas_t()
        wd = {r["id"]: r.get("write_date") or "" for r in so}
        for oid_, t in list(ocul.items()):   # si se tocó en Odoo después de ocultarlo, vuelve a salir (el panel es espejo de Odoo)
            if t and wd.get(oid_, "") > t:
                _mostrar_venta(oid_); ocul.pop(oid_)
        # archivados: presupuestos cancelados en Odoo (últimos 12 meses) y los quitados del panel a mano
        arch = [c for c in presu + caduc if c["id"] in ocul]
        for c in arch:
            c["archivo"] = "panel"
        try:
            desde_a = (dt.date.today() - dt.timedelta(days=365)).isoformat()
            for r in odoo.search_read("sale.order", cd + cli + [("state", "=", "cancel"), ("date_order", ">=", desde_a)], SO_FIELDS, cids, limit=200, order="date_order desc"):
                c = so_card(r, "archivado"); c["archivo"] = "odoo"; arch.append(c)
        except Exception:
            pass
        out["archivados"] = arch
        out = {k: [c for c in v if c["cid"] in cids and not (k != "archivados" and c.get("model") == "sale.order" and c["id"] in ocul)] for k, v in out.items()}
        if sin_facturas(u):
            out.pop("facturas", None)   # almacén y compras no ven facturas
            out.pop("borradores", None)
        if "*" not in regla_empresas(u):
            # usuarios limitados: no ven ventas entre empresas del grupo, salvo Logipaper,
            # que para Distriplus es un cliente más (sus pedidos, albaranes y servidos salen como los de cualquiera)
            grupo = ["DISTRIPLUS", "INGRAF", "FERMASA"]
            out = {k: [c for c in v if not any(g in c["cliente"].upper() for g in grupo)] for k, v in out.items()}
        return out

    return run()


@app.get("/api/ventas/{oid}")
def api_detalle(request: Request, oid: int, company: str = "all"):
    u = current_user(request)

    def run():
        cids, cd = scope(u, company)
        if not odoo.search_read("sale.order", cd + [("id", "=", oid)], ["id"], cids):
            raise HTTPException(404, "No encontrado")
        lines = odoo.search_read("sale.order.line", [("order_id", "=", oid)],
                                 ["product_id", "name", "product_uom_qty", "qty_delivered", "qty_invoiced",
                                  "price_unit", "discount", "price_subtotal", "display_type", "is_downpayment", "product_type"], cids, order="sequence,id")
        # la «Entrega estándar» a 0 € y el «3% en su pedido» de la web (ya pasado a cada línea) no se enseñan
        lines = [l for l in lines if not (not l.get("display_type") and l.get("product_type") == "service" and not l.get("product_uom_qty")
                                          and not l.get("qty_invoiced") and re.search(r"entrega|en su pedido", l.get("name") or "", re.I))]
        msgs = odoo.search_read("mail.message", [("model", "=", "sale.order"), ("res_id", "=", oid)],
                                ["date", "author_id", "body", "subtype_id", "tracking_value_ids"], cids,
                                order="date desc", limit=60)
        hist = []
        for m in msgs:
            txt = re.sub(r"<[^>]+>", " ", m.get("body") or "").strip()
            txt = re.sub(r"\s+", " ", txt)
            if not txt and m.get("tracking_value_ids"):
                txt = f"{len(m['tracking_value_ids'])} campo(s) cambiado(s)"
            if not txt and m.get("subtype_id"):
                txt = m["subtype_id"][1]
            hist.append({"fecha": (m.get("date") or "")[:16], "quien": m["author_id"][1] if m.get("author_id") else "",
                         "texto": txt})
        pk = odoo.search_read("stock.picking", [("sale_id", "=", oid), ("picking_type_code", "=", "outgoing"), ("state", "!=", "cancel")],
                              ["name", "state", "date_done"], cids, order="id")
        so = odoo.search_read("sale.order", [("id", "=", oid)], ["partner_id", "state", "company_id", "invoice_status", "client_order_ref", "partner_invoice_id"], cids)[0]
        em = odoo.search_read("res.partner", [("id", "=", so["partner_id"][0])], ["email", "commercial_partner_id"], cids) if so.get("partner_id") else []
        # stock de cada artículo en almacén y tiendas, y lo pendiente de recibir de proveedor
        lines_ok = [l for l in lines if not l.get("display_type") and l.get("product_id")]
        pids = list({l["product_id"][0] for l in lines_ok})
        if pids:
            allowed = [c["id"] for c in allowed_companies(u)]
            stk = {}
            for nom, emp, loc in _ped.STOCKS:
                if emp not in allowed:
                    continue
                try:
                    for qq in odoo.search_read("stock.quant", [("product_id", "in", pids), ("location_id", "child_of", loc)], ["product_id", "quantity"],
                                               [emp] + [c for c in allowed if c != emp], limit=5000):
                        k = (qq["product_id"][0], nom)
                        stk[k] = stk.get(k, 0) + qq["quantity"]
                except Exception:
                    pass
            pend = {}
            try:
                # lo pedido a empresas del grupo (p. ej. Logipaper a Distriplus) no cuenta: Distriplus a su vez lo tiene que pedir a proveedor
                propias = {x["partner_id"][0] for x in odoo.search_read("res.company", [], ["partner_id"], [1, 2, 3, 4, 5])}
                # también lo que está en el borrador del proveedor (pedido desde el Panel AC o Compras y aún sin lanzar)
                for pl in odoo.search_read("purchase.order.line", [("product_id", "in", pids), ("order_id.state", "in", ["draft", "sent", "to approve", "purchase"])],
                                           ["product_id", "product_qty", "qty_received", "order_id", "partner_id", "date_planned", "state"], allowed, limit=2000):
                    falta = (pl.get("product_qty") or 0) - (pl.get("qty_received") or 0)
                    if falta > 0.001 and (pl.get("partner_id") or [0])[0] not in propias:
                        pend.setdefault(pl["product_id"][0], []).append({"po": pl["order_id"][1], "proveedor": (pl.get("partner_id") or [0, ""])[1],
                                                                         "cantidad": round(falta, 2), "fecha": (pl.get("date_planned") or "")[:10],
                                                                         "borrador": pl.get("state") not in ("purchase", "done"), "pol": pl["id"], "po_id": pl["order_id"][0]})
                # los borradores «Pendiente de Pxxxxx» son lo que no vino con su pedido: se enseñan como retraso, no como «sin lanzar»
                bids = list({x["po_id"] for v in pend.values() for x in v if x["borrador"]})
                if bids:
                    ori = {o["id"]: o.get("origin") or "" for o in odoo.search_read("purchase.order", [("id", "in", bids)], ["origin", "date_order"], allowed)}
                    for v in pend.values():
                        for x in v:
                            if x["borrador"] and ori.get(x["po_id"], "").startswith("Pendiente de"):
                                x["no_vino"] = ori[x["po_id"]].replace("Pendiente de ", "").split(" ")[0]
            except Exception:
                pass
            for l in lines_ok:
                p = l["product_id"][0]
                l["stock"] = [{"donde": nom, "hay": round(stk.get((p, nom), 0), 2)} for nom, emp, loc in _ped.STOCKS if emp in allowed]
                l["pendiente"] = pend.get(p, [])
            # margen de cada línea (administración y almacén): precio neto frente al coste del artículo; mínimo 30 % salvo catálogo Folder
            if es_admin(u) or u == "almacen":
                try:
                    emp = so["company_id"][0]
                    cs = {x["id"]: x for x in odoo.search_read("product.product", [("id", "in", pids)], ["standard_price", "product_tmpl_id"], [emp])}
                    tms = list({x["product_tmpl_id"][0] for x in cs.values()})
                    fol = {s["product_tmpl_id"][0] for s in odoo.search_read("product.supplierinfo", [("product_tmpl_id", "in", tms), ("partner_id", "=", 7007)],
                                                                             ["product_tmpl_id"], [1, 2, 3, 4, 5])}
                    for l in lines_ok:
                        x = cs.get(l["product_id"][0]) or {}
                        coste = x.get("standard_price") or 0
                        neto = (l.get("price_unit") or 0) * (1 - (l.get("discount") or 0) / 100)
                        if coste > 0 and neto > 0 and l.get("product_type") != "service":
                            l["coste"] = round(coste, 4)
                            l["margen"] = round((neto - coste) / coste * 100, 1)
                            l["cat_folder"] = x.get("product_tmpl_id", [0])[0] in fol
                except Exception as e:
                    print("[ventas] margen:", e, flush=True)
        # las notas (líneas de texto de Odoo) se enseñan debajo del artículo que tienen encima
        ult = None
        for l in lines:
            if not l.get("display_type"):
                ult = l
                l["notas"] = []
            elif l["display_type"] == "line_note" and ult is not None:
                ult["notas"].append({"id": l["id"], "texto": l.get("name") or ""})
        so2 = odoo.search_read("sale.order", [("id", "=", oid)], ["note", "client_order_ref"], cids)[0]
        nota_html = so2.get("note") or ""
        comentario = re.sub(r"\n{3,}", "\n\n", html_mod.unescape(re.sub(r"<[^>]+>", "", re.sub(r"</p>|<br\s*/?>", "\n", nota_html)))).strip()
        out = {"lineas": [l for l in lines if not l.get("display_type")], "historial": hist, "ord": so2.get("client_order_ref") or "", "comentario": comentario,
               "albaranes": [{"id": x["id"], "nombre": x["name"], "estado": x["state"], "fecha": (x.get("date_done") or "")[:10]} for x in pk],
               "email": (em[0].get("email") if em else "") or "", "estado": so["state"], "facturar": False}
        if so["state"] == "sale" and so.get("invoice_status") == "to invoice" and not sin_facturas(u):
            c = so["company_id"][0]
            inv_p = so.get("partner_invoice_id") or so.get("partner_id")
            emf = odoo.search_read("res.partner", [("id", "=", inv_p[0])], ["email"], cids) if inv_p else []
            out.update({"facturar": True, "su_ref": so.get("client_order_ref") or "",
                        "email_factura": (emf[0].get("email") if emf else "") or out["email"],
                        "pide_ord": bool(em) and em[0]["commercial_partner_id"][0] in _gimeno_ids(cids),
                        "diarios": [{"id": j["id"], "nombre": j["name"]} for j in odoo.search_read(
                            "account.journal", [("type", "=", "sale"), ("company_id", "=", c)], ["name"], [c], order="sequence,id")]})
            # qué empresa factura: se puede elegir (Distriplus/Logipaper/Ingraf). Por defecto la de la última factura a ese cliente
            emps = [x for x in (1, 4, 5) if x in cids]
            out["empresa"] = c
            out["empresas"] = [{"id": e, "nombre": n, "diarios": [{"id": j["id"], "nombre": j["name"]} for j in odoo.search_read(
                "account.journal", [("type", "=", "sale"), ("company_id", "=", e)], ["name"], [e], order="sequence,id")]}
                for e, n in ((x["id"], short_company(x["name"])) for x in odoo.search_read("res.company", [("id", "in", emps)], ["name"], cids))]
            out["empresa_def"] = c
            if em and c in (1, 4):
                ult = odoo.search_read("account.move", [("move_type", "=", "out_invoice"), ("state", "=", "posted"),
                                                        ("commercial_partner_id", "=", em[0]["commercial_partner_id"][0]), ("company_id", "in", [1, 4])],
                                       ["company_id"], [1, 4], order="invoice_date desc, id desc", limit=1)
                if ult and ult[0]["company_id"][0] in cids:
                    out["empresa_def"] = ult[0]["company_id"][0]
        # lo que falta por servir (para no facturar hoy 5 cosas y mañana otra suelta)
        if so["state"] == "sale":
            falta = []
            for l in odoo.search_read("sale.order.line", [("order_id", "=", oid), ("display_type", "=", False), ("is_downpayment", "=", False)],
                                      ["name", "product_uom_qty", "qty_delivered", "product_type", "price_unit"], cids, limit=500):
                f = (l.get("product_uom_qty") or 0) - (l.get("qty_delivered") or 0)
                if l.get("product_type") != "service" and (l.get("price_unit") or 0) >= 0 and f > 0.001:
                    falta.append({"articulo": (l.get("name") or "").splitlines()[0][:80], "cant": round(f, 2)})
            out["por_servir"] = falta
        pt = odoo.search_read("sale.order", [("id", "=", oid)], ["payment_term_id"], cids)
        out["pago"] = (pt[0].get("payment_term_id") or [0, ""])[1] if pt else ""
        return out

    return guard(run)


@app.post("/api/ventas/{oid}/datos")
async def api_ventas_datos(request: Request, oid: int, company: str = "all"):
    """{ord?, comentario?}: la ORD / nº de pedido del cliente y el comentario del presupuesto (sale en el PDF, como en Odoo)."""
    u = current_user(request)
    b = await request.json()

    def run():
        cids, cd = scope(u, company)
        so = odoo.search_read("sale.order", cd + [("id", "=", oid)], ["name", "company_id"], cids)
        if not so:
            raise HTTPException(404, "No encontrado")
        v = {}
        if "ord" in b:
            v["client_order_ref"] = re.sub(r"\s+", " ", str(b.get("ord") or "")).strip()[:120] or False
        if "comentario" in b:
            t = str(b.get("comentario") or "").strip()
            esc = lambda x: x.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            v["note"] = "".join(f"<p>{esc(p) or '<br>'}</p>" for p in t.split("\n")) if t else False
        if v:
            odoo.call("sale.order", "write", [so[0]["company_id"][0]], ids=[oid], vals=v)
        return {"ok": True}
    return guard(run)


def _devolver_linea(lid, c):
    """Devuelve (albarán de devolución validado) lo servido de una línea de venta, para que no cuente como entregado."""
    mv = odoo.search_read("stock.move", [("sale_line_id", "=", lid), ("state", "=", "done"), ("picking_code", "=", "outgoing")], ["id", "picking_id", "quantity"], [c])
    for pk in {m["picking_id"][0] for m in mv if m.get("picking_id")}:
        ctx = {"active_id": pk, "active_ids": [pk], "active_model": "stock.picking"}
        wid = odoo.call("stock.return.picking", "create", [c], vals_list=[{"picking_id": pk}], context=ctx)
        wid = wid[0] if isinstance(wid, list) else wid
        lineas = odoo.search_read("stock.return.picking.line", [("wizard_id", "=", wid)], ["id", "move_id", "quantity"], [c])
        if not lineas:
            raise HTTPException(400, "Odoo no deja devolver ese albarán")
        mios = {m["id"]: m["quantity"] for m in mv if m["picking_id"][0] == pk}
        for x in lineas:
            q = mios.get((x.get("move_id") or [0])[0], 0)
            odoo.call("stock.return.picking.line", "write", [c], ids=[x["id"]], vals={"quantity": q, "to_refund": True} if q else {"quantity": 0})
        r = None
        for metodo in ("action_create_returns", "create_returns"):
            try:
                r = odoo.call("stock.return.picking", metodo, [c], ids=[wid], context=ctx)
                break
            except Exception as ex:
                if "does not exist" not in str(ex) and "no existe" not in str(ex).lower() and "not found" not in str(ex).lower():
                    raise
        nuevo = (r or {}).get("res_id") if isinstance(r, dict) else None
        if not nuevo:
            ult = odoo.search_read("stock.picking", [("return_id", "=", pk)], ["id"], [c], limit=1, order="id desc")
            nuevo = ult[0]["id"] if ult else None
        if nuevo:
            for m in odoo.search_read("stock.move", [("picking_id", "=", nuevo)], ["id", "product_uom_qty"], [c]):
                odoo.call("stock.move", "write", [c], ids=[m["id"]], vals={"quantity": m["product_uom_qty"], "picked": True})
            odoo.call("stock.picking", "button_validate", [c], ids=[nuevo], context={"skip_sms": True, "skip_backorder": True})


def _servir_linea(lid, c):
    """Entrega solo lo de esa línea de venta (el resto del albarán, si lo hay, queda pendiente en otro). Devuelve el albarán o ''."""
    mv = odoo.search_read("stock.move", [("sale_line_id", "=", lid), ("state", "not in", ["done", "cancel"])], ["id", "picking_id", "product_uom_qty"], [c])
    if not mv:
        return ""
    for m in mv:
        odoo.call("stock.move", "write", [c], ids=[m["id"]], vals={"quantity": m["product_uom_qty"], "picked": True})
    pks = list({m["picking_id"][0] for m in mv if m.get("picking_id")})
    for p in pks:   # lo demás de ese albarán no se toca: sin marcar, pasa a otro albarán pendiente
        otros = odoo.search_read("stock.move", [("picking_id", "=", p), ("sale_line_id", "!=", lid), ("state", "not in", ["done", "cancel"])], ["id"], [c])
        if otros:
            odoo.call("stock.move", "write", [c], ids=[o["id"] for o in otros], vals={"picked": False})
    odoo.call("stock.picking", "button_validate", [c], ids=pks, context={"skip_sms": True, "skip_backorder": True})
    return ", ".join(p["name"] for p in odoo.search_read("stock.picking", [("id", "in", pks)], ["name"], [c]))


@app.post("/api/ventas/{oid}/lineas")
async def api_editar_lineas(request: Request, oid: int, company: str = "all"):
    """Editar el pedido/presupuesto como en Odoo: {accion: anadir|cantidad|precio|quitar, line_id?, product_id?, qty?, price?, discount?}."""
    u = current_user(request)
    b = await request.json()
    acc = b.get("accion")
    if acc not in ("anadir", "cantidad", "precio", "quitar", "nota", "nota_editar", "nota_quitar"):
        raise HTTPException(400, "Acción no válida")
    num = lambda v: float(str(v).replace(",", "."))

    def run():
        cids, cd = scope(u, company)
        so = odoo.search_read("sale.order", cd + [("id", "=", oid)], ["name", "state", "company_id", "locked"], cids)
        if not so:
            raise HTTPException(404, "No encontrado")
        so = so[0]
        c = so["company_id"][0]
        if so["state"] not in ("draft", "sent", "sale") or so.get("locked"):
            raise HTTPException(400, f"{so['name']} está cerrado o cancelado: no se puede cambiar")
        if acc == "anadir":
            pid, q = int(b.get("product_id") or 0), num(b.get("qty") or 1)
            if not pid or q <= 0:
                raise HTTPException(400, "Elige el artículo y la cantidad")
            v = {"order_id": oid, "product_id": pid, "product_uom_qty": q}
            if b.get("price") not in (None, ""):
                v["price_unit"] = num(b["price"])
            lid = odoo.call("sale.order.line", "create", [c], vals_list=[v])
            lid = lid[0] if isinstance(lid, list) else lid
            if so["state"] == "sale":
                # pedido ya servido (todo o en parte): lo añadido es algo que se olvidó apuntar → se da por servido para facturarlo a la vez
                ya = odoo.search_read("stock.picking", [("sale_id", "=", oid), ("picking_type_code", "=", "outgoing"), ("state", "=", "done")], ["id"], [c], limit=1)
                if ya:
                    alb = _servir_linea(lid, c)
                    if alb:
                        try:
                            odoo.call("sale.order", "message_post", [c], ids=[oid], body=f"Añadido desde el panel por {u} y dado por servido ({alb}): se había olvidado apuntar",
                                      message_type="comment", subtype_xmlid="mail.mt_note")
                        except Exception:
                            pass
                        return {"ok": True, "mensaje": f"Artículo añadido y dado por servido en {alb}: sale para facturar junto con el resto"}
                return {"ok": True, "mensaje": "Artículo añadido (se añade también al albarán pendiente)"}
            return {"ok": True, "mensaje": "Artículo añadido"}
        if acc in ("nota", "nota_editar", "nota_quitar"):
            txt = (b.get("texto") or "").strip()
            if acc == "nota":
                if not txt:
                    raise HTTPException(400, "Escribe la nota")
                # se mete justo debajo del artículo (y de sus notas): se renumeran las líneas para que quede en su sitio
                ls = odoo.search_read("sale.order.line", [("order_id", "=", oid)], ["id", "display_type"], [c], order="sequence,id")
                ids = [x["id"] for x in ls]
                tras = int(b.get("line_id") or 0)
                if tras not in ids:
                    raise HTTPException(404, "Esa línea ya no está en el presupuesto")
                pos = ids.index(tras) + 1
                while pos < len(ls) and ls[pos].get("display_type") == "line_note":
                    pos += 1
                nid = odoo.call("sale.order.line", "create", [c], vals_list=[{"order_id": oid, "display_type": "line_note", "name": txt[:2000],
                                                                               "product_uom_qty": 0, "price_unit": 0}])
                nid = nid[0] if isinstance(nid, list) else nid
                ids.insert(pos, nid)
                for i, x in enumerate(ids):
                    odoo.call("sale.order.line", "write", [c], ids=[x], vals={"sequence": 10 + i * 10})
                return {"ok": True, "mensaje": "Nota añadida debajo del artículo"}
            nid = int(b.get("nota_id") or 0)
            if not odoo.search_read("sale.order.line", [("id", "=", nid), ("order_id", "=", oid), ("display_type", "=", "line_note")], ["id"], [c]):
                raise HTTPException(404, "Esa nota ya no está")
            if acc == "nota_quitar" or not txt:
                odoo.call("sale.order.line", "unlink", [c], ids=[nid])
                return {"ok": True, "mensaje": "Nota quitada"}
            odoo.call("sale.order.line", "write", [c], ids=[nid], vals={"name": txt[:2000]})
            return {"ok": True, "mensaje": "Nota cambiada"}
        lid = int(b.get("line_id") or 0)
        l = odoo.search_read("sale.order.line", [("id", "=", lid), ("order_id", "=", oid)], ["product_uom_qty", "qty_delivered", "qty_invoiced", "name"], [c])
        if not l:
            raise HTTPException(404, "Esa línea ya no está en el pedido")
        l = l[0]
        if acc == "cantidad":
            q = num(b.get("qty"))
            if q < (l.get("qty_delivered") or 0):
                raise HTTPException(400, f"Ya se han servido {l['qty_delivered']:g}: no se puede poner menos")
            if q <= 0 and so["state"] != "sale":
                odoo.call("sale.order.line", "unlink", [c], ids=[lid])
            else:
                odoo.call("sale.order.line", "write", [c], ids=[lid], vals={"product_uom_qty": q})
        elif acc == "precio":
            v = {}
            if b.get("price") not in (None, ""):
                v["price_unit"] = num(b["price"])
            if b.get("discount") not in (None, ""):
                v["discount"] = num(b["discount"])
            if (l.get("qty_invoiced") or 0) > 0:
                raise HTTPException(400, "Esa línea ya está facturada: el precio se cambia en la factura")
            if v:
                odoo.call("sale.order.line", "write", [c], ids=[lid], vals=v)
        else:   # quitar
            if (l.get("qty_invoiced") or 0) > 0:
                raise HTTPException(400, "Esa línea ya está facturada: no se puede quitar (habría que hacer una factura rectificativa)")
            if (l.get("qty_delivered") or 0) > 0:
                _devolver_linea(lid, c)   # servida por error: se devuelve lo entregado de esa línea y queda a 0
                odoo.call("sale.order.line", "write", [c], ids=[lid], vals={"product_uom_qty": 0})
                try:
                    odoo.call("sale.order", "message_post", [c], ids=[oid], body=f"Línea «{(l.get('name') or '').splitlines()[0][:80]}» quitada desde el panel por {u}: se deshace su entrega (devolución) y queda a 0.",
                              message_type="comment", subtype_xmlid="mail.mt_note")
                except Exception:
                    pass
                return {"ok": True}
            if so["state"] == "sale":   # en un pedido confirmado Odoo no deja borrar la línea: se deja a 0 (se cancela en el albarán)
                odoo.call("sale.order.line", "write", [c], ids=[lid], vals={"product_uom_qty": 0})
            else:
                odoo.call("sale.order.line", "unlink", [c], ids=[lid])
        return {"ok": True}
    return guard(run)


AVISO_PREPARACION = "Folder - Aviso pedido en preparación"


PLANTILLAS_PRESU = {"presupuesto": "Folder - Envío de presupuesto", "sin_confirmar": "Folder - Presupuesto sin confirmar"}


@app.get("/ventas/{oid}/vista")
def vista_email(request: Request, oid: int, tipo: str = "presupuesto", company: str = "all"):
    """Cómo le llegaría el email al cliente (sin enviarlo): se monta con la misma plantilla de Odoo."""
    u = current_user(request)
    nombre = {**PLANTILLAS_PRESU, "preparacion": AVISO_PREPARACION}.get(tipo)
    if not nombre:
        raise HTTPException(400, "Tipo de email no válido")

    def run():
        cids, cd = scope(u, company)
        so = odoo.search_read("sale.order", cd + [("id", "=", oid)], ["name", "company_id", "partner_id"], cids)
        if not so:
            raise HTTPException(404, "No encontrado")
        c = so[0]["company_id"][0]
        tpl = odoo.search_read("mail.template", [("model", "=", "sale.order"), ("name", "=", nombre)], ["id", "report_template_ids"], [c], limit=1)
        if not tpl:
            raise HTTPException(400, f"No encuentro la plantilla «{nombre}» en Odoo")
        w = odoo.call("mail.compose.message", "create", [c], vals_list=[{"model": "sale.order", "res_ids": f"[{oid}]", "template_id": tpl[0]["id"],
                                                                         "composition_mode": "comment"}])
        w = w[0] if isinstance(w, list) else w
        m = odoo.search_read("mail.compose.message", [("id", "=", w)], ["subject", "body"], [c])[0]
        em = odoo.search_read("res.partner", [("id", "=", so[0]["partner_id"][0])], ["email"], [c] + [x for x in cids if x != c])
        return m, (em[0].get("email") if em else ""), bool(tpl[0].get("report_template_ids"))
    m, email, pdf = guard(run)
    import html as _h
    cab = (f'<div style="font:14px/1.5 -apple-system,Segoe UI,Arial,sans-serif;background:#f3eef9;border-bottom:1px solid #ddd;padding:12px 20px">'
           f'<b>Vista previa · no se ha enviado</b><br>Para: {_h.escape(email or "(el cliente no tiene email)")}<br>'
           f'Asunto: <b>{_h.escape(m.get("subject") or "")}</b>{"<br>📎 Adjunto: presupuesto en PDF" if pdf else ""}</div>')
    return HTMLResponse(f'<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                        f'<title>Vista previa del email</title></head><body style="margin:0;background:#fff">{cab}<div style="padding:16px">{m.get("body") or ""}</div></body></html>')


def _enviar_plantilla_so(c, oid, nombre, para, nota=""):
    """Manda la plantilla de Odoo «nombre» del pedido oid solo a los emails «para», con un comentario opcional encima."""
    import html as _h
    tpl = odoo.search_read("mail.template", [("model", "=", "sale.order"), ("name", "=", nombre)], ["id"], [c], limit=1)
    if not tpl:
        raise HTTPException(400, f"No encuentro la plantilla «{nombre}» en Odoo")
    ev = {"email_from": "Folder Castellón <info@foldercastellon.es>", "reply_to": "info@foldercastellon.es",
          "email_to": ",".join(para), "recipient_ids": [], "email_cc": ""}
    mid = odoo.call("mail.template", "send_mail", [c], ids=[tpl[0]["id"]], res_id=oid, force_send=not nota, email_values=ev)
    if nota:
        mid = mid[0] if isinstance(mid, list) else mid
        mm = odoo.search_read("mail.mail", [("id", "=", mid)], ["body_html"], [c])
        extra = ('<div style="margin:0 0 16px;padding:12px 14px;border-left:4px solid #f39200;background:#fff8ee;font-size:14px;line-height:1.5">'
                 + _h.escape(nota).replace("\n", "<br>") + "</div>")
        odoo.call("mail.mail", "write", [c], ids=[mid], vals={"body_html": extra + ((mm[0].get("body_html") or "") if mm else "")})
        odoo.call("mail.mail", "send", [c], ids=[mid])
    try:
        odoo.call("sale.order", "message_post", [c], ids=[oid], body=f"Email «{nombre}» enviado desde el panel a: {', '.join(para)}",
                  message_type="comment", subtype_xmlid="mail.mt_note")
    except Exception:
        pass


@app.post("/api/ventas/{oid}/guardar_email")
async def api_guardar_email(request: Request, oid: int, company: str = "all"):
    """Guarda en Odoo un email escrito a mano en el panel. {email, modo: 'principal'|'contacto', nombre?, cargo?}
    principal = email de la ficha de la empresa (si no tenía); contacto = persona nueva dentro de la empresa."""
    u = current_user(request)
    b = await request.json()
    em = (b.get("email") or "").strip().lower()
    if not re.fullmatch(r"[^@\s,;]+@[^@\s,;]+\.[A-Za-z]{2,}", em):
        raise HTTPException(400, "Email no válido")

    def run():
        cids, cd = scope(u, company)
        so = odoo.search_read("sale.order", cd + [("id", "=", oid)], ["partner_id", "company_id"], cids)
        if not so:
            raise HTTPException(404, "No encontrado")
        T = [1, 2, 3, 4, 5]
        c = so[0]["company_id"][0]
        com = odoo.search_read("res.partner", [("id", "=", so[0]["partner_id"][0])], ["commercial_partner_id"], T)[0]["commercial_partner_id"]
        ya = odoo.search_read("res.partner", ["|", ("id", "=", com[0]), ("parent_id", "=", com[0]), ("email", "=ilike", em)], ["name"], T, limit=1)
        if ya:
            return {"ok": True, "mensaje": f"Ese email ya estaba en Odoo ({ya[0]['name']})"}
        if b.get("modo") == "principal":
            actual = odoo.search_read("res.partner", [("id", "=", com[0])], ["email"], T)[0].get("email")
            if actual and not b.get("reemplazar"):
                raise HTTPException(400, "La ficha ya tiene un email (el de las facturas): guárdalo como contacto")
            odoo.call("res.partner", "write", [c], ids=[com[0]], vals={"email": em})
            msg = f"Guardado como email principal de {com[1]}"
        else:
            nom = re.sub(r"\s+", " ", b.get("nombre") or "").strip() or em.split("@")[0]
            v = {"parent_id": com[0], "type": "contact", "name": nom, "email": em}
            if (b.get("cargo") or "").strip():
                v["function"] = b["cargo"].strip()[:60]
            odoo.call("res.partner", "create", [c], vals_list=[v])
            msg = f"Contacto «{nom}» creado en {com[1]}"
        try:
            odoo.call("res.partner", "message_post", T, ids=[com[0]], body=f"{msg} desde el panel por {u}: {em}", message_type="comment", subtype_xmlid="mail.mt_note")
        except Exception:
            pass
        return {"ok": True, "mensaje": msg}

    return guard(run)


@app.get("/api/ventas/{oid}/correos")
def api_correos_cliente(request: Request, oid: int, company: str = "all"):
    """Todos los emails de la empresa del pedido y de sus contactos, para elegir a quién se manda."""
    u = current_user(request)

    def run():
        cids, cd = scope(u, company)
        so = odoo.search_read("sale.order", cd + [("id", "=", oid)], ["partner_id", "company_id"], cids)
        if not so:
            raise HTTPException(404, "No encontrado")
        T = [1, 2, 3, 4, 5]
        p = odoo.search_read("res.partner", [("id", "=", so[0]["partner_id"][0])], ["commercial_partner_id"], T)[0]
        com = p["commercial_partner_id"][0]
        ps = odoo.search_read("res.partner", ["|", ("id", "=", com), ("parent_id", "=", com), ("email", "!=", False)],
                              ["name", "email", "type", "function", "parent_id"], T, limit=60)
        out, vistos = [], set()
        for x in sorted(ps, key=lambda x: (x["id"] != so[0]["partner_id"][0], x["id"] != com, x["name"].lower())):
            for e in re.split(r"[,;\s]+", x["email"] or ""):
                e = e.strip().lower()
                if "@" in e and e not in vistos:
                    vistos.add(e)
                    out.append({"email": e, "nombre": x["name"] if x.get("parent_id") else "Ficha de la empresa",
                                "cargo": x.get("function") or {"invoice": "facturación", "delivery": "entrega"}.get(x.get("type"), ""),
                                "del_pedido": x["id"] == so[0]["partner_id"][0]})
        return _con_quien_pide(out, [oid])

    return guard(run)


def _con_quien_pide(out, so_ids):
    """Pone de primeras el email de quien pidió el pedido (punto de entrega o persona que lo mandó por correo)."""
    try:
        from .quienpide import emails_pedido
        doms = {e["email"].split("@")[1] for e in out if "@" in e["email"]} - {"gmail.com", "hotmail.com", "yahoo.es", "outlook.com", "telefonica.net"}
        extra = emails_pedido(DATA, odoo, so_ids, sorted(doms))
    except Exception as ex:
        print("[correos] quien pide:", ex, flush=True)
        extra = []
    ya = {e["email"] for e in extra}
    for i, e in enumerate(extra):
        # marcado de primeras: el más probable, y los que citan la ORD o son el punto de entrega
        e["quien_pide"] = i == 0 or (e.get("peso") or 0) >= 30
        e["cargo"] = ("👤 quien pidió · " if e["quien_pide"] else "posible · ") + (e.get("cargo") or "")
    return extra + [e for e in out if e["email"] not in ya]


@app.post("/api/ventas/{oid}/email")
async def api_email_presu(request: Request, oid: int, company: str = "all"):
    """{tipo}: 'presupuesto' manda el presupuesto en PDF al cliente; 'sin_confirmar' le pregunta si lo archivamos o necesita cambios."""
    u = current_user(request)
    try:
        b = await request.json()
    except Exception:
        b = {}
    tipo = b.get("tipo") or ""
    if tipo == "carrito":
        return guard(lambda: _email_carrito(u, oid, company))
    plantillas = {**PLANTILLAS_PRESU, "preparacion": AVISO_PREPARACION}   # preparacion: aviso de que su pedido se está preparando
    if tipo not in plantillas:
        raise HTTPException(400, "Tipo de email no válido")

    def run():
        cids, cd = scope(u, company)
        so = odoo.search_read("sale.order", cd + [("id", "=", oid)], ["name", "state", "company_id", "partner_id"], cids)
        if not so:
            raise HTTPException(404, "No encontrado")
        so = so[0]
        c = so["company_id"][0]
        # a quién: los correos que se elijan en el panel (contactos de la empresa o uno escrito a mano); si no, el de la ficha
        para = [e.strip().lower() for e in (b.get("para") or []) if isinstance(e, str)]
        para = list(dict.fromkeys(e for e in para if re.fullmatch(r"[^@\s,;]+@[^@\s,;]+\.[A-Za-z]{2,}", e)))
        if b.get("para") and not para:
            raise HTTPException(400, "Ningún email válido")
        if not para:
            em = odoo.search_read("res.partner", [("id", "=", so["partner_id"][0])], ["email"], [c] + [x for x in cids if x != c])
            if not em or not em[0].get("email"):
                raise HTTPException(400, "El cliente no tiene email en su ficha")
            para = [em[0]["email"]]
        tpl = odoo.search_read("mail.template", [("model", "=", "sale.order"), ("name", "=", plantillas[tipo])], ["id"], [c], limit=1)
        if not tpl:
            raise HTTPException(400, f"No encuentro la plantilla «{plantillas[tipo]}» en Odoo")
        ev = {"email_from": remitente(c), "reply_to": "info@foldercastellon.es"}
        if b.get("para"):
            ev.update({"email_to": ",".join(para), "recipient_ids": [], "email_cc": ""})
        nota = (b.get("nota") or "").strip()
        if c == INGRAF:
            # INGRAF: se prepara el correo de la plantilla, se le pone el logo y los datos de INGRAF (y la nota, si hay) y se envía
            import html as _h
            mid = odoo.call("mail.template", "send_mail", [c], ids=[tpl[0]["id"]], res_id=oid, force_send=False, email_values=ev)
            mid = mid[0] if isinstance(mid, list) else mid
            mm = odoo.search_read("mail.mail", [("id", "=", mid)], ["body_html", "subject"], [c])
            extra = ('<div style="margin:0 0 16px;padding:12px 14px;border-left:4px solid #f39200;background:#fff8ee;font-size:14px;line-height:1.5">'
                     + _h.escape(nota).replace("\n", "<br>") + "</div>") if nota else ""
            vals = {"body_html": marca_ingraf(extra + ((mm[0].get("body_html") or "") if mm else ""), c)}
            if mm and mm[0].get("subject"):
                vals["subject"] = mm[0]["subject"].replace("Folder Castellón", "INGRAF Castellón")
            odoo.call("mail.mail", "write", [c], ids=[mid], vals=vals)
            odoo.call("mail.mail", "send", [c], ids=[mid])
        elif not nota:
            odoo.call("mail.template", "send_mail", [c], ids=[tpl[0]["id"]], res_id=oid, force_send=True, email_values=ev)
        else:
            # comentario o pregunta del panel encima del texto de siempre: se prepara el correo, se le añade y se envía
            import html as _h
            mid = odoo.call("mail.template", "send_mail", [c], ids=[tpl[0]["id"]], res_id=oid, force_send=False, email_values=ev)
            mid = mid[0] if isinstance(mid, list) else mid
            mm = odoo.search_read("mail.mail", [("id", "=", mid)], ["body_html"], [c])
            extra = ('<div style="margin:0 0 16px;padding:12px 14px;border-left:4px solid #f39200;background:#fff8ee;font-size:14px;line-height:1.5">'
                     + _h.escape(nota).replace("\n", "<br>") + "</div>")
            odoo.call("mail.mail", "write", [c], ids=[mid], vals={"body_html": extra + ((mm[0].get("body_html") or "") if mm else "")})
            odoo.call("mail.mail", "send", [c], ids=[mid])
        if b.get("para"):
            try:
                odoo.call("sale.order", "message_post", [c], ids=[oid], body=f"Email «{plantillas[tipo]}» enviado desde el panel a: {', '.join(para)}",
                          message_type="comment", subtype_xmlid="mail.mt_note")
            except Exception:
                pass
        if tipo == "presupuesto" and so["state"] == "draft":
            try:
                odoo.call("sale.order", "write", [c], ids=[oid], vals={"state": "sent"})
            except Exception:
                pass
        return {"ok": True, "pedido": so["name"], "email": ", ".join(para)}

    return guard(run)


# Correos de INGRAF (imprenta): logo de Factoría Creativa y datos de INGRAF, para que el cliente sepa a quién hacer la ORD.
# El contacto (info@, teléfonos, web) y los colores son los de siempre. Los albaranes impresos no cambian.
from .marca import INGRAF, remitente, marca_ingraf   # noqa: E402


PLANTILLA_MSG = {"albaran": ("Panel - Mensaje al cliente con albarán", "stock.picking", "folder_albaran_membrete.report_delivery_membrete"),
                 "pedido": ("Panel - Mensaje al cliente con pedido", "sale.order", "sale.report_saleorder"),
                 "mandato": ("Panel - Orden SEPA para firmar", "sdd.mandate", "account_sepa_direct_debit.sdd_mandate_form_report"),
                 "factura": ("Panel - Mensaje al cliente con factura", "account.move", "account.report_invoice")}


def _plantilla_msg(tipo, c):
    """Plantilla de Odoo que solo sirve para adjuntar el PDF (albarán con membrete o pedido): el texto lo pone el panel. Se crea si no está."""
    nombre, modelo, informe = PLANTILLA_MSG[tipo]
    T = [1, 2, 3, 4, 5]
    t = odoo.search_read("mail.template", [("name", "=", nombre)], ["id"], T, limit=1)
    if t:
        return t[0]["id"]
    rep = odoo.search_read("ir.actions.report", [("report_name", "=", informe)], ["id"], T, limit=1)
    mod = odoo.search_read("ir.model", [("model", "=", modelo)], ["id"], T, limit=1)
    if not rep or not mod:
        raise HTTPException(500, f"No encuentro el informe {informe} en Odoo")
    r = odoo.call("mail.template", "create", [c], vals_list=[{
        "name": nombre, "model_id": mod[0]["id"], "subject": "{{ object.name }}", "body_html": "<p></p>",
        "email_from": "Folder Castellón <info@foldercastellon.es>", "reply_to": "info@foldercastellon.es",
        "report_template_ids": [(6, 0, [rep[0]["id"]])], "auto_delete": False}])
    return r[0] if isinstance(r, list) else r


@app.post("/api/ventas/{oid}/mensaje")
async def api_mensaje_cliente(request: Request, oid: int, company: str = "all"):
    """Escribir al cliente sobre su pedido (falta la ORD, dónde se envía…) desde info@, con el albarán con membrete
    o el pedido en PDF. {para, asunto, texto, adjunto: 'albaran'|'pedido'|'', albaran_id}. Queda anotado en el pedido."""
    u = current_user(request)
    b = await request.json()
    para = ",".join(x.strip() for x in re.split(r"[;,\s]+", b.get("para") or "") if x.strip())
    if not para or not all(re.fullmatch(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}", x) for x in para.split(",")):
        raise HTTPException(400, "Revisa el email del destinatario")
    texto = (b.get("texto") or "").strip()
    if len(texto) < 3:
        raise HTTPException(400, "Escribe el mensaje")
    adj = b.get("adjunto") or ""

    def run():
        cids, cd = scope(u, company)
        so = odoo.search_read("sale.order", cd + [("id", "=", oid)], ["name", "company_id", "partner_id", "picking_ids"], cids)
        if not so:
            raise HTTPException(404, "No encontrado")
        so = so[0]
        c = so["company_id"][0]
        asunto = (b.get("asunto") or "").strip() or f"Su pedido {so['name']} · Folder Castellón"
        e = lambda t: str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        cuerpo = "".join(f"<p>{e(p).replace(chr(10), '<br>')}</p>" for p in re.split(r"\n\s*\n", texto))
        html = f"""<div style="font-family:Arial,Helvetica,sans-serif;color:#1f1b2e;max-width:600px;margin:auto;font-size:15px;line-height:1.5">
<div style="background:#3A1F73;color:#fff;padding:14px 20px;border-radius:8px 8px 0 0"><b style="font-size:19px">Folder Castellón</b>
<span style="float:right;font-size:13px;opacity:.85">Pedido {e(so['name'])}</span></div>
<div style="border:1px solid #e4e1da;border-top:0;padding:18px 20px;border-radius:0 0 8px 8px">{cuerpo}
<p>Un saludo,<br><b>Folder Castellón</b><br><span style="color:#6b6778;font-size:13px">info@foldercastellon.es · Tel. 964 27 04 31 · WhatsApp 673 10 96 93 · www.foldercastellon.com</span></p>
</div></div>"""
        if c == INGRAF:
            asunto = asunto.replace("Folder Castellón", "INGRAF Castellón")
        ev = {"email_to": para, "subject": asunto, "body_html": marca_ingraf(html, c), "email_from": remitente(c),
              "reply_to": "info@foldercastellon.es", "recipient_ids": [(6, 0, [])]}
        if adj == "albaran":
            pid = int(b.get("albaran_id") or 0)
            if pid not in (so.get("picking_ids") or []):
                raise HTTPException(400, "Ese albarán no es de este pedido")
            odoo.call("mail.template", "send_mail", [c], ids=[_plantilla_msg("albaran", c)], res_id=pid, force_send=True, email_values=ev)
        elif adj == "pedido":
            odoo.call("mail.template", "send_mail", [c], ids=[_plantilla_msg("pedido", c)], res_id=oid, force_send=True, email_values=ev)
        else:
            r = odoo.call("mail.mail", "create", [c], vals_list=[{**ev, "model": "sale.order", "res_id": oid, "auto_delete": False}])
            mid = r[0] if isinstance(r, list) else r
            odoo.call("mail.mail", "send", [c], ids=[mid])
        nota = {"albaran": " (con el albarán con membrete)", "pedido": " (con el pedido en PDF)"}.get(adj, "")
        try:
            odoo.call("sale.order", "message_post", [c], ids=[oid], body=f"Email enviado desde el panel por {e(nombre_usuario(u))} a {e(para)}{nota}:<br><b>{e(asunto)}</b><br>{e(texto).replace(chr(10), '<br>')}",
                      message_type="comment", subtype_xmlid="mail.mt_note")
        except Exception:
            pass
        return {"ok": True, "para": para}
    return guard(run)


def _factura_y_emails(u, fid, company):
    """La factura (si el usuario la puede ver) y todos los emails de la empresa del cliente y sus contactos."""
    cids, cd = scope(u, company)
    mv = odoo.search_read("account.move", cd + [("id", "=", fid), ("move_type", "in", ["out_invoice", "out_refund"])],
                          ["name", "state", "partner_id", "company_id", "amount_total", "amount_residual", "invoice_date",
                           "invoice_date_due", "move_type", "partner_bank_id"], cids)
    if not mv:
        raise HTTPException(404, "No encuentro la factura")
    mv = mv[0]
    T = [1, 2, 3, 4, 5]
    # cuenta donde nos tienen que pagar: la de la factura o, si no tiene, la del diario de banco de esa empresa
    iban = ""
    try:
        if mv.get("partner_bank_id"):
            iban = odoo.search_read("res.partner.bank", [("id", "=", mv["partner_bank_id"][0])], ["acc_number"], T)[0]["acc_number"]
        else:
            j = odoo.search_read("account.journal", [("type", "=", "bank"), ("company_id", "=", mv["company_id"][0]), ("bank_account_id", "!=", False)],
                                 ["bank_account_id"], T, limit=1, order="sequence")
            if j:
                iban = odoo.search_read("res.partner.bank", [("id", "=", j[0]["bank_account_id"][0])], ["acc_number"], T)[0]["acc_number"]
    except Exception:
        pass
    mv["iban"] = iban or ""
    pid = mv["partner_id"][0]
    com = odoo.search_read("res.partner", [("id", "=", pid)], ["commercial_partner_id"], T)[0]["commercial_partner_id"][0]
    ps = odoo.search_read("res.partner", ["|", ("id", "=", com), ("parent_id", "=", com), ("email", "!=", False)],
                          ["name", "email", "type", "function", "parent_id"], T, limit=60)
    out, vistos = [], set()
    for x in sorted(ps, key=lambda x: (x["id"] != pid, x["id"] != com, x.get("type") != "invoice", x["name"].lower())):
        for e in re.split(r"[,;\s]+", x["email"] or ""):
            e = e.strip().lower()
            if "@" in e and e not in vistos:
                vistos.add(e)
                out.append({"email": e, "nombre": x["name"] if x.get("parent_id") else "Ficha de la empresa",
                            "cargo": x.get("function") or {"invoice": "facturación", "delivery": "entrega"}.get(x.get("type"), ""),
                            "de_la_factura": x["id"] == pid})
    try:
        origen = odoo.search_read("account.move", [("id", "=", fid)], ["invoice_origin"], T)[0].get("invoice_origin") or ""
        nombres = [n.strip() for n in origen.split(",") if n.strip()]
        sids = [s["id"] for s in odoo.search_read("sale.order", [("name", "in", nombres)], ["id"], T)] if nombres else []
        if sids:
            out = _con_quien_pide(out, sids[:5])
    except Exception as ex:
        print("[factura] quien pide:", ex, flush=True)
    return mv, out


@app.get("/api/facturas/{fid}/correos")
def api_factura_correos(request: Request, fid: int, company: str = "all"):
    u = current_user(request)

    def run():
        mv, out = _factura_y_emails(u, fid, company)
        return {"factura": mv["name"], "estado": mv["state"], "emails": out, "iban": mv["iban"], "empresa": mv["company_id"][1],
                "fecha": mv.get("invoice_date") or "", "vence": mv.get("invoice_date_due") or "",
                "total": mv.get("amount_total") or 0, "pendiente": mv.get("amount_residual") or 0}
    return guard(run)


@app.get("/api/facturas/{fid}/lineas")
def api_factura_lineas(request: Request, fid: int, company: str = "all"):
    """Las líneas de la factura (artículo, cantidad, precio, dto., subtotal) para verlas en el panel sin abrir Odoo."""
    u = current_user(request)
    if sin_facturas(u):
        raise HTTPException(403, "No tienes acceso a las facturas")

    def run():
        cids, cd = scope(u, company)
        mv = odoo.search_read("account.move", [("id", "=", fid), ("move_type", "in", ["out_invoice", "out_refund"])], ["id"], cids)
        if not mv:
            raise HTTPException(404, "No encontrada")
        ls = odoo.search_read("account.move.line", [("move_id", "=", fid), ("display_type", "in", ["product", "line_section", "line_note"])],
                              ["name", "product_id", "quantity", "price_unit", "discount", "price_subtotal", "display_type", "sale_line_ids"], cids,
                              order="sequence, id", limit=1000)
        return {"lineas": [{"tipo": l["display_type"], "articulo": (l.get("product_id") or [0, ""])[1] or (l.get("name") or ""),
                            "texto": l.get("name") or "", "cantidad": l.get("quantity") or 0, "precio": l.get("price_unit") or 0,
                            "dto": l.get("discount") or 0, "subtotal": l.get("price_subtotal") or 0} for l in ls]}
    return guard(run)


@app.post("/api/facturas/{fid}/email")
async def api_factura_email(request: Request, fid: int, company: str = "all"):
    """Envía la factura en PDF desde info@ a los emails elegidos. {para:[...], texto}: el texto va en el cuerpo
    («Adjuntamos la factura solicitada.» + lo que se añada). Queda anotado en la factura y marcada como enviada."""
    u = current_user(request)
    b = await request.json()
    para = [x.strip().lower() for x in (b.get("para") or []) if x and x.strip()]
    if not para or not all(re.fullmatch(r"[^@\s,;]+@[^@\s,;]+\.[A-Za-z]{2,}", x) for x in para):
        raise HTTPException(400, "Revisa los emails")
    texto = (b.get("texto") or "").strip() or "Adjuntamos la factura solicitada."
    reclamar = b.get("tipo") == "reclamar"

    def run():
        mv, _ = _factura_y_emails(u, fid, company)
        if mv["state"] != "posted":
            raise HTTPException(400, "La factura está en borrador: confírmala antes de enviarla")
        c = mv["company_id"][0]
        std = odoo.search_read("ir.model.data", [("module", "=", "account"), ("name", "=", "email_template_edi_invoice")], ["res_id"], [c], limit=1)
        if not std:
            raise HTTPException(400, "No encuentro la plantilla de facturas en Odoo")
        e = lambda t: str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        doc = "el abono" if mv.get("move_type") == "out_refund" else "la factura"
        cuerpo = "".join(f"<p>{e(p).replace(chr(10), '<br>')}</p>" for p in re.split(r"\n\s*\n", texto))
        html = f"""<div style="font-family:Arial,Helvetica,sans-serif;color:#1f1b2e;max-width:600px;margin:auto;font-size:15px;line-height:1.5">
<div style="background:#3A1F73;color:#fff;padding:14px 20px;border-radius:8px 8px 0 0"><b style="font-size:19px">Folder Castellón</b>
<span style="float:right;font-size:13px;opacity:.85">Factura {e(mv['name'])}</span></div>
<div style="border:1px solid #e4e1da;border-top:0;padding:18px 20px;border-radius:0 0 8px 8px"><p>Buenos días:</p>{cuerpo}
<p>Un saludo,<br><b>Folder Castellón</b><br><span style="color:#6b6778;font-size:13px">info@foldercastellon.es · Tel. 964 27 04 31 · WhatsApp 673 10 96 93 · www.foldercastellon.com</span></p>
</div></div>"""
        ev = {"email_to": ",".join(para), "recipient_ids": [(6, 0, [])], "email_cc": "", "body_html": html,
              "subject": (f"Recordatorio de pago · Factura {mv['name']}" if reclamar else f"Factura {mv['name']}") + (" · INGRAF Castellón" if c == INGRAF else " · Folder Castellón"),
              "email_from": remitente(c), "reply_to": "info@foldercastellon.es"}
        ev["body_html"] = marca_ingraf(html, c)
        odoo.call("mail.template", "send_mail", [c], ids=[std[0]["res_id"]], res_id=fid, force_send=True, email_values=ev)
        try:
            odoo.call("account.move", "write", [c], ids=[fid], vals={"is_move_sent": True})
            cab = "Reclamación de pago enviada desde el panel" if reclamar else "Email enviado desde el panel"
            odoo.call("account.move", "message_post", [c], ids=[fid], body=f"{cab} por {e(nombre_usuario(u))} a {e(', '.join(para))} ({doc} en PDF):<br>{e(texto).replace(chr(10), '<br>')}",
                      message_type="comment", subtype_xmlid="mail.mt_note")
        except Exception:
            pass
        return {"ok": True, "para": ", ".join(para)}
    return guard(run)


@app.post("/api/facturas/{fid}/vencimiento")
async def api_factura_vencimiento(request: Request, fid: int, company: str = "all"):
    """Corrige la fecha de vencimiento de una factura ya confirmada. {fecha: 'YYYY-MM-DD'}.
    Cambia el vencimiento del apunte a cobrar (lo que Odoo usa para vencida / remesas) y lo anota en la factura."""
    u = current_user(request)
    b = await request.json()
    fecha = (b.get("fecha") or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", fecha):
        raise HTTPException(400, "Fecha no válida")

    def run():
        cids, cd = scope(u, company)
        mv = odoo.search_read("account.move", cd + [("id", "=", fid), ("move_type", "in", ["out_invoice", "out_refund"])],
                              ["name", "state", "company_id", "invoice_date", "invoice_date_due", "payment_state"], cids)
        if not mv:
            raise HTTPException(404, "No encuentro la factura")
        mv = mv[0]
        c = mv["company_id"][0]
        if mv.get("invoice_date") and fecha < mv["invoice_date"]:
            raise HTTPException(400, "El vencimiento no puede ser anterior a la fecha de la factura")
        if mv["state"] == "draft":
            odoo.call("account.move", "write", [c], ids=[fid], vals={"invoice_date_due": fecha, "invoice_payment_term_id": False})
        else:
            ls = odoo.search_read("account.move.line", [("move_id", "=", fid), ("account_type", "=", "asset_receivable"), ("reconciled", "=", False)],
                                  ["id", "date_maturity"], [c])
            if not ls:
                raise HTTPException(400, "Esa factura ya no tiene nada pendiente de cobro")
            if len(ls) > 1:
                raise HTTPException(400, f"Esta factura tiene {len(ls)} plazos de cobro: cámbiala en Odoo (pestaña Apuntes contables)")
            odoo.call("account.move.line", "write", [c], ids=[ls[0]["id"]], vals={"date_maturity": fecha})
            # en este Odoo el vencimiento de la factura no se recalcula solo desde el apunte: se pone también en la factura
            odoo.call("account.move", "write", [c], ids=[fid], vals={"invoice_date_due": fecha})
        nuevo = odoo.search_read("account.move", [("id", "=", fid)], ["invoice_date_due"], [c])[0]["invoice_date_due"]
        try:
            odoo.call("account.move", "message_post", [c], ids=[fid],
                      body=f"Vencimiento cambiado desde el panel por {nombre_usuario(u)}: {mv.get('invoice_date_due') or '—'} → {nuevo}",
                      message_type="comment", subtype_xmlid="mail.mt_note")
        except Exception:
            pass
        return {"ok": True, "vence": nuevo}
    return guard(run)


@app.post("/api/facturas/{fid}/guardar_email")
async def api_factura_guardar_email(request: Request, fid: int, company: str = "all"):
    """Guarda en Odoo un email escrito a mano al enviar una factura (como contacto nuevo o email principal si la ficha no tenía)."""
    u = current_user(request)
    b = await request.json()
    em = (b.get("email") or "").strip().lower()
    if not re.fullmatch(r"[^@\s,;]+@[^@\s,;]+\.[A-Za-z]{2,}", em):
        raise HTTPException(400, "Email no válido")

    def run():
        mv, _ = _factura_y_emails(u, fid, company)
        T, c = [1, 2, 3, 4, 5], mv["company_id"][0]
        com = odoo.search_read("res.partner", [("id", "=", mv["partner_id"][0])], ["commercial_partner_id"], T)[0]["commercial_partner_id"]
        ya = odoo.search_read("res.partner", ["|", ("id", "=", com[0]), ("parent_id", "=", com[0]), ("email", "=ilike", em)], ["name"], T, limit=1)
        if ya:
            return {"ok": True, "mensaje": f"Ese email ya estaba en Odoo ({ya[0]['name']})"}
        if b.get("modo") == "principal":
            if odoo.search_read("res.partner", [("id", "=", com[0])], ["email"], T)[0].get("email"):
                raise HTTPException(400, "La ficha ya tiene un email: guárdalo como contacto")
            odoo.call("res.partner", "write", [c], ids=[com[0]], vals={"email": em})
            msg = f"Guardado como email principal de {com[1]}"
        else:
            nom = re.sub(r"\s+", " ", b.get("nombre") or "").strip() or em.split("@")[0]
            v = {"parent_id": com[0], "type": "contact", "name": nom, "email": em}
            if (b.get("cargo") or "").strip():
                v["function"] = b["cargo"].strip()[:60]
            odoo.call("res.partner", "create", [c], vals_list=[v])
            msg = f"Contacto «{nom}» creado en {com[1]}"
        return {"ok": True, "mensaje": msg}
    return guard(run)


def _email_carrito(u, oid, company):
    """Carrito de la web sin terminar: email al cliente ofreciendo ayuda para completarlo. Queda anotado en el pedido."""
    cids, cd = scope(u, company)
    so = odoo.search_read("sale.order", cd + [("id", "=", oid)], ["name", "state", "company_id", "partner_id", "amount_total", "website_id"], cids)
    if not so or so[0]["state"] != "draft":
        raise HTTPException(404, "Ese carrito ya no está sin terminar")
    so = so[0]
    c = so["company_id"][0]
    p = odoo.search_read("res.partner", [("id", "=", so["partner_id"][0])], ["name", "email"], [c] + [x for x in cids if x != c])
    if not p or not p[0].get("email") or "public" in (p[0]["name"] or "").lower():
        raise HTTPException(400, "Es un visitante sin identificar o no tiene email: no se le puede escribir")
    p = p[0]
    ls = odoo.search_read("sale.order.line", [("order_id", "=", oid), ("display_type", "=", False)], ["name", "product_uom_qty", "price_total"], [c], limit=60)
    e = lambda t: str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    filas = "".join(f"<tr><td style='padding:4px 8px;border-bottom:1px solid #eee'>{e(l['name'].splitlines()[0])}</td>"
                    f"<td style='padding:4px 8px;border-bottom:1px solid #eee;text-align:right'>{l['product_uom_qty']:g}</td></tr>"
                    for l in ls if (l.get("product_uom_qty") or 0) > 0)
    tabla = (f"<p>Esto es lo que tiene en el carrito:</p><table style='border-collapse:collapse;font-size:14px;margin:8px 0 14px'>"
             f"<tr><th style='text-align:left;padding:4px 8px;background:#f4f1fa;color:#3A1F73'>Artículo</th><th style='padding:4px 8px;background:#f4f1fa;color:#3A1F73'>Cant.</th></tr>{filas}</table>") if filas else \
        "<p>Vemos que empezó a preparar un pedido, pero el carrito se quedó vacío.</p>"
    nom = e((p["name"] or "").split(",")[-1].strip())
    html = f"""<div style="font-family:Arial,Helvetica,sans-serif;color:#1f1b2e;max-width:600px;margin:auto;font-size:15px;line-height:1.5">
<div style="background:#3A1F73;color:#fff;padding:16px 20px;border-radius:8px 8px 0 0"><b style="font-size:20px">Folder Castellón</b>
<span style="display:inline-block;width:12px;height:12px;background:#F39A2B;border-radius:3px;margin-left:6px"></span></div>
<div style="border:1px solid #e4e1da;border-top:0;padding:18px 20px;border-radius:0 0 8px 8px">
<p>Hola {nom}:</p>
<p>Hemos visto que tiene un <b>pedido sin terminar</b> en nuestra web <a href="https://www.foldercastellon.com" style="color:#3A1F73">foldercastellon.com</a>.
Si ha tenido alguna duda o algo no le ha funcionado, estaremos encantados de ayudarle a completarlo.</p>
{tabla}
<p>Puede terminarlo entrando en la web con su usuario (lo tendrá guardado en el carrito) o, si lo prefiere, <b>respóndanos a este correo</b> o escríbanos por
<b style="color:#25D366">WhatsApp al 673 10 96 93</b> y se lo preparamos nosotros.</p>
<p style="background:#fff3df;border-left:4px solid #F39A2B;padding:8px 12px">Recuerde que hasta el 31 de diciembre tiene un <b>3 % adicional</b> en los pedidos que haga en la web.</p>
<p>Un saludo,<br><b>Folder Castellón</b><br><span style="color:#6b6778;font-size:13px">info@foldercastellon.es · WhatsApp 673 10 96 93 · www.foldercastellon.com</span></p>
</div></div>"""
    r = odoo.call("mail.mail", "create", [c], vals_list=[{
        "subject": "¿Le ayudamos a terminar su pedido en foldercastellon.com?", "email_to": p["email"],
        "email_from": "Folder Castellón <info@foldercastellon.es>", "reply_to": "info@foldercastellon.es",
        "body_html": html, "recipient_ids": [[6, 0, [so["partner_id"][0]]]], "model": "sale.order", "res_id": oid, "auto_delete": False}])
    mid = r[0] if isinstance(r, list) else r
    try:
        odoo.call("mail.mail", "send", [c], ids=[mid])
    except Exception:
        pass
    try:   # nota interna en el pedido: así sale «avisado» en el panel y queda el historial
        odoo.call("sale.order", "message_post", [c], ids=[oid], body=f"Email «carrito sin terminar» enviado a {p['email']} desde el panel ({u}).",
                  subject="Carrito sin terminar: ofrecida ayuda", message_type="comment", subtype_xmlid="mail.mt_note")
    except Exception:
        pass
    return {"ok": True, "pedido": so["name"], "email": p["email"]}


OCULTAS_FILE = DATA / "ventas_ocultas.json"


def _ventas_ocultas_t():
    """{id: cuándo se ocultó (UTC 'YYYY-MM-DD HH:MM:SS', '' si es de antes)}."""
    try:
        d = json.loads(OCULTAS_FILE.read_text()) if OCULTAS_FILE.exists() else {}
    except Exception:
        d = {}
    return {int(k): "" for k in d} if isinstance(d, list) else {int(k): v for k, v in d.items()}


def _ventas_ocultas():
    return set(_ventas_ocultas_t())


def _ocultar_venta(oid):
    d = _ventas_ocultas_t()
    d[int(oid)] = dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    OCULTAS_FILE.write_text(json.dumps({str(k): v for k, v in d.items()}))


def _mostrar_venta(oid):
    d = _ventas_ocultas_t()
    if d.pop(int(oid), None) is not None:
        OCULTAS_FILE.write_text(json.dumps({str(k): v for k, v in d.items()}))


@app.get("/api/admin/campos")
def admin_campos(request: Request, model: str, q: str = ""):
    """Solo admin: campos de un modelo de Odoo (para localizar campos a medida, selecciones, etc.)."""
    _solo_admin(request)

    def run():
        f = odoo.call(model, "fields_get", [1], attributes=["string", "type", "selection", "relation", "required"])
        out = {}
        for k, v in f.items():
            if q and q.lower() not in (k + " " + (v.get("string") or "")).lower() and not k.startswith("x_"):
                continue
            out[k] = {"t": v.get("type"), "s": v.get("string"), "rel": v.get("relation"), "sel": v.get("selection"), "req": v.get("required")}
        return out
    return guard(run)


@app.get("/api/admin/leer")
def admin_leer(request: Request, model: str, dominio: str = "[]", campos: str = "", empresas: str = "1,2,3,4,5", limite: int = 50):
    """Solo admin: lectura rápida de Odoo para revisar configuración."""
    _solo_admin(request)
    return guard(lambda: odoo.search_read(model, json.loads(dominio), [c for c in campos.split(",") if c], [int(x) for x in empresas.split(",")], limit=limite))


def _enviar_factura(E, fids):
    """Envía las facturas por email con la plantilla de Odoo (PDF adjunto) y las marca como enviadas. Devuelve '' o el error."""
    tpl = odoo.search_read("mail.template", [("model", "=", "account.move"), "|", ("name", "ilike", "factura"), ("name", "ilike", "invoice")],
                           ["name"], [E], order="id", limit=5)
    if not tpl:
        return "no encuentro la plantilla de email de facturas"
    # la plantilla estándar de Odoo (account.email_template_edi_invoice: «Factura: enviando»), nunca la de autofacturación ni rectificativas
    std = odoo.search_read("ir.model.data", [("module", "=", "account"), ("name", "=", "email_template_edi_invoice")], ["res_id"], [E], limit=1)
    tid = std[0]["res_id"] if std else next((x["id"] for x in tpl if re.search(r"^factura: (enviando|env[ií]o)", x["name"].lower())), tpl[0]["id"])
    try:
        for f in fids:
            odoo.call("mail.template", "send_mail", [E], ids=[tid], res_id=f, force_send=True, email_values={"email_from": "Folder Castellón <info@foldercastellon.es>", "reply_to": "info@foldercastellon.es"})
            odoo.call("account.move", "write", [E], ids=[f], vals={"is_move_sent": True})
    except Exception as e:
        return str(e)[:200]
    return ""


@app.post("/api/admin/reenviar_facturas")
async def admin_reenviar_facturas(request: Request):
    """Solo admin. {desde, solo_ver}: facturas cuyo email a cliente falló (correo en «excepción»). Las vuelve a enviar desde info@
    con la plantilla estándar y da por cancelados los correos fallidos (para que no se envíen dos veces)."""
    _solo_admin(request)
    b = await request.json()
    T = [1, 2, 3, 4, 5]

    def run():
        mm = odoo.search_read("mail.mail", [("state", "=", "exception"), ("model", "=", "account.move"), ("create_date", ">=", b.get("desde") or "2026-10-01")],
                              ["res_id", "failure_reason"], T, limit=500)
        quitar = {int(x) for x in b.get("excluir") or []}
        ids = sorted({m["res_id"] for m in mm} - quitar)
        mv = odoo.search_read("account.move", [("id", "in", ids), ("state", "=", "posted")], ["name", "partner_id", "amount_total", "company_id"], T)
        em = {p["id"]: p.get("email") or "" for p in odoo.search_read("res.partner", [("id", "in", [m["partner_id"][0] for m in mv if m.get("partner_id")])], ["email"], T)}
        out = []
        for m in mv:
            r = {"factura": m["name"], "cliente": m["partner_id"][1] if m.get("partner_id") else "", "total": m["amount_total"],
                 "email": em.get((m.get("partner_id") or [0])[0], "")}
            if not b.get("solo_ver"):
                if not r["email"]:
                    r["estado"] = "sin email en la ficha"
                else:
                    err = _enviar_factura(m["company_id"][0], [m["id"]])
                    r["estado"] = "error: " + err if err else "enviada"
                    if not err:
                        viejos = [x["id"] for x in mm if x["res_id"] == m["id"]]
                        try:
                            odoo.call("mail.mail", "write", T, ids=viejos, vals={"state": "cancel"})
                        except Exception:
                            pass
            out.append(r)
        return out
    return guard(run)


@app.post("/api/admin/po_ajustar")
async def admin_po_ajustar(request: Request):
    """Solo admin. Ajusta un pedido de compra en borrador para que cuadre con el carrito del proveedor:
    {po_id, cambios:[{line_id, qty?, price?}], quitar:[line_id], anadir:[{product_id, qty, price}], ficha:[{product_id, price, ref?}]}.
    'ficha' pone ese precio de compra al proveedor del pedido en la ficha del artículo (lo crea si no está)."""
    _solo_admin(request)
    b = await request.json()

    def run():
        po = odoo.search_read("purchase.order", [("id", "=", int(b["po_id"]))], ["name", "state", "partner_id", "company_id"], [1, 2, 3, 4, 5])
        if not po:
            raise HTTPException(404, "No encuentro el pedido")
        po = po[0]
        if po["state"] not in ("draft", "sent", "purchase"):
            raise HTTPException(400, f"{po['name']} no se puede ajustar (estado {po['state']})")
        if po["state"] == "purchase" and b.get("quitar"):
            raise HTTPException(400, "En un pedido confirmado no se quitan líneas: pon la cantidad a 0 o déjalo pendiente al recibir")
        c, part = po["company_id"][0], po["partner_id"][0]
        for x in b.get("cambios") or []:
            v = {}
            if x.get("qty") is not None:
                v["product_qty"] = float(x["qty"])
            if x.get("price") is not None:
                v["price_unit"] = float(x["price"])
            if x.get("discount") is not None:
                v["discount"] = float(x["discount"])
            if v:
                odoo.call("purchase.order.line", "write", [c], ids=[int(x["line_id"])], vals=v)
        if b.get("quitar"):
            odoo.call("purchase.order.line", "unlink", [c], ids=[int(i) for i in b["quitar"]])
        for x in b.get("anadir") or []:
            odoo.call("purchase.order.line", "create", [c], vals_list=[{"order_id": po["id"], "product_id": int(x["product_id"]),
                                                                        "product_qty": float(x["qty"]), "price_unit": float(x["price"])}])
        for x in b.get("ficha") or []:
            tm = odoo.search_read("product.product", [("id", "=", int(x["product_id"]))], ["product_tmpl_id"], [c])[0]["product_tmpl_id"][0]
            ya = odoo.search_read("product.supplierinfo", [("product_tmpl_id", "=", tm), ("partner_id", "=", part)], ["id"], [1, 2, 3, 4, 5])
            v = {"price": float(x["price"])}
            if x.get("ref"):
                v["product_code"] = x["ref"]
            if ya:
                odoo.call("product.supplierinfo", "write", [c], ids=[y["id"] for y in ya], vals=v)
            else:
                odoo.call("product.supplierinfo", "create", [c], vals_list=[dict(v, partner_id=part, product_tmpl_id=tm, min_qty=0, company_id=c)])
        ls = odoo.search_read("purchase.order.line", [("order_id", "=", po["id"]), ("display_type", "=", False)],
                              ["product_id", "product_qty", "price_unit", "price_subtotal"], [c])
        return {"pedido": po["name"], "lineas": [[l["product_id"][1], l["product_qty"], l["price_unit"], l["price_subtotal"]] for l in ls]}
    return guard(run)


@app.post("/api/admin/limpiar_proveedores")
async def admin_limpiar_proveedores(request: Request):
    """Solo admin. {solo_ver}: 1) borra las líneas de proveedor repetidas en las fichas de artículos (mismo artículo, proveedor, empresa,
    cantidad mínima y variante), dejando la primera; 2) pone FOLDER PAPELERIAS como proveedor preferido (el primero) donde esté."""
    _solo_admin(request)
    b = await request.json()
    T = [1, 2, 3, 4, 5]
    FOLDER = 7007

    def run():
        si = odoo.search_read("product.supplierinfo", [], ["partner_id", "product_tmpl_id", "company_id", "min_qty", "product_id", "sequence"], T, limit=200000)
        grupos = {}
        for x in si:
            k = (x["product_tmpl_id"][0], x["partner_id"][0], (x.get("company_id") or [0])[0], x.get("min_qty") or 0, (x.get("product_id") or [0])[0])
            grupos.setdefault(k, []).append(x)
        borrar = []
        for v in grupos.values():
            if len(v) > 1:
                v.sort(key=lambda x: (x.get("sequence") or 0, x["id"]))
                borrar += [x["id"] for x in v[1:]]
        folder = [x["id"] for x in si if x["partner_id"][0] == FOLDER and x["id"] not in set(borrar) and (x.get("sequence") or 0) != 0]
        out = {"repetidas": len(borrar), "folder_a_preferido": len(folder)}
        if b.get("solo_ver"):
            return out
        for i in range(0, len(borrar), 500):
            odoo.call("product.supplierinfo", "unlink", T, ids=borrar[i:i + 500])
        for i in range(0, len(folder), 2000):
            odoo.call("product.supplierinfo", "write", T, ids=folder[i:i + 2000], vals={"sequence": 0})
        out["hecho"] = True
        return out
    return guard(run)


@app.post("/api/admin/reintentar_correos")
async def admin_reintentar_correos(request: Request):
    """Solo admin. {model, desde, solo_ver}: vuelve a mandar, tal cual se generaron (mismo asunto, texto y adjuntos), los correos de ese
    modelo que fallaron, pero saliendo desde info@ (respuestas a info@). Si hay varios fallidos del mismo documento y asunto, va el último."""
    _solo_admin(request)
    b = await request.json()
    T = [1, 2, 3, 4, 5]

    def run():
        mm = odoo.search_read("mail.mail", [("state", "=", "exception"), ("model", "=", b.get("model") or "sale.order"),
                                            ("create_date", ">=", b.get("desde") or "2026-10-01")] + ([("subject", "ilike", b["asunto"])] if b.get("asunto") else []),
                              ["res_id", "subject", "create_date", "email_to", "recipient_ids"], T, limit=1000, order="create_date desc")
        vistos, enviar, dup = set(), [], []
        for m in mm:
            k = (m["res_id"], m.get("subject"))
            (dup if k in vistos else enviar).append(m["id"])
            vistos.add(k)
        out = {"a_enviar": len(enviar), "duplicados": len(dup), "asuntos": [m["subject"] for m in mm if m["id"] in enviar][:80]}
        if b.get("solo_ver"):
            return out
        if b.get("descartar"):
            odoo.call("mail.mail", "write", T, ids=enviar + dup, vals={"state": "cancel"})
            out["descartados"] = len(enviar) + len(dup)
            return out
        if dup:
            odoo.call("mail.mail", "write", T, ids=dup, vals={"state": "cancel"})
        odoo.call("mail.mail", "write", T, ids=enviar, vals={"email_from": "Folder Castellón <info@foldercastellon.es>",
                                                             "reply_to": "info@foldercastellon.es", "state": "outgoing", "failure_reason": False})
        for i in range(0, len(enviar), 10):
            try:
                odoo.call("mail.mail", "send", T, ids=enviar[i:i + 10])
            except Exception:
                pass
        st = odoo.search_read("mail.mail", [("id", "in", enviar)], ["state", "failure_reason", "subject"], T, limit=1000)
        out["resultado"] = {}
        for x in st:
            out["resultado"][x["state"]] = out["resultado"].get(x["state"], 0) + 1
        out["fallos"] = [f"{x['subject']}: {(x.get('failure_reason') or '')[:120]}" for x in st if x["state"] == "exception"][:30]
        return out
    return guard(run)


def _facturar_otra_empresa(so, oid, emp, cids, jid, fecha, ref, b):
    """Factura lo servido de un pedido por OTRA empresa del grupo (p. ej. pedido de Distriplus facturado por Logipaper),
    con el asistente «Facturación Albaranes» de Nextdoo, que enlaza la factura al pedido."""
    T = [1, 2, 3, 4, 5]
    if emp not in cids or emp not in (1, 4, 5):
        raise HTTPException(403, "Esa empresa no está permitida")
    pk = [p["id"] for p in odoo.search_read("stock.picking", [("sale_id", "=", oid), ("picking_type_code", "=", "outgoing"), ("state", "=", "done")],
                                            ["invoice_state"], T, limit=200) if p.get("invoice_state") in (False, "pending")]
    if not pk:
        raise HTTPException(400, "No hay albaranes servidos pendientes de facturar en este pedido")
    if jid and not odoo.search_read("account.journal", [("id", "=", jid), ("type", "=", "sale"), ("company_id", "=", emp)], ["id"], [emp]):
        raise HTTPException(400, "Esa serie no es de la empresa elegida")
    if not jid:
        jid = odoo.search_read("account.journal", [("type", "=", "sale"), ("company_id", "=", emp)], ["id"], [emp], order="sequence, id", limit=1)[0]["id"]
    ctx_w = {"active_model": "stock.picking", "active_ids": pk, "allowed_company_ids": [emp] + [x for x in T if x != emp]}
    wid = odoo.call("stock.picking.invoice.wizard", "create", T, vals_list=[{"picking_ids": [[6, 0, pk]], "company_id": emp, "journal_id": jid}], context=ctx_w)
    wid = wid[0] if isinstance(wid, list) else wid
    res = odoo.call("stock.picking.invoice.wizard", "action_create_draft", T, ids=[wid], context=ctx_w) or {}
    fids = [res["res_id"]] if res.get("res_id") else next((d[2] for d in res.get("domain") or [] if isinstance(d, (list, tuple)) and d[0] == "id"), [])
    if not fids:
        raise HTTPException(400, "Odoo no ha generado la factura")
    vals = {"invoice_date": fecha, "date": fecha}
    if ref:
        vals["ref"] = ref
    odoo.call("account.move", "write", T, ids=fids, vals=vals)
    # la cuenta del banco tiene que ser la de la empresa que factura
    try:
        cp = odoo.search_read("res.company", [("id", "=", emp)], ["partner_id"], T)[0]["partner_id"][0]
        bk = {4: 1}.get(emp) or next((x["id"] for x in odoo.search_read("res.partner.bank", [("partner_id", "=", cp)], ["id"], T, order="id", limit=1)), None)
        if bk:
            odoo.call("account.move", "write", T, ids=fids, vals={"partner_bank_id": bk})
    except Exception:
        pass
    if ref:
        try:
            odoo.call("sale.order", "write", [so["company_id"][0]], ids=[oid], vals={"client_order_ref": ref})
        except Exception:
            pass
    nom_emp = short_company(odoo.search_read("res.company", [("id", "=", emp)], ["name"], T)[0]["name"])
    if b.get("borrador"):
        return {"ok": True, "mensaje": f"Factura de {so['name']} por {nom_emp} creada en borrador (sale en «Facturas borrador»)"}
    odoo.call("account.move", "action_post", T, ids=fids)
    fs = odoo.search_read("account.move", [("id", "in", fids)], ["name"], T)
    aviso = _enviar_factura(emp, fids) if b.get("enviar") else ""
    return {"ok": True, "mensaje": f"{so['name']} facturado por {nom_emp}: {', '.join(f['name'] for f in fs)}" + (" · enviada por email" if b.get("enviar") and not aviso else "")
            + (f" · ⚠️ no se pudo enviar: {aviso}" if aviso else ""), "facturas": [{"id": f["id"], "nombre": f["name"]} for f in fs], "cid": emp}


@app.post("/api/ventas/{oid}/accion")
async def api_venta_accion(request: Request, oid: int, company: str = "all"):
    """{accion}: 'cancelar' (presupuesto o pedido sin servir: se cancela en Odoo, se puede recuperar),
    'cerrar_resto' (pedido servido en parte: se cancela lo que falta por servir y pasa a pendiente de facturar),
    'ocultar' (solo deja de salir en el panel, no toca Odoo)."""
    u = current_user(request)
    try:
        b = await request.json()
    except Exception:
        b = {}
    acc = b.get("accion")
    if acc not in ("cancelar", "cerrar_resto", "ocultar", "servir", "facturar", "recuperar"):
        raise HTTPException(400, "Acción no válida")

    def run():
        cids, cd = scope(u, company)
        so = odoo.search_read("sale.order", cd + [("id", "=", oid)], ["name", "state", "company_id", "delivery_status"], cids)
        if not so:
            raise HTTPException(404, "No encontrado")
        so = so[0]
        c = so["company_id"][0]
        if acc == "ocultar":
            _ocultar_venta(oid)
            return {"ok": True, "mensaje": f"{so['name']} ya no sale en el panel (en Odoo sigue igual)"}
        if acc == "recuperar":   # sacar de archivados: vuelve a presupuesto
            _mostrar_venta(oid)
            if so["state"] == "cancel":
                odoo.call("sale.order", "action_draft", [c], ids=[oid])
            return {"ok": True, "mensaje": f"{so['name']} vuelve a estar en presupuestos"}
        if acc == "cancelar":
            if so["state"] == "sale" and so.get("delivery_status") in ("partial", "full"):
                raise HTTPException(400, "Este pedido ya tiene material servido: usa «Dar por terminado» para cancelar solo lo que falta")
            odoo.call("sale.order", "action_cancel", [c], ids=[oid], context={"disable_cancel_warning": True})
            return {"ok": True, "mensaje": f"{so['name']} archivado (cancelado en Odoo). Lo tienes en «Caducados y archivados» por si hay que recuperarlo"}
        if acc == "facturar":
            # factura lo servido con la serie (diario) y fecha elegidas, la valida y, si se pide, la envía por email al cliente
            if sin_facturas(u):
                raise HTTPException(403, "Este usuario no hace facturas")
            jid = int(b.get("diario") or 0)
            emp = int(b.get("empresa") or c)
            fecha = (b.get("fecha") or dt.date.today().isoformat())[:10]
            ref = (b.get("ref") or "").strip()
            if emp != c:
                return _facturar_otra_empresa(so, oid, emp, cids, jid, fecha, ref, b)
            if jid and not odoo.search_read("account.journal", [("id", "=", jid), ("type", "=", "sale"), ("company_id", "=", c)], ["id"], [c]):
                raise HTTPException(400, "Esa serie no es de la empresa del pedido")
            antes = {f["id"] for f in odoo.search_read("account.move", [("invoice_origin", "ilike", so["name"]), ("move_type", "=", "out_invoice")], ["id"], [c])}
            ctx_so = {"active_model": "sale.order", "active_ids": [oid], "active_id": oid}
            w = odoo.call("sale.advance.payment.inv", "create", [c], vals_list=[{"advance_payment_method": "delivered", "sale_order_ids": [[6, 0, [oid]]]}], context=ctx_so)
            w = w[0] if isinstance(w, list) else w
            odoo.call("sale.advance.payment.inv", "create_invoices", [c], ids=[w], context=ctx_so)
            nuevas = [f for f in odoo.search_read("account.move", [("invoice_origin", "ilike", so["name"]), ("move_type", "=", "out_invoice"), ("state", "=", "draft")],
                                                  ["id"], [c]) if f["id"] not in antes]
            if not nuevas:
                raise HTTPException(400, "Odoo no ha generado la factura (¿no hay nada servido pendiente de facturar?)")
            fids = [f["id"] for f in nuevas]
            vals = {"invoice_date": fecha}
            if jid:
                vals["journal_id"] = jid
            if ref:
                vals["ref"] = ref
            odoo.call("account.move", "write", [c], ids=fids, vals=vals)
            if ref:
                odoo.call("sale.order", "write", [c], ids=[oid], vals={"client_order_ref": ref})
            if b.get("borrador"):
                return {"ok": True, "mensaje": f"Factura de {so['name']} creada en borrador (sale en «Facturas borrador»)"}
            odoo.call("account.move", "action_post", [c], ids=fids)
            fs = odoo.search_read("account.move", [("id", "in", fids)], ["name", "partner_id"], [c])
            nombres = ", ".join(f["name"] for f in fs)
            aviso = ""
            if b.get("enviar"):
                aviso = _enviar_factura(c, fids)
            return {"ok": True, "mensaje": f"{so['name']} facturado: {nombres}" + (" · enviada por email" if b.get("enviar") and not aviso else "")
                    + (f" · ⚠️ no se pudo enviar: {aviso}" if aviso else ""), "facturas": [{"id": f["id"], "nombre": f["name"]} for f in fs], "cid": c}
        if acc == "servir":
            # se da por servido TODO lo pendiente del pedido: se valida el albarán con las cantidades pedidas (sin pedido pendiente)
            pk = odoo.search_read("stock.picking", [("sale_id", "=", oid), ("picking_type_code", "=", "outgoing"), ("state", "not in", ["done", "cancel"])],
                                  ["name"], [c])
            if not pk:
                raise HTTPException(400, f"{so['name']} no tiene albaranes pendientes de servir")
            ids = [p["id"] for p in pk]
            try:
                odoo.call("stock.picking", "action_assign", [c], ids=ids)
            except Exception:
                pass
            for m in odoo.search_read("stock.move", [("picking_id", "in", ids), ("state", "not in", ["done", "cancel"])], ["product_uom_qty"], [c], limit=2000):
                odoo.call("stock.move", "write", [c], ids=[m["id"]], vals={"quantity": m["product_uom_qty"], "picked": True})
            ctx = {"skip_backorder": True, "picking_ids_not_to_backorder": ids, "skip_sms": True, "skip_expired": True}
            fecha_alb = _fecha_albaran_ok(b.get("fecha"))
            res = odoo.call("stock.picking", "button_validate", [c], ids=ids, context=ctx)
            hechos = odoo.search_read("stock.picking", [("id", "in", ids)], ["name", "state"], [c])
            ok = [p for p in hechos if p["state"] == "done"]
            if len(ok) < len(hechos):
                falta = ", ".join(p["name"] for p in hechos if p["state"] != "done")
                raise HTTPException(400, f"Odoo no ha dejado validar {falta}" + (" (pide confirmar algo: ábrelo en Odoo)" if isinstance(res, dict) else ""))
            if fecha_alb:
                _fechar_albaranes(c, [p["id"] for p in ok], fecha_alb, u)
            return {"ok": True, "mensaje": f"{so['name']} servido: albarán {', '.join(p['name'] for p in ok)} validado" + (f" con fecha {fecha_alb[8:]}/{fecha_alb[5:7]}" if fecha_alb else "") + ". Pasa a Albaranes (pendiente de facturar).",
                    "albaranes": [{"id": p["id"], "nombre": p["name"]} for p in ok], "cid": c}
        # cerrar_resto
        pk = odoo.search_read("stock.picking", [("sale_id", "=", oid), ("state", "not in", ["done", "cancel"])], ["name"], [c])
        if not pk:   # no queda nada por servir en Odoo: no se quita del panel (sigue en Albaranes para facturar)
            return {"ok": True, "mensaje": f"{so['name']}: no queda nada pendiente de servir en Odoo; sigue en Albaranes para facturar"}
        odoo.call("stock.picking", "action_cancel", [c], ids=[p["id"] for p in pk])
        return {"ok": True, "mensaje": f"{so['name']}: cancelado lo pendiente ({', '.join(p['name'] for p in pk)}); lo servido queda para facturar"}

    return guard(run)


def _fecha_albaran_ok(f):
    """'' si es hoy o no viene; si no, la fecha (YYYY-MM-DD) comprobada: no futura y como mucho 45 días atrás."""
    f = (f or "").strip()
    if not f or f == dt.date.today().isoformat():
        return ""
    try:
        d = dt.date.fromisoformat(f)
    except ValueError:
        raise HTTPException(400, "Fecha del albarán no válida")
    if d > dt.date.today():
        raise HTTPException(400, "El albarán no puede llevar fecha futura")
    if (dt.date.today() - d).days > 45:
        raise HTTPException(400, "Como mucho se puede poner una fecha de hace 45 días")
    return f


def _fechar_albaranes(c, ids, fecha, u):
    """Pone la fecha a albaranes ya servidos (albarán, sus movimientos y líneas de stock).
    A las 11:00 UTC para que en hora española caiga ese mismo día."""
    hora = f"{fecha} 11:00:00"
    odoo.call("stock.picking", "write", [c], ids=ids, vals={"date_done": hora, "scheduled_date": hora})
    mv = [m["id"] for m in odoo.search_read("stock.move", [("picking_id", "in", ids)], ["id"], [c], limit=5000)]
    if mv:
        odoo.call("stock.move", "write", [c], ids=mv, vals={"date": hora})
        ml = [m["id"] for m in odoo.search_read("stock.move.line", [("move_id", "in", mv)], ["id"], [c], limit=10000)]
        if ml:
            odoo.call("stock.move.line", "write", [c], ids=ml, vals={"date": hora})
    for i in ids:
        try:
            odoo.call("stock.picking", "message_post", [c], ids=[i], body=f"Fecha del albarán puesta al {fecha[8:]}/{fecha[5:7]}/{fecha[:4]} desde el panel por {u}.",
                      message_type="comment", subtype_xmlid="mail.mt_note")
        except Exception:
            pass


@app.post("/api/albaranes/{pid}/fecha")
async def api_albaran_fecha(request: Request, pid: int, company: str = "all"):
    """Cambia la fecha de un albarán ya servido cuyo pedido aún no está facturado. {fecha: YYYY-MM-DD}"""
    u = current_user(request)
    b = await request.json()

    def run():
        cids, _ = scope(u, company)
        p = odoo.search_read("stock.picking", [("id", "=", pid)], ["name", "state", "company_id", "sale_id"], cids)
        if not p:
            raise HTTPException(404, "No encuentro el albarán")
        p = p[0]
        if p["state"] != "done":
            raise HTTPException(400, "Solo se cambia la fecha de albaranes ya servidos (al servir puedes elegir la fecha)")
        c = p["company_id"][0]
        if p.get("sale_id"):
            so = odoo.search_read("sale.order", [("id", "=", p["sale_id"][0])], ["invoice_ids"], [c])
            ids_f = (so[0].get("invoice_ids") or []) if so else []
            fact = odoo.search_read("account.move", [("id", "in", ids_f), ("state", "=", "posted")], ["name"], [c]) if ids_f else []
            if fact:
                raise HTTPException(400, f"Ese pedido ya tiene factura ({', '.join(f['name'] for f in fact)}): no se cambia la fecha del albarán")
        f = (b.get("fecha") or "").strip()
        if f != dt.date.today().isoformat():
            f = _fecha_albaran_ok(f)
        _fechar_albaranes(c, [pid], f, u)
        return {"ok": True, "mensaje": f"Albarán {p['name']} con fecha {f[8:]}/{f[5:7]}/{f[:4]}"}

    return guard(run)


@app.post("/api/ventas/{oid}/confirmar")
async def api_confirmar(request: Request, oid: int, company: str = "all"):
    """Pasa un presupuesto a pedido y, si se pide, avisa al cliente por email de que se le está preparando el material."""
    u = current_user(request)
    try:
        b = await request.json()
    except Exception:
        b = {}

    def run():
        cids, cd = scope(u, company)
        so = odoo.search_read("sale.order", cd + [("id", "=", oid)], ["name", "state", "company_id", "partner_id"], cids)
        if not so:
            raise HTTPException(404, "No encontrado")
        so = so[0]
        if so["state"] not in ("draft", "sent"):
            raise HTTPException(400, f"{so['name']} ya no es un presupuesto")
        c = so["company_id"][0]
        archivo = _descartar_lineas(so, c, [int(x) for x in b.get("descartar") or []])
        odoo.call("sale.order", "action_confirm", [c], ids=[oid])
        aviso = ""
        para = [e.strip().lower() for e in (b.get("para") or []) if isinstance(e, str) and re.fullmatch(r"[^@\s,;]+@[^@\s,;]+\.[A-Za-z]{2,}", e.strip())]
        if b.get("avisar") and para:
            try:
                _enviar_plantilla_so(c, oid, AVISO_PREPARACION, list(dict.fromkeys(para)), (b.get("nota") or "").strip())
            except Exception as e:
                aviso = f"no se pudo enviar el aviso: {str(e)[:150]}"
        elif b.get("avisar"):
            em = odoo.search_read("res.partner", [("id", "=", so["partner_id"][0])], ["email"], [c] + [x for x in cids if x != c])
            if not em or not em[0].get("email"):
                aviso = "el cliente no tiene email: no se ha enviado el aviso"
            else:
                tpl = odoo.search_read("mail.template", [("model", "=", "sale.order"), ("name", "=", AVISO_PREPARACION)], ["id"], [c], limit=1)
                if not tpl:
                    aviso = "no encuentro la plantilla del aviso en Odoo"
                else:
                    try:
                        odoo.call("mail.template", "send_mail", [c], ids=[tpl[0]["id"]], res_id=oid, force_send=True, email_values={"email_from": "Folder Castellón <info@foldercastellon.es>", "reply_to": "info@foldercastellon.es"})
                    except Exception as e:
                        aviso = f"no se pudo enviar el aviso: {str(e)[:150]}"
        return {"ok": True, "pedido": so["name"], "avisado": bool(b.get("avisar")) and not aviso, "aviso": aviso, "archivo": archivo}

    return guard(run)


def _descartar_lineas(so, c, descartar):
    """Líneas del presupuesto que el cliente no aprueba: se copian a un presupuesto nuevo que se archiva (cancelado),
    para tener el histórico del precio que se le dio, y se quitan del presupuesto antes de pasarlo a pedido.
    Devuelve el nombre del presupuesto archivado ('' si no hay nada que descartar)."""
    if not descartar:
        return ""
    oid = so["id"]
    ls = odoo.search_read("sale.order.line", [("order_id", "=", oid)], ["id", "display_type"], [c], order="sequence, id")
    ids = [l["id"] for l in ls]
    if any(x not in ids for x in descartar):
        raise HTTPException(400, "Alguna línea marcada no es de este presupuesto: recarga y vuelve a probar")
    if not [l for l in ls if not l.get("display_type") and l["id"] not in descartar]:
        raise HTTPException(400, "Has marcado todas las líneas: si no aprueba nada, archiva el presupuesto")
    nuevo = odoo.call("sale.order", "copy", [c], ids=[oid], default={"origin": f"Descartado de {so['name']}"})
    nuevo = nuevo[0] if isinstance(nuevo, list) else nuevo
    nl = odoo.search_read("sale.order.line", [("order_id", "=", nuevo)], ["id"], [c], order="sequence, id")
    if len(nl) != len(ls):   # por seguridad: si la copia no cuadra línea a línea, no se toca nada
        odoo.call("sale.order", "unlink", [c], ids=[nuevo])
        raise HTTPException(500, "No he podido separar las líneas descartadas: no se ha cambiado nada")
    sobran = [nl[i]["id"] for i, l in enumerate(ls) if l["id"] not in descartar]
    if sobran:
        odoo.call("sale.order.line", "unlink", [c], ids=sobran)
    odoo.call("sale.order", "action_cancel", [c], ids=[nuevo], context={"disable_cancel_warning": True})
    nom = odoo.search_read("sale.order", [("id", "=", nuevo)], ["name"], [c])[0]["name"]
    odoo.call("sale.order.line", "unlink", [c], ids=descartar)
    try:
        odoo.call("sale.order", "message_post", [c], ids=[oid], body=f"Líneas no aprobadas por el cliente: se quitan y quedan archivadas en {nom}.", message_type="comment", subtype_xmlid="mail.mt_note")
        odoo.call("sale.order", "message_post", [c], ids=[nuevo], body=f"Líneas que el cliente no aprobó del presupuesto {so['name']} (histórico de precios).", message_type="comment", subtype_xmlid="mail.mt_note")
    except Exception:
        pass
    return nom


# ---------- Aviso al administrador: encargos «recuperados» en el TPV con el albarán ya validado ----------
AVISOS_FILE = DATA / "avisos_resueltos.json"


def _avisos_resueltos():
    try:
        return set(json.loads(AVISOS_FILE.read_text())) if AVISOS_FILE.exists() else set()
    except Exception:
        return set()


def _avisos_guardar(ids):
    AVISOS_FILE.write_text(json.dumps(sorted(ids)))


def _solo_admin(request):
    if not es_admin(usuario_real(request)):
        raise HTTPException(403, "Solo para el administrador")


def _dobles(dias=30, pos_id=None):
    T = [1, 2, 3, 4, 5]
    desde = (dt.date.today() - dt.timedelta(days=dias)).isoformat()
    dom = [("sale_order_origin_id", "!=", False)] + ([("order_id", "=", pos_id)] if pos_id else [("order_id.date_order", ">=", desde)])
    pl = odoo.search_read("pos.order.line", dom, ["order_id", "sale_order_origin_id"], T, limit=5000)
    pares = {}
    for l in pl:
        pares.setdefault(l["order_id"][0], set()).add(l["sale_order_origin_id"][0])
    if not pares:
        return []
    so_ids = list({i for v in pares.values() for i in v})
    pk = odoo.search_read("stock.picking", [("sale_id", "in", so_ids), ("picking_type_code", "=", "outgoing"), ("state", "=", "done")],
                          ["name", "sale_id", "location_id", "company_id", "date_done"], T, limit=5000)
    por_so = {}
    for p in pk:
        por_so.setdefault(p["sale_id"][0], []).append(p)
    malos = {po: [so for so in sos if so in por_so] for po, sos in pares.items()}
    malos = {k: v for k, v in malos.items() if v}
    if not malos:
        return []
    pos = {p["id"]: p for p in odoo.search_read("pos.order", [("id", "in", list(malos))], ["name", "date_order", "config_id", "partner_id", "amount_total", "payment_ids"], T)}
    pay_ids = [i for p in pos.values() for i in p.get("payment_ids") or []]
    pays = {x["id"]: x for x in odoo.search_read("pos.payment", [("id", "in", pay_ids)], ["payment_method_id", "amount"], T)} if pay_ids else {}
    sos = {x["id"]: x for x in odoo.search_read("sale.order", [("id", "in", so_ids)], ["name", "partner_id", "warehouse_id", "user_id"], T)}
    out = []
    for po, sids in malos.items():
        p = pos.get(po)
        if not p:
            continue
        out.append({"pos_id": po, "ticket": p["name"], "fecha": (p.get("date_order") or "")[:16], "tpv": (p.get("config_id") or [0, ""])[1],
                    "importe": p.get("amount_total") or 0,
                    "pagos": [{"forma": pays[i]["payment_method_id"][1], "importe": pays[i]["amount"]} for i in p.get("payment_ids") or [] if i in pays],
                    "pedidos": [{"id": s, "nombre": sos.get(s, {}).get("name", ""), "cliente": (sos.get(s, {}).get("partner_id") or [0, ""])[1],
                                 "almacen": (sos.get(s, {}).get("warehouse_id") or [0, ""])[1],
                                 "albaranes": [{"id": x["id"], "nombre": x["name"], "fecha": (x.get("date_done") or "")[:10]} for x in por_so[s]]} for s in sids]})
    out.sort(key=lambda x: x["fecha"], reverse=True)
    return out


@app.get("/api/avisos/tpv_dobles")
def avisos_tpv(request: Request, dias: int = 30):
    _solo_admin(request)
    res = _avisos_resueltos()
    return guard(lambda: [a for a in _dobles(dias) if str(a["pos_id"]) not in res])


@app.post("/api/avisos/tpv_dobles/resolver")
async def avisos_tpv_resolver(request: Request):
    """{pos_id, corregir}: corregir=True devuelve al stock lo que se descontó de más (lo de los albaranes validados); luego deja de avisar."""
    _solo_admin(request)
    b = await request.json()
    pos_id = int(b.get("pos_id") or 0)

    def run():
        msg = "marcado como revisado"
        if b.get("corregir"):
            a = _dobles(pos_id=pos_id)
            if not a:
                raise HTTPException(404, "Ya no encuentro ese caso")
            pk_ids = [al["id"] for pe in a[0]["pedidos"] for al in pe["albaranes"]]
            pks = odoo.search_read("stock.picking", [("id", "in", pk_ids)], ["location_id", "company_id"], [1, 2, 3, 4, 5])
            uds = 0
            for p in pks:
                c, loc = p["company_id"][0], p["location_id"][0]
                mv = odoo.search_read("stock.move", [("picking_id", "=", p["id"]), ("state", "=", "done")], ["product_id", "quantity"], [c])
                tot = {}
                for m in mv:
                    tot[m["product_id"][0]] = tot.get(m["product_id"][0], 0) + (m.get("quantity") or 0)
                alm = {x["id"] for x in odoo.search_read("product.product", [("id", "in", list(tot)), ("is_storable", "=", True)], ["id"], [c])}
                cur = {}
                for q in odoo.search_read("stock.quant", [("product_id", "in", list(alm)), ("location_id", "=", loc), ("lot_id", "=", False),
                                                           ("package_id", "=", False), ("owner_id", "=", False)], ["product_id", "quantity"], [c]):
                    cur[q["product_id"][0]] = cur.get(q["product_id"][0], 0) + q["quantity"]
                ids = []
                for pid in alm:
                    r = odoo.call("stock.quant", "create", [c], vals_list=[{"product_id": pid, "location_id": loc, "inventory_quantity": cur.get(pid, 0) + tot[pid]}],
                                  context={"inventory_mode": True})
                    ids += r if isinstance(r, list) else [r]
                    uds += tot[pid]
                if ids:
                    odoo.call("stock.quant", "action_apply_inventory", [c], ids=list(set(ids)),
                              context={"inventory_mode": True, "inventory_name": f"Regularización: doble descuento TPV {a[0]['ticket']}"})
            msg = f"devueltas {uds:g} unidades al stock"
        r = _avisos_resueltos()
        r.add(str(pos_id))
        _avisos_guardar(r)
        return {"ok": True, "mensaje": msg}
    return guard(run)


# ---------- Web: favoritos («lista de deseos») con lo que compra cada cliente ----------
EMAIL_GIMENO = "pdf-facturas@nealis.com"   # plataforma de facturas del Grupo Gimeno: esos clientes exigen la ORD
# clientes que suben por e-Factura (Gimeno) aunque no lleven la etiqueta «e-Factura Gimeno» en Odoo
GIMENO_SIN_ETIQUETA = ["Fobesa Medioambiente", "Nealis Hospitality", "Nealis Digital Technologies", "Fomento Castell", "Aguas de Benic"]
WEB_ID = 1   # web Folder Castellón (Distriplus)


@app.get("/api/web/clientes")
def web_clientes(request: Request, q: str = ""):
    _solo_admin(request)
    if len(q.strip()) < 2:
        return []
    return guard(lambda: [{"id": p["id"], "nombre": p["display_name"]} for p in odoo.search_read(
        "res.partner", [("is_company", "=", True), "|", ("name", "ilike", q), ("vat", "ilike", q)], ["display_name"], [1, 2, 3, 4, 5], limit=15)])


@app.get("/api/web/contactos")
def web_contactos(request: Request, q: str = "", empresa: int = 0):
    """Personas (y empresas) por nombre o email, o todos los contactos de una empresa, con su email y si ya tienen acceso web."""
    _solo_admin(request)
    T = [1, 2, 3, 4, 5]
    if empresa:
        dom = [("id", "child_of", empresa)]
    elif len(q.strip()) >= 2:
        dom = ["|", ("name", "ilike", q), ("email", "ilike", q)]
    else:
        return []
    return guard(lambda: [{"id": p["id"], "nombre": p["display_name"], "email": p.get("email") or "", "con_acceso": bool(p.get("user_ids"))}
                          for p in odoo.search_read("res.partner", dom, ["display_name", "email", "user_ids"], T, limit=40)])


@app.post("/api/web/contacto")
async def web_contacto_nuevo(request: Request):
    """{empresa_id, nombre, email}: crea una persona de contacto dentro de la empresa (para darle acceso a la web)."""
    _solo_admin(request)
    b = await request.json()

    def run():
        emp = int(b["empresa_id"])
        em = (b.get("email") or "").strip().lower()
        ya = odoo.search_read("res.partner", [("parent_id", "=", emp), ("email", "=ilike", em)], ["id", "name"], [1, 2, 3, 4, 5], limit=1) if em else []
        if ya:
            return {"id": ya[0]["id"], "nombre": ya[0]["name"], "nuevo": False}
        # contacto suelto con ese email (p. ej. se registró él solo en la web): se mete en la empresa en vez de duplicarlo
        suelto = odoo.search_read("res.partner", [("parent_id", "=", False), ("is_company", "=", False), ("email", "=ilike", em)], ["id", "name"], [1, 2, 3, 4, 5], limit=1) if em else []
        if suelto:
            odoo.call("res.partner", "write", [1], ids=[suelto[0]["id"]], vals={"parent_id": emp, "type": "contact", "name": b["nombre"].strip() or suelto[0]["name"]})
            return {"id": suelto[0]["id"], "nombre": b["nombre"], "nuevo": False, "unido": True}
        r = odoo.call("res.partner", "create", [1], vals_list=[{"parent_id": emp, "type": "contact", "name": b["nombre"].strip(), "email": em}])
        return {"id": r[0] if isinstance(r, list) else r, "nombre": b["nombre"], "nuevo": True}
    return guard(run)


@app.post("/api/web/invitar")
async def web_invitar(request: Request):
    """{partner_id, email?}: envía desde Odoo la carta de invitación a la web (la misma que va por Brevo) a esa persona."""
    _solo_admin(request)
    b = await request.json()

    def run():
        pid = int(b["partner_id"])
        p = odoo.search_read("res.partner", [("id", "=", pid)], ["name", "email"], [1, 2, 3, 4, 5])
        if not p:
            raise HTTPException(404, "No encuentro el contacto")
        em = (b.get("email") or p[0].get("email") or "").strip()
        if not em:
            raise HTTPException(400, "El contacto no tiene email")
        html = (BASE / "plantillas" / "invitacion_web.html").read_text(encoding="utf-8")
        r = odoo.call("mail.mail", "create", [1], vals_list=[{
            "subject": "NUEVA WEB: ya puede pedir online en Folder Castellón", "email_to": em,
            "email_from": "Folder Castellón <info@foldercastellon.es>", "reply_to": "info@foldercastellon.es",
            "body_html": html, "recipient_ids": [[6, 0, [pid]]], "auto_delete": False}])
        mid = r[0] if isinstance(r, list) else r
        try:
            odoo.call("mail.mail", "send", [1], ids=[mid])
        except Exception:
            pass   # si no deja enviarlo ya, sale en la siguiente vuelta de la cola de correo
        st = odoo.search_read("mail.mail", [("id", "=", mid)], ["state", "failure_reason"], [1])
        return {"para": em, "contacto": p[0]["name"], "estado": st[0]["state"] if st else "enviado", "error": (st[0].get("failure_reason") if st else "") or ""}
    return guard(run)


@app.post("/api/web/favoritos")
async def web_favoritos(request: Request):
    """{partner_id, dias=365, solo_ver}: pone en la lista de deseos de la web (de la empresa y de todos sus contactos con acceso)
    lo que ha comprado ese cliente en los últimos días (pedidos de venta y tickets de TPV, todas las empresas)."""
    _solo_admin(request)
    b = await request.json()
    return guard(lambda: _volcar_favoritos(int(b.get("partner_id") or 0), int(b.get("dias") or 365), bool(b.get("solo_ver"))))


def _volcar_favoritos(pid, dias=365, solo_ver=False):
    """Mete en la lista de deseos de la web lo que ha comprado el cliente (empresa y todos sus contactos con acceso)."""
    T = [1, 2, 3, 4, 5]
    b = {"solo_ver": solo_ver}

    if True:
        cp = odoo.search_read("res.partner", [("id", "=", pid)], ["commercial_partner_id", "name"], T)
        if not cp:
            raise HTTPException(404, "No encuentro el cliente")
        com = cp[0]["commercial_partner_id"][0]
        desde = (dt.date.today() - dt.timedelta(days=dias)).isoformat()
        veces = {}
        for l in odoo.search_read("sale.order.line", [("order_id.partner_id", "child_of", com), ("order_id.state", "=", "sale"),
                                                      ("order_id.date_order", ">=", desde), ("display_type", "=", False), ("product_id", "!=", False)],
                                  ["product_id", "order_id"], T, limit=50000):
            veces.setdefault(l["product_id"][0], set()).add(("so", l["order_id"][0]))
        try:
            for l in odoo.search_read("pos.order.line", [("order_id.partner_id", "child_of", com), ("order_id.date_order", ">=", desde)],
                                      ["product_id", "order_id"], T, limit=50000):
                veces.setdefault(l["product_id"][0], set()).add(("pos", l["order_id"][0]))
        except Exception:
            pass
        pids = list(veces)
        prods = odoo.search_read("product.product", [("id", "in", pids), ("sale_ok", "=", True), ("type", "!=", "service")],
                                 ["display_name", "lst_price", "product_tmpl_id"], T) if pids else []
        tm = list({p["product_tmpl_id"][0] for p in prods})
        pub = {t["id"] for t in odoo.search_read("product.template", [("id", "in", tm), ("is_published", "=", True)], ["id"], T)} if tm else set()
        prods = [p for p in prods if p["product_tmpl_id"][0] in pub]
        # quién entra en la web de esa empresa: la empresa y sus contactos con usuario
        socios = {com} | {u["partner_id"][0] for u in odoo.search_read("res.users", [("share", "=", True), ("partner_id", "child_of", com)], ["partner_id"], T)}
        tarifa = 16
        try:
            pl = odoo.search_read("res.partner", [("id", "=", com)], ["property_product_pricelist"], [1])
            if pl and pl[0].get("property_product_pricelist"):
                tarifa = pl[0]["property_product_pricelist"][0]
        except Exception:
            pass
        ya = {(w["partner_id"][0], w["product_id"][0]) for w in odoo.search_read("product.wishlist", [("partner_id", "in", list(socios))],
                                                                                 ["partner_id", "product_id"], [1], limit=50000)}
        nuevos = [{"partner_id": s, "product_id": p["id"], "website_id": WEB_ID, "pricelist_id": tarifa, "price": p.get("lst_price") or 0}
                  for s in socios for p in prods if (s, p["id"]) not in ya]
        if nuevos and not b.get("solo_ver"):
            for i in range(0, len(nuevos), 200):
                odoo.call("product.wishlist", "create", [1], vals_list=nuevos[i:i + 200])
        return {"cliente": cp[0]["name"], "comprados": len(pids), "en_web": len(prods), "accesos": len(socios),
                "anadidos": 0 if b.get("solo_ver") else len(nuevos), "articulos": sorted(p["display_name"] for p in prods)[:200]}


@app.get("/api/web/clientes_activos")
def web_clientes_activos(request: Request, dias: int = 90):
    """Clientes con acceso a la web: cuándo entran, cuántas veces, qué miran, si tienen carrito a medias y favoritos cargados."""
    _solo_admin(request)
    T = [1, 2, 3, 4, 5]

    def run():
        desde = (dt.datetime.now() - dt.timedelta(days=dias)).strftime("%Y-%m-%d %H:%M:%S")
        us = odoo.search_read("res.users", [("share", "=", True), ("active", "=", True)], ["partner_id", "login", "login_date", "create_date"], T, limit=5000)
        if not us:
            return []
        uids = [u["id"] for u in us]
        logs = {}
        try:
            for l in odoo.search_read("res.users.log", [("create_uid", "in", uids), ("create_date", ">=", desde)], ["create_uid"], T, limit=50000):
                logs[l["create_uid"][0]] = logs.get(l["create_uid"][0], 0) + 1
        except Exception:
            pass
        pids = [u["partner_id"][0] for u in us]
        pinfo = {p["id"]: p for p in odoo.search_read("res.partner", [("id", "in", pids)], ["commercial_partner_id", "name"], T)}
        vis, vistos = {}, {}
        try:
            vv = odoo.search_read("website.visitor", [("partner_id", "in", pids)], ["partner_id", "visit_count", "last_connection_datetime"], T, limit=5000)
            for v in vv:
                vis[v["partner_id"][0]] = v
            if vv:
                for t in odoo.search_read("website.track", [("visitor_id", "in", [v["id"] for v in vv]), ("product_id", "!=", False), ("visit_datetime", ">=", desde)],
                                          ["visitor_id", "product_id"], T, limit=20000, order="visit_datetime desc"):
                    pid = next((v["partner_id"][0] for v in vv if v["id"] == t["visitor_id"][0]), None)
                    if pid:
                        lst = vistos.setdefault(pid, [])
                        nm = t["product_id"][1]
                        if nm not in lst:
                            lst.append(nm)
        except Exception:
            pass
        fav = {}
        try:
            for w in odoo.search_read("product.wishlist", [("partner_id", "in", pids)], ["partner_id"], [1], limit=100000):
                fav[w["partner_id"][0]] = fav.get(w["partner_id"][0], 0) + 1
        except Exception:
            pass
        car = {}
        for o in odoo.search_read("sale.order", [("website_id", "!=", False), ("state", "=", "draft"), ("partner_id", "in", pids), ("amount_total", ">", 0)],
                                  ["partner_id", "amount_total", "name"], T, limit=1000):
            car[o["partner_id"][0]] = {"id": o["id"], "ref": o["name"], "total": o["amount_total"]}
        out = []
        for u in us:
            p = u["partner_id"][0]
            com = pinfo.get(p, {}).get("commercial_partner_id") or [p, u["partner_id"][1]]
            v = vis.get(p, {})
            out.append({"user_id": u["id"], "partner_id": p, "empresa_id": com[0], "empresa": com[1], "contacto": u["partner_id"][1],
                        "alta": (u.get("create_date") or "")[:10], "ultimo": (u.get("login_date") or "")[:16],
                        "entradas": logs.get(u["id"], 0), "visitas": v.get("visit_count") or 0,
                        "ultima_visita": (v.get("last_connection_datetime") or "")[:16], "vistos": vistos.get(p, [])[:8],
                        "favoritos": fav.get(p, 0), "carrito": car.get(p)})
        out.sort(key=lambda x: x["ultimo"] or "", reverse=True)
        return out
    return guard(run)


_cache_web = {}


def _grupo_portal():
    if "portal" not in _cache_web:
        x = odoo.search_read("ir.model.data", [("module", "=", "base"), ("name", "=", "group_portal")], ["res_id"], [1])
        _cache_web["portal"] = x[0]["res_id"]
        f = odoo.call("res.users", "fields_get", [1], attributes=["type"])
        _cache_web["campo_grupos"] = "group_ids" if "group_ids" in f else "groups_id"
    return _cache_web["portal"], _cache_web["campo_grupos"]


def _etiqueta(nombre):
    t = odoo.search_read("res.partner.category", [("name", "=ilike", nombre)], ["id"], [1], limit=1)
    if t:
        return t[0]["id"]
    r = odoo.call("res.partner.category", "create", [1], vals_list=[{"name": nombre}])
    return r[0] if isinstance(r, list) else r


@app.post("/api/web/dar_acceso")
async def web_dar_acceso(request: Request):
    """{items:[{id, email, corregir_email}], etiqueta, prueba}: crea el acceso a la web (usuario portal en Distriplus) SIN mandar el email de Odoo
    (la invitación va aparte, p. ej. por Brevo) y marca al cliente con la etiqueta. Cada cliente entra con «Restablecer contraseña»."""
    _solo_admin(request)
    b = await request.json()
    items = b.get("items") or []
    prueba = bool(b.get("prueba"))
    historico = b.get("historico", len(items) <= 20)
    T = [1, 2, 3, 4, 5]
    rx = re.compile(r"[^@\s;,/]+@[^@\s;,/]+\.[A-Za-z]{2,}")

    def run():
        portal, campo = _grupo_portal()
        tag = _etiqueta(b.get("etiqueta") or "WEB") if not prueba else None
        ids = [int(i["id"]) for i in items]
        ps = {p["id"]: p for p in odoo.search_read("res.partner", [("id", "in", ids)], ["name", "email", "user_ids", "active", "category_id"],
                                                     T, limit=5000)}
        emails = [i["email"].strip().lower() for i in items]
        usados = {u["login"].lower(): u for u in odoo.search_read("res.users", [("login", "in", emails), ("active", "in", [True, False])],
                                                                   ["login", "partner_id"], T, limit=5000)}
        res = []
        for it in items:
            pid, em = int(it["id"]), it["email"].strip().lower()
            p = ps.get(pid)
            r = {"id": pid, "email": em, "cliente": p["name"] if p else "?"}
            if not p:
                r["estado"] = "no existe en Odoo"
            elif not rx.fullmatch(em):
                r["estado"] = "email no válido"
            elif p.get("user_ids"):
                r["estado"] = "ya tenía acceso"
            elif em in usados:
                r["estado"] = f"email ya usado por {usados[em]['partner_id'][1]}"
            else:
                r["estado"] = "acceso creado"
                if not prueba:
                    try:
                        if it.get("corregir_email"):
                            odoo.call("res.partner", "write", T, ids=[pid], vals={"email": em})
                        odoo.call("res.users", "create", [1], vals_list=[{"name": p["name"], "login": em, "partner_id": pid, "company_id": 1,
                                                                          "company_ids": [[6, 0, [1]]], campo: [[6, 0, [portal]]]}],
                                  context={"no_reset_password": True})
                        usados[em] = {"partner_id": [pid, p["name"]]}
                    except Exception as e:
                        r["estado"] = "error: " + str(e)[:160]
            if tag and p and r["estado"] in ("acceso creado", "ya tenía acceso") and tag not in (p.get("category_id") or []):
                try:
                    odoo.call("res.partner", "write", T, ids=[pid], vals={"category_id": [[4, tag]]})
                except Exception:
                    pass
            # a quien pide acceso se le vuelca su histórico de compras a la lista de deseos (en altas sueltas, no en campañas masivas)
            if historico and r["estado"] == "acceso creado" and not prueba:
                try:
                    f = _volcar_favoritos(pid)
                    r["historico"] = f"{f['en_web']} artículos de su histórico en la web"
                except Exception as e:
                    r["historico"] = "no se pudo volcar: " + str(e)[:100]
            res.append(r)
        return res
    return guard(run)


@app.post("/api/web/promo")
async def web_promo(request: Request):
    """{porcentaje, hasta, nombre, prueba}: promoción automática en la web de Distriplus (descuento % sobre el pedido) hasta esa fecha."""
    _solo_admin(request)
    b = await request.json()
    pct = float(b.get("porcentaje") or 3)
    hasta = b.get("hasta") or f"{dt.date.today().year}-12-31"
    nombre = b.get("nombre") or f"Web: {pct:g} % extra hasta {hasta[8:10]}/{hasta[5:7]}"

    def run():
        ya = odoo.search_read("loyalty.program", [("name", "=", nombre)], ["id", "active"], [1], limit=1)
        if ya:
            return {"ok": True, "id": ya[0]["id"], "ya_existia": True}
        f = odoo.call("loyalty.program", "fields_get", [1], attributes=["type"])
        vals = {"name": nombre, "program_type": "promotion", "trigger": "auto", "applies_on": "current", "company_id": 1,
                "date_from": dt.date.today().isoformat(), "date_to": hasta,
                "rule_ids": [[0, 0, {"minimum_amount": 0, "minimum_qty": 0, "reward_point_amount": 1}]],
                "reward_ids": [[0, 0, {"reward_type": "discount", "discount": pct, "discount_mode": "percent", "discount_applicability": "order"}]]}
        if "website_id" in f:
            vals["website_id"] = 1
        if "pos_ok" in f:
            vals["pos_ok"] = False
        if "sale_ok" in f:
            vals["sale_ok"] = False      # no en pedidos hechos desde Odoo
        if "ecommerce_ok" in f:
            vals["ecommerce_ok"] = True  # solo pedidos de la web
        if b.get("prueba"):
            return {"ok": True, "vals": {k: v for k, v in vals.items() if k not in ("rule_ids", "reward_ids")}, "campos": [k for k in ("website_id", "pos_ok", "sale_ok", "ecommerce_ok") if k in f]}
        r = odoo.call("loyalty.program", "create", [1], vals_list=[vals])
        return {"ok": True, "id": r[0] if isinstance(r, list) else r}
    return guard(run)


EXCLUIR_WEB = ("PEDIDO ESCOLAR", "CONSUMIDOR", "CLIENTE CONTADO", "CLIENTES VARIOS", "VARIOS", "CLIENTE TPV", "CLIENTE GENERICO", "CLIENTE GENÉRICO")


@app.get("/web/candidatos.csv")
def web_candidatos(request: Request, dias: int = 365):
    """Clientes de Distriplus o Logipaper con compras en el último año, para invitarlos a la web (Excel/CSV)."""
    _solo_admin(request)
    import csv, io
    T = [1, 2, 3, 4, 5]

    def run():
        desde = (dt.date.today() - dt.timedelta(days=dias)).isoformat()
        propias = {c["partner_id"][0] for c in odoo.search_read("res.company", [], ["partner_id"], T)}
        ac = {}

        def suma(pid, emp, imp, fecha):
            a = ac.setdefault(pid, {"emp": set(), "n": 0, "imp": 0.0, "ult": ""})
            a["emp"].add(emp); a["n"] += 1; a["imp"] += imp or 0; a["ult"] = max(a["ult"], fecha or "")
        for o in odoo.search_read("sale.order", [("state", "=", "sale"), ("company_id", "in", [1, 4]), ("date_order", ">=", desde)],
                                  ["partner_id", "company_id", "amount_untaxed", "date_order"], T, limit=50000):
            suma(o["partner_id"][0], o["company_id"][0], o["amount_untaxed"], (o["date_order"] or "")[:10])
        try:
            for o in odoo.search_read("pos.order", [("partner_id", "!=", False), ("company_id", "in", [1, 4]), ("date_order", ">=", desde),
                                                    ("state", "!=", "cancel")], ["partner_id", "company_id", "amount_total", "amount_tax", "date_order"], T, limit=50000):
                suma(o["partner_id"][0], o["company_id"][0], (o["amount_total"] or 0) - (o["amount_tax"] or 0), (o["date_order"] or "")[:10])
        except Exception:
            pass
        ps = {p["id"]: p for p in odoo.search_read("res.partner", [("id", "in", list(ac))], ["commercial_partner_id"], T, limit=50000)} if ac else {}
        com = {}
        for pid, a in ac.items():
            c = (ps.get(pid, {}).get("commercial_partner_id") or [pid])[0]
            x = com.setdefault(c, {"emp": set(), "n": 0, "imp": 0.0, "ult": ""})
            x["emp"] |= a["emp"]; x["n"] += a["n"]; x["imp"] += a["imp"]; x["ult"] = max(x["ult"], a["ult"])
        datos = {p["id"]: p for p in odoo.search_read("res.partner", [("id", "in", list(com))],
                                                      ["name", "vat", "email", "phone", "city", "is_company", "active"], T, limit=50000)} if com else {}
        accesos = {}
        for u in odoo.search_read("res.users", [("share", "=", True)], ["partner_id", "login_date", "login"], T, limit=10000):
            pc = odoo.search_read("res.partner", [("id", "=", u["partner_id"][0])], ["commercial_partner_id"], T)
            if pc:
                accesos.setdefault(pc[0]["commercial_partner_id"][0], []).append(u)
        filas = []
        for c, x in com.items():
            d = datos.get(c)
            if not d or c in propias or any(k in (d["name"] or "").upper() for k in EXCLUIR_WEB):
                continue
            em = (d.get("email") or "").strip()
            ok = bool(re.fullmatch(r"[^@\s;,]+@[^@\s;,]+\.[A-Za-z]{2,}", em))
            us = accesos.get(c, [])
            filas.append([d["name"], d.get("vat") or "", em, "sí" if ok else ("falta" if not em else "revisar"), d.get("phone") or "", d.get("city") or "",
                          " + ".join({1: "Distriplus", 4: "Logipaper"}[e] for e in sorted(x["emp"])), x["n"], round(x["imp"], 2), x["ult"],
                          "sí" if us else "no", max((u.get("login_date") or "")[:10] for u in us) if us else "", c])
        filas.sort(key=lambda f: -f[8])
        return filas
    filas = guard(run)
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Cliente", "CIF", "Email", "Email válido", "Teléfono", "Población", "Empresa", "Nº pedidos/tickets", "Importe último año (sin IVA)",
                "Última compra", "Ya tiene acceso web", "Último acceso web", "ID Odoo"])
    for f in filas:
        f = list(f); f[8] = f"{f[8]:.2f}".replace(".", ",")
        w.writerow(f)
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="clientes_web_{dt.date.today().isoformat()}.csv"'})


@app.get("/api/salud")
def salud():
    return {"ok": True, "demo": DEMO}


# ---------- módulo Web ----------
SPAM_RE = re.compile(r"\$|https?://|telegra|xss|<script|crypto|bitcoin|casino|earn|[\u0400-\u04FF]", re.I)


def _lead_fields(desc):
    d = re.sub(r"<[^>]+>", " ", desc or "")
    d = re.sub(r"\s+", " ", d).strip()
    svc = re.search(r"lf_service : (.*?)(?: lf_|$)", d)
    msg = re.search(r"lf_message : (.*)$", d)
    return (svc.group(1).strip() if svc else ""), (msg.group(1).strip() if msg else d[:400])


@app.post("/api/web/reenviar_acceso")
async def web_reenviar_acceso(request: Request):
    """{partner_id | cif}: vuelve a mandar al cliente el correo «Bienvenido a Folder Castellón: activa tu acceso»
    (plantilla 56, con enlace nuevo para poner contraseña). Si aún no tiene usuario, se lo crea (Odoo manda el mismo correo)."""
    _solo_admin(request)
    b = await request.json()
    T = [1, 2, 3, 4, 5]

    def run():
        if b.get("partner_id"):
            dom = [("id", "=", int(b["partner_id"]))]
        else:
            cif = re.sub(r"[^A-Za-z0-9]", "", b.get("cif") or "").upper()
            if len(cif) < 8:
                raise HTTPException(400, "Falta el cliente o el CIF")
            dom = ["|", ("vat", "=ilike", cif), ("vat", "=ilike", "ES" + cif)]
        ps = odoo.search_read("res.partner", dom + [("parent_id", "=", False)], ["name", "email", "user_ids"], T, limit=2)
        if not ps:
            raise HTTPException(404, "No encuentro ese cliente en Odoo")
        p = ps[0]
        users = odoo.search_read("res.users", [("partner_id", "child_of", p["id"]), ("active", "=", True)], ["login", "login_date"], T, limit=10)
        if not users:
            em = (p.get("email") or "").strip().lower()
            if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}", em):
                raise HTTPException(400, f"{p['name']} no tiene un email válido en la ficha")
            portal, campo = _grupo_portal()
            odoo.call("res.users", "create", [1], vals_list=[{"name": p["name"], "login": em, "partner_id": p["id"], "company_id": 1,
                                                               "company_ids": [[6, 0, [1]]], campo: [[6, 0, [portal]]]}])
            try:
                _volcar_favoritos(p["id"])
            except Exception:
                pass
            return {"cliente": p["name"], "enviado_a": [em], "nuevo": True}
        env = []
        for u in users:
            odoo.call("mail.template", "send_mail", [1], ids=[56], res_id=u["id"], force_send=True)
            env.append(u["login"])
        try:
            odoo.call("res.partner", "message_post", T, ids=[p["id"]], body="Reenviado el correo de acceso a la web desde el panel.",
                      message_type="comment", subtype_xmlid="mail.mt_note")
        except Exception:
            pass
        return {"cliente": p["name"], "enviado_a": env, "nuevo": False, "ya_entro": any(u.get("login_date") for u in users)}

    return guard(run)


REBOTES_F = DATA / "correos_rebotados.json"


def _rebotes_lista():
    try:
        d = json.loads(REBOTES_F.read_text(encoding="utf-8"))
    except Exception:
        d = {"emails": [], "cuando": ""}
    T = [1, 2, 3, 4, 5]
    res = []
    for em in d.get("emails", []):
        ps = odoo.search_read("res.partner", [("email", "=ilike", em), ("active", "in", [True, False])],
                              ["name", "commercial_partner_id", "phone", "vat", "active"], T, limit=5)
        if ps:
            for p in ps:
                com = p["commercial_partner_id"][1] if p.get("commercial_partner_id") else p["name"]
                res.append({"email": em, "cliente": com, "contacto": p["name"] if p["name"] != com else "", "telefono": p.get("phone") or "",
                            "cif": p.get("vat") or "", "partner_id": p["id"], "activo": p.get("active", True), "corregido": False})
        else:
            res.append({"email": em, "cliente": "", "contacto": "", "telefono": "", "cif": "", "partner_id": 0, "activo": True, "corregido": True})
    res.sort(key=lambda r: (r["corregido"], r["cliente"].lower()))
    return {"cuando": d.get("cuando", ""), "lista": res}


@app.post("/api/web/rebotes")
async def web_rebotes_guardar(request: Request):
    """{emails:[...]}: direcciones que Brevo marca como «hard bounce» (no existen). Se cruzan con las fichas de Odoo."""
    _solo_admin(request)
    b = await request.json()
    ems = sorted({(e or "").strip().lower() for e in b.get("emails") or [] if "@" in (e or "")})
    REBOTES_F.write_text(json.dumps({"emails": ems, "cuando": dt.datetime.now().strftime("%d/%m/%Y %H:%M")}), encoding="utf-8")
    return guard(_rebotes_lista)


@app.get("/api/web/rebotes")
def web_rebotes(request: Request):
    _solo_admin(request)
    return guard(_rebotes_lista)


@app.post("/api/web/solicitud/{lid}/gestionada")
def api_web_solicitud_gestionada(request: Request, lid: int):
    """La solicitud del formulario ya se ha atendido (correo, llamada…): se asigna en Odoo y deja nota."""
    u = current_user(request)

    def run():
        cids, _ = scope(u, "all")
        odoo.call("crm.lead", "write", cids, ids=[lid], vals={"user_id": odoo.uid()})
        try:
            odoo.call("crm.lead", "message_post", cids, ids=[lid], body=f"Marcada como atendida desde el panel por {u}.",
                      message_type="comment", subtype_xmlid="mail.mt_note")
        except Exception:
            pass
        return {"ok": True}

    return guard(run)


@app.get("/api/web")
def api_web(request: Request):
    u = current_user(request)

    def run():
        cids, cd = scope(u, "all")
        since = (dt.date.today() - dt.timedelta(days=60)).isoformat()
        pedidos = odoo.search_read("sale.order", cd + [("website_id", "!=", False), ("state", "in", ["sent", "sale"]),
                                                         ("date_order", ">=", since)],
                                   ["name", "partner_id", "date_order", "amount_total", "state", "company_id"],
                                   cids, limit=100, order="date_order desc")
        carritos = odoo.search_read("sale.order", cd + [("website_id", "!=", False), ("state", "=", "draft"),
                                                          ("amount_total", ">", 0),
                                                          ("date_order", ">=", (dt.date.today() - dt.timedelta(days=30)).isoformat())],
                                    ["name", "partner_id", "date_order", "amount_total", "order_line", "company_id"],
                                    cids, limit=100, order="date_order desc")
        line_ids = [i for c in carritos for i in c.get("order_line", [])][:500]
        lines = odoo.search_read("sale.order.line", [("id", "in", line_ids)], ["order_id", "name", "product_uom_qty"], cids) if line_ids else []
        by_order = {}
        for l in lines:
            by_order.setdefault(l["order_id"][0], []).append(f'{l["product_uom_qty"]:g} × {l["name"].splitlines()[0][:60]}')
        leads = odoo.search_read("crm.lead", [("medium_id.name", "=", "Website"),
                                              ("create_date", ">=", (dt.date.today() - dt.timedelta(days=120)).isoformat())],
                                 ["contact_name", "partner_name", "email_from", "phone", "description", "create_date",
                                  "stage_id", "user_id"], cids, limit=200, order="create_date desc")
        sol, spam = [], 0
        for l in leads:
            svc, msg = _lead_fields(l.get("description"))
            if SPAM_RE.search(" ".join([msg, l.get("contact_name") or "", l.get("email_from") or ""])):
                spam += 1
                continue
            sol.append({"id": l["id"], "fecha": (l.get("create_date") or "")[:16], "nombre": l.get("contact_name") or l.get("partner_name") or "",
                        "email": l.get("email_from") or "", "telefono": l.get("phone") or "", "servicio": svc, "mensaje": msg,
                        "etapa": l["stage_id"][1] if l.get("stage_id") else "",
                        "asignado": l["user_id"][1] if l.get("user_id") else ""})
        anon = lambda p: (not p) or "public user" in p[1].lower()
        return {
            "pedidos": [{"id": o["id"], "ref": o["name"], "cliente": o["partner_id"][1] if o.get("partner_id") else "",
                         "fecha": (o.get("date_order") or "")[:10], "total": o.get("amount_total") or 0, "estado": o["state"]}
                        for o in pedidos],
            "carritos": [{"id": o["id"], "ref": o["name"], "cliente": "Visitante sin identificar" if anon(o.get("partner_id")) else o["partner_id"][1],
                          "conocido": not anon(o.get("partner_id")), "fecha": (o.get("date_order") or "")[:16],
                          "total": o.get("amount_total") or 0, "lineas": by_order.get(o["id"], [])} for o in carritos],
            "solicitudes": sol, "spam": spam,
        }

    return guard(run)


# ---------- módulo Presupuestos ----------
from . import presupuestos as _presupuestos  # noqa: E402

_presupuestos.setup(app, data_dir=DATA, static_dir=BASE / "static", odoo=odoo, current_user=current_user,
                    all_company_ids=lambda: [c["id"] for c in companies()])

# ---------- módulo WhatsApp ----------
from . import whatsapp as _whatsapp  # noqa: E402

_whatsapp.setup(app, data_dir=DATA, odoo=odoo, current_user=current_user, es_admin=es_admin, demo=DEMO)

# ---------- módulo Panel AC ----------
from . import panelac as _panelac  # noqa: E402

_panelac.setup(app, odoo=odoo, current_user=current_user, scope=scope, guard=guard, odoo_url=ODOO_URL)

# ---------- módulo Compras ----------
from . import compras as _compras  # noqa: E402

_compras.setup(app, data_dir=DATA, odoo=odoo, current_user=current_user, scope=scope, guard=guard, es_admin=es_admin, demo=DEMO)
_compras.setup_fotos(app, odoo=odoo, current_user=current_user, scope=scope, guard=guard)

# Envíos DHL: cobrado en tiendas frente a lo que factura Folder (se engancha a la entrada de facturas de Compras)
from . import dhl as _dhl  # noqa: E402

_dhl.setup(app, odoo=odoo, data_dir=DATA, current_user=current_user, es_admin=es_admin)


@app.get("/api/diag")
def diag(request: Request):
    """Solo Juan: qué archivos hay en datos (nombres y tamaños, nunca el contenido)."""
    if not es_admin(current_user(request)):
        raise HTTPException(403, "Solo el administrador")
    out = []
    for p in sorted(DATA.iterdir()):
        if p.is_file():
            txt = p.read_bytes()[:4000] if p.suffix in (".txt", ".rtf", "") and p.stat().st_size < 200000 else b""
            out.append({"nombre": p.name, "bytes": p.stat().st_size,
                        "parece_clave_claude": b"sk-ant-" in txt, "parece_rtf": txt.startswith(b"{\\rtf")})
    return out


# ---------- asistente general (almacén) ----------
from . import asistente as _asistente  # noqa: E402

_asistente.setup(app, data_dir=DATA, odoo=odoo, current_user=current_user, scope=scope, guard=guard, odoo_url=ODOO_URL)

# ---------- módulo Bancos (extractos para contabilidad) ----------
from . import bancos as _bancos  # noqa: E402

_bancos.setup(app, odoo=odoo, current_user=current_user, scope=scope, guard=guard, odoo_url=ODOO_URL)

# ---------- fichas: fotos y datos desde la web del fabricante ----------
from . import fichas as _fichas  # noqa: E402

_fichas.setup(app, data_dir=DATA, odoo=odoo, current_user=current_user, scope=scope, guard=guard)

# ---------- facturar albaranes y cuentas entre empresas ----------
from . import entre_empresas as _entre  # noqa: E402

_entre.setup(app, data_dir=DATA, odoo=odoo, current_user=current_user, scope=scope, guard=guard)

# ---------- correo integrado ----------
from . import correo as _correo  # noqa: E402

_correo.setup(app, data_dir=DATA, odoo=odoo, current_user=current_user, scope=scope, guard=guard)

# ---------- seguimiento: lo que entra por correo cruzado con Odoo ----------
from . import seguimiento as _seg  # noqa: E402

_seg.setup(app, data_dir=DATA, odoo=odoo, current_user=current_user, scope=scope, guard=guard, es_admin=es_admin)

# ---------- resumen diario por Telegram (8:15, lunes a sábado) ----------
from . import recordatorios as _rec  # noqa: E402

_rec.setup(app, data_dir=DATA, odoo=odoo, current_user=current_user, es_admin=es_admin)

# ---------- repaso de correos de un cliente contra Odoo (qué pidió y si está facturado) ----------
from . import repaso as _repaso  # noqa: E402

_repaso.setup(app, data_dir=DATA, odoo=odoo, current_user=current_user, scope=scope)

# ---------- vencimientos ----------
from . import vencimientos as _venc  # noqa: E402

_venc.setup(app, data_dir=DATA, odoo=odoo, current_user=current_user, scope=scope, guard=guard)

# ---------- cruce de facturas INGRAF ↔ e-Factura Grupo Gimeno ----------
from . import cruce_gimeno as _cruce  # noqa: E402

_cruce.setup(app, data_dir=DATA, odoo=odoo, current_user=current_user, guard=guard, es_admin=es_admin,
             gimeno_ids=_gimeno_ids, modulos_de=modulos_de, plantilla_msg=lambda t, c: _plantilla_msg(t, c),
             nombre_usuario=nombre_usuario)

# ---------- alta pública de clientes en la web (alta.foldercastellon.com) ----------
from . import alta_web as _alta  # noqa: E402

_alta.setup(app, data_dir=DATA, odoo=odoo, current_user=current_user, es_admin=es_admin,
            grupo_portal=lambda: _grupo_portal(), volcar_favoritos=lambda pid: _volcar_favoritos(pid), etiqueta=lambda n: _etiqueta(n))

# ---------- Zona VIP: portal de clientes (vip.foldercastellon.com) ----------
from . import zona_vip as _vip  # noqa: E402

_vip.setup(app, odoo=odoo, data_dir=DATA, current_user=current_user, es_admin=es_admin)

# ---------- Factoría Creativa: área de clientes de imprenta (INGRAF), público solo /fc ----------
from . import factoria as _fc  # noqa: E402

_fc.setup(app, odoo=odoo, data_dir=DATA, current_user=current_user, es_admin=es_admin)

# GestProv (portal de proveedores de INGRAF en Netlify) unido a presupuestos, compras y coste
from . import gestprov as _gp  # noqa: E402

_gp.setup(app, odoo=odoo, data_dir=DATA, current_user=current_user, es_admin=es_admin)

# ---------- etiquetas de tienda ----------
from . import etiquetas as _etq  # noqa: E402

_etq.setup(app, data_dir=DATA, odoo=odoo, current_user=current_user, scope=scope, guard=guard, tienda_de=tienda_de)

# ---------- tiendas ----------
from . import tienda as _tienda  # noqa: E402

_tienda.setup(app, odoo=odoo, current_user=current_user, scope=scope, guard=guard, odoo_url=ODOO_URL, tienda_de=tienda_de, data_dir=DATA)
from . import albaranes_tienda as _albt  # noqa: E402
_albt.setup(app, odoo=odoo, current_user=current_user, guard=guard, data_dir=DATA, es_admin=es_admin, tienda_de=tienda_de)
app.state.es_admin = es_admin
from . import caja as _caja  # noqa: E402
_caja.setup(app, odoo=odoo, current_user=current_user, guard=guard, data_dir=DATA, es_admin=es_admin)
from . import comprobar as _comp  # noqa: E402
_comp.setup(app, odoo=odoo, current_user=current_user, guard=guard, data_dir=DATA, es_admin=es_admin, tienda_de=tienda_de, nombre_usuario=nombre_usuario)
from . import remesas as _rem  # noqa: E402
_rem.setup(app, odoo=odoo, current_user=current_user, guard=guard, data_dir=DATA, es_admin=es_admin, modulos_de=modulos_de, nombre_usuario=nombre_usuario)
from . import ords as _ords  # noqa: E402
_ords.setup(app, odoo=odoo, current_user=current_user, guard=guard, es_admin=es_admin, data_dir=DATA)
from . import comercial as _com  # noqa: E402
_com.setup(app, odoo=odoo, current_user=current_user, guard=guard, es_admin=es_admin)
from . import face as _face  # noqa: E402
_face.setup(app, odoo=odoo, current_user=current_user, guard=guard, data_dir=DATA, es_admin=es_admin)
from . import clientes as _cli  # noqa: E402
_cli.setup(app, odoo=odoo, current_user=current_user, guard=guard, es_admin=es_admin, modulos_de=modulos_de, tienda_de=tienda_de,
           nombre_usuario=nombre_usuario, odoo_url=ODOO_URL)

# ---------- tablero de compras (tipo Trello) ----------
from . import tablero as _tab  # noqa: E402

_tab.setup(app, odoo=odoo, current_user=current_user, scope=scope, guard=guard, odoo_url=ODOO_URL, data_dir=DATA)

# ---------- artículos duplicados (los revisan administrador y almacén) ----------
from . import duplicados as _dup  # noqa: E402

_dup.setup(app, odoo=odoo, current_user=current_user, guard=guard, data_dir=DATA, es_admin=es_admin, modulos_de=modulos_de,
           nombre_usuario=nombre_usuario)

# ---------- peticiones de material a las tiendas (traspasos tienda → almacén / directo) ----------
from . import traspasos as _tras  # noqa: E402

_tras.setup(app, odoo=odoo, current_user=current_user, guard=guard, data_dir=DATA, es_admin=es_admin, tienda_de=tienda_de,
            nombre_usuario=nombre_usuario)


# ---------- nuevo pedido de cliente y buscador de artículos (almacén y compras) ----------
from . import pedidos as _ped  # noqa: E402

_ped.setup(app, odoo=odoo, current_user=current_user, scope=scope, guard=guard, odoo_url=ODOO_URL,
           allowed_companies=allowed_companies, nombre_usuario=nombre_usuario, es_admin=es_admin)


# ---------- inventarios con la PDA (almacén y tiendas) ----------
from . import inventario as _inv  # noqa: E402

_inv.setup(app, odoo=odoo, current_user=current_user, guard=guard, es_admin=es_admin, data_dir=DATA, nombre_usuario=nombre_usuario)


# ---------- dashboard: la situación de las empresas de un vistazo (solo administrador) ----------
from . import dashboard as _dash  # noqa: E402

_dash.setup(app, odoo=odoo, current_user=current_user, guard=guard, es_admin=es_admin, ventas_datos=ventas_datos)

# Contador del consumo de Claude por apartado (para saber qué gasta los créditos)
from . import uso_ia as _uso  # noqa: E402
_uso.setup(app, current_user=current_user, es_admin=es_admin)

# Forma de pago de los clientes: aviso en presupuestos/pedidos, completar la ficha y pedir los datos (con la orden SEPA)
from . import pago_clientes as _pago  # noqa: E402
_pago.setup(app, odoo=odoo, current_user=current_user, guard=guard, scope=scope, nombre_usuario=nombre_usuario,
            plantilla_msg=lambda t, c: _plantilla_msg(t, c))


from . import emergencia as _emerg  # noqa: E402

_emerg.setup(app, odoo=odoo, current_user=current_user, guard=guard, tienda_de=tienda_de, es_admin=es_admin, data_dir=DATA)


@app.get("/emergencia", response_class=HTMLResponse)
def emergencia_page(request: Request):
    if not request.session.get("user"):
        return RedirectResponse("/entrar")
    u = current_user(request)
    if "tienda" not in modulos_de(u) and not es_admin(u):
        return RedirectResponse("/")
    return HTMLResponse((BASE / "static" / "emergencia.html").read_text(), headers={"Cache-Control": "no-cache"})


@app.get("/emergencia-sw.js")
def emergencia_sw():
    """Service worker: guarda la página del TPV de emergencia para poder abrirla sin conexión (solo en https)."""
    js = """const C='tpv-emergencia-v1';
self.addEventListener('install',e=>{e.waitUntil(caches.open(C).then(c=>c.addAll(['/emergencia'])));self.skipWaiting();});
self.addEventListener('activate',e=>e.waitUntil(self.clients.claim()));
self.addEventListener('fetch',e=>{const u=new URL(e.request.url);
 if(e.request.method==='GET'&&u.pathname==='/emergencia'){e.respondWith(fetch(e.request).then(r=>{if(r.ok){const k=r.clone();caches.open(C).then(c=>c.put('/emergencia',k));}return r;}).catch(()=>caches.match('/emergencia')));}});"""
    return Response(js, media_type="application/javascript", headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


@app.get("/inventario", response_class=HTMLResponse)
def inventario_page(request: Request):
    if not request.session.get("user"):
        return RedirectResponse("/entrar")
    if "inventario" not in modulos_de(current_user(request)):
        return RedirectResponse("/")
    html = (BASE / "static" / "inventario.html").read_text()
    html = re.sub(r'(/static/[\w.-]+\.(?:js|css))"', lambda m: f'{m.group(1)}?v={VERSION}"', html)
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


@app.post("/api/admin/mostrar_venta/{oid}")
def admin_mostrar_venta(oid: int, request: Request):
    """Solo admin: vuelve a sacar en el panel un pedido que se ocultó."""
    _solo_admin(request)
    estaba = oid in _ventas_ocultas()
    _mostrar_venta(oid)
    return {"ok": True, "estaba_oculto": estaba}


@app.get("/api/admin/ocultas")
def admin_ocultas(request: Request):
    """Solo admin: pedidos quitados del panel con su estado real en Odoo (para revisar que no se pierda nada)."""
    _solo_admin(request)
    oc = _ventas_ocultas_t()

    def run():
        so = odoo.search_read("sale.order", [("id", "in", list(oc))], ["name", "partner_id", "state", "delivery_status", "invoice_status", "amount_total", "date_order", "website_id"],
                              [1, 2, 3, 4, 5], limit=5000) if oc else []
        return [{"id": r["id"], "ref": r["name"], "cliente": (r.get("partner_id") or [0, ""])[1], "estado": r["state"], "entrega": r.get("delivery_status"),
                 "factura": r.get("invoice_status"), "total": r.get("amount_total"), "fecha": (r.get("date_order") or "")[:10], "web": bool(r.get("website_id")),
                 "oculto": oc.get(r["id"], "")} for r in so]
    return guard(run)


@app.post("/api/admin/odoo_accion")
async def admin_odoo_accion(request: Request):
    """Solo admin. Acciones de limpieza permitidas: cancelar pedidos de compra en borrador y archivar artículos duplicados.
    {model, metodo, ids}"""
    _solo_admin(request)
    b = await request.json()
    permitidas = {("purchase.order", "button_cancel"), ("product.product", "action_archive"), ("product.template", "action_archive"),
                  ("stock.picking", "action_cancel"), ("purchase.order", "button_confirm")}
    if (b.get("model"), b.get("metodo")) not in permitidas:
        raise HTTPException(400, "Acción no permitida")
    ids = [int(i) for i in b.get("ids") or []]
    if not ids:
        raise HTTPException(400, "Faltan ids")

    def run():
        if b["model"] == "purchase.order" and b["metodo"] == "button_confirm":
            ps = odoo.search_read("purchase.order", [("id", "in", ids)], ["name", "state", "company_id"], [1, 2, 3, 4, 5])
            for p in ps:
                if p["state"] in ("draft", "sent"):
                    odoo.call("purchase.order", "button_confirm", [p["company_id"][0]], ids=[p["id"]])
            ps = odoo.search_read("purchase.order", [("id", "in", ids)], ["name", "state", "picking_ids"], [1, 2, 3, 4, 5])
            return {"ok": True, "hecho": [[p["name"], p["state"], p["picking_ids"]] for p in ps]}
        if b["model"] == "purchase.order":
            ps = odoo.search_read("purchase.order", [("id", "in", ids)], ["name", "state", "company_id"], [1, 2, 3, 4, 5])
            if any(p["state"] not in ("draft", "sent", "to approve") for p in ps):
                raise HTTPException(400, "Solo se cancelan pedidos de compra en borrador")
            for p in ps:
                odoo.call("purchase.order", "button_cancel", [p["company_id"][0]], ids=[p["id"]])
            return {"ok": True, "hecho": [p["name"] for p in ps]}
        if b["model"] == "stock.picking":
            ps = odoo.search_read("stock.picking", [("id", "in", ids)], ["name", "state", "company_id"], [1, 2, 3, 4, 5])
            if any(p["state"] in ("done", "cancel") for p in ps):
                raise HTTPException(400, "Solo se anulan albaranes sin validar")
            for p in ps:
                odoo.call("stock.picking", "action_cancel", [p["company_id"][0]], ids=[p["id"]])
            return {"ok": True, "hecho": [p["name"] for p in ps]}
        odoo.call(b["model"], b["metodo"], [1, 2, 3, 4, 5], ids=ids)
        return {"ok": True, "hecho": ids}
    return guard(run)


@app.post("/api/admin/web_catalogo_pdf")
async def admin_web_catalogo_pdf(request: Request):
    """Solo admin. Sustituye el contenido del PDF del catálogo de la web (misma ruta y nombre) por uno publicado en una rama de GitHub.
    Guarda antes una copia del anterior en la carpeta de datos. {rama, archivo, ruta}"""
    _solo_admin(request)
    import base64
    import httpx as _hx
    b = await request.json()
    ruta = b.get("ruta") or "/catalogo67/Catalogo_67_FolderCastellon.pdf"
    if not re.fullmatch(r"/catalogo\d*/[\w\-.]+\.pdf", ruta):
        raise HTTPException(400, "Ruta no permitida")
    rama = re.sub(r"[^\w\-]", "", b.get("rama") or "")
    archivo = re.sub(r"[^\w\-.]", "", b.get("archivo") or "")
    if not rama or not archivo:
        raise HTTPException(400, "Falta rama o archivo")

    def run():
        r = _hx.get(f"https://raw.githubusercontent.com/1965-juan/panel-folder/{rama}/{archivo}", timeout=180, follow_redirects=True)
        if r.status_code != 200 or not r.content.startswith(b"%PDF") or len(r.content) < 1_000_000:
            raise HTTPException(400, f"No se ha podido descargar el PDF nuevo ({r.status_code}, {len(r.content)} bytes)")
        att = odoo.search_read("ir.attachment", [("url", "=", ruta), ("res_field", "=", False)], ["name", "file_size", "public"], [1, 2, 3, 4, 5])
        if len(att) != 1:
            raise HTTPException(400, f"Se esperaba 1 archivo en {ruta} y hay {len(att)}")
        a = att[0]
        old = odoo.search_read("ir.attachment", [("id", "=", a["id"])], ["datas"], [1, 2, 3, 4, 5])
        copia = DATA / f"copia_{ruta.strip('/').replace('/', '_')}_{dt.datetime.now():%Y%m%d%H%M}.pdf"
        if old and old[0].get("datas"):
            copia.write_bytes(base64.b64decode(old[0]["datas"]))
        odoo.call("ir.attachment", "write", [1, 2, 3, 4, 5], ids=[a["id"]], vals={"datas": base64.b64encode(r.content).decode(), "mimetype": "application/pdf"})
        nuevo = odoo.search_read("ir.attachment", [("id", "=", a["id"])], ["name", "url", "file_size", "public", "checksum"], [1, 2, 3, 4, 5])[0]
        return {"ok": True, "antes": a["file_size"], "ahora": nuevo["file_size"], "nombre": nuevo["name"], "url": nuevo["url"],
                "publico": nuevo["public"], "copia": copia.name}
    return guard(run)


@app.post("/api/admin/compra_directa")
async def admin_compra_directa(request: Request):
    """Solo admin. Crea artículos nuevos y un pedido de compra en una empresa concreta (p.ej. INGRAF):
    {company, partner_id, partner_ref, confirmar, margen (100 = PVP el doble del coste),
     lineas:[{nombre, ref, cant, coste, pvp?, product_id?}]}. Los artículos nuevos quedan solo en esa empresa y sin publicar en la web."""
    _solo_admin(request)
    b = await request.json()
    c = int(b["company"])
    part = int(b["partner_id"])
    margen = float(b.get("margen", 100))

    campos = {}

    def tiene(m, f):
        if m not in campos:
            campos[m] = set(odoo.call(m, "fields_get", [c], attributes=["type"]).keys())
        return f in campos[m]

    def run():
        out = []
        lineas = []
        for l in b["lineas"]:
            coste = float(l["coste"])
            pid = l.get("product_id")
            if not pid:
                pvp = float(l["pvp"]) if l.get("pvp") is not None else round(coste * (1 + margen / 100), 4)
                vals = {"name": l["nombre"][:120], "purchase_ok": True, "sale_ok": True, "type": "consu", "company_id": c,
                        "standard_price": coste, "list_price": pvp, "is_published": False,
                        "seller_ids": [[0, 0, {"partner_id": part, "product_code": l.get("ref") or False, "price": coste, "company_id": c}]]}
                if l.get("descripcion"):
                    vals["description_sale"] = l["descripcion"][:500]
                if l.get("foto_url"):
                    try:
                        import base64, httpx
                        rr = httpx.get(l["foto_url"], timeout=30, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"})
                        if rr.status_code == 200 and rr.headers.get("content-type", "").startswith("image"):
                            vals["image_1920"] = base64.b64encode(rr.content).decode()
                    except Exception:
                        pass
                if l.get("ref") and not odoo.search_read("product.product", [("default_code", "=", l["ref"])], ["id"], [1, 2, 3, 4, 5], limit=1):
                    vals["default_code"] = l["ref"]
                for f, v in (("is_storable", True), ("available_in_pos", False)):
                    if tiene("product.template", f):
                        vals[f] = v
                if tiene("product.template", "x_studio_proveedor"):
                    try:
                        vals["x_studio_proveedor"] = odoo.search_read("res.partner", [("id", "=", part)], ["name"], [1, 2, 3, 4, 5])[0]["name"][:60]
                    except Exception:
                        pass
                tm = odoo.call("product.template", "create", [c], vals_list=[vals])
                tm = tm[0] if isinstance(tm, list) else tm
                pid = odoo.search_read("product.product", [("product_tmpl_id", "=", tm)], ["id"], [c])[0]["id"]
                out.append({"creado": vals["name"], "product_id": pid, "coste": coste, "pvp": pvp, "foto": "image_1920" in vals})
            lineas.append([0, 0, {"product_id": int(pid), "product_qty": float(l["cant"]), "price_unit": coste}])
        po = odoo.call("purchase.order", "create", [c], vals_list=[{"partner_id": part, "company_id": c, "partner_ref": b.get("partner_ref") or False,
                                                                    "origin": b.get("origen") or False, "order_line": lineas}])
        po = po[0] if isinstance(po, list) else po
        if b.get("confirmar"):
            odoo.call("purchase.order", "button_confirm", [c], ids=[po])
        r = odoo.search_read("purchase.order", [("id", "=", po)], ["name", "state", "amount_untaxed", "amount_total", "picking_ids"], [c])[0]
        return {"pedido": r, "articulos": out}
    return guard(run)


@app.post("/api/admin/cerrar_caja")
async def admin_cerrar_caja(request: Request):
    """Solo admin. Cierra una sesión de TPV SIN ventas, contando el mismo efectivo con el que abrió (sin descuadre). {session_id}"""
    _solo_admin(request)
    b = await request.json()
    sid = int(b["session_id"])

    def run():
        s = odoo.search_read("pos.session", [("id", "=", sid)], ["name", "state", "config_id", "company_id", "order_count",
                                                                   "cash_register_balance_start", "cash_register_balance_end"], [1, 2, 3, 4, 5])
        if not s:
            raise HTTPException(404, "No encuentro la caja")
        s = s[0]
        if s["state"] == "closed":
            return {"ok": True, "ya": "cerrada"}
        if s["order_count"]:
            raise HTTPException(400, f"{s['config_id'][1]} tiene {s['order_count']} ventas: ciérrala desde el TPV con su arqueo")
        c = [s["company_id"][0]]
        efectivo = s["cash_register_balance_end"] or s["cash_register_balance_start"] or 0
        pasos = []
        if s["state"] == "opening_control":
            odoo.call_kw("pos.session", "set_opening_control", [[sid], s["cash_register_balance_start"] or 0, "Abierta y cerrada sin ventas (panel)"], company_ids=c)
            pasos.append("apertura")
        odoo.call_kw("pos.session", "post_closing_cash_details", [[sid], efectivo], company_ids=c)
        r = odoo.call_kw("pos.session", "close_session_from_ui", [[sid]], company_ids=c)
        pasos.append("cierre")
        e = odoo.search_read("pos.session", [("id", "=", sid)], ["name", "state"], [1, 2, 3, 4, 5])[0]
        return {"ok": e["state"] == "closed", "caja": s["config_id"][1], "sesion": e["name"], "estado": e["state"], "efectivo": efectivo, "pasos": pasos, "odoo": r}
    return guard(run)


@app.post("/api/admin/igualar_impuestos")
async def admin_igualar_impuestos(request: Request):
    """Solo admin. Deja los impuestos de venta y compra de los artículos de la empresa destino iguales que en la de origen
    (el equivalente con el mismo nombre). {origen:1, destino:4, prueba:true}"""
    _solo_admin(request)
    b = await request.json()
    o, d, prueba = int(b.get("origen") or 1), int(b.get("destino") or 4), b.get("prueba", True)

    def run():
        tx = odoo.search_read("account.tax", [("company_id", "in", [o, d]), ("active", "in", [True, False])],
                              ["name", "company_id", "type_tax_use", "amount", "amount_type", "price_include"], [o, d], limit=5000)
        key = lambda t: (t["name"].strip().lower(), t["type_tax_use"], round(t["amount"], 4), t["amount_type"])
        dest = {key(t): t["id"] for t in tx if t["company_id"][0] == d}
        mapa, sin = {}, set()
        for t in tx:
            if t["company_id"][0] == o:
                if key(t) in dest:
                    mapa[t["id"]] = dest[key(t)]
                else:
                    sin.add(t["name"])
        campos = ["taxes_id", "supplier_taxes_id"]
        a = {p["id"]: p for p in odoo.search_read("product.template", [], ["name"] + campos, [o], limit=200000)}
        z = {p["id"]: p for p in odoo.search_read("product.template", [], campos, [d], limit=200000)}
        grupos, ej, falta = {}, [], 0
        for pid, p in a.items():
            q = z.get(pid)
            if not q:
                continue
            cmds = {}
            for f in campos:
                if any(x not in mapa for x in p[f]):
                    falta += 1
                    break
                quiero = {mapa[x] for x in p[f]}
                hay = set(q[f])
                if quiero != hay:
                    cmds[f] = tuple([(3, x) for x in sorted(hay - quiero)] + [(4, x) for x in sorted(quiero - hay)])
            else:
                if cmds:
                    k = tuple(sorted(cmds.items()))
                    grupos.setdefault(k, []).append(pid)
                    if len(ej) < 15:
                        ej.append(p["name"][:50])
        n = sum(len(v) for v in grupos.values())
        if not prueba:
            for k, ids in grupos.items():
                vals = {f: [list(c) for c in cs] for f, cs in k}
                for i in range(0, len(ids), 500):
                    odoo.call("product.template", "write", [d], ids=ids[i:i + 500], vals=vals)
        return {"articulos": len(a), "a_cambiar": n, "hecho": not prueba, "ejemplos": ej, "sin_equivalente": sorted(sin)[:30], "con_impuesto_sin_equivalente": falta}
    return guard(run)


@app.post("/api/admin/renombrar_contacto")
async def admin_renombrar_contacto(request: Request):
    """Solo admin: {partner_id, nombre} cambia el nombre de un contacto (y de su usuario de la web, que es el mismo)."""
    _solo_admin(request)
    b = await request.json()
    nom = (b.get("nombre") or "").strip()
    if not nom:
        raise HTTPException(400, "Falta el nombre")
    return guard(lambda: (odoo.call("res.partner", "write", [1, 2, 3, 4, 5], ids=[int(b["partner_id"])], vals={"name": nom}), {"ok": True, "nombre": nom})[1])


@app.post("/api/admin/fusionar_contactos")
async def admin_fusionar(request: Request):
    """Solo admin: {origen:[ids], destino:id, nombre?} junta contactos duplicados en uno (asistente de fusión de Odoo) y, si se da, le pone nombre."""
    _solo_admin(request)
    b = await request.json()
    dst = int(b["destino"])
    org = [int(i) for i in b.get("origen") or [] if int(i) != dst]
    if not org:
        raise HTTPException(400, "Faltan los contactos a juntar")

    def run():
        ctx = {"active_model": "res.partner", "active_ids": [dst] + org}
        w = odoo.call("base.partner.merge.automatic.wizard", "create", [1], vals_list=[{"partner_ids": [[6, 0, [dst] + org]], "dst_partner_id": dst, "state": "selection"}], context=ctx)
        w = w[0] if isinstance(w, list) else w
        odoo.call("base.partner.merge.automatic.wizard", "action_merge", [1], ids=[w], context=ctx)
        if (b.get("nombre") or "").strip():
            odoo.call("res.partner", "write", [1, 2, 3, 4, 5], ids=[dst], vals={"name": b["nombre"].strip()})
        quedan = odoo.search_read("res.partner", [("id", "in", org), ("active", "in", [True, False])], ["id", "active"], [1, 2, 3, 4, 5])
        return {"ok": True, "destino": dst, "quedan_origen": quedan}
    return guard(run)


# ---------- Tareas: Mayte (contabilidad) pide y Juan contesta ----------
from . import tareas as _tareas  # noqa: E402

_tareas.setup(app, data_dir=DATA, current_user=current_user, es_admin=es_admin, nombre_usuario=nombre_usuario)
