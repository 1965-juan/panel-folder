"""Apartado de cada tienda: lo que ha pedido al almacén central (reposiciones desde el botón «Reposición» del TPV)
y los encargos de clientes hechos en la tienda, hasta que el almacén los sirve. Y el acceso a su TPV.
"""
import datetime as dt
import json
import re
import sqlite3
import threading
import time

from fastapi import Request, HTTPException

class _Salta(Exception):
    pass


TARJETA = "TARJETERO"   # diario del datáfono (TPV banco)

TODAS = [1, 2, 3, 4, 5]
# código de tienda -> datos en Odoo
TIENDAS = {
    "T1": {"nombre": "Tienda 1", "empresa": 1, "pos": 2, "almacen": 2, "usuario_odoo": 11, "reposicion": ["Tienda 1"], "caja": "Efectivo Tienda 1", "destino": 34},
    "T2": {"nombre": "Tienda 2", "empresa": 1, "pos": 4, "almacen": 3, "usuario_odoo": 12, "reposicion": ["Tienda 2"], "caja": "Efectivo T2", "destino": 40},
    # el almacén también tiene TPV: solo abre su caja y cobra lo servido (sus pedidos y reposiciones los lleva en Ventas y Panel AC)
    "AC": {"nombre": "Almacén", "empresa": 1, "pos": 1, "almacen": 1, "usuario_odoo": None, "reposicion": [], "caja": "Efectivo Almacén", "solo_cobro": True},
    "T3": {"nombre": "Tienda Logipaper", "empresa": 4, "pos": 5, "almacen": 4, "usuario_odoo": None, "reposicion": ["Tienda Logipaper", "Tienda 3", "LOGIPAPER", "Logipaper"], "caja": "Efectivo Tienda Logipaper",
           # Logipaper es otra empresa: su reposición es una venta de Distriplus a Logipaper (Odoo crea solo la compra y la entrada VP/IN)
           "venta": True, "stock_loc": 46},
}


AC_STOCK = 8        # AC/Stock (Distriplus)
TRASLADO_AC = 51    # Almacén Central: Traslados internos


def setup(app, *, odoo, current_user, scope, guard, odoo_url, tienda_de, data_dir=None):
    lock = threading.Lock()
    db = (data_dir / "tiendas.db") if data_dir else None

    def con():
        c = sqlite3.connect(db, timeout=20)
        c.row_factory = sqlite3.Row
        c.execute("""CREATE TABLE IF NOT EXISTS repo_borrador (id INTEGER PRIMARY KEY AUTOINCREMENT, tienda TEXT, product_id INTEGER, nombre TEXT, ref TEXT,
                     cant REAL, usuario TEXT, cuando REAL)""")
        c.execute("CREATE TABLE IF NOT EXISTS repo_lanzadas (id INTEGER PRIMARY KEY AUTOINCREMENT, tienda TEXT, picking TEXT, lineas INTEGER, usuario TEXT, cuando REAL)")
        # pedidos que el cliente pagará en una tienda (pedido web, por teléfono, correo o en la nave): salen en la lista de cobrar de esa tienda
        c.execute("CREATE TABLE IF NOT EXISTS cobro_tienda (so_id INTEGER PRIMARY KEY, tienda TEXT, ref TEXT, cliente TEXT, usuario TEXT, cuando REAL)")
        return c

    def asignados():
        with con() as c:
            return {r["so_id"]: r["tienda"] for r in c.execute("SELECT so_id, tienda FROM cobro_tienda").fetchall()}

    def ctx(request, t):
        u = current_user(request)
        propia = propia_de(u)
        t = propia or (t or "T1").upper()
        if t not in TIENDAS:
            raise HTTPException(400, "Tienda no válida")
        return u, t

    def propia_de(u):
        return tienda_de(u) or ("AC" if u == "almacen" else None)

    def plazo(s):
        """Contado = se cobra en la tienda al entregar. Si el cliente tiene giro / fin de mes, la tienda solo sirve."""
        n = (s.get("payment_term_id") or [0, ""])[1] or ""
        return {"plazo": n or "Contado", "contado": (not n) or ("contado" in n.lower())}

    @app.get("/api/tienda/datos")
    def datos(request: Request, t: str = ""):
        u, t = ctx(request, t)
        T = TIENDAS[t]

        def run():
            # reposiciones pedidas desde el TPV (las mismas que ve el almacén en el Panel AC → Tiendas)
            rep = []
            try:
                if T.get("solo_cobro"):
                    raise _Salta   # el almacén no tiene reposiciones propias
                d = odoo.call_kw("sale.order", "get_panel_data", [], company_ids=[1, 4])
                for p in d.get("reposicion", []):
                    if any(n.lower() == (p.get("store_name") or "").lower() for n in T["reposicion"]):
                        ls = [{"articulo": l["product_name"], "pedido": l["qty_ordered"], "servido": l.get("qty_delivered") or 0,
                               "pendiente": l["qty_pending"], "estado": l.get("badge_label") or ""} for l in p["lines"] if (l.get("qty_pending") or 0) > 0]
                        if ls:
                            rep.append({"id": p["picking_id"], "ref": p["picking_name"], "fecha": p["date"], "lineas": ls})
            except _Salta:
                pass
            except Exception as e:
                rep = [{"error": str(e)[:200]}]
            # encargos de clientes hechos en la tienda, hasta que el almacén saca el albarán
            dom = [("state", "=", "sale"), ("delivery_status", "in", ["pending", "partial"]), ("company_id", "=", T["empresa"])]
            dom += ([("user_id", "=", T["usuario_odoo"])] if T["usuario_odoo"] else [("warehouse_id", "=", T["almacen"])])
            so = [] if T.get("solo_cobro") else odoo.search_read("sale.order", dom, ["name", "partner_id", "date_order", "amount_total", "client_order_ref", "order_line", "payment_term_id"],
                                  company_ids=[T["empresa"]], order="date_order desc", limit=200)
            lids = [i for s in so for i in s["order_line"]]
            sl = odoo.search_read("sale.order.line", [("id", "in", lids), ("display_type", "=", False)], ["order_id", "product_id", "name", "product_uom_qty", "qty_delivered"],
                                  company_ids=[T["empresa"]]) if lids else []
            por = {}
            for l in sl:
                por.setdefault(l["order_id"][0], []).append({"articulo": (l.get("product_id") or [0, l["name"]])[1], "pedido": l["product_uom_qty"],
                                                            "servido": l["qty_delivered"], "pendiente": max(0, l["product_uom_qty"] - l["qty_delivered"])})
            propias = {c["partner_id"][0] for c in odoo.search_read("res.company", [], ["partner_id"], company_ids=TODAS)}
            so = [s for s in so if s["partner_id"][0] not in propias]   # fuera los pedidos entre nuestras empresas
            enc = [{"id": s["id"], "ref": s["name"], "cliente": s["partner_id"][1], "fecha": (s.get("date_order") or "")[:10], "total": s["amount_total"],
                    "ref_cliente": s.get("client_order_ref") or "", "lineas": por.get(s["id"], []), **plazo(s)} for s in so]
            # servidos (albarán ya sacado) y todavía sin cobrar: se cobran desde aquí, sin pasar por el TPV
            desde = (dt.date.today() - dt.timedelta(days=90)).isoformat()
            asig = asignados()
            mios = [k for k, v in asig.items() if v == t]
            propio = [("user_id", "=", T["usuario_odoo"])] if T["usuario_odoo"] else [("warehouse_id", "=", T["almacen"])]
            dom2 = [("state", "=", "sale"), ("company_id", "=", T["empresa"])]
            dom2 += ["|", ("id", "in", mios), "&", "&", ("delivery_status", "=", "full"), ("date_order", ">=", desde)] + propio
            sv = odoo.search_read("sale.order", dom2, ["name", "partner_id", "date_order", "amount_total", "invoice_status", "invoice_ids", "client_order_ref", "payment_term_id", "delivery_status"],
                                  company_ids=[T["empresa"]], order="date_order desc", limit=200)
            sv = [x for x in sv if x["partner_id"][0] not in propias and asig.get(x["id"], t) == t]   # lo marcado para pagar en otra tienda, sale allí
            ems = {p["id"]: p.get("email") or "" for p in odoo.search_read("res.partner", [("id", "in", list({x["partner_id"][0] for x in sv}))], ["email"],
                                                                            company_ids=TODAS)} if sv else {}
            iids = [i for x in sv for i in x["invoice_ids"]]
            invs = {i["id"]: i for i in odoo.search_read("account.move", [("id", "in", iids)], ["name", "state", "payment_state", "amount_residual", "move_type", "invoice_payment_term_id"],
                                                           company_ids=[T["empresa"]])} if iids else {}
            # plazo del cliente en esta empresa (el pedido a veces no lo lleva y la factura sí: giro / fin de mes → la tienda no cobra)
            pterm = {p["id"]: p.get("property_payment_term_id") for p in odoo.search_read("res.partner", [("id", "in", list({x["partner_id"][0] for x in sv}))],
                                                                                           ["property_payment_term_id"], company_ids=[T["empresa"]])} if sv else {}
            cobrar, vistas = [], set()
            for x in sv:
                fs = [invs[i] for i in x["invoice_ids"] if i in invs and invs[i]["state"] != "cancel" and invs[i]["move_type"] == "out_invoice"]
                pend = sum(f["amount_residual"] for f in fs if f["state"] == "posted" and f["payment_state"] not in ("paid", "in_payment", "reversed"))
                sin_fact = x["invoice_status"] == "to invoice" or (x["id"] in asig and x["invoice_status"] == "no" and not fs)
                if not (sin_fact or pend > 0.009):
                    continue
                term = x.get("payment_term_id") or next((f["invoice_payment_term_id"] for f in fs if f.get("invoice_payment_term_id")), None) or pterm.get(x["partner_id"][0])
                pl = plazo({"payment_term_id": term})
                if not pl["contado"] and x["id"] not in asig:   # giro / fin de mes: a la tienda ni le sale (se cobra por banco)
                    continue
                if x["id"] in asig:
                    pl = {"plazo": pl["plazo"], "contado": True}
                if fs and not sin_fact:   # una factura que agrupa varios pedidos sale una sola vez
                    k = tuple(sorted(f["id"] for f in fs))
                    if k in vistas:
                        continue
                    vistas.add(k)
                cobrar.append({"id": x["id"], "ref": x["name"], "cliente": x["partner_id"][1], "fecha": (x.get("date_order") or "")[:10],
                               "importe": round(pend if fs and not sin_fact else x["amount_total"], 2), "factura": ", ".join(f["name"] for f in fs if f["name"] != "/"),
                               "ref_cliente": x.get("client_order_ref") or "", "email": ems.get(x["partner_id"][0], ""), **pl,
                               "pasa_a_pagar": x["id"] in asig, "servido": x.get("delivery_status") == "full"})
            return {"tienda": t, "nombre": T["nombre"], "por_cobrar": cobrar, "fija": bool(propia_de(u)), "solo_cobro": bool(T.get("solo_cobro")), "tpv": f"{odoo_url}/pos/ui?config_id={T['pos']}",
                    "reposiciones": rep, "encargos": enc, "tiendas": [{"codigo": k, "nombre": v["nombre"]} for k, v in TIENDAS.items()]}
        return guard(run)

    def diario(nombre, empresa):
        j = odoo.search_read("account.journal", [("name", "=", nombre), ("company_id", "=", empresa)], ["id"], company_ids=[empresa], limit=1)
        if not j:
            raise HTTPException(400, f"No encuentro el diario «{nombre}» en Odoo")
        return j[0]["id"]

    @app.post("/api/tienda/preparar_cobro")
    async def preparar_cobro(request: Request):
        """{so_id}: factura lo servido (si falta) para que la tienda lo cobre en el TPV con «Liquidar deuda».
        Así el dinero entra en la sesión de caja del TPV (cuadra el arqueo) y no se vuelve a mover material."""
        b = await request.json()
        u, t = ctx(request, b.get("t") or "")
        T = TIENDAS[t]
        so_id = int(b.get("so_id") or 0)
        E = T["empresa"]

        def run():
            so = odoo.search_read("sale.order", [("id", "=", so_id), ("company_id", "=", E)], ["name", "invoice_status", "user_id", "warehouse_id", "partner_id"],
                                  company_ids=[E])
            if not so:
                raise HTTPException(404, "No encuentro el pedido")
            so = so[0]
            if (T["usuario_odoo"] and (so.get("user_id") or [0])[0] != T["usuario_odoo"]) or (not T["usuario_odoo"] and (so.get("warehouse_id") or [0])[0] != T["almacen"]):
                raise HTTPException(403, "Ese pedido no es de esta tienda")
            ctx_so = {"active_model": "sale.order", "active_ids": [so_id], "active_id": so_id}
            if so["invoice_status"] == "to invoice":
                w = odoo.call("sale.advance.payment.inv", "create", [E], vals_list=[{"advance_payment_method": "delivered", "sale_order_ids": [[6, 0, [so_id]]]}], context=ctx_so)
                w = w[0] if isinstance(w, list) else w
                odoo.call("sale.advance.payment.inv", "create_invoices", [E], ids=[w], context=ctx_so)
            fids_so = odoo.search_read("sale.order", [("id", "=", so_id)], ["invoice_ids"], company_ids=[E])[0]["invoice_ids"]
            dom_f = ["|", ("id", "in", fids_so), ("invoice_origin", "=", so["name"])]
            fs = odoo.search_read("account.move", dom_f + [("move_type", "=", "out_invoice"), ("state", "!=", "cancel"), ("company_id", "=", E)],
                                  ["name", "state"], company_ids=[E])
            borr = [f["id"] for f in fs if f["state"] == "draft"]
            if borr:
                odoo.call("account.move", "action_post", [E], ids=borr)
            fs = odoo.search_read("account.move", dom_f + [("move_type", "=", "out_invoice"), ("state", "=", "posted"), ("company_id", "=", E)],
                                  ["name", "amount_residual", "payment_state"], company_ids=[E])
            pend = [f for f in fs if f["payment_state"] not in ("paid", "in_payment", "reversed") and f["amount_residual"] > 0.009]
            return {"ok": True, "cliente": so["partner_id"][1], "facturas": [f["name"] for f in pend], "importe": round(sum(f["amount_residual"] for f in pend), 2)}
        return guard(run)

    def facturar_so(T, so_id, de_la_tienda=True):
        """Factura lo servido del pedido (si falta) y la contabiliza. Devuelve (pedido, facturas pendientes de cobro)."""
        E = T["empresa"]
        so = odoo.search_read("sale.order", [("id", "=", so_id), ("company_id", "=", E)], ["name", "invoice_status", "user_id", "warehouse_id", "partner_id"],
                              company_ids=[E])
        if not so:
            raise HTTPException(404, "No encuentro el pedido")
        so = so[0]
        so["id"] = so_id
        asg = asignados().get(so_id)
        if de_la_tienda and asg and asg != [k for k, v in TIENDAS.items() if v is T][0]:
            raise HTTPException(403, "Ese pedido está para pagarlo en otra tienda")
        if de_la_tienda and not asg and ((T["usuario_odoo"] and (so.get("user_id") or [0])[0] != T["usuario_odoo"]) or (not T["usuario_odoo"] and (so.get("warehouse_id") or [0])[0] != T["almacen"])):
            raise HTTPException(403, "Ese pedido no es de esta tienda")
        if de_la_tienda and not asg:   # giro / fin de mes: la tienda solo sirve, no cobra (aunque el pedido no lleve el plazo, la factura o el cliente sí)
            x = odoo.search_read("sale.order", [("id", "=", so_id)], ["payment_term_id", "invoice_ids"], company_ids=[E])[0]
            term = x.get("payment_term_id")
            if not term and x.get("invoice_ids"):
                term = next((f["invoice_payment_term_id"] for f in odoo.search_read("account.move", [("id", "in", x["invoice_ids"])], ["invoice_payment_term_id"], company_ids=[E])
                             if f.get("invoice_payment_term_id")), None)
            if not term:
                term = (odoo.search_read("res.partner", [("id", "=", so["partner_id"][0])], ["property_payment_term_id"], company_ids=[E]) or [{}])[0].get("property_payment_term_id")
            if not plazo({"payment_term_id": term})["contado"]:
                raise HTTPException(400, f"{so['partner_id'][1]} paga con {term[1]}: en la tienda solo se sirve, no se cobra.")
        ctx_so = {"active_model": "sale.order", "active_ids": [so_id], "active_id": so_id}
        if so["invoice_status"] == "to invoice":
            w = odoo.call("sale.advance.payment.inv", "create", [E], vals_list=[{"advance_payment_method": "delivered", "sale_order_ids": [[6, 0, [so_id]]]}], context=ctx_so)
            w = w[0] if isinstance(w, list) else w
            odoo.call("sale.advance.payment.inv", "create_invoices", [E], ids=[w], context=ctx_so)
        # las facturas del pedido (por el enlace del pedido, no por el «origen», que a veces queda vacío)
        fids_so = odoo.search_read("sale.order", [("id", "=", so_id)], ["invoice_ids"], company_ids=[E])[0]["invoice_ids"]
        dom_f = ["|", ("id", "in", fids_so), ("invoice_origin", "=", so["name"])]
        fs = odoo.search_read("account.move", dom_f + [("move_type", "=", "out_invoice"), ("state", "!=", "cancel"), ("company_id", "=", E)],
                              ["name", "state"], company_ids=[E])
        borr = [f["id"] for f in fs if f["state"] == "draft"]
        if borr:
            odoo.call("account.move", "action_post", [E], ids=borr)
        fs = odoo.search_read("account.move", dom_f + [("move_type", "=", "out_invoice"), ("state", "=", "posted"), ("company_id", "=", E)],
                              ["name", "amount_residual", "payment_state", "partner_id"], company_ids=[E])
        return so, [f for f in fs if f["payment_state"] not in ("paid", "in_payment", "reversed") and f["amount_residual"] > 0.009]

    def enviar_factura(E, fids):
        tpl = odoo.search_read("mail.template", [("model", "=", "account.move"), "|", ("name", "ilike", "factura"), ("name", "ilike", "invoice")],
                               ["name"], company_ids=[E], order="id", limit=5)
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

    @app.get("/api/tienda/buscar_cobro")
    def buscar_cobro(request: Request, q: str = "", t: str = ""):
        """Facturas pendientes de cobro y albaranes servidos sin facturar de la empresa de la tienda, por cliente, NIF o número.
        Para cobrar en la tienda cualquier cosa (aunque el pedido lo hiciera otra tienda o el almacén) y que el dinero entre en SU caja."""
        u, t = ctx(request, t)
        if propia_de(u):   # las tiendas solo cobran lo suyo (tickets, albaranes y encargos de la tienda), no facturas de empresa
            raise HTTPException(403, "Desde la tienda solo se cobra lo que hace la tienda")
        E = TIENDAS[t]["empresa"]
        q = q.strip()
        if len(q) < 2:
            return []

        def run():
            pq = ["|", "|", ("partner_id.name", "ilike", q), ("partner_id.vat", "ilike", q), ("partner_id.commercial_partner_id.name", "ilike", q)]
            fs = odoo.search_read("account.move", [("company_id", "=", E), ("move_type", "=", "out_invoice"), ("state", "=", "posted"),
                                                   ("payment_state", "in", ["not_paid", "partial"]), "|", ("name", "ilike", q)] + pq,
                                  ["name", "partner_id", "invoice_date", "amount_residual", "invoice_origin", "invoice_payment_term_id"], company_ids=[E], limit=40, order="invoice_date desc")
            sv = odoo.search_read("sale.order", [("company_id", "=", E), ("state", "=", "sale"), ("invoice_status", "=", "to invoice"), ("delivery_status", "in", ["full", "partial"]),
                                                 "|", ("name", "ilike", q)] + pq,
                                  ["name", "partner_id", "date_order", "amount_total", "client_order_ref", "payment_term_id"], company_ids=[E], limit=40, order="date_order desc")
            ems = {p["id"]: p.get("email") or "" for p in odoo.search_read("res.partner", [("id", "in", list({x["partner_id"][0] for x in fs + sv}))], ["email"],
                                                                            company_ids=TODAS)} if fs or sv else {}
            out = [{"tipo": "factura", "id": f["id"], "ref": f["name"], "cliente": f["partner_id"][1], "fecha": f.get("invoice_date") or "", "importe": round(f["amount_residual"], 2),
                    "detalle": f.get("invoice_origin") or "", "plazo": (f.get("invoice_payment_term_id") or [0, ""])[1] or "Contado", "email": ems.get(f["partner_id"][0], "")} for f in fs]
            out += [{"tipo": "albaran", "id": x["id"], "ref": x["name"], "cliente": x["partner_id"][1], "fecha": (x.get("date_order") or "")[:10], "importe": round(x["amount_total"], 2),
                     "detalle": "servido, sin facturar" + (f" · {x['client_order_ref']}" if x.get("client_order_ref") else ""),
                     "plazo": (x.get("payment_term_id") or [0, ""])[1] or "Contado", "email": ems.get(x["partner_id"][0], "")} for x in sv]
            return out
        return guard(run)

    @app.post("/api/tienda/pagar_en")
    async def pagar_en(request: Request):
        """{so_id, tienda: T1|T2|T3|''}: el cliente pagará (y recogerá) en esa tienda. '' = quitar la marca. Para almacén y oficina, no para las tiendas."""
        u = current_user(request)
        if tienda_de(u):
            raise HTTPException(403, "Esto lo marca el almacén o la oficina")
        b = await request.json()
        so_id, t = int(b.get("so_id") or 0), (b.get("tienda") or "").upper()

        def run():
            so = odoo.search_read("sale.order", [("id", "=", so_id)], ["name", "partner_id", "company_id", "amount_total", "state"], company_ids=TODAS)
            if not so:
                raise HTTPException(404, "No encuentro el pedido")
            so = so[0]
            if not t:
                with lock, con() as c:
                    c.execute("DELETE FROM cobro_tienda WHERE so_id=?", (so_id,))
                return {"ok": True}
            if t not in TIENDAS or TIENDAS[t].get("solo_cobro"):
                raise HTTPException(400, "Elige la tienda")
            if TIENDAS[t]["empresa"] != so["company_id"][0]:
                raise HTTPException(400, f"{TIENDAS[t]['nombre']} es de otra empresa: no puede cobrar un pedido de {so['company_id'][1]}")
            with lock, con() as c:
                c.execute("INSERT OR REPLACE INTO cobro_tienda (so_id, tienda, ref, cliente, usuario, cuando) VALUES (?,?,?,?,?,?)",
                          (so_id, t, so["name"], so["partner_id"][1], u, time.time()))
            av = getattr(app.state, "aviso_tienda", None)
            if av:
                av(t, f"💶 {so['partner_id'][1]} pasará por la tienda a pagar el pedido {so['name']} ({so['amount_total']:.2f} €). "
                      "Lo tenéis en el panel: Mi tienda → Servido pendiente de cobrar.")
            return {"ok": True, "tienda": TIENDAS[t]["nombre"]}
        return guard(run)

    @app.get("/api/tienda/pagar_en")
    def pagar_en_lista(request: Request):
        current_user(request)
        with con() as c:
            return [dict(r) for r in c.execute("SELECT * FROM cobro_tienda ORDER BY cuando DESC").fetchall()]

    @app.post("/api/tienda/cobrar")
    async def cobrar(request: Request):
        """{so_id, forma: efectivo|tarjeta, email?}: factura lo servido, lo cobra y envía la factura al cliente, todo sin salir del panel.
        Efectivo: entra como movimiento de la caja abierta del TPV de la tienda (cuenta 570 de su caja), así el arqueo cuadra.
        Tarjeta: pago en el diario del datáfono (TARJETERO) de la empresa de la tienda."""
        b = await request.json()
        u, t = ctx(request, b.get("t") or "")
        T = TIENDAS[t]
        E = T["empresa"]
        forma = (b.get("forma") or "").lower()
        if forma not in ("efectivo", "tarjeta"):
            raise HTTPException(400, "Elige efectivo o tarjeta")
        email = (b.get("email") or "").strip()
        if email and not re.fullmatch(r"[^@\s;,]+@[^@\s;,]+\.[A-Za-z]{2,}", email):
            raise HTTPException(400, "Ese email no parece válido")

        def run():
            ses = None
            if forma == "efectivo":   # antes de facturar nada: sin caja abierta no se puede cobrar en efectivo
                ses = odoo.search_read("pos.session", [("config_id", "=", T["pos"]), ("state", "=", "opened")], ["name", "cash_journal_id"], company_ids=[E], limit=1)
                if not ses or not ses[0].get("cash_journal_id"):
                    raise HTTPException(400, f"La caja del TPV de {T['nombre']} no está abierta. Ábrela primero (botón «Abrir el TPV») para que el efectivo entre en la caja de hoy.")
                ses = ses[0]
            if b.get("factura_ids"):   # una factura cualquiera de la empresa de la tienda (buscada en «Cobrar otra factura o albarán»)
                fs = odoo.search_read("account.move", [("id", "in", [int(x) for x in b["factura_ids"]]), ("company_id", "=", E), ("move_type", "=", "out_invoice"),
                                                       ("state", "=", "posted")], ["name", "amount_residual", "payment_state", "partner_id"], company_ids=[E])
                fs = [f for f in fs if f["payment_state"] not in ("paid", "in_payment", "reversed") and f["amount_residual"] > 0.009]
                if fs and len({f["partner_id"][0] for f in fs}) > 1:
                    raise HTTPException(400, "Cobra las facturas de un cliente cada vez")
                so = {"name": ", ".join(f["name"] for f in fs), "partner_id": fs[0]["partner_id"] if fs else [0, ""]}
            else:
                so, fs = facturar_so(T, int(b.get("so_id") or 0), de_la_tienda=not b.get("libre"))
            if not fs:
                raise HTTPException(400, "Este pedido ya está cobrado")
            total = round(sum(f["amount_residual"] for f in fs), 2)
            fids = [f["id"] for f in fs]
            nombres = ", ".join(f["name"] for f in fs)
            partner = fs[0]["partner_id"][0]
            # apuntes a cobrar (430) de las facturas
            rec = odoo.search_read("account.move.line", [("move_id", "in", fids), ("account_id.account_type", "=", "asset_receivable"), ("reconciled", "=", False)],
                                   ["id", "account_id", "partner_id", "amount_residual"], company_ids=[E])
            if not rec:
                raise HTTPException(400, "No encuentro lo pendiente de cobro de la factura")
            if forma == "efectivo":
                sl = odoo.call("account.bank.statement.line", "create", [E], vals_list=[{
                    "pos_session_id": ses["id"], "journal_id": ses["cash_journal_id"][0], "amount": total, "partner_id": partner,
                    "date": dt.date.today().isoformat(), "payment_ref": f"{ses['name']}-Cobro {nombres} ({so['name']})",
                    "counterpart_account_id": rec[0]["account_id"][0]}], context={"no_retrieve_partner": True})
                sl = sl[0] if isinstance(sl, list) else sl
                mv = odoo.search_read("account.bank.statement.line", [("id", "=", sl)], ["move_id"], company_ids=[E])[0]["move_id"][0]
                contra = odoo.search_read("account.move.line", [("move_id", "=", mv), ("account_id", "=", rec[0]["account_id"][0])], ["id"], company_ids=[E])
                odoo.call("account.move.line", "reconcile", [E], ids=[c["id"] for c in contra] + [r["id"] for r in rec])
            else:
                j = diario(TARJETA, E)
                w = odoo.call("account.payment.register", "create", [E], vals_list=[{"journal_id": j, "payment_date": dt.date.today().isoformat(),
                                                                                    "group_payment": True, "amount": total}],
                              context={"active_model": "account.move", "active_ids": fids})
                w = w[0] if isinstance(w, list) else w
                odoo.call("account.payment.register", "action_create_payments", [E], ids=[w],
                          context={"active_model": "account.move", "active_ids": fids, "dont_redirect_to_payments": True})
            # factura por email al cliente
            if email:
                odoo.call("res.partner", "write", TODAS, ids=[partner], vals={"email": email})
            tiene = email or (odoo.search_read("res.partner", [("id", "=", partner)], ["email"], company_ids=TODAS) or [{}])[0].get("email")
            aviso = enviar_factura(E, fids) if tiene else "el cliente no tiene email: la factura no se ha enviado"
            if so.get("id"):
                with lock, con() as c:
                    c.execute("DELETE FROM cobro_tienda WHERE so_id=?", (so["id"],))
            return {"ok": True, "cliente": so["partner_id"][1], "facturas": nombres, "importe": total, "forma": forma,
                    "enviada": bool(tiene) and not aviso, "aviso": aviso}
        return guard(run)

    # ---------- reposición preparada en el panel (se va llenando y se lanza cuando hay bastante) ----------
    def stock_de(pids, locs):
        q = odoo.search_read("stock.quant", [("product_id", "in", pids), ("location_id", "in", locs)], ["product_id", "location_id", "quantity", "reserved_quantity"],
                             company_ids=TODAS, limit=20000) if pids else []
        out = {}
        for x in q:
            d = out.setdefault(x["product_id"][0], {})
            d[x["location_id"][0]] = d.get(x["location_id"][0], 0) + (x["quantity"] or 0) - (x.get("reserved_quantity") or 0)
        return out

    @app.get("/api/tienda/repo")
    def repo(request: Request, t: str = ""):
        u, t = ctx(request, t)
        T = TIENDAS[t]
        with con() as c:
            ls = [dict(r) for r in c.execute("SELECT * FROM repo_borrador WHERE tienda=? ORDER BY id", (t,)).fetchall()]
            ult = [dict(r) for r in c.execute("SELECT * FROM repo_lanzadas WHERE tienda=? ORDER BY id DESC LIMIT 5", (t,)).fetchall()]
        loc = T.get("destino") or T.get("stock_loc")
        if ls and loc:
            st = guard(lambda: stock_de([l["product_id"] for l in ls], [AC_STOCK, loc]))
            for l in ls:
                l["stock_ac"] = round(st.get(l["product_id"], {}).get(AC_STOCK, 0), 2)
                l["stock_tienda"] = round(st.get(l["product_id"], {}).get(loc, 0), 2)
        return {"lineas": ls, "lanzadas": ult, "puede": bool(loc)}

    @app.get("/api/tienda/buscar")
    def buscar(request: Request, q: str = "", t: str = ""):
        u, t = ctx(request, t)
        q = q.strip()
        if len(q) < 2:
            return []

        def run():
            dom = [("sale_ok", "=", True), "|", "|", ("name", "ilike", q), ("default_code", "ilike", q), ("barcode", "=", q)]
            ps = odoo.search_read("product.product", dom, ["display_name", "default_code", "barcode", "is_storable"], company_ids=[1], limit=40)
            L = TIENDAS[t].get("destino") or TIENDAS[t].get("stock_loc") or AC_STOCK
            st = stock_de([p["id"] for p in ps], [AC_STOCK, L])
            return [{"id": p["id"], "nombre": p["display_name"], "ref": p.get("default_code") or "", "ean": p.get("barcode") or "",
                     "stock_ac": round(st.get(p["id"], {}).get(AC_STOCK, 0), 2), "stock_tienda": round(st.get(p["id"], {}).get(L, 0), 2)}
                    for p in ps]
        return guard(run)

    @app.get("/api/tienda/stock")
    def stock_todas(request: Request, q: str = ""):
        """Comprobar stock: un artículo (código de barras, referencia o nombre) con lo disponible en almacén y en cada tienda."""
        current_user(request)
        q = q.strip()
        if len(q) < 2:
            return []

        def run():
            ps = odoo.search_read("product.product", [("barcode", "=", q)], ["display_name", "default_code", "barcode"], company_ids=TODAS, limit=5) or \
                 odoo.search_read("product.product", [("default_code", "=ilike", q)], ["display_name", "default_code", "barcode"], company_ids=TODAS, limit=5) or \
                 odoo.search_read("product.product", [("sale_ok", "=", True), "|", ("name", "ilike", q), ("default_code", "ilike", q)],
                                  ["display_name", "default_code", "barcode"], company_ids=TODAS, limit=25)
            if not ps:   # códigos de barras secundarios
                try:
                    bs = odoo.search_read("product.barcode", [("name", "=", q)], ["product_id"], company_ids=TODAS, limit=5)
                except Exception:
                    bs = []
                ids = [b["product_id"][0] for b in bs if b.get("product_id")]
                ps = odoo.search_read("product.product", [("id", "in", ids)], ["display_name", "default_code", "barcode"], company_ids=TODAS) if ids else []
            LOCS = {"AC": AC_STOCK, "T1": 34, "T2": 40, "T3": 46}
            st = stock_de([p["id"] for p in ps], list(LOCS.values()))
            qs = odoo.search_read("stock.quant", [("product_id", "in", [p["id"] for p in ps]), ("location_id", "in", list(LOCS.values()))],
                                  ["product_id", "location_id", "reserved_quantity"], company_ids=TODAS, limit=20000) if ps else []
            res = {}
            for x in qs:
                res.setdefault(x["product_id"][0], {}).setdefault(x["location_id"][0], 0)
                res[x["product_id"][0]][x["location_id"][0]] += x.get("reserved_quantity") or 0
            out = []
            for p in ps:
                s = st.get(p["id"], {})
                d = {k: round(max(0, s.get(v, 0)), 2) for k, v in LOCS.items()}
                r = {k + "_res": round(res.get(p["id"], {}).get(v, 0), 2) for k, v in LOCS.items()}
                out.append({"id": p["id"], "nombre": p["display_name"], "ref": p.get("default_code") or "", "ean": p.get("barcode") or "", **d, **r, "total": round(sum(d.values()), 2)})
            return out
        return guard(run)

    @app.post("/api/tienda/repo")
    async def repo_cambiar(request: Request):
        """{t, accion: anadir|cantidad|quitar|vaciar, product_id, nombre, ref, cant, id}"""
        b = await request.json()
        u, t = ctx(request, b.get("t") or "")
        a = b.get("accion")
        with lock, con() as c:
            if a == "anadir":
                pid = int(b["product_id"])
                cant = float(b.get("cant") or 1)
                r = c.execute("SELECT id, cant FROM repo_borrador WHERE tienda=? AND product_id=?", (t, pid)).fetchone()
                if r:
                    c.execute("UPDATE repo_borrador SET cant=? WHERE id=?", (r["cant"] + cant, r["id"]))
                else:
                    c.execute("INSERT INTO repo_borrador (tienda, product_id, nombre, ref, cant, usuario, cuando) VALUES (?,?,?,?,?,?,?)",
                              (t, pid, b.get("nombre") or "", b.get("ref") or "", cant, u, time.time()))
            elif a == "cantidad":
                q = float(b.get("cant") or 0)
                if q <= 0:
                    c.execute("DELETE FROM repo_borrador WHERE id=? AND tienda=?", (int(b["id"]), t))
                else:
                    c.execute("UPDATE repo_borrador SET cant=? WHERE id=? AND tienda=?", (q, int(b["id"]), t))
            elif a == "quitar":
                c.execute("DELETE FROM repo_borrador WHERE id=? AND tienda=?", (int(b["id"]), t))
            elif a == "vaciar":
                c.execute("DELETE FROM repo_borrador WHERE tienda=?", (t,))
            else:
                raise HTTPException(400, "Acción no válida")
        return {"ok": True}

    # ---------- confirmar en la tienda lo que llega del almacén ----------
    # Cuando almacén valida una reposición, en Odoo el material ya está en la tienda. La tienda confirma lo que le ha llegado de verdad:
    # si falta algo, se devuelve en Odoo al almacén (sigue allí físicamente); si llega de más, se trae del almacén. Así cuadra el stock.
    RECEPCION_DESDE = "2026-12-04 00:00:00"   # las reposiciones validadas antes de esta fecha no se piden confirmar

    def con_rec():
        c = con()
        c.execute("""CREATE TABLE IF NOT EXISTS repo_recibidas (picking_id INTEGER PRIMARY KEY, tienda TEXT, picking TEXT, usuario TEXT, cuando REAL,
                     diferencias TEXT, ajuste TEXT)""")
        for col in ("lineas TEXT", "revisado REAL", "revisado_por TEXT"):
            try:
                c.execute(f"ALTER TABLE repo_recibidas ADD COLUMN {col}")
            except Exception:
                pass
        c.execute("""CREATE TABLE IF NOT EXISTS repo_correccion (id INTEGER PRIMARY KEY AUTOINCREMENT, picking_id INTEGER, product_id INTEGER, articulo TEXT,
                     delta REAL, usuario TEXT, cuando REAL, ajuste TEXT)""")
        return c

    def correcciones(pids):
        """Lo que el almacén ha corregido de una reposición ya validada (no tenía el artículo o la cantidad)."""
        if not pids:
            return {}
        with con_rec() as c:
            rs = c.execute(f"SELECT picking_id, product_id, articulo, SUM(delta) d FROM repo_correccion WHERE picking_id IN ({','.join('?' * len(pids))}) GROUP BY picking_id, product_id",
                           list(pids)).fetchall()
        out = {}
        for r in rs:
            out.setdefault(r["picking_id"], {})[r["product_id"]] = (r["d"] or 0, r["articulo"])
        return out

    LOGI_PARTNER = 11149          # LOGIPAPER CASTELLON como cliente de Distriplus
    RECEPCION_DESDE_T3 = "2026-12-15 00:00:00"

    def por_recibir_t3():
        """Tienda Logipaper: lo que el almacén le ha servido (albaranes AC/OUT de Distriplus a Logipaper)."""
        pks = odoo.search_read("stock.picking", [("state", "=", "done"), ("picking_type_code", "=", "outgoing"), ("company_id", "=", 1),
                                                 ("partner_id", "=", LOGI_PARTNER), ("date_done", ">=", RECEPCION_DESDE_T3)],
                               ["name", "date_done", "origin", "move_ids"], company_ids=[1], order="date_done desc", limit=60)
        with con_rec() as c:
            hechas = {r["picking_id"] for r in c.execute("SELECT picking_id FROM repo_recibidas WHERE tienda='T3'").fetchall()}
        pks = [p for p in pks if p["id"] not in hechas]
        mids = [m for p in pks for m in p["move_ids"]]
        mv = odoo.search_read("stock.move", [("id", "in", mids), ("state", "=", "done")], ["picking_id", "product_id", "quantity"], company_ids=[1]) if mids else []
        por = {}
        for m in mv:
            if (m.get("quantity") or 0) > 0:
                por.setdefault(m["picking_id"][0], []).append({"move_id": m["id"], "product_id": m["product_id"][0], "articulo": m["product_id"][1], "enviado": m["quantity"]})
        cor = correcciones([p["id"] for p in pks])
        for pid, cs in cor.items():
            ls = por.setdefault(pid, [])
            for prod, (d, art) in cs.items():
                l = next((x for x in ls if x["product_id"] == prod), None)
                if l:
                    l["enviado"] = round(l["enviado"] + d, 4)
                elif d > 0:
                    ls.append({"move_id": -prod, "product_id": prod, "articulo": art, "enviado": d})
            por[pid] = [x for x in ls if x["enviado"] > 0]
        return [{"id": p["id"], "ref": p["name"], "fecha": (p.get("date_done") or "")[:16], "lineas": por.get(p["id"], []),
                 "corregido": bool(cor.get(p["id"]))} for p in pks if por.get(p["id"])]

    def con_t3():
        c = con()
        c.execute("CREATE TABLE IF NOT EXISTS t3_entrada (out_id INTEGER PRIMARY KEY, out_name TEXT, entrada TEXT, cuando REAL)")
        return c

    def entrada_logipaper(out_id):
        """Un albarán AC/OUT a Logipaper ya validado: su entrada en Logipaper (VP/IN de la compra que crea Odoo) tiene que estar hecha.
        Odoo la valida sola casi siempre (sincronizar entrega/recepción); si no lo ha hecho, se valida aquí con lo que salió del almacén."""
        with con_t3() as c:
            if c.execute("SELECT 1 FROM t3_entrada WHERE out_id=?", (out_id,)).fetchone():
                return
        o = odoo.search_read("stock.picking", [("id", "=", out_id)], ["name", "sale_id", "state", "move_ids"], company_ids=[1])
        if not o or o[0]["state"] != "done" or not o[0].get("sale_id"):
            return
        o = o[0]
        so = o["sale_id"][0]
        pos = odoo.search_read("purchase.order", ["|", ("auto_sale_order_id", "=", so), ("origin", "=", o["sale_id"][1])], ["name", "picking_ids", "state"], company_ids=[4])
        if pos and pos[0]["state"] in ("draft", "sent"):
            odoo.call("purchase.order", "button_confirm", [4], ids=[pos[0]["id"]])
            pos = odoo.search_read("purchase.order", [("id", "=", pos[0]["id"])], ["name", "picking_ids", "state"], company_ids=[4])
        ins = odoo.search_read("stock.picking", [("id", "in", [i for p in pos for i in p["picking_ids"]]), ("state", "not in", ["done", "cancel"])],
                               ["name", "move_ids"], company_ids=[4]) if pos else []
        hecho = "sin compra en Logipaper" if not pos else "Odoo ya la había hecho"
        if ins:
            sal = {}
            for m in odoo.search_read("stock.move", [("id", "in", o["move_ids"]), ("state", "=", "done")], ["product_id", "quantity"], company_ids=[1]):
                sal[m["product_id"][0]] = sal.get(m["product_id"][0], 0) + (m["quantity"] or 0)
            p = ins[0]
            hay = False
            for m in odoo.search_read("stock.move", [("picking_id", "=", p["id"]), ("state", "not in", ["done", "cancel"])], ["product_id", "product_uom_qty"], company_ids=[4]):
                q = min(m["product_uom_qty"], sal.get(m["product_id"][0], 0))
                sal[m["product_id"][0]] = sal.get(m["product_id"][0], 0) - q
                hay = hay or q > 0
                odoo.call("stock.move", "write", [4], ids=[m["id"]], vals={"quantity": q, "picked": q > 0})
            if hay:
                odoo.call("stock.picking", "button_validate", [4], ids=[p["id"]], context={"skip_backorder": True, "skip_sms": True})
                hecho = p["name"]
            else:
                hecho = "nada que entrar"
        with lock, con_t3() as c:
            c.execute("INSERT OR REPLACE INTO t3_entrada (out_id, out_name, entrada, cuando) VALUES (?,?,?,?)", (out_id, o["name"], hecho, time.time()))

    def vigila_t3():
        """Cada 5 min: los albaranes del almacén a Logipaper validados hace más de 5 min, con su entrada en VP hecha."""
        time.sleep(90)
        while True:
            try:
                lim = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() - 300))
                for p in odoo.search_read("stock.picking", [("state", "=", "done"), ("picking_type_code", "=", "outgoing"), ("company_id", "=", 1),
                                                            ("partner_id", "=", LOGI_PARTNER), ("date_done", ">=", RECEPCION_DESDE_T3), ("date_done", "<=", lim)],
                                          ["id"], company_ids=[1], limit=50):
                    try:
                        entrada_logipaper(p["id"])
                    except Exception:
                        pass
            except Exception:
                pass
            time.sleep(300)
    threading.Thread(target=vigila_t3, daemon=True).start()

    def por_recibir(t):
        T = TIENDAS[t]
        if T.get("venta"):
            return por_recibir_t3()
        if not T.get("destino"):
            return []
        pks = odoo.search_read("stock.picking", [("state", "=", "done"), ("location_id", "=", AC_STOCK), ("location_dest_id", "=", T["destino"]),
                                                 ("date_done", ">=", RECEPCION_DESDE), ("origin", "not ilike", "Panel: ajuste recepción")],
                               ["name", "date_done", "origin", "move_ids"], company_ids=[T["empresa"]], order="date_done desc", limit=60)
        with con_rec() as c:
            hechas = {r["picking_id"] for r in c.execute("SELECT picking_id FROM repo_recibidas WHERE tienda=?", (t,)).fetchall()}
        pks = [p for p in pks if p["id"] not in hechas]
        mids = [m for p in pks for m in p["move_ids"]]
        mv = odoo.search_read("stock.move", [("id", "in", mids), ("state", "=", "done")], ["picking_id", "product_id", "quantity"],
                              company_ids=[T["empresa"]]) if mids else []
        por = {}
        for m in mv:
            if (m.get("quantity") or 0) > 0:
                por.setdefault(m["picking_id"][0], []).append({"move_id": m["id"], "product_id": m["product_id"][0], "articulo": m["product_id"][1], "enviado": m["quantity"]})
        cor = correcciones([p["id"] for p in pks])   # lo que el almacén ya ha corregido (no se envía / se envía de más)
        for pid, cs in cor.items():
            ls = por.setdefault(pid, [])
            for prod, (d, art) in cs.items():
                l = next((x for x in ls if x["product_id"] == prod), None)
                if l:
                    l["enviado"] = round(l["enviado"] + d, 4)
                elif d > 0:
                    ls.append({"move_id": -prod, "product_id": prod, "articulo": art, "enviado": d})
            por[pid] = [x for x in ls if x["enviado"] > 0]
        return [{"id": p["id"], "ref": p["name"], "fecha": (p.get("date_done") or "")[:16], "lineas": por.get(p["id"], []),
                 "corregido": bool(cor.get(p["id"]))} for p in pks if por.get(p["id"])]

    @app.get("/api/tienda/recepciones")
    def recepciones(request: Request, t: str = ""):
        u, t = ctx(request, t)
        return guard(lambda: {"pendientes": por_recibir(t)})

    @app.post("/api/tienda/recepcion")
    async def recepcion(request: Request):
        """{t, picking_id, recibido: {move_id: cantidad}}. Sin 'recibido' = ha llegado todo bien."""
        b = await request.json()
        u, t = ctx(request, b.get("t") or "")
        T = TIENDAS[t]
        pid = int(b["picking_id"])

        def run():
            p = next((x for x in por_recibir(t) if x["id"] == pid), None)
            if not p:
                raise HTTPException(400, "Esa reposición ya está confirmada o no es de esta tienda")
            if T.get("venta"):
                entrada_logipaper(pid)   # que el material esté ya en el stock de Logipaper (VP)
            rec = {int(k): float(v or 0) for k, v in (b.get("recibido") or {}).items()}
            menos, mas, dif = [], [], []
            for l in p["lineas"]:
                q = rec.get(l["move_id"], l["enviado"])
                if q < 0:
                    raise HTTPException(400, "Las cantidades no pueden ser negativas")
                d = round(q - l["enviado"], 4)
                if d:
                    dif.append(f"{l['articulo']}: enviado {l['enviado']:g}, llegado {q:g}")
                    (mas if d > 0 else menos).append((l, abs(d)))
            # el stock ya lo movió el almacén al validar: aquí solo se apunta lo que no cuadra y se avisa al almacén, que decide
            quien = str(u).upper()
            nota = (f"Recepción confirmada en {T['nombre']} desde el panel por {quien}: " +
                    ("ha llegado todo correcto." if not dif else "con diferencias (sin mover stock, lo revisa almacén):<br>" + "<br>".join(dif)))
            try:
                odoo.call("stock.picking", "message_post", [1 if T.get("venta") else T["empresa"]], ids=[pid], body=nota, message_type="comment", subtype_xmlid="mail.mt_note")
            except Exception:
                pass
            lineas = [{"product_id": l["product_id"], "articulo": l["articulo"], "d": q * (1 if l in [x for x, _ in mas] else -1)}
                      for l, q in menos + mas]
            with lock, con_rec() as c:
                c.execute("INSERT OR REPLACE INTO repo_recibidas (picking_id, tienda, picking, usuario, cuando, diferencias, ajuste, lineas) VALUES (?,?,?,?,?,?,?,?)",
                          (pid, t, p["ref"], u, time.time(), "\n".join(dif), "", json.dumps(lineas)))
            if dif and getattr(app.state, "tr_avisar", None):
                try:
                    app.state.tr_avisar("AC", f"⚠️ {T['nombre']} ha recibido {p['ref']} con diferencias:\n" + "\n".join("• " + x for x in dif) +
                                        "\nEl stock no se ha tocado: revisadlo en el Panel AC y ajustadlo si hace falta.")
                except Exception:
                    pass
            return {"ok": True, "diferencias": dif, "ajuste": []}
        return guard(run)

    @app.post("/api/tienda/recepciones/ajustar")
    async def recepcion_ajustar(request: Request):
        """{picking_id, ajustar: bool}: almacén revisa una recepción con diferencias. ajustar=True mueve la diferencia
        (lo que no llegó vuelve al almacén; lo que llegó de más sale del almacén). False = cerrar sin tocar el stock."""
        u = current_user(request)
        if tienda_de(u):
            raise HTTPException(403, "Lo revisa el almacén")
        b = await request.json()
        with con_rec() as c:
            r = c.execute("SELECT * FROM repo_recibidas WHERE picking_id=?", (int(b["picking_id"]),)).fetchone()
        if not r or not r["diferencias"]:
            raise HTTPException(404, "No hay diferencias en esa recepción")
        if r["revisado"]:
            raise HTTPException(400, "Ya está revisada")
        T = TIENDAS[r["tienda"]]

        if b.get("ajustar") and T.get("venta"):
            raise HTTPException(400, "Tienda Logipaper es otra empresa: la diferencia se corrige a mano en Odoo (albarán a Logipaper). Pulsa «Cerrar sin tocar» cuando esté.")

        def run():
            hechos = []
            if b.get("ajustar"):
                ls = json.loads(r["lineas"] or "[]")
                for signo, desde, hacia, txt in ((-1, T["destino"], AC_STOCK, "no llegado, vuelve a almacén"), (1, AC_STOCK, T["destino"], "llegado de más")):
                    lista = [(l, abs(l["d"])) for l in ls if (l["d"] < 0) == (signo < 0) and l["d"]]
                    if not lista:
                        continue
                    vals = {"picking_type_id": TRASLADO_AC, "location_id": desde, "location_dest_id": hacia, "company_id": T["empresa"], "move_type": "direct",
                            "origin": f"Panel: ajuste recepción {r['picking']} ({txt})",
                            "move_ids": [[0, 0, {"product_id": l["product_id"], "product_uom_qty": q, "location_id": desde, "location_dest_id": hacia,
                                                 "company_id": T["empresa"]}] for l, q in lista]}
                    nid = odoo.call("stock.picking", "create", [T["empresa"]], vals_list=[vals])
                    nid = nid[0] if isinstance(nid, list) else nid
                    odoo.call("stock.picking", "action_confirm", [T["empresa"]], ids=[nid])
                    for m in odoo.search_read("stock.move", [("picking_id", "=", nid)], ["product_uom_qty"], company_ids=[T["empresa"]]):
                        odoo.call("stock.move", "write", [T["empresa"]], ids=[m["id"]], vals={"quantity": m["product_uom_qty"], "picked": True})
                    odoo.call("stock.picking", "button_validate", [T["empresa"]], ids=[nid], context={"skip_backorder": True, "skip_sms": True})
                    hechos.append(odoo.search_read("stock.picking", [("id", "=", nid)], ["name"], company_ids=[T["empresa"]])[0]["name"])
            with lock, con_rec() as c:
                c.execute("UPDATE repo_recibidas SET revisado=?, revisado_por=?, ajuste=? WHERE picking_id=?",
                          (time.time(), u, ", ".join(hechos) or "revisado sin tocar el stock", r["picking_id"]))
            return {"ok": True, "ajuste": hechos}
        return guard(run)

    def marcar_recibida(nombres, t, u):
        """Traspasos directos de tienda a tienda: la tienda destino ya lo ha recibido en mano; no se le pide confirmar otra vez."""
        if t not in TIENDAS or not nombres:
            return
        for p in odoo.search_read("stock.picking", [("name", "in", list(nombres))], ["name"], company_ids=TODAS):
            with lock, con_rec() as c:
                c.execute("INSERT OR REPLACE INTO repo_recibidas (picking_id, tienda, picking, usuario, cuando, diferencias, ajuste) VALUES (?,?,?,?,?,?,?)",
                          (p["id"], t, p["name"], u, time.time(), "", "traspaso directo de tienda"))
    app.state.tienda_marcar_recibida = marcar_recibida

    @app.get("/api/tienda/preparados")
    def preparados(request: Request):
        """Para el almacén: lo validado para cada tienda que la tienda todavía no ha confirmado, para poder corregirlo."""
        u = current_user(request)
        if tienda_de(u):
            raise HTTPException(403, "Lo ve el almacén")

        def run():
            out = []
            for t in ("T1", "T2", "T3"):
                try:
                    for p in por_recibir(t):
                        out.append({**p, "tienda": t, "nombre": TIENDAS[t]["nombre"], "editable": not TIENDAS[t].get("venta")})
                except Exception as e:
                    out.append({"tienda": t, "nombre": TIENDAS[t]["nombre"], "error": str(e)[:200], "lineas": []})
            return out
        return guard(run)

    @app.post("/api/tienda/preparados/corregir")
    async def preparados_corregir(request: Request):
        """{t, picking_id, cantidades: {product_id: nueva}}: el almacén no ha podido mandar todo lo validado.
        Lo que no se manda vuelve al stock del almacén (o sale más si se sube) y la tienda ve ya la cantidad buena para confirmar."""
        u = current_user(request)
        if tienda_de(u):
            raise HTTPException(403, "Lo corrige el almacén")
        b = await request.json()
        t = b.get("t")
        if t not in ("T1", "T2"):
            raise HTTPException(400, "La Tienda Logipaper es otra empresa: su reposición se corrige en Odoo, en el albarán a Logipaper")
        T = TIENDAS[t]
        pid = int(b["picking_id"])

        def run():
            p = next((x for x in por_recibir(t) if x["id"] == pid), None)
            if not p:
                raise HTTPException(400, "Esa reposición ya la ha confirmado la tienda: corrígela desde las diferencias de recepción")
            actual = {l["product_id"]: l for l in p["lineas"]}
            cambios = []
            for k, v in (b.get("cantidades") or {}).items():
                prod = int(k)
                l = actual.get(prod)
                if not l:
                    continue
                q = float(v or 0)
                if q < 0:
                    raise HTTPException(400, "Las cantidades no pueden ser negativas")
                d = round(q - l["enviado"], 4)
                if d:
                    cambios.append((l, d))
            if not cambios:
                return {"ok": True, "cambios": 0, "ajuste": []}
            hechos = []
            for signo, desde, hacia, txt in ((-1, T["destino"], AC_STOCK, "no se envía, vuelve al almacén"), (1, AC_STOCK, T["destino"], "se envía de más")):
                lista = [(l, abs(d)) for l, d in cambios if (d < 0) == (signo < 0)]
                if not lista:
                    continue
                vals = {"picking_type_id": TRASLADO_AC, "location_id": desde, "location_dest_id": hacia, "company_id": T["empresa"], "move_type": "direct",
                        "origin": f"Panel: ajuste recepción {p['ref']} (corrección del almacén: {txt})",
                        "move_ids": [[0, 0, {"product_id": l["product_id"], "product_uom_qty": q, "location_id": desde, "location_dest_id": hacia,
                                             "company_id": T["empresa"]}] for l, q in lista]}
                nid = odoo.call("stock.picking", "create", [T["empresa"]], vals_list=[vals])
                nid = nid[0] if isinstance(nid, list) else nid
                odoo.call("stock.picking", "action_confirm", [T["empresa"]], ids=[nid])
                for m in odoo.search_read("stock.move", [("picking_id", "=", nid)], ["product_uom_qty"], company_ids=[T["empresa"]]):
                    odoo.call("stock.move", "write", [T["empresa"]], ids=[m["id"]], vals={"quantity": m["product_uom_qty"], "picked": True})
                odoo.call("stock.picking", "button_validate", [T["empresa"]], ids=[nid], context={"skip_backorder": True, "skip_sms": True})
                hechos.append(odoo.search_read("stock.picking", [("id", "=", nid)], ["name"], company_ids=[T["empresa"]])[0]["name"])
            aj = ", ".join(hechos)
            with lock, con_rec() as c:
                for l, d in cambios:
                    c.execute("INSERT INTO repo_correccion (picking_id, product_id, articulo, delta, usuario, cuando, ajuste) VALUES (?,?,?,?,?,?,?)",
                              (pid, l["product_id"], l["articulo"], d, u, time.time(), aj))
            txt = "<br>".join(f"{l['articulo']}: {l['enviado']:g} → {l['enviado'] + d:g}" for l, d in cambios)
            try:
                odoo.call("stock.picking", "message_post", [T["empresa"]], ids=[pid], body=f"Corregido por el almacén desde el panel ({u}) antes de que llegue a la tienda:<br>{txt}<br>Ajuste: {aj}",
                          message_type="comment", subtype_xmlid="mail.mt_note")
            except Exception:
                pass
            return {"ok": True, "cambios": len(cambios), "ajuste": hechos}
        return guard(run)

    @app.get("/api/tienda/recepciones/diferencias")
    def recepciones_dif(request: Request, dias: int = 30):
        """Para almacén/administración: reposiciones que la tienda ha confirmado con diferencias."""
        current_user(request)
        with con_rec() as c:
            rs = [dict(r) for r in c.execute("SELECT * FROM repo_recibidas WHERE diferencias != '' AND (revisado IS NULL OR cuando >= ?) ORDER BY revisado IS NOT NULL, cuando DESC",
                                             (time.time() - dias * 86400,)).fetchall()]
        return rs

    @app.post("/api/tienda/repo/lanzar")
    async def repo_lanzar(request: Request):
        """Lanza la reposición: crea en Odoo el mismo traslado que hace el botón «Reposición» del TPV (AC → tienda) y lo confirma.
        Aparece en el Panel AC del almacén, en Tiendas."""
        b = await request.json()
        u, t = ctx(request, b.get("t") or "")
        T = TIENDAS[t]
        if not T.get("destino") and not T.get("venta"):
            raise HTTPException(400, "La reposición de esta tienda todavía se pide desde su TPV")
        with con() as c:
            ls = [dict(r) for r in c.execute("SELECT * FROM repo_borrador WHERE tienda=? ORDER BY id", (t,)).fetchall()]
        if not ls:
            raise HTTPException(400, "La reposición está vacía")

        def precio_grupo(pid):
            """Venta entre empresas: coste + 5 %. Coste = precio de la última compra a proveedor (no a nuestras empresas); si no hay, el coste de la ficha."""
            pl = odoo.search_read("purchase.order.line", [("product_id", "=", pid), ("order_id.state", "in", ["purchase", "done"]),
                                                          ("partner_id", "not in", [1, LOGI_PARTNER]), ("price_unit", ">", 0)],
                                  ["price_unit", "discount", "product_qty", "product_uom_id", "price_subtotal"], company_ids=TODAS, order="id desc", limit=1)
            ud = odoo.search_read("product.product", [("id", "=", pid)], ["uom_id"], company_ids=[1])[0]["uom_id"][0]
            pl = [x for x in pl if (x.get("product_uom_id") or [0])[0] == ud]   # comprado en cajas u otra unidad: se usa el coste de la ficha
            c = pl[0]["price_unit"] * (1 - (pl[0].get("discount") or 0) / 100) if pl else (odoo.search_read("product.product", [("id", "=", pid)], ["standard_price"], company_ids=[1])[0]["standard_price"] or 0)
            return round(c * 1.05, 4)

        def run_venta():
            # Logipaper: pedido de venta de Distriplus (almacén central) a Logipaper. En el Panel AC sale en TL como una tienda más;
            # Odoo crea solo la compra en Logipaper y su entrada VP/IN, que se valida al servir el almacén.
            vals = {"partner_id": LOGI_PARTNER, "company_id": 1, "warehouse_id": 1, "origin": f"Reposicion TPV - {T['nombre']}",
                    "client_order_ref": f"Reposición {T['nombre']}",
                    "order_line": [[0, 0, {"product_id": l["product_id"], "product_uom_qty": l["cant"], "price_unit": precio_grupo(l["product_id"]), "discount": 0}] for l in ls]}
            sid = odoo.call("sale.order", "create", [1], vals_list=[vals])
            sid = sid[0] if isinstance(sid, list) else sid
            odoo.call("sale.order", "action_confirm", [1], ids=[sid])
            nombre = odoo.search_read("sale.order", [("id", "=", sid)], ["name"], company_ids=[1])[0]["name"]
            try:   # la compra que crea Odoo en Logipaper sale en borrador: se confirma para que tenga su entrada VP/IN
                for po in odoo.search_read("purchase.order", [("auto_sale_order_id", "=", sid), ("state", "in", ["draft", "sent"])], ["id"], company_ids=[4]):
                    odoo.call("purchase.order", "button_confirm", [4], ids=[po["id"]])
            except Exception:
                pass
            with lock, con() as c:
                c.execute("DELETE FROM repo_borrador WHERE tienda=?", (t,))
                c.execute("INSERT INTO repo_lanzadas (tienda, picking, lineas, usuario, cuando) VALUES (?,?,?,?,?)", (t, nombre, len(ls), u, time.time()))
            return {"ok": True, "picking": nombre, "lineas": len(ls)}
        if T.get("venta"):
            return guard(run_venta)

        def run():
            vals = {"picking_type_id": TRASLADO_AC, "location_id": AC_STOCK, "location_dest_id": T["destino"], "origin": f"Reposicion TPV - {T['nombre']}",
                    "company_id": 1, "move_type": "direct",
                    "move_ids": [[0, 0, {"product_id": l["product_id"], "product_uom_qty": l["cant"], "location_id": AC_STOCK, "location_dest_id": T["destino"],
                                         "company_id": 1}] for l in ls]}
            if T.get("usuario_odoo"):
                vals["user_id"] = T["usuario_odoo"]
            pid = odoo.call("stock.picking", "create", [1], vals_list=[vals])
            pid = pid[0] if isinstance(pid, list) else pid
            odoo.call("stock.picking", "action_confirm", [1], ids=[pid])
            nombre = odoo.search_read("stock.picking", [("id", "=", pid)], ["name"], company_ids=[1])[0]["name"]
            with lock, con() as c:
                c.execute("DELETE FROM repo_borrador WHERE tienda=?", (t,))
                c.execute("INSERT INTO repo_lanzadas (tienda, picking, lineas, usuario, cuando) VALUES (?,?,?,?,?)", (t, nombre, len(ls), u, time.time()))
            return {"ok": True, "picking": nombre, "lineas": len(ls)}
        return guard(run)

    # ---------- encargos que ya han llegado a la tienda: avisar al cliente y entregar ----------
    INICIO_LLEGADOS = "2026-12-14"   # solo lo servido desde que existe esto (lo anterior ya se entregó)
    with con() as c:
        c.execute("CREATE TABLE IF NOT EXISTS llegado_aviso (id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER, tienda TEXT, canal TEXT, usuario TEXT, cuando REAL)")
        c.execute("CREATE TABLE IF NOT EXISTS llegado_entregado (order_id INTEGER PRIMARY KEY, tienda TEXT, usuario TEXT, cuando REAL)")
        c.execute("CREATE TABLE IF NOT EXISTS llegado_notificado (order_id INTEGER PRIMARY KEY, tienda TEXT, cuando REAL)")
        c.execute("CREATE TABLE IF NOT EXISTS llegado_incluir (order_id INTEGER PRIMARY KEY, tienda TEXT, usuario TEXT, cuando REAL)")

    def llegados(t):
        T = TIENDAS[t]
        if T.get("solo_cobro"):
            return []
        dom = [("state", "=", "sale"), ("delivery_status", "in", ["partial", "full"]), ("company_id", "=", T["empresa"]), ("date_order", ">=", "2026-09-01")]
        dom += ([("user_id", "=", T["usuario_odoo"])] if T["usuario_odoo"] else [("warehouse_id", "=", T["almacen"])])
        so = odoo.search_read("sale.order", dom, ["name", "partner_id", "date_order", "amount_total", "payment_term_id", "picking_ids", "delivery_status",
                                                  "invoice_ids", "client_order_ref"], company_ids=[T["empresa"]], order="date_order desc", limit=300)
        propias = {c["partner_id"][0] for c in odoo.search_read("res.company", [], ["partner_id"], company_ids=TODAS)}
        so = [s for s in so if s["partner_id"][0] not in propias]
        with con() as c:
            fuera = {r[0] for r in c.execute("SELECT order_id FROM llegado_entregado WHERE tienda=?", (t,)).fetchall()}
            incl = [r[0] for r in c.execute("SELECT order_id FROM llegado_incluir WHERE tienda=?", (t,)).fetchall()]
            avs = {}
            for r in c.execute("SELECT order_id, canal, cuando FROM llegado_aviso WHERE tienda=? ORDER BY cuando", (t,)).fetchall():
                avs.setdefault(r[0], []).append({"canal": r[1], "cuando": r[2]})
        if incl:   # pedidos anteriores que la tienda ha añadido a mano por su número
            ya = {s["id"] for s in so}
            so += [x for x in odoo.search_read("sale.order", [("id", "in", [i for i in incl if i not in ya])], ["name", "partner_id", "date_order", "amount_total",
                   "payment_term_id", "picking_ids", "delivery_status", "invoice_ids", "client_order_ref"], company_ids=[T["empresa"]])]
        so = [s for s in so if s["id"] not in fuera]
        pids = [p for s in so for p in s["picking_ids"]]
        pk = odoo.search_read("stock.picking", [("id", "in", pids), ("state", "=", "done"), ("picking_type_code", "=", "outgoing"),
                                                "|", ("date_done", ">=", INICIO_LLEGADOS), ("sale_id", "in", incl or [0])], ["date_done", "sale_id"],
                                 company_ids=[T["empresa"]]) if pids else []
        llego = {}
        for p in pk:
            if p.get("sale_id"):
                llego[p["sale_id"][0]] = max(llego.get(p["sale_id"][0], ""), p["date_done"] or "")
        so = [s for s in so if s["id"] in llego]
        if so:   # «Tipo de entrega: Envío directo al cliente» lo lleva el repartidor: no hay que avisar para recoger
            directo = {l["order_id"][0] for l in odoo.search_read("sale.order.line", [("order_id", "in", [s["id"] for s in so]),
                                                                                    ("name", "=ilike", "Tipo de entrega: Envío directo%")], ["order_id"], company_ids=[T["empresa"]])}
            # «Envío directo al cliente»: lo entrega el almacén con su albarán → a la tienda no le sale
            so = [s for s in so if s["id"] not in directo]
        iids = [i for s in so for i in s["invoice_ids"]]
        pag = {f["id"]: f["payment_state"] for f in odoo.search_read("account.move", [("id", "in", iids), ("state", "=", "posted")], ["payment_state"],
                                                                      company_ids=[T["empresa"]])} if iids else {}
        pts = {p["id"]: p for p in odoo.search_read("res.partner", [("id", "in", list({s["partner_id"][0] for s in so}))],
                                                    ["email", "phone", "street", "city", "child_ids", "parent_id"], company_ids=[T["empresa"]])} if so else {}
        # si la ficha no tiene teléfono / email, se miran sus contactos (persona de la empresa)
        hijos = [h for p in pts.values() for h in p.get("child_ids") or []]
        hs = odoo.search_read("res.partner", [("id", "in", hijos)], ["name", "email", "phone", "parent_id"], company_ids=[T["empresa"]]) if hijos else []
        for p in pts.values():
            cs = [h for h in hs if h.get("parent_id") and h["parent_id"][0] == p["id"]]
            p["contactos"] = [{"nombre": h["name"], "telefono": h.get("phone") or "", "email": h.get("email") or ""} for h in cs if h.get("phone") or h.get("email")][:3]
            if not p.get("phone"):
                p["phone"] = next((h["phone"] for h in cs if h.get("phone")), "")
            if not p.get("email"):
                p["email"] = next((h["email"] for h in cs if h.get("email")), "")
        out = []
        for s in so:
            pl = plazo(s)
            if pl["contado"] and s["invoice_ids"] and all(pag.get(i) in ("paid", "in_payment") for i in s["invoice_ids"] if i in pag) and any(i in pag for i in s["invoice_ids"]):
                continue   # contado ya cobrado: el cliente ya se lo llevó
            p = pts.get(s["partner_id"][0], {})
            out.append({"id": s["id"], "ref": s["name"], "cliente": s["partner_id"][1], "ref_cliente": s.get("client_order_ref") or "",
                        "llego": llego[s["id"]], "parcial": s["delivery_status"] == "partial", "total": s["amount_total"],
                        "email": (p.get("email") or "").strip(), "telefono": re.sub(r"[^\d+]", "", p.get("phone") or ""),
                        "telefono_ver": p.get("phone") or "", "direccion": ", ".join(x for x in [p.get("street") or "", p.get("city") or ""] if x),
                        "contactos": p.get("contactos") or [],
                        "avisos": avs.get(s["id"], []), "directo": bool(s.get("_directo")), **pl})
        return sorted(out, key=lambda x: x["llego"], reverse=True)

    @app.get("/api/tienda/llegados")
    def llegados_ver(request: Request, t: str = ""):
        _u, t = ctx(request, t)
        return guard(lambda: llegados(t))

    @app.post("/api/tienda/llegados/avisar")
    async def llegados_avisar(request: Request):
        """{t, id, canal: email|whatsapp}: email → se lo manda el panel desde info@; whatsapp → la tienda lo envía (se abre WhatsApp) y aquí se apunta."""
        b = await request.json()
        u, t = ctx(request, b.get("t") or "")
        T = TIENDAS[t]
        oid, canal = int(b["id"]), b.get("canal")
        if canal not in ("email", "whatsapp"):
            raise HTTPException(400, "Canal no válido")

        def run():
            x = next((x for x in llegados(t) if x["id"] == oid), None)
            if not x:
                raise HTTPException(404, "Ese encargo no está en la lista de esta tienda")
            if canal == "email":
                if not x["email"]:
                    raise HTTPException(400, f"{x['cliente']} no tiene email en su ficha")
                import html as _h
                body = (f'<div style="font-family:Arial,sans-serif;font-size:14px"><p>Hola:</p>'
                        f'<p>Le informamos de que su pedido <b>{_h.escape(x["ref"])}</b>{" (" + _h.escape(x["ref_cliente"]) + ")" if x["ref_cliente"] else ""} '
                        f'{"ya está en parte" if x["parcial"] else "ya está"} disponible en <b>Folder {_h.escape(T["nombre"])}</b>. Puede pasar a recogerlo cuando le venga bien.</p>'
                        f'<p>Un saludo,<br><b>Folder Castellón</b></p></div>')
                m = odoo.call("mail.mail", "create", [T["empresa"]], vals_list=[{
                    "subject": f"Su pedido {x['ref']} ya está en Folder {T['nombre']}", "email_from": "Folder Castellón <info@foldercastellon.es>",
                    "reply_to": "info@foldercastellon.es", "email_to": x["email"], "body_html": body, "auto_delete": False, "model": "sale.order", "res_id": oid}])
                m = m[0] if isinstance(m, list) else m
                odoo.call("mail.mail", "send", [T["empresa"]], ids=[m])
            with lock, con() as c:
                c.execute("INSERT INTO llegado_aviso (order_id, tienda, canal, usuario, cuando) VALUES (?,?,?,?,?)", (oid, t, canal, u, time.time()))
            try:
                odoo.call("sale.order", "message_post", [T["empresa"]], ids=[oid], body=f"Panel ({T['nombre']}): cliente avisado por {canal} de que su pedido ya está en la tienda")
            except Exception:
                pass
            return llegados(t)
        return guard(run)

    @app.post("/api/tienda/llegados/entregado")
    async def llegados_entregado(request: Request):
        b = await request.json()
        u, t = ctx(request, b.get("t") or "")
        with lock, con() as c:
            c.execute("INSERT OR REPLACE INTO llegado_entregado (order_id, tienda, usuario, cuando) VALUES (?,?,?,?)", (int(b["id"]), t, u, time.time()))
        return guard(lambda: llegados(t))

    def vigila_llegados():
        """Cada 5 minutos: si a una tienda le ha llegado un encargo de cliente, se lo avisa por Telegram (una sola vez)."""
        time.sleep(60)
        while True:
            try:
                fav = getattr(app.state, "aviso_tienda", None)
                for t in ("T1", "T2", "T3"):
                    ls = llegados(t)
                    with con() as c:
                        ya = {r[0] for r in c.execute("SELECT order_id FROM llegado_notificado WHERE tienda=?", (t,)).fetchall()}
                    nuevos = [x for x in ls if x["id"] not in ya and not x.get("directo")]
                    if not nuevos:
                        continue
                    with lock, con() as c:
                        for x in nuevos:
                            c.execute("INSERT OR IGNORE INTO llegado_notificado (order_id, tienda, cuando) VALUES (?,?,?)", (x["id"], t, time.time()))
                    if fav:
                        fav(t, f"📦 {TIENDAS[t]['nombre']}: ha llegado material de {len(nuevos)} encargo(s) de cliente:\n" +
                            "\n".join(f"• {x['ref']} · {x['cliente']}{' (falta parte)' if x['parcial'] else ''}" for x in nuevos[:20]) +
                            "\nAvisad al cliente desde el panel → Mi tienda → «Ha llegado: avisar al cliente».")
            except Exception:
                pass
            time.sleep(300)
    threading.Thread(target=vigila_llegados, daemon=True).start()

    # ---------- Panel AC: consulta por correo al cliente sobre su pedido ----------
    def _pedido_cliente(request, oid):
        u = current_user(request)
        if propia_de(u):
            raise HTTPException(403, "Desde la tienda no")
        so = odoo.search_read("sale.order", [("id", "=", int(oid))], ["name", "partner_id", "company_id", "client_order_ref"], company_ids=TODAS)
        if not so:
            raise HTTPException(404, "Pedido no encontrado")
        return u, so[0]

    @app.get("/api/ac/correo_cliente")
    def correo_cliente_ver(request: Request, order_id: int):
        def run():
            _u, so = _pedido_cliente(request, order_id)
            p = odoo.search_read("res.partner", [("id", "=", so["partner_id"][0])], ["email", "child_ids", "commercial_partner_id"], company_ids=TODAS)[0]
            ids = list(set((p.get("child_ids") or []) + [p["commercial_partner_id"][0]]))
            otros = [x["email"].strip() for x in odoo.search_read("res.partner", [("id", "in", ids), ("email", "!=", False)], ["email"], company_ids=TODAS)]
            em = (p.get("email") or "").strip()
            return {"email": em or (otros[0] if otros else ""), "otros": sorted({o for o in otros if o and o != em})[:6]}
        return guard(run)

    @app.post("/api/ac/correo_cliente")
    async def correo_cliente_enviar(request: Request):
        b = await request.json()

        def run():
            u, so = _pedido_cliente(request, b.get("order_id"))
            to, txt = (b.get("email") or "").strip(), (b.get("mensaje") or "").strip()
            if "@" not in to or not txt:
                raise HTTPException(400, "Falta el email o el mensaje")
            import html as _h
            cuerpo = "<br>".join(_h.escape(x) for x in txt.split("\n"))
            body = (f'<div style="font-family:Arial,sans-serif;font-size:14px"><p>Hola:</p><p>{cuerpo}</p>'
                    f'<p style="color:#666;font-size:12px">Pedido {_h.escape(so["name"])}{" · " + _h.escape(so["client_order_ref"]) if so.get("client_order_ref") else ""}</p>'
                    f'<p>Un saludo,<br><b>Folder Castellón</b><br>Tel. 964 27 04 31 · info@foldercastellon.es</p></div>')
            cid = so["company_id"][0]
            m = odoo.call("mail.mail", "create", [cid], vals_list=[{
                "subject": (b.get("asunto") or f"Consulta sobre su pedido {so['name']}")[:200], "email_from": "Folder Castellón <info@foldercastellon.es>",
                "reply_to": "info@foldercastellon.es", "email_to": to, "body_html": body, "auto_delete": False, "model": "sale.order", "res_id": so["id"]}])
            m = m[0] if isinstance(m, list) else m
            odoo.call("mail.mail", "send", [cid], ids=[m])
            try:
                odoo.call("sale.order", "message_post", [cid], ids=[so["id"]], body=f"Consulta enviada al cliente desde el Panel AC por {u} ({to}): {txt[:500]}")
            except Exception:
                pass
            return {"ok": True}
        return guard(run)


    @app.post("/api/tienda/llegados/firmado")
    async def llegados_firmado(request: Request):
        """Albarán firmado (foto o PDF) de un encargo: se adjunta al albarán de Odoo y el encargo queda entregado."""
        import base64
        form = await request.form()
        u, t = ctx(request, form.get("t") or "")
        oid = int(form.get("id") or 0)
        f = form.get("fichero")
        if not f or not oid:
            raise HTTPException(400, "Falta el fichero")
        data = await f.read()
        if len(data) > 15 * 1024 * 1024:
            raise HTTPException(400, "El fichero es demasiado grande (máx. 15 MB)")
        T = TIENDAS[t]

        def run():
            pk = odoo.search_read("stock.picking", [("sale_id", "=", oid), ("picking_type_code", "=", "outgoing"), ("state", "=", "done")],
                                  ["name"], company_ids=[T["empresa"]], order="date_done desc", limit=1)
            if not pk:
                raise HTTPException(404, "Ese pedido no tiene albarán de salida hecho")
            nombre = f"Albarán firmado {pk[0]['name'].replace('/', '-')}" + (("." + f.filename.rsplit(".", 1)[-1].lower()) if "." in (f.filename or "") else "")
            odoo.call("ir.attachment", "create", [T["empresa"]], vals_list=[{"name": nombre, "datas": base64.b64encode(data).decode(), "res_model": "stock.picking",
                                                                             "res_id": pk[0]["id"], "mimetype": f.content_type or "application/octet-stream"}])
            for model, rid in (("stock.picking", pk[0]["id"]), ("sale.order", oid)):
                try:
                    odoo.call(model, "message_post", [T["empresa"]], ids=[rid], body=f"Albarán firmado subido desde el panel ({T['nombre']}, {u}): entregado al cliente")
                except Exception:
                    pass
            with lock, con() as c:
                c.execute("INSERT OR REPLACE INTO llegado_entregado (order_id, tienda, usuario, cuando) VALUES (?,?,?,?)", (oid, t, u, time.time()))
            return llegados(t)
        return guard(run)


    @app.post("/api/tienda/llegados/anadir")
    async def llegados_anadir(request: Request):
        """{t, ref}: la tienda añade un encargo anterior (por su número S0…) para tenerlo a la vista hasta entregarlo."""
        b = await request.json()
        u, t = ctx(request, b.get("t") or "")
        T = TIENDAS[t]
        ref = (b.get("ref") or "").strip().upper()
        if ref.isdigit():
            ref = "S" + ref.zfill(5)

        def run():
            so = odoo.search_read("sale.order", [("name", "=", ref), ("company_id", "=", T["empresa"])], ["state", "delivery_status", "picking_ids"], company_ids=[T["empresa"]])
            if not so:
                raise HTTPException(404, f"No encuentro el pedido {ref} en {T['nombre']}")
            if so[0]["state"] != "sale":
                raise HTTPException(400, f"{ref} no está confirmado")
            if so[0]["delivery_status"] not in ("partial", "full"):
                raise HTTPException(400, f"{ref} todavía no ha salido del almacén: está en «Encargos de clientes»")
            with lock, con() as c:
                c.execute("INSERT OR REPLACE INTO llegado_incluir (order_id, tienda, usuario, cuando) VALUES (?,?,?,?)", (so[0]["id"], t, u, time.time()))
                c.execute("DELETE FROM llegado_entregado WHERE order_id=?", (so[0]["id"],))
            return llegados(t)
        return guard(run)

    @app.get("/api/tienda/llegados_todos")
    def llegados_todos(request: Request):
        """Para almacén y administración: encargos de las tiendas servidos y todavía sin entregar al cliente."""
        u = current_user(request)
        if propia_de(u):
            raise HTTPException(403, "Desde la tienda no")

        def run():
            out = []
            for t in ("T1", "T2", "T3"):
                for x in llegados(t):
                    out.append({**x, "tienda": t, "tienda_nombre": TIENDAS[t]["nombre"]})
            return sorted(out, key=lambda x: x["llego"])
        return guard(run)
