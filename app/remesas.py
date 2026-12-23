"""Remesas SEPA de cobro a clientes (domiciliaciones) desde el panel.

- Se elige la empresa y salen los recibos pendientes que se cobran por banco (plazo «Fin del mes siguiente» o cliente con
  mandato SEPA activo en esa empresa), con fecha de factura y de vencimiento editables.
- Se marcan, se elige la fecha de cobro y la cuenta (por defecto la de CaixaBank de cada empresa) y se genera la remesa en Odoo
  (cobros SEPA + remesa validada) y su fichero XML para subir al banco.
- Si un cliente no tiene SEPA válido se le puede pedir desde aquí (o dar por firmado) con la misma ficha de pago de Clientes.
- La remesa se apunta en Vencimientos (cobros) como un cobro de ese día en esa cuenta; cuando la remesa queda conciliada
  con el banco, el apunte se da por cobrado.
"""
import base64
import datetime as dt
import sqlite3
import threading
import time

from fastapi import HTTPException, Request
from fastapi.responses import Response

T = [1, 2, 3, 4, 5]
FIN_MES = 6                                        # plazo «Fin del mes siguiente» (domiciliación)
CUENTA_DEF = {1: 13, 4: 38, 5: 46}                 # CaixaBank de cada empresa: Distriplus 572001, Logipaper, Ingraf
SDD = 4                                            # account.payment.method «SEPA Direct Debit»


def setup(app, *, odoo, current_user, guard, data_dir, es_admin, modulos_de, nombre_usuario):
    lock = threading.Lock()
    db = data_dir / "remesas.db"
    venc_db = data_dir / "vencimientos.db"

    def con():
        c = sqlite3.connect(db, timeout=20)
        c.row_factory = sqlite3.Row
        c.execute("""CREATE TABLE IF NOT EXISTS remesa (batch_id INTEGER PRIMARY KEY, nombre TEXT, empresa INTEGER, cuenta TEXT, fecha TEXT,
                     importe REAL, n INTEGER, fichero TEXT, venc_id INTEGER, usuario TEXT, cuando REAL, cobrada INTEGER DEFAULT 0)""")
        c.execute("CREATE TABLE IF NOT EXISTS quitado (move_id INTEGER PRIMARY KEY, factura TEXT, usuario TEXT, cuando REAL)")
        return c

    def vcon():
        c = sqlite3.connect(venc_db, timeout=20)
        c.execute("""CREATE TABLE IF NOT EXISTS manuales (id INTEGER PRIMARY KEY AUTOINCREMENT, empresa INTEGER, tipo TEXT, concepto TEXT, tercero TEXT,
                     fecha TEXT, importe REAL, pagado INTEGER DEFAULT 0, nota TEXT, grupo TEXT, usuario TEXT, creado REAL)""")
        for col in ("ref_doc TEXT", "aviso_id INTEGER"):
            try:
                c.execute(f"ALTER TABLE manuales ADD COLUMN {col}")
            except sqlite3.OperationalError:
                pass
        return c

    def permiso(request):
        u = current_user(request)
        if not (es_admin(u) or "facturacion" in modulos_de(u)):
            raise HTTPException(403, "No tienes permiso para las remesas")
        return u

    def cs(e):
        return [e] + [x for x in T if x != e]

    def cuentas(e):
        js = odoo.search_read("account.journal", [("type", "=", "bank"), ("company_id", "=", e)], ["name", "bank_account_id"], cs(e))
        ls = odoo.search_read("account.payment.method.line", [("code", "=", "sdd"), ("journal_id", "in", [j["id"] for j in js])], ["journal_id"], cs(e))
        con_sdd = {l["journal_id"][0]: l["id"] for l in ls}
        return [{"id": j["id"], "nombre": j["name"], "iban": (j.get("bank_account_id") or [0, ""])[1].split(" - ")[0], "linea": con_sdd[j["id"]]}
                for j in js if j["id"] in con_sdd and j.get("bank_account_id")]

    def sincronizar_cobradas():
        """Remesas ya conciliadas con el banco: su apunte en Vencimientos pasa a cobrado."""
        with con() as c:
            pend = [dict(r) for r in c.execute("SELECT * FROM remesa WHERE cobrada=0")]
        if not pend:
            return
        bs = odoo.search_read("account.batch.payment", [("id", "in", [p["batch_id"] for p in pend])], ["state"], T)
        hechas = [b["id"] for b in bs if b["state"] == "reconciled"]
        if not hechas:
            return
        with lock, con() as c:
            for p in pend:
                if p["batch_id"] in hechas:
                    c.execute("UPDATE remesa SET cobrada=1 WHERE batch_id=?", (p["batch_id"],))
                    if p["venc_id"]:
                        with vcon() as v:
                            v.execute("UPDATE manuales SET pagado=1 WHERE id=?", (p["venc_id"],))

    @app.get("/api/remesas")
    def lista(request: Request, empresa: int = 1, todos: int = 0, quitados: int = 0):
        permiso(request)
        with con() as c:
            fuera = {r[0] for r in c.execute("SELECT move_id FROM quitado")}

        def run():
            e = empresa
            ls = odoo.search_read("account.move.line", [("account_type", "=", "asset_receivable"), ("parent_state", "=", "posted"), ("reconciled", "=", False),
                                                        ("amount_residual", ">", 0), ("move_id.move_type", "=", "out_invoice"), ("company_id", "=", e)],
                                  ["move_id", "partner_id", "date_maturity", "amount_residual"], cs(e), limit=3000)
            # las que ya van en una remesa (cobro SEPA en curso) no se pueden volver a remesar
            en_curso = {i for p in odoo.search_read("account.payment", [("company_id", "=", e), ("state", "=", "in_process"), ("payment_type", "=", "inbound"),
                                                                         ("payment_method_line_id.code", "=", "sdd")], ["reconciled_invoice_ids"], cs(e), limit=3000)
                        for i in p["reconciled_invoice_ids"]}
            ls = [l for l in ls if l["move_id"][0] not in en_curso]
            mids = list({l["move_id"][0] for l in ls})
            mv = {m["id"]: m for m in odoo.search_read("account.move", [("id", "in", mids)],
                                                         ["name", "invoice_date", "invoice_payment_term_id", "commercial_partner_id", "amount_total", "invoice_origin", "payment_state"],
                                                         cs(e)) if m.get("payment_state") in ("not_paid", "partial")} if mids else {}
            cps = list({m["commercial_partner_id"][0] for m in mv.values() if m.get("commercial_partner_id")})
            mand = {}
            for m in odoo.search_read("sdd.mandate", [("partner_id", "in", cps), ("company_id", "=", e), ("state", "in", ["active", "draft"])],
                                      ["partner_id", "state", "is_sent", "partner_bank_id"], cs(e)) if cps else []:
                k = m["partner_id"][0]
                if m["state"] == "active" or k not in mand:
                    mand[k] = m
            ps = {p["id"]: p for p in odoo.search_read("res.partner", [("id", "in", cps)], ["email", "bank_ids"], T)} if cps else {}
            out = []
            for l in ls:
                m = mv.get(l["move_id"][0])
                if not m:
                    continue
                cp = (m.get("commercial_partner_id") or [0, ""])[0]
                md = mand.get(cp)
                fin = (m.get("invoice_payment_term_id") or [0])[0] == FIN_MES
                if not todos and not fin and not (md and md["state"] == "active"):
                    continue
                if (m["id"] in fuera) != bool(quitados):
                    continue
                if md and md["state"] == "active":
                    sepa, motivo = "ok", ""
                else:
                    sepa = "no"
                    motivo = ("SEPA enviado, sin firmar" if md and md.get("is_sent") else "SEPA en borrador, sin firmar" if md
                              else "Sin cuenta bancaria ni SEPA" if not (ps.get(cp) or {}).get("bank_ids") else "Sin mandato SEPA")
                out.append({"aml_id": l["id"], "move_id": m["id"], "factura": m["name"], "cliente": (m.get("commercial_partner_id") or l["partner_id"] or [0, "—"])[1],
                            "cliente_id": cp, "email": (ps.get(cp) or {}).get("email") or "", "fecha": m.get("invoice_date"), "vence": l.get("date_maturity"),
                            "importe": round(l["amount_residual"], 2), "total": m.get("amount_total"), "fin_mes": fin, "sepa": sepa, "motivo": motivo,
                            "origen": m.get("invoice_origin") or ""})
            out.sort(key=lambda r: (r["vence"] or "9999", r["cliente"]))
            try:
                sincronizar_cobradas()
            except Exception as ex:
                print("[remesas] sincronizar", ex, flush=True)
            with con() as c:
                hechas = [dict(r) for r in c.execute("SELECT * FROM remesa WHERE empresa=? ORDER BY cuando DESC LIMIT 15", (e,))]
            emps = odoo.search_read("res.company", [("id", "in", [1, 4, 5])], ["name"], T)
            return {"recibos": out, "n_quitados": len(fuera), "cuentas": cuentas(e), "cuenta_def": CUENTA_DEF.get(e), "remesas": hechas,
                    "empresas": [{"id": x["id"], "nombre": x["name"].split()[0]} for x in emps], "hoy": dt.date.today().isoformat()}
        return guard(run)

    @app.post("/api/remesas/quitar")
    async def quitar(request: Request):
        """{ids:[move_id], volver?}: quita recibos de la lista de remesas (o los vuelve a poner). No toca Odoo."""
        u = permiso(request)
        b = await request.json()
        ids = [int(i) for i in b.get("ids") or []]
        with lock, con() as c:
            for i in ids:
                if b.get("volver"):
                    c.execute("DELETE FROM quitado WHERE move_id=?", (i,))
                else:
                    c.execute("INSERT OR REPLACE INTO quitado VALUES (?,?,?,?)", (i, "", u, time.time()))
        return {"ok": True}

    @app.post("/api/remesas/fechas")
    async def fechas(request: Request):
        """{empresa, ids:[move_id], vence?, fecha?}: cambia el vencimiento (y/o la fecha de factura) de los recibos."""
        u = permiso(request)
        b = await request.json()
        e = int(b.get("empresa") or 0)
        ids = [int(i) for i in b.get("ids") or []]
        vence, fecha = (b.get("vence") or "").strip(), (b.get("fecha") or "").strip()
        if not ids or not (vence or fecha):
            raise HTTPException(400, "Falta la fecha")
        for f in (vence, fecha):
            if f:
                try:
                    dt.date.fromisoformat(f)
                except ValueError:
                    raise HTTPException(400, "Fecha no válida")

        def run():
            ok, mal = [], []
            for mid in ids:
                m = odoo.search_read("account.move", [("id", "=", mid), ("company_id", "=", e)], ["name", "invoice_date", "state"], cs(e))
                if not m:
                    mal.append(f"{mid}: no encontrada"); continue
                m = m[0]
                try:
                    if fecha and fecha != m["invoice_date"]:
                        # una factura contabilizada no deja cambiar la fecha: se pasa a borrador, se cambia y se vuelve a contabilizar (conserva el número)
                        odoo.call("account.move", "button_draft", cs(e), ids=[mid])
                        odoo.call("account.move", "write", cs(e), ids=[mid], vals={"invoice_date": fecha})
                        odoo.call("account.move", "action_post", cs(e), ids=[mid])
                    if vence:
                        ls = odoo.search_read("account.move.line", [("move_id", "=", mid), ("account_type", "=", "asset_receivable"), ("reconciled", "=", False)],
                                              ["id"], cs(e))
                        if ls:
                            odoo.call("account.move.line", "write", cs(e), ids=[x["id"] for x in ls], vals={"date_maturity": vence})
                    try:
                        cambio = ", ".join(x for x in ((f"fecha de factura {fecha}" if fecha and fecha != m["invoice_date"] else ""), (f"vencimiento {vence}" if vence else "")) if x)
                        odoo.call("account.move", "message_post", cs(e), ids=[mid], body=f"Remesas (panel): {cambio} · {nombre_usuario(u)}.",
                                  message_type="comment", subtype_xmlid="mail.mt_note")
                    except Exception:
                        pass
                    ok.append(m["name"])
                except Exception as ex:
                    mal.append(f"{m['name']}: {str(ex)[:200]}")
            return {"ok": ok, "errores": mal}
        return guard(run)

    @app.post("/api/remesas/generar")
    async def generar(request: Request):
        """{empresa, ids:[move_id], fecha (cobro), cuenta (journal_id)}: crea los cobros SEPA, la remesa validada y el fichero."""
        u = permiso(request)
        b = await request.json()
        e = int(b.get("empresa") or 0)
        ids = sorted({int(i) for i in b.get("ids") or []})
        fecha = (b.get("fecha") or "").strip()
        try:
            f = dt.date.fromisoformat(fecha)
        except ValueError:
            raise HTTPException(400, "Elige la fecha de cobro")
        if f < dt.date.today():
            raise HTTPException(400, "La fecha de cobro no puede ser anterior a hoy")
        if not ids:
            raise HTTPException(400, "Marca algún recibo")

        def run():
            cu = [x for x in cuentas(e) if x["id"] == int(b.get("cuenta") or CUENTA_DEF.get(e) or 0)]
            if not cu:
                raise HTTPException(400, "Esa cuenta no admite domiciliaciones SEPA")
            cu = cu[0]
            ms = odoo.search_read("account.move", [("id", "in", ids), ("company_id", "=", e), ("state", "=", "posted"), ("move_type", "=", "out_invoice"),
                                                   ("payment_state", "in", ["not_paid", "partial"])], ["name", "commercial_partner_id", "amount_residual"], cs(e))
            if len(ms) != len(ids):
                raise HTTPException(400, "Algún recibo ya no está pendiente: recarga la lista")
            cps = list({m["commercial_partner_id"][0] for m in ms})
            act = {m["partner_id"][0] for m in odoo.search_read("sdd.mandate", [("partner_id", "in", cps), ("company_id", "=", e), ("state", "=", "active")],
                                                                   ["partner_id"], cs(e))}
            sin = [m["name"] for m in ms if m["commercial_partner_id"][0] not in act]
            if sin:
                raise HTTPException(400, "Sin SEPA válido (quítalos o pide el SEPA): " + ", ".join(sin))
            antes = {p["id"] for p in odoo.search_read("account.payment", [("journal_id", "=", cu["id"]), ("payment_method_line_id", "=", cu["linea"]),
                                                                           ("batch_payment_id", "=", False)], ["id"], cs(e))}
            ctx = {"active_model": "account.move", "active_ids": ids, "allowed_company_ids": cs(e)}
            w = odoo.call("account.payment.register", "create", cs(e), context=ctx,
                          vals_list=[{"payment_date": fecha, "journal_id": cu["id"], "payment_method_line_id": cu["linea"], "group_payment": False}])
            w = w[0] if isinstance(w, list) else w
            odoo.call("account.payment.register", "action_create_payments", cs(e), ids=[w], context=ctx)
            pays = [p for p in odoo.search_read("account.payment", [("journal_id", "=", cu["id"]), ("payment_method_line_id", "=", cu["linea"]),
                                                                     ("batch_payment_id", "=", False), ("state", "!=", "cancel")],
                                                ["id", "amount", "partner_id"], cs(e)) if p["id"] not in antes]
            if not pays:
                raise HTTPException(500, "Odoo no ha creado los cobros SEPA")
            try:
                bt = odoo.call("account.batch.payment", "create", cs(e), vals_list=[{
                    "journal_id": cu["id"], "batch_type": "inbound", "payment_method_id": SDD, "date": fecha,
                    "sdd_required_collection_date": fecha, "payment_ids": [[6, 0, [p["id"] for p in pays]]]}])
            except Exception as ex:
                # sin remesa no se pueden quedar los cobros sueltos: se anulan para que la lista quede como estaba
                try:
                    odoo.call("account.payment", "action_cancel", cs(e), ids=[p["id"] for p in pays])
                except Exception as ex2:
                    print("[remesas] no se pudieron anular los cobros", ex2, flush=True)
                raise HTTPException(400, f"Odoo no ha aceptado la remesa (no se ha creado nada): {str(ex)[:300]}")
            bt = bt[0] if isinstance(bt, list) else bt
            aviso = ""
            try:
                r = odoo.call("account.batch.payment", "validate_batch_button", cs(e), ids=[bt])
                if isinstance(r, dict) and r.get("res_model"):
                    aviso = f"Odoo pide revisar la remesa ({r.get('name') or r['res_model']}): ábrela en Odoo."
            except Exception as ex:
                aviso = f"Remesa creada pero no validada: {str(ex)[:250]}"
            d = odoo.search_read("account.batch.payment", [("id", "=", bt)], ["name", "amount", "state", "export_filename"], cs(e))[0]
            total = round(sum(p["amount"] for p in pays), 2)
            emp = odoo.search_read("res.company", [("id", "=", e)], ["name"], T)[0]["name"].split()[0]
            with vcon() as v:
                cur = v.execute("INSERT INTO manuales (empresa, tipo, concepto, tercero, fecha, importe, nota, usuario, creado, ref_doc) VALUES (?,?,?,?,?,?,?,?,?,?)",
                                (e, "cobros", f"Remesa SEPA {d['name']} · {len(pays)} recibos", cu["nombre"] + (f" ({cu['iban']})" if cu["iban"] else ""),
                                 fecha, total, f"Cobro de la remesa en {cu['nombre']}. Generada desde el panel.", u, time.time(), f"batch:{bt}"))
                vid = cur.lastrowid
            with lock, con() as c:
                c.execute("INSERT OR REPLACE INTO remesa (batch_id, nombre, empresa, cuenta, fecha, importe, n, fichero, venc_id, usuario, cuando) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                          (bt, d["name"], e, cu["nombre"], fecha, total, len(pays), d.get("export_filename") or "", vid, u, time.time()))
            print(f"[remesas] {emp} {d['name']} {len(pays)} recibos {total} € cobro {fecha} en {cu['nombre']}", flush=True)
            return {"ok": True, "batch_id": bt, "nombre": d["name"], "importe": total, "n": len(pays), "estado": d["state"],
                    "fichero": d.get("export_filename") or "", "aviso": aviso}
        return guard(run)

    @app.post("/api/remesas/registrar")
    async def registrar(request: Request):
        """{batch_id}: apunta en el panel (lista de remesas y Vencimientos) una remesa que se terminó en Odoo."""
        u = permiso(request)
        bt = int((await request.json()).get("batch_id") or 0)

        def run():
            d = odoo.search_read("account.batch.payment", [("id", "=", bt)], ["name", "amount", "journal_id", "company_id", "sdd_required_collection_date", "date",
                                                                            "export_filename", "payment_ids"], T)
            if not d:
                raise HTTPException(404, "Remesa no encontrada")
            d = d[0]; e = d["company_id"][0]; fecha = d.get("sdd_required_collection_date") or d["date"]
            cu = next((x for x in cuentas(e) if x["id"] == d["journal_id"][0]), {"nombre": d["journal_id"][1], "iban": ""})
            with con() as c:
                if c.execute("SELECT 1 FROM remesa WHERE batch_id=?", (bt,)).fetchone():
                    return {"ok": True, "ya": True}
            with vcon() as v:
                cur = v.execute("INSERT INTO manuales (empresa, tipo, concepto, tercero, fecha, importe, nota, usuario, creado, ref_doc) VALUES (?,?,?,?,?,?,?,?,?,?)",
                                (e, "cobros", f"Remesa SEPA {d['name']} · {len(d['payment_ids'])} recibos", cu["nombre"] + (f" ({cu['iban']})" if cu["iban"] else ""),
                                 fecha, d["amount"], f"Cobro de la remesa en {cu['nombre']}.", u, time.time(), f"batch:{bt}"))
                vid = cur.lastrowid
            with lock, con() as c:
                c.execute("INSERT OR REPLACE INTO remesa (batch_id, nombre, empresa, cuenta, fecha, importe, n, fichero, venc_id, usuario, cuando) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                          (bt, d["name"], e, cu["nombre"], fecha, d["amount"], len(d["payment_ids"]), d.get("export_filename") or "", vid, u, time.time()))
            return {"ok": True}
        return guard(run)

    @app.get("/api/remesas/fichero/{bt}")
    def fichero(request: Request, bt: int):
        permiso(request)

        def run():
            d = odoo.search_read("account.batch.payment", [("id", "=", bt)], ["export_file", "export_filename", "company_id"], T)
            if not d or not d[0].get("export_file"):
                raise HTTPException(404, "La remesa todavía no tiene fichero (¿está validada?)")
            return Response(base64.b64decode(d[0]["export_file"]), media_type="application/xml",
                            headers={"Content-Disposition": f'attachment; filename="{d[0].get("export_filename") or f"remesa_{bt}.xml"}"'})
        return guard(run)
