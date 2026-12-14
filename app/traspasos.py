"""Peticiones de material a las tiendas (traspasos tienda → almacén / directo).

Desde el 11/12/2026 el stock lo mueve SIEMPRE el almacén en el momento de pedir (como antes con el Panel AC de Odoo):
1. Almacén o compras marcan en el Panel AC que algo se coge de una tienda (T1, T2 o Logipaper): en ese momento sale del
   stock de la tienda y entra en el almacén (de Logipaper, con la venta Logipaper → Distriplus). Si es directo, se sirve
   además a su destino (cliente o reposición de otra tienda). A la tienda le llega el aviso (Telegram + panel).
2. La tienda lo prepara en «Mi tienda» → «Listo para recoger»: es solo una comprobación, no mueve stock.
   Si no lo tiene o tiene menos → aviso a almacén, que corrige el stock desde el aviso.
3. Almacén marca «Recibido / entregado» y la tienda destino de un directo marca «Recibido»: también solo comprobación.
Las peticiones paradas más de un día salen en rojo y se recuerdan por Telegram.
"""
import json
import sqlite3
import threading
import time

from fastapi import Request, HTTPException

AC_LOC = 8          # AC/Stock (Distriplus)
TRASLADO_AC = 51    # Almacén Central: Traslados internos
DIS, LOGI = 1, 4
TODAS = [1, 2, 3, 4, 5]
# ubicación de stock de cada tienda
TIENDA_LOC = {"T1": (34, DIS), "T2": (40, DIS), "T3": (46, LOGI)}
LOC_TIENDA = {v[0]: k for k, v in TIENDA_LOC.items()}
NOMBRE = {"T1": "Tienda 1", "T2": "Tienda 2", "T3": "Tienda Logipaper", "AC": "Almacén"}


def setup(app, *, odoo, current_user, guard, data_dir, es_admin, tienda_de, nombre_usuario):
    db = data_dir / "traspasos.db"
    lock = threading.Lock()

    def con():
        c = sqlite3.connect(db, timeout=20)
        c.row_factory = sqlite3.Row
        c.execute("""CREATE TABLE IF NOT EXISTS pet (id INTEGER PRIMARY KEY AUTOINCREMENT, grupo TEXT, tienda TEXT, product_id INTEGER, producto TEXT,
            ref TEXT, qty REAL, qty_prep REAL, destino TEXT, para TEXT, para_tipo TEXT, para_ref INTEGER, para_tienda TEXT, estado TEXT,
            creado REAL, creado_por TEXT, preparado REAL, preparado_por TEXT, cerrado REAL, cerrado_por TEXT, picking TEXT, nota TEXT,
            aviso TEXT, aviso_cerrado REAL, recordado REAL)""")
        c.execute("CREATE TABLE IF NOT EXISTS cfg (k TEXT PRIMARY KEY, v TEXT)")
        return c

    def cfg(k, d=""):
        with con() as c:
            r = c.execute("SELECT v FROM cfg WHERE k=?", (k,)).fetchone()
        return r["v"] if r else d

    def filas(where, args=()):
        with con() as c:
            return [dict(r) for r in c.execute(f"SELECT * FROM pet WHERE {where} ORDER BY creado", args).fetchall()]

    def es_almacen(u):
        return u == "almacen"

    # ---------- avisos por WhatsApp ----------
    def avisar(destino, texto):
        """destino: T1/T2/T3/AC. Por Telegram (gratis, sin plantillas) al chat de esa tienda; si no tiene, por WhatsApp.
        En segundo plano; si falla, no para nada (el aviso del panel sigue)."""
        tg = (json.loads(cfg("telegram", "{}") or "{}").get(destino) or "").strip()
        tel = (json.loads(cfg("telefonos", "{}") or "{}").get(destino) or "").strip()
        ftg, fwa = getattr(app.state, "tg_enviar", None), getattr(app.state, "wa_aviso", None)

        def run():
            if tg and ftg and ftg(tg, texto):
                return
            if tel and fwa:
                fwa(tel, texto, cfg("plantilla", "") or None)
        threading.Thread(target=run, daemon=True).start()
    app.state.aviso_tienda = avisar   # lo usan otros módulos (p. ej. Mi tienda: encargos que han llegado)

    # ---------- mover el stock en Odoo ----------
    def validar_picking(pid, emp):
        for m in odoo.search_read("stock.move", [("picking_id", "=", pid)], ["product_uom_qty"], company_ids=[emp]):
            odoo.call("stock.move", "write", [emp], ids=[m["id"]], vals={"quantity": m["product_uom_qty"], "picked": True})
        odoo.call("stock.picking", "button_validate", [emp], ids=[pid], context={"skip_backorder": True, "skip_sms": True})

    def a_almacen(t, lineas, origen):
        """lineas: [(product_id, qty)] de la tienda t al almacén central. Devuelve el nombre del documento."""
        lineas = [(p, q) for p, q in lineas if q > 0]
        if not lineas:
            return ""
        loc, emp = TIENDA_LOC[t]
        if emp == DIS:
            vals = {"picking_type_id": TRASLADO_AC, "location_id": loc, "location_dest_id": AC_LOC, "company_id": DIS, "move_type": "direct", "origin": origen,
                    "move_ids": [[0, 0, {"product_id": p, "product_uom_qty": q, "location_id": loc, "location_dest_id": AC_LOC,
                                         "company_id": DIS}] for p, q in lineas]}
            pid = odoo.call("stock.picking", "create", [DIS], vals_list=[vals])
            pid = pid[0] if isinstance(pid, list) else pid
            odoo.call("stock.picking", "action_confirm", [DIS], ids=[pid])
            validar_picking(pid, DIS)
            return odoo.search_read("stock.picking", [("id", "=", pid)], ["name"], company_ids=[DIS])[0]["name"]
        # Logipaper: venta Logipaper → Distriplus a coste + 5 %; Odoo crea la compra espejo de Distriplus con su entrada en el almacén
        dis_partner = odoo.search_read("res.company", [("id", "=", DIS)], ["partner_id"], company_ids=TODAS)[0]["partner_id"][0]
        coste = {p["id"]: p.get("standard_price") or 0 for p in odoo.search_read("product.product", [("id", "in", [p for p, _ in lineas])], ["standard_price"], company_ids=[LOGI])}
        so = odoo.call("sale.order", "create", [LOGI], vals_list=[{"partner_id": dis_partner, "company_id": LOGI, "client_order_ref": origen,
                                                                   "order_line": [[0, 0, {"product_id": p, "product_uom_qty": q, "price_unit": round(coste.get(p, 0) * 1.05, 4)}] for p, q in lineas]}])
        so = so[0] if isinstance(so, list) else so
        odoo.call("sale.order", "action_confirm", [LOGI], ids=[so])
        nso = odoo.search_read("sale.order", [("id", "=", so)], ["name", "picking_ids"], company_ids=[LOGI])[0]
        for pk in odoo.search_read("stock.picking", [("id", "in", nso["picking_ids"]), ("state", "not in", ["done", "cancel"])], ["id"], company_ids=[LOGI]):
            validar_picking(pk["id"], LOGI)
        po = []
        for _ in range(8):
            po = odoo.search_read("purchase.order", [("origin", "=", nso["name"]), ("company_id", "=", DIS)], ["name", "picking_ids"], company_ids=[DIS])
            if po:
                break
            time.sleep(1)
        if po:
            for pk in odoo.search_read("stock.picking", [("id", "in", po[0]["picking_ids"]), ("state", "not in", ["done", "cancel"])], ["id"], company_ids=[DIS]):
                validar_picking(pk["id"], DIS)
        return nso["name"] + (f" / {po[0]['name']}" if po else " (⚠️ falta la compra espejo)")

    def servir_desde_almacen(r, q):
        """Directo: lo que ya ha entrado en almacén se sirve a su destino (cliente o reposición de tienda) con el Panel AC de Odoo."""
        if r["para_tipo"] == "cliente":
            res = odoo.call_kw("sale.order", "validate_panel_selection", [[{"order_line_id": int(r["para_ref"]), "transfers": {str(AC_LOC): q}}]], company_ids=TODAS) or {}
        else:
            res = odoo.call_kw("sale.order", "validate_reposicion_selection", [[{"move_id": int(r["para_ref"]), "transfers": {str(AC_LOC): q}}]], company_ids=TODAS) or {}
        return (res.get("picking_names") or []) if isinstance(res, dict) else []

    # ---------- crear peticiones (desde el Panel AC) ----------
    @app.post("/api/traspasos/pedir")
    async def pedir(request: Request):
        """{items: [{tipo: 'cliente'|'reposicion', id, loc, qty, product_id, producto, ref, para, para_tienda}], directo: bool}"""
        u = current_user(request)
        if not (es_admin(u) or u in ("almacen", "compras")):
            raise HTTPException(403, "Solo almacén o compras pueden pedir material a las tiendas")
        b = await request.json()
        directo = bool(b.get("directo"))
        servir = b.get("servir", True) is not False
        grupo = time.strftime("%Y%m%d%H%M%S")
        filas_n = []
        for it in b.get("items") or []:
            t = LOC_TIENDA.get(int(it.get("loc") or 0))
            q = float(it.get("qty") or 0)
            if not t or q <= 0:
                continue
            pt = (it.get("para_tienda") or "").upper().replace("TL", "T3")
            if directo and pt == t:
                pt = ""
            filas_n.append({"tienda": t, "product_id": int(it["product_id"]), "producto": it.get("producto") or "", "ref": it.get("ref") or "", "qty": q,
                            "para": it.get("para") or "", "para_tipo": it.get("tipo") or "", "para_ref": int(it.get("id") or 0), "para_tienda": pt})
        if not filas_n:
            raise HTTPException(400, "No hay nada que pedir a las tiendas")

        if b.get("solo_aviso"):   # como antes: el Panel AC ya lo ha validado en Odoo (un albarán); la tienda solo lo prepara para el repartidor
            docs_v = ", ".join(str(x) for x in (b.get("docs") or []))[:200]
            with lock, con() as c:
                for r in filas_n:
                    c.execute("""INSERT INTO pet (grupo, tienda, product_id, producto, ref, qty, qty_prep, destino, para, para_tipo, para_ref, para_tienda,
                                 estado, creado, creado_por, picking) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                              (grupo, r["tienda"], r["product_id"], r["producto"], r["ref"], r["qty"], None, "repartidor",
                               r["para"], r["para_tipo"], r["para_ref"], r["para_tienda"], "pendiente", time.time(), u, docs_v))
            nuevas = {}
            for r in filas_n:
                nuevas.setdefault(r["tienda"], []).append(f"• {r['qty']:g} × {r['producto']}  ({r['para']})")
            for t, ls in nuevas.items():
                avisar(t, f"📦 {NOMBRE[t]}: preparad para el repartidor {len(ls)} artículo(s):\n" + "\n".join(ls[:25]) +
                       "\nCuando esté apartado, pulsad «Listo para recoger» en el panel → Mi tienda.")
            return {"ok": True, "peticiones": len(filas_n), "documentos": []}

        def run():
            # el almacén mueve el stock YA: de la tienda al almacén (y si es directo, del almacén a su destino)
            por_t = {}
            for r in filas_n:
                por_t.setdefault(r["tienda"], []).append(r)
            docs = []
            for t, grupo_t in por_t.items():
                d = a_almacen(t, [(r["product_id"], r["qty"]) for r in grupo_t],
                              f"Panel: {'traspaso directo desde' if directo else 'material pedido a'} {NOMBRE[t]}")
                for r in grupo_t:
                    r["docs"] = [d]
                    if directo and (servir or r["para_tipo"] != "cliente"):   # a un cliente, el Panel AC lo sirve con el resto del pedido (un albarán)
                        r["docs"] += servir_desde_almacen(r, r["qty"])
                        if r["para_tipo"] == "reposicion" and r["para_tienda"] and getattr(app.state, "tienda_marcar_recibida", None):
                            try:   # la tienda destino lo confirma en «Os llega directo»: que no se le pida otra vez en «Os ha llegado de almacén»
                                app.state.tienda_marcar_recibida([x for x in r["docs"][1:] if x], r["para_tienda"], u)
                            except Exception:
                                pass
                    docs += r["docs"]
            nuevas = {}
            with lock, con() as c:
                for r in filas_n:
                    c.execute("""INSERT INTO pet (grupo, tienda, product_id, producto, ref, qty, qty_prep, destino, para, para_tipo, para_ref, para_tienda,
                                 estado, creado, creado_por, picking) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                              (grupo, r["tienda"], r["product_id"], r["producto"], r["ref"], r["qty"], None, "directo" if directo else "almacen",
                               r["para"], r["para_tipo"], r["para_ref"], r["para_tienda"], "pendiente", time.time(), u, ", ".join(x for x in r["docs"] if x)))
                    nuevas.setdefault(r["tienda"], []).append(f"• {r['qty']:g} × {r['producto']}")
            for t, ls in nuevas.items():
                avisar(t, f"📦 {NOMBRE[t]}: el almacén se lleva de vuestra tienda {len(ls)} artículo(s):\n" + "\n".join(ls[:25]) +
                       ("\n(el repartidor lo lleva directo a su destino)" if directo else "\n(lo recoge el repartidor para el almacén)") +
                       "\nYa está descontado de vuestro stock. Preparadlo y confirmadlo en el panel → Mi tienda → «Te piden preparar» → «Listo para recoger».")
            return {"ok": True, "peticiones": len(filas_n), "documentos": [x for x in docs if x]}
        return guard(run)

    # ---------- tienda ----------
    def tienda_de_u(u, t):
        propia = tienda_de(u)
        if propia:
            return propia if propia != "TL" else "T3"
        t = (t or "").upper()
        if es_admin(u) or u == "almacen":
            return t if t in TIENDA_LOC else ""
        raise HTTPException(403, "No tienes tienda asignada")

    def horas(r, campo="creado"):
        return round((time.time() - (r.get(campo) or time.time())) / 3600, 1)

    @app.get("/api/traspasos/tienda")
    def de_tienda(request: Request, t: str = ""):
        u = current_user(request)
        t = tienda_de_u(u, t)
        if not t:
            return {"preparar": [], "llega": []}
        prep = filas("tienda=? AND estado='pendiente'", (t,))
        llega = filas("para_tienda=? AND destino='directo' AND estado='preparado'", (t,))
        for r in prep + llega:
            r["horas"] = horas(r)
        return {"tienda": t, "preparar": prep, "llega": llega}

    @app.post("/api/traspasos/preparado")
    async def preparado(request: Request):
        """{t, lineas: [{id, qty}]}: lo que la tienda ha preparado. qty 0 = no lo tiene; menos de lo pedido = aviso a almacén."""
        u = current_user(request)
        b = await request.json()
        t = tienda_de_u(u, b.get("t"))
        avisos, ok = [], 0
        with lock, con() as c:
            for l in b.get("lineas") or []:
                r = c.execute("SELECT * FROM pet WHERE id=? AND tienda=? AND estado='pendiente'", (int(l["id"]), t)).fetchone()
                if not r:
                    continue
                q = max(0.0, min(float(l.get("qty") if l.get("qty") is not None else r["qty"]), r["qty"]))
                if q <= 0:
                    c.execute("UPDATE pet SET estado='no_tiene', qty_prep=0, preparado=?, preparado_por=?, aviso=?, cerrado=? WHERE id=?",
                              (time.time(), u, f"{NOMBRE[t]} no lo tiene (pedidas {r['qty']:g})", time.time(), r["id"]))
                    avisos.append(f"• {r['producto']}: no lo tienen (pedidas {r['qty']:g})")
                    continue
                aviso = f"{NOMBRE[t]} solo tenía {q:g} de {r['qty']:g}" if q < r["qty"] else None
                if r["destino"] == "repartidor":   # ya validado en Odoo: con apartarlo para el repartidor queda cerrado
                    c.execute("UPDATE pet SET estado='entregado', qty_prep=?, preparado=?, preparado_por=?, aviso=?, cerrado=?, cerrado_por=? WHERE id=?",
                              (q, time.time(), u, aviso, time.time(), u, r["id"]))
                else:
                    c.execute("UPDATE pet SET estado='preparado', qty_prep=?, preparado=?, preparado_por=?, aviso=? WHERE id=?", (q, time.time(), u, aviso, r["id"]))
                ok += 1
                if aviso:
                    avisos.append(f"• {r['producto']}: solo había {q:g} de {r['qty']:g}")
        if ok:
            avisar("AC", f"✅ {NOMBRE[t]} tiene preparado {ok} artículo(s) para recoger.")
        if avisos:
            avisar("AC", f"⚠️ {NOMBRE[t]} no tiene todo lo pedido (el stock ya se movió al pedirlo):\n" + "\n".join(avisos) + "\nCorregidlo desde el aviso del panel → Traspasos tiendas.")
        return {"ok": True, "preparados": ok, "avisos": len(avisos)}

    @app.post("/api/traspasos/recibido_tienda")
    async def recibido_tienda(request: Request):
        """{t, ids}: la tienda destino recibe lo que le llega directo de otra tienda."""
        u = current_user(request)
        b = await request.json()
        t = tienda_de_u(u, b.get("t"))
        ids = [int(x) for x in b.get("ids") or []]
        rs = [r for r in filas("estado='preparado' AND destino='directo' AND para_tienda=?", (t,)) if r["id"] in ids]
        if not rs:
            raise HTTPException(400, "No hay nada pendiente de recibir con esos datos (recarga)")
        return cerrar_check(rs, u, "recibido")

    def cerrar_check(rs, u, estado):
        """Solo comprobación: el stock ya lo movió el almacén al pedirlo."""
        with lock, con() as c:
            for r in rs:
                c.execute("UPDATE pet SET estado=?, cerrado=?, cerrado_por=? WHERE id=?", (estado, time.time(), u, r["id"]))
        return {"ok": True, "documentos": []}

    # ---------- almacén ----------
    @app.get("/api/traspasos/almacen")
    def de_almacen(request: Request):
        u = current_user(request)
        if not (es_admin(u) or u in ("almacen", "compras")):
            raise HTTPException(403, "No tienes permiso para esto")
        pend = filas("estado='pendiente'")
        listos = filas("estado='preparado'")
        avisos = filas("aviso IS NOT NULL AND aviso != '' AND aviso_cerrado IS NULL")
        hechos = filas("estado IN ('recibido','entregado') AND cerrado > ?", (time.time() - 3 * 86400,))
        for r in pend + listos + avisos + hechos:
            r["horas"] = horas(r, "preparado" if r["estado"] == "preparado" else "creado")
        return {"pendientes": pend, "listos": listos, "avisos": avisos, "hechos": hechos[-60:], "es_almacen": es_almacen(u),
                "telefonos": json.loads(cfg("telefonos", "{}") or "{}") if es_admin(u) else None, "plantilla": cfg("plantilla", "") if es_admin(u) else None,
                "telegram": json.loads(cfg("telegram", "{}") or "{}") if es_admin(u) else None}

    @app.get("/api/traspasos/abiertas")
    def abiertas(request: Request):
        """Para el Panel AC: peticiones abiertas por línea (tipo:id)."""
        current_user(request)
        out = {}
        for r in filas("estado IN ('pendiente','preparado')"):
            out.setdefault(f"{'cliente' if r['para_tipo'] == 'cliente' else 'reposicion'}:{r['para_ref']}", []).append(
                {"tienda": r["tienda"], "qty": r["qty_prep"] if r["estado"] == "preparado" else r["qty"], "estado": r["estado"], "destino": r["destino"]})
        return out

    @app.post("/api/traspasos/recibir")
    async def recibir(request: Request):
        """{ids}: el almacén recibe lo preparado por las tiendas (al almacén) o marca entregado lo directo a cliente. Solo usuario almacén."""
        u = current_user(request)
        if not es_almacen(u):
            raise HTTPException(403, "Solo el usuario almacén puede dar por recibido el material de las tiendas")
        b = await request.json()
        ids = [int(x) for x in b.get("ids") or []]
        rs = [r for r in filas("estado='preparado'") if r["id"] in ids]
        if not rs:
            raise HTTPException(400, "No hay nada preparado con esos datos (recarga)")

        if any(r["destino"] == "directo" and r["para_tipo"] != "cliente" for r in rs):
            raise HTTPException(400, "Lo directo a otra tienda lo da por recibido esa tienda")
        with lock, con() as c:
            for r in rs:
                c.execute("UPDATE pet SET estado=?, cerrado=?, cerrado_por=? WHERE id=?",
                          ("entregado" if r["destino"] == "directo" else "recibido", time.time(), u, r["id"]))
        return {"ok": True, "documentos": []}

    @app.post("/api/traspasos/aviso")
    async def aviso(request: Request):
        """{id, stock_real?}: almacén cierra el aviso; con stock_real corrige el stock de ese artículo en la tienda."""
        u = current_user(request)
        if not es_almacen(u):
            raise HTTPException(403, "Solo el usuario almacén puede corregir el stock desde el aviso")
        b = await request.json()
        r = (filas("id=?", (int(b["id"]),)) or [None])[0]
        if not r:
            raise HTTPException(404, "No existe")

        def ajustar(loc, emp, nuevo_fn):
            q = odoo.search_read("stock.quant", [("product_id", "=", r["product_id"]), ("location_id", "=", loc)], ["quantity"], company_ids=[emp], limit=1)
            antes = q[0]["quantity"] if q else 0
            real = max(0.0, nuevo_fn(antes))
            if q:
                qid = q[0]["id"]
                odoo.call("stock.quant", "write", [emp], ids=[qid], vals={"inventory_quantity": real})
            else:
                qid = odoo.call("stock.quant", "create", [emp], vals_list=[{"product_id": r["product_id"], "location_id": loc, "inventory_quantity": real}])
                qid = qid[0] if isinstance(qid, list) else qid
            odoo.call("stock.quant", "action_apply_inventory", [emp], ids=[qid])
            return antes, real

        def run():
            notas = []
            falta = max(0.0, (r["qty"] or 0) - (r["qty_prep"] or 0))
            if b.get("quitar_ac") and falta > 0 and r["destino"] == "almacen":
                antes, real = ajustar(AC_LOC, DIS, lambda a: a - falta)
                notas.append(f"almacén: quitadas {falta:g} que no llegaron ({antes:g} → {real:g})")
            if b.get("stock_real") not in (None, ""):
                loc, emp = TIENDA_LOC[r["tienda"]]
                antes, real = ajustar(loc, emp, lambda a: float(b["stock_real"]))
                notas.append(f"stock de {NOMBRE[r['tienda']]} corregido a {real:g} (antes {antes:g})")
            nota = ("; ".join(notas) + f" por {nombre_usuario(u)}") if notas else "aviso cerrado sin tocar el stock"
            with lock, con() as c:
                c.execute("UPDATE pet SET aviso_cerrado=?, nota=COALESCE(nota,'') || ? WHERE id=?", (time.time(), nota, r["id"]))
            return {"ok": True, "nota": nota}
        return guard(run)

    @app.post("/api/traspasos/anular")
    async def anular(request: Request):
        """{id}: anula una petición que aún no está preparada (almacén / compras / admin)."""
        u = current_user(request)
        if not (es_admin(u) or u in ("almacen", "compras")):
            raise HTTPException(403, "No tienes permiso para esto")
        b = await request.json()
        r = (filas("id=? AND estado='pendiente'", (int(b["id"]),)) or [None])[0]
        if not r:
            raise HTTPException(400, "Ya no se puede anular (ya está preparada o cerrada)")
        if r["destino"] == "directo":
            raise HTTPException(400, "Lo directo ya se ha servido a su destino: no se puede anular desde aquí. Corrígelo en el pedido o la reposición.")
        loc, emp = TIENDA_LOC[r["tienda"]]
        if emp != DIS:
            raise HTTPException(400, "Lo de Logipaper ya se ha vendido a Distriplus al pedirlo: para anularlo hay que hacer la devolución en Odoo (avisa a administración).")

        def run():
            vals = {"picking_type_id": TRASLADO_AC, "location_id": AC_LOC, "location_dest_id": loc, "company_id": DIS, "move_type": "direct",
                    "origin": f"Panel: anulado lo pedido a {NOMBRE[r['tienda']]}",
                    "move_ids": [[0, 0, {"product_id": r["product_id"], "product_uom_qty": r["qty"], "location_id": AC_LOC, "location_dest_id": loc,
                                         "company_id": DIS}]]}
            pid = odoo.call("stock.picking", "create", [DIS], vals_list=[vals])
            pid = pid[0] if isinstance(pid, list) else pid
            odoo.call("stock.picking", "action_confirm", [DIS], ids=[pid])
            validar_picking(pid, DIS)
            nombre = odoo.search_read("stock.picking", [("id", "=", pid)], ["name"], company_ids=[DIS])[0]["name"]
            with lock, con() as c:
                c.execute("UPDATE pet SET estado='anulado', cerrado=?, cerrado_por=?, nota=COALESCE(nota,'') || ? WHERE id=?",
                          (time.time(), u, f"anulado: vuelve a la tienda con {nombre}", r["id"]))
            avisar(r["tienda"], f"↩️ {NOMBRE[r['tienda']]}: el almacén ya no necesita {r['qty']:g} × {r['producto']}. Vuelve a vuestro stock; no lo preparéis.")
            return {"ok": True, "documento": nombre}
        return guard(run)

    @app.post("/api/traspasos/config")
    async def config(request: Request):
        """{telefonos: {T1, T2, T3, AC}, plantilla}: solo administrador."""
        u = current_user(request)
        if not es_admin(u):
            raise HTTPException(403, "Solo el administrador")
        b = await request.json()
        with lock, con() as c:
            if "telefonos" in b:
                c.execute("INSERT OR REPLACE INTO cfg VALUES ('telefonos', ?)", (json.dumps({k: (v or "").strip() for k, v in (b["telefonos"] or {}).items()}),))
            if "telegram" in b:
                c.execute("INSERT OR REPLACE INTO cfg VALUES ('telegram', ?)", (json.dumps({k: str(v or "").strip() for k, v in (b["telegram"] or {}).items()}),))
            if "plantilla" in b:
                c.execute("INSERT OR REPLACE INTO cfg VALUES ('plantilla', ?)", ((b["plantilla"] or "").strip(),))
        return {"ok": True}

    @app.post("/api/traspasos/prueba")
    async def prueba(request: Request):
        """{destino}: manda un aviso de prueba a esa tienda (solo administrador)."""
        u = current_user(request)
        if not es_admin(u):
            raise HTTPException(403, "Solo el administrador")
        b = await request.json()
        d = b.get("destino") or "AC"
        avisar(d, f"✅ Prueba del panel: así le llegarán a {NOMBRE.get(d, d)} los avisos de material pedido por el almacén.")
        return {"ok": True}

    @app.get("/api/traspasos/contador")
    def contador(request: Request):
        """Para el aviso rojo del menú: lo que me toca hacer a mí."""
        u = current_user(request)
        t = tienda_de(u)
        if t:
            t = "T3" if t == "TL" else t
            return {"n": len(filas("tienda=? AND estado='pendiente'", (t,))) + len(filas("para_tienda=? AND destino='directo' AND estado='preparado'", (t,)))}
        if es_admin(u) or u in ("almacen", "compras"):
            return {"n": len(filas("estado='preparado' AND NOT (destino='directo' AND para_tipo!='cliente')")) +
                    len(filas("aviso IS NOT NULL AND aviso != '' AND aviso_cerrado IS NULL"))}
        return {"n": 0}

    app.state.tr_avisar = avisar

    # ---------- recordatorios: que nada se quede parado ----------
    def bucle():
        time.sleep(120)
        while True:
            try:
                h = int(time.strftime("%H"))
                if 9 <= h <= 19:
                    hoy = time.time() - 20 * 3600
                    for t in TIENDA_LOC:
                        rs = [r for r in filas("tienda=? AND estado='pendiente' AND creado < ?", (t, time.time() - 24 * 3600))
                              if not r.get("recordado") or r["recordado"] < hoy]
                        if rs:
                            avisar(t, f"⏰ {NOMBRE[t]}: tenéis {len(rs)} artículo(s) pedidos por el almacén hace más de un día sin preparar. Miradlo en Mi tienda → «Te piden preparar».")
                            with lock, con() as c:
                                c.executemany("UPDATE pet SET recordado=? WHERE id=?", [(time.time(), r["id"]) for r in rs])
                    rs = [r for r in filas("estado='preparado' AND preparado < ?", (time.time() - 24 * 3600,)) if not r.get("recordado") or r["recordado"] < hoy]
                    if rs:
                        avisar("AC", f"⏰ Hay {len(rs)} artículo(s) preparados en las tiendas hace más de un día sin recoger o sin dar por recibidos. Miradlo en el panel → Traspasos tiendas.")
                        with lock, con() as c:
                            c.executemany("UPDATE pet SET recordado=? WHERE id=?", [(time.time(), r["id"]) for r in rs])
            except Exception as e:
                print("[traspasos]", e, flush=True)
            time.sleep(3600)
    threading.Thread(target=bucle, daemon=True).start()
