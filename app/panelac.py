import re
"""Panel AC (almacén): pedidos de clientes y reposición de tiendas, con stock por ubicación.

Usa las mismas funciones que el Panel AC que Nextdoo instaló en Odoo (módulo folder_AC_panel),
así que validar, cambiar cantidades o crear traspasos hace exactamente lo mismo que allí.
Novedades: borrar y añadir líneas en pedidos de clientes y tiendas, filtro de pedidos completos,
y ver los datos del cliente sin cuenta que la tienda apunta en "Referencia del cliente".
"""
import json
from fastapi import Request, HTTPException


def setup(app, *, odoo, current_user, scope, guard, odoo_url):

    def ctx(request, company):
        u = current_user(request)
        cids, _ = scope(u, company)
        return u, cids

    @app.get("/api/ac/pendientes_prov")
    def ac_pendientes_prov(request: Request, company: str = "all"):
        """Lo que un proveedor no ha traído (borradores «Pendiente de Pxxx»): solo para verlo en almacén."""
        _, cids = ctx(request, company)

        def run():
            pos = odoo.search_read("purchase.order", [("state", "=", "draft"), ("origin", "=ilike", "Pendiente de%")],
                                   ["name", "partner_id", "origin", "date_order", "order_line"], cids, limit=100, order="date_order asc")
            ids = [i for p in pos for i in p["order_line"]]
            ls = odoo.search_read("purchase.order.line", [("id", "in", ids)], ["order_id", "product_id", "name", "product_qty"], cids) if ids else []
            out = {}
            for p in pos:
                pv = out.setdefault(p["partner_id"][0], {"proveedor": p["partner_id"][1], "pedidos": []})
                lin = [{"producto": (l["product_id"] or [0, l["name"]])[1], "qty": l["product_qty"]} for l in ls if l["order_id"][0] == p["id"] and l["product_qty"] > 0]
                if lin:
                    pv["pedidos"].append({"ref": p["name"], "origen": p["origin"], "desde": (p["date_order"] or "")[:10], "lineas": lin})
            return [v for v in out.values() if v["pedidos"]]
        return guard(run)

    @app.get("/api/ac/datos")
    def ac_datos(request: Request, company: str = "all"):
        _, cids = ctx(request, company)

        def run():
            # con Logipaper siempre en el contexto, para que el stock de VP salga también a quien solo ve Distriplus (almacén);
            # los pedidos se filtran luego por la empresa elegida / las permitidas
            d = odoo.call_kw("sale.order", "get_panel_data", [], company_ids=sorted(set(cids) | {4}))
            ids = [o["order_id"] for o in d.get("orders", [])]
            extra = {}
            if ids:
                for r in odoo.search_read("sale.order", [("id", "in", ids)], ["client_order_ref", "note", "company_id", "partner_id"], company_ids=cids):
                    extra[r["id"]] = r
            for o in d.get("orders", []):
                e = extra.get(o["order_id"], {})
                o["ref_cliente"] = e.get("client_order_ref") or ""
            # pedidos de Logipaper (u otra empresa nuestra) cuyo cliente es Distriplus: son compras de Distriplus, van al tablero de Compras
            d["orders"] = [o for o in d.get("orders", []) if not (extra.get(o["order_id"]) and (extra[o["order_id"]].get("company_id") or [1])[0] != 1
                                                                 and (extra[o["order_id"]].get("partner_id") or [0])[0] in propias())]
            # la empresa elegida arriba: el Panel AC de Odoo devuelve las de todas, se filtra aquí
            sel = [int(company)] if str(company).isdigit() and int(company) in cids else cids
            d["orders"] = [o for o in d.get("orders", []) if (extra.get(o["order_id"], {}).get("company_id") or [0])[0] in sel]
            for o in d["orders"]:
                o["empresa"] = ((extra.get(o["order_id"], {}).get("company_id") or [0, ""])[1] or "").split()[0].capitalize()
            try:
                rp = [o["picking_id"] for o in d.get("reposicion", []) if o.get("picking_id")]
                emp_rp = {p["id"]: p["company_id"][0] for p in odoo.search_read("stock.picking", [("id", "in", rp)], ["company_id"], company_ids=TODAS)} if rp else {}
                d["reposicion"] = [o for o in d.get("reposicion", []) if emp_rp.get(o.get("picking_id"), sel[0]) in sel]
            except Exception:
                pass
            quitar_pedidos_entre_empresas(d)
            # reposiciones ya hechas (movimiento validado): el Panel AC de Odoo a veces las sigue dando como pendientes; se ponen como entregadas
            try:
                mids = [l["move_id"] for o in d.get("reposicion", []) for l in o.get("lines", []) if l.get("move_id")]
                hechos_mv = {m["id"] for m in odoo.search_read("stock.move", [("id", "in", mids), ("state", "in", ["done", "cancel"])], ["id"], company_ids=TODAS)} if mids else set()
                for o in d.get("reposicion", []):
                    for l in o.get("lines", []):
                        if l.get("move_id") in hechos_mv:
                            l["qty_delivered"] = l.get("qty_ordered") or l.get("qty_delivered") or 0
                            l["qty_pending"] = 0
            except Exception:
                pass
            # albaranes ya impresos (desde Odoo o desde el panel: Odoo los marca "impreso"): fuera de pendientes de imprimir
            try:
                pids = {x["id"] for k in ("orders", "reposicion") for o in d.get(k, []) for l in o.get("lines", []) for x in (l.get("pending_print_docs") or [])}
                hechos = {p["id"] for p in odoo.search_read("stock.picking", [("id", "in", list(pids)), ("printed", "=", True)], ["id"], company_ids=TODAS)} if pids else set()
                if hechos:
                    for k, model, key in (("orders", "sale.order.line", "line_id"), ("reposicion", "stock.move", "move_id")):
                        for o in d.get(k, []):
                            for l in o.get("lines", []):
                                docs = l.get("pending_print_docs") or []
                                resto = [x for x in docs if x["id"] not in hechos]
                                if len(resto) != len(docs):
                                    l["pending_print_docs"] = resto
                                    try:
                                        odoo.call(model, "write", cids, ids=[l[key]], vals={"ac_pending_print_docs": json.dumps(resto) if resto else False})
                                    except Exception:
                                        pass
            except Exception:
                pass
            # lo ya servido no se enseña: en pedidos servidos en parte (clientes y tiendas) solo quedan las líneas con algo pendiente
            for k in ("orders", "reposicion"):
                for o in d.get(k, []):
                    o["lines"] = [l for l in o.get("lines", []) if (l.get("qty_pending") or 0) > 0.0001 or l.get("pending_print_docs")]
                d[k] = [o for o in d.get(k, []) if o.get("lines")]
            d["odoo_url"] = odoo_url
            d["revisados"] = revisados()
            return d
        return guard(run)

    # --- «revisado por compras»: compras marca las líneas que ya ha revisado; los demás solo lo ven ---
    import os, sqlite3, time as _t
    from pathlib import Path as _P
    _db = _P(os.environ.get("PANEL_DATA", "/data")) / "ac_revisado.db"

    def _con():
        c = sqlite3.connect(_db)
        c.execute("CREATE TABLE IF NOT EXISTS rev (clave TEXT PRIMARY KEY, usuario TEXT, cuando REAL)")
        return c

    def revisados():
        try:
            with _con() as c:
                c.execute("DELETE FROM rev WHERE cuando < ?", (_t.time() - 120 * 86400,))   # lo muy viejo (líneas ya servidas)
                return {k: {"quien": u, "cuando": w} for k, u, w in c.execute("SELECT clave, usuario, cuando FROM rev")}
        except Exception:
            return {}

    @app.post("/api/ac/revisado")
    async def ac_revisado(request: Request):
        """{clave: 'cliente:123' | 'reposicion:456', on: bool}. Solo «compras» y el administrador (lo que despacha él)."""
        u = current_user(request)
        ea = getattr(app.state, "es_admin", None)
        if u != "compras" and not (ea and ea(u)):
            raise HTTPException(403, "Solo compras o el administrador pueden marcar las líneas como revisadas")
        b = await request.json()
        k = str(b.get("clave") or "")[:60]
        if not k:
            raise HTTPException(400, "Falta la línea")
        with _con() as c:
            if b.get("on"):
                c.execute("INSERT OR REPLACE INTO rev VALUES (?,?,?)", (k, u, _t.time()))
            else:
                c.execute("DELETE FROM rev WHERE clave=?", (k,))
        return {"ok": True}

    TODAS = [1, 2, 3, 4, 5]
    cache = {}

    def propias():
        """Partners de nuestras propias empresas (Distriplus, Logipaper, Ingraf, Fermasa…)."""
        if "propias" not in cache:
            cache["propias"] = {c["partner_id"][0] for c in odoo.search_read("res.company", [], ["partner_id"], company_ids=TODAS)}
        return cache["propias"]

    def quitar_pedidos_entre_empresas(d):
        """Los pedidos de compra de Logipaper a 'proveedor' Distriplus son el espejo de los pedidos que nos hace Logipaper:
        no son pedidos a proveedor. Se descuentan de 'en pedido' y la línea deja de salir como 'Ped. prov.' para que compras la pida."""
        lines = [l for o in d.get("orders", []) for l in o.get("lines", [])]
        pids = list({l["product_id"] for l in lines if l.get("qty_on_order")})
        if not pids:
            return
        pol = odoo.search_read("purchase.order.line", [("product_id", "in", pids), ("order_id.state", "in", ["draft", "sent", "to approve", "purchase"])],
                               ["product_id", "product_qty", "qty_received", "partner_id"], company_ids=TODAS, limit=20000)
        real, grupo = {}, {}
        for x in pol:
            pend = max(0, (x.get("product_qty") or 0) - (x.get("qty_received") or 0))
            if not pend:
                continue
            dst = grupo if (x.get("partner_id") or [0])[0] in propias() else real
            dst[x["product_id"][0]] = dst.get(x["product_id"][0], 0) + pend
        estilo = {}
        for l in lines:
            estilo.setdefault(l.get("badge_label"), (l.get("visual_state"), l.get("badge_class")))
        for l in lines:
            g = grupo.get(l["product_id"], 0)
            if not g:
                continue
            l["qty_on_order_grupo"] = g
            l["qty_on_order"] = max(0, round(real.get(l["product_id"], 0), 2))
            if l["qty_on_order"] <= 0 and l.get("prov_requested"):
                l["prov_requested"] = False  # solo lo tiene 'pedido' Logipaper a Distriplus: no hay pedido real a proveedor
            if l.get("badge_label") == "Ped. prov." and l["qty_on_order"] <= 0:
                nuevo = "Falta stock" if sum((l.get("stock_by_loc") or {}).values()) > 0 else "Sin stock"
                vs, bc = estilo.get(nuevo) or ("red", "text-bg-danger")
                l.update(badge_label=nuevo, visual_state=vs, badge_class=bc, pedir_proveedor=True)

    async def body(request):
        try:
            return await request.json()
        except Exception:
            return {}

    @app.post("/api/ac/cantidad")
    async def ac_cantidad(request: Request, company: str = "all"):
        _, cids = ctx(request, company)
        b = await body(request)
        qty = float(b.get("qty", 0))
        if qty <= 0:
            raise HTTPException(400, "Para quitar la línea usa la papelera")
        metodo = "update_reposicion_qty" if b.get("tipo") == "reposicion" else "update_order_line_qty"
        return guard(lambda: {"ok": odoo.call_kw("sale.order", metodo, [int(b["id"]), qty], company_ids=cids)})

    @app.post("/api/ac/borrar")
    async def ac_borrar(request: Request, company: str = "all"):
        _, cids = ctx(request, company)
        b = await body(request)
        lid = int(b["id"])

        def run():
            if b.get("tipo") == "reposicion":
                return {"ok": odoo.call_kw("sale.order", "cancel_reposicion_move", [lid], company_ids=cids)}
            # pedido de cliente: si el pedido no está confirmado se borra la línea; si lo está, se deja a 0
            ln = odoo.search_read("sale.order.line", [("id", "=", lid)], ["state", "qty_delivered"], company_ids=cids)
            if not ln:
                raise HTTPException(404, "Línea no encontrada")
            if ln[0].get("qty_delivered"):
                raise HTTPException(400, "Esta línea ya tiene algo servido: cambia la cantidad a lo servido en lugar de borrarla")
            if ln[0].get("state") in ("draft", "sent"):
                odoo.call("sale.order.line", "unlink", cids, ids=[lid])
            else:
                odoo.call("sale.order.line", "write", cids, ids=[lid], vals={"product_uom_qty": 0})
            return {"ok": True}
        return guard(run)

    @app.get("/api/ac/productos")
    def ac_productos(request: Request, q: str = "", company: str = "all"):
        _, cids = ctx(request, company)
        q = q.strip()
        if len(q) < 2:
            return []
        dom = ["&", ("sale_ok", "=", True), "|", "|", ("name", "ilike", q), ("default_code", "ilike", q), ("barcode", "=", q)]
        return guard(lambda: odoo.search_read("product.product", dom, ["display_name", "default_code", "lst_price"],
                                              company_ids=cids, limit=15))

    @app.post("/api/ac/anadir")
    async def ac_anadir(request: Request, company: str = "all"):
        _, cids = ctx(request, company)
        b = await body(request)
        pid, qty = int(b["product_id"]), float(b.get("qty") or 1)

        def run():
            if b.get("tipo") == "reposicion":
                pk = odoo.search_read("stock.picking", [("id", "=", int(b["id"]))],
                                      ["location_id", "location_dest_id", "company_id", "state"], company_ids=cids)
                if not pk:
                    raise HTTPException(404, "Pedido de tienda no encontrado")
                pk = pk[0]
                pr = odoo.search_read("product.product", [("id", "=", pid)], ["uom_id", "display_name"], company_ids=cids)[0]
                mid = odoo.call("stock.move", "create", cids, vals_list=[{
                    "picking_id": pk["id"], "product_id": pid, "product_uom_qty": qty, "product_uom": pr["uom_id"][0],
                    "location_id": pk["location_id"][0], "location_dest_id": pk["location_dest_id"][0],
                    "company_id": pk["company_id"][0]}])
                if pk["state"] != "draft":
                    # confirma la línea nueva para que aparezca en el panel como el resto
                    odoo.call("stock.picking", "action_confirm", cids, ids=[pk["id"]])
                return {"ok": True}
            odoo.call("sale.order.line", "create", cids, vals_list=[{
                "order_id": int(b["id"]), "product_id": pid, "product_uom_qty": qty}])
            return {"ok": True}
        return guard(run)

    def desde_tienda(b, cen, out):
        """Pedido de cliente del almacén central que se sirve con género de una tienda (T1/T2): el albarán del cliente
        tiene que seguir saliendo del almacén central. Se hace antes un traslado interno tienda → central (validado)
        y la línea se sirve desde el central."""
        TIPO = {34: 16, 40: 25}   # T1/Stock y T2/Stock → su tipo de traslado interno (Distriplus)
        cand = [int(x["id"]) for x in b.get("lineas", []) if any(int(k) in TIPO and float(v or 0) > 0 for k, v in (x.get("transfers") or {}).items())]
        if not cand:
            return
        ls = {l["id"]: l for l in odoo.search_read("sale.order.line", [("id", "in", cand), ("company_id", "=", 1)], ["product_id", "order_id"], company_ids=TODAS)}
        if not ls:
            return
        oids = list({l["order_id"][0] for l in ls.values()})
        central = {o["id"]: o["name"] for o in odoo.search_read("sale.order", [("id", "in", oids), ("warehouse_id", "=", 1)], ["name"], company_ids=[1])}
        por_loc = {}
        for x in b.get("lineas", []):
            l = ls.get(int(x["id"]))
            if not l or l["order_id"][0] not in central:
                continue
            t = x["transfers"]
            for k in list(t):
                if int(k) in TIPO and float(t[k] or 0) > 0:
                    q = float(t.pop(k))
                    t[str(cen)] = float(t.get(str(cen)) or 0) + q
                    por_loc.setdefault(int(k), {"prods": {}, "pedidos": set()})
                    por_loc[int(k)]["prods"][l["product_id"][0]] = por_loc[int(k)]["prods"].get(l["product_id"][0], 0) + q
                    por_loc[int(k)]["pedidos"].add(central[l["order_id"][0]])
        for loc, d in por_loc.items():
            pk = odoo.call("stock.picking", "create", [1], vals_list=[{
                "picking_type_id": TIPO[loc], "location_id": loc, "location_dest_id": cen, "origin": "Panel AC: para " + ", ".join(sorted(d["pedidos"])),
                "move_ids": [[0, 0, {"product_id": p, "product_uom_qty": q, "location_id": loc, "location_dest_id": cen, "name": "Panel AC"}] for p, q in d["prods"].items()]}])
            pk = pk[0] if isinstance(pk, list) else pk
            odoo.call("stock.picking", "action_confirm", [1], ids=[pk])
            for m in odoo.search_read("stock.move", [("picking_id", "=", pk)], ["product_uom_qty"], company_ids=[1]):
                odoo.call("stock.move", "write", [1], ids=[m["id"]], vals={"quantity": m["product_uom_qty"], "picked": True})
            odoo.call("stock.picking", "button_validate", [1], ids=[pk], context={"skip_backorder": True, "skip_sms": True})
            n = odoo.search_read("stock.picking", [("id", "=", pk)], ["name"], company_ids=[1])[0]["name"]
            out["picking_names"].append(f"{n} (cogido de {'Tienda 1' if loc == 34 else 'Tienda 2'} para el almacén central)")

    def desde_vp(b, vp, cen, out):
        """Lo que se coge del almacén VP (Logipaper) no es un traspaso: se hace la venta de Logipaper a Distriplus (precio coste + 5 %).
        Odoo crea solo la compra de Distriplus y su entrada en el almacén central; se validan la salida de VP y esa entrada,
        y lo cogido pasa a servirse desde el central como el resto."""
        import time as _t
        prods = {}
        for tipo, model, clave in (("lineas", "sale.order.line", "order_line_id"), ("reposicion", "stock.move", "move_id")):
            ids = []
            cand = [int(x["id"]) for x in b.get(tipo, []) if float((x.get("transfers") or {}).get(str(vp)) or 0) > 0]
            # solo lo que es de Distriplus; un pedido de la propia Logipaper sale de VP sin venta entre empresas
            de_dis = {r["id"] for r in odoo.search_read(model, [("id", "in", cand), ("company_id", "=", 1)], ["id"], company_ids=TODAS)} if cand else set()
            for x in b.get(tipo, []):
                q = float((x.get("transfers") or {}).get(str(vp)) or 0)
                if q > 0 and int(x["id"]) in de_dis:
                    ids.append((int(x["id"]), q))
                    t = x["transfers"]
                    t[str(cen)] = float(t.get(str(cen)) or 0) + q
                    t.pop(str(vp), None)
            if ids:
                for r in odoo.search_read(model, [("id", "in", [i for i, _ in ids])], ["product_id"], company_ids=TODAS):
                    prods[r["product_id"][0]] = prods.get(r["product_id"][0], 0) + dict(ids)[r["id"]]
        if not prods:
            return
        LOGI, DIS = 4, 1
        dis_partner = odoo.search_read("res.company", [("id", "=", DIS)], ["partner_id"], company_ids=TODAS)[0]["partner_id"][0]
        coste = {p["id"]: p.get("standard_price") or 0 for p in odoo.search_read("product.product", [("id", "in", list(prods))], ["standard_price"], company_ids=[LOGI])}
        so = odoo.call("sale.order", "create", [LOGI], vals_list=[{"partner_id": dis_partner, "company_id": LOGI, "client_order_ref": "Panel AC: cogido del almacén VP",
                                                                   "order_line": [[0, 0, {"product_id": p, "product_uom_qty": q, "price_unit": round(coste.get(p, 0) * 1.05, 4)}] for p, q in prods.items()]}])
        so = so[0] if isinstance(so, list) else so
        odoo.call("sale.order", "action_confirm", [LOGI], ids=[so])
        nso = odoo.search_read("sale.order", [("id", "=", so)], ["name", "picking_ids"], company_ids=[LOGI])[0]

        def validar(pids, emp):
            for pk in odoo.search_read("stock.picking", [("id", "in", pids), ("state", "not in", ["done", "cancel"])], ["id"], company_ids=[emp]):
                for m in odoo.search_read("stock.move", [("picking_id", "=", pk["id"])], ["product_uom_qty"], company_ids=[emp]):
                    odoo.call("stock.move", "write", [emp], ids=[m["id"]], vals={"quantity": m["product_uom_qty"], "picked": True})
                odoo.call("stock.picking", "button_validate", [emp], ids=[pk["id"]], context={"skip_backorder": True, "skip_sms": True})
        validar(nso["picking_ids"], LOGI)
        po = []
        for _ in range(6):   # la compra espejo de Distriplus la crea Odoo al confirmar la venta
            po = odoo.search_read("purchase.order", [("origin", "=", nso["name"]), ("company_id", "=", DIS)], ["name", "picking_ids"], company_ids=[DIS])
            if po:
                break
            _t.sleep(1)
        if po:
            validar(po[0]["picking_ids"], DIS)
        out.setdefault("vp", []).append({"venta": nso["name"], "compra": po[0]["name"] if po else "", "lineas": len(prods)})
        out["picking_names"].append(f"{nso['name']} (Logipaper → Distriplus)" + (f" · {po[0]['name']}" if po else " · ⚠️ falta la compra espejo"))

    @app.post("/api/ac/validar")
    async def ac_validar(request: Request, company: str = "all"):
        _, cids = ctx(request, company)
        b = await body(request)
        out = {"picking_names": [], "documents": []}

        def run():
            vp, cen = int(b.get("vp") or 0), int(b.get("central") or 0)
            if vp and cen:
                desde_vp(b, vp, cen, out)
            if cen:
                desde_tienda(b, cen, out)
            for tipo, metodo, clave in (("lineas", "validate_panel_selection", "order_line_id"),
                                        ("reposicion", "validate_reposicion_selection", "move_id")):
                sel = [{clave: int(x["id"]), "transfers": {str(k): float(v) for k, v in x["transfers"].items() if float(v) > 0}}
                       for x in b.get(tipo, []) if any(float(v) > 0 for v in x.get("transfers", {}).values())]
                if sel:
                    r = odoo.call_kw("sale.order", metodo, [sel], company_ids=cids) or {}
                    if isinstance(r, dict):
                        out["picking_names"] += r.get("picking_names") or []
                        out["documents"] += r.get("documents") or []
            return out
        return guard(run)

    @app.post("/api/admin/pasar_stock")
    async def admin_pasar_stock(request: Request):
        """Solo admin. Pasa unidades de un artículo duplicado al bueno en una ubicación (ajuste de inventario -X / +X).
        {location_id, empresa, de: product_id, a: product_id, cant}"""
        from .main import _solo_admin  # noqa
        _solo_admin(request)
        b = await body(request)
        loc, E, q = int(b["location_id"]), int(b.get("empresa") or 1), float(b["cant"])
        ctx_ = {"inventory_mode": True, "inventory_name": f"Panel: pasar stock de artículo duplicado ({b.get('de')} → {b['a']})"}

        def run():
            qids = []
            for pid, delta in (((int(b["de"]), -q),) if b.get("de") else ()) + ((int(b["a"]), q),):
                qs = odoo.search_read("stock.quant", [("product_id", "=", pid), ("location_id", "=", loc)], ["quantity"], company_ids=[E])
                if qs:
                    odoo.call("stock.quant", "write", [E], ids=[qs[0]["id"]], vals={"inventory_quantity": qs[0]["quantity"] + delta}, context=dict(ctx_))
                    qids.append(qs[0]["id"])
                else:
                    x = odoo.call("stock.quant", "create", [E], vals_list=[{"product_id": pid, "location_id": loc, "inventory_quantity": delta}], context=dict(ctx_))
                    qids.append(x[0] if isinstance(x, list) else x)
            odoo.call("stock.quant", "action_apply_inventory", [E], ids=qids, context=dict(ctx_))
            return {"ok": True}
        return guard(run)

    @app.post("/api/admin/devolver")
    async def admin_devolver(request: Request):
        """Solo admin. Devuelve al proveedor parte de una entrada ya validada (lo que se recibió de más por error):
        {picking_id, empresa, lineas:{product_id: cant}}. Crea la devolución y la valida; así el pedido de compra baja lo recibido."""
        from .main import _solo_admin  # noqa
        _solo_admin(request)
        b = await body(request)
        pid, E = int(b["picking_id"]), [int(b.get("empresa") or 1)]
        quiero = {int(k): float(v) for k, v in (b.get("lineas") or {}).items()}

        def run():
            ctx_ = {"active_id": pid, "active_ids": [pid], "active_model": "stock.picking"}
            w = odoo.call("stock.return.picking", "create", E, vals_list=[{"picking_id": pid}], context=ctx_)
            w = w[0] if isinstance(w, list) else w
            ls = odoo.search_read("stock.return.picking.line", [("wizard_id", "=", w)], ["product_id", "quantity"], company_ids=E)
            if not ls:
                raise HTTPException(400, "Odoo no deja devolver nada de esa entrada")
            for l in ls:
                odoo.call("stock.return.picking.line", "write", E, ids=[l["id"]], vals={"quantity": quiero.get(l["product_id"][0], 0), "to_refund": True} if True else {})
            met = "action_create_returns"
            try:
                r = odoo.call("stock.return.picking", met, E, ids=[w], context=ctx_)
            except Exception as e:
                if "action_create_returns" not in str(e):
                    raise
                r = odoo.call("stock.return.picking", "create_returns", E, ids=[w], context=ctx_)
            nid = (r or {}).get("res_id")
            if not nid:
                raise HTTPException(400, "No se creó la devolución")
            mv = odoo.search_read("stock.move", [("picking_id", "=", nid)], ["product_uom_qty"], company_ids=E)
            for m in mv:
                odoo.call("stock.move", "write", E, ids=[m["id"]], vals={"quantity": m["product_uom_qty"], "picked": True})
            res = odoo.call("stock.picking", "button_validate", E, ids=[nid])
            n = odoo.search_read("stock.picking", [("id", "=", nid)], ["name", "state"], company_ids=E)[0]
            return {"ok": n["state"] == "done", "devolucion": n["name"], "estado": n["state"], "odoo": res if isinstance(res, dict) else None}
        return guard(run)

    @app.post("/api/ac/impreso")
    async def ac_impreso(request: Request, company: str = "all"):
        """Marca los albaranes como impresos (lo que usa el Panel AC para quitarlos de «Pend. imprimir»)."""
        _, cids = ctx(request, company)
        b = await body(request)
        ids = [int(x) for x in b.get("picking_ids") or []]
        T = [1, 2, 3, 4, 5]

        def run():
            import json as _j
            ps = odoo.search_read("stock.picking", [("id", "in", ids)], ["company_id"], company_ids=T) if ids else []
            for p in ps:
                odoo.call("stock.picking", "write", [p["company_id"][0]], ids=[p["id"]], vals={"printed": True})
            # el Panel AC de Odoo guarda en cada línea (ac_pending_print_docs) los albaranes que faltan por imprimir: se quitan esos
            n = 0
            for model, key in (("sale.order.line", "lineas"), ("stock.move", "movimientos")):
                rids = [int(x) for x in b.get(key) or []]
                for pid in ids:   # también las líneas que el navegador aún no tenía (albarán recién creado al validar)
                    try:
                        rids += [x["id"] for x in odoo.search_read(model, [("ac_pending_print_docs", "ilike", f'"id": {pid},')], ["id"], company_ids=T, limit=200)]
                    except Exception:
                        pass
                rids = list(set(rids))
                if not rids:
                    continue
                for r in odoo.search_read(model, [("id", "in", rids)], ["ac_pending_print_docs", "company_id"], company_ids=T):
                    try:
                        docs = _j.loads(r.get("ac_pending_print_docs") or "[]")
                    except Exception:
                        continue
                    resto = [d for d in docs if int(d.get("id") or 0) not in ids]
                    if len(resto) != len(docs):
                        odoo.call(model, "write", [r["company_id"][0]], ids=[r["id"]], vals={"ac_pending_print_docs": _j.dumps(resto) if resto else False})
                        n += 1
            return {"ok": True, "marcados": len(ps), "lineas": n}
        return guard(run)

    @app.get("/api/ac/proveedor/{product_id}")
    def ac_proveedor(product_id: int, request: Request, company: str = "all"):
        _, cids = ctx(request, company)
        def run():
            est = odoo.call_kw("sale.order", "get_purchase_status", [product_id], company_ids=cids)
            if isinstance(est, dict) and isinstance(est.get("po_lines"), list):
                est["po_lines"] = [x for x in est["po_lines"] if x.get("partner_id") not in propias()]  # fuera los de Logipaper a Distriplus
                # solo lo que falta por llegar (el historial de lo ya recibido lía); dos líneas del mismo pedido van juntas
                junt = {}
                for x in est["po_lines"]:
                    if (x.get("qty_pending") or 0) <= 0.0001 or x.get("state") == "cancel":
                        continue
                    k = x.get("po_id")
                    if k in junt:
                        for c in ("qty_ordered", "qty_received", "qty_pending"):
                            junt[k][c] = (junt[k].get(c) or 0) + (x.get(c) or 0)
                        junt[k]["lineas"] = junt[k].get("lineas", 1) + 1
                    else:
                        junt[k] = dict(x)
                est["po_lines"] = list(junt.values())
            prov = odoo.call_kw("sale.order", "get_supplier_info", [product_id], company_ids=cids)
            # Logipaper sí puede salir como proveedor (se le pide a Tienda Logipaper y va a su columna de Compras)
            if isinstance(prov, list):   # el mismo proveedor dos veces en la ficha (de dos empresas): sale una vez, con su mejor precio
                uno = {}
                for x in prov:
                    if not isinstance(x, dict):
                        continue
                    k = x.get("partner_id")
                    if k not in uno or (x.get("price") or 9e9) < (uno[k].get("price") or 9e9):
                        uno[k] = x
                prov = list(uno.values())
            return {"estado": est, "proveedores": prov}
        return guard(run)

    @app.post("/api/ac/proveedor_ficha")
    async def ac_proveedor_ficha(request: Request, company: str = "all"):
        """{product_id, partner_id, price?}: pone ese proveedor en la ficha del artículo (pestaña Compra) para poder pedírselo."""
        _, cids = ctx(request, company)
        b = await body(request)
        pid, part = int(b.get("product_id") or 0), int(b.get("partner_id") or 0)
        if not pid or not part:
            raise HTTPException(400, "Falta el artículo o el proveedor")
        try:
            precio = float(str(b.get("price") or 0).replace(",", "."))
        except ValueError:
            raise HTTPException(400, "Precio no válido")

        def run():
            tm = odoo.search_read("product.product", [("id", "=", pid)], ["product_tmpl_id", "standard_price"], company_ids=[1])[0]
            t = tm["product_tmpl_id"][0]
            ya = odoo.search_read("product.supplierinfo", [("product_tmpl_id", "=", t), ("partner_id", "=", part)], ["id"], company_ids=[1, 2, 3, 4, 5], limit=1)
            if ya:
                if precio:
                    odoo.call("product.supplierinfo", "write", [1], ids=[ya[0]["id"]], vals={"price": precio})
            else:
                odoo.call("product.supplierinfo", "create", [1], vals_list=[{"partner_id": part, "product_tmpl_id": t, "min_qty": 0, "company_id": 1,
                                                                              "price": precio or tm.get("standard_price") or 0}])
            return {"ok": True}
        return guard(run)

    @app.post("/api/ac/proveedor_alta")
    async def ac_proveedor_alta(request: Request):
        """{nombre}: da de alta un proveedor nuevo (empresa, visible en todas las empresas del grupo). Si ya existe con ese nombre, lo devuelve."""
        ctx(request, "all")
        b = await body(request)
        nom = re.sub(r"\s+", " ", b.get("nombre") or "").strip()
        if len(nom) < 2:
            raise HTTPException(400, "Escribe el nombre del proveedor")

        def run():
            ya = odoo.search_read("res.partner", [("name", "=ilike", nom)], ["display_name"], company_ids=[1, 2, 3, 4, 5], limit=1)
            if ya:
                odoo.call("res.partner", "write", [1], ids=[ya[0]["id"]], vals={"supplier_rank": 1})
                return {"id": ya[0]["id"], "nombre": ya[0]["display_name"], "nuevo": False}
            r = odoo.call("res.partner", "create", [1], vals_list=[{"name": nom.upper(), "is_company": True, "supplier_rank": 1, "company_id": False,
                                                                    "comment": "Alta desde el panel (cambio de proveedor)"}])
            nid = r[0] if isinstance(r, list) else r
            return {"id": nid, "nombre": nom.upper(), "nuevo": True}
        return guard(run)

    @app.post("/api/ac/cambiar_proveedor")
    async def ac_cambiar_proveedor(request: Request, company: str = "all"):
        """{pol_id, partner_id, qty, price?, line_id?}: lo que falta por llegar de una compra se quita de ese proveedor y se pide a otro.
        La línea de la compra vieja se queda con lo ya recibido (Compras y almacén dejan de esperarlo) y va a la compra del nuevo proveedor."""
        u, cids = ctx(request, company)
        b = await body(request)
        pol_id, part = int(b.get("pol_id") or 0), int(b.get("partner_id") or 0)
        qty = float(str(b.get("qty") or 0).replace(",", "."))
        if not pol_id or not part or qty <= 0:
            raise HTTPException(400, "Falta la compra, el proveedor o la cantidad")

        def run():
            pl = odoo.search_read("purchase.order.line", [("id", "=", pol_id)], ["product_id", "product_qty", "qty_received", "order_id", "partner_id", "company_id", "state"],
                                  company_ids=[1, 2, 3, 4, 5])
            if not pl:
                raise HTTPException(404, "No encuentro esa línea de compra")
            pl = pl[0]
            emp = pl["company_id"][0]
            falta = (pl["product_qty"] or 0) - (pl["qty_received"] or 0)
            mover = min(qty, falta)
            if mover <= 0:
                raise HTTPException(400, "De esa compra ya no falta nada por llegar")
            if pl["partner_id"][0] == part:
                raise HTTPException(400, "Es el mismo proveedor")
            pid = pl["product_id"][0]
            precio = float(str(b.get("price") or 0).replace(",", ".") or 0)
            # que el nuevo proveedor esté en la ficha del artículo (con su precio) para poder pedírselo
            t = odoo.search_read("product.product", [("id", "=", pid)], ["product_tmpl_id", "standard_price"], company_ids=[emp])[0]
            si = odoo.search_read("product.supplierinfo", [("product_tmpl_id", "=", t["product_tmpl_id"][0]), ("partner_id", "=", part)], ["id"], company_ids=[1, 2, 3, 4, 5], limit=1)
            if si and precio:
                odoo.call("product.supplierinfo", "write", [emp], ids=[si[0]["id"]], vals={"price": precio})
            elif not si:
                odoo.call("product.supplierinfo", "create", [emp], vals_list=[{"partner_id": part, "product_tmpl_id": t["product_tmpl_id"][0], "min_qty": 0,
                                                                               "company_id": emp, "price": precio or t.get("standard_price") or 0}])
            # 1) quitarlo de la compra vieja
            odoo.call("purchase.order.line", "write", [emp], ids=[pol_id], vals={"product_qty": (pl["product_qty"] or 0) - mover})
            # 2) pedirlo al nuevo (se añade a su borrador o crea uno)
            r = odoo.call_kw("sale.order", "ac_create_purchase_order", [pid, part, mover, int(b["line_id"]) if b.get("line_id") else False], company_ids=[emp])
            nuevo_po = (r or {}).get("po_name") or ""
            try:
                odoo.call("purchase.order", "message_post", [emp], ids=[pl["order_id"][0]], message_type="comment", subtype_xmlid="mail.mt_note",
                          body=f"{mover:g} ud de {pl['product_id'][1]} pasadas a otro proveedor ({nuevo_po}) desde el panel por {u}: no llegaban.")
            except Exception:
                pass
            return {"ok": True, "movido": mover, "po_viejo": pl["order_id"][1], "po_nuevo": nuevo_po, "is_new": (r or {}).get("is_new")}
        return guard(run)

    @app.post("/api/ac/pedir")
    async def ac_pedir(request: Request, company: str = "all"):
        _, cids = ctx(request, company)
        b = await body(request)
        qty = float(b.get("qty") or 0)
        if qty <= 0:
            raise HTTPException(400, "Cantidad no válida")
        line = int(b["line_id"]) if b.get("line_id") else False
        return guard(lambda: odoo.call_kw("sale.order", "ac_create_purchase_order",
                                          [int(b["product_id"]), int(b["partner_id"]), qty, line], company_ids=cids))
