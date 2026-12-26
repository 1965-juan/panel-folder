import re
"""Nuevo pedido (presupuesto o pedido de cliente hecho desde el panel, como en Odoo) y buscador de Artículos
(stock por tienda, precios y proveedores). Pensado para almacén y compras."""
import datetime as dt

from fastapi import Request, HTTPException

# ubicaciones de stock que se enseñan: (nombre, empresa, ubicación)
STOCKS = [("Almacén", 1, 8), ("Tienda 1", 1, 34), ("Tienda 2", 1, 40), ("T. Logipaper", 4, 46)]


def setup(app, *, odoo, current_user, scope, guard, odoo_url, allowed_companies, nombre_usuario, es_admin):

    def empresas(u):
        return [c["id"] for c in allowed_companies(u)]

    @app.get("/api/articulos")
    def articulos(request: Request, q: str = "", company: str = "all"):
        u = current_user(request)
        q = q.strip()
        if len(q) < 2:
            return {"articulos": [], "odoo_url": odoo_url}

        def run():
            cids, _ = scope(u, company)
            pal = [w for w in q.split() if w]
            dom = [("active", "=", True)]
            for w in pal:   # cada palabra en el nombre o en alguna referencia
                dom += ["|", "|", "|", ("name", "ilike", w), ("default_code", "ilike", w), ("barcode", "ilike", w), ("x_studio_manufacturer_ref", "ilike", w)]
            ps = odoo.search_read("product.product", dom, ["default_code", "name", "lst_price", "standard_price", "barcode", "x_studio_manufacturer_ref",
                                                          "product_tmpl_id", "uom_id", "sale_ok", "purchase_ok"], cids, limit=40, order="default_code,name")
            if not ps:
                return {"articulos": [], "odoo_url": odoo_url}
            ids = [p["id"] for p in ps]
            stock = {}
            for nom, emp, loc in STOCKS:
                try:   # el stock de las 4 tiendas lo ve todo el mundo (almacén y comercial también la Tienda Logipaper)
                    for qq in odoo.search_read("stock.quant", [("product_id", "in", ids), ("location_id", "child_of", loc)],
                                               ["product_id", "quantity", "reserved_quantity"], [emp] + [c for c in cids if c != emp], limit=5000):
                        s = stock.setdefault(qq["product_id"][0], {}).setdefault(nom, [0, 0])
                        s[0] += qq["quantity"]; s[1] += qq.get("reserved_quantity") or 0
                except Exception:
                    pass
            tm = list({p["product_tmpl_id"][0] for p in ps})
            prov = {}
            try:
                for s in odoo.search_read("product.supplierinfo", [("product_tmpl_id", "in", tm)], ["product_tmpl_id", "partner_id", "price", "product_code"],
                                          cids, limit=2000, order="price"):
                    lst = prov.setdefault(s["product_tmpl_id"][0], [])
                    if not any(x["proveedor"] == s["partner_id"][1] for x in lst):
                        lst.append({"proveedor": s["partner_id"][1], "precio": s["price"], "ref": s.get("product_code") or ""})
            except Exception:
                pass
            out = []
            for p in ps:
                st = stock.get(p["id"], {})
                out.append({"id": p["id"], "tmpl_id": p["product_tmpl_id"][0], "ref": p.get("default_code") or "",
                            "ref_fab": p.get("x_studio_manufacturer_ref") or next((x["ref"] for x in prov.get(p["product_tmpl_id"][0], []) if x["ref"]), ""),
                            "nombre": p["name"], "pvp": p.get("lst_price") or 0, "coste": p.get("standard_price") or 0,
                            "ud": (p.get("uom_id") or [0, ""])[1], "ean": p.get("barcode") or "", "venta": p.get("sale_ok"), "compra": p.get("purchase_ok"),
                            "stock": [{"donde": nom, "hay": round(st.get(nom, [0, 0])[0], 2), "reservado": round(st.get(nom, [0, 0])[1], 2)}
                                      for nom, emp, loc in STOCKS],
                            "proveedores": prov.get(p["product_tmpl_id"][0], [])[:4]})
            return {"articulos": out, "odoo_url": odoo_url}
        return guard(run)

    @app.post("/api/pedidos/leer_lista")
    async def leer_lista(request: Request):
        """{texto, company}: la lista de artículos que manda un cliente (con referencias Folder tipo 1110505+300+02) → artículos de Odoo con cantidad y stock."""
        u = current_user(request)
        b = await request.json()
        texto = (b.get("texto") or "").strip()
        if len(texto) < 5:
            raise HTTPException(400, "Pega la lista de artículos")
        cl = getattr(app.state, "claude", None)
        if not cl:
            raise HTTPException(400, "Claude no está disponible en el panel")

        def run():
            import re as _re
            r = cl("Lees pedidos de clientes de una papelería (Folder Castellón). Respondes solo con las filas pedidas.",
                   [{"role": "user", "content": texto[:12000] + """

---
Saca cada artículo pedido. Las referencias son del catálogo Folder: 7 cifras de base y, detrás de '+', partes de modelo y al final 2 cifras de color/variante.
En Odoo el código es BASE + las 2 cifras finales, sin lo del medio. Ejemplos: 1110505+300+02 -> 111050502; 1151005+A G2 +01 -> 115100501; 1242504+B ERGONÓMICA 21 CM +03 -> 124250403;
1140101+01, +04, +05 -> 114010101, 114010104, 114010105. Sin sufijo -> la base sola (1610113). Si hay un número suelto detrás (1549303 12) pon como alternativas 154930312 y 1549303.
Si pide varios colores, una fila por color con su cantidad ("2 de cada"; si da un TOTAL sin detalle, repártelo igual). Si no da referencia, deja el código vacío y pon bien la descripción.
Responde SOLO con filas, una por artículo, con este formato exacto separado por | (sin cabecera ni nada más):
codigo|alternativas separadas por coma|cantidad|descripción corta
Ejemplo:
111050502|1110505|1|Rotulador permanente Edding 300 negro
|||Papel adhesivo A4 hoja completa"""}],
                   max_tokens=6000)
            txt = "\n".join(c.get("text", "") for c in (r.get("content") or []) if c.get("type") == "text")
            datos = []
            for fila in txt.splitlines():
                if fila.count("|") < 3:
                    continue
                cod, alts, cant, desc = [x.strip() for x in fila.split("|", 3)]
                cod = _re.sub(r"\D", "", cod)
                try:
                    cant = float(cant.replace(",", ".")) if cant else 1
                except Exception:
                    cant = 1
                datos.append({"linea": desc, "descripcion": desc, "codigos": [{"codigo": cod, "cantidad": cant or 1,
                                                                             "alternativas": [_re.sub(r"\D", "", a) for a in alts.split(",") if _re.sub(r"\D", "", a)]}]})
            if not datos:
                print("[leer_lista] sin filas:", r.get("stop_reason"), txt[-300:], flush=True)
                raise HTTPException(400, "No he sabido leer la lista" + (f" [{r.get('stop_reason')}: {txt[:200]}]" if b.get("debug") else ""))
            cids, _ = scope(u, b.get("company") or "all")
            todos = set()
            for it in datos:
                for c in it.get("codigos") or []:
                    todos.update([str(c.get("codigo") or "")] + [str(x) for x in c.get("alternativas") or []])
            todos.discard("")
            bases = {t[:7] for t in todos if len(t) >= 7}
            campos = ["default_code", "name", "lst_price", "qty_available", "x_studio_manufacturer_ref"]
            prods = odoo.search_read("product.product", ["|", ("default_code", "in", list(todos))] + (["|"] * (len(bases) - 1)) +
                                     [("default_code", "=like", bb + "%") for bb in bases], campos, [1] + [c for c in cids if c != 1], limit=2000) if bases else []
            por_cod = {p["default_code"]: p for p in prods if p.get("default_code")}

            def fmt(p):
                return {"id": p["id"], "ref": p.get("default_code") or "", "nombre": p["name"], "pvp": p.get("lst_price") or 0, "stock": round(p.get("qty_available") or 0, 2),
                        "ref_fab": p.get("x_studio_manufacturer_ref") or ""}
            out = []
            for it in datos:
                cods = it.get("codigos") or [{"codigo": "", "alternativas": [], "cantidad": 1}]
                for c in cods:
                    cod, alts = str(c.get("codigo") or ""), [str(x) for x in c.get("alternativas") or []]
                    x = {"linea": it.get("linea") or "", "descripcion": it.get("descripcion") or "", "codigo": cod, "cantidad": c.get("cantidad") or 1, "producto": None, "opciones": []}
                    hit = next((por_cod[k] for k in [cod] + alts if k in por_cod), None)
                    if hit:
                        x["producto"] = fmt(hit)
                    else:
                        base = (cod or (alts[0] if alts else ""))[:7]
                        ops = [p for p in prods if base and (p.get("default_code") or "").startswith(base)] if len(base) == 7 else []
                        if not ops and x["descripcion"]:
                            pal = [w for w in _re.findall(r"[A-Za-zÁÉÍÓÚÑáéíóúñ0-9]{3,}", x["descripcion"])][:4]
                            dom = [("sale_ok", "=", True)]
                            for w in pal:
                                dom.append(("name", "ilike", w))
                            ops = odoo.search_read("product.product", dom, campos, [1] + [c for c in cids if c != 1], limit=8) if pal else []
                        if len(ops) == 1:
                            x["producto"] = fmt(ops[0])
                        else:
                            x["opciones"] = [fmt(p) for p in sorted(ops, key=lambda p: p.get("default_code") or "")[:12]]
                    out.append(x)
            return {"items": out}
        return guard(run)

    @app.get("/api/pedidos/clientes")
    def clientes(request: Request, q: str = ""):
        u = current_user(request)
        q = q.strip()
        if len(q) < 2:
            return []

        def run():
            cids = empresas(u)
            dom = [("active", "=", True), "|", "|", "|", ("name", "ilike", q), ("vat", "ilike", q), ("ref", "ilike", q), ("email", "ilike", q)]
            ps = odoo.search_read("res.partner", dom, ["display_name", "email", "vat", "city", "is_company", "parent_id"], cids, limit=40, order="is_company desc,name")
            # los contactos/direcciones de una empresa que ya sale no se repiten (se eligen luego en «dirección de entrega»)
            ids = {p["id"] for p in ps}
            ps = [p for p in ps if not (p.get("parent_id") and p["parent_id"][0] in ids)][:25]
            return [{"id": p["id"], "nombre": p["display_name"], "email": p.get("email") or "", "nif": p.get("vat") or "", "ciudad": p.get("city") or ""} for p in ps]
        return guard(run)

    @app.get("/api/pedidos/cliente/{pid}")
    def cliente(pid: int, request: Request):
        """Direcciones de entrega del cliente (como en Odoo) para elegir a dónde va el pedido."""
        u = current_user(request)

        def run():
            cids = empresas(u)
            p = odoo.search_read("res.partner", [("id", "=", pid)], ["commercial_partner_id", "display_name"], cids)
            if not p:
                raise HTTPException(404, "No encuentro el cliente")
            com = p[0]["commercial_partner_id"][0]
            ds = odoo.search_read("res.partner", [("id", "child_of", com), ("active", "=", True)],
                                  ["display_name", "type", "street", "street2", "zip", "city"], cids, limit=60, order="type,name")
            dirs = []
            for d in ds:
                if d["id"] != com and d.get("type") != "delivery" and not d.get("street"):
                    continue
                txt = ", ".join(x for x in [d.get("street"), d.get("street2"), " ".join(y for y in [d.get("zip"), d.get("city")] if y)] if x)
                dirs.append({"id": d["id"], "nombre": d["display_name"], "direccion": txt, "entrega": d.get("type") == "delivery", "principal": d["id"] == com})
            dirs.sort(key=lambda d: (not d["entrega"], not d["principal"], d["nombre"]))
            return {"direcciones": dirs}
        return guard(run)

    @app.get("/api/pedidos/historico/{pid}")
    def historico(pid: int, request: Request, dias: int = 365):
        """Lo que ha comprado el cliente (pedidos confirmados y tickets de TPV) en los últimos días, artículo a artículo."""
        u = current_user(request)

        def run():
            cids = empresas(u)
            p = odoo.search_read("res.partner", [("id", "=", pid)], ["commercial_partner_id"], cids)
            if not p:
                raise HTTPException(404, "No encuentro el cliente")
            com = p[0]["commercial_partner_id"][0]
            desde = (dt.date.today() - dt.timedelta(days=dias)).isoformat()
            ag = {}

            def suma(prod, qty, precio, fecha, doc, dto=0):
                a = ag.setdefault(prod[0], {"product_id": prod[0], "nombre": prod[1], "veces": 0, "cantidad": 0, "ultima": "", "precio": 0, "dto": 0, "docs": set()})
                if doc not in a["docs"]:
                    a["docs"].add(doc); a["veces"] += 1
                a["cantidad"] += qty or 0
                if fecha >= a["ultima"]:
                    a["ultima"], a["precio"], a["dto"] = fecha, precio or 0, dto or 0
            for l in odoo.search_read("sale.order.line", [("order_id.partner_id", "child_of", com), ("order_id.state", "=", "sale"), ("order_id.date_order", ">=", desde),
                                                         ("display_type", "=", False), ("product_id", "!=", False), ("product_id.type", "!=", "service")],
                                      ["product_id", "product_uom_qty", "price_unit", "discount", "order_id", "create_date"], cids, limit=20000):
                suma(l["product_id"], l["product_uom_qty"], l["price_unit"], (l.get("create_date") or "")[:10], ("so", l["order_id"][0]), l.get("discount"))
            try:
                for l in odoo.search_read("pos.order.line", [("order_id.partner_id", "child_of", com), ("order_id.date_order", ">=", desde)],
                                          ["product_id", "qty", "price_unit", "discount", "order_id", "create_date"], cids, limit=20000):
                    if l.get("product_id"):
                        suma(l["product_id"], l["qty"], l["price_unit"], (l.get("create_date") or "")[:10], ("pos", l["order_id"][0]), l.get("discount"))
            except Exception:
                pass
            out = sorted(ag.values(), key=lambda a: (-a["veces"], a["nombre"]))[:300]
            refs = {r["id"]: r for r in odoo.search_read("product.product", [("id", "in", [a["product_id"] for a in out]), ("sale_ok", "=", True)],
                                                         ["default_code", "lst_price", "name"], cids, limit=1000)} if out else {}
            res = []
            for a in out:
                r = refs.get(a["product_id"])
                if not r:   # ya no se vende o archivado
                    continue
                res.append({"product_id": a["product_id"], "nombre": r["name"], "ref": r.get("default_code") or "", "veces": a["veces"],
                            "cantidad": round(a["cantidad"], 2), "ultima": a["ultima"], "precio": a["precio"], "dto": round(a["dto"] or 0, 2),
                            "pvp": r.get("lst_price") or 0})
            return {"articulos": res, "dias": dias}
        return guard(run)

    @app.get("/api/pedidos/ultimo/{pid}/{product_id}")
    def ultimo(pid: int, product_id: int, request: Request):
        """Última vez que el cliente compró ese artículo (pedido o ticket): precio y descuento que se le hizo."""
        u = current_user(request)

        def run():
            cids = empresas(u)
            p = odoo.search_read("res.partner", [("id", "=", pid)], ["commercial_partner_id"], cids)
            if not p:
                return {}
            com = p[0]["commercial_partner_id"][0]
            mejor = {}
            for l in odoo.search_read("sale.order.line", [("order_id.partner_id", "child_of", com), ("order_id.state", "=", "sale"), ("product_id", "=", product_id)],
                                      ["price_unit", "discount", "create_date"], cids, limit=1, order="id desc"):
                mejor = {"precio": l["price_unit"], "dto": l.get("discount") or 0, "fecha": (l.get("create_date") or "")[:10]}
            try:
                for l in odoo.search_read("pos.order.line", [("order_id.partner_id", "child_of", com), ("product_id", "=", product_id)],
                                          ["price_unit", "discount", "create_date"], cids, limit=1, order="id desc"):
                    f = (l.get("create_date") or "")[:10]
                    if f > mejor.get("fecha", ""):
                        mejor = {"precio": l["price_unit"], "dto": l.get("discount") or 0, "fecha": f}
            except Exception:
                pass
            return mejor
        return guard(run)

    @app.post("/api/pedidos/crear")
    async def crear(request: Request):
        """{empresa, partner_id, lineas:[{product_id, cantidad, precio?}], ref, nota, confirmar}: crea el presupuesto en Odoo
        (o el pedido, si confirmar). Los precios los pone Odoo con la tarifa del cliente salvo que se indique uno."""
        u = current_user(request)
        b = await request.json()

        def run():
            emp = int(b.get("empresa") or 0)
            if emp not in empresas(u):
                raise HTTPException(403, "No puedes hacer pedidos en esa empresa")
            pid = int(b.get("partner_id") or 0)
            GENERICO = 219496   # TRABAJOS IMPRENTA: base de las líneas libres (descripción a mano)
            ls = []
            for l in (b.get("lineas") or []):
                t = l.get("tipo") or ""
                if t in ("nota", "seccion"):
                    if (l.get("texto") or "").strip():
                        ls.append(l)
                elif t == "libre":
                    if (l.get("texto") or "").strip() and float(l.get("cantidad") or 0) > 0:
                        ls.append(l)
                elif int(l.get("product_id") or 0) and float(l.get("cantidad") or 0) > 0:
                    ls.append(l)
            if not pid:
                raise HTTPException(400, "Falta el cliente")
            if not any((l.get("tipo") or "") not in ("nota", "seccion") for l in ls):
                raise HTTPException(400, "El pedido no tiene artículos")
            con_texto = [int(l["product_id"]) for l in ls if not l.get("tipo") and (l.get("texto") or "").strip()]
            nombres = {p["id"]: p["display_name"] for p in odoo.search_read("product.product", [("id", "in", con_texto)], ["display_name"], [emp])} if con_texto else {}
            lineas = []
            for i, l in enumerate(ls):
                t, txt = l.get("tipo") or "", (l.get("texto") or "").strip()
                if t in ("nota", "seccion"):
                    lineas.append([0, 0, {"display_type": "line_note" if t == "nota" else "line_section", "name": txt, "sequence": 10 + i}])
                    continue
                v = {"product_id": GENERICO if t == "libre" else int(l["product_id"]), "product_uom_qty": float(l["cantidad"]), "sequence": 10 + i}
                if l.get("precio") not in (None, ""):
                    v["price_unit"] = float(l["precio"])
                if l.get("dto") not in (None, "") and float(l["dto"] or 0):
                    v["discount"] = max(0.0, min(100.0, float(l["dto"])))
                if t == "libre":
                    v["name"] = txt
                elif txt:   # comentario debajo del artículo (sale en el presupuesto, el pedido y la factura)
                    v["name"] = (nombres.get(int(l["product_id"])) or "") + "\n" + txt
                lineas.append([0, 0, v])
            vals = {"company_id": emp, "partner_id": pid, "order_line": lineas, "origin": f"Panel ({nombre_usuario(u)})"}
            if (b.get("ref") or "").strip():
                vals["client_order_ref"] = b["ref"].strip()
            if (b.get("nota") or "").strip():
                vals["note"] = b["nota"].strip()
            if int(b.get("entrega") or 0):
                vals["partner_shipping_id"] = int(b["entrega"])
            if (b.get("nota_entrega") or "").strip():
                vals["x_delivery_note"] = b["nota_entrega"].strip()
            r = odoo.call("sale.order", "create", [emp], vals_list=[vals])
            so_id = r[0] if isinstance(r, list) else r
            aviso = ""
            if b.get("confirmar"):
                odoo.call("sale.order", "action_confirm", [emp], ids=[so_id])
                if b.get("avisar"):   # confirmación al cliente: el mismo aviso «pedido en preparación» que desde Ventas, saliendo de info@
                    tpl = odoo.search_read("mail.template", [("model", "=", "sale.order"), ("name", "=", "Folder - Aviso pedido en preparación")], ["id"], [emp], limit=1)
                    em = odoo.search_read("res.partner", [("id", "=", pid)], ["email"], empresas(u))
                    otro = ",".join(e for e in re.findall(r"[\w.+\-]+@[\w\-]+\.[\w.\-]+", b.get("email") or ""))
                    if otro:   # viene de un correo: a quien lo escribió, no al email genérico de la ficha
                        em = [{"email": otro}]
                    if not tpl:
                        aviso = "no encuentro la plantilla del aviso en Odoo"
                    elif not em or not em[0].get("email"):
                        aviso = "el cliente no tiene email: no se ha enviado la confirmación"
                    else:
                        try:
                            from .marca import remitente, marca_ingraf, asunto, INGRAF
                            ev = {"email_from": remitente(emp), "reply_to": "info@foldercastellon.es"}
                            if otro:
                                ev.update({"email_to": otro, "recipient_ids": [], "email_cc": ""})
                            if emp == INGRAF:   # INGRAF: logo de Factoría Creativa y datos de INGRAF
                                mid = odoo.call("mail.template", "send_mail", [emp], ids=[tpl[0]["id"]], res_id=so_id, force_send=False, email_values=ev)
                                mid = mid[0] if isinstance(mid, list) else mid
                                mm = odoo.search_read("mail.mail", [("id", "=", mid)], ["body_html", "subject"], [emp])
                                if mm:
                                    odoo.call("mail.mail", "write", [emp], ids=[mid], vals={"body_html": marca_ingraf(mm[0].get("body_html") or "", emp),
                                                                                            "subject": asunto(mm[0].get("subject") or "", emp)})
                                odoo.call("mail.mail", "send", [emp], ids=[mid])
                            else:
                                odoo.call("mail.template", "send_mail", [emp], ids=[tpl[0]["id"]], res_id=so_id, force_send=True, email_values=ev)
                        except Exception as e:
                            aviso = f"no se pudo enviar la confirmación: {str(e)[:150]}"
            so = odoo.search_read("sale.order", [("id", "=", so_id)], ["name", "amount_untaxed", "amount_total", "state"], [emp])[0]
            ln = odoo.search_read("sale.order.line", [("order_id", "=", so_id)], ["product_id", "name", "display_type", "product_uom_qty", "price_unit", "discount", "price_subtotal", "sequence"], [emp], order="sequence, id")
            kmap = {10 + i: l.get("k") for i, l in enumerate(ls)}
            return {"aviso": aviso, "avisado": bool(b.get("confirmar") and b.get("avisar") and not aviso), "id": so_id, "nombre": so["name"], "estado": so["state"], "base": so["amount_untaxed"], "total": so["amount_total"], "cid": emp,
                    "lineas": [{"articulo": l["name"] if l.get("display_type") or not l.get("product_id") else l["name"].replace("\n", " · "), "nota": bool(l.get("display_type")),
                                "cantidad": l["product_uom_qty"], "precio": l["price_unit"], "dto": l.get("discount") or 0, "subtotal": l["price_subtotal"],
                                "id": l["id"], "k": kmap.get(l.get("sequence"))} for l in ln],
                    "odoo": f"{odoo_url}/odoo/sales/{so_id}"}
        return guard(run)
