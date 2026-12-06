"""Asistente general del panel (sobre todo para almacén): preguntar por stock, pedidos, compras
y hacer pequeños cambios en Odoo hablando, con confirmación antes de tocar nada.

Usa la misma clave de Claude que el resto del panel (datos/claude_clave.txt) y respeta las
empresas que puede ver cada usuario (Almacén solo DISTRIPLUS).
"""
import asyncio
import json
import os
import re
from pathlib import Path

import httpx
from fastapi import Request, HTTPException

ESCRITURA = {"pedir_a_proveedor", "cambiar_cantidad", "quitar_linea", "anadir_linea", "devolucion_cliente"}


def setup(app, *, data_dir: Path, odoo, current_user, scope, guard, odoo_url):
    clave_f = data_dir / "claude_clave.txt"
    modelo = os.environ.get("PANEL_MODEL") or os.environ.get("WA_MODEL") or "claude-sonnet-5-5"
    http = httpx.Client(timeout=180)

    def clave():
        if not clave_f.exists():
            return ""
        m = re.findall(r"sk-ant-[A-Za-z0-9_\-]+", clave_f.read_text(errors="ignore"))
        return m[0] if m else ""

    HERR = [
        {"name": "buscar_articulos", "description": "Busca artículos por nombre, referencia o código de barras y da su stock en cada ubicación (AC, T1, T2…), lo reservado, precio y si hay pedido a proveedor.",
         "input_schema": {"type": "object", "properties": {"texto": {"type": "string"}}, "required": ["texto"]}},
        {"name": "pedidos_pendientes", "description": "Pedidos de clientes y reposiciones de tiendas pendientes de servir (los del Panel AC). Filtra por cliente, tienda, pedido o artículo.",
         "input_schema": {"type": "object", "properties": {"filtro": {"type": "string"}}}},
        {"name": "ver_pedido", "description": "Detalle de un pedido de venta por número (S02799) o los últimos de un cliente: líneas, servido, facturado, estado.",
         "input_schema": {"type": "object", "properties": {"pedido": {"type": "string"}, "cliente": {"type": "string"}}}},
        {"name": "compras_de_articulo", "description": "Pedidos a proveedor en curso de un artículo (por id de producto) y sus proveedores con precio.",
         "input_schema": {"type": "object", "properties": {"product_id": {"type": "integer"}}, "required": ["product_id"]}},
        {"name": "pendiente_de_proveedores", "description": "Lo que está pendiente de llegar de proveedores (recepciones abiertas), filtrable por proveedor o artículo.",
         "input_schema": {"type": "object", "properties": {"filtro": {"type": "string"}}}},
        {"name": "entregas_cliente", "description": "Entregas ya hechas a un cliente (albaranes de salida validados) con lo que se le sirvió, para saber qué puede devolver. Por pedido (S02799), albarán (AC/OUT/01483) o cliente.",
         "input_schema": {"type": "object", "properties": {"pedido": {"type": "string"}, "albaran": {"type": "string"}, "cliente": {"type": "string"}}}},
        {"name": "devolucion_cliente", "description": "CAMBIA ODOO: registra que un cliente devuelve material de una entrega (albarán validado): crea la devolución, la valida (el material vuelve al almacén) y deja el pedido bien. reponer=true si hay que volver a enviárselo; si no, se quita del pedido. abonar=true crea el abono en borrador si ya estaba facturado. Solo con confirmado=true.",
         "input_schema": {"type": "object", "properties": {
             "albaran_id": {"type": "integer"}, "articulos": {"type": "array", "items": {"type": "object", "properties": {"product_id": {"type": "integer"}, "cantidad": {"type": "number"}}}},
             "reponer": {"type": "boolean"}, "abonar": {"type": "boolean"}, "confirmado": {"type": "boolean"}}, "required": ["albaran_id", "articulos", "confirmado"]}},
        {"name": "pedir_a_proveedor", "description": "CAMBIA ODOO: pide un artículo a un proveedor (crea o suma al borrador de compra). Solo con confirmado=true tras el 'sí' del usuario.",
         "input_schema": {"type": "object", "properties": {"product_id": {"type": "integer"}, "partner_id": {"type": "integer"}, "cantidad": {"type": "number"},
                                                          "linea_pedido_id": {"type": "integer"}, "confirmado": {"type": "boolean"}}, "required": ["product_id", "partner_id", "cantidad", "confirmado"]}},
        {"name": "cambiar_cantidad", "description": "CAMBIA ODOO: cambia la cantidad pedida de una línea de pedido de cliente (line_id) o de reposición de tienda (move_id). Solo con confirmado=true.",
         "input_schema": {"type": "object", "properties": {"line_id": {"type": "integer"}, "move_id": {"type": "integer"}, "cantidad": {"type": "number"},
                                                          "confirmado": {"type": "boolean"}}, "required": ["cantidad", "confirmado"]}},
        {"name": "quitar_linea", "description": "CAMBIA ODOO: quita una línea de un pedido de cliente (line_id) o de una reposición de tienda (move_id). Solo con confirmado=true.",
         "input_schema": {"type": "object", "properties": {"line_id": {"type": "integer"}, "move_id": {"type": "integer"}, "confirmado": {"type": "boolean"}}, "required": ["confirmado"]}},
        {"name": "anadir_linea", "description": "CAMBIA ODOO: añade un artículo a un pedido de cliente (order_id). Solo con confirmado=true.",
         "input_schema": {"type": "object", "properties": {"order_id": {"type": "integer"}, "product_id": {"type": "integer"}, "cantidad": {"type": "number"},
                                                          "confirmado": {"type": "boolean"}}, "required": ["order_id", "product_id", "cantidad", "confirmado"]}},
    ]

    HERR += [
        {"name": "consulta_odoo", "description": "Consulta de solo lectura en Odoo para cualquier pregunta de negocio. Modelos: sale.order, sale.order.line, account.move "
         "(facturas: move_type out_invoice/out_refund de cliente, in_invoice/in_refund de proveedor; state posted; payment_state; amount_residual), "
         "res.partner, product.product, stock.picking, purchase.order, purchase.order.line, pos.order, crm.lead. Dominio en formato Odoo "
         "(lista de [campo, operador, valor]). Si das 'agrupar' (un campo, p. ej. partner_id, product_id, invoice_date:month, company_id) y 'sumar' "
         "(campos numéricos) devuelve los totales por grupo ordenados de mayor a menor; si no, devuelve los registros.",
         "input_schema": {"type": "object", "properties": {"modelo": {"type": "string"}, "dominio": {"type": "array"}, "campos": {"type": "array", "items": {"type": "string"}},
                                                          "agrupar": {"type": "string"}, "sumar": {"type": "array", "items": {"type": "string"}},
                                                          "orden": {"type": "string"}, "limite": {"type": "integer"}}, "required": ["modelo"]}},
        {"name": "historial_cliente", "description": "Lo que ha comprado un cliente (por nombre o id): artículos, veces, cantidad total, último precio y última fecha. Útil para "
         "saber qué es 'el tóner de siempre' o qué suele pedir.", "input_schema": {"type": "object", "properties": {"cliente": {"type": "string"}, "partner_id": {"type": "integer"},
                                                                                                                 "texto": {"type": "string"}}}},
    ]
    HERR += [
        {"name": "buscar_correos", "description": "Busca en los correos recibidos y enviados de todas las cuentas (archivo del panel). Filtra por texto (asunto, cuerpo, "
         "remitente o destinatario: nombre de cliente, dominio, nº de pedido, artículo, importe…), por sentido (recibidos/enviados) y por fechas. Devuelve id, fecha, "
         "de, para, asunto y un trozo del texto. Úsalo para '¿qué precio le di a X?', '¿qué nos pidió Y?', '¿le mandé el presupuesto a Z?'.",
         "input_schema": {"type": "object", "properties": {"texto": {"type": "string"}, "sentido": {"type": "string", "enum": ["todos", "recibidos", "enviados"]},
                                                          "desde": {"type": "string", "description": "AAAA-MM-DD"}, "hasta": {"type": "string"},
                                                          "limite": {"type": "integer"}}, "required": ["texto"]}},
        {"name": "leer_correo", "description": "Texto completo de un correo encontrado con buscar_correos (por su id).",
         "input_schema": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}},
    ]
    CORREO_HERR = {"buscar_correos", "leer_correo"}

    def _ts(s, fin=False):
        import time as _t
        try:
            return _t.mktime(_t.strptime(s[:10], "%Y-%m-%d")) + (86399 if fin else 0)
        except Exception:
            return None

    def correos_buscar(a):
        import sqlite3
        palabras = [p for p in re.split(r"\s+", (a.get("texto") or "").strip()) if p][:6]
        if not palabras:
            return "Dime qué buscar"
        lim = max(1, min(int(a.get("limite") or 25), 60))
        d, h = _ts(a.get("desde") or ""), _ts(a.get("hasta") or "", True)
        sentido = a.get("sentido") or "todos"
        out = []
        f = data_dir / "seguimiento.db"
        if f.exists():
            c = sqlite3.connect(f, timeout=20)
            c.row_factory = sqlite3.Row
            q = "SELECT id, enviado, de, nombre, para, asunto, ts, substr(texto,1,600) AS t FROM hist WHERE 1=1"
            args = []
            for p in palabras:
                q += " AND (asunto LIKE ? OR texto LIKE ? OR de LIKE ? OR nombre LIKE ? OR para LIKE ?)"
                args += [f"%{p}%"] * 5
            if sentido != "todos":
                q += " AND enviado=?"; args.append(1 if sentido == "enviados" else 0)
            if d:
                q += " AND ts>=?"; args.append(d)
            if h:
                q += " AND ts<=?"; args.append(h)
            for r in c.execute(q + " ORDER BY ts DESC LIMIT ?", args + [lim]).fetchall():
                out.append({"id": "h:" + r["id"], "enviado": bool(r["enviado"]), "fecha": __import__("time").strftime("%d/%m/%Y %H:%M", __import__("time").localtime(r["ts"] or 0)),
                            "de": f"{r['nombre'] or ''} <{r['de']}>", "para": r["para"], "asunto": r["asunto"], "texto": re.sub(r"\s+", " ", r["t"] or "")[:400]})
            c.close()
        f2 = data_dir / "correo.db"
        if f2.exists() and sentido != "enviados" and len(out) < lim:
            c = sqlite3.connect(f2, timeout=20)
            c.row_factory = sqlite3.Row
            q = "SELECT id, de, nombre, asunto, recibido, resumen, substr(texto,1,600) AS t, estado, pedido FROM mensajes WHERE 1=1"
            args = []
            for p in palabras:
                q += " AND (asunto LIKE ? OR texto LIKE ? OR de LIKE ? OR nombre LIKE ?)"
                args += [f"%{p}%"] * 4
            if d:
                q += " AND recibido>=?"; args.append(d)
            if h:
                q += " AND recibido<=?"; args.append(h)
            vistos = {(o["asunto"], o["de"]) for o in out}
            for r in c.execute(q + " ORDER BY recibido DESC LIMIT ?", args + [lim]).fetchall():
                de = f"{r['nombre'] or ''} <{r['de']}>"
                if (r["asunto"], de) in vistos:
                    continue
                out.append({"id": "c:" + r["id"], "enviado": False, "fecha": __import__("time").strftime("%d/%m/%Y %H:%M", __import__("time").localtime(r["recibido"] or 0)),
                            "de": de, "asunto": r["asunto"], "resumen": r["resumen"], "estado_panel": r["estado"], "pedido": r["pedido"],
                            "texto": re.sub(r"\s+", " ", r["t"] or "")[:400]})
            c.close()
        return out[:lim] or "No hay correos con eso"

    def correo_leer(a):
        import sqlite3
        i = str(a.get("id") or "")
        if i.startswith("h:"):
            c = sqlite3.connect(data_dir / "seguimiento.db", timeout=20); c.row_factory = sqlite3.Row
            r = c.execute("SELECT enviado, de, nombre, para, asunto, ts, texto, adjuntos FROM hist WHERE id=?", (i[2:],)).fetchone(); c.close()
        elif i.startswith("c:"):
            c = sqlite3.connect(data_dir / "correo.db", timeout=20); c.row_factory = sqlite3.Row
            r = c.execute("SELECT de, nombre, asunto, fecha, texto, adjuntos, resumen, datos FROM mensajes WHERE id=?", (i[2:],)).fetchone(); c.close()
        else:
            return "id no válido"
        if not r:
            return "No encuentro ese correo"
        d = dict(r)
        d["texto"] = (d.get("texto") or "")[:6000]
        return d

    MODELOS_LECTURA = {"sale.order", "sale.order.line", "account.move", "res.partner", "product.product", "stock.picking", "purchase.order",
                       "purchase.order.line", "pos.order", "crm.lead"}
    CONTABLES = {"account.move"}

    def _rel(v):
        return v[1] if isinstance(v, list) and len(v) == 2 else v

    def consulta(a, cids, restringido):
        m = a.get("modelo", "")
        if m not in MODELOS_LECTURA or (restringido and m in CONTABLES):
            return f"Modelo no permitido: {m}"
        dom = a.get("dominio") or []
        dom = [tuple(x) if isinstance(x, list) else x for x in dom]
        if restringido and m not in ("product.product", "res.partner"):
            dom = dom + [("company_id", "in", cids)]
        agr, sumar = a.get("agrupar"), a.get("sumar") or []
        if agr:
            campo, _, gran = agr.partition(":")
            rs = odoo.search_read(m, dom, [campo] + sumar, company_ids=cids, limit=20000)
            g = {}
            for r in rs:
                k = r.get(campo)
                if gran and isinstance(k, str):
                    k = k[:7] if gran == "month" else k[:4] if gran == "year" else k[:10]
                k = _rel(k) if k else "(sin dato)"
                e = g.setdefault(str(k), {"grupo": str(k), "registros": 0, **{c: 0 for c in sumar}})
                e["registros"] += 1
                for c in sumar:
                    e[c] += r.get(c) or 0
            out = sorted(g.values(), key=lambda e: -(e[sumar[0]] if sumar else e["registros"]))
            if gran:
                out.sort(key=lambda e: e["grupo"])
            return {"grupos": [{k: (round(v, 2) if isinstance(v, float) else v) for k, v in e.items()} for e in out[:60]], "total_grupos": len(out),
                    "total_registros": len(rs)}
        campos = a.get("campos") or ["display_name"]
        rs = odoo.search_read(m, dom, campos, company_ids=cids, limit=min(int(a.get("limite") or 40), 200), order=a.get("orden") or None)
        return [{k: _rel(v) for k, v in r.items()} for r in rs]

    def historial(a, cids):
        pid = a.get("partner_id")
        if not pid:
            ps = odoo.search_read("res.partner", [("name", "ilike", a.get("cliente") or ""), ("parent_id", "=", False)], ["display_name"], company_ids=cids, limit=5)
            if not ps:
                return "No encuentro ese cliente"
            if len(ps) > 1 and not a.get("cliente", "").strip().lower() == ps[0]["display_name"].lower():
                pass
            pid = ps[0]["id"]
        dom = [("order_id.partner_id", "child_of", pid), ("order_id.state", "in", ["sale", "done"]), ("display_type", "=", False)]
        if a.get("texto"):
            dom.append(("name", "ilike", a["texto"]))
        ls = odoo.search_read("sale.order.line", dom, ["product_id", "product_uom_qty", "price_unit", "discount", "order_id", "create_date"],
                              company_ids=cids, limit=3000, order="id desc")
        g = {}
        for l in ls:
            if not l.get("product_id"):
                continue
            e = g.setdefault(l["product_id"][0], {"product_id": l["product_id"][0], "articulo": l["product_id"][1], "veces": 0, "cantidad": 0,
                                                  "ultimo_precio": l["price_unit"], "dto": l.get("discount") or 0, "ultima_fecha": (l.get("create_date") or "")[:10],
                                                  "ultimo_pedido": l["order_id"][1]})
            e["veces"] += 1
            e["cantidad"] += l["product_uom_qty"]
        return sorted(g.values(), key=lambda e: (-e["veces"], e["articulo"]))[:60]

    def grupo():
        return [c["name"].split()[0].upper() for c in odoo.search_read("res.company", [], ["name"])]

    def es_grupo(nombre, claves):
        n = (nombre or "").upper()
        return any(k in n for k in claves)

    def devolver(a, cids):
        pid = int(a["albaran_id"])
        pk = odoo.search_read("stock.picking", [("id", "=", pid), ("picking_type_code", "=", "outgoing"), ("state", "=", "done")],
                              ["name", "company_id", "sale_id", "partner_id"], company_ids=cids)
        if not pk:
            return "Ese albarán no es una entrega validada"
        pk = pk[0]
        c1 = [pk["company_id"][0]] + [c for c in cids if c != pk["company_id"][0]]
        quiere = {int(x["product_id"]): float(x["cantidad"]) for x in a.get("articulos") or [] if float(x.get("cantidad") or 0) > 0}
        if not quiere:
            return "No has dicho qué artículos ni cuántos"
        wctx = {"active_id": pid, "active_ids": [pid], "active_model": "stock.picking", "allowed_company_ids": c1}
        w = odoo.call("stock.return.picking", "create", None, vals_list=[{"picking_id": pid}], context=wctx)
        w = w[0] if isinstance(w, list) else w
        lineas = odoo.search_read("stock.return.picking.line", [("wizard_id", "=", w)], ["product_id", "move_quantity", "quantity"], company_ids=c1)
        faltan = set(quiere)
        for l in lineas:
            q = quiere.get(l["product_id"][0], 0)
            if q > (l.get("move_quantity") or q):
                return f"Del artículo {l['product_id'][1]} solo se entregaron {l['move_quantity']:g} en ese albarán"
            faltan.discard(l["product_id"][0])
            odoo.call("stock.return.picking.line", "write", None, ids=[l["id"]], vals={"quantity": q, "to_refund": True}, context=wctx)
        if faltan:
            return f"Esos artículos no están en el albarán {pk['name']}"
        try:
            res = odoo.call("stock.return.picking", "action_create_returns", None, ids=[w], context=wctx)
        except Exception:
            res = odoo.call("stock.return.picking", "create_returns", None, ids=[w], context=wctx)
        rid = (res or {}).get("res_id")
        if not rid:
            return "Odoo no ha creado la devolución; hazla en Odoo desde el albarán (botón Devolver)"
        # validar la devolución: el material vuelve a entrar
        rp = odoo.search_read("stock.picking", [("id", "=", rid)], ["name", "move_ids"], company_ids=c1)[0]
        for m in odoo.search_read("stock.move", [("id", "in", rp["move_ids"])], ["product_uom_qty"], company_ids=c1):
            odoo.call("stock.move", "write", c1, ids=[m["id"]], vals={"quantity": m["product_uom_qty"], "picked": True})
        v = odoo.call("stock.picking", "button_validate", c1, ids=[rid])
        if isinstance(v, dict) and v.get("res_model"):
            return f"He creado la devolución {rp['name']} pero Odoo pide confirmar algo más ({v.get('name')}): termínala en Odoo"
        out = {"devolucion": rp["name"], "validada": True, "de_albaran": pk["name"]}
        so = (pk.get("sale_id") or [0])[0]
        if so:
            sl = odoo.search_read("sale.order.line", [("order_id", "=", so), ("product_id", "in", list(quiere))],
                                  ["product_id", "product_uom_qty", "qty_delivered", "qty_invoiced"], company_ids=c1)
            if not a.get("reponer"):
                for l in sl:
                    nueva = max(l["qty_delivered"], l["product_uom_qty"] - quiere.get(l["product_id"][0], 0))
                    if nueva != l["product_uom_qty"]:
                        odoo.call("sale.order.line", "write", c1, ids=[l["id"]], vals={"product_uom_qty": nueva})
                out["pedido"] = "quitado del pedido para que no vuelva a salir como pendiente"
            else:
                out["pedido"] = "queda pendiente de volver a servir (sale en el Panel AC)"
            if a.get("abonar") and any(l["qty_invoiced"] > 0 for l in sl):
                wi = odoo.call("sale.advance.payment.inv", "create", None, vals_list=[{"advance_payment_method": "delivered"}],
                               context={"active_ids": [so], "active_id": so, "active_model": "sale.order", "allowed_company_ids": c1})
                wi = wi[0] if isinstance(wi, list) else wi
                odoo.call("sale.advance.payment.inv", "create_invoices", None, ids=[wi],
                          context={"active_ids": [so], "active_id": so, "active_model": "sale.order", "allowed_company_ids": c1})
                ab = odoo.search_read("account.move", [("move_type", "=", "out_refund"), ("state", "=", "draft"), ("invoice_origin", "ilike", odoo.search_read(
                    "sale.order", [("id", "=", so)], ["name"], company_ids=c1)[0]["name"])], ["name", "amount_total"], company_ids=c1, limit=1, order="id desc")
                out["abono"] = f"abono en borrador por {ab[0]['amount_total']:.2f} € (lo revisa contabilidad)" if ab else "no hacía falta abono"
        return out

    def ejecutar(nombre, a, cids, restringido=False):
        if nombre == "consulta_odoo":
            return consulta(a, cids, restringido)
        if nombre == "historial_cliente":
            return historial(a, cids)
        if nombre in CORREO_HERR:
            if restringido:
                return "Los correos solo los puede consultar administración."
            return correos_buscar(a) if nombre == "buscar_correos" else correo_leer(a)
        oculta = grupo() if restringido else []
        if nombre in ESCRITURA and not a.get("confirmado"):
            return "NO HECHO: primero explica al usuario exactamente qué vas a cambiar y espera a que diga que sí."
        if nombre == "buscar_articulos":
            t = a["texto"].strip()
            dom = ["|", "|", ("name", "ilike", t), ("default_code", "ilike", t), ("barcode", "=", t)]
            ps = odoo.search_read("product.product", dom, ["display_name", "default_code", "barcode", "lst_price", "qty_available"], company_ids=cids, limit=12)
            if not ps:
                palabras = [w for w in t.split() if len(w) > 1]
                if len(palabras) > 1:
                    ps = odoo.search_read("product.product", [("name", "ilike", w) for w in palabras], ["display_name", "default_code", "barcode", "lst_price", "qty_available"],
                                          company_ids=cids, limit=12)
            if not ps:
                return "No hay artículos con ese texto"
            qs = odoo.search_read("stock.quant", [("product_id", "in", [p["id"] for p in ps]), ("location_id.usage", "=", "internal"), ("company_id", "in", cids)],
                                  ["product_id", "location_id", "quantity", "reserved_quantity"], company_ids=cids, limit=500)
            out = []
            for p in ps:
                st = {}
                for q in qs:
                    if q["product_id"][0] == p["id"] and q["quantity"]:
                        loc = q["location_id"][1].split("/")[0]
                        s = st.setdefault(loc, {"stock": 0, "reservado": 0})
                        s["stock"] += q["quantity"]; s["reservado"] += q["reserved_quantity"]
                out.append({"product_id": p["id"], "articulo": p["display_name"], "barras": p.get("barcode") or "", "precio": p["lst_price"],
                            "stock_por_ubicacion": st or "sin stock en ninguna ubicación"})
            return out
        if nombre == "pedidos_pendientes":
            d = odoo.call_kw("sale.order", "get_panel_data", [], company_ids=cids)
            f = (a.get("filtro") or "").lower()
            out = []
            for o in d.get("orders", []):
                if es_grupo(o["partner_name"], oculta):
                    continue
                for l in o["lines"]:
                    txt = f"{o['order_name']} {o['partner_name']} {l['product_name']} {l.get('product_code')}".lower()
                    if not f or f in txt:
                        out.append({"tipo": "cliente", "pedido": o["order_name"], "order_id": o["order_id"], "cliente": o["partner_name"], "fecha": o["date"],
                                    "line_id": l["line_id"], "articulo": l["product_name"], "product_id": l["product_id"], "pedido_uds": l["qty_ordered"],
                                    "pendiente": l["qty_pending"], "estado": l["badge_label"], "stock": l["stock_by_loc"]})
            for p in d.get("reposicion", []):
                for l in p["lines"]:
                    txt = f"{p['picking_name']} {p['store_name']} {l['product_name']} {l.get('product_code')}".lower()
                    if not f or f in txt:
                        out.append({"tipo": "tienda", "pedido": p["picking_name"], "tienda": p["store_name"], "fecha": p["date"], "move_id": l["move_id"],
                                    "articulo": l["product_name"], "product_id": l["product_id"], "pendiente": l["qty_pending"], "estado": l["badge_label"]})
            locs = {str(x["id"]): x["code"] for x in d.get("locations", [])}
            for x in out:
                if "stock" in x:
                    x["stock"] = {locs.get(k, k): v for k, v in x["stock"].items() if v}
            return out[:80] if out else "No hay nada pendiente con ese filtro"
        if nombre == "ver_pedido":
            if a.get("pedido"):
                dom = [("name", "ilike", a["pedido"])]
            elif a.get("cliente"):
                dom = [("partner_id.name", "ilike", a["cliente"])]
            else:
                return "Dime el número de pedido o el cliente"
            os_ = odoo.search_read("sale.order", dom, ["name", "partner_id", "date_order", "state", "delivery_status", "invoice_status", "amount_total", "client_order_ref"],
                                   company_ids=cids, limit=5, order="date_order desc")
            os_ = [o for o in os_ if not es_grupo((o.get("partner_id") or [0, ""])[1], oculta)]
            if not os_:
                return "No encuentro ese pedido"
            for o in os_:
                o["lineas"] = [{"line_id": l["id"], "articulo": l["product_id"][1] if l["product_id"] else l["name"], "pedido": l["product_uom_qty"],
                                "servido": l["qty_delivered"], "facturado": l["qty_invoiced"]}
                               for l in odoo.search_read("sale.order.line", [("order_id", "=", o["id"]), ("display_type", "=", False)],
                                                         ["product_id", "name", "product_uom_qty", "qty_delivered", "qty_invoiced"], company_ids=cids)]
                o["cliente"] = o.pop("partner_id")[1]
                o["enlace"] = f"{odoo_url}/odoo/sales/{o['id']}"
            return os_
        if nombre == "compras_de_articulo":
            return {"estado": odoo.call_kw("sale.order", "get_purchase_status", [a["product_id"]], company_ids=cids),
                    "proveedores": odoo.call_kw("sale.order", "get_supplier_info", [a["product_id"]], company_ids=cids)}
        if nombre == "pendiente_de_proveedores":
            pk = odoo.search_read("stock.picking", [("picking_type_code", "=", "incoming"), ("state", "in", ["assigned", "confirmed", "waiting"])],
                                  ["name", "partner_id", "origin", "scheduled_date", "move_ids"], company_ids=cids, limit=100)
            mids = [m for p in pk for m in p["move_ids"]]
            mv = odoo.search_read("stock.move", [("id", "in", mids)], ["picking_id", "product_id", "product_uom_qty"], company_ids=cids) if mids else []
            f = (a.get("filtro") or "").lower()
            out = []
            for p in pk:
                ls = [f"{m['product_id'][1]} x{m['product_uom_qty']:g}" for m in mv if m["picking_id"][0] == p["id"]]
                txt = f"{p['name']} {(p['partner_id'] or [0, ''])[1]} {p.get('origin')} {' '.join(ls)}".lower()
                if not f or f in txt:
                    out.append({"recepcion": p["name"], "proveedor": (p["partner_id"] or [0, ""])[1], "pedido": p.get("origin"),
                                "previsto": (p.get("scheduled_date") or "")[:10], "articulos": ls})
            return out or "No hay nada pendiente de llegar con ese filtro"
        if nombre == "entregas_cliente":
            dom = [("picking_type_code", "=", "outgoing"), ("state", "=", "done")]
            if a.get("albaran"):
                dom.append(("name", "ilike", a["albaran"]))
            elif a.get("pedido"):
                dom.append(("origin", "ilike", a["pedido"]))
            elif a.get("cliente"):
                dom.append(("partner_id.name", "ilike", a["cliente"]))
            else:
                return "Dime el pedido, el albarán o el cliente"
            pk = odoo.search_read("stock.picking", dom, ["name", "partner_id", "origin", "date_done", "move_ids", "sale_id"], company_ids=cids, limit=8, order="date_done desc")
            pk = [p for p in pk if not es_grupo((p.get("partner_id") or [0, ""])[1], oculta)]
            if not pk:
                return "No encuentro entregas validadas con eso"
            mids = [m for p in pk for m in p["move_ids"]]
            mv = odoo.search_read("stock.move", [("id", "in", mids), ("state", "=", "done")], ["picking_id", "product_id", "quantity"], company_ids=cids)
            return [{"albaran_id": p["id"], "albaran": p["name"], "cliente": (p.get("partner_id") or [0, ""])[1], "pedido": p.get("origin"),
                     "fecha": (p.get("date_done") or "")[:10],
                     "servido": [{"product_id": m["product_id"][0], "articulo": m["product_id"][1], "cantidad": m["quantity"]} for m in mv if m["picking_id"][0] == p["id"]]}
                    for p in pk]
        if nombre == "devolucion_cliente":
            return devolver(a, cids)
        if nombre == "pedir_a_proveedor":
            return odoo.call_kw("sale.order", "ac_create_purchase_order", [a["product_id"], a["partner_id"], a["cantidad"], a.get("linea_pedido_id") or False], company_ids=cids)
        if nombre == "cambiar_cantidad":
            if a.get("move_id"):
                return odoo.call_kw("sale.order", "update_reposicion_qty", [a["move_id"], a["cantidad"]], company_ids=cids)
            return odoo.call_kw("sale.order", "update_order_line_qty", [a["line_id"], a["cantidad"]], company_ids=cids)
        if nombre == "quitar_linea":
            if a.get("move_id"):
                return odoo.call_kw("sale.order", "cancel_reposicion_move", [a["move_id"]], company_ids=cids)
            ln = odoo.search_read("sale.order.line", [("id", "=", a["line_id"])], ["state", "qty_delivered"], company_ids=cids)
            if not ln:
                return "No existe esa línea"
            if ln[0]["qty_delivered"]:
                return "Esa línea ya tiene algo servido: solo se puede bajar la cantidad hasta lo servido"
            if ln[0]["state"] in ("draft", "sent"):
                odoo.call("sale.order.line", "unlink", cids, ids=[a["line_id"]])
            else:
                odoo.call("sale.order.line", "write", cids, ids=[a["line_id"]], vals={"product_uom_qty": 0})
            return "Quitada"
        if nombre == "anadir_linea":
            odoo.call("sale.order.line", "create", cids, vals_list=[{"order_id": a["order_id"], "product_id": a["product_id"], "product_uom_qty": a["cantidad"]}])
            return "Añadida"
        return "Herramienta desconocida"

    @app.get("/api/correo_export")
    async def correo_export(request: Request, de: str, desde: str = "", texto: int = 500, limite: int = 2000):
        """Solo administración: correos recibidos de un dominio/remitente (histórico + bandeja), para repasarlos en bloque."""
        import sqlite3
        u = current_user(request)
        _, dom = scope(u, "all")
        if dom:
            raise HTTPException(403, "Solo administración")
        d = (_ts(desde) or 0) if desde else 0
        out, vistos = [], set()
        for f, q in (("seguimiento.db", "SELECT id, de, nombre, para, asunto, ts, substr(texto,1,?) AS t, adjuntos FROM hist WHERE enviado=0 AND de LIKE ? AND ts>=? ORDER BY ts"),
                     ("correo.db", "SELECT id, de, nombre, '' AS para, asunto, recibido AS ts, substr(texto,1,?) AS t, adjuntos FROM mensajes WHERE de LIKE ? AND recibido>=? ORDER BY recibido")):
            p = data_dir / f
            if not p.exists():
                continue
            c = sqlite3.connect(p, timeout=20); c.row_factory = sqlite3.Row
            try:
                for r in c.execute(q, (int(texto), f"%{de}%", d)).fetchall():
                    k = (r["asunto"], r["de"], int((r["ts"] or 0) // 60))
                    if k in vistos:
                        continue
                    vistos.add(k)
                    adj = r["adjuntos"] or ""
                    try:
                        adj = ", ".join(a.get("nombre") or a.get("name") or "" for a in __import__("json").loads(adj)) if adj.startswith("[") else adj
                    except Exception:
                        pass
                    out.append({"id": ("h:" if f.startswith("seg") else "c:") + str(r["id"]), "ts": r["ts"],
                                "fecha": __import__("time").strftime("%Y-%m-%d %H:%M", __import__("time").localtime(r["ts"] or 0)),
                                "de": f"{r['nombre'] or ''} <{r['de']}>", "asunto": r["asunto"] or "", "adjuntos": str(adj)[:200],
                                "texto": re.sub(r"\s+", " ", r["t"] or "")})
            finally:
                c.close()
        out.sort(key=lambda x: x["ts"] or 0)
        return out[:limite]

    @app.post("/api/asistente")
    async def asistente(request: Request):
        u = current_user(request)
        if not clave():
            raise HTTPException(400, "Falta la clave de Claude en el NAS")
        cids, dom = scope(u, "all")
        restringido = bool(dom)
        b = await request.json()
        hist = [m for m in (b.get("historial") or [])[-14:] if m.get("role") in ("user", "assistant") and m.get("content")]
        while hist and hist[0]["role"] != "user":
            hist.pop(0)
        msgs = hist + [{"role": "user", "content": b.get("mensaje") or ""}]
        pantalla = (b.get("pantalla") or "")[:80]
        sistema = (f"Eres el asistente del panel de Folder Castellón (papelería y material de oficina; empresas DISTRIPLUS, LOGIPAPER, INGRAF, FERMASA). "
                   f"Hoy es {__import__('datetime').date.today().isoformat()}. El usuario está ahora en la pantalla: {pantalla or 'inicio'}; si la pregunta es ambigua, "
                   "entiende que va de esa pantalla. Para preguntas de negocio (ventas, facturación, clientes, cobros, compras, presupuestos) usa consulta_odoo "
                   "agrupando y sumando en vez de traer muchos registros; importes sin IVA con amount_untaxed / price_subtotal salvo que pidan con IVA. "
                   "Si una respuesta se entiende mejor con un gráfico, añade al final un bloque ```grafico {\"titulo\": \"...\", \"etiquetas\": [...], \"valores\": [...]}``` "
                   "(máx. 15 barras). Termina SIEMPRE con un bloque ```sugerencias [\"...\", \"...\"]``` con 2-4 siguientes preguntas útiles y cortas. "
                   f"Hablas con {u.capitalize()}, en español, "
                   "con frases cortas y claras, como un compañero. Usas las herramientas para consultar Odoo: stock por ubicación "
                   "(AC = Almacén Central, IMPT = imprenta, VP = Logipaper, T1/T2/T3 = tiendas), pedidos de clientes y reposiciones de tiendas "
                   "pendientes, pedidos a proveedor y lo que falta por llegar. No inventes datos: si no lo encuentras, dilo. "
                   "Para CAMBIAR algo en Odoo (pedir a proveedor, cambiar cantidades, quitar o añadir líneas): primero di exactamente qué vas a "
                   "hacer y pregunta '¿lo hago?'; solo cuando el usuario conteste que sí, llama a la herramienta con confirmado=true. "
                   "DEVOLUCIONES DE CLIENTE: busca la entrega con entregas_cliente, confirma qué artículos y cuántos devuelve, pregunta si hay que "
                   "volver a enviárselo (reponer) y si ya estaba facturado si se hace abono; resume y pregunta '¿lo hago?' antes de devolucion_cliente. "
                   "Si te piden algo que no puedes hacer (por ejemplo validar entregas o traspasos), explica cómo hacerlo en el "
                   "Panel AC o en Odoo y no lo intentes. Cuando des listas, usa viñetas cortas y **negritas** para lo importante."
                   + ("" if restringido else " CORREOS: con buscar_correos y leer_correo consultas todo lo recibido y enviado (precios dados, qué pidió un cliente, "
                      "si se le mandó algo); di siempre de qué correo sale cada dato (fecha y asunto). Para costes, presupuestos y pedidos cruza con Odoo.")
                   + (" Trabajas solo con DISTRIPLUS: no menciones nunca otras empresas ni ventas entre empresas." if restringido else ""))
        hechos = []

        def llamar():
            texto = ""
            for _ in range(10):
                r = http.post(os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com") + "/v1/messages", headers={
                    "x-api-key": clave(), "anthropic-version": "2023-06-01", "content-type": "application/json"},
                    json={"model": modelo, "max_tokens": 4000, "system": sistema, "tools": [h for h in HERR if not (restringido and h["name"] in CORREO_HERR)], "messages": msgs})
                if r.status_code != 200:
                    raise HTTPException(502, f"Claude respondió {r.status_code}: {r.text[:300]}")
                res = r.json()
                bl = res.get("content", [])
                texto = "".join(x.get("text", "") for x in bl if x.get("type") == "text").strip() or texto
                usos = [x for x in bl if x.get("type") == "tool_use"]
                msgs.append({"role": "assistant", "content": bl})
                if not usos:
                    return texto
                outs = []
                for t in usos:
                    try:
                        out = ejecutar(t["name"], t.get("input") or {}, cids, restringido)
                        if t["name"] in ESCRITURA and (t.get("input") or {}).get("confirmado"):
                            hechos.append(t["name"])
                    except Exception as e:
                        out = f"Error: {e}"
                    outs.append({"type": "tool_result", "tool_use_id": t["id"], "content": json.dumps(out, ensure_ascii=False, default=str)[:30000]})
                msgs.append({"role": "user", "content": outs})
            return texto or "No he terminado, dime si sigo."

        texto = await asyncio.to_thread(llamar)
        return {"texto": texto, "cambios": bool(hechos)}
