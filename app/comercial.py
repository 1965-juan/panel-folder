"""Panel comercial (Marta): resumen de stocks y cajas, artículos vendidos por tienda entre fechas y estadística de un artículo.
Solo Distriplus y Logipaper (papelería)."""
import datetime as dt
import time

from fastapi import HTTPException, Request

EMPRESAS = [1, 4]
SITIOS = {"AC": (8, "Almacén central"), "T1": (34, "Tienda 1"), "T2": (40, "Tienda 2"), "T3": (46, "Tienda 3 / VP")}


def setup(app, *, odoo, current_user, guard, es_admin):
    from . import cierres   # cierres de caja del día (Mayte y Marta)
    cierres.setup(app, odoo=odoo, current_user=current_user, guard=guard, es_admin=es_admin)
    cache = {}

    def permiso(request):
        u = current_user(request)
        if not (es_admin(u) or "comercial" in app.state.modulos_de(u)):
            raise HTTPException(403, "No tienes permiso para esto")
        return u

    def configs():
        if "cfg" not in cache or cache["cfg"][0] < time.time() - 3600:
            cs = odoo.search_read("pos.config", [("company_id", "in", EMPRESAS)], ["name", "company_id"], EMPRESAS)
            cache["cfg"] = (time.time(), cs)
        return cache["cfg"][1]

    def clave_tienda(nombre):
        n = (nombre or "").lower()
        return "AC" if "almac" in n else "T1" if "1" in n else "T2" if "2" in n else "T3"

    def costes(pids, emp):
        """Coste de cada artículo en esa empresa (el stock se valora a coste)."""
        out, pids = {}, list(dict.fromkeys(pids))
        for i in range(0, len(pids), 2000):
            for p in odoo.search_read("product.product", [("id", "in", pids[i:i + 2000])], ["standard_price"], [emp], limit=2000):
                out[p["id"]] = p.get("standard_price") or 0
        return out

    def solo_comercial(request):
        u = current_user(request)
        if not (es_admin(u) or u in ("comercial", "marta")):
            raise HTTPException(403, "Esto lo llevan comercial y administración")
        return u

    @app.get("/api/comercial/negativos")
    def negativos(request: Request, sitio: str):
        """Artículos en negativo en un almacén/tienda, con el stock de los demás sitios y si ya se está recontando."""
        solo_comercial(request)
        if sitio not in SITIOS:
            raise HTTPException(400, "Sitio no válido")

        def run():
            loc = SITIOS[sitio][0]
            emp = 4 if sitio == "T3" else 1
            qs = odoo.search_read("stock.quant", [("location_id", "=", loc), ("quantity", "<", 0), ("product_id.is_storable", "=", True)], ["quantity", "product_id"], EMPRESAS, limit=5000)
            pids = list(dict.fromkeys(x["product_id"][0] for x in qs))
            if not pids:
                return {"sitio": sitio, "nombre": SITIOS[sitio][1], "lineas": []}
            prods = {p["id"]: p for p in odoo.search_read("product.product", [("id", "in", pids), ("active", "in", [True, False])],
                                                          ["display_name", "default_code", "barcode", "standard_price", "active"], [emp], limit=5000)}
            otros = {}
            for x in odoo.search_read("stock.quant", [("product_id", "in", pids), ("location_id", "in", [v[0] for v in SITIOS.values()])], ["product_id", "location_id", "quantity"],
                                      EMPRESAS, limit=20000):
                k = next((k for k, v in SITIOS.items() if v[0] == x["location_id"][0]), None)
                if k:
                    d = otros.setdefault(x["product_id"][0], {})
                    d[k] = round(d.get(k, 0) + x["quantity"], 2)
            rev = getattr(app.state, "comprobar_abiertas", lambda: set())()
            lin = []
            for pid in pids:
                p = prods.get(pid, {})
                q = round(sum(x["quantity"] for x in qs if x["product_id"][0] == pid), 2)
                lin.append({"product_id": pid, "nombre": (p.get("display_name") or f"artículo {pid}") + ("" if p.get("active", True) else " (ARCHIVADO en Odoo)"), "codigo": p.get("default_code") or p.get("barcode") or "", "cantidad": q,
                            "coste": p.get("standard_price") or 0, "stock": otros.get(pid, {}), "recontando": pid in rev})
            lin.sort(key=lambda x: x["cantidad"])
            return {"sitio": sitio, "nombre": SITIOS[sitio][1], "lineas": lin}
        return guard(run)

    @app.post("/api/comercial/regularizar")
    async def regularizar(request: Request):
        """{sitio, product_id, cantidad}: pone el stock real de un artículo en un almacén/tienda (ajuste de inventario en Odoo)."""
        u = solo_comercial(request)
        b = await request.json()
        sitio = b.get("sitio")
        if sitio not in SITIOS:
            raise HTTPException(400, "Sitio no válido")
        pid = int(b.get("product_id") or 0)
        real = float(str(b.get("cantidad") if b.get("cantidad") not in (None, "") else 0).replace(",", "."))
        if real < 0:
            raise HTTPException(400, "El stock real no puede ser negativo")

        def run():
            loc = SITIOS[sitio][0]
            emp = 4 if sitio == "T3" else 1
            qs = odoo.search_read("stock.quant", [("product_id", "=", pid), ("location_id", "=", loc)], ["quantity"], [emp])
            antes = sum(x["quantity"] for x in qs)
            if qs:
                for i, q in enumerate(qs):
                    odoo.call("stock.quant", "write", [emp], ids=[q["id"]], vals={"inventory_quantity": real if i == 0 else 0})
                ids = [q["id"] for q in qs]
            else:
                n = odoo.call("stock.quant", "create", [emp], vals_list=[{"product_id": pid, "location_id": loc, "inventory_quantity": real}])
                ids = [n[0] if isinstance(n, list) else n]
            odoo.call("stock.quant", "action_apply_inventory", [emp], ids=ids)
            ahora = sum(x["quantity"] for x in odoo.search_read("stock.quant", [("product_id", "=", pid), ("location_id", "=", loc)], ["quantity"], [emp]))
            if abs(ahora - real) > 1e-6:
                raise HTTPException(400, f"Odoo no ha cambiado el stock (sigue en {ahora:g}): revisa el artículo en Odoo")
            return {"ok": True, "antes": antes, "ahora": real}
        return guard(run)

    def tipo_pago(n):
        n = (n or "").lower()
        if "contado" in n or "inmediat" in n:
            return "Contado"
        if any(w in n for w in ("recibo", "remesa", "domicil", "sepa", "giro", "banco")):
            return "Banco"
        if any(w in n for w in ("transfer", "confirming")):
            return "Transferencia"
        if "tarjeta" in n:
            return "Tarjeta"
        if any(w in n for w in ("fin del mes", "fin de mes", "pago dia", "pago día", "dias", "días")):
            return "Banco"   # recibo domiciliado: va en la remesa
        return n.capitalize() or "Sin forma de pago"

    @app.get("/api/clientes/forma_pago")
    def forma_pago(request: Request, q: str):
        """q = 'partner:empresa,partner:empresa…' → forma de pago del cliente en esa empresa (es distinta por empresa en Odoo)."""
        current_user(request)

        def run():
            pares = []
            for x in (q or "").split(","):
                if ":" in x:
                    a, b = x.split(":", 1)
                    if a.isdigit() and b.isdigit():
                        pares.append((int(a), int(b)))
            out = {}
            for emp in {e for _, e in pares}:
                ids = [p_ for p_, e in pares if e == emp]
                for r in odoo.search_read("res.partner", [("id", "in", ids), ("active", "in", [True, False])], ["property_payment_term_id"], [emp], limit=2000):
                    t = r.get("property_payment_term_id")
                    out[f"{r['id']}:{emp}"] = {"id": t[0] if t else None, "nombre": t[1] if t else "", "tipo": tipo_pago(t[1] if t else "")}
            return out
        return guard(run)

    @app.get("/api/clientes/pendientes")
    def cli_pendientes(request: Request, ids: str):
        """Para facturar: si el cliente tiene más pedidos sin servir o presupuestos vivos (por si conviene esperar y facturar todo junto)."""
        current_user(request)

        def run():
            pids = [int(x) for x in (ids or "").split(",") if x.strip().isdigit()][:300]
            if not pids:
                return {}
            com = {p["id"]: p["commercial_partner_id"][0] for p in odoo.search_read("res.partner", [("id", "in", pids), ("active", "in", [True, False])],
                                                                                        ["commercial_partner_id"], EMPRESAS, limit=1000)}
            coms = list(set(com.values()))
            hoy = __import__("datetime").date.today().isoformat()
            sos = odoo.search_read("sale.order", [("partner_id.commercial_partner_id", "in", coms),
                                                  "|", "&", ("state", "=", "sale"), ("delivery_status", "in", ["pending", "partial"]),
                                                  "&", ("state", "in", ["draft", "sent"]), "|", ("validity_date", "=", False), ("validity_date", ">=", hoy)],
                                   ["name", "state", "amount_untaxed", "partner_id", "date_order", "delivery_status", "company_id"], EMPRESAS, limit=2000)
            cp = {p["id"]: p["commercial_partner_id"][0] for p in odoo.search_read("res.partner", [("id", "in", list({s["partner_id"][0] for s in sos}))],
                                                                                    ["commercial_partner_id"], EMPRESAS, limit=2000)} if sos else {}
            por = {}
            for s_ in sos:
                d = por.setdefault(cp.get(s_["partner_id"][0]), {"pedidos": [], "presupuestos": []})
                (d["pedidos"] if s_["state"] == "sale" else d["presupuestos"]).append(
                    {"id": s_["id"], "nombre": s_["name"], "importe": s_["amount_untaxed"], "fecha": (s_["date_order"] or "")[:10],
                     "parcial": s_.get("delivery_status") == "partial", "empresa": s_["company_id"][1].split()[0]})
            return {str(p_): por.get(com.get(p_), {"pedidos": [], "presupuestos": []}) for p_ in pids}
        return guard(run)

    @app.get("/api/clientes/terminos")
    def terminos(request: Request, empresa: int):
        current_user(request)
        return guard(lambda: [{"id": t["id"], "nombre": t["name"], "tipo": tipo_pago(t["name"])}
                              for t in odoo.search_read("account.payment.term", ["|", ("company_id", "=", False), ("company_id", "=", empresa)], ["name"], [empresa], order="sequence,name")])

    @app.post("/api/clientes/forma_pago")
    async def forma_pago_poner(request: Request):
        """{partner_id, empresa, term_id}: cambia la forma de pago del cliente en esa empresa (solo administración)."""
        u = current_user(request)
        if not es_admin(u):
            raise HTTPException(403, "Solo el administrador")
        b = await request.json()
        pid, emp, tid = int(b["partner_id"]), int(b["empresa"]), int(b["term_id"])

        def run():
            odoo.call("res.partner", "write", [emp], ids=[pid], vals={"property_payment_term_id": tid})
            r = odoo.search_read("res.partner", [("id", "=", pid)], ["property_payment_term_id"], [emp])[0]
            t = r.get("property_payment_term_id")
            return {"ok": True, "id": t[0] if t else None, "nombre": t[1] if t else "", "tipo": tipo_pago(t[1] if t else "")}
        return guard(run)

    @app.get("/api/comercial/resumen")
    def resumen(request: Request):
        permiso(request)

        def run():
            stock = {}
            for k, (loc, nom) in SITIOS.items():
                emp = 4 if k == "T3" else 1
                qs = odoo.search_read("stock.quant", [("location_id", "=", loc), ("quantity", "!=", 0), ("product_id.is_storable", "=", True)], ["quantity", "product_id"], EMPRESAS, limit=50000)
                coste = costes([x["product_id"][0] for x in qs], emp)
                pos_ = [x for x in qs if x["quantity"] > 0]
                neg = [x for x in qs if x["quantity"] < 0]
                stock[k] = {"nombre": nom, "unidades": round(sum(x["quantity"] for x in pos_)), "articulos": len(pos_), "negativos": len(neg),
                            "valor": round(sum(x["quantity"] * coste.get(x["product_id"][0], 0) for x in pos_), 2),
                            "valor_neg": round(sum(x["quantity"] * coste.get(x["product_id"][0], 0) for x in neg), 2),
                            "sin_coste": sum(1 for x in pos_ if not coste.get(x["product_id"][0]))}
            cajas = []
            for c in configs():
                ss = odoo.search_read("pos.session", [("config_id", "=", c["id"]), ("state", "in", ["opened", "closing_control", "closed"])], ["name", "state", "start_at", "stop_at", "cash_register_balance_start",
                                                                                   "cash_register_balance_end", "cash_register_balance_end_real"],
                                      [c["company_id"][0]], order="id desc", limit=8)
                if not ss:
                    continue
                s = ss[0]
                abierta = s["state"] in ("opened", "closing_control")
                hoy = [{"amount_total": sum(o["amount_total"] for o in odoo.search_read("pos.order", [("session_id", "=", s["id"])], ["amount_total"],
                                                                         [c["company_id"][0]], limit=5000))}] if abierta else []
                cajas.append({"tienda": c["name"], "abierta": abierta, "sesion": s["name"],
                              "efectivo_ahora": round(s.get("cash_register_balance_end") or 0, 2) if abierta else None,
                              "ventas_hoy": round((hoy[0] if hoy else {}).get("amount_total") or 0, 2) if abierta else None,
                              "cierres": [{"sesion": x["name"], "cerrada": (x.get("stop_at") or "")[:16], "abrio": round(x.get("cash_register_balance_start") or 0, 2),
                                           "contado": round(x.get("cash_register_balance_end_real") or 0, 2),
                                           "teorico": round(x.get("cash_register_balance_end") or 0, 2)}
                                          for x in ss if x["state"] == "closed"][:7]})
            return {"stock": stock, "cajas": cajas}
        return guard(run)

    @app.get("/api/comercial/vendidos")
    def vendidos(request: Request, desde: str = "", hasta: str = "", tienda: str = ""):
        """Artículos vendidos en las tiendas (TPV) entre fechas, por artículo, con lo vendido en cada tienda."""
        permiso(request)
        hoy = dt.date.today().isoformat()
        desde, hasta = (desde or hoy)[:10], (hasta or desde or hoy)[:10]

        def run():
            cfg = {c["id"]: clave_tienda(c["name"]) for c in configs()}
            ids = [i for i, k in cfg.items() if not tienda or k == tienda]
            if not ids:
                return {"lineas": [], "tiendas": []}
            dom = [("order_id.config_id", "in", ids), ("order_id.date_order", ">=", desde + " 00:00:00"), ("order_id.date_order", "<=", hasta + " 23:59:59"),
                   ("order_id.state", "in", ["paid", "done", "invoiced"])]
            ls = odoo.search_read("pos.order.line", dom, ["product_id", "qty", "price_subtotal", "order_id"], EMPRESAS, limit=60000)
            oc = {}
            oids = list({l["order_id"][0] for l in ls})
            for i in range(0, len(oids), 2000):
                for o in odoo.search_read("pos.order", [("id", "in", oids[i:i + 2000])], ["config_id"], EMPRESAS, limit=2000):
                    oc[o["id"]] = cfg.get(o["config_id"][0], "?")
            pids = list({l["product_id"][0] for l in ls if l.get("product_id")})
            info = {}
            for i in range(0, len(pids), 2000):
                for p in odoo.search_read("product.product", [("id", "in", pids[i:i + 2000])], ["default_code", "barcode", "categ_id"], EMPRESAS, limit=2000):
                    info[p["id"]] = p
            agr = {}
            for l in ls:
                if not l.get("product_id"):
                    continue
                pid = l["product_id"][0]
                x = agr.setdefault(pid, {"id": pid, "nombre": l["product_id"][1], "ref": (info.get(pid) or {}).get("default_code") or "",
                                         "familia": ((info.get(pid) or {}).get("categ_id") or [0, ""])[1].split(" / ")[-1],
                                         "qty": 0, "importe": 0, "tickets": set(), "por": {}})
                k = oc.get(l["order_id"][0], "?")
                x["qty"] += l["qty"]; x["importe"] += l["price_subtotal"]; x["tickets"].add(l["order_id"][0])
                x["por"][k] = round(x["por"].get(k, 0) + l["qty"], 2)
            out = []
            for x in agr.values():
                x["tickets"] = len(x["tickets"]); x["qty"] = round(x["qty"], 2); x["importe"] = round(x["importe"], 2)
                out.append(x)
            out.sort(key=lambda x: -x["importe"])
            return {"desde": desde, "hasta": hasta, "lineas": out, "tiendas": sorted({k for k in cfg.values()})}
        return guard(run)

    @app.get("/api/comercial/articulo")
    def articulo(request: Request, q: str = "", id: int = 0):
        """Buscar artículos (q) o la estadística de uno (id): ventas por mes en tiendas y a clientes, y stock en cada sitio."""
        permiso(request)

        def run():
            if not id:
                if len(q.strip()) < 2:
                    return []
                ps = odoo.search_read("product.product", ["|", "|", ("barcode", "=", q.strip()), ("default_code", "=ilike", q.strip()), ("name", "ilike", q.strip())],
                                      ["display_name", "default_code"], EMPRESAS, limit=25)
                return [{"id": p["id"], "nombre": p["display_name"]} for p in ps]
            p = odoo.search_read("product.product", [("id", "=", id)], ["display_name", "default_code", "barcode", "list_price", "standard_price", "categ_id"], EMPRESAS)
            if not p:
                raise HTTPException(404, "No existe")
            p = p[0]
            desde = (dt.date.today().replace(day=1) - dt.timedelta(days=365)).replace(day=1).isoformat()
            cfg = {c["id"]: clave_tienda(c["name"]) for c in configs()}
            meses = {}
            for l in odoo.search_read("pos.order.line", [("product_id", "=", id), ("order_id.date_order", ">=", desde), ("order_id.state", "in", ["paid", "done", "invoiced"])],
                                      ["qty", "price_subtotal", "order_id", "create_date"], EMPRESAS, limit=20000):
                m = (l.get("create_date") or "")[:7]
                x = meses.setdefault(m, {"mes": m, "tiendas": 0, "clientes": 0, "importe": 0})
                x["tiendas"] += l["qty"]; x["importe"] += l["price_subtotal"]
            ocs = {o["id"]: o for o in odoo.search_read("pos.order", [("lines.product_id", "=", id), ("date_order", ">=", desde)], ["config_id"], EMPRESAS, limit=20000)}
            por_tienda = {}
            for l in odoo.search_read("pos.order.line", [("product_id", "=", id), ("order_id.date_order", ">=", desde)], ["qty", "order_id"], EMPRESAS, limit=20000):
                o = ocs.get(l["order_id"][0])
                k = cfg.get(o["config_id"][0], "?") if o else "?"
                por_tienda[k] = round(por_tienda.get(k, 0) + l["qty"], 2)
            for l in odoo.search_read("sale.order.line", [("product_id", "=", id), ("state", "=", "sale"), ("order_id.date_order", ">=", desde)],
                                      ["qty_delivered", "price_subtotal", "order_id", "create_date"], EMPRESAS, limit=20000):
                m = (l.get("create_date") or "")[:7]
                x = meses.setdefault(m, {"mes": m, "tiendas": 0, "clientes": 0, "importe": 0})
                x["clientes"] += l["qty_delivered"]; x["importe"] += l["price_subtotal"]
            stock = {k: 0 for k in SITIOS}
            for x in odoo.search_read("stock.quant", [("product_id", "=", id), ("location_id", "in", [v[0] for v in SITIOS.values()])], ["location_id", "quantity"], EMPRESAS):
                k = next((k for k, v in SITIOS.items() if v[0] == x["location_id"][0]), None)
                if k:
                    stock[k] = round(stock[k] + x["quantity"], 2)
            ult = odoo.search_read("pos.order.line", [("product_id", "=", id)], ["create_date"], EMPRESAS, order="id desc", limit=1)
            return {"producto": {"id": id, "nombre": p["display_name"], "ref": p.get("default_code") or "", "ean": p.get("barcode") or "",
                                 "pvp": p.get("list_price"), "familia": (p.get("categ_id") or [0, ""])[1]},
                    "meses": sorted([{**x, "tiendas": round(x["tiendas"], 2), "clientes": round(x["clientes"], 2), "importe": round(x["importe"], 2)} for x in meses.values()],
                                    key=lambda x: x["mes"]),
                    "por_tienda": por_tienda, "stock": stock, "ultima_venta": (ult[0]["create_date"][:10] if ult else None)}
        return guard(run)
