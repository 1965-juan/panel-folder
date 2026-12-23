"""Facturas a la Administración (FACe): clientes con códigos DIR3 y sus facturas para que contabilidad las suba al portal.

- Un cliente «es FACe» si en Odoo tiene contactos hijos con código de centro administrativo (DIR3): oficina contable (rol 1),
  órgano gestor (rol 2) y unidad tramitadora (rol 3). Así lo usa el módulo Facturae de Odoo para generar el XML firmado.
- Desde el panel se pueden dar de alta esos tres códigos a un cliente (queda marcado como FACe).
- Lista de facturas de esos clientes: XML Facturae firmado para descargar (si falta, se genera con el envío oficial de Odoo),
  y Mayte apunta cuándo la ha subido a FACe y su nº de registro.
"""
import base64
import sqlite3
import threading
import time

from fastapi import HTTPException, Request
from fastapi.responses import Response

T = [1, 2, 3, 4, 5]
ROLES = {1: "Oficina contable", 2: "Órgano gestor", 3: "Unidad tramitadora"}


def setup(app, *, odoo, current_user, guard, data_dir, es_admin):
    lock = threading.Lock()

    def con():
        c = sqlite3.connect(data_dir / "face.db", timeout=20)
        c.row_factory = sqlite3.Row
        c.execute("CREATE TABLE IF NOT EXISTS subida (move_id INTEGER PRIMARY KEY, registro TEXT, usuario TEXT, cuando REAL)")
        return c

    def permiso(request):
        u = current_user(request)
        if not (es_admin(u) or u == "contabilidad"):
            raise HTTPException(403, "Solo administración y contabilidad")
        return u

    def clientes_face():
        ac = odoo.search_read("res.partner", [("l10n_es_edi_facturae_ac_center_code", "!=", False)],
                              ["commercial_partner_id", "l10n_es_edi_facturae_ac_center_code", "l10n_es_edi_facturae_ac_role_type_ids"], T)
        out = {}
        for a in ac:
            cp = a["commercial_partner_id"]
            x = out.setdefault(cp[0], {"id": cp[0], "nombre": cp[1], "codigos": {}})
            for r in a.get("l10n_es_edi_facturae_ac_role_type_ids") or []:
                x["codigos"][ROLES.get(r, str(r))] = a["l10n_es_edi_facturae_ac_center_code"]
        return out

    @app.get("/api/face")
    def lista(request: Request, todas: int = 0):
        permiso(request)

        def run():
            cl = clientes_face()
            if not cl:
                return {"clientes": [], "facturas": []}
            mv = odoo.search_read("account.move", [("commercial_partner_id", "in", list(cl)), ("move_type", "in", ["out_invoice", "out_refund"]),
                                                   ("state", "=", "posted"), ("amount_total", "!=", 0)],
                                  ["name", "commercial_partner_id", "amount_total", "invoice_date", "invoice_date_due", "payment_state", "company_id",
                                   "l10n_es_edi_facturae_xml_id", "ref", "move_type"], T, order="invoice_date desc", limit=500)
            with con() as c:
                sub = {r["move_id"]: dict(r) for r in c.execute("SELECT * FROM subida")}
            fs = []
            for m in mv:
                s = sub.get(m["id"])
                if not todas and s and m["payment_state"] in ("paid", "in_payment", "reversed"):
                    continue
                fs.append({"id": m["id"], "factura": m["name"], "cliente": m["commercial_partner_id"][1], "cliente_id": m["commercial_partner_id"][0],
                           "total": m["amount_total"], "fecha": m["invoice_date"], "vence": m["invoice_date_due"], "cobro": m["payment_state"],
                           "empresa": m["company_id"][1].split()[0], "empresa_id": m["company_id"][0], "abono": m["move_type"] == "out_refund",
                           "xml": bool(m.get("l10n_es_edi_facturae_xml_id")), "subida": s})
            return {"clientes": sorted(cl.values(), key=lambda x: x["nombre"]), "facturas": fs}
        return guard(run)

    @app.get("/api/face/xml/{mid}")
    def xml(request: Request, mid: int):
        """XML Facturae firmado de la factura (si no está, se genera con el envío oficial de Odoo, sin mandar correo)."""
        permiso(request)

        def run():
            m = odoo.search_read("account.move", [("id", "=", mid)], ["name", "company_id", "l10n_es_edi_facturae_xml_id"], T)
            if not m:
                raise HTTPException(404, "Factura no encontrada")
            m = m[0]; cid = m["company_id"][0]
            if not m.get("l10n_es_edi_facturae_xml_id"):
                ctx = {"active_model": "account.move", "active_ids": [mid], "allowed_company_ids": [cid]}
                w = odoo.call("account.move.send.wizard", "create", [cid], vals_list=[{"move_id": mid}], context=ctx)
                w = w[0] if isinstance(w, list) else w
                odoo.call("account.move.send.wizard", "write", [cid], ids=[w], context=ctx,
                          vals={"sending_methods": [], "sending_method_checkboxes": {"email": {"label": "by Email", "checked": False}}})
                try:
                    odoo.call("account.move.send.wizard", "write", [cid], ids=[w], vals={"extra_edis": ["es_facturae"]}, context=ctx)
                except Exception:
                    pass
                d = odoo.search_read("account.move.send.wizard", [("id", "=", w)], ["sending_methods"], [cid])
                if d and d[0].get("sending_methods"):
                    raise HTTPException(400, "Odoo quería mandar un email al generar el XML: no lo hago. Genéralo desde Odoo.")
                try:
                    odoo.call("account.move.send.wizard", "action_send_and_print", [cid], ids=[w], context=ctx)
                except Exception as e:
                    raise HTTPException(400, f"Odoo no ha podido generar el XML Facturae: {str(e)[:300]}")
                m = odoo.search_read("account.move", [("id", "=", mid)], ["name", "l10n_es_edi_facturae_xml_id"], T)[0]
                if not m.get("l10n_es_edi_facturae_xml_id"):
                    raise HTTPException(400, "Odoo no ha generado el XML Facturae (¿el cliente tiene los 3 códigos DIR3 y la empresa el certificado?)")
            a = odoo.search_read("ir.attachment", [("id", "=", m["l10n_es_edi_facturae_xml_id"][0])], ["datas", "name"], T)[0]
            nombre = a.get("name") or f"{m['name'].replace('/', '_')}_facturae.xsig"
            return Response(base64.b64decode(a["datas"]), media_type="application/xml",
                            headers={"Content-Disposition": f'attachment; filename="{nombre}"'})
        return guard(run)

    @app.post("/api/face/subida")
    async def subida(request: Request):
        """{move_id, registro, deshacer}: contabilidad apunta que la ha subido a FACe (con el nº de registro que da el portal)."""
        u = permiso(request)
        b = await request.json()
        mid = int(b["move_id"])
        with lock, con() as c:
            if b.get("deshacer"):
                c.execute("DELETE FROM subida WHERE move_id=?", (mid,))
            else:
                c.execute("INSERT OR REPLACE INTO subida VALUES (?,?,?,?)", (mid, (b.get("registro") or "").strip()[:60], u, time.time()))
        try:
            if not b.get("deshacer"):
                m = odoo.search_read("account.move", [("id", "=", mid)], ["company_id"], T)[0]
                odoo.call("account.move", "message_post", [m["company_id"][0]], ids=[mid],
                          body=f"Subida a FACe desde el panel por {u}" + (f" · registro {b.get('registro')}" if b.get("registro") else ""),
                          message_type="comment", subtype_xmlid="mail.mt_note")
        except Exception:
            pass
        return {"ok": True}

    @app.get("/api/face/buscar_cliente")
    def buscar(request: Request, q: str = ""):
        permiso(request)
        if len(q.strip()) < 3:
            return []
        return guard(lambda: [{"id": p["id"], "nombre": p["name"], "nif": p.get("vat") or ""} for p in
                              odoo.search_read("res.partner", ["|", ("name", "ilike", q.strip()), ("vat", "ilike", q.strip()), ("parent_id", "=", False)],
                                               ["name", "vat"], T, limit=15)])

    @app.post("/api/face/cliente")
    async def alta_cliente(request: Request):
        """{partner_id, oficina, organo, unidad}: pone los 3 códigos DIR3 al cliente (contactos hijos con su rol) → queda como cliente FACe."""
        permiso(request)
        b = await request.json()
        pid = int(b["partner_id"])
        cods = {1: (b.get("oficina") or "").strip().upper(), 2: (b.get("organo") or "").strip().upper(), 3: (b.get("unidad") or "").strip().upper()}
        if not all(cods.values()):
            raise HTTPException(400, "Faltan códigos: hacen falta los tres (oficina contable, órgano gestor y unidad tramitadora)")

        def run():
            p = odoo.search_read("res.partner", [("id", "=", pid)], ["name", "street", "city", "zip", "state_id", "country_id"], T)
            if not p:
                raise HTTPException(404, "Cliente no encontrado")
            p = p[0]
            ya = odoo.search_read("res.partner", [("parent_id", "=", pid), ("l10n_es_edi_facturae_ac_center_code", "!=", False)],
                                  ["l10n_es_edi_facturae_ac_role_type_ids"], T)
            for r, cod in cods.items():
                hijo = next((h for h in ya if r in (h.get("l10n_es_edi_facturae_ac_role_type_ids") or [])), None)
                vals = {"l10n_es_edi_facturae_ac_center_code": cod, "l10n_es_edi_facturae_ac_role_type_ids": [[6, 0, [r]]]}
                if hijo:
                    odoo.call("res.partner", "write", T, ids=[hijo["id"]], vals=vals)
                else:
                    vals.update({"parent_id": pid, "type": "other", "name": f"{ROLES[r]} {cod}", "street": p.get("street") or False,
                                 "city": p.get("city") or False, "zip": p.get("zip") or False,
                                 "state_id": (p.get("state_id") or [False])[0], "country_id": (p.get("country_id") or [False])[0]})
                    odoo.call("res.partner", "create", T, vals_list=[vals])
            return {"ok": True}
        return guard(run)
