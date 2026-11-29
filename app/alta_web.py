"""Alta de clientes en la web de Folder Castellón (público, sin login).

- El cliente pone su CIF/DNI. Si ya es cliente en Odoo (cualquier empresa del grupo):
  · si ya tiene usuario con ese email → que entre con sus datos;
  · si no → puede «Solicitar acceso»: queda pendiente en el panel y al aprobarla se le da acceso unido
    a su ficha de siempre (como «otra dirección»), con su histórico como favoritos.
- Si el CIF no existe: se crea la empresa y su acceso al momento, y Odoo le manda el email para poner contraseña.
Se publica solo la ruta /alta (Tailscale Funnel) con la dirección alta.foldercastellon.com.
"""
import html
import json
import re
import sqlite3
import threading
import time

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse

WEB_LOGIN = "https://www.foldercastellon.com/web/login"
T = [1, 2, 3, 4, 5]
RX_EMAIL = re.compile(r"[^@\s;,/]+@[^@\s;,/]+\.[A-Za-z]{2,}")
LETRAS_DNI = "TRWAGMYFPDXBNJZSQVHLCKE"
SOLO_PEDIDOS = "Zona VIP: solo pedidos"   # etiqueta del contacto: entra a pedir pero no ve facturas ni pendientes


def cif_limpio(v):
    v = re.sub(r"[\s.\-/]", "", (v or "").upper())
    if v.startswith("ES") and len(v) > 9:
        v = v[2:]
    return v


def cif_valido(v):
    """DNI, NIE o CIF español (formato y letra de control del DNI/NIE)."""
    if re.fullmatch(r"\d{8}[A-Z]", v):
        return LETRAS_DNI[int(v[:8]) % 23] == v[8]
    if re.fullmatch(r"[XYZ]\d{7}[A-Z]", v):
        n = int("XYZ".index(v[0]).__str__() + v[1:8])
        return LETRAS_DNI[n % 23] == v[8]
    return bool(re.fullmatch(r"[ABCDEFGHJNPQRSUVW]\d{7}[0-9A-J]", v))


def setup(app, *, data_dir, odoo, current_user, es_admin, grupo_portal, volcar_favoritos, etiqueta):
    db_f = data_dir / "altas_web.db"
    lock = threading.Lock()
    intentos = {}

    def con():
        c = sqlite3.connect(db_f, timeout=15)
        c.row_factory = sqlite3.Row
        c.execute("""CREATE TABLE IF NOT EXISTS altas (id INTEGER PRIMARY KEY AUTOINCREMENT, cuando REAL, tipo TEXT,
                     estado TEXT, empresa TEXT, cif TEXT, persona TEXT, email TEXT, telefono TEXT, partner_id INTEGER,
                     cliente TEXT, nota TEXT, resuelta REAL, usuario TEXT)""")
        return c

    def solo_admin(request):
        if not es_admin(current_user(request)):
            raise HTTPException(403, "Solo administrador")

    def frenar(request):
        ip = request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (request.client.host if request.client else "?")
        ahora = time.time()
        lst = [t for t in intentos.get(ip, []) if ahora - t < 3600]
        if len(lst) >= 8:
            raise HTTPException(429, "Demasiados intentos. Prueba más tarde o escríbenos a pedidos@foldercastellon.es")
        lst.append(ahora)
        intentos[ip] = lst

    def buscar_cif(cif):
        ps = odoo.search_read("res.partner", ["|", ("vat", "=ilike", cif), ("vat", "=ilike", "ES" + cif)],
                              ["commercial_partner_id", "name"], T, limit=5)
        return ps[0]["commercial_partner_id"] if ps else None

    def datos(b):
        d = {k: (b.get(k) or "").strip()[:120] for k in ("empresa", "cif", "persona", "email", "telefono")}
        d["funcion"] = "compras" if b.get("funcion") == "compras" else "admin"
        d["cif"] = cif_limpio(d["cif"])
        d["email"] = d["email"].lower()
        if (b.get("web") or "").strip():          # campo trampa para robots
            raise HTTPException(400, "No se pudo enviar")
        if not cif_valido(d["cif"]):
            raise HTTPException(400, "El CIF o DNI no es correcto. Revísalo, por favor.")
        if not RX_EMAIL.fullmatch(d["email"]):
            raise HTTPException(400, "El email no es correcto.")
        if not d["persona"]:
            raise HTTPException(400, "Pon tu nombre, por favor.")
        return d

    def usuario_de(email):
        u = odoo.search_read("res.users", [("login", "=ilike", email), ("active", "in", [True, False])], ["partner_id"], T, limit=1)
        return u[0] if u else None

    def crear_acceso(pid, email, nombre):
        portal, campo = grupo_portal()
        # sin no_reset_password: Odoo le manda el email para poner su contraseña
        odoo.call("res.users", "create", [1], vals_list=[{"name": nombre, "login": email, "partner_id": pid, "company_id": 1,
                                                           "company_ids": [[6, 0, [1]]], campo: [[6, 0, [portal]]]}])

    def persona_en(emp, d):
        """La persona dentro de la empresa, como «otra dirección» (si cambia su dirección en la web no toca la fiscal)."""
        ya = odoo.search_read("res.partner", [("parent_id", "=", emp), ("email", "=ilike", d["email"])], ["id"], T, limit=1)
        if ya:
            if d.get("funcion") == "compras":
                odoo.call("res.partner", "write", T, ids=[ya[0]["id"]], vals={"category_id": [[4, etiqueta(SOLO_PEDIDOS)]]})
            return ya[0]["id"]
        v = {"parent_id": emp, "type": "other", "name": d["persona"], "email": d["email"], "phone": d["telefono"] or False}
        if d.get("funcion") == "compras":
            v["category_id"] = [[4, etiqueta(SOLO_PEDIDOS)]]
        r = odoo.call("res.partner", "create", [1], vals_list=[v])
        return r[0] if isinstance(r, list) else r

    GENERICOS = {"gmail.com", "hotmail.com", "hotmail.es", "outlook.com", "outlook.es", "yahoo.com", "yahoo.es", "icloud.com",
                 "live.com", "msn.com", "telefonica.net", "terra.es", "me.com", "protonmail.com", "gmx.com", "gmx.es"}

    def email_de_la_casa(emp, email):
        """El email ya está en la ficha (empresa o contactos), o es del mismo dominio propio (no gmail…) que algún email de la ficha."""
        ems = {(p.get("email") or "").strip().lower() for p in odoo.search_read("res.partner", [("id", "child_of", emp)], ["email"], T, limit=500)}
        ems.discard("")
        if email in ems:
            return True
        dom = email.split("@")[-1]
        return dom not in GENERICOS and any(e.split("@")[-1] == dom for e in ems)

    def guardar(d, tipo, estado, partner=None, nota=""):
        with lock, con() as c:
            cur = c.execute("INSERT INTO altas (cuando, tipo, estado, empresa, cif, persona, email, telefono, partner_id, cliente, nota) "
                            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                            (time.time(), tipo, estado, d["empresa"], d["cif"], d["persona"], d["email"], d["telefono"],
                             partner[0] if partner else None, partner[1] if partner else None, nota))
            return cur.lastrowid

    # ---------------- páginas públicas ----------------
    @app.get("/alta", response_class=HTMLResponse)
    def alta_pagina():
        return HTMLResponse(PAGINA.replace("{LOGIN}", WEB_LOGIN))

    @app.post("/alta/comprobar")
    async def alta_comprobar(request: Request):
        """Paso 1: ¿ese CIF ya es cliente? Si no lo es, se crea la cuenta al momento."""
        frenar(request)
        d = datos(await request.json())
        try:
            cli = buscar_cif(d["cif"])
            u = usuario_de(d["email"])
        except Exception:
            raise HTTPException(503, "Ahora mismo no podemos comprobarlo. Inténtalo en un rato o escríbenos a pedidos@foldercastellon.es")
        if u:
            return {"estado": "ya_usuario", "login": WEB_LOGIN}
        if cli:
            return {"estado": "existe", "cliente": cli[1], "login": WEB_LOGIN}
        if not d["empresa"]:
            raise HTTPException(400, "Pon el nombre de la empresa (o tu nombre si eres particular).")
        try:
            es_emp = not re.fullmatch(r"(\d{8}|[XYZ]\d{7})[A-Z]", d["cif"])
            r = odoo.call("res.partner", "create", [1], vals_list=[{"name": d["empresa"], "is_company": es_emp, "vat": "ES" + d["cif"],
                                                                     "email": d["email"], "phone": d["telefono"] or False, "customer_rank": 1,
                                                                     "country_id": 68}])
            emp = r[0] if isinstance(r, list) else r
            pid = persona_en(emp, d) if es_emp else emp
            crear_acceso(pid, d["email"], d["persona"])
            try:
                odoo.call("res.partner", "write", T, ids=[emp], vals={"category_id": [[4, etiqueta("WEB")]]})
            except Exception:
                pass
            guardar(d, "nuevo", "creada", [emp, d["empresa"]])
        except Exception as e:
            guardar(d, "nuevo", "pendiente", None, "No se pudo crear solo: " + str(e)[:200])
            return {"estado": "pendiente"}
        return {"estado": "creada"}

    @app.post("/alta/solicitar")
    async def alta_solicitar(request: Request):
        """Paso 2 (cliente que ya existe): pide que le demos acceso unido a su ficha."""
        frenar(request)
        d = datos(await request.json())
        cli = buscar_cif(d["cif"])
        if not cli:
            raise HTTPException(400, "No encontramos ese CIF. Vuelve atrás y date de alta.")
        # automático si el email es de la casa: ya está en su ficha o es del mismo dominio de empresa que sus contactos
        casa = email_de_la_casa(cli[0], d["email"])
        if True:   # Juan: acceso 100 % automático; si el email no es de su ficha queda marcado para echarle un ojo
            try:
                pid = persona_en(cli[0], d)
                crear_acceso(pid, d["email"], d["persona"])
                try:
                    odoo.call("res.partner", "write", T, ids=[cli[0]], vals={"category_id": [[4, etiqueta("WEB")]]})
                except Exception:
                    pass
                nota = ""
                try:
                    f = volcar_favoritos(pid)
                    nota = f"{f['en_web']} artículos de su histórico cargados"
                except Exception:
                    pass
                guardar(d, "existente", "aprobada", cli, ("Acceso automático. " if casa else "⚠️ Acceso automático con un email que NO estaba en su ficha: revisar. ") + nota)
                return {"estado": "creada"}
            except Exception as e:
                guardar(d, "existente", "pendiente", cli, "No se pudo dar solo: " + str(e)[:200])
                return {"estado": "solicitada"}
        with con() as c:
            ya = c.execute("SELECT id FROM altas WHERE cif=? AND email=? AND estado='pendiente'", (d["cif"], d["email"])).fetchone()
        if not ya:
            guardar(d, "existente", "pendiente", cli, "Email que no está en su ficha: revisar antes de dar acceso")
        return {"estado": "solicitada"}

    # ---------------- panel (administrador) ----------------
    @app.get("/api/web/altas")
    def altas_lista(request: Request, todas: int = 0):
        solo_admin(request)
        with con() as c:
            q = "SELECT * FROM altas " + ("" if todas else "WHERE estado='pendiente' OR cuando>? ") + "ORDER BY cuando DESC LIMIT 200"
            rows = c.execute(q, () if todas else (time.time() - 7 * 86400,)).fetchall()
        return [dict(r) for r in rows]

    @app.post("/api/web/altas/{aid}")
    async def altas_resolver(aid: int, request: Request):
        """{accion: aprobar|rechazar, partner_id?}: aprobar da el acceso unido a su ficha y le carga su histórico."""
        solo_admin(request)
        u = current_user(request)
        b = await request.json()
        with con() as c:
            a = c.execute("SELECT * FROM altas WHERE id=?", (aid,)).fetchone()
        if not a or a["estado"] != "pendiente":
            raise HTTPException(400, "Esa solicitud ya no está pendiente")
        a = dict(a)
        nota = ""
        if b.get("accion") == "aprobar":
            emp = int(b.get("partner_id") or a["partner_id"] or 0)
            if not emp:
                raise HTTPException(400, "Elige primero de qué cliente es")
            if usuario_de(a["email"]):
                raise HTTPException(400, "Ese email ya tiene usuario en la web")
            pid = persona_en(emp, a)
            crear_acceso(pid, a["email"], a["persona"])
            try:
                odoo.call("res.partner", "write", T, ids=[emp], vals={"category_id": [[4, etiqueta("WEB")]]})
            except Exception:
                pass
            try:
                f = volcar_favoritos(pid)
                nota = f"{f['en_web']} artículos de su histórico cargados como favoritos"
            except Exception as e:
                nota = "no se pudo volcar el histórico: " + str(e)[:100]
            estado = "aprobada"
        else:
            estado = "rechazada"
        with lock, con() as c:
            c.execute("UPDATE altas SET estado=?, resuelta=?, usuario=?, nota=TRIM(COALESCE(nota,'') || ' ' || ?) WHERE id=?",
                      (estado, time.time(), u, nota, aid))
        return {"ok": True, "estado": estado, "nota": nota}


PAGINA = """<!doctype html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Alta de cliente · Folder Castellón</title>
<style>
:root{--n:#f39200;--m:#6a2c8e;--f:#f6f3f8;--t:#222}
*{box-sizing:border-box}body{margin:0;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:var(--f);color:var(--t)}
header{background:var(--m);color:#fff;padding:18px 16px;text-align:center}header b{color:var(--n)}
main{max-width:460px;margin:24px auto;padding:0 16px}
.c{background:#fff;border-radius:14px;padding:22px;box-shadow:0 2px 12px #0001}
h1{font-size:20px;margin:0 0 6px}p{line-height:1.45}
label{display:block;font-size:14px;margin:12px 0 4px;font-weight:600}
input{width:100%;padding:11px 12px;border:1px solid #ccc;border-radius:9px;font-size:16px}
.tr{position:absolute;left:-5000px}
button,.b{display:block;width:100%;margin-top:18px;padding:13px;border:0;border-radius:10px;background:var(--n);color:#fff;font-size:16px;font-weight:700;cursor:pointer;text-align:center;text-decoration:none}
.b2{background:var(--m)}.err{color:#c0392b;margin-top:10px}.ok{background:#eef7ee;border-radius:10px;padding:14px}
small{color:#666}footer{text-align:center;font-size:13px;color:#777;margin:22px 0}
</style></head><body>
<header><div style="font-size:22px;font-weight:800">Folder <b>Castellón</b></div><div>Alta de clientes en la web</div></header>
<main><div class="c" id="caja">
<h1>Date de alta</h1><p><small>Con tu cuenta podrás hacer pedidos online y ver tus pedidos y facturas.</small></p>
<form id="f" autocomplete="on">
<label>CIF o DNI</label><input name="cif" required placeholder="B12345678">
<label>Empresa <small>(o tu nombre si eres particular)</small></label><input name="empresa" autocomplete="organization">
<label>Tu nombre</label><input name="persona" required autocomplete="name">
<label>Email</label><input name="email" type="email" required autocomplete="email">
<label>Teléfono</label><input name="telefono" type="tel" autocomplete="tel">
<label>¿Qué vas a hacer en la web?</label>
<select name="funcion" style="width:100%;padding:11px 12px;border:1px solid #ccc;border-radius:9px;font-size:16px;background:#fff">
<option value="admin">Pedidos y facturas (administración / gerencia)</option>
<option value="compras">Solo hacer pedidos (compras)</option></select>
<small>Cada persona de tu empresa puede tener su propio acceso con su email.</small>
<input class="tr" name="web" tabindex="-1" autocomplete="off">
<button>Continuar</button><div class="err" id="e"></div>
</form></div>
<footer>¿Dudas? WhatsApp 673 10 96 93 · pedidos@foldercastellon.es</footer></main>
<script>
const f=document.getElementById('f'),E=document.getElementById('e'),C=document.getElementById('caja');let D=null;
async function post(u,d){const r=await fetch(u,{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(d)});
 const j=await r.json().catch(()=>({}));if(!r.ok)throw new Error(j.detail||'No se pudo enviar');return j}
function pinta(h){C.innerHTML=h}
f.onsubmit=async ev=>{ev.preventDefault();E.textContent='';D=Object.fromEntries(new FormData(f));
 const bt=f.querySelector('button');bt.disabled=true;bt.textContent='Comprobando…';
 try{const r=await post('/alta/comprobar',D);
  if(r.estado==='ya_usuario')pinta(`<h1>Ya tienes cuenta</h1><p>Ese email ya tiene acceso a la web. Entra con tus datos; si no recuerdas la contraseña, pulsa «Restablecer contraseña».</p><a class="b" href="${r.login}">Entrar en la web</a>`);
  else if(r.estado==='existe')pinta(`<h1>Ya eres cliente de Folder Castellón</h1><p>Tenemos dado de alta ese CIF. Si ya tienes usuario, entra con tus datos. Si no, pide acceso y te lo activamos en breve con tus datos y tus artículos habituales.</p><a class="b b2" href="${r.login}">Ya tengo usuario: entrar</a><button id="sol">Solicitar acceso</button><div class="err" id="e2"></div>`),
   document.getElementById('sol').onclick=async ev2=>{ev2.target.disabled=true;try{const rs=await post('/alta/solicitar',D);if(rs.estado==='creada'){pinta(`<div class="ok"><h1>¡Acceso activado!</h1><p>Te hemos enviado un email a <b>${D.email.replace(/</g,'')}</b> para que pongas tu contraseña. Después entra con tu email y verás tus artículos habituales.</p></div><a class="b" href="${'{LOGIN}'}">Ir a entrar</a>`);return}pinta(`<div class="ok"><h1>¡Solicitud enviada!</h1><p>Te activaremos el acceso lo antes posible y te llegará un email a <b>${D.email.replace(/</g,'')}</b> para poner tu contraseña.</p></div>`)}catch(x){document.getElementById('e2').textContent=x.message;ev2.target.disabled=false}};
  else if(r.estado==='creada')pinta(`<div class="ok"><h1>¡Cuenta creada!</h1><p>Te hemos enviado un email a <b>${D.email.replace(/</g,'')}</b> para que pongas tu contraseña. Después ya puedes entrar y hacer tus pedidos.</p></div><a class="b" href="https://www.foldercastellon.com">Ir a la web</a>`);
  else pinta(`<div class="ok"><h1>¡Recibido!</h1><p>Hemos recibido tus datos y te activamos la cuenta en breve. Te llegará un email para poner tu contraseña.</p></div>`);
 }catch(x){E.textContent=x.message;bt.disabled=false;bt.textContent='Continuar'}};
</script></body></html>"""
