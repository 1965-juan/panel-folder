"""Factoría Creativa: área de clientes de imprenta (INGRAF CASTELLON), separada de Folder.

- El cliente entra con un código que le llega al email de su ficha (o de un contacto de su empresa) en Odoo.
- Ve SUS artículos: los que INGRAF le ha facturado, con una muestra en baja resolución (con marca de agua) que sube Juan,
  y su precio: escalados que pone Juan o, si no hay, el último precio facturado.
- Pide eligiendo dirección de entrega y su referencia (ORD del Grupo Gimeno). Entra en Odoo como presupuesto de INGRAF
  y a Juan le llega el aviso por Telegram.
Público solo /fc (la sesión es otra clave: nunca da acceso al panel).
"""
import base64
import html as _html
import json
import os
import random
import re
import sqlite3
import threading
import time

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, Response

INGRAF = 5
T = [1, 2, 3, 4, 5]
DESDE_DIAS = 730          # artículos facturados en los últimos 2 años
MARCA = "Factoría Creativa"


def setup(app, *, odoo, data_dir, current_user, es_admin):
    lock = threading.Lock()
    dbf = os.path.join(str(data_dir), "factoria.db")
    mdir = os.path.join(str(data_dir), "factoria_muestras")
    os.makedirs(mdir, exist_ok=True)
    cache, intentos, codigos = {}, {}, {}

    def con():
        c = sqlite3.connect(dbf, timeout=15)
        c.row_factory = sqlite3.Row
        c.execute("CREATE TABLE IF NOT EXISTS art (com INTEGER, product_id INTEGER, oculto INTEGER DEFAULT 0, nombre TEXT, PRIMARY KEY (com, product_id))")
        c.execute("CREATE TABLE IF NOT EXISTS tramo (com INTEGER, product_id INTEGER, desde REAL, precio REAL)")
        c.execute("CREATE TABLE IF NOT EXISTS muestra (product_id INTEGER PRIMARY KEY, archivo TEXT, cuando REAL)")
        c.execute("CREATE TABLE IF NOT EXISTS cliente (com INTEGER PRIMARY KEY, bloqueado INTEGER DEFAULT 0)")
        c.execute("CREATE TABLE IF NOT EXISTS actividad (id INTEGER PRIMARY KEY AUTOINCREMENT, cuando REAL, tipo TEXT, com INTEGER, empresa TEXT, persona TEXT, detalle TEXT)")
        return c

    def apuntar(tipo, s=None, detalle=""):
        try:
            with con() as c:
                c.execute("INSERT INTO actividad (cuando,tipo,com,empresa,persona,detalle) VALUES (?,?,?,?,?,?)",
                          (time.time(), tipo, (s or {}).get("com") or 0, (s or {}).get("empresa") or "", (s or {}).get("nombre") or "", detalle))
        except Exception:
            pass

    def cacheado(k, seg, fn):
        v = cache.get(k)
        if v and time.time() - v[0] < seg:
            return v[1]
        r = fn()
        cache[k] = (time.time(), r)
        return r

    def frenar(request, clave, maxi=10):
        ip = request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (request.client.host if request.client else "?")
        k, ahora = f"{clave}:{ip}", time.time()
        lst = [t for t in intentos.get(k, []) if ahora - t < 900]
        if len(lst) >= maxi:
            raise HTTPException(429, "Demasiados intentos. Espera unos minutos.")
        intentos[k] = lst + [ahora]

    def solo_admin(request):
        if not es_admin(current_user(request)):
            raise HTTPException(403, "Solo administrador")

    # ---------------- clientes de INGRAF ----------------
    def clientes():
        """{com: nombre} de las empresas a las que INGRAF ha facturado (sin nuestras propias empresas)."""
        def load():
            desde = time.strftime("%Y-%m-%d", time.localtime(time.time() - DESDE_DIAS * 86400))
            fs = odoo.search_read("account.move", [("company_id", "=", INGRAF), ("move_type", "=", "out_invoice"), ("state", "=", "posted"),
                                                   ("invoice_date", ">=", desde)], ["commercial_partner_id", "amount_untaxed"], [INGRAF], limit=20000)
            propias = {c["partner_id"][0] for c in odoo.search_read("res.company", [], ["partner_id"], T)}
            out = {}
            for f in fs:
                cp = f.get("commercial_partner_id")
                if cp and cp[0] not in propias:
                    o = out.setdefault(cp[0], {"nombre": cp[1], "total": 0, "facturas": 0})
                    o["total"] += f["amount_untaxed"] or 0
                    o["facturas"] += 1
            return out
        return cacheado("clientes", 1800, load)

    def bloqueados():
        with con() as c:
            return {r[0] for r in c.execute("SELECT com FROM cliente WHERE bloqueado=1").fetchall()}

    def articulos(com, todos=False):
        """Lo que INGRAF le ha facturado a ese cliente, con último precio, y lo que Juan haya ajustado (oculto, nombre, escalados)."""
        def load():
            desde = time.strftime("%Y-%m-%d", time.localtime(time.time() - DESDE_DIAS * 86400))
            ls = odoo.search_read("account.move.line", [("company_id", "=", INGRAF), ("move_id.move_type", "=", "out_invoice"), ("move_id.state", "=", "posted"),
                                                        ("move_id.commercial_partner_id", "=", com), ("display_type", "=", "product"), ("product_id", "!=", False),
                                                        ("date", ">=", desde)],
                                  ["product_id", "name", "quantity", "price_unit", "discount", "date"], [INGRAF], limit=5000, order="date asc, id asc")
            by = {}
            for l in ls:
                p = by.setdefault(l["product_id"][0], {"id": l["product_id"][0], "articulo": l["product_id"][1], "veces": 0})
                p["veces"] += 1
                q = l["quantity"] or 0
                p.update({"fecha": l["date"], "ult_cant": q, "precio": round((l["price_unit"] or 0) * (1 - (l["discount"] or 0) / 100), 4),
                          "desc": (l["name"] or "").strip()})
            if by:
                for pr in odoo.search_read("product.product", [("id", "in", list(by))], ["default_code", "name", "uom_id"], T, limit=5000):
                    by[pr["id"]].update({"ref": pr.get("default_code") or "", "nombre_odoo": pr["name"], "ud": (pr.get("uom_id") or [0, "ud."])[1]})
            return by
        by = cacheado(f"art:{com}", 900, load)
        with con() as c:
            aj = {r["product_id"]: dict(r) for r in c.execute("SELECT * FROM art WHERE com=?", (com,)).fetchall()}
            tr = {}
            for r in c.execute("SELECT product_id, desde, precio FROM tramo WHERE com=? ORDER BY desde", (com,)).fetchall():
                tr.setdefault(r["product_id"], []).append([r["desde"], r["precio"]])
            mu = {r["product_id"]: r["cuando"] for r in c.execute("SELECT product_id, cuando FROM muestra").fetchall()}
        out = []
        for pid, p in by.items():
            a = aj.get(pid, {})
            if a.get("oculto") and not todos:
                continue
            nombre = a.get("nombre") or p.get("nombre_odoo") or p["articulo"]
            # la descripción de la factura sin repetir el nombre ni la referencia
            n0 = (p.get("nombre_odoo") or "").strip().lower()
            desc = "\n".join(x for x in (p["desc"] or "").splitlines()
                             if x.strip() and not x.strip().startswith("[") and x.strip().lower() not in (n0, nombre.strip().lower()))
            out.append({"id": pid, "ref": p.get("ref", ""), "nombre": nombre, "desc": desc,
                        "ud": p.get("ud", "ud."), "ult_fecha": p["fecha"], "ult_cant": p["ult_cant"], "veces": p["veces"],
                        "precios": tr.get(pid) or [[1, p["precio"]]], "escalado": bool(tr.get(pid)), "ult_precio": p["precio"],
                        "muestra": int(mu[pid]) if pid in mu else 0, "oculto": bool(a.get("oculto"))})
        return sorted(out, key=lambda x: (-x["veces"], x["nombre"]))

    def precio_para(a, q):
        p = a["precios"][0][1]
        for d, pr in a["precios"]:
            if q >= d:
                p = pr
        return p

    def direcciones(com):
        ps = odoo.search_read("res.partner", ["|", ("id", "=", com), "&", ("parent_id", "child_of", com), ("type", "=", "delivery")],
                              ["name", "street", "city", "zip", "type", "parent_id"], T, limit=200)
        out = []
        for p in sorted(ps, key=lambda x: (x["id"] != com, x["name"] or "")):
            nom = p["name"] or ""
            if p["id"] != com and p.get("parent_id") and nom.startswith(p["parent_id"][1]):
                nom = nom[len(p["parent_id"][1]):].strip(" ,-")
            out.append({"id": p["id"], "nombre": ("Dirección principal" if p["id"] == com else nom) or "Entrega",
                        "dir": ", ".join(x for x in [p.get("street") or "", p.get("zip") or "", p.get("city") or ""] if x)})
        return out

    # ---------------- sesión del cliente ----------------
    def yo(request):
        s = request.session.get("fc")
        if not s or time.time() - s.get("t", 0) > 30 * 86400:
            raise HTTPException(401, "Entra con tu email")
        return s

    def buscar_persona(email):
        """Contacto de Odoo con ese email cuya empresa sea cliente de INGRAF (y no esté bloqueada)."""
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-zA-Z]{2,}", email or ""):
            return None
        cs, bl = clientes(), bloqueados()
        for p in odoo.search_read("res.partner", [("email", "=ilike", email)], ["name", "commercial_partner_id"], T, limit=20):
            com = p["commercial_partner_id"][0]
            if com in cs and com not in bl:
                return {"partner": p["id"], "com": com, "nombre": p["name"], "empresa": cs[com]["nombre"], "email": email.lower()}
        return None

    @app.post("/fc/api/codigo")
    async def fc_codigo(request: Request):
        frenar(request, "fc_codigo", 5)
        b = await request.json()
        email = (b.get("email") or "").strip().lower()
        p = buscar_persona(email)
        if p:
            c = f"{random.SystemRandom().randint(0, 999999):06d}"
            with lock:
                codigos[email] = (c, time.time() + 600, 0, p)
            cuerpo = (f'<div style="font-family:Arial,sans-serif;font-size:15px;color:#222"><p>Hola {_html.escape(p["nombre"])},</p>'
                      f'<p>Tu código para entrar en el <b>área de clientes de {MARCA}</b> es:</p>'
                      f'<p style="font-size:30px;font-weight:bold;letter-spacing:5px;color:#e4572e">{c}</p>'
                      f'<p>Caduca en 10 minutos. Si no lo has pedido tú, ignora este correo.</p><p>— {MARCA}</p></div>')
            m = odoo.call("mail.mail", "create", [INGRAF], vals_list=[{"subject": f"{MARCA} · tu código de acceso: {c}", "email_to": email,
                                                                        "email_from": f"{MARCA} <info@foldercastellon.es>", "reply_to": "info@foldercastellon.es",
                                                                        "body_html": cuerpo, "auto_delete": True}])
            try:
                odoo.call("mail.mail", "send", [INGRAF], ids=[m[0] if isinstance(m, list) else m])
            except Exception:
                pass
        return {"ok": True}   # igual exista o no: no damos pistas de quién es cliente

    @app.post("/fc/api/entrar")
    async def fc_entrar(request: Request):
        frenar(request, "fc_entrar", 8)
        b = await request.json()
        email = (b.get("email") or "").strip().lower()
        c = re.sub(r"\D", "", b.get("codigo") or "")
        with lock:
            g = codigos.get(email)
            if not g or time.time() > g[1] or g[2] >= 5:
                raise HTTPException(401, "Código caducado. Pide otro.")
            if c != g[0]:
                codigos[email] = (g[0], g[1], g[2] + 1, g[3])
                raise HTTPException(401, "Código incorrecto")
            codigos.pop(email, None)
        s = dict(g[3], t=time.time())
        request.session["fc"] = s
        apuntar("entrada", s)
        return {"ok": True, "nombre": s["nombre"], "empresa": s["empresa"]}

    @app.post("/fc/api/salir")
    def fc_salir(request: Request):
        request.session.pop("fc", None)
        return {"ok": True}

    @app.get("/fc/api/yo")
    def fc_yo(request: Request):
        s = yo(request)
        return {"nombre": s["nombre"], "empresa": s["empresa"], "prueba": bool(s.get("prueba"))}

    @app.get("/fc/api/articulos")
    def fc_articulos(request: Request):
        s = yo(request)
        return articulos(s["com"])

    @app.get("/fc/api/direcciones")
    def fc_direcciones(request: Request):
        s = yo(request)
        return cacheado(f"dir:{s['com']}", 1800, lambda: direcciones(s["com"]))

    @app.get("/fc/api/muestra/{pid}.jpg")
    def fc_muestra(pid: int, request: Request):
        s = request.session.get("fc")
        admin = False
        try:
            admin = es_admin(current_user(request))
        except Exception:
            pass
        if not admin:
            if not s:
                raise HTTPException(401)
            if pid not in {a["id"] for a in articulos(s["com"])}:
                raise HTTPException(404)
        f = os.path.join(mdir, f"{int(pid)}.jpg")
        if not os.path.exists(f):
            raise HTTPException(404)
        with open(f, "rb") as fh:
            return Response(fh.read(), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})

    @app.get("/fc/api/pedidos")
    def fc_pedidos(request: Request):
        s = yo(request)
        ps = odoo.search_read("sale.order", [("company_id", "=", INGRAF), ("partner_id", "child_of", s["com"]), ("state", "!=", "cancel")],
                              ["name", "date_order", "state", "amount_untaxed", "client_order_ref", "delivery_status", "invoice_status", "origin"],
                              [INGRAF], limit=60, order="date_order desc")
        est = lambda p: ("recibido, lo estamos revisando" if p["state"] in ("draft", "sent") else
                         "entregado" if p.get("delivery_status") == "full" or p.get("invoice_status") == "invoiced" else "en preparación")
        return [{"ref": p["name"], "fecha": (p["date_order"] or "")[:10], "su_ref": p.get("client_order_ref") or "", "base": p["amount_untaxed"],
                 "estado": est(p), "web": (p.get("origin") or "").startswith("Web " + MARCA)} for p in ps]

    @app.post("/fc/api/pedido")
    async def fc_pedido(request: Request):
        s = yo(request)
        frenar(request, "fc_pedido", 15)
        b = await request.json()
        arts = {a["id"]: a for a in articulos(s["com"])}
        lineas = []
        for l in (b.get("lineas") or [])[:150]:
            try:
                pid, q = int(l["id"]), float(l["cantidad"])
            except Exception:
                continue
            if pid in arts and q > 0:
                lineas.append((arts[pid], q, (l.get("nota") or "").strip()[:300]))
        if not lineas:
            raise HTTPException(400, "El pedido está vacío")
        dirs = {d["id"]: d for d in direcciones(s["com"])}
        envio = int(b.get("direccion") or s["com"])
        if envio not in dirs:
            raise HTTPException(400, "Elige una dirección de entrega")
        su_ref = (b.get("referencia") or "").strip()[:60]
        nota = (b.get("comentario") or "").strip()[:1500]
        if s.get("prueba"):
            return {"ok": True, "pedido": "PRUEBA (no se ha creado nada)", "prueba": True}

        def run():
            ol = [[0, 0, {"product_id": a["id"], "product_uom_qty": q, "price_unit": precio_para(a, q), "discount": 0,
                          "name": a["nombre"] + (f"\n{a['desc']}" if a["desc"] else "") + (f"\n{n}" if n else "")}] for a, q, n in lineas]
            texto = f"Pedido web {MARCA} de {s['nombre']} ({s['email']})." + (f"\nComentario: {nota}" if nota else "")
            ol.append([0, 0, {"display_type": "line_note", "name": texto}])
            vals = {"partner_id": s["com"], "partner_shipping_id": envio, "company_id": INGRAF, "client_order_ref": su_ref,
                    "origin": f"Web {MARCA}", "order_line": ol}
            sid = odoo.call("sale.order", "create", [INGRAF], vals_list=[vals])
            sid = sid[0] if isinstance(sid, list) else sid
            so = odoo.search_read("sale.order", [("id", "=", sid)], ["name", "amount_untaxed"], [INGRAF])[0]
            apuntar("pedido", s, f"{so['name']} · {len(lineas)} artículo(s) · {so['amount_untaxed']:.2f} €")
            if getattr(app.state, "tg_aviso", None):
                app.state.tg_aviso(f"🎨 {MARCA}: pedido web {so['name']} de {s['empresa']} ({s['nombre']})\n" +
                                   "\n".join(f"• {q:g} × {a['nombre']}" for a, q, _ in lineas[:15]) +
                                   f"\nEntrega: {dirs[envio]['nombre']}" + (f"\nSu ref.: {su_ref}" if su_ref else "") +
                                   f"\nBase: {so['amount_untaxed']:.2f} € · está como presupuesto en Odoo (INGRAF)")
            try:   # acuse al cliente
                filas = "".join(f"<tr><td>{q:g}</td><td>{_html.escape(a['nombre'])}</td></tr>" for a, q, _ in lineas)
                cuerpo = (f'<div style="font-family:Arial,sans-serif;font-size:14px;color:#222"><p>Hola {_html.escape(s["nombre"])},</p>'
                          f'<p>Hemos recibido tu pedido <b>{so["name"]}</b>{" (ref. " + _html.escape(su_ref) + ")" if su_ref else ""}. Lo revisamos y te confirmamos plazo.</p>'
                          f'<table cellpadding="4" style="border-collapse:collapse">{filas}</table>'
                          f'<p>Entrega: {_html.escape(dirs[envio]["nombre"])}</p><p>Gracias,<br><b>{MARCA}</b></p></div>')
                m = odoo.call("mail.mail", "create", [INGRAF], vals_list=[{"subject": f"{MARCA} · pedido recibido {so['name']}", "email_to": s["email"],
                                                                            "email_from": f"{MARCA} <info@foldercastellon.es>", "reply_to": "info@foldercastellon.es",
                                                                            "body_html": cuerpo, "auto_delete": False, "model": "sale.order", "res_id": sid}])
                odoo.call("mail.mail", "send", [INGRAF], ids=[m[0] if isinstance(m, list) else m])
            except Exception as e:
                print("[factoria] acuse", e, flush=True)
            return {"ok": True, "pedido": so["name"]}
        try:
            return run()
        except HTTPException:
            raise
        except Exception as e:
            print("[factoria] pedido", e, flush=True)
            raise HTTPException(502, "No se ha podido enviar el pedido ahora mismo. Inténtalo en un rato o escríbenos.")

    # ---------------- página ----------------
    @app.get("/fc", response_class=HTMLResponse)
    @app.get("/fc/", response_class=HTMLResponse)
    def fc_pagina():
        with open(os.path.join(os.path.dirname(__file__), "static", "factoria.html"), encoding="utf-8") as f:
            return HTMLResponse(f.read(), headers={"Cache-Control": "no-cache"})

    # ---------------- gestión (panel, solo administrador) ----------------
    @app.get("/api/fc/clientes")
    def adm_clientes(request: Request):
        solo_admin(request)
        cs, bl = clientes(), bloqueados()
        with con() as c:
            ult = {r[0]: r[1] for r in c.execute("SELECT com, MAX(cuando) FROM actividad WHERE tipo='entrada' GROUP BY com").fetchall()}
        return sorted([{"com": k, "nombre": v["nombre"], "total": round(v["total"], 2), "facturas": v["facturas"], "bloqueado": k in bl,
                        "ultima_entrada": ult.get(k)} for k, v in cs.items()], key=lambda x: -x["total"])

    @app.get("/api/fc/articulos")
    def adm_articulos(request: Request, com: int):
        solo_admin(request)
        return articulos(com, todos=True)

    @app.post("/api/fc/articulo")
    async def adm_articulo(request: Request):
        """{com, product_id, oculto?, nombre?, tramos?: [[desde, precio], …] ([] = quitar escalado)}"""
        solo_admin(request)
        b = await request.json()
        com, pid = int(b["com"]), int(b["product_id"])
        with lock, con() as c:
            c.execute("INSERT OR IGNORE INTO art (com, product_id) VALUES (?,?)", (com, pid))
            if "oculto" in b:
                c.execute("UPDATE art SET oculto=? WHERE com=? AND product_id=?", (1 if b["oculto"] else 0, com, pid))
            if "nombre" in b:
                c.execute("UPDATE art SET nombre=? WHERE com=? AND product_id=?", ((b["nombre"] or "").strip()[:200] or None, com, pid))
            if "tramos" in b:
                c.execute("DELETE FROM tramo WHERE com=? AND product_id=?", (com, pid))
                ts = sorted({float(d): float(p) for d, p in (b["tramos"] or []) if float(d) > 0 and float(p) >= 0}.items())
                c.executemany("INSERT INTO tramo (com, product_id, desde, precio) VALUES (?,?,?,?)", [(com, pid, d, p) for d, p in ts])
        return {"ok": True}

    @app.post("/api/fc/muestra")
    async def adm_muestra(request: Request):
        """{product_id, jpg: base64} — la imagen ya viene reducida y con marca de agua desde el navegador. jpg vacío = quitarla."""
        solo_admin(request)
        b = await request.json()
        pid = int(b["product_id"])
        f = os.path.join(mdir, f"{pid}.jpg")
        if not b.get("jpg"):
            with lock, con() as c:
                c.execute("DELETE FROM muestra WHERE product_id=?", (pid,))
            if os.path.exists(f):
                os.remove(f)
            return {"ok": True}
        data = base64.b64decode(re.sub(r"^data:image/\w+;base64,", "", b["jpg"]))
        if len(data) > 400_000 or data[:2] != b"\xff\xd8":
            raise HTTPException(400, "La muestra tiene que ser una imagen JPG pequeña")
        with open(f, "wb") as fh:
            fh.write(data)
        with lock, con() as c:
            c.execute("INSERT OR REPLACE INTO muestra (product_id, archivo, cuando) VALUES (?,?,?)", (pid, f"{pid}.jpg", time.time()))
        return {"ok": True}

    @app.post("/api/fc/bloquear")
    async def adm_bloquear(request: Request):
        solo_admin(request)
        b = await request.json()
        with lock, con() as c:
            c.execute("INSERT OR REPLACE INTO cliente (com, bloqueado) VALUES (?,?)", (int(b["com"]), 1 if b.get("bloqueado") else 0))
        return {"ok": True}

    @app.post("/api/fc/ver_como")
    async def adm_ver_como(request: Request):
        """El administrador entra en el área de clientes como ese cliente para probar (los pedidos no se crean)."""
        solo_admin(request)
        b = await request.json()
        com = int(b["com"])
        cs = clientes()
        if com not in cs:
            raise HTTPException(404, "No es cliente de INGRAF")
        request.session["fc"] = {"partner": com, "com": com, "nombre": "Juan (prueba)", "empresa": cs[com]["nombre"], "email": "",
                                 "t": time.time(), "prueba": True}
        return {"ok": True}

    # ---------------- limpieza del catálogo de imprenta (pantalla «Artículos imprenta») ----------------
    def con_ia():
        c = con()
        c.execute("CREATE TABLE IF NOT EXISTS ia_marca (product_id INTEGER PRIMARY KEY, accion TEXT, destino INTEGER, precio_prov REAL, proveedor TEXT, nota TEXT, cuando REAL)")
        return c

    def catalogo_imprenta():
        """Artículos de imprenta: referencia IMPT…, más todo lo que INGRAF ha vendido o comprado y lo que es solo de INGRAF."""
        def load():
            imp = odoo.search_read("product.product", [("default_code", "=ilike", "IMPT%")], ["id"], T, limit=5000)
            ls = odoo.search_read("account.move.line", [("company_id", "=", INGRAF), ("move_id.move_type", "in", ["out_invoice", "out_refund"]),
                                                        ("move_id.state", "=", "posted"), ("display_type", "=", "product"), ("product_id", "!=", False)],
                                  ["product_id", "quantity", "price_subtotal", "date", "move_id"], [INGRAF], limit=50000)
            fac = {f["id"]: (f.get("commercial_partner_id") or [0, "?"])[1] for f in odoo.search_read(
                "account.move", [("id", "in", list({l["move_id"][0] for l in ls}))], ["commercial_partner_id"], [INGRAF], limit=50000)} if ls else {}
            pl = odoo.search_read("purchase.order.line", [("company_id", "=", INGRAF), ("order_id.state", "in", ["purchase", "done"]), ("product_id", "!=", False)],
                                  ["product_id", "price_unit", "discount", "date_order", "partner_id"], [INGRAF], limit=50000, order="date_order desc")
            c5 = odoo.search_read("product.product", [("company_id", "=", INGRAF)], ["id"], T, limit=5000)
            ids = list({p["id"] for p in imp} | {l["product_id"][0] for l in ls} | {l["product_id"][0] for l in pl} | {p["id"] for p in c5})
            ps = odoo.search_read("product.product", [("id", "in", ids)], ["default_code", "name", "standard_price", "lst_price", "uom_id", "product_tmpl_id",
                                                                         "company_id", "active", "categ_id"], T, limit=5000) if ids else []
            sup = odoo.search_read("product.supplierinfo", [("product_tmpl_id", "in", list({p["product_tmpl_id"][0] for p in ps}))],
                                   ["product_tmpl_id", "partner_id", "price", "product_code"], T, limit=20000, order="sequence, id") if ps else []
            ven, com_, ult = {}, {}, {}
            for l in ls:
                pid = l["product_id"][0]
                v = ven.setdefault(pid, {"veces": 0, "uds": 0.0, "imp": 0.0})
                v["veces"] += 1
                v["uds"] += l["quantity"] or 0
                v["imp"] += l["price_subtotal"] or 0
                cl = fac.get(l["move_id"][0], "?")
                com_.setdefault(pid, {})[cl] = com_.setdefault(pid, {}).get(cl, 0) + (l["price_subtotal"] or 0)
                if (l["quantity"] or 0) > 0 and (pid not in ult or l["date"] > ult[pid][0]):
                    ult[pid] = (l["date"], round((l["price_subtotal"] or 0) / l["quantity"], 4))
            ucomp = {}
            for l in pl:
                ucomp.setdefault(l["product_id"][0], f'{l["partner_id"][1]} · {l["price_unit"] * (1 - (l["discount"] or 0) / 100):.4f} ({(l["date_order"] or "")[:10]})')
            sp = {}
            for s in sup:
                sp.setdefault(s["product_tmpl_id"][0], []).append(s["partner_id"][1] + (f' {s["price"]:g}' if s["price"] else ""))
            out = []
            for p in ps:
                v, ref = ven.get(p["id"], {"veces": 0, "uds": 0, "imp": 0}), p.get("default_code") or ""
                cs = sorted(com_.get(p["id"], {}).items(), key=lambda x: -x[1])
                out.append({"id": p["id"], "ref": ref, "nombre": p["name"], "ud": (p.get("uom_id") or [0, ""])[1],
                            "grupo": "IMPT" if ref.upper().startswith("IMPT") else ("Sin ref." if not ref else "Otra ref."),
                            "coste": round(p["standard_price"] or 0, 4), "pvp": round(p["lst_price"] or 0, 4),
                            "proveedores": " | ".join(sp.get(p["product_tmpl_id"][0], [])[:3]), "ult_compra": ucomp.get(p["id"], ""),
                            "veces": v["veces"], "uds": round(v["uds"], 2), "imp": round(v["imp"], 2),
                            "ult_venta": ult.get(p["id"], ("", ""))[0], "ult_precio": ult.get(p["id"], ("", ""))[1],
                            "ncli": len(cs), "clientes": " | ".join(c for c, _ in cs[:3]), "activo": p["active"],
                            "solo_ingraf": bool(p.get("company_id") and p["company_id"][0] == INGRAF)})
            return sorted(out, key=lambda x: -x["imp"])
        return cacheado("cat_imprenta", 600, load)

    @app.get("/api/fc/imprenta")
    def adm_imprenta(request: Request, recargar: int = 0):
        solo_admin(request)
        if recargar:
            cache.pop("cat_imprenta", None)
        rows = catalogo_imprenta()
        with con_ia() as c:
            m = {r["product_id"]: dict(r) for r in c.execute("SELECT * FROM ia_marca").fetchall()}
        for r in rows:
            r["marca"] = m.get(r["id"])
        return rows

    @app.post("/api/fc/imprenta/marcar")
    async def adm_imprenta_marcar(request: Request):
        """{ids: [..], accion: mantener|unificar|eliminar|revisar|'' , destino?, precio_prov?, proveedor?, nota?} — solo apunta, no toca Odoo."""
        solo_admin(request)
        b = await request.json()
        ids = [int(i) for i in (b.get("ids") or [b.get("product_id")]) if i]
        with lock, con_ia() as c:
            for pid in ids:
                old = c.execute("SELECT * FROM ia_marca WHERE product_id=?", (pid,)).fetchone()
                d = dict(old) if old else {"product_id": pid, "accion": None, "destino": None, "precio_prov": None, "proveedor": None, "nota": None}
                for k in ("accion", "destino", "precio_prov", "proveedor", "nota"):
                    if k in b:
                        d[k] = b[k] if b[k] not in ("", None) else None
                if d["accion"] != "unificar":
                    d["destino"] = None
                if not any(d[k] for k in ("accion", "precio_prov", "proveedor", "nota")):
                    c.execute("DELETE FROM ia_marca WHERE product_id=?", (pid,))
                else:
                    c.execute("INSERT OR REPLACE INTO ia_marca (product_id, accion, destino, precio_prov, proveedor, nota, cuando) VALUES (?,?,?,?,?,?,?)",
                              (pid, d["accion"], d["destino"], d["precio_prov"], d["proveedor"], d["nota"], time.time()))
        return {"ok": True, "n": len(ids)}

    @app.get("/api/fc/actividad")
    def adm_actividad(request: Request, dias: int = 30):
        solo_admin(request)
        with con() as c:
            return [dict(r) for r in c.execute("SELECT * FROM actividad WHERE cuando>? ORDER BY cuando DESC LIMIT 300", (time.time() - dias * 86400,)).fetchall()]
