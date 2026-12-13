"""Facturar albaranes (eligiendo empresa) y cuentas mensuales entre Distriplus y Logipaper.

Reglas de Juan:
- Todo el material entra y sale del Almacén Central (DISTRIPLUS). Los albaranes de cliente se facturan por la empresa que toque
  (por defecto, la de la última factura a ese cliente). Se usa el asistente de Nextdoo ("Facturación Albaranes"), que enlaza la
  factura al pedido aunque sea de otra empresa.
- Cada mes: Distriplus factura a Logipaper el material que Logipaper vendió del almacén central, y Logipaper factura a Distriplus
  el material que Logipaper compró a proveedores y entró en el almacén central. Precio: última compra + 5 %. Una línea genérica
  "Venta general mes … según PDF adjunto" y el PDF con todas las transacciones. Lo que Logipaper y Distriplus se venden entre ellas
  como cliente (Tienda 3, etc.) va aparte y no entra aquí.
"""
import base64
import calendar
import datetime as dt
import json
import re
import sqlite3
import threading
import time
from pathlib import Path

from fastapi import Request, HTTPException
from fastapi.responses import Response

DISTRI, LOGI = 1, 4
TODAS = [1, 2, 3, 4, 5]
MARGEN = 0.05
MESES = ["", "enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]


def pdf_texto(titulo, lineas):
    """PDF mínimo (Courier, A4 apaisado) sin librerías: lo justo para un listado."""
    def esc(t):
        return t.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    por_pag = 48
    paginas = [lineas[i:i + por_pag] for i in range(0, max(len(lineas), 1), por_pag)] or [[]]
    objs = []

    def add(o):
        objs.append(o)
        return len(objs)
    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>")
    fontb = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier-Bold /Encoding /WinAnsiEncoding >>")
    pages_id = len(objs) + 1 + 2 * len(paginas)  # se reserva después
    kids = []
    for n, pag in enumerate(paginas, 1):
        s = ["BT", "/F2 11 Tf", "36 560 Td", f"({esc(titulo)}) Tj", "/F1 7.6 Tf", "0 -16 Td", "9.4 TL"]
        for l in pag:
            s.append(f"({esc(l)}) '")
        s += ["ET", "BT", "/F1 7 Tf", "760 20 Td", f"(Pag. {n}/{len(paginas)}) Tj", "ET"]
        data = "\n".join(s).encode("cp1252", "replace")
        cont = add(b"<< /Length %d >>\nstream\n" % len(data) + data + b"\nendstream")
        kids.append(add(b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 842 595] /Resources << /Font << /F1 %d 0 R /F2 %d 0 R >> >> /Contents %d 0 R >>"
                        % (pages_id, font, fontb, cont)))
    assert add(b"<< /Type /Pages /Kids [%s] /Count %d >>" % (" ".join(f"{k} 0 R" for k in kids).encode(), len(kids))) == pages_id
    cat = add(b"<< /Type /Catalog /Pages %d 0 R >>" % pages_id)
    out, ofs = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        ofs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    x = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % o for o in ofs)
    out += b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objs) + 1, cat, x)
    return bytes(out)


def setup(app, *, data_dir: Path, odoo, current_user, scope, guard):
    db_path = data_dir / "compras.db"
    lock = threading.Lock()

    def con():
        c = sqlite3.connect(db_path, timeout=20)
        c.row_factory = sqlite3.Row
        c.execute("CREATE TABLE IF NOT EXISTS liquidaciones (mes TEXT, sentido TEXT, importe REAL, venta_id INTEGER, compra_id INTEGER, usuario TEXT, cuando REAL, PRIMARY KEY (mes, sentido))")
        c.execute("CREATE TABLE IF NOT EXISTS facturas_albaranes (factura_id INTEGER PRIMARY KEY, pickings TEXT, cuando REAL)")
        c.execute("CREATE TABLE IF NOT EXISTS lineas_extra (sale_line_id INTEGER PRIMARY KEY, picking_id INTEGER, cuando REAL)")
        return c

    def liberar_cancelados():
        """Cada 15 min: si se cancela (o borra) una factura hecha desde el panel, sus albaranes vuelven a «pendiente de facturar»
        (Odoo los deja marcados como facturados aunque la factura ya no exista)."""
        time.sleep(90)
        while True:
            try:
                with con() as c:
                    rs = [dict(r) for r in c.execute("SELECT * FROM facturas_albaranes WHERE cuando > ?", (time.time() - 120 * 86400,)).fetchall()]
                if rs:
                    st = {f["id"]: f["state"] for f in odoo.search_read("account.move", [("id", "in", [r["factura_id"] for r in rs])], ["state"], company_ids=TODAS)}
                    for r in rs:
                        if st.get(r["factura_id"]) in ("cancel", None):
                            ids = json.loads(r["pickings"] or "[]")
                            if ids:
                                odoo.call("stock.picking", "write", TODAS, ids=ids, vals={"albaran_invoiced": False})
                            with lock, con() as c:
                                c.execute("DELETE FROM facturas_albaranes WHERE factura_id=?", (r["factura_id"],))
            except Exception as e:
                print("[facturar] liberar:", e, flush=True)
            time.sleep(900)

    threading.Thread(target=liberar_cancelados, daemon=True).start()

    def ctx(request, company="all"):
        u = current_user(request)
        cids, _ = scope(u, company)
        return u, cids

    def todas(request):
        u, cids = ctx(request)
        if DISTRI not in cids or LOGI not in cids:
            raise HTTPException(403, "Hace falta ver Distriplus y Logipaper")
        return u, cids

    def eur(x):
        return f"{x:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

    # ---------------- Facturar albaranes ----------------
    @app.get("/api/facturar/albaranes")
    def albaranes(request: Request):
        u, cids = ctx(request)

        def run():
            F = ["name", "partner_id", "date_done", "origin", "sale_id", "company_id", "location_id", "move_ids", "invoice_state"]
            base = [("picking_type_code", "=", "outgoing"), ("state", "=", "done"), ("sale_id", "!=", False)]
            desde = (dt.date.today() - dt.timedelta(days=400)).isoformat()
            try:
                pk = odoo.search_read("stock.picking", base + [("albaran_invoiced", "=", False), ("date_done", ">=", desde)], F, company_ids=cids, order="date_done desc", limit=4000)
            except Exception:
                pk = odoo.search_read("stock.picking", base + [("date_done", ">=", desde)], F, company_ids=cids, order="date_done desc", limit=6000)
            pk = [p for p in pk if p.get("invoice_state") == "pending"][::-1]
            mids = [m for p in pk for m in p["move_ids"]]
            mv = odoo.search_read("stock.move", [("id", "in", mids), ("state", "=", "done")], ["picking_id", "quantity", "sale_line_id"], company_ids=cids) if mids else []
            slids = [m["sale_line_id"][0] for m in mv if m.get("sale_line_id")]
            sl = {l["id"]: l for l in odoo.search_read("sale.order.line", [("id", "in", slids)], ["price_unit", "discount", "qty_delivered"], company_ids=cids)} if slids else {}
            imp = {}
            for m in mv:
                l = sl.get((m.get("sale_line_id") or [0])[0])
                if l and (l.get("qty_delivered") or 0) > 0:   # una línea quitada (devuelta) no suma
                    imp[m["picking_id"][0]] = imp.get(m["picking_id"][0], 0) + m["quantity"] * l["price_unit"] * (1 - (l.get("discount") or 0) / 100)
            with con() as c:   # servicios añadidos desde el panel a un albarán: suman en su importe
                ext = {r["sale_line_id"]: r["picking_id"] for r in c.execute("SELECT sale_line_id, picking_id FROM lineas_extra")}
            if ext:
                for s in odoo.search_read("sale.order.line", [("id", "in", list(ext))], ["product_uom_qty", "price_unit", "discount"], company_ids=TODAS):
                    imp[ext[s["id"]]] = imp.get(ext[s["id"]], 0) + s["product_uom_qty"] * s["price_unit"] * (1 - (s.get("discount") or 0) / 100)
            partners = odoo.search_read("res.partner", [("id", "in", list({p["partner_id"][0] for p in pk if p.get("partner_id")}))], ["commercial_partner_id", "name", "street", "city", "parent_id"], company_ids=cids) if pk else []
            comm = {p["id"]: p["commercial_partner_id"][0] for p in partners}
            pinfo = {p["id"]: p for p in partners}
            sids = list({p["sale_id"][0] for p in pk if p.get("sale_id")})
            ords = {o["id"]: o.get("client_order_ref") or "" for o in odoo.search_read("sale.order", [("id", "in", sids)], ["client_order_ref"], company_ids=cids)} if sids else {}

            def entrega(pid_):
                x = pinfo.get(pid_) or {}
                nom = (x.get("name") or "").strip()
                lugar = ", ".join(t for t in [(x.get("street") or "").strip(), (x.get("city") or "").strip()] if t)
                return " — ".join(t for t in [nom, lugar] if t)
            ultimas = {}
            if comm:
                for f in odoo.search_read("account.move", [("move_type", "=", "out_invoice"), ("state", "=", "posted"), ("commercial_partner_id", "in", list(set(comm.values())))],
                                          ["commercial_partner_id", "company_id", "invoice_date", "name"], company_ids=TODAS, order="invoice_date desc, id desc", limit=3000):
                    ultimas.setdefault(f["commercial_partner_id"][0], f)
            emp = {c["id"]: c["name"] for c in odoo.search_read("res.company", [("id", "in", cids)], ["name"], company_ids=cids)}
            grupos = {}
            for p in pk:
                cp = comm.get((p.get("partner_id") or [0])[0], (p.get("partner_id") or [0])[0])
                g = grupos.setdefault(cp, {"partner_id": cp, "cliente": (p.get("partner_id") or [0, "—"])[1].split(",")[0], "albaranes": [], "total": 0})
                g["albaranes"].append({"id": p["id"], "ref": p["name"], "pedido": (p.get("sale_id") or [0, ""])[1], "fecha": (p.get("date_done") or "")[:10],
                                       "empresa_albaran": p["company_id"][0], "almacen": p["location_id"][1], "importe": round(imp.get(p["id"], 0), 2),
                                       "entrega": entrega((p.get("partner_id") or [0])[0]), "ord": ords.get((p.get("sale_id") or [0])[0], "")})
                g["total"] += imp.get(p["id"], 0)
            for cp, g in grupos.items():
                u_f = ultimas.get(cp)
                ea = g["albaranes"][0]["empresa_albaran"]
                # albaranes del almacén central: Distriplus o Logipaper según la última factura; los de otra empresa (Ingraf) se facturan por ella
                g["empresa"] = u_f["company_id"][0] if (u_f and ea == DISTRI and u_f["company_id"][0] in (DISTRI, LOGI)) else ea
                g["ultima"] = f"{u_f['name']} ({u_f['company_id'][1].split()[0]}, {u_f['invoice_date']})" if u_f else ""
                g["total"] = round(g["total"], 2)
            return {"empresas": [{"id": k, "nombre": v} for k, v in emp.items()], "grupos": sorted(grupos.values(), key=lambda g: g["cliente"].lower())}
        return guard(run)

    BANCO_EMPRESA = {4: 1}   # Logipaper: ES80 2100 1981 3102 0082 1749 (Caixabank)

    def corregir_banco(ids=None, empresa=None):
        """Pone en las facturas de cliente la cuenta bancaria de SU empresa (si llevan la de otra empresa)."""
        dom = [("move_type", "in", ["out_invoice", "out_refund"]), ("partner_bank_id", "!=", False)]
        dom += [("id", "in", ids)] if ids else []
        dom += [("company_id", "=", empresa)] if empresa else []
        movs = odoo.search_read("account.move", dom, ["company_id", "partner_bank_id", "name"], company_ids=TODAS, limit=5000)
        if not movs:
            return []
        cos = {c["id"]: c for c in odoo.search_read("res.company", [], ["partner_id"], company_ids=TODAS)}
        bks = {b["id"]: b for b in odoo.search_read("res.partner.bank", [], ["partner_id"], company_ids=TODAS, limit=500)}
        hechos = []
        for m in movs:
            c = m["company_id"][0]
            b = bks.get(m["partner_bank_id"][0])
            if not b or b["partner_id"][0] == cos[c]["partner_id"][0]:
                continue
            bueno = BANCO_EMPRESA.get(c) or next((x for x in sorted(bks) if bks[x]["partner_id"][0] == cos[c]["partner_id"][0]), None)
            if bueno:
                odoo.call("account.move", "write", [c], ids=[m["id"]], vals={"partner_bank_id": bueno})
                hechos.append(m["name"] or f"borrador {m['id']}")
        return hechos

    @app.post("/api/admin/corregir_banco")
    async def api_corregir_banco(request: Request):
        u, cids = ctx(request)
        from .main import _solo_admin  # noqa
        _solo_admin(request)
        b = await request.json()
        return guard(lambda: {"corregidas": corregir_banco(b.get("ids"), b.get("empresa"))})

    @app.post("/api/facturar/albaranes")
    async def facturar(request: Request):
        u, cids = ctx(request)
        b = await request.json()
        directo = b.get("modo") == "directo"
        fecha = b.get("fecha") or ""
        if fecha:
            try:
                dt.date.fromisoformat(fecha)
            except ValueError:
                raise HTTPException(400, "Fecha no válida")
        por_emp = {}
        for g in b.get("grupos") or []:
            if int(g["empresa"]) not in cids:
                raise HTTPException(403, "Empresa no permitida")
            por_emp.setdefault(int(g["empresa"]), []).extend(int(i) for i in g["picking_ids"])
        if not por_emp:
            raise HTTPException(400, "No hay albaranes marcados")

        def run():
            hechos = []
            for emp, ids in por_emp.items():
                jr = odoo.search_read("account.journal", [("type", "=", "sale"), ("company_id", "=", emp)], ["name"], company_ids=[emp], order="sequence, id", limit=1)
                ctx_w = {"active_model": "stock.picking", "active_ids": ids, "allowed_company_ids": [emp] + [c for c in TODAS if c != emp]}
                wid = odoo.call("stock.picking.invoice.wizard", "create", TODAS, vals_list=[{"picking_ids": [[6, 0, ids]], "company_id": emp, "journal_id": jr[0]["id"]}], context=ctx_w)
                wid = wid[0] if isinstance(wid, list) else wid
                # siempre en borrador primero, para poder poner la fecha elegida; luego se contabiliza si se pidió "directo"
                res = odoo.call("stock.picking.invoice.wizard", "action_create_draft", TODAS, ids=[wid], context=ctx_w) or {}
                inv = [res["res_id"]] if res.get("res_id") else next((d[2] for d in res.get("domain") or [] if isinstance(d, (list, tuple)) and d[0] == "id"), [])
                errores = []
                # servicios añadidos desde el panel a estos albaranes (no llevan albarán): se meten en la factura
                if inv:
                    with con() as c:
                        ext = [r["sale_line_id"] for r in c.execute(f"SELECT sale_line_id FROM lineas_extra WHERE picking_id IN ({','.join('?' * len(ids))})", ids)]
                    if ext:
                        try:
                            sls = odoo.search_read("sale.order.line", [("id", "in", ext), ("qty_to_invoice", ">", 0)],
                                                   ["product_id", "name", "qty_to_invoice", "price_unit", "discount", "tax_ids", "order_id"], company_ids=TODAS)
                            for s in sls:
                                odoo.call("account.move", "write", TODAS, ids=[inv[0]], vals={"invoice_line_ids": [[0, 0, {
                                    "product_id": s["product_id"][0], "name": s["name"], "quantity": s["qty_to_invoice"], "price_unit": s["price_unit"],
                                    "discount": s.get("discount") or 0, "tax_ids": [[6, 0, s.get("tax_ids") or []]], "sale_line_ids": [[6, 0, [s["id"]]]]}]]})
                            with lock, con() as c:
                                c.execute(f"DELETE FROM lineas_extra WHERE sale_line_id IN ({','.join('?' * len(ext))})", ext)
                        except Exception as e:
                            errores.append("servicios añadidos: " + str(e)[:150])
                if inv:   # la cuenta para transferencias tiene que ser la de la empresa que factura, no la del pedido (Distriplus)
                    try:
                        corregir_banco(inv)
                    except Exception as e:
                        errores.append("cuenta bancaria: " + str(e)[:150])
                if inv and fecha:
                    odoo.call("account.move", "write", TODAS, ids=inv, vals={"invoice_date": fecha, "date": fecha})
                if inv and directo:
                    for i in inv:
                        try:
                            odoo.call("account.move", "action_post", TODAS, ids=[i])
                        except Exception as e:
                            errores.append(str(e)[:200])
                if inv:   # para poder liberar los albaranes si la factura se cancela
                    with lock, con() as c:
                        for i in inv:
                            c.execute("INSERT OR REPLACE INTO facturas_albaranes VALUES (?,?,?)", (i, json.dumps(ids), time.time()))
                fs = odoo.search_read("account.move", [("id", "in", inv)], ["name", "amount_total", "partner_id", "state", "invoice_date"], company_ids=TODAS) if inv else []
                hechos.append({"empresa": emp, "albaranes": len(ids), "errores": errores,
                               "facturas": [{"id": f["id"], "nombre": f["name"] if f["state"] == "posted" else "borrador", "cliente": f["partner_id"][1],
                                             "total": f["amount_total"], "estado": f["state"], "fecha": f.get("invoice_date")} for f in fs]})
            return {"hechos": hechos}
        return guard(run)

    @app.get("/api/facturar/sin_enviar")
    def sin_enviar(request: Request, dias: int = 60):
        """Facturas de cliente contabilizadas que todavía no se han enviado por email."""
        u, cids = ctx(request)

        def run():
            desde = (dt.date.today() - dt.timedelta(days=dias)).isoformat()
            fs = odoo.search_read("account.move", [("move_type", "in", ["out_invoice", "out_refund"]), ("state", "=", "posted"), ("is_move_sent", "=", False),
                                                   ("invoice_date", ">=", desde), ("journal_id.name", "not ilike", "TPV"), ("pos_order_ids", "=", False)],
                                  ["name", "partner_id", "invoice_date", "amount_total", "company_id", "move_type"], company_ids=cids, order="invoice_date desc, id desc", limit=300)
            # fuera las facturas a nuestras propias empresas (Fermasa, Logipaper, Distriplus…): no se envían por email
            propias = {c["partner_id"][0] for c in odoo.search_read("res.company", [], ["partner_id"], company_ids=TODAS)}
            ps = odoo.search_read("res.partner", [("id", "in", list({f["partner_id"][0] for f in fs}))], ["email", "commercial_partner_id"], company_ids=TODAS) if fs else []
            grupo = {p["id"] for p in ps if p["id"] in propias or p["commercial_partner_id"][0] in propias}
            fs = [f for f in fs if f["partner_id"][0] not in grupo]
            em = {p["id"]: p.get("email") or "" for p in ps}
            return [{"id": f["id"], "nombre": f["name"], "cliente": f["partner_id"][1], "email": em.get(f["partner_id"][0], ""), "fecha": f["invoice_date"],
                     "total": f["amount_total"], "empresa": f["company_id"][1].split()[0], "abono": f["move_type"] == "out_refund"} for f in fs]
        return guard(run)

    @app.get("/api/facturar/albaran/{pid}")
    def ver_albaran(pid: int, request: Request):
        """Lo que lleva un albarán de entrega: artículos, cantidades y precio de su pedido."""
        u, cids = ctx(request)

        def run():
            pk = odoo.search_read("stock.picking", [("id", "=", pid)], ["name", "partner_id", "date_done", "origin", "sale_id", "location_id", "note"], company_ids=TODAS)
            if not pk:
                raise HTTPException(404, "No encuentro el albarán")
            mv = odoo.search_read("stock.move", [("picking_id", "=", pid), ("state", "=", "done")], ["product_id", "quantity", "product_uom", "sale_line_id"], company_ids=TODAS)
            slids = [m["sale_line_id"][0] for m in mv if m.get("sale_line_id")]
            sl = {l["id"]: l for l in odoo.search_read("sale.order.line", [("id", "in", slids)], ["price_unit", "discount", "name", "product_id", "qty_delivered"], company_ids=TODAS)} if slids else {}
            mv = [m for m in mv if not m.get("sale_line_id") or (sl.get(m["sale_line_id"][0]) or {}).get("qty_delivered", 1) > 0]   # sin las líneas quitadas (devueltas)
            # explicación de cada artículo: el texto propio de la línea (p. ej. de quién es el sello) y las notas que tiene debajo en el pedido
            notas = {}
            if pk[0].get("sale_id"):
                todas = odoo.search_read("sale.order.line", [("order_id", "=", pk[0]["sale_id"][0])], ["id", "display_type", "name"], company_ids=TODAS, order="sequence,id")
                ult = None
                for x in todas:
                    if not x.get("display_type"):
                        ult = x["id"]
                    elif x["display_type"] == "line_note" and ult:
                        notas.setdefault(ult, []).append((x.get("name") or "").strip())
            lineas = []
            for m in mv:
                slid = (m.get("sale_line_id") or [0])[0]
                l = sl.get(slid) or {}
                pr = l.get("price_unit") or 0
                dto = l.get("discount") or 0
                art = (m.get("product_id") or [0, "—"])[1]
                desc = (l.get("name") or "").strip()
                for quitar in (art, re.sub(r"^\[[^\]]+\]\s*", "", art)):
                    if desc.startswith(quitar):
                        desc = desc[len(quitar):].strip()
                        break
                detalle = "\n".join(t for t in [desc] + notas.get(slid, []) if t)
                lineas.append({"articulo": art, "detalle": detalle, "cantidad": m["quantity"], "ud": (m.get("product_uom") or [0, ""])[1],
                               "precio": pr, "dto": dto, "importe": round(m["quantity"] * pr * (1 - dto / 100), 2),
                               "sale_line_id": slid or None})
            with con() as c:
                ext = [r["sale_line_id"] for r in c.execute("SELECT sale_line_id FROM lineas_extra WHERE picking_id=?", (pid,))]
            if ext:
                for s in odoo.search_read("sale.order.line", [("id", "in", ext)], ["product_id", "product_uom_qty", "price_unit", "discount", "product_uom"], company_ids=TODAS):
                    q, pr, dto = s["product_uom_qty"], s["price_unit"], s.get("discount") or 0
                    lineas.append({"articulo": (s.get("product_id") or [0, "—"])[1], "detalle": "➕ añadido desde el panel (servicio: va en la factura)", "cantidad": q,
                                   "ud": (s.get("product_uom") or [0, ""])[1], "precio": pr, "dto": dto, "importe": round(q * pr * (1 - dto / 100), 2), "sale_line_id": s["id"]})
            p = pk[0]
            ord_ = ""
            ent = ""
            if p.get("partner_id"):
                x = odoo.search_read("res.partner", [("id", "=", p["partner_id"][0])], ["display_name", "street", "zip", "city"], company_ids=TODAS)
                if x:
                    x = x[0]
                    ent = " — ".join(t for t in [x.get("display_name") or "", ", ".join(t for t in [(x.get("street") or "").strip(), " ".join(t for t in [x.get("zip") or "", x.get("city") or ""] if t)] if t)] if t)
            if p.get("sale_id"):
                ord_ = odoo.search_read("sale.order", [("id", "=", p["sale_id"][0])], ["client_order_ref"], company_ids=TODAS)[0].get("client_order_ref") or ""
            return {"id": pid, "nombre": p["name"], "cliente": (p.get("partner_id") or [0, ""])[1], "fecha": (p.get("date_done") or "")[:10],
                    "pedido": (p.get("sale_id") or [0, ""])[1], "sale_id": (p.get("sale_id") or [0])[0] or None, "ord": ord_,
                    "almacen": (p.get("location_id") or [0, ""])[1], "entrega": ent, "lineas": lineas,
                    "total": round(sum(l["importe"] for l in lineas), 2)}
        return guard(run)

    @app.post("/api/facturar/albaran/{pid}/anadir")
    async def anadir_albaran(pid: int, request: Request):
        """{product_id, qty, precio?, texto?}: artículo olvidado. Se añade al pedido del albarán; si es material sale en un albarán
        nuevo que se da por entregado (y queda marcado para facturarse junto); si es un servicio se mete en la factura al facturar."""
        u, cids = ctx(request)
        b = await request.json()
        prod, qty = int(b.get("product_id") or 0), float(b.get("qty") or 0)
        if not prod or qty <= 0:
            raise HTTPException(400, "Falta el artículo o la cantidad")

        def run():
            pk = odoo.search_read("stock.picking", [("id", "=", pid)], ["sale_id", "company_id", "location_id", "name"], company_ids=TODAS)
            if not pk or not pk[0].get("sale_id"):
                raise HTTPException(400, "Este albarán no viene de un pedido de venta")
            so_id, co = pk[0]["sale_id"][0], [pk[0]["company_id"][0]]
            so = odoo.search_read("sale.order", [("id", "=", so_id)], ["state", "name"], company_ids=TODAS)[0]
            if so["state"] != "sale":
                raise HTTPException(400, f"El pedido {so['name']} no está confirmado")
            pr = odoo.search_read("product.product", [("id", "=", prod)], ["type", "name"], company_ids=TODAS)[0]
            vals = {"order_id": so_id, "product_id": prod, "product_uom_qty": qty}
            if b.get("precio") not in (None, ""):
                vals["price_unit"] = float(b["precio"])
            lid = odoo.call("sale.order.line", "create", co, vals_list=[vals])
            lid = lid[0] if isinstance(lid, list) else lid
            if (b.get("texto") or "").strip():
                n = odoo.search_read("sale.order.line", [("id", "=", lid)], ["name"], company_ids=co)[0]["name"]
                odoo.call("sale.order.line", "write", co, ids=[lid], vals={"name": f"{n}\n{b['texto'].strip()}"})
            nota = f"Añadido desde Facturación del panel por {u}: {qty:g} × {pr['name']} (olvidado en {pk[0]['name']})"
            res = {"ok": True, "sale_line_id": lid}
            mv = odoo.search_read("stock.move", [("sale_line_id", "=", lid), ("state", "not in", ["done", "cancel"])], ["id", "picking_id", "product_uom_qty"], company_ids=co)
            if mv:
                for m in mv:
                    odoo.call("stock.move", "write", co, ids=[m["id"]], vals={"quantity": m["product_uom_qty"], "picked": True})
                pks = list({m["picking_id"][0] for m in mv if m.get("picking_id")})
                # si el albarán nuevo lleva más cosas pendientes de ese pedido, solo se entrega lo añadido (lo demás queda pendiente)
                odoo.call("stock.picking", "button_validate", co, ids=pks, context={"skip_sms": True, "skip_backorder": True})
                nuevos = odoo.search_read("stock.picking", [("id", "in", pks)], ["name", "state"], company_ids=co)
                res["albaran"] = ", ".join(p["name"] for p in nuevos)
                res["picking_ids"] = [p["id"] for p in nuevos if p["state"] == "done"]
                nota += f" → entregado en {res['albaran']}"
            else:
                with lock, con() as c:
                    c.execute("INSERT OR REPLACE INTO lineas_extra VALUES (?,?,?)", (lid, pid, time.time()))
                res["servicio"] = True
                nota += " (servicio: entra en la factura con este albarán)"
            try:
                odoo.call("sale.order", "message_post", co, ids=[so_id], body=nota, message_type="comment", subtype_xmlid="mail.mt_note")
            except Exception:
                pass
            return res
        return guard(run)

    @app.post("/api/facturar/albaran/{pid}/cambiar")
    async def cambiar_albaran(pid: int, request: Request):
        """Antes de facturar: {ord?} pone la ORD en el pedido; {sale_line_id, dto} cambia el descuento de una línea (si no está facturada)."""
        u, cids = ctx(request)
        b = await request.json()

        def run():
            pk = odoo.search_read("stock.picking", [("id", "=", pid)], ["sale_id", "company_id"], company_ids=TODAS)
            if not pk or not pk[0].get("sale_id"):
                raise HTTPException(404, "Este albarán no viene de un pedido")
            so_id, c = pk[0]["sale_id"][0], pk[0]["company_id"][0]
            if "ord" in b:
                odoo.call("sale.order", "write", [c], ids=[so_id], vals={"client_order_ref": str(b.get("ord") or "").strip()[:120] or False})
            if b.get("sale_line_id"):
                try:
                    dto = float(str(b.get("dto") or 0).replace(",", "."))
                except ValueError:
                    raise HTTPException(400, "Descuento no válido")
                if not 0 <= dto <= 100:
                    raise HTTPException(400, "El descuento va de 0 a 100 %")
                l = odoo.search_read("sale.order.line", [("id", "=", int(b["sale_line_id"])), ("order_id", "=", so_id)], ["qty_invoiced"], company_ids=TODAS)
                if not l:
                    raise HTTPException(404, "Esa línea no es de este pedido")
                if (l[0].get("qty_invoiced") or 0) > 0:
                    raise HTTPException(400, "Esa línea ya está (en parte) facturada: el descuento se cambia en la factura")
                vals = {"discount": dto}
                if b.get("precio") not in (None, ""):
                    try:
                        vals["price_unit"] = float(str(b["precio"]).replace(",", "."))
                    except ValueError:
                        raise HTTPException(400, "Precio no válido")
                odoo.call("sale.order.line", "write", [c], ids=[int(b["sale_line_id"])], vals=vals)
            return {"ok": True}
        return guard(run)

    @app.get("/api/facturar/factura/{mid}")
    def ver_factura(mid: int, request: Request):
        """Detalle de una factura de cliente y el email de su cliente (para poder añadirlo si falta)."""
        u, cids = ctx(request)

        def run():
            f = odoo.search_read("account.move", [("id", "=", mid)], ["name", "partner_id", "invoice_date", "amount_untaxed", "amount_tax", "amount_total", "invoice_origin", "move_type"],
                                 company_ids=TODAS)
            if not f:
                raise HTTPException(404, "No encuentro la factura")
            f = f[0]
            ls = odoo.search_read("account.move.line", [("move_id", "=", mid), ("display_type", "=", "product")], ["name", "quantity", "price_unit", "discount", "price_subtotal"],
                                  company_ids=TODAS)
            p = odoo.search_read("res.partner", [("id", "=", f["partner_id"][0])], ["name", "email", "phone", "commercial_partner_id"], company_ids=TODAS)
            p = p[0] if p else {}
            return {"id": mid, "nombre": f["name"], "fecha": f["invoice_date"], "origen": f.get("invoice_origin") or "", "base": f["amount_untaxed"], "iva": f["amount_tax"],
                    "total": f["amount_total"], "partner_id": f["partner_id"][0], "cliente": p.get("name") or f["partner_id"][1], "email": p.get("email") or "",
                    "telefono": p.get("phone") or "",
                    "lineas": [{"articulo": l["name"], "cantidad": l["quantity"], "precio": l["price_unit"], "dto": l.get("discount") or 0, "importe": l["price_subtotal"]} for l in ls]}
        return guard(run)

    @app.post("/api/facturar/email")
    async def poner_email(request: Request):
        """Guarda el email de facturación en la ficha del cliente de Odoo."""
        u, cids = ctx(request)
        b = await request.json()
        email = (b.get("email") or "").strip()
        pid = int(b.get("partner_id") or 0)
        if not pid or not re.fullmatch(r"[^@\s;,]+@[^@\s;,]+\.[A-Za-z]{2,}", email):
            raise HTTPException(400, "Ese email no parece válido")

        def run():
            odoo.call("res.partner", "write", TODAS, ids=[pid], vals={"email": email})
            return {"ok": True, "email": email}
        return guard(run)

    @app.post("/api/facturar/enviar")
    async def enviar(request: Request):
        """Envía por email cada factura a su cliente con la plantilla de factura de Odoo (con el PDF) y la marca como enviada."""
        u, cids = ctx(request)
        b = await request.json()
        ids = [int(i) for i in b.get("ids") or []]
        if not ids:
            raise HTTPException(400, "No hay facturas marcadas")

        def pdf_de_factura(fid, cid):
            import httpx
            from .odoo import pdf_oficial, pdf_de
            pdf_oficial(odoo, fid, cid)   # si no, sale «Factura proforma»
            url = odoo.call("account.move", "get_portal_url", [cid] + [x for x in TODAS if x != cid], ids=[fid], report_type="pdf", download=True)
            url = url[0] if isinstance(url, list) else url
            r = httpx.get(odoo.url + url, timeout=90, follow_redirects=True)
            pdf = pdf_de(r.content) if r.status_code == 200 else None
            if not pdf:
                raise RuntimeError("no se pudo sacar el PDF")
            return pdf

        def run():
            import html as _h
            fs = odoo.search_read("account.move", [("id", "in", ids), ("state", "=", "posted")],
                                  ["name", "partner_id", "company_id", "amount_total", "invoice_date", "move_type"], company_ids=TODAS)
            ok, mal = [], []
            for f in fs:
                p = odoo.search_read("res.partner", [("id", "=", f["partner_id"][0])], ["email", "name"], company_ids=TODAS)
                if not p or not p[0].get("email"):
                    mal.append(f"{f['name']}: el cliente no tiene email"); continue
                c = f["company_id"][0]
                cs = [c] + [x for x in TODAS if x != c]
                try:
                    pdf = pdf_de_factura(f["id"], c)
                    att = odoo.call("ir.attachment", "create", [c], vals_list=[{"name": re.sub(r"[^\w\-]", "_", f["name"]) + ".pdf",
                                    "datas": base64.b64encode(pdf).decode(), "mimetype": "application/pdf", "res_model": "account.move", "res_id": f["id"]}])
                    att = att[0] if isinstance(att, list) else att
                    tipo = "abono" if f["move_type"] == "out_refund" else "factura"
                    total = f"{f['amount_total']:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
                    fecha = "/".join(reversed((f.get("invoice_date") or "").split("-")))
                    empresa = f["company_id"][1]
                    body = (f'<div style="font-family:Arial,sans-serif;font-size:14px;color:#333">'
                            f'<p>Estimado/a cliente:</p><p>Le adjuntamos su {tipo} <b>{_h.escape(f["name"])}</b> del {fecha} por importe de <b>{total} €</b>.</p>'
                            f'<p>Para cualquier consulta puede responder a este correo.</p><p>Un saludo,<br><b>Folder Castellón</b><br>'
                            f'<span style="color:#777;font-size:12px">{_h.escape(empresa)}</span></p></div>')
                    m = odoo.call("mail.mail", "create", cs, vals_list=[{
                        "subject": f"{'Abono' if tipo == 'abono' else 'Factura'} {f['name']} · Folder Castellón",
                        "email_from": "Folder Castellón <info@foldercastellon.es>", "reply_to": "info@foldercastellon.es",
                        "email_to": p[0]["email"], "body_html": body, "auto_delete": False, "attachment_ids": [[6, 0, [att]]],
                        "model": "account.move", "res_id": f["id"]}])
                    m = m[0] if isinstance(m, list) else m
                    odoo.call("mail.mail", "send", cs, ids=[m])
                    odoo.call("account.move", "write", cs, ids=[f["id"]], vals={"is_move_sent": True})
                    try:
                        odoo.call("account.move", "message_post", cs, ids=[f["id"]], body=f"Factura enviada por email a {p[0]['email']} desde el panel.",
                                  message_type="comment", subtype_xmlid="mail.mt_note")
                    except Exception:
                        pass
                    ok.append(f["name"])
                except Exception as e:
                    print("[facturar] enviar", f["name"], e, flush=True)
                    mal.append(f"{f['name']}: {str(e)[:150]}")
            return {"enviadas": ok, "errores": mal}
        return guard(run)

    @app.post("/api/facturar/dar_enviada")
    async def dar_enviada(request: Request):
        """Marca facturas como enviadas (ya se mandaron por otro lado) sin mandar nada: salen de la lista."""
        u, cids = ctx(request)
        b = await request.json()
        ids = [int(i) for i in b.get("ids") or []]
        if not ids:
            raise HTTPException(400, "No hay facturas marcadas")

        def run():
            fs = odoo.search_read("account.move", [("id", "in", ids)], ["name", "company_id"], company_ids=TODAS)
            for f in fs:
                c = f["company_id"][0]
                cs = [c] + [x for x in TODAS if x != c]
                odoo.call("account.move", "write", cs, ids=[f["id"]], vals={"is_move_sent": True})
                try:
                    odoo.call("account.move", "message_post", cs, ids=[f["id"]], body="Marcada como enviada desde el panel (sin mandar email).",
                              message_type="comment", subtype_xmlid="mail.mt_note")
                except Exception:
                    pass
            return {"ok": True, "n": len(fs)}
        return guard(run)

    # ---------------- Cuentas entre empresas ----------------
    def rango(mes):
        y, m = map(int, mes.split("-"))
        return dt.date(y, m, 1), dt.date(y, m, calendar.monthrange(y, m)[1])

    def ultima_compra(pids, hasta):
        """Precio neto de la última compra de cada artículo hasta esa fecha (cualquier empresa); si no hay, coste de Distriplus."""
        out = {}
        # sin las compras entre nuestras propias empresas (no son precio de proveedor)
        propios = [c["partner_id"][0] for c in odoo.search_read("res.company", [], ["partner_id"], company_ids=TODAS)]
        for i in range(0, len(pids), 200):
            trozo = pids[i:i + 200]
            for l in odoo.search_read("purchase.order.line", [("product_id", "in", trozo), ("order_id.state", "in", ["purchase", "done"]),
                                                              ("order_id.partner_id", "not in", propios),
                                                              ("order_id.date_order", "<=", hasta.isoformat() + " 23:59:59"), ("price_unit", ">", 0)],
                                      ["product_id", "price_unit", "discount", "order_id"], company_ids=TODAS, order="id desc"):
                out.setdefault(l["product_id"][0], (round(l["price_unit"] * (1 - (l.get("discount") or 0) / 100), 4), l["order_id"][1]))
            falta = [p for p in trozo if p not in out]
            if falta:
                for p in odoo.search_read("product.product", [("id", "in", falta)], ["standard_price"], company_ids=[DISTRI]):
                    out[p["id"]] = (p["standard_price"], "coste Odoo")
        return out

    def calcular(mes):
        ini, fin = rango(mes)
        # A) Lo que vendió Logipaper con albaranes del almacén central (pedidos de Distriplus)
        fac = odoo.search_read("account.move", [("company_id", "=", LOGI), ("move_type", "in", ["out_invoice", "out_refund"]), ("state", "=", "posted"),
                                                ("invoice_date", ">=", ini.isoformat()), ("invoice_date", "<=", fin.isoformat())],
                               ["name", "invoice_date", "partner_id", "move_type"], company_ids=TODAS)
        fmap = {f["id"]: f for f in fac}
        lin = odoo.search_read("account.move.line", [("move_id", "in", list(fmap)), ("display_type", "=", "product"), ("sale_line_ids", "!=", False)],
                               ["move_id", "product_id", "quantity", "sale_line_ids", "price_subtotal"], company_ids=TODAS) if fmap else []
        sids = list({s for l in lin for s in l["sale_line_ids"]})
        sl = {s["id"]: s for s in odoo.search_read("sale.order.line", [("id", "in", sids)], ["company_id", "order_id"], company_ids=TODAS)} if sids else {}
        lin = [l for l in lin if any(sl.get(s, {}).get("company_id", [0])[0] == DISTRI for s in l["sale_line_ids"]) and l.get("product_id")]
        precios = ultima_compra(list({l["product_id"][0] for l in lin}), fin)
        ventas = []
        for l in lin:
            f = fmap[l["move_id"][0]]
            signo = -1 if f["move_type"] == "out_refund" else 1
            coste, origen = precios.get(l["product_id"][0], (0, ""))
            q = signo * l["quantity"]
            ventas.append({"fecha": f["invoice_date"], "factura": f["name"], "cliente": f["partner_id"][1], "producto": l["product_id"][1], "cantidad": q,
                           "coste": coste, "origen_coste": origen, "importe": round(q * coste * (1 + MARGEN), 2),
                           "pedido": sl.get(l["sale_line_ids"][0], {}).get("order_id", [0, ""])[1]})
        # B) Lo que compró Logipaper a proveedores y entró en el almacén central (facturas cruzadas con pedidos de Distriplus)
        with con() as c:
            marcas = {r["move_id"]: json.loads(r["nota"] or "{}") for r in c.execute("SELECT move_id, nota FROM factura_marcas WHERE tipo='pedido'").fetchall()}
        compras = []
        if marcas:
            for f in odoo.search_read("account.move", [("id", "in", list(marcas)), ("company_id", "=", LOGI), ("state", "=", "posted"),
                                                       ("invoice_date", ">=", ini.isoformat()), ("invoice_date", "<=", fin.isoformat())],
                                      ["name", "ref", "invoice_date", "partner_id", "amount_untaxed_signed", "move_type"], company_ids=TODAS):
                if marcas[f["id"]].get("empresa_pedido", DISTRI) != DISTRI:
                    continue
                base = -f["amount_untaxed_signed"]  # en facturas de proveedor el signo va en negativo
                compras.append({"fecha": f["invoice_date"], "factura": f"{f['name']} ({f.get('ref') or ''})", "proveedor": f["partner_id"][1],
                                "pedido": marcas[f["id"]].get("pedido", ""), "base": round(base, 2), "importe": round(base * (1 + MARGEN), 2)})
        ta, tb = round(sum(v["importe"] for v in ventas), 2), round(sum(x["importe"] for x in compras), 2)
        with con() as c:
            hechas = {r["sentido"]: dict(r) for r in c.execute("SELECT * FROM liquidaciones WHERE mes=?", (mes,)).fetchall()}
        return {"mes": mes, "texto_mes": f"{MESES[ini.month]} {ini.year}", "ventas": ventas, "compras": compras,
                "distri_a_logi": ta, "logi_a_distri": tb, "hechas": hechas, "margen": MARGEN}

    def pdf_de(d, sentido):
        if sentido == "distri_a_logi":
            t = f"DISTRIPLUS -> LOGIPAPER · Material del almacen central vendido por Logipaper · {d['texto_mes']} (ultima compra + {int(MARGEN*100)}%)"
            ls = [f"{'Fecha':10} {'Factura':18} {'Cliente':28} {'Articulo':52} {'Cant':>7} {'Ult.compra':>10} {'Importe':>11}", "-" * 142]
            for v in sorted(d["ventas"], key=lambda v: (v["fecha"], v["factura"])):
                ls.append(f"{v['fecha']:10} {v['factura'][:18]:18} {v['cliente'][:28]:28} {v['producto'][:52]:52} {v['cantidad']:>7g} {eur(v['coste']):>10} {eur(v['importe']):>11}")
            ls += ["-" * 142, f"{'TOTAL (base imponible, sin IVA)':>120} {eur(d['distri_a_logi']):>21}"]
        else:
            t = f"LOGIPAPER -> DISTRIPLUS · Compras de Logipaper entradas en el almacen central · {d['texto_mes']} (coste + {int(MARGEN*100)}%)"
            ls = [f"{'Fecha':10} {'Factura proveedor':34} {'Proveedor':36} {'Pedido':10} {'Base':>12} {'Importe':>12}", "-" * 120]
            for x in sorted(d["compras"], key=lambda x: x["fecha"]):
                ls.append(f"{x['fecha']:10} {x['factura'][:34]:34} {x['proveedor'][:36]:36} {x['pedido'][:10]:10} {eur(x['base']):>12} {eur(x['importe']):>12}")
            ls += ["-" * 120, f"{'TOTAL (base imponible, sin IVA)':>96} {eur(d['logi_a_distri']):>23}"]
        return pdf_texto(t, ls)

    @app.get("/api/entre_empresas")
    def liquidacion(request: Request, mes: str = ""):
        todas(request)
        mes = mes or (dt.date.today().replace(day=1) - dt.timedelta(days=1)).strftime("%Y-%m")
        return guard(lambda: calcular(mes))

    @app.get("/api/entre_empresas/pdf")
    def liquidacion_pdf(request: Request, mes: str, sentido: str):
        todas(request)
        d = guard(lambda: calcular(mes))
        return Response(pdf_de(d, sentido), media_type="application/pdf",
                        headers={"Content-Disposition": f'inline; filename="liquidacion_{sentido}_{mes}.pdf"'})

    @app.post("/api/entre_empresas/crear")
    async def crear(request: Request):
        """Crea en borrador la factura de venta de una empresa a la otra y la de compra en la otra, con el PDF del detalle."""
        u, _ = todas(request)
        b = await request.json()
        mes, sentido = b.get("mes"), b.get("sentido")
        if sentido not in ("distri_a_logi", "logi_a_distri"):
            raise HTTPException(400, "Sentido no válido")

        def run():
            d = calcular(mes)
            if sentido in d["hechas"]:
                raise HTTPException(400, "Esa liquidación ya está creada")
            importe = d[sentido]
            if importe <= 0:
                raise HTTPException(400, "No hay importe que facturar en ese sentido")
            vende, compra = (DISTRI, LOGI) if sentido == "distri_a_logi" else (LOGI, DISTRI)
            cs = {c["id"]: c for c in odoo.search_read("res.company", [("id", "in", [DISTRI, LOGI])], ["partner_id", "name"], company_ids=TODAS)}
            texto = f"Venta general mes de {d['texto_mes']} según PDF adjunto"
            pdf = base64.b64encode(pdf_de(d, sentido)).decode()

            def impuesto(cid, uso):
                ts = odoo.search_read("account.tax", [("type_tax_use", "=", uso), ("amount", "=", 21), ("company_id", "=", cid), ("amount_type", "=", "percent")],
                                      ["name"], company_ids=[cid], order="sequence, id")
                import re
                pref = [t for t in ts if re.search(r"\bG\b|bienes", t["name"], re.I)] or ts
                return [pref[0]["id"]] if pref else []

            def factura(cid, tipo, partner, uso):
                jr = odoo.search_read("account.journal", [("type", "=", "sale" if tipo == "out_invoice" else "purchase"), ("company_id", "=", cid)], ["id"], company_ids=[cid], order="sequence, id", limit=1)
                vals = {"move_type": tipo, "journal_id": jr[0]["id"], "partner_id": partner, "invoice_date": rango(mes)[1].isoformat(),
                        "invoice_line_ids": [[0, 0, {"name": texto, "quantity": 1, "price_unit": importe, "tax_ids": [[6, 0, impuesto(cid, uso)]]}]]}
                if tipo == "in_invoice":
                    vals["ref"] = f"Liquidación {mes}"
                mid = odoo.call("account.move", "create", [cid], vals_list=[vals], context={"default_move_type": tipo})
                mid = mid[0] if isinstance(mid, list) else mid
                odoo.call("ir.attachment", "create", [cid], vals_list=[{"name": f"Liquidacion_{mes}_{sentido}.pdf", "res_model": "account.move", "res_id": mid,
                                                                      "mimetype": "application/pdf", "datas": pdf}])
                return mid
            v = factura(vende, "out_invoice", cs[compra]["partner_id"][0], "sale")
            c_ = factura(compra, "in_invoice", cs[vende]["partner_id"][0], "purchase")
            import time
            with lock, con() as c:
                c.execute("INSERT INTO liquidaciones VALUES (?,?,?,?,?,?,?)", (mes, sentido, importe, v, c_, u, time.time()))
            return {"ok": True, "venta_id": v, "compra_id": c_, "importe": importe}
        return guard(run)
