"""Zona VIP: portal de clientes de Folder Castellón (público por https, solo la ruta /vip).

- Entrar con las MISMAS claves de la web (se comprueban contra Odoo) o con un código por email.
- El cliente ve lo suyo de TODAS las empresas del grupo (fichas unidas por CIF): pedidos, albaranes y facturas con PDF.
- Pide con sus artículos habituales o pinchando en el catálogo interactivo; el pedido entra en DISTRIPLUS (empresa 1)
  como pedido web, y al facturar se decide la empresa.
Nunca da acceso al panel: la sesión VIP es otra clave de sesión y por internet solo se publica /vip.
"""
import html as _html
import json
import os
import random
import sqlite3
import re
import threading
import time

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, Response

T = [1, 2, 3, 4, 5]
EMPRESA_PEDIDOS = 1          # Distriplus
WEB_ID = 1
TARIFA_GENERAL = 16          # «Folder Castellón»
WEB = "https://www.foldercastellon.com"


def setup(app, *, odoo, data_dir, current_user=None, es_admin=None):
    lock = threading.Lock()
    act_f = os.path.join(str(data_dir), "vip_actividad.db")

    def act_con():
        c = sqlite3.connect(act_f, timeout=15)
        c.row_factory = sqlite3.Row
        c.execute("""CREATE TABLE IF NOT EXISTS actividad (id INTEGER PRIMARY KEY AUTOINCREMENT, cuando REAL, tipo TEXT,
                     empresa TEXT, persona TEXT, login TEXT, detalle TEXT)""")
        return c

    def apuntar(tipo, empresa="", persona="", login="", detalle=""):
        """Deja rastro para el panel: entradas, pedidos y visitas al vídeo."""
        try:
            with act_con() as c:
                c.execute("INSERT INTO actividad (cuando,tipo,empresa,persona,login,detalle) VALUES (?,?,?,?,?,?)",
                          (time.time(), tipo, empresa or "", persona or "", login or "", detalle or ""))
        except Exception:
            pass
    cache = {}
    intentos = {}
    codigos = {}
    cli = httpx.Client(timeout=30, follow_redirects=True)

    # ---------------- utilidades ----------------
    def frenar(request, clave, maxi=10):
        ip = request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (request.client.host if request.client else "?")
        k = f"{clave}:{ip}"
        ahora = time.time()
        lst = [t for t in intentos.get(k, []) if ahora - t < 900]
        if len(lst) >= maxi:
            raise HTTPException(429, "Demasiados intentos. Espera unos minutos.")
        lst.append(ahora)
        intentos[k] = lst

    def cacheado(k, seg, fn):
        v = cache.get(k)
        if v and time.time() - v[0] < seg:
            return v[1]
        r = fn()
        cache[k] = (time.time(), r)
        return r

    def yo(request):
        s = request.session.get("vip")
        if not s or time.time() - s.get("t", 0) > 30 * 86400:
            raise HTTPException(401, "Entra con tu usuario")
        return s

    def empresas_de(partner_id):
        """Todas las fichas de empresa del cliente en el grupo (mismo CIF)."""
        p = odoo.search_read("res.partner", [("id", "=", partner_id)], ["commercial_partner_id"], T)
        com = p[0]["commercial_partner_id"][0]
        c = odoo.search_read("res.partner", [("id", "=", com)], ["name", "vat"], T)[0]
        coms = {com}
        if c.get("vat"):
            v = re.sub(r"^ES", "", c["vat"].upper().replace(" ", ""))
            for o in odoo.search_read("res.partner", ["|", ("vat", "=ilike", v), ("vat", "=ilike", "ES" + v), ("is_company", "=", True)],
                                      ["commercial_partner_id"], T, limit=20):
                coms.add(o["commercial_partner_id"][0])
        return sorted(coms), c["name"], com

    def abrir_sesion(request, login):
        u = odoo.search_read("res.users", [("login", "=ilike", login)], ["partner_id", "name"], T, limit=1)
        if not u:
            raise HTTPException(401, "No encontramos ese usuario")
        coms, nombre_emp, com = empresas_de(u[0]["partner_id"][0])
        tags = odoo.search_read("res.partner", [("id", "=", u[0]["partner_id"][0])], ["category_id"], T)[0].get("category_id") or []
        nombres = {t["name"] for t in odoo.search_read("res.partner.category", [("id", "in", tags)], ["name"], T)} if tags else set()
        facturas = "Zona VIP: solo pedidos" not in nombres
        request.session["vip"] = {"partner": u[0]["partner_id"][0], "com": com, "coms": coms, "nombre": u[0]["name"],
                                  "empresa": nombre_emp, "login": login.lower(), "t": time.time(), "facturas": facturas}
        apuntar("entrada", nombre_emp, u[0]["name"], login.lower(), "" if facturas else "solo pedidos")
        return {"ok": True, "nombre": u[0]["name"], "empresa": nombre_emp}

    def es_mio(s, partner_field_id):
        p = odoo.search_read("res.partner", [("id", "=", partner_field_id)], ["commercial_partner_id"], T)
        return bool(p) and p[0]["commercial_partner_id"][0] in s["coms"]

    # ---------------- precios orientativos de su tarifa ----------------
    def tarifa_de(com):
        try:
            p = odoo.search_read("res.partner", [("id", "=", com)], ["property_product_pricelist"], [EMPRESA_PEDIDOS])
            if p and p[0].get("property_product_pricelist"):
                return p[0]["property_product_pricelist"][0]
        except Exception:
            pass
        return TARIFA_GENERAL

    def tramos(pricelist, prods):
        """{product_id: [[desde, precio], …]} con los precios fijos de su tarifa (o la general) y el PVP si no hay."""
        tm = list({p["product_tmpl_id"][0] for p in prods if p.get("product_tmpl_id")})
        ids = [p["id"] for p in prods]
        out = {}
        for pl in ([pricelist, TARIFA_GENERAL] if pricelist != TARIFA_GENERAL else [TARIFA_GENERAL]):
            its = odoo.search_read("product.pricelist.item", [("pricelist_id", "=", pl), ("compute_price", "=", "fixed"),
                                                               "|", ("product_tmpl_id", "in", tm), ("product_id", "in", ids)],
                                   ["product_tmpl_id", "product_id", "min_quantity", "fixed_price"], T, limit=20000) if (tm or ids) else []
            by_t, by_v = {}, {}
            for it in its:
                par = [max(1, int(it.get("min_quantity") or 0) or 1), round(it.get("fixed_price") or 0, 4)]
                if it.get("product_id"):
                    by_v.setdefault(it["product_id"][0], []).append(par)
                elif it.get("product_tmpl_id"):
                    by_t.setdefault(it["product_tmpl_id"][0], []).append(par)
            for p in prods:
                if p["id"] in out:
                    continue
                t = by_v.get(p["id"]) or by_t.get((p.get("product_tmpl_id") or [0])[0])
                if t:
                    t = sorted({x[0]: x for x in t}.values())
                    if t[0][0] > 1:
                        t = [[1, round(p.get("lst_price") or 0, 4)]] + t
                    out[p["id"]] = t
        for p in prods:
            out.setdefault(p["id"], [[1, round(p.get("lst_price") or 0, 4)]])
        return out

    def fichas(s, prods):
        tr = tramos(tarifa_de(s["com"]), prods)
        return [{"id": p["id"], "ref": p.get("default_code") or "", "nombre": p.get("name") or "",
                 "tmpl": (p.get("product_tmpl_id") or [0])[0], "precios": tr[p["id"]]} for p in prods]

    # ---------------- catálogo interactivo (el de la web) ----------------
    def catalogo():
        def load():
            # la web monta el catálogo con JS a partir de estos datos (los mismos que usa el visor de la web)
            h = cli.get(WEB + "/catalogo").text
            g = lambda k, d: (re.search(k + r'="([^"]+)"', h) or [None, d])[1]
            cat_json = g("data-catalog-json", "/catalogo67/catalog.json")
            base = g("data-pages-base", "/catalogo67/pages/")
            refmap = g("data-refmap-url", "/catalogo/refmap.json")
            c = cli.get(WEB + cat_json).json()
            try:
                rm = cli.get(WEB + refmap).json()
            except Exception:
                rm = {}
            pags = []
            for p in c.get("pages") or []:
                hs = []
                for x in p.get("hotspots") or []:
                    ref = str(x.get("ref") or "")
                    m = re.search(r"-(\d+)$", rm.get(ref, "") or "")
                    hs.append({"tmpl": int(m.group(1)) if m else 0, "ref": ref,
                               "l": round(x["x"] * 100, 3), "t": round(x["y"] * 100, 3), "w": round(x["w"] * 100, 3), "h": round(x["h"] * 100, 3)})
                pags.append({"img": f"{WEB}{base}p{int(p['n']):02d}.webp", "hs": hs})
            m = re.search(r'href="(/catalogo\d+/[^"]+\.pdf)"', h)
            return {"paginas": pags, "pdf": WEB + m.group(1) if m else ""}
        return cacheado("catalogo", 6 * 3600, load)

    # ---------------- páginas ----------------
    @app.get("/vip", response_class=HTMLResponse)
    @app.get("/vip/", response_class=HTMLResponse)
    def vip_pagina():
        return HTMLResponse(PAGINA)

    # ---------------- vídeo de presentación (público, para el correo a clientes) ----------------
    MEDIA = os.path.join(os.path.dirname(__file__), "media")

    @app.get("/vip/video", response_class=HTMLResponse)
    @app.get("/vip/video/", response_class=HTMLResponse)
    def vip_video_pagina(request: Request):
        ua = request.headers.get("user-agent", "")
        if not re.search(r"bot|crawl|spider|preview|GoogleImageProxy|Brevo|sendinblue", ua, re.I):
            apuntar("video", detalle="móvil" if re.search(r"Mobile|Android|iPhone", ua) else "ordenador")
        return HTMLResponse(PAGINA_VIDEO)

    @app.get("/api/vip/actividad")
    def vip_actividad(request: Request, dias: int = 14):
        if not (current_user and es_admin and es_admin(current_user(request))):
            raise HTTPException(403, "Solo administrador")
        with act_con() as c:
            rows = [dict(r) for r in c.execute("SELECT * FROM actividad WHERE cuando>? ORDER BY cuando DESC LIMIT 300",
                                                (time.time() - dias * 86400,)).fetchall()]
        return rows

    @app.get("/vip/video.mp4")
    def vip_video_mp4():
        from fastapi.responses import FileResponse
        return FileResponse(os.path.join(MEDIA, "video_vip.mp4"), media_type="video/mp4",
                            headers={"Cache-Control": "public, max-age=86400"})

    @app.get("/vip/video.jpg")
    @app.get("/vip/video_poster.jpg")
    def vip_video_img(request: Request):
        from fastapi.responses import FileResponse
        f = "video_vip_poster.jpg" if "poster" in request.url.path else "video_vip.jpg"
        return FileResponse(os.path.join(MEDIA, f), media_type="image/jpeg",
                            headers={"Cache-Control": "public, max-age=86400"})

    @app.post("/vip/api/entrar")
    async def vip_entrar(request: Request):
        frenar(request, "entrar", 8)
        b = await request.json()
        login = (b.get("email") or "").strip().lower()
        pw = b.get("password") or ""
        if not login or not pw:
            raise HTTPException(400, "Pon tu email y tu contraseña")
        try:
            r = cli.post(odoo.url + "/web/session/authenticate", json={"jsonrpc": "2.0", "method": "call",
                                                                        "params": {"db": odoo.db, "login": login, "password": pw}})
            j = r.json()
        except Exception:
            raise HTTPException(503, "Ahora no podemos comprobar tu contraseña. Prueba a entrar con un código por email.")
        if not (j.get("result") or {}).get("uid"):
            raise HTTPException(401, "Email o contraseña incorrectos")
        return abrir_sesion(request, login)

    @app.post("/vip/api/codigo")
    async def vip_codigo(request: Request):
        """Entrar sin contraseña: le mandamos un código de 6 cifras a su email (válido 10 minutos)."""
        frenar(request, "codigo", 5)
        b = await request.json()
        login = (b.get("email") or "").strip().lower()
        u = odoo.search_read("res.users", [("login", "=ilike", login)], ["partner_id", "name"], T, limit=1) if login else []
        if u:
            c = f"{random.SystemRandom().randint(0, 999999):06d}"
            with lock:
                codigos[login] = (c, time.time() + 600, 0)
            cuerpo = (f'<div style="font-family:Arial,sans-serif;font-size:15px"><p>Hola {_html.escape(u[0]["name"])},</p>'
                      f'<p>Tu código para entrar en la <b>Zona VIP de Folder Castellón</b> es:</p>'
                      f'<p style="font-size:28px;font-weight:bold;letter-spacing:4px;color:#6a2c8e">{c}</p>'
                      f'<p>Caduca en 10 minutos. Si no lo has pedido tú, ignora este correo.</p></div>')
            m = odoo.call("mail.mail", "create", [1], vals_list=[{"subject": f"Tu código de acceso: {c}", "email_to": login,
                                                                   "email_from": "Folder Castellón <info@foldercastellon.es>",
                                                                   "body_html": cuerpo, "auto_delete": True}])
            try:
                odoo.call("mail.mail", "send", [1], ids=[m[0] if isinstance(m, list) else m])
            except Exception:
                pass
        return {"ok": True}   # misma respuesta exista o no (no damos pistas de quién es cliente)

    @app.post("/vip/api/entrar_codigo")
    async def vip_entrar_codigo(request: Request):
        frenar(request, "entrar", 8)
        b = await request.json()
        login = (b.get("email") or "").strip().lower()
        c = re.sub(r"\D", "", b.get("codigo") or "")
        with lock:
            g = codigos.get(login)
            if not g or time.time() > g[1] or g[2] >= 5:
                raise HTTPException(401, "Código caducado. Pide otro.")
            if c != g[0]:
                codigos[login] = (g[0], g[1], g[2] + 1)
                raise HTTPException(401, "Código incorrecto")
            codigos.pop(login, None)
        return abrir_sesion(request, login)

    @app.post("/vip/api/salir")
    def vip_salir(request: Request):
        request.session.pop("vip", None)
        return {"ok": True}

    @app.get("/vip/api/yo")
    def vip_yo(request: Request):
        s = yo(request)
        return {"nombre": s["nombre"], "empresa": s["empresa"], "facturas": s.get("facturas", True)}

    @app.get("/vip/api/documentos")
    def vip_documentos(request: Request):
        s = yo(request)
        dom = [("partner_id", "child_of", s["coms"])]
        desde = time.strftime("%Y-%m-%d", time.localtime(time.time() - 400 * 86400))
        peds = odoo.search_read("sale.order", dom + [("state", "in", ["sale", "done", "sent"]), ("date_order", ">=", desde)],
                                ["name", "date_order", "state", "amount_total", "client_order_ref", "invoice_status", "delivery_status"],
                                T, limit=150, order="date_order desc")
        albs = odoo.search_read("stock.picking", dom + [("picking_type_code", "=", "outgoing"), ("state", "!=", "cancel"),
                                                        ("scheduled_date", ">=", desde)],
                                ["name", "scheduled_date", "date_done", "state", "origin"], T, limit=150, order="scheduled_date desc")
        facs = [] if not s.get("facturas", True) else odoo.search_read("account.move", dom + [("move_type", "in", ["out_invoice", "out_refund"]), ("state", "=", "posted"),
                                                       ("invoice_date", ">=", desde)],
                                ["name", "invoice_date", "invoice_date_due", "amount_total", "amount_residual", "payment_state", "move_type"],
                                T, limit=200, order="invoice_date desc")
        return {"ve_facturas": s.get("facturas", True), "pedidos": [{"id": p["id"], "ref": p["name"], "fecha": (p["date_order"] or "")[:10],
                             "estado": "presupuesto" if p["state"] == "sent" else ("servido" if p.get("delivery_status") == "full" else "en curso"),
                             "su_ref": p.get("client_order_ref") or "", "total": p["amount_total"]} for p in peds],
                "albaranes": [{"id": a["id"], "ref": a["name"], "fecha": (a.get("date_done") or a.get("scheduled_date") or "")[:10],
                               "estado": "entregado" if a["state"] == "done" else "preparando", "pedido": a.get("origin") or ""} for a in albs],
                "facturas": [{"id": f["id"], "ref": f["name"], "fecha": f.get("invoice_date") or "", "vence": f.get("invoice_date_due") or "",
                              "total": f["amount_total"] * (-1 if f["move_type"] == "out_refund" else 1),
                              "pendiente": f["amount_residual"] * (-1 if f["move_type"] == "out_refund" else 1),
                              "pagada": f.get("payment_state") in ("paid", "in_payment", "reversed")} for f in facs]}

    @app.get("/vip/api/pdf/{tipo}/{rid}")
    def vip_pdf(tipo: str, rid: int, request: Request):
        s = yo(request)
        modelo = {"factura": "account.move", "pedido": "sale.order"}.get(tipo)
        if tipo == "factura" and not s.get("facturas", True):
            raise HTTPException(403, "Tu usuario no tiene acceso a las facturas")
        if not modelo:
            raise HTTPException(404)
        r = odoo.search_read(modelo, [("id", "=", rid)], ["partner_id", "name"], T)
        if not r or not es_mio(s, r[0]["partner_id"][0]):
            raise HTTPException(404, "No encontrado")
        if modelo == "account.move":   # sin el PDF oficial sale «Factura proforma»
            from .odoo import pdf_oficial
            mc = odoo.search_read("account.move", [("id", "=", rid)], ["company_id"], T)
            if mc:
                pdf_oficial(odoo, rid, mc[0]["company_id"][0])
        url = odoo.call(modelo, "get_portal_url", T, ids=[rid], report_type="pdf", download=True)
        if isinstance(url, list):
            url = url[0]
        from .odoo import pdf_de
        r = cli.get(odoo.url + url)
        contenido = pdf_de(r.content) if r.status_code == 200 else None
        if not contenido:
            raise HTTPException(502, "No se pudo sacar el PDF ahora mismo")
        nombre = re.sub(r"[^\w\-]", "_", r[0]["name"]) + ".pdf"
        return Response(contenido, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{nombre}"'})

    @app.get("/vip/api/habituales")
    def vip_habituales(request: Request):
        s = yo(request)

        def load():
            desde = time.strftime("%Y-%m-%d", time.localtime(time.time() - 365 * 86400))
            veces, ult = {}, {}
            for l in odoo.search_read("sale.order.line", [("order_id.partner_id", "child_of", s["coms"]), ("order_id.state", "in", ["sale", "done"]),
                                                          ("order_id.date_order", ">=", desde), ("display_type", "=", False), ("product_id", "!=", False)],
                                      ["product_id", "product_uom_qty", "order_id"], T, limit=20000):
                pid = l["product_id"][0]
                veces[pid] = veces.get(pid, 0) + 1
                ult[pid] = max(ult.get(pid, 0), l["product_uom_qty"] or 0)
            try:
                for l in odoo.search_read("pos.order.line", [("order_id.partner_id", "child_of", s["coms"]), ("order_id.date_order", ">=", desde)],
                                          ["product_id", "qty"], T, limit=20000):
                    pid = l["product_id"][0]
                    veces[pid] = veces.get(pid, 0) + 1
                    ult[pid] = max(ult.get(pid, 0), l["qty"] or 0)
            except Exception:
                pass
            if not veces:
                return []
            prods = odoo.search_read("product.product", [("id", "in", list(veces)), ("sale_ok", "=", True), ("type", "!=", "service")],
                                     ["default_code", "name", "lst_price", "product_tmpl_id"], T, limit=2000)
            out = fichas(s, prods)
            for o in out:
                o["veces"] = veces.get(o["id"], 0)
                o["cantidad"] = max(1, int(ult.get(o["id"], 1) or 1))
            return sorted(out, key=lambda x: -x["veces"])[:300]
        return cacheado("hab:" + str(s["com"]), 1800, load)

    @app.get("/vip/api/catalogo")
    def vip_catalogo(request: Request):
        yo(request)
        return catalogo()

    @app.get("/vip/api/producto")
    def vip_producto(request: Request, tmpl: int = 0, ref: str = "", q: str = ""):
        s = yo(request)
        if q and len(q.strip()) >= 3:
            dom = [("sale_ok", "=", True), "|", ("default_code", "ilike", q.strip()), ("name", "ilike", q.strip())]
            prods = odoo.search_read("product.product", dom, ["default_code", "name", "lst_price", "product_tmpl_id"], T, limit=30)
        else:
            dom = [("product_tmpl_id", "=", tmpl)] if tmpl else [("default_code", "=", ref)]
            prods = odoo.search_read("product.product", dom + [("sale_ok", "=", True)], ["default_code", "name", "lst_price", "product_tmpl_id"], T, limit=10)
        return fichas(s, prods)

    @app.post("/vip/api/pedido")
    async def vip_pedido(request: Request):
        s = yo(request)
        frenar(request, "pedido", 20)
        b = await request.json()
        lineas = [(int(l["id"]), float(l["cantidad"])) for l in (b.get("lineas") or []) if float(l.get("cantidad") or 0) > 0][:200]
        if not lineas:
            raise HTTPException(400, "El pedido está vacío")
        ok = {p["id"] for p in odoo.search_read("product.product", [("id", "in", [x[0] for x in lineas]), ("sale_ok", "=", True)], ["id"], T, limit=500)}
        lineas = [x for x in lineas if x[0] in ok]
        if not lineas:
            raise HTTPException(400, "Esos artículos no están disponibles")
        nota = (b.get("nota") or "").strip()[:1000]
        su_ref = (b.get("su_ref") or "").strip()[:60]
        vals = {"partner_id": s["partner"], "company_id": EMPRESA_PEDIDOS, "website_id": WEB_ID,
                "client_order_ref": su_ref or "Zona VIP",
                "order_line": [[0, 0, {"product_id": pid, "product_uom_qty": q}] for pid, q in lineas]}
        if nota:
            vals["note"] = nota
        r = odoo.call("sale.order", "create", [EMPRESA_PEDIDOS], vals_list=[vals])
        so = r[0] if isinstance(r, list) else r
        try:
            odoo.call("sale.order", "action_confirm", [EMPRESA_PEDIDOS], ids=[so])
        except Exception:
            pass
        try:
            odoo.call("sale.order", "message_post", [EMPRESA_PEDIDOS], ids=[so],
                      body=f"Pedido hecho por {s['nombre']} ({s['login']}) desde la Zona VIP." + (f" Nota: {nota}" if nota else ""))
        except Exception:
            pass
        o = odoo.search_read("sale.order", [("id", "=", so)], ["name", "amount_untaxed", "amount_total"], [EMPRESA_PEDIDOS])[0]
        apuntar("pedido", s["empresa"], s["nombre"], s["login"], f'{o["name"]} · {o["amount_untaxed"]:.2f} € + IVA')
        return {"ref": o["name"], "base": o["amount_untaxed"], "total": o["amount_total"]}


PAGINA = r"""<!doctype html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Zona VIP · Folder Castellón</title>
<style>
:root{--n:#f39200;--m:#6a2c8e;--f:#f6f3f8;--t:#222;--g:#666}
*{box-sizing:border-box}body{margin:0;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:var(--f);color:var(--t)}
header{background:var(--m);color:#fff;padding:12px 16px;display:flex;align-items:center;gap:12px;flex-wrap:wrap}
header .lg{font-size:20px;font-weight:800}header .lg b{color:var(--n)}header .yo{margin-left:auto;font-size:14px;text-align:right}
nav{display:flex;gap:6px;padding:10px 16px;background:#fff;box-shadow:0 1px 6px #0001;position:sticky;top:0;z-index:5;overflow-x:auto}
nav button{border:0;background:#f1ebf5;color:var(--m);padding:10px 14px;border-radius:9px;font-weight:700;font-size:15px;cursor:pointer;white-space:nowrap}
nav button.on{background:var(--m);color:#fff}nav .car{margin-left:auto;background:var(--n);color:#fff}
main{max-width:1100px;margin:16px auto;padding:0 16px}
.c{background:#fff;border-radius:14px;padding:18px;box-shadow:0 2px 12px #0001;margin-bottom:16px}
h1{font-size:20px;margin:0 0 10px}h2{font-size:17px;margin:0 0 10px;color:var(--m)}
label{display:block;font-size:14px;margin:12px 0 4px;font-weight:600}
input,textarea{width:100%;padding:11px 12px;border:1px solid #ccc;border-radius:9px;font-size:16px;font-family:inherit}
.b{display:inline-block;border:0;border-radius:10px;background:var(--n);color:#fff;font-size:16px;font-weight:700;padding:12px 18px;cursor:pointer;text-decoration:none}
.b2{background:var(--m)}.bl{background:#fff;color:var(--m);border:1px solid var(--m)}.w{width:100%;margin-top:14px}
.err{color:#b3261e;margin-top:10px}.mut{color:var(--g);font-size:14px}
table{width:100%;border-collapse:collapse;font-size:14px}th,td{padding:9px 6px;border-bottom:1px solid #eee;text-align:left}
th{color:var(--g);font-weight:600}td.n,th.n{text-align:right;white-space:nowrap}.tw{overflow-x:auto}
.tag{display:inline-block;padding:2px 8px;border-radius:20px;font-size:12px;font-weight:700}
.ok{background:#e6f4ea;color:#1e6b34}.pe{background:#fff1dc;color:#8a5300}.cu{background:#eee;color:#444}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:12px}
.art{border:1px solid #eee;border-radius:12px;padding:10px;display:flex;flex-direction:column;gap:6px;background:#fff}
.art img{width:100%;height:120px;object-fit:contain;background:#fafafa;border-radius:8px}
.art .nm{font-size:14px;font-weight:600;min-height:38px}.art .pr{color:var(--m);font-weight:800}
.qty{display:flex;gap:6px;align-items:center}.qty input{width:80px;padding:8px;text-align:center}
.qty button{padding:9px 12px;font-size:14px}
.pag{position:relative;max-width:720px;margin:0 auto;background:#fff}.pag img{width:100%;display:block}
.hs{position:absolute;border:2px solid transparent;border-radius:4px;cursor:pointer;background:rgba(243,146,0,.08)}
.hs:hover,.hs:focus{border-color:var(--n);background:rgba(243,146,0,.22);outline:0}
.pnav{display:flex;gap:8px;justify-content:center;align-items:center;margin:10px 0}
.mod{position:fixed;inset:0;background:#0007;display:flex;align-items:center;justify-content:center;z-index:20;padding:16px}
.mod .c{max-width:440px;width:100%;margin:0}
.toast{position:fixed;bottom:18px;left:50%;transform:translateX(-50%);background:#222;color:#fff;padding:12px 18px;border-radius:10px;z-index:30;font-size:15px}
footer{text-align:center;color:var(--g);font-size:13px;margin:26px 0}
</style></head><body>
<header><div class="lg">Folder <b>Castellón</b> · Zona VIP</div><div class="yo" id="yo"></div></header>
<nav id="nav" hidden>
<button data-v="docs" class="on">Mis pedidos y facturas</button><button data-v="hab">Mis artículos</button>
<button data-v="cat">Catálogo</button><button data-v="car" class="car" id="bcar">🛒 Mi pedido (0)</button></nav>
<main id="m"></main>
<footer>¿Dudas? WhatsApp 673 10 96 93 · pedidos@foldercastellon.es</footer>
<script>
const $=s=>document.querySelector(s),M=$('#m');let YO=null,CAR={},CAT=null,PG=0,HAB=null,DOCS=null;
const eur=n=>(n||0).toLocaleString('es-ES',{style:'currency',currency:'EUR'});
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const fd=d=>d?d.slice(8,10)+'/'+d.slice(5,7)+'/'+d.slice(0,4):'';
try{CAR=JSON.parse(localStorage.getItem('vipcar')||'{}')}catch(e){CAR={}}
function guardaCar(){try{localStorage.setItem('vipcar',JSON.stringify(CAR))}catch(e){};const n=Object.keys(CAR).length;$('#bcar').textContent=`🛒 Mi pedido (${n})`}
function toast(t){const d=document.createElement('div');d.className='toast';d.textContent=t;document.body.appendChild(d);setTimeout(()=>d.remove(),2600)}
async function api(u,b){const r=await fetch(u,b?{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(b)}:{});
 const j=await r.json().catch(()=>({}));if(r.status===401&&!b){entrar();throw new Error('')}if(!r.ok)throw new Error(j.detail||'Error');return j}
function precio(a,q){let p=a.precios[0][1];for(const t of a.precios)if(q>=t[0])p=t[1];return p}
function img(t){return `https://www.foldercastellon.com/web/image/product.template/${t}/image_256`}

function entrar(msg){$('#nav').hidden=true;$('#yo').textContent='';
 M.innerHTML=`<div class="c" style="max-width:440px;margin:30px auto"><h1>Entra en tu Zona VIP</h1>
 <p class="mut">Con el mismo email y contraseña de la web www.foldercastellon.com.</p>
 <form id="f"><label>Email</label><input name="email" type="email" required autocomplete="email">
 <label>Contraseña</label><input name="password" type="password" required autocomplete="current-password">
 <button class="b w">Entrar</button><div class="err" id="e">${esc(msg||'')}</div></form>
 <p style="margin-top:16px"><a href="#" id="cod">Entrar con un código por email</a> · <a href="https://www.foldercastellon.com/web/reset_password">He olvidado mi contraseña</a></p>
 <p class="mut">¿Aún no tienes cuenta? <a href="https://alta.foldercastellon.com">Darme de alta</a></p></div>`;
 $('#f').onsubmit=async ev=>{ev.preventDefault();$('#e').textContent='';try{await api('/vip/api/entrar',Object.fromEntries(new FormData(ev.target)));inicio()}catch(x){$('#e').textContent=x.message}};
 $('#cod').onclick=ev=>{ev.preventDefault();codigo()}}
function codigo(){M.innerHTML=`<div class="c" style="max-width:440px;margin:30px auto"><h1>Entrar con código</h1>
 <form id="f1"><label>Tu email</label><input name="email" type="email" required><button class="b w">Enviarme el código</button></form>
 <form id="f2" hidden><p>Te hemos enviado un código de 6 cifras. Mira tu correo (y el spam).</p><label>Código</label><input name="codigo" inputmode="numeric" required>
 <button class="b w">Entrar</button></form><div class="err" id="e"></div><p><a href="#" id="vol">Volver</a></p></div>`;
 let em='';$('#vol').onclick=ev=>{ev.preventDefault();entrar()};
 $('#f1').onsubmit=async ev=>{ev.preventDefault();em=ev.target.email.value;try{await api('/vip/api/codigo',{email:em});ev.target.hidden=true;$('#f2').hidden=false}catch(x){$('#e').textContent=x.message}};
 $('#f2').onsubmit=async ev=>{ev.preventDefault();try{await api('/vip/api/entrar_codigo',{email:em,codigo:ev.target.codigo.value});inicio()}catch(x){$('#e').textContent=x.message}}}

async function inicio(){try{YO=await api('/vip/api/yo')}catch(e){return}
 $('#yo').innerHTML=`${esc(YO.nombre)}<br><small>${esc(YO.empresa)}</small> · <a href="#" id="sal" style="color:#fff">Salir</a>`;
 $('#sal').onclick=async ev=>{ev.preventDefault();await api('/vip/api/salir',{});entrar()};
 $('#nav').hidden=false;guardaCar();ver('docs')}
document.querySelectorAll('#nav button').forEach(b=>b.onclick=()=>ver(b.dataset.v));
function ver(v){document.querySelectorAll('#nav button').forEach(b=>b.classList.toggle('on',b.dataset.v===v));({docs,hab,cat,car})[v]()}

async function docs(){M.innerHTML='<div class="c">Cargando…</div>';try{DOCS=DOCS||await api('/vip/api/documentos')}catch(e){M.innerHTML=`<div class="c err">${esc(e.message)}</div>`;return}
 const d=DOCS,pend=d.facturas.filter(f=>!f.pagada).reduce((a,f)=>a+f.pendiente,0);
 M.innerHTML=(d.ve_facturas===false?'<div class="c"><h2>Facturas</h2><p class="mut">Tu usuario es de <b>compras</b>: haces pedidos, pero las facturas las ve administración de tu empresa.</p></div>':`<div class="c"><h2>Facturas</h2><p class="mut">${pend>0?'Pendiente de pago: <b>'+eur(pend)+'</b>':'Todo al día ✔'}</p><div class="tw"><table><tr><th>Factura</th><th>Fecha</th><th>Vence</th><th class="n">Total</th><th>Estado</th><th></th></tr>
 ${d.facturas.map(f=>`<tr><td>${esc(f.ref)}</td><td>${fd(f.fecha)}</td><td>${fd(f.vence)}</td><td class="n">${eur(f.total)}</td><td>${f.pagada?'<span class="tag ok">Pagada</span>':'<span class="tag pe">Pendiente '+eur(f.pendiente)+'</span>'}</td><td><a href="/vip/api/pdf/factura/${f.id}" target="_blank">PDF</a></td></tr>`).join('')||'<tr><td colspan="6" class="mut">Sin facturas</td></tr>'}</table></div></div>`)+`
 <div class="c"><h2>Pedidos</h2><div class="tw"><table><tr><th>Pedido</th><th>Fecha</th><th>Su referencia</th><th class="n">Total</th><th>Estado</th><th></th></tr>
 ${d.pedidos.map(p=>`<tr><td>${esc(p.ref)}</td><td>${fd(p.fecha)}</td><td>${esc(p.su_ref)}</td><td class="n">${eur(p.total)}</td><td><span class="tag ${p.estado==='servido'?'ok':p.estado==='presupuesto'?'cu':'pe'}">${p.estado}</span></td><td><a href="/vip/api/pdf/pedido/${p.id}" target="_blank">PDF</a></td></tr>`).join('')||'<tr><td colspan="6" class="mut">Sin pedidos</td></tr>'}</table></div></div>
 <div class="c"><h2>Albaranes</h2><div class="tw"><table><tr><th>Albarán</th><th>Fecha</th><th>Pedido</th><th>Estado</th></tr>
 ${d.albaranes.map(a=>`<tr><td>${esc(a.ref)}</td><td>${fd(a.fecha)}</td><td>${esc(a.pedido)}</td><td><span class="tag ${a.estado==='entregado'?'ok':'pe'}">${a.estado}</span></td></tr>`).join('')||'<tr><td colspan="4" class="mut">Sin albaranes</td></tr>'}</table></div></div>`}

function tarjeta(a,q){return `<div class="art"><img src="${img(a.tmpl)}" alt="" loading="lazy" onerror="this.style.visibility='hidden'">
 <div class="mut">Ref. ${esc(a.ref)}</div><div class="nm">${esc(a.nombre)}</div><div class="pr">${eur(precio(a,q))} <small class="mut">+IVA</small></div>
 ${a.precios.length>1?`<div class="mut" style="font-size:12px">${a.precios.map(t=>'desde '+t[0]+': '+eur(t[1])).join(' · ')}</div>`:''}
 <div class="qty"><input type="number" min="1" value="${q}" data-id="${a.id}"><button class="b" data-add="${a.id}">Añadir</button></div></div>`}
function engancha(lista){M.querySelectorAll('[data-add]').forEach(b=>b.onclick=()=>{const a=lista.find(x=>x.id==b.dataset.add);const q=+M.querySelector(`input[data-id="${a.id}"]`).value||1;
 CAR[a.id]={...a,cantidad:(CAR[a.id]?.cantidad||0)+q};guardaCar();toast('Añadido: '+a.nombre)})}
async function hab(){M.innerHTML='<div class="c">Cargando tus artículos…</div>';try{HAB=HAB||await api('/vip/api/habituales')}catch(e){M.innerHTML=`<div class="c err">${esc(e.message)}</div>`;return}
 M.innerHTML=`<div class="c"><h2>Mis artículos habituales</h2><p class="mut">Lo que has comprado en el último año. Precios orientativos de tu tarifa, sin IVA; el precio final sale en el pedido.</p>
 <input id="fil" placeholder="Buscar en mis artículos o por referencia…" style="margin-bottom:12px"><div class="grid" id="g"></div></div>`;
 const pinta=t=>{const L=HAB.filter(a=>!t||(a.nombre+' '+a.ref).toLowerCase().includes(t.toLowerCase()));$('#g').innerHTML=L.map(a=>tarjeta(a,a.cantidad)).join('')||'<p class="mut">Nada por aquí. Prueba en el catálogo o busca por referencia.</p>';engancha(L)};
 pinta('');let tt;$('#fil').oninput=e=>{clearTimeout(tt);tt=setTimeout(async()=>{const v=e.target.value.trim();pinta(v);
  if(v.length>=3&&!HAB.some(a=>(a.nombre+' '+a.ref).toLowerCase().includes(v.toLowerCase()))){const r=await api('/vip/api/producto?q='+encodeURIComponent(v));$('#g').innerHTML=r.map(a=>tarjeta(a,1)).join('')||'<p class="mut">No encontramos ese artículo.</p>';engancha(r)}},350)}}

async function cat(){M.innerHTML='<div class="c">Cargando catálogo…</div>';try{CAT=CAT||await api('/vip/api/catalogo')}catch(e){M.innerHTML=`<div class="c err">${esc(e.message)}</div>`;return}pagina()}
function pagina(){const p=CAT.paginas[PG];if(!p){M.innerHTML='<div class="c">Catálogo no disponible</div>';return}
 M.innerHTML=`<div class="c"><h2>Catálogo — pincha en un artículo para añadirlo</h2>
 <div class="pnav"><button class="b bl" id="ant">‹</button><span>Página ${PG+1} de ${CAT.paginas.length}</span><button class="b bl" id="sig">›</button>${CAT.pdf?` <a class="b bl" href="${CAT.pdf}" target="_blank">PDF</a>`:''}</div>
 <div class="pag"><img src="${p.img}" alt="Página ${PG+1}">${p.hs.map((h,i)=>`<button class="hs" data-i="${i}" aria-label="Artículo ${esc(h.ref)}" style="left:${h.l}%;top:${h.t}%;width:${h.w}%;height:${h.h}%"></button>`).join('')}</div>
 <div class="pnav"><button class="b bl" id="ant2">‹ Anterior</button><button class="b bl" id="sig2">Siguiente ›</button></div></div>`;
 const mv=d=>{PG=Math.max(0,Math.min(CAT.paginas.length-1,PG+d));pagina();window.scrollTo(0,0)};
 $('#ant').onclick=$('#ant2').onclick=()=>mv(-1);$('#sig').onclick=$('#sig2').onclick=()=>mv(1);
 M.querySelectorAll('.hs').forEach(b=>b.onclick=async()=>{const h=p.hs[b.dataset.i];let r=[];try{r=await api(`/vip/api/producto?tmpl=${h.tmpl}&ref=${encodeURIComponent(h.ref)}`)}catch(e){}
  if(!r.length)r=await api('/vip/api/producto?ref='+encodeURIComponent(h.ref)).catch(()=>[]);
  const md=document.createElement('div');md.className='mod';md.innerHTML=`<div class="c">${r.length?r.map(a=>tarjeta(a,1)).join(''):'<p>Este artículo no está disponible online. Pídenoslo por WhatsApp.</p>'}<button class="b bl w" id="cer">Cerrar</button></div>`;
  document.body.appendChild(md);md.onclick=e=>{if(e.target===md)md.remove()};md.querySelector('#cer').onclick=()=>md.remove();
  md.querySelectorAll('[data-add]').forEach(x=>x.onclick=()=>{const a=r.find(z=>z.id==x.dataset.add);const q=+md.querySelector(`input[data-id="${a.id}"]`).value||1;CAR[a.id]={...a,cantidad:(CAR[a.id]?.cantidad||0)+q};guardaCar();toast('Añadido: '+a.nombre);md.remove()})})}

function car(){const L=Object.values(CAR);
 if(!L.length){M.innerHTML='<div class="c"><h2>Mi pedido</h2><p>Aún no has añadido nada. Mira en <b>Mis artículos</b> o en el <b>Catálogo</b>.</p></div>';return}
 const tot=L.reduce((s,a)=>s+precio(a,a.cantidad)*a.cantidad,0);
 M.innerHTML=`<div class="c"><h2>Mi pedido</h2><div class="tw"><table><tr><th>Artículo</th><th class="n">Cantidad</th><th class="n">Precio</th><th class="n">Importe</th><th></th></tr>
 ${L.map(a=>`<tr><td>${esc(a.nombre)}<br><small class="mut">Ref. ${esc(a.ref)}</small></td><td class="n"><input type="number" min="1" value="${a.cantidad}" data-q="${a.id}" style="width:80px;padding:6px;text-align:center"></td>
 <td class="n">${eur(precio(a,a.cantidad))}</td><td class="n">${eur(precio(a,a.cantidad)*a.cantidad)}</td><td><button class="b bl" data-del="${a.id}" aria-label="Quitar">✕</button></td></tr>`).join('')}
 <tr><th colspan="3" class="n">Total aproximado (sin IVA)</th><th class="n">${eur(tot)}</th><th></th></tr></table></div>
 <label>Tu referencia de pedido (opcional)</label><input id="sref" maxlength="60" placeholder="Ej. nº de pedido de tu empresa">
 <label>Notas (opcional)</label><textarea id="nota" rows="3" placeholder="Algo que debamos saber: horario de entrega, persona de contacto…"></textarea>
 <button class="b w" id="env">Enviar pedido</button><div class="err" id="e"></div>
 <p class="mut">Los precios son orientativos; en el pedido se aplica tu tarifa. Se sirve y se paga como siempre, con tu forma de pago habitual.</p></div>`;
 M.querySelectorAll('[data-q]').forEach(i=>i.onchange=()=>{CAR[i.dataset.q].cantidad=Math.max(1,+i.value||1);guardaCar();car()});
 M.querySelectorAll('[data-del]').forEach(b=>b.onclick=()=>{delete CAR[b.dataset.del];guardaCar();car()});
 $('#env').onclick=async ev=>{ev.target.disabled=true;ev.target.textContent='Enviando…';
  try{const r=await api('/vip/api/pedido',{lineas:L.map(a=>({id:a.id,cantidad:a.cantidad})),nota:$('#nota').value,su_ref:$('#sref').value});
   CAR={};guardaCar();DOCS=null;
   M.innerHTML=`<div class="c" style="text-align:center;max-width:560px;margin:30px auto"><div style="font-size:48px">✅</div><h1>¡Pedido recibido!</h1>
   <p style="font-size:18px">Número de pedido: <b>${esc(r.ref)}</b></p><p>Importe: ${eur(r.base)} + IVA (${eur(r.total)} con IVA)</p>
   <p class="mut">Ya lo tenemos y lo preparamos. Lo verás en <b>Mis pedidos y facturas</b>.</p><button class="b" id="vd">Ver mis pedidos</button></div>`;
   $('#vd').onclick=()=>ver('docs')}catch(x){$('#e').textContent=x.message;ev.target.disabled=false;ev.target.textContent='Enviar pedido'}}}
inicio().catch(()=>{});
</script></body></html>"""


PAGINA_VIDEO = r"""<!doctype html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Tu Zona VIP · Folder Castellón</title>
<meta property="og:title" content="Tu nueva Zona VIP · Folder Castellón">
<meta property="og:image" content="https://tailscale.tail1c9933.ts.net/vip/video.jpg">
<style>
*{box-sizing:border-box}body{margin:0;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:#f6f3fa;color:#2b2140}
header{background:#4c1d70;color:#fff;padding:14px 18px;text-align:center;font-weight:700;font-size:20px}
header b{color:#f39200}
main{max-width:960px;margin:0 auto;padding:22px 16px 40px}
h1{color:#4c1d70;font-size:26px;margin:6px 0 4px;text-align:center}
p.s{text-align:center;margin:0 0 18px;color:#5b4f6e}
video{width:100%;border-radius:12px;background:#000;box-shadow:0 6px 24px rgba(76,29,112,.25)}
.bt{display:flex;flex-wrap:wrap;gap:12px;justify-content:center;margin:24px 0 10px}
.bt a{display:inline-block;padding:13px 22px;border-radius:999px;text-decoration:none;font-weight:700;font-size:16px}
.a1{background:#f39200;color:#fff}.a2{background:#4c1d70;color:#fff}.a3{background:#fff;color:#4c1d70;border:2px solid #4c1d70}
.c{text-align:center;color:#5b4f6e;font-size:15px;margin-top:22px;line-height:1.7}
.c a{color:#4c1d70;font-weight:700}.wa{color:#1f9d55!important}
footer{height:6px;background:#f39200}
</style></head><body>
<header>Folder <b>Castellón</b> · Zona VIP</header>
<main>
<h1>Tu nueva Zona VIP</h1>
<p class="s">Mira en 2 minutos cómo hacer tus pedidos de forma más fácil y rápida.</p>
<video controls playsinline preload="metadata" poster="/vip/video_poster.jpg"><source src="/vip/video.mp4" type="video/mp4"></video>
<div class="bt">
<a class="a1" href="https://vip.foldercastellon.com">⭐ Entrar en mi Zona VIP</a>
<a class="a2" href="https://alta.foldercastellon.com">🙋 Darme de alta</a>
<a class="a3" href="https://www.foldercastellon.com">Ir a la web</a>
</div>
<div class="c">¿Alguna duda? Escríbenos por <a class="wa" href="https://wa.me/34673109693">WhatsApp 673 10 96 93</a><br>
o a <a href="mailto:info@foldercastellon.es">info@foldercastellon.es</a></div>
</main><footer></footer></body></html>"""
