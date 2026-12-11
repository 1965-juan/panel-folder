"""Clientes: todas las compras de un cliente en un sitio (pedidos, albaranes, tickets de tienda y facturas)
y enviar el albarán valorado por email desde el panel (también los de los tickets del TPV)."""
import html
import re

from fastapi import Request, HTTPException

TODAS = [1, 2, 3, 4, 5]
EMP = {1: "Distriplus", 2: "Fermasa", 3: "Fermasa Inm.", 4: "Logipaper", 5: "Ingraf"}
PLANTILLA_ALBARAN = 82        # «Panel - Mensaje al cliente con albarán» (adjunta el albarán valorado con membrete)
EMAIL_RE = r"[^@\s,;]+@[^@\s,;]+\.[A-Za-z]{2,}"


def setup(app, *, odoo, current_user, guard, es_admin, modulos_de, tienda_de, nombre_usuario, odoo_url=""):

    def puede(u):
        m = modulos_de(u) or []
        return es_admin(u) or "ventas" in m or "tienda" in m or "ac" in m or bool(tienda_de(u))

    def ve_facturas(u):
        return es_admin(u) or u == "contabilidad" or "facturacion" in (modulos_de(u) or [])

    def chk(request):
        u = current_user(request)
        if not puede(u):
            raise HTTPException(403, "No tienes acceso a clientes")
        return u

    @app.get("/api/cliente/buscar")
    def buscar(request: Request, q: str = ""):
        chk(request)
        q = q.strip()
        if len(q) < 2:
            return []

        def run():
            ps = odoo.search_read("res.partner", [("active", "=", True), ("parent_id", "=", False),
                                                  "|", "|", "|", ("name", "ilike", q), ("vat", "ilike", q), ("ref", "ilike", q), ("email", "ilike", q)],
                                  ["name", "vat", "city", "email"], company_ids=TODAS, limit=25, order="name")
            return [{"id": p["id"], "nombre": p["name"], "nif": p.get("vat") or "", "ciudad": p.get("city") or "", "email": p.get("email") or ""} for p in ps]
        return guard(run)

    @app.get("/api/cliente/{pid}/historial")
    def historial(request: Request, pid: int, desde: str = ""):
        u = chk(request)
        fact = ve_facturas(u)
        desde = desde if re.fullmatch(r"\d{4}-\d{2}-\d{2}", desde or "") else "2025-11-01"

        def run():
            p = odoo.search_read("res.partner", [("id", "=", pid)], ["name", "vat", "email", "phone", "street", "city", "property_payment_term_id"], company_ids=TODAS)
            if not p:
                raise HTTPException(404, "No encuentro el cliente")
            p = p[0]
            ids = [x["id"] for x in odoo.search_read("res.partner", [("id", "child_of", pid), ("active", "in", [True, False])], ["id"], company_ids=TODAS, limit=500)]
            out = []
            # pedidos y presupuestos
            for s in odoo.search_read("sale.order", [("partner_id", "in", ids), ("date_order", ">=", desde)],
                                      ["name", "date_order", "amount_total", "state", "invoice_status", "company_id", "client_order_ref", "picking_ids"],
                                      company_ids=TODAS, limit=500, order="date_order desc"):
                est = {"draft": "presupuesto", "sent": "presupuesto enviado", "sale": "pedido", "cancel": "cancelado"}.get(s["state"], s["state"])
                if s["state"] == "sale":
                    est += {"invoiced": " · facturado", "to invoice": " · por facturar"}.get(s["invoice_status"], "")
                out.append({"tipo": "pedido", "doc": s["name"], "fecha": s["date_order"][:16], "importe": s["amount_total"], "estado": est,
                            "empresa": EMP.get(s["company_id"][0], ""), "ref": s.get("client_order_ref") or "", "url": f"{odoo_url}/odoo/sales/{s['id']}"})
            # albaranes de salida (de pedidos y de tickets)
            pks = odoo.search_read("stock.picking", [("partner_id", "in", ids), ("picking_type_code", "=", "outgoing"), ("state", "=", "done"),
                                                     ("date_done", ">=", desde)],
                                   ["name", "date_done", "origin", "company_id", "pos_order_id", "sale_id"], company_ids=TODAS, limit=800, order="date_done desc")
            for k in pks:
                out.append({"tipo": "albaran", "doc": k["name"], "fecha": (k.get("date_done") or "")[:16], "importe": None,
                            "estado": "ticket de tienda" if k.get("pos_order_id") else "albarán", "empresa": EMP.get(k["company_id"][0], ""),
                            "ref": k.get("origin") or "", "picking_id": k["id"], "url": f"{odoo_url}/odoo/action-stock.action_picking_tree_all/{k['id']}"})
            # tickets de tienda con el cliente
            pos = odoo.search_read("pos.order", [("partner_id", "in", ids), ("date_order", ">=", desde), ("state", "in", ["paid", "done", "invoiced"])],
                                   ["name", "date_order", "amount_total", "account_move", "config_id", "company_id", "payment_ids", "picking_ids"],
                                   company_ids=TODAS, limit=800, order="date_order desc")
            formas = {}
            pids = [x for o in pos for x in o["payment_ids"]]
            if pids:
                for pm in odoo.search_read("pos.payment", [("id", "in", pids)], ["pos_order_id", "payment_method_id"], company_ids=TODAS, limit=2000):
                    formas.setdefault(pm["pos_order_id"][0], set()).add(pm["payment_method_id"][1])
            for o in pos:
                fs = formas.get(o["id"], set())
                out.append({"tipo": "ticket", "doc": o["name"], "fecha": o["date_order"][:16], "importe": o["amount_total"],
                            "estado": (", ".join(sorted(fs)) or "") + (" · facturado" if o.get("account_move") else ""),
                            "empresa": EMP.get(o["company_id"][0], ""), "ref": o["config_id"][1], "picking_id": (o.get("picking_ids") or [None])[0],
                            "url": f"{odoo_url}/odoo/action-point_of_sale.action_pos_pos_form/{o['id']}"})
            # facturas (solo administración / contabilidad)
            if fact:
                for f in odoo.search_read("account.move", [("partner_id", "in", ids), ("move_type", "in", ["out_invoice", "out_refund"]), ("state", "=", "posted"),
                                                           ("invoice_date", ">=", desde)],
                                          ["name", "invoice_date", "amount_total_signed", "payment_state", "company_id", "ref", "invoice_origin"],
                                          company_ids=TODAS, limit=800, order="invoice_date desc"):
                    out.append({"tipo": "factura", "doc": f["name"], "fecha": f["invoice_date"] or "", "importe": f["amount_total_signed"],
                                "estado": {"paid": "cobrada", "not_paid": "pendiente", "partial": "cobro parcial", "in_payment": "en pago", "reversed": "abonada"}.get(f["payment_state"], f["payment_state"]),
                                "empresa": EMP.get(f["company_id"][0], ""), "ref": f.get("ref") or f.get("invoice_origin") or "",
                                "url": f"{odoo_url}/odoo/action-account.action_move_out_invoice_type/{f['id']}"})
            # quitar los albaranes de ticket (ya salen como ticket con su botón de enviar)
            tickets_pk = {x["picking_id"] for x in out if x["tipo"] == "ticket" and x.get("picking_id")}
            out = [x for x in out if not (x["tipo"] == "albaran" and x.get("picking_id") in tickets_pk)]
            out.sort(key=lambda x: x["fecha"] or "", reverse=True)
            return {"cliente": {"id": p["id"], "nombre": p["name"], "nif": p.get("vat") or "", "email": p.get("email") or "", "telefono": p.get("phone") or "",
                                "direccion": " ".join(x for x in [p.get("street") or "", p.get("city") or ""] if x),
                                "pago": (p.get("property_payment_term_id") or [0, "Contado"])[1]},
                    "movimientos": out, "ve_facturas": fact, "desde": desde}
        return guard(run)

    @app.post("/api/albaran/enviar")
    async def enviar_albaran(request: Request):
        """{picking_id, email, texto?}: envía el albarán valorado (PDF) al cliente desde info@foldercastellon.es."""
        u = chk(request)
        b = await request.json()
        pid = int(b.get("picking_id") or 0)
        if not pid and b.get("pos_order_id"):
            o = odoo.search_read("pos.order", [("id", "=", int(b["pos_order_id"]))], ["picking_ids"], company_ids=TODAS)
            pid = (o[0]["picking_ids"] or [0])[0] if o else 0
        para = ",".join(e.strip() for e in re.split(r"[;,\s]+", b.get("email") or "") if e.strip())
        if not pid:
            raise HTTPException(400, "Falta el albarán")
        if not para or not all(re.fullmatch(EMAIL_RE, e) for e in para.split(",")):
            raise HTTPException(400, "Pon un email válido")

        def run():
            pk = odoo.search_read("stock.picking", [("id", "=", pid)], ["name", "company_id", "partner_id", "origin", "state"], company_ids=TODAS)
            if not pk:
                raise HTTPException(404, "No encuentro el albarán")
            pk = pk[0]
            if pk["state"] != "done":
                raise HTTPException(400, "Ese albarán todavía no está hecho")
            emp = pk["company_id"][0]
            cli = (pk.get("partner_id") or [0, ""])[1]
            texto = (b.get("texto") or "").strip() or (f"Buenos días:\n\nLe adjuntamos el albarán {pk['name']}" +
                                                       (f" ({pk['origin']})" if pk.get("origin") else "") + ".\n\nMuchas gracias.")
            cuerpo = "".join(f"<p>{html.escape(x).replace(chr(10), '<br>')}</p>" for x in texto.split("\n\n"))
            body = f"""<div style="font-family:Arial,Helvetica,sans-serif;color:#1f1b2e;font-size:15px;line-height:1.5;max-width:640px">{cuerpo}
<p><b>Folder Castellón</b><br><span style="color:#6b6778;font-size:13px">info@foldercastellon.es · Tel. 964 27 04 31 · www.foldercastellon.com</span></p></div>"""
            ev = {"email_to": para, "subject": f"Albarán {pk['name']} · Folder Castellón", "body_html": body,
                  "email_from": "Folder Castellón <info@foldercastellon.es>", "reply_to": "info@foldercastellon.es", "recipient_ids": [(6, 0, [])]}
            odoo.call("mail.template", "send_mail", [emp], ids=[PLANTILLA_ALBARAN], res_id=pid, force_send=True, email_values=ev)
            try:
                odoo.call("stock.picking", "message_post", [emp], ids=[pid], message_type="comment", subtype_xmlid="mail.mt_note",
                          body=f"Albarán enviado por email a {html.escape(para)} desde el panel por {html.escape(nombre_usuario(u))}.")
            except Exception:
                pass
            return {"ok": True, "para": para, "albaran": pk["name"], "cliente": cli}
        return guard(run)
