from pathlib import Path
import base64
"""GestProv ⇄ panel ⇄ Odoo (solo INGRAF).

GestProv (lucky-tanuki-5a3a81.netlify.app) es el portal donde Juan pide precio y trabajos a sus proveedores
de imprenta; los proveedores entran con su PIN y ponen allí el precio. Guarda todo en un único documento de
Firestore (proyecto gestprov-folder, documento gestprov/data): p = proveedores, ped = pedidos, m = mensajes.

Ciclo sin nada a mano (cada pedido de GestProv = UNA línea de un presupuesto/pedido de Odoo):
  1. Desde la línea del presupuesto en el panel → «Pedir precio a proveedor» crea el PED-xxx en GestProv.
  2. El proveedor pone el precio en GestProv.
  3. Sincronización (cada mañana al arrancar el día, o con el botón): el precio pasa al coste de la línea en Odoo.
  4. Pedido aceptado por el cliente → en GestProv «aceptado» + pedido de compra en INGRAF a ese proveedor.
  5. Entregado (GestProv o servido en el panel) → se recibe la compra en Odoo (albarán de compra).
  6. Compra facturada en Odoo → en GestProv «facturado».
GestProv se escribe leyendo y escribiendo con la marca de tiempo del documento (si alguien lo ha cambiado
mientras, se vuelve a leer), y solo se tocan los campos ped y m.
"""
import datetime as dt
import json
import re
import sqlite3
import threading
import time

import httpx
from fastapi import HTTPException, Request

URL = "https://firestore.googleapis.com/v1/projects/gestprov-folder/databases/(default)/documents/gestprov/data"
WEB = "https://lucky-tanuki-5a3a81.netlify.app/"
INGRAF = 5
T = [1, 2, 3, 4, 5]
ESTADOS = {"pending": "pendiente de precio", "quoted": "presupuestado", "accepted": "aceptado", "production": "en producción",
           "delivered": "entregado", "invoiced": "facturado", "overdue": "retrasado", "discarded": "descartado"}
# proveedores de GestProv → ficha de proveedor en Odoo (por nombre; se puede cambiar en gestprov_proveedores.json)
GENERICO_IMPRENTA = 219496          # TRABAJOS IMPRENTA
ALBARAN_DESDE = "2026-12-07"        # lo entregado antes ya se dio por cuadrado
MAPA_DEF = {"GRAFIC BOB": 7195, "PRINT ALCALANS": 9897, "DIGITAL AMAT": 20722, "ZAMIT": 11175}


# ---------- Firestore (valores con tipo) ----------
def _de(v):
    if v is None:
        return None
    k, x = next(iter(v.items()))
    if k == "mapValue":
        return {a: _de(b) for a, b in (x.get("fields") or {}).items()}
    if k == "arrayValue":
        return [_de(b) for b in x.get("values") or []]
    if k == "integerValue":
        return int(x)
    if k == "doubleValue":
        return float(x)
    if k == "nullValue":
        return None
    return x


def _a(v):
    if v is None:
        return {"nullValue": None}
    if isinstance(v, bool):
        return {"booleanValue": v}
    if isinstance(v, int):
        return {"integerValue": str(v)}
    if isinstance(v, float):
        return {"doubleValue": v}
    if isinstance(v, dict):
        return {"mapValue": {"fields": {k: _a(x) for k, x in v.items()}}}
    if isinstance(v, (list, tuple)):
        return {"arrayValue": {"values": [_a(x) for x in v]}}
    return {"stringValue": str(v)}


def setup(app, *, odoo, data_dir, current_user, es_admin):
    lock = threading.Lock()
    db_f = data_dir / "gestprov.db"
    mapa_f = data_dir / "gestprov_proveedores.json"
    ESTADO = {"ultima": "", "resumen": "", "error": ""}

    def con():
        c = sqlite3.connect(str(db_f), timeout=20)
        c.row_factory = sqlite3.Row
        c.execute("""CREATE TABLE IF NOT EXISTS enlaces (gp_id INTEGER PRIMARY KEY, ref TEXT, so_id INTEGER, so_name TEXT,
                     line_id INTEGER, company INTEGER, prov_gp INTEGER, estado TEXT, importe REAL, coste_puesto REAL,
                     po_id INTEGER, recibido INTEGER DEFAULT 0, facturado INTEGER DEFAULT 0, creado REAL, notas TEXT)""")
        c.execute("CREATE TABLE IF NOT EXISTS ya_pedidos (so_id INTEGER PRIMARY KEY, quien TEXT, cuando REAL)")
        c.execute("CREATE TABLE IF NOT EXISTS albaranes_gp (gp_id INTEGER PRIMARY KEY, ref TEXT, po_id INTEGER, po_name TEXT, cuando REAL)")
        return c

    def mapa():
        try:
            m = json.loads(mapa_f.read_text(encoding="utf-8"))
        except Exception:
            m = {}
        return {**MAPA_DEF, **m}

    # ---------- leer / escribir GestProv ----------
    def leer(campos=("p", "ped", "m")):
        q = "&".join(f"mask.fieldPaths={c}" for c in campos)
        r = httpx.get(f"{URL}?{q}", timeout=40)
        r.raise_for_status()
        j = r.json()
        return {k: _de(v) for k, v in (j.get("fields") or {}).items()}, j.get("updateTime")

    def escribir(cambio):
        """cambio(datos) modifica datos['ped'] / datos['m'] y devuelve lo que haya que devolver.
        Se escribe solo si nadie ha tocado GestProv entre la lectura y la escritura (si no, se repite)."""
        for _ in range(4):
            d, ut = leer(("ped", "m"))
            d.setdefault("ped", []); d.setdefault("m", [])
            res = cambio(d)
            body = {"fields": {"ped": _a(d["ped"]), "m": _a(d["m"])}}
            r = httpx.patch(f"{URL}?updateMask.fieldPaths=ped&updateMask.fieldPaths=m&currentDocument.updateTime={ut}", json=body, timeout=60)
            if r.status_code == 200:
                return res
            if r.status_code in (400, 409, 412) and "precondition" in r.text.lower():
                time.sleep(1.5)   # alguien ha guardado en GestProv entre medias: se vuelve a leer y a aplicar
                continue
            raise HTTPException(502, f"GestProv no ha aceptado el cambio ({r.status_code})")
        raise HTTPException(409, "GestProv está cambiando ahora mismo: prueba otra vez en un momento")

    hoy = lambda: dt.date.today().isoformat()

    # ---------- desde el panel: pedir precio ----------
    @app.get("/api/gestprov/pedido/{so_id}")
    def gp_info(request: Request, so_id: int):
        current_user(request)
        try:
            d, _ = leer(("p", "ped"))
        except Exception as e:
            raise HTTPException(502, f"No puedo leer GestProv: {str(e)[:120]}")
        provs = [{"id": p["id"], "nombre": p.get("nombre") or "", "categoria": p.get("categoria") or "", "odoo": mapa().get(p.get("nombre") or "")}
                 for p in d.get("p") or []]
        pnom = {p["id"]: p["nombre"] for p in provs}
        ped = {x["id"]: x for x in d.get("ped") or []}
        with con() as c:
            en = [dict(r) for r in c.execute("SELECT * FROM enlaces WHERE so_id=?", (so_id,))]
            ya_pedido = bool(c.execute("SELECT 1 FROM ya_pedidos WHERE so_id=?", (so_id,)).fetchone())
        lineas = {}
        for e in en:
            x = ped.get(e["gp_id"]) or {}
            lineas.setdefault(str(e["line_id"]), []).append({
                "gp_id": e["gp_id"], "ref": e["ref"], "proveedor": pnom.get(e["prov_gp"], "?"), "estado": x.get("estado") or e["estado"],
                "estado_txt": ESTADOS.get(x.get("estado") or e["estado"], x.get("estado") or ""), "importe": x.get("importe"),
                "compra": bool(e["po_id"]), "recibido": bool(e["recibido"])})
        # proveedor sugerido por producto (línea de venta → producto)
        sug = {}
        try:
            ls = odoo.search_read("sale.order.line", [("order_id", "=", so_id)], ["product_id"], T)
            prods = {l["id"]: (l.get("product_id") or [0])[0] for l in ls}
            with con() as c:
                hist = [dict(r) for r in c.execute("SELECT line_id, prov_gp FROM enlaces ORDER BY creado")]
            if hist:
                hp = {l["id"]: (l.get("product_id") or [0])[0] for l in odoo.search_read(
                    "sale.order.line", [("id", "in", [h["line_id"] for h in hist])], ["product_id"], T)}
                porprod = {}
                for h in hist:
                    if hp.get(h["line_id"]):
                        porprod[hp[h["line_id"]]] = h["prov_gp"]
                sug = {str(l): porprod.get(p) for l, p in prods.items() if porprod.get(p)}
        except Exception:
            pass
        # para el proveedor: cliente + punto de entrega / población («FACSA ONDA», no solo «FACSA»)
        etiqueta = ""
        try:
            so = odoo.search_read("sale.order", [("id", "=", so_id)], ["partner_id", "partner_shipping_id"], T)[0]
            pa = odoo.search_read("res.partner", [("id", "=", so["partner_id"][0])], ["commercial_partner_id", "city"], T)[0]
            pal = [w for w in re.split(r"[ ,]+", (pa["commercial_partner_id"][1] or "").strip().upper()) if w and w not in ("DE", "LA", "DEL", "EL", "LOS", "LAS", "Y")]
            base = pal[0] if pal and pal[0] in ("FACSA", "FOBESA", "GENERA", "SITRA") else " ".join(pal[:2])
            sh = odoo.search_read("res.partner", [("id", "=", so["partner_shipping_id"][0])], ["name", "city"], T)[0] if so.get("partner_shipping_id") else {}
            n = (sh.get("name") or "").strip().upper() if so.get("partner_shipping_id") and so["partner_shipping_id"][0] != so["partner_id"][0] else ""
            etiqueta = n if n and base in n else " ".join(t for t in [base, n] if t)
            ciudad = (sh.get("city") or pa.get("city") or "").strip().upper()
            if ciudad and not n and ciudad not in etiqueta:
                etiqueta += f" ({ciudad})"
        except Exception:
            pass
        return {"proveedores": provs, "lineas": lineas, "sugerido": sug, "web": WEB, "ultima_sync": ESTADO["ultima"], "etiqueta": etiqueta, "ya_pedido": ya_pedido}

    def _reordenar_una_vez():
        """Los pedidos creados desde el panel antes de este arreglo quedaron al final de la lista de GestProv:
        se ordena todo de más nuevo a más antiguo (el id es la fecha de creación), una sola vez."""
        marca = data_dir / "gestprov_reordenado.txt"
        if marca.exists():
            return
        try:
            def cambio(d):
                d["ped"].sort(key=lambda x: int(x.get("id") or 0), reverse=True)
            escribir(cambio)
            marca.write_text(time.strftime("%Y-%m-%d %H:%M"))
        except Exception as e:
            print("[gestprov] reordenar:", e, flush=True)

    threading.Thread(target=_reordenar_una_vez, daemon=True).start()

    # ---------- artículos personalizados de imprenta por cliente: IMPT + código del cliente + nº (IMPTMI01) ----------
    QUITAR = re.compile(r"\b(s\.?l\.?u?|s\.?a\.?u?|s\.?l\.?p|s\.?c\.?|c\.?b|sociedad|limitada|de|del|la|el|los|las|y)\b\.?", re.I)

    def _cliente(partner_id):
        p = odoo.search_read("res.partner", [("id", "=", partner_id)], ["commercial_partner_id"], T)
        if not p:
            raise HTTPException(404, "No encuentro el cliente")
        cp = p[0]["commercial_partner_id"]
        return cp[0], cp[1], (odoo.search_read("res.partner", [("id", "=", cp[0])], ["ref"], T)[0].get("ref") or "").strip().upper()

    def _sugerir(nombre):
        pal = [w for w in re.findall(r"[A-Za-zÁÉÍÓÚÑáéíóúñ]+", QUITAR.sub(" ", nombre or "")) if len(w) > 1]
        s = "".join(w[0] for w in pal[:2]).upper() or (nombre or "XX")[:2].upper()
        return s.translate(str.maketrans("ÁÉÍÓÚÑ", "AEIOUN"))

    def _articulos_cliente(codigo):
        if not codigo:
            return []
        ps = odoo.search_read("product.product", [("default_code", "=like", f"IMPT{codigo}%")], ["default_code", "name", "list_price", "standard_price"], T, limit=200, order="default_code")
        return [{"id": p["id"], "ref": p["default_code"], "nombre": p["name"], "pvp": p.get("list_price"), "coste": p.get("standard_price")}
                for p in ps if re.fullmatch(rf"IMPT{re.escape(codigo)}\d{{2,3}}", p["default_code"] or "")]

    @app.get("/api/imprenta/cliente/{partner_id}")
    def imp_cliente(request: Request, partner_id: int):
        current_user(request)
        cid, nom, cod = _cliente(partner_id)
        return {"cliente_id": cid, "cliente": nom, "codigo": cod, "sugerido": cod or _sugerir(nom), "articulos": _articulos_cliente(cod)}

    @app.post("/api/imprenta/codificar")
    async def imp_codificar(request: Request):
        """{product_id, partner_id, codigo?}: el artículo pasa a ser de ese cliente con la ref IMPT+código+nº (IMPTMI01).
        Si el cliente aún no tiene código se le pone (en Odoo, campo Referencia de la ficha del cliente)."""
        u = current_user(request)
        b = await request.json()
        pid = int(b.get("product_id") or 0)
        lid = int(b.get("line_id") or 0)
        cid, nom, cod = _cliente(int(b.get("partner_id") or 0))
        if not cod:
            cod = re.sub(r"[^A-Z]", "", str(b.get("codigo") or "").upper().translate(str.maketrans("ÁÉÍÓÚÑ", "AEIOUN")))
            if not 2 <= len(cod) <= 4:
                raise HTTPException(400, "El código del cliente tiene que ser de 2 a 4 letras (por ejemplo MI)")
            otro = odoo.search_read("res.partner", [("ref", "=", cod), ("id", "!=", cid)], ["name"], T, limit=1)
            if otro and not b.get("unir"):
                # mismo código en varios clientes = un grupo (p. ej. GF, Grupo FACSA): comparten artículos
                return {"ok": False, "pregunta": f"El código {cod} ya es de {otro[0]['name']}.\n¿Es del mismo grupo y compartís los mismos artículos?"}
            odoo.call("res.partner", "write", T, ids=[cid], vals={"ref": cod})
        pr = odoo.search_read("product.product", [("id", "=", pid)], ["default_code", "name", "product_tmpl_id"], T)
        if not pr:
            raise HTTPException(404, "No encuentro el artículo")
        pr = pr[0]
        if re.fullmatch(rf"IMPT{cod}\d{{2,3}}", pr.get("default_code") or ""):
            return {"ok": True, "ref": pr["default_code"], "codigo": cod, "ya": True}
        usados = [int(re.sub(r"\D", "", a["ref"][4 + len(cod):]) or 0) for a in _articulos_cliente(cod)]
        ref = f"IMPT{cod}{(max(usados) if usados else 0) + 1:02d}"
        tmpl = pr["product_tmpl_id"][0]
        # ¿artículo genérico? (lleva otra ref IMPT o se vende a otros clientes) → ficha NUEVA para el cliente y no se toca el genérico
        socios = {p["id"] for p in odoo.search_read("res.partner", [("ref", "=", cod)], ["id"], T)} | {cid}
        otros = odoo.search_read("sale.order.line", [("product_id", "=", pid), ("order_id.partner_id.commercial_partner_id", "not in", list(socios))], ["id"], T, limit=1)
        nueva = bool(otros) or (pr.get("default_code") or "").upper().startswith("IMPT") or bool(b.get("nueva"))
        aviso = ""
        if nueva:
            nombre = re.sub(r"\s+", " ", (b.get("nombre") or "").strip()) or pr["name"]
            nt = odoo.call("product.template", "copy", T, ids=[tmpl], default={"name": nombre, "default_code": ref})
            nt = nt[0] if isinstance(nt, list) else nt
            nt = nt.get("id") if isinstance(nt, dict) else nt
            npid = odoo.search_read("product.product", [("product_tmpl_id", "=", nt)], ["id"], T, limit=1)[0]["id"]
            odoo.call("product.template", "message_post", T, ids=[nt], body=f"Artículo de imprenta de {nom} (ref {ref}), creado desde el panel por {u} a partir de «{pr['name']}»",
                      message_type="comment", subtype_xmlid="mail.mt_note")
            # se pone en la línea del presupuesto/pedido si aún se puede (sin servir), manteniendo su descripción y su precio
            if lid:
                l = odoo.search_read("sale.order.line", [("id", "=", lid)], ["order_id", "qty_delivered", "state", "name", "price_unit", "company_id"], T)
                if l and (l[0].get("qty_delivered") or 0) == 0:
                    l = l[0]
                    co = [l["company_id"][0]]
                    try:
                        odoo.call("sale.order.line", "write", co, ids=[lid], vals={"product_id": npid, "name": l["name"], "price_unit": l["price_unit"]})
                        if l["state"] == "sale":
                            mv = odoo.search_read("stock.move", [("sale_line_id", "=", lid), ("state", "not in", ["done", "cancel"])], ["id"], co)
                            if mv:
                                odoo.call("stock.move", "write", co, ids=[m["id"] for m in mv], vals={"product_id": npid})
                    except Exception as ex:
                        aviso = f" (no he podido cambiarlo en esta línea: {str(ex)[:120]})"
                elif l:
                    aviso = " (esta línea ya está servida: se queda como estaba, la ficha nueva es para los próximos)"
            return {"ok": True, "ref": ref, "codigo": cod, "nueva": True, "aviso": aviso}
        odoo.call("product.product", "write", T, ids=[pid], vals={"default_code": ref})
        try:
            odoo.call("product.template", "message_post", T, ids=[tmpl], body=f"Artículo de imprenta de {nom}: ref {ref} (antes {pr.get('default_code') or 'sin ref'}) · desde el panel por {u}",
                      message_type="comment", subtype_xmlid="mail.mt_note")
        except Exception:
            pass
        return {"ok": True, "ref": ref, "codigo": cod}

    @app.post("/api/gestprov/ya_pedido")
    async def gp_ya_pedido(request: Request):
        """{so_id, si}: marcar a mano que el trabajo ya está pedido al proveedor (pedidos de antes de GestProv o por otra vía)."""
        u = current_user(request)
        b = await request.json()
        sid = int(b.get("so_id") or 0)
        if not sid:
            raise HTTPException(400, "Falta el pedido")
        with con() as c:
            if b.get("si", True):
                c.execute("INSERT OR REPLACE INTO ya_pedidos VALUES (?,?,?)", (sid, str(u), time.time()))
            else:
                c.execute("DELETE FROM ya_pedidos WHERE so_id=?", (sid,))
        return {"ok": True}

    @app.post("/api/gestprov/marcas")
    async def gp_marcas(request: Request):
        """{ids:[so_id]} → cómo está cada pedido de INGRAF con proveedores: en GestProv, precio recibido, compra hecha."""
        current_user(request)
        ids = [int(x) for x in (await request.json()).get("ids") or []][:400]
        if not ids:
            return {}
        res = {}
        with con() as c:
            for e in c.execute(f"SELECT so_id, ref, estado, importe, po_id FROM enlaces WHERE so_id IN ({','.join('?' * len(ids))})", ids):
                r = res.setdefault(str(e["so_id"]), {"peds": [], "precio": 0, "compra": 0, "n": 0})
                r["n"] += 1
                r["peds"].append(e["ref"])
                r["precio"] += 1 if e["importe"] else 0
                r["compra"] += 1 if e["po_id"] else 0
            for e in c.execute(f"SELECT so_id, quien, cuando FROM ya_pedidos WHERE so_id IN ({','.join('?' * len(ids))})", ids):
                r = res.setdefault(str(e["so_id"]), {"peds": [], "precio": 0, "compra": 0, "n": 0})
                r["manual"] = time.strftime("%d/%m", time.localtime(e["cuando"]))
        # compras hechas a mano en Odoo con el pedido de venta como origen
        try:
            nombres = {s["name"]: s["id"] for s in odoo.search_read("sale.order", [("id", "in", ids)], ["name"], [INGRAF])}
            if nombres:
                dom = ["|"] * (len(nombres) - 1) + [("origin", "ilike", n) for n in nombres]
                for po in odoo.search_read("purchase.order", [("state", "in", ["purchase", "done"])] + dom, ["origin"], [INGRAF], limit=500):
                    for n, sid in nombres.items():
                        if n in (po.get("origin") or ""):
                            r = res.setdefault(str(sid), {"peds": [], "precio": 0, "compra": 0, "n": 0})
                            r["odoo"] = r.get("odoo", 0) + 1
        except Exception as ex:
            print("[gestprov] marcas:", ex, flush=True)
        return res

    @app.post("/api/gestprov/pedir")
    async def gp_pedir(request: Request):
        """{line_id, proveedor_id, descripcion, fecha_limite, prioridad, notas} → PED-xxx nuevo en GestProv unido a la línea."""
        u = current_user(request)
        b = await request.json()
        lid, pid = int(b.get("line_id") or 0), int(b.get("proveedor_id") or 0)
        desc = re.sub(r"\s+", " ", b.get("descripcion") or "").strip()
        if not lid or not pid or len(desc) < 3:
            raise HTTPException(400, "Falta el proveedor o la descripción del trabajo")
        l = odoo.search_read("sale.order.line", [("id", "=", lid)], ["order_id", "company_id"], T)
        if not l:
            raise HTTPException(404, "No encuentro la línea")
        so = odoo.search_read("sale.order", [("id", "=", l[0]["order_id"][0])], ["name", "company_id"], T)[0]
        fl = (b.get("fecha_limite") or "")[:10] or (dt.date.today() + dt.timedelta(days=7)).isoformat()

        def cambio(d):
            ped = d["ped"]
            n = max([int(re.sub(r"\D", "", x.get("ref") or "0") or 0) for x in ped] + [0]) + 1
            nid = int(time.time() * 1000)
            nuevo = {"id": nid, "ref": f"PED-{n:03d}", "descripcion": desc, "proveedorId": pid, "estado": "pending", "importe": None,
                     "fechaCreacion": hoy(), "fechaLimite": fl, "fechaEntrega": None, "prioridad": b.get("prioridad") or "normal",
                     "notas": ((b.get("notas") or "").strip() + f"\nPedido Odoo {so['name']}").strip(),
                     "odooPedido": so["name"], "odooLinea": lid}
            ped.insert(0, nuevo)   # GestProv enseña la lista tal cual: los nuevos van arriba, como los que crea la propia app
            return nuevo

        nuevo = escribir(cambio)
        with con() as c:
            c.execute("INSERT INTO enlaces (gp_id, ref, so_id, so_name, line_id, company, prov_gp, estado, creado, notas) VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (nuevo["id"], nuevo["ref"], so["id"], so["name"], lid, so["company_id"][0], pid, "pending", time.time(), f"por {u}"))
        try:
            odoo.call("sale.order", "message_post", [so["company_id"][0]], ids=[so["id"]],
                      body=f"Precio pedido en GestProv: {nuevo['ref']} · {desc}", message_type="comment", subtype_xmlid="mail.mt_note")
        except Exception:
            pass
        return {"ok": True, "ref": nuevo["ref"], "gp_id": nuevo["id"]}

    FICH = Path(data_dir) / "gestprov_ficheros"

    def ficheros_de(gid):
        d = FICH / str(int(gid))
        return sorted(p for p in d.iterdir() if p.is_file()) if d.exists() else []

    @app.get("/api/gestprov/proveedores")
    def gp_proveedores(request: Request):
        current_user(request)
        try:
            d, _ = leer(("p",))
        except Exception as e:
            raise HTTPException(502, f"No puedo leer GestProv: {str(e)[:120]}")
        return {"proveedores": [{"id": p["id"], "nombre": p.get("nombre") or "", "categoria": p.get("categoria") or "",
                                 "email": bool("@" in (p.get("email") or "")), "telefono": bool(p.get("telefono"))} for p in d.get("p") or []], "web": WEB}

    @app.post("/api/gestprov/{gid}/ficheros")
    async def gp_ficheros(gid: int, request: Request):
        """Ficheros del trabajo (PDF, AI, fotos…) para el proveedor: se guardan en el NAS y van adjuntos en el email de la petición."""
        current_user(request)
        form = await request.form()
        d = FICH / str(int(gid))
        d.mkdir(parents=True, exist_ok=True)
        nombres = []
        for f in form.getlist("ficheros"):
            if not getattr(f, "filename", None):
                continue
            nom = re.sub(r"[^\w.\- ()]+", "_", Path(f.filename).name)[:120] or "fichero"
            datos = await f.read()
            if len(datos) > 20 * 1024 * 1024:
                raise HTTPException(400, f"«{nom}» pasa de 20 MB: mándalo por WeTransfer y pon el enlace en las notas")
            (d / nom).write_bytes(datos)
            nombres.append(nom)
        if nombres:
            def cambio(dd):
                for x in dd["ped"]:
                    if x.get("id") == int(gid):
                        x["notas"] = ((x.get("notas") or "") + "\n📎 Ficheros (van por email): " + ", ".join(nombres)).strip()
            try:
                escribir(cambio)
            except Exception:
                pass
        return {"ok": True, "ficheros": [p.name for p in ficheros_de(gid)]}

    @app.post("/api/gestprov/avisar")
    async def gp_avisar(request: Request):
        """{gp_id, via:'email'|'whatsapp'}: email desde info@ al proveedor, o datos para abrir WhatsApp. Se apunta en GestProv."""
        current_user(request)
        b = await request.json()
        gid = int(b.get("gp_id") or 0)
        d, _ = leer(("p", "ped"))
        x = next((p for p in d.get("ped") or [] if p.get("id") == gid), None)
        if not x:
            raise HTTPException(404, "Ese pedido ya no está en GestProv")
        pv = next((p for p in d.get("p") or [] if p.get("id") == x.get("proveedorId")), {})
        texto = (f"Hola {pv.get('contacto') or pv.get('nombre') or ''}, te pasamos un trabajo para que nos des precio:\n\n"
                 f"{x['ref']} · {x['descripcion']}\nFecha límite: {x.get('fechaLimite') or '-'}\n"
                 + (f"Notas: {x.get('notas').split(chr(10) + 'Pedido Odoo')[0]}\n" if (x.get("notas") or "").split("\nPedido Odoo")[0].strip() else "")
                 + (f"Ficheros: {', '.join(p.name for p in ficheros_de(gid))}" + (" (adjuntos)" if b.get("via") == "email" else " (te los mandamos por email)") + "\n" if ficheros_de(gid) else "")
                 + f"\nPon el precio en el portal de proveedores: {WEB}\n\nGracias. Folder Castellón")
        if b.get("via") == "email":
            em = (pv.get("email") or "").strip()
            if "@" not in em:
                raise HTTPException(400, "Ese proveedor no tiene email en GestProv")
            e = lambda t: str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            html = "<div style='font-family:Arial,sans-serif;font-size:15px;line-height:1.5'>" + "".join(f"<p>{e(p).replace(chr(10), '<br>')}</p>" for p in texto.split("\n\n")) + "</div>"
            adj = []
            for p in ficheros_de(gid):
                a_ = odoo.call("ir.attachment", "create", [INGRAF], vals_list=[{"name": p.name, "datas": base64.b64encode(p.read_bytes()).decode(), "res_model": "mail.compose.message", "res_id": 0}])
                adj.append(a_[0] if isinstance(a_, list) else a_)
            r = odoo.call("mail.mail", "create", [INGRAF], vals_list=[{"email_to": em, "subject": f"Petición de precio {x['ref']} · Folder Castellón",
                                                                        "body_html": html, "email_from": "Folder Castellón <info@foldercastellon.es>",
                                                                        "reply_to": "info@foldercastellon.es", "auto_delete": False,
                                                                        **({"attachment_ids": [[6, 0, adj]]} if adj else {})}])
            odoo.call("mail.mail", "send", [INGRAF], ids=[r[0] if isinstance(r, list) else r])
            res = {"ok": True, "enviado": em}
            ce = getattr(app.state, "seg_copia_enviados", None)
            if ce:
                threading.Thread(target=ce, args=(f"Petición de precio {x['ref']} · Folder Castellón", em, html, [(p.name, p.read_bytes()) for p in ficheros_de(gid)]), daemon=True).start()
        else:
            tel = re.sub(r"\D", "", pv.get("telefono") or "")
            if not tel:
                raise HTTPException(400, "Ese proveedor no tiene teléfono en GestProv")
            if len(tel) == 9:
                tel = "34" + tel
            res = {"ok": True, "telefono": tel, "texto": texto}

        def cambio(dd):
            dd["m"].append({"id": int(time.time() * 1000), "fecha": hoy(), "proveedorId": x.get("proveedorId"), "tipo": "solicitud",
                            "pedidoRef": x["ref"], "enviado": True})
        try:
            escribir(cambio)
        except Exception:
            pass
        return res

    # ---------- sincronización GestProv ⇄ Odoo ----------
    def _poner_estado(gid, estado, fecha_campo=None):
        def cambio(d):
            for x in d["ped"]:
                if x.get("id") == gid:
                    x["estado"] = estado
                    if fecha_campo:
                        x[fecha_campo] = hoy()
                    if estado == "delivered":
                        x["entregadoPor"] = "panel"   # servido al cliente desde Odoo: cuenta como recogido por Folder
                        x.pop("listo", None)
        escribir(cambio)

    def _precio_en_ficha(l, e, imp, qty, cid, pnom, mp):
        """Precio que da el proveedor en GestProv → coste del artículo y precio de compra de ese proveedor (por la cantidad pedida)."""
        if not l.get("product_id"):
            return
        pid = l["product_id"][0]
        unit = round(imp / qty, 4)
        pp = odoo.search_read("product.product", [("id", "=", pid)], ["product_tmpl_id", "default_code"], [cid])[0]
        if not (pp.get("default_code") or "").upper().startswith("IMPT"):
            return "genérico"   # artículo genérico (TRABAJO IMPRENTA…): su ficha no se toca, el coste va solo a la línea
        tmpl = pp["product_tmpl_id"][0]
        odoo.call("product.product", "write", [cid], ids=[pid], vals={"standard_price": unit})
        prov = mp.get(pnom.get(e["prov_gp"]) or "")
        if prov:
            si = odoo.search_read("product.supplierinfo", [("product_tmpl_id", "=", tmpl), ("partner_id", "=", prov), ("min_qty", "=", qty)], ["id"], [cid], limit=1)
            v = {"price": unit, "min_qty": qty, "partner_id": prov, "product_tmpl_id": tmpl, "company_id": cid}
            if si:
                odoo.call("product.supplierinfo", "write", [cid], ids=[si[0]["id"]], vals={"price": unit})
            else:
                odoo.call("product.supplierinfo", "create", [cid], vals_list=[v])

    def sincronizar():
        hechos = []
        d, _ = leer(("p", "ped"))
        ped = {x["id"]: x for x in d.get("ped") or []}
        pnom = {p["id"]: p.get("nombre") or "" for p in d.get("p") or []}
        mp = mapa()
        with con() as c:
            en = [dict(r) for r in c.execute("SELECT * FROM enlaces WHERE facturado=0")]
        for e in en:
            try:
                x = ped.get(e["gp_id"])
                if not x:
                    continue
                est, imp = x.get("estado"), x.get("importe")
                cid = e["company"] or INGRAF
                l = odoo.search_read("sale.order.line", [("id", "=", e["line_id"])], ["product_uom_qty", "qty_delivered", "product_id", "order_id", "state"], [cid])
                if not l:
                    continue
                l = l[0]
                so = odoo.search_read("sale.order", [("id", "=", e["so_id"])], ["state", "name"], [cid])[0]
                qty = l.get("product_uom_qty") or 1
                # 1) precio del proveedor → coste de la línea (margen)
                if imp not in (None, "") and float(imp) > 0 and float(imp) != (e["coste_puesto"] or 0):
                    odoo.call("sale.order.line", "write", [cid], ids=[e["line_id"]], vals={"purchase_price": round(float(imp) / qty, 4)})
                    # y a la ficha del artículo: coste y precio de ese proveedor (la próxima vez ya sale con su coste)
                    try:
                        if _precio_en_ficha(l, e, float(imp), qty, cid, pnom, mp) == "genérico":
                            hechos.append(f"ℹ️ {e['ref']}: es un artículo genérico; créale su ficha (🏷️) para guardar el coste del proveedor")
                    except Exception as ex:
                        print("[gestprov] ficha:", ex, flush=True)
                    with con() as c:
                        c.execute("UPDATE enlaces SET coste_puesto=?, importe=? WHERE gp_id=?", (float(imp), float(imp), e["gp_id"]))
                    hechos.append(f"{e['ref']}: coste {float(imp):.2f} € en {so['name']}")
                # 2) presupuesto cancelado → descartado en GestProv
                if so["state"] == "cancel" and est not in ("discarded", "invoiced", "delivered"):
                    _poner_estado(e["gp_id"], "discarded")
                    hechos.append(f"{e['ref']}: descartado (presupuesto cancelado)")
                    continue
                # 3) cliente acepta → aceptado en GestProv
                if so["state"] == "sale" and est in ("pending", "quoted") and imp:
                    _poner_estado(e["gp_id"], "accepted", "fechaAceptacion")
                    est = "accepted"
                    hechos.append(f"{e['ref']}: aceptado (pedido {so['name']})")
                # 4) compra a proveedor en INGRAF
                if so["state"] == "sale" and est in ("accepted", "production", "delivered") and imp and not e["po_id"]:
                    prov = mp.get(pnom.get(e["prov_gp"], ""))
                    if not prov:
                        hechos.append(f"⚠️ {e['ref']}: el proveedor {pnom.get(e['prov_gp'])} no tiene ficha en Odoo asignada")
                    else:
                        po = odoo.call("purchase.order", "create", [cid], vals_list=[{
                            "partner_id": prov, "company_id": cid, "origin": f"{so['name']} · {e['ref']}", "partner_ref": e["ref"],
                            "order_line": [[0, 0, {"product_id": l["product_id"][0], "product_qty": qty, "price_unit": round(float(imp) / qty, 4),
                                                   "name": f"{e['ref']} · {x.get('descripcion') or ''}"[:250]}]]}])
                        po = po[0] if isinstance(po, list) else po
                        odoo.call("purchase.order", "button_confirm", [cid], ids=[po])
                        with con() as c:
                            c.execute("UPDATE enlaces SET po_id=? WHERE gp_id=?", (po, e["gp_id"]))
                        e["po_id"] = po
                        n = odoo.search_read("purchase.order", [("id", "=", po)], ["name"], [cid])[0]["name"]
                        hechos.append(f"{e['ref']}: compra {n} a {pnom.get(e['prov_gp'])} por {float(imp):.2f} €")
                # 5) entregado → recibir la compra (albarán de compra); y al revés, servido en Odoo → entregado en GestProv
                servido = (l.get("qty_delivered") or 0) >= qty - 0.0001
                if servido and est in ("accepted", "production"):
                    _poner_estado(e["gp_id"], "delivered", "fechaEntrega")
                    est = "delivered"
                    hechos.append(f"{e['ref']}: entregado (servido al cliente)")
                if e["po_id"] and not e["recibido"] and est in ("delivered", "invoiced"):
                    pk = odoo.search_read("stock.picking", [("purchase_id", "=", e["po_id"]), ("state", "not in", ["done", "cancel"])], ["id"], [cid])
                    for p in pk:
                        for m in odoo.search_read("stock.move", [("picking_id", "=", p["id"]), ("state", "not in", ["done", "cancel"])], ["product_uom_qty"], [cid]):
                            odoo.call("stock.move", "write", [cid], ids=[m["id"]], vals={"quantity": m["product_uom_qty"], "picked": True})
                        odoo.call("stock.picking", "button_validate", [cid], ids=[p["id"]],
                                  context={"skip_backorder": True, "picking_ids_not_to_backorder": [p["id"]], "skip_sms": True})
                    if not pk:   # sin albarán (artículo de servicio): se da por recibido en la línea
                        for pl in odoo.search_read("purchase.order.line", [("order_id", "=", e["po_id"])], ["product_qty"], [cid]):
                            try:
                                odoo.call("purchase.order.line", "write", [cid], ids=[pl["id"]], vals={"qty_received": pl["product_qty"]})
                            except Exception:
                                pass
                    with con() as c:
                        c.execute("UPDATE enlaces SET recibido=1 WHERE gp_id=?", (e["gp_id"],))
                    hechos.append(f"{e['ref']}: compra recibida (pendiente de cuadrar con la factura del proveedor)")
                # 6) compra facturada → facturado en GestProv
                if e["po_id"]:
                    po = odoo.search_read("purchase.order", [("id", "=", e["po_id"])], ["invoice_status"], [cid])
                    if po and po[0].get("invoice_status") == "invoiced":
                        if est != "invoiced":
                            _poner_estado(e["gp_id"], "invoiced", "fechaFactura")
                            hechos.append(f"{e['ref']}: facturado por el proveedor")
                        with con() as c:
                            c.execute("UPDATE enlaces SET facturado=1 WHERE gp_id=?", (e["gp_id"],))
                with con() as c:
                    c.execute("UPDATE enlaces SET estado=? WHERE gp_id=?", (est, e["gp_id"]))
            except Exception as ex:
                hechos.append(f"⚠️ {e['ref']}: {str(ex)[:140]}")
        # 7) trabajos entregados en GestProv que no vienen de un pedido del panel (metidos a mano o por el proveedor):
        #    albarán de compra de INGRAF a ese proveedor, recibido, para cuadrarlo con su factura en el Cuadre por proveedor
        try:
            with con() as c:
                ya = {r["gp_id"] for r in c.execute("SELECT gp_id FROM enlaces WHERE po_id IS NOT NULL")} | {r["gp_id"] for r in c.execute("SELECT gp_id FROM albaranes_gp")}
            for x in d.get("ped") or []:
                if x.get("id") in ya or x.get("limpieza") or x.get("estado") not in ("delivered", "invoiced") or (x.get("fechaEntrega") or "") < ALBARAN_DESDE:
                    continue
                imp = float(x.get("importe") or 0)
                prov = mp.get(pnom.get(x.get("proveedorId"), ""))
                if imp <= 0 or not prov:
                    if not prov:
                        hechos.append(f"⚠️ {x.get('ref')}: el proveedor {pnom.get(x.get('proveedorId'))} no tiene ficha en Odoo asignada")
                    continue
                grupo = x.get("grupoNombre") or x.get("odooPedido") or ""
                po = odoo.call("purchase.order", "create", [INGRAF], vals_list=[{
                    "partner_id": prov, "company_id": INGRAF, "partner_ref": x.get("ref"), "origin": f"GestProv {x.get('ref')}" + (f" · {grupo}" if grupo else ""),
                    "order_line": [[0, 0, {"product_id": GENERICO_IMPRENTA, "product_qty": 1, "price_unit": round(imp, 4),
                                           "name": f"{x.get('ref')} · {x.get('descripcion') or ''}"[:250]}]]}])
                po = po[0] if isinstance(po, list) else po
                odoo.call("purchase.order", "button_confirm", [INGRAF], ids=[po])
                pk = odoo.search_read("stock.picking", [("purchase_id", "=", po), ("state", "not in", ["done", "cancel"])], ["id"], [INGRAF])
                for p in pk:
                    for m in odoo.search_read("stock.move", [("picking_id", "=", p["id"]), ("state", "not in", ["done", "cancel"])], ["product_uom_qty"], [INGRAF]):
                        odoo.call("stock.move", "write", [INGRAF], ids=[m["id"]], vals={"quantity": m["product_uom_qty"], "picked": True})
                    odoo.call("stock.picking", "button_validate", [INGRAF], ids=[p["id"]], context={"skip_backorder": True, "skip_sms": True})
                if not pk:
                    for pl in odoo.search_read("purchase.order.line", [("order_id", "=", po)], ["product_qty"], [INGRAF]):
                        try:
                            odoo.call("purchase.order.line", "write", [INGRAF], ids=[pl["id"]], vals={"qty_received": pl["product_qty"]})
                        except Exception:
                            pass
                n = odoo.search_read("purchase.order", [("id", "=", po)], ["name"], [INGRAF])[0]["name"]
                with con() as c:
                    c.execute("INSERT OR REPLACE INTO albaranes_gp VALUES (?,?,?,?,?)", (x["id"], x.get("ref"), po, n, time.time()))
                hechos.append(f"{x.get('ref')}: albarán de compra {n} a {pnom.get(x.get('proveedorId'))} por {imp:.2f} € (para cuadrar con su factura)")
        except Exception as ex:
            hechos.append(f"⚠️ albaranes de GestProv: {str(ex)[:140]}")
        ESTADO.update(ultima=time.strftime("%d/%m/%Y %H:%M"), resumen="\n".join(hechos) or "Sin cambios", error="")
        return hechos

    @app.post("/api/gestprov/sincronizar")
    def gp_sync(request: Request):
        current_user(request)
        with lock:
            try:
                h = sincronizar()
            except HTTPException:
                raise
            except Exception as e:
                ESTADO["error"] = str(e)[:200]
                raise HTTPException(502, f"No se pudo sincronizar con GestProv: {str(e)[:150]}")
        return {"ok": True, "cambios": h, "ultima": ESTADO["ultima"]}

    def bucle():
        """Cada hora de 7:30 a 21:30 (y al arrancar el panel): así lo entregado en GestProv sale pronto como albarán en el panel."""
        hecho = ""
        time.sleep(90)
        while True:
            try:
                ahora = dt.datetime.now()
                hora = ahora.strftime("%Y-%m-%d %H")
                if hecho != hora and (7, 30) <= (ahora.hour, ahora.minute) and ahora.hour <= 21:
                    with lock:
                        sincronizar()
                    hecho = hora
            except Exception as e:
                ESTADO["error"] = str(e)[:200]
            time.sleep(600)

    threading.Thread(target=bucle, daemon=True).start()
