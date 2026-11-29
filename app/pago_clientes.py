"""Control de la forma de pago de los clientes (presupuestos, pedidos y Nuevo pedido).

Un cliente está «completo» para una empresa si tiene plazo de pago y forma de pago (Contado/Crédito) y, si el plazo es
de domiciliación (fin del mes siguiente), además cuenta bancaria y mandato SEPA activo con esa empresa.
Desde el panel se puede completar la ficha o pedirle los datos por email al cliente (con la orden SEPA para firmar).
"""
import re
import time
from datetime import date

from fastapi import HTTPException, Request

T = [1, 2, 3, 4, 5]
_cache = {"t": 0, "plazos": [], "finmes": set()}


def _iban_ok(iban):
    s = re.sub(r"\s+", "", iban or "").upper()
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}", s):
        return ""
    n = "".join(str(int(ch, 36)) for ch in s[4:] + s[:4])
    return s if int(n) % 97 == 1 else ""


def _oculta(iban):
    s = re.sub(r"\s+", "", iban or "")
    return (s[:4] + " **** " + s[-4:]) if len(s) > 8 else s


def setup(app, odoo, current_user, guard, scope, nombre_usuario, plantilla_msg):

    def plazos():
        if time.time() - _cache["t"] > 3600:
            ts = odoo.search_read("account.payment.term", [], ["name", "line_ids"], T)
            ls = odoo.search_read("account.payment.term.line", [], ["payment_id", "delay_type"], T)
            _cache["finmes"] = {l["payment_id"][0] for l in ls if l.get("delay_type") == "days_after_end_of_next_month"}
            _cache["plazos"] = [[t["id"], t["name"]] for t in ts]
            _cache["t"] = time.time()
        return _cache["plazos"], _cache["finmes"]

    def ficha(pid, c):
        """Estado de la ficha de pago del cliente (empresa comercial) para la empresa c."""
        p = odoo.search_read("res.partner", [("id", "=", pid)], ["commercial_partner_id"], [c] + [x for x in T if x != c])
        if not p:
            raise HTTPException(404, "Cliente no encontrado")
        cp = p[0]["commercial_partner_id"][0]
        r = odoo.search_read("res.partner", [("id", "=", cp)], ["name", "email", "property_payment_term_id", "x_studio_forma_de_pago", "bank_ids"],
                             [c] + [x for x in T if x != c])[0]
        lista, finmes = plazos()
        cuentas = odoo.search_read("res.partner.bank", [("partner_id", "=", cp)], ["acc_number"], T) if r.get("bank_ids") else []
        mand = odoo.search_read("sdd.mandate", [("partner_id", "=", cp), ("company_id", "=", c), ("state", "in", ["active", "draft"])],
                                ["state", "is_sent"], [c])
        plazo = r.get("property_payment_term_id") or None
        es_finmes = bool(plazo and plazo[0] in finmes)
        activo = any(m["state"] == "active" for m in mand)
        prob = []
        if not plazo:
            prob.append("Sin plazo de pago")
        if not r.get("x_studio_forma_de_pago"):
            prob.append("Sin forma de pago (Contado / Crédito)")
        if es_finmes and not cuentas:
            prob.append("Paga a fin de mes y no tiene cuenta bancaria")
        if es_finmes and not activo:
            prob.append("Paga a fin de mes y no tiene mandato SEPA firmado" + (" (enviado, esperando la firma)" if any(m.get("is_sent") for m in mand) else ""))
        return {"cliente_id": cp, "cliente": r["name"], "email": r.get("email") or "", "plazo": plazo, "forma": r.get("x_studio_forma_de_pago") or "",
                "fin_mes": es_finmes, "cuentas": [_oculta(x["acc_number"]) for x in cuentas], "mandato": "activo" if activo else ("borrador" if mand else ""),
                "problemas": prob, "ok": not prob, "plazos": lista, "plazos_fin_mes": sorted(finmes), "empresa": c}

    def empresa_de(u, company, oid, pid):
        """Empresa con la que se mira la ficha: la del pedido si viene, si no la elegida (o Distriplus)."""
        cids, cd = scope(u, company)
        if oid:
            so = odoo.search_read("sale.order", cd + [("id", "=", oid)], ["company_id", "partner_id"], cids)
            if not so:
                raise HTTPException(404, "Pedido no encontrado")
            return so[0]["company_id"][0], so[0]["partner_id"][0]
        return (int(company) if str(company).isdigit() else (cids[0] if cids else 1)), pid

    @app.get("/api/clientes/{pid}/pago")
    def api_pago(request: Request, pid: int, company: str = "all", pedido: int = 0):
        u = current_user(request)

        def run():
            c, p = empresa_de(u, company, pedido, pid)
            return ficha(p, c)
        return guard(run)

    @app.post("/api/clientes/{pid}/pago")
    async def api_pago_guardar(request: Request, pid: int, company: str = "all", pedido: int = 0):
        """Completa la ficha: {plazo_id, forma, iban}. El plazo y la forma de pago se guardan para la empresa del pedido."""
        u = current_user(request)
        b = await request.json()

        def run():
            c, p = empresa_de(u, company, pedido, pid)
            f = ficha(p, c)
            cp = f["cliente_id"]
            vals = {}
            pl = int(b.get("plazo_id") or 0)
            if pl:
                if pl not in [x[0] for x in f["plazos"]]:
                    raise HTTPException(400, "Plazo de pago no válido")
                vals["property_payment_term_id"] = pl
            if b.get("forma"):
                if b["forma"] not in ("Contado", "Crédito"):
                    raise HTTPException(400, "Forma de pago no válida")
                vals["x_studio_forma_de_pago"] = b["forma"]
            if vals:
                odoo.call("res.partner", "write", [c], ids=[cp], vals=vals)
            iban = (b.get("iban") or "").strip()
            if iban:
                ok = _iban_ok(iban)
                if not ok:
                    raise HTTPException(400, "El IBAN no es correcto: revisa los números")
                ya = odoo.search_read("res.partner.bank", [("partner_id", "=", cp)], ["acc_number"], T)
                if not any(re.sub(r"\s+", "", x["acc_number"]).upper() == ok for x in ya):
                    odoo.call("res.partner.bank", "create", [c], vals_list=[{"partner_id": cp, "acc_number": ok}])
            try:
                odoo.call("res.partner", "message_post", [c], ids=[cp], body=f"Datos de pago completados desde el panel por {nombre_usuario(u)}.",
                          message_type="comment", subtype_xmlid="mail.mt_note")
            except Exception:
                pass
            return ficha(p, c)
        return guard(run)

    @app.post("/api/clientes/{pid}/sepa_firmado")
    async def api_sepa_firmado(request: Request, pid: int, company: str = "all", pedido: int = 0):
        """Ya tenemos la orden SEPA firmada: deja el mandato activo en Odoo para la empresa del pedido.
        {iban?, fecha?} · usa la cuenta que ya tenga el cliente o la que se escriba."""
        u = current_user(request)
        b = await request.json()

        def run():
            c, p = empresa_de(u, company, pedido, pid)
            f = ficha(p, c)
            cp = f["cliente_id"]
            if f["mandato"] == "activo":
                return ficha(p, c)
            iban = (b.get("iban") or "").strip()
            cuentas = odoo.search_read("res.partner.bank", [("partner_id", "=", cp)], ["acc_number"], T)
            banco = cuentas[0]["id"] if cuentas else 0
            if iban:
                ok = _iban_ok(iban)
                if not ok:
                    raise HTTPException(400, "El IBAN no es correcto: revisa los números")
                igual = [x for x in cuentas if re.sub(r"\s+", "", x["acc_number"]).upper() == ok]
                if igual:
                    banco = igual[0]["id"]
                else:
                    r = odoo.call("res.partner.bank", "create", [c], vals_list=[{"partner_id": cp, "acc_number": ok}])
                    banco = r[0] if isinstance(r, list) else r
            if not banco:
                raise HTTPException(400, "Escribe el IBAN que viene en la orden firmada")
            fecha = (b.get("fecha") or "").strip() or date.today().isoformat()
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", fecha):
                raise HTTPException(400, "Fecha de firma no válida")
            m = odoo.search_read("sdd.mandate", [("partner_id", "=", cp), ("company_id", "=", c), ("state", "=", "draft")], ["id"], [c], limit=1)
            vals = {"partner_bank_id": banco, "start_date": fecha}
            if m:
                mid = m[0]["id"]
                odoo.call("sdd.mandate", "write", [c], ids=[mid], vals=vals)
            else:
                r = odoo.call("sdd.mandate", "create", [c], vals_list=[{"partner_id": cp, "company_id": c, **vals}])
                mid = r[0] if isinstance(r, list) else r
            try:
                odoo.call("sdd.mandate", "action_validate_mandate", [c], ids=[mid])
            except Exception:
                odoo.call("sdd.mandate", "write", [c], ids=[mid], vals={"state": "active"})
            e = lambda t: str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            nota = f"Orden SEPA firmada (fecha {e(fecha)}): mandato activado desde el panel por {e(nombre_usuario(u))}."
            for model, rid in (("res.partner", cp), ("sdd.mandate", mid)):
                try:
                    odoo.call(model, "message_post", [c], ids=[rid], body=nota, message_type="comment", subtype_xmlid="mail.mt_note")
                except Exception:
                    pass
            return ficha(p, c)
        return guard(run)

    @app.post("/api/clientes/{pid}/pedir_datos")
    async def api_pedir_datos(request: Request, pid: int, company: str = "all", pedido: int = 0):
        """Email al cliente pidiendo los datos de pago. Si paga a fin de mes y no tiene mandato activo, adjunta la orden SEPA
        de la empresa del pedido para firmar (se crea el mandato en borrador en Odoo). {para}"""
        u = current_user(request)
        b = await request.json()

        def run():
            c, p = empresa_de(u, company, pedido, pid)
            f = ficha(p, c)
            para = ",".join(x.strip() for x in re.split(r"[;,\s]+", b.get("para") or f["email"] or "") if x.strip())
            if not para or not all(re.fullmatch(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}", x) for x in para.split(",")):
                raise HTTPException(400, "El cliente no tiene un email válido: escríbelo")
            emp = odoo.search_read("res.company", [("id", "=", c)], ["name"], [c])[0]["name"]
            sepa = f["fin_mes"] and f["mandato"] != "activo"
            e = lambda t: str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            pide = []
            if not f["cuentas"] or sepa:
                pide.append("El <b>IBAN</b> de la cuenta donde quieren que les pasemos los recibos.")
            if sepa:
                pide.append("La <b>orden de domiciliación SEPA</b> que adjuntamos, <b>firmada y sellada</b> (nos vale escaneada o una foto clara).")
            if not pide:
                pide.append("Cómo prefieren pagar sus pedidos (al contado, transferencia o recibo domiciliado) y, si es por recibo, el IBAN.")
            html = f"""<div style="font-family:Arial,Helvetica,sans-serif;color:#1f1b2e;max-width:600px;margin:auto;font-size:15px;line-height:1.5">
<div style="background:#3A1F73;color:#fff;padding:14px 20px;border-radius:8px 8px 0 0"><b style="font-size:19px">Folder Castellón</b></div>
<div style="border:1px solid #e4e1da;border-top:0;padding:18px 20px;border-radius:0 0 8px 8px">
<p>Hola,</p><p>Para tener al día vuestra ficha de cliente en <b>{e(emp)}</b> y poder tramitar vuestros pedidos sin retrasos, necesitamos que nos enviéis:</p>
<ul>{''.join(f'<li style="margin-bottom:6px">{x}</li>' for x in pide)}</ul>
<p>Podéis contestar directamente a este correo. ¡Muchas gracias!</p>
<p>Un saludo,<br><b>Folder Castellón</b><br><span style="color:#6b6778;font-size:13px">info@foldercastellon.es · Tel. 964 27 04 31 · WhatsApp 673 10 96 93 · www.foldercastellon.com</span></p>
</div></div>"""
            asunto = f"Datos de pago para vuestros pedidos · {f['cliente']}"
            ev = {"email_to": para, "subject": asunto, "body_html": html, "email_from": "Folder Castellón <info@foldercastellon.es>",
                  "reply_to": "info@foldercastellon.es", "recipient_ids": [(6, 0, [])]}
            if sepa:
                m = odoo.search_read("sdd.mandate", [("partner_id", "=", f["cliente_id"]), ("company_id", "=", c), ("state", "=", "draft")], ["id"], [c], limit=1)
                if m:
                    mid = m[0]["id"]
                else:
                    r = odoo.call("sdd.mandate", "create", [c], vals_list=[{"partner_id": f["cliente_id"], "company_id": c, "start_date": date.today().isoformat()}])
                    mid = r[0] if isinstance(r, list) else r
                odoo.call("mail.template", "send_mail", [c], ids=[plantilla_msg("mandato", c)], res_id=mid, force_send=True, email_values=ev)
                try:
                    odoo.call("sdd.mandate", "write", [c], ids=[mid], vals={"is_sent": True})
                except Exception:
                    pass
            else:
                r = odoo.call("mail.mail", "create", [c], vals_list=[{**ev, "model": "res.partner", "res_id": f["cliente_id"], "auto_delete": False}])
                mm = r[0] if isinstance(r, list) else r
                odoo.call("mail.mail", "send", [c], ids=[mm])
            nota = f"Email pidiendo los datos de pago enviado desde el panel por {e(nombre_usuario(u))} a {e(para)}" + (" (con la orden SEPA para firmar)" if sepa else "")
            for model, rid in (("res.partner", f["cliente_id"]), ("sale.order", pedido)):
                if rid:
                    try:
                        odoo.call(model, "message_post", [c], ids=[rid], body=nota, message_type="comment", subtype_xmlid="mail.mt_note")
                    except Exception:
                        pass
            return {"ok": True, "para": para, "sepa": sepa}
        return guard(run)
