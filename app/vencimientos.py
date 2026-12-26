"""Vencimientos: lo que hay que pagar (y cobrar) por empresa y fecha.
- De Odoo: apuntes pendientes de facturas contabilizadas (proveedores / clientes) con su fecha de vencimiento.
- A mano: vencimientos que no salen de una factura (préstamos, leasing, alquileres, seguros, impuestos…),
  con repetición mensual si hace falta, y se marcan como pagados.
"""
import datetime as dt
import json
import re
import sqlite3
import threading
import time
from pathlib import Path

from fastapi import Request, HTTPException

TODAS = [1, 2, 3, 4, 5]


DESDE = "2026-12-20"


def setup(app, *, data_dir: Path, odoo, current_user, scope, guard):
    db = data_dir / "vencimientos.db"
    lock = threading.Lock()

    def con():
        c = sqlite3.connect(db, timeout=20)
        c.row_factory = sqlite3.Row
        c.execute("""CREATE TABLE IF NOT EXISTS manuales (id INTEGER PRIMARY KEY AUTOINCREMENT, empresa INTEGER, tipo TEXT, concepto TEXT, tercero TEXT,
                     fecha TEXT, importe REAL, pagado INTEGER DEFAULT 0, nota TEXT, grupo TEXT, usuario TEXT, creado REAL)""")
        c.execute("CREATE TABLE IF NOT EXISTS marcas (aml_id INTEGER PRIMARY KEY, nota TEXT, fecha_prevista TEXT, usuario TEXT)")
        c.execute("CREATE TABLE IF NOT EXISTS no_reclamar (partner_id INTEGER PRIMARY KEY, usuario TEXT, cuando REAL)")
        c.execute("CREATE TABLE IF NOT EXISTS ocultas (aml_id INTEGER PRIMARY KEY, usuario TEXT, cuando REAL)")   # cobros que no se van a cobrar: no salen en el panel
        c.execute("CREATE TABLE IF NOT EXISTS reclamos (id INTEGER PRIMARY KEY AUTOINCREMENT, move_id INTEGER, email TEXT, usuario TEXT, cuando REAL)")
        # avisos de proveedor que llegan por correo (facturas, recibos emitidos, listados de vencimientos)
        c.execute("""CREATE TABLE IF NOT EXISTS avisos (id INTEGER PRIMARY KEY AUTOINCREMENT, correo_id TEXT UNIQUE, recibido REAL, proveedor TEXT, empresa INTEGER,
                     tipo TEXT, vencimiento TEXT, importe REAL, forma TEXT, docs TEXT, asunto TEXT)""")
        for col in ("ref_doc TEXT", "aviso_id INTEGER"):
            try:
                c.execute(f"ALTER TABLE manuales ADD COLUMN {col}")
            except sqlite3.OperationalError:
                pass
        return c

    # ---------- avisos de proveedor por correo: apuntar en vencimientos y comprobar que la factura está en Odoo ----------
    T = [1, 2, 3, 4, 5]

    def _norm(s):
        return re.sub(r"[^A-Z0-9]", "", (s or "").upper())

    def _empresa(nombre, texto):
        cos = odoo.search_read("res.company", [], ["name"], company_ids=T)
        n = (nombre or "").upper()
        for co in cos:
            if co["name"].split()[0].upper() in n:
                return co["id"]
        for co in cos:   # si no lo dice, por el nombre que aparezca en el texto
            if co["name"].split()[0].upper() in (texto or "").upper()[:4000]:
                return co["id"]
        return 1

    def _buscar_factura(numero, empresa):
        """Factura de proveedor en Odoo por su número (referencia de la factura del proveedor)."""
        n = _norm(numero)
        if len(n) < 3:
            return None
        cands = odoo.search_read("account.move", [("move_type", "in", ["in_invoice", "in_refund"]), ("state", "!=", "cancel"), ("ref", "ilike", numero.strip()[-8:])],
                                 ["name", "ref", "state", "company_id", "partner_id", "amount_total"], company_ids=T, limit=30)
        cands = [m for m in cands if n in _norm(m.get("ref")) or _norm(m.get("ref")) in n and len(_norm(m.get("ref"))) >= 5]
        cands.sort(key=lambda m: m["company_id"][0] != empresa)
        return cands[0] if cands else None

    def _apuntar_en_odoo(move_id, fecha, nota):
        """Pone la fecha del recibo y una nota en las líneas a pagar de esa factura (no toca Odoo, solo la hoja)."""
        ls = odoo.search_read("account.move.line", [("move_id", "=", move_id), ("account_type", "=", "liability_payable"), ("reconciled", "=", False)], ["id"], company_ids=T)
        with lock, con() as c:
            for l in ls:
                c.execute("INSERT OR REPLACE INTO marcas VALUES (?,?,?,?)", (l["id"], nota, fecha, "correo"))
        return len(ls)

    def procesar_aviso(correo_id, d, asunto="", texto=""):
        """d: datos sacados del correo (proveedor, empresa_destino, documentos, vencimiento, importe_total, forma_pago).
        Devuelve un resumen para el correo: qué se ha apuntado y qué falta en Odoo."""
        docs = [x for x in (d.get("documentos") or []) if (x.get("numero") or "").strip()]
        if not docs:
            return ""
        with con() as c:
            if c.execute("SELECT 1 FROM avisos WHERE correo_id=?", (correo_id,)).fetchone():
                return ""
        prov = (d.get("proveedor") or "").strip()[:80] or "Proveedor"
        emp = _empresa(d.get("empresa_destino"), texto)
        venc = d.get("vencimiento") if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d.get("vencimiento") or "") else ""
        tipo = "recibo" if d.get("tipo") == "recibo" or len(docs) > 1 and venc else "factura"
        total = d.get("importe_total")
        try:
            total = round(float(str(total).replace(",", ".")), 2) if total not in (None, "") else None
        except ValueError:
            total = None
        nota = f"{'Recibo' if tipo == 'recibo' else 'Factura'} {prov}" + (f" {total:.2f} €".replace(".", ",") if total else "") + (f" · vto. {venc[8:10]}/{venc[5:7]}/{venc[:4]}" if venc else "")
        faltan, hay = [], []
        with lock, con() as c:
            cur = c.execute("INSERT INTO avisos (correo_id, recibido, proveedor, empresa, tipo, vencimiento, importe, forma, docs, asunto) VALUES (?,?,?,?,?,?,?,?,?,?)",
                            (correo_id, time.time(), prov, emp, tipo, venc, total, (d.get("forma_pago") or "")[:60], "[]", asunto[:200]))
            aid = cur.lastrowid
        for x in docs:
            num = x["numero"].strip()[:40]
            try:
                imp = round(float(str(x.get("importe") or 0).replace(",", ".")), 2)
            except ValueError:
                imp = 0
            m = _buscar_factura(num, emp)
            x.update({"numero": num, "importe": imp, "move_id": m["id"] if m else None, "odoo": m["name"] if m else "", "estado_odoo": m["state"] if m else "",
                      "empresa_odoo": m["company_id"][1] if m else ""})
            if m:
                hay.append(num)
                if venc and m["state"] == "posted":
                    _apuntar_en_odoo(m["id"], venc, nota)
            else:
                faltan.append(num)
                with lock, con() as c:
                    if False and venc and imp and not c.execute("SELECT 1 FROM manuales WHERE ref_doc=? AND tercero=?", (_norm(num), prov)).fetchone():
                        c.execute("INSERT INTO manuales (empresa, tipo, concepto, tercero, fecha, importe, nota, usuario, creado, ref_doc, aviso_id) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                                  (emp, "pagos", f"Factura {num} · ⚠️ falta en Odoo", prov, venc, imp, nota + " · apuntado desde el correo", "correo", time.time(), _norm(num), aid))
        with lock, con() as c:
            c.execute("UPDATE avisos SET docs=? WHERE id=?", (json.dumps(docs, ensure_ascii=False), aid))
        r = f"Apuntado en Vencimientos ({nota})."
        if faltan:
            r += f" ⚠️ No están en Odoo: {', '.join(faltan)}: buscarlas o pedirlas al proveedor."
        elif hay:
            r += " Todas las facturas están en Odoo."
        return r

    def revisar_avisos():
        """Las que faltaban: si ya se han metido en Odoo, quita la línea provisional y apunta la fecha en la de Odoo."""
        with con() as c:
            avs = [dict(r) for r in c.execute("SELECT * FROM avisos WHERE recibido > ?", (time.time() - 120 * 86400,)).fetchall()]
        for a in avs:
            docs = json.loads(a["docs"] or "[]")
            cambio = False
            for x in docs:
                if x.get("move_id") or x.get("descartado"):
                    continue
                m = _buscar_factura(x["numero"], a["empresa"])
                if m:
                    x.update({"move_id": m["id"], "odoo": m["name"], "estado_odoo": m["state"], "empresa_odoo": m["company_id"][1]})
                    cambio = True
                    with lock, con() as c:
                        c.execute("DELETE FROM manuales WHERE ref_doc=? AND aviso_id=? AND pagado=0", (_norm(x["numero"]), a["id"]))
                    if a["vencimiento"] and m["state"] == "posted":
                        _apuntar_en_odoo(m["id"], a["vencimiento"], f"{'Recibo' if a['tipo'] == 'recibo' else 'Factura'} {a['proveedor']} · vto. {a['vencimiento'][8:10]}/{a['vencimiento'][5:7]}")
            if cambio:
                with lock, con() as c:
                    c.execute("UPDATE avisos SET docs=? WHERE id=?", (json.dumps(docs, ensure_ascii=False), a["id"]))

    app.state.venc_aviso = procesar_aviso
    _rev = {"t": 0}

    @app.get("/api/vencimientos/avisos")
    def api_avisos(request: Request):
        """Facturas de proveedor que han llegado por correo y no están en Odoo (para buscarlas o pedirlas)."""
        u, cids = ctx(request)

        def run():
            if time.time() - _rev["t"] > 600:
                _rev["t"] = time.time()
                try:
                    revisar_avisos()
                except Exception:
                    pass
            out = []
            with con() as c:
                for a in c.execute("SELECT * FROM avisos WHERE recibido > ? ORDER BY recibido DESC", (time.time() - 120 * 86400,)).fetchall():
                    if a["empresa"] not in cids:
                        continue
                    for x in json.loads(a["docs"] or "[]"):
                        if not x.get("move_id") and not x.get("descartado"):
                            out.append({"aviso": a["id"], "correo_id": a["correo_id"], "proveedor": a["proveedor"], "empresa": a["empresa"], "numero": x["numero"],
                                        "fecha": x.get("fecha") or "", "importe": x.get("importe") or 0, "vencimiento": a["vencimiento"], "asunto": a["asunto"],
                                        "recibido": time.strftime("%Y-%m-%d", time.localtime(a["recibido"]))})
            return {"faltan": out}
        return guard(run)

    @app.post("/api/vencimientos/avisos/{aid}/descartar")
    async def api_descartar(aid: int, request: Request):
        """Quita el aviso de una factura (ya no hace falta buscarla); borra su línea provisional si no está pagada."""
        u, cids = ctx(request)
        b = await request.json()
        with lock, con() as c:
            a = c.execute("SELECT * FROM avisos WHERE id=?", (aid,)).fetchone()
            if not a or a["empresa"] not in cids:
                raise HTTPException(404)
            docs = json.loads(a["docs"] or "[]")
            for x in docs:
                if x["numero"] == b.get("numero"):
                    x["descartado"] = u
            c.execute("UPDATE avisos SET docs=? WHERE id=?", (json.dumps(docs, ensure_ascii=False), aid))
            if b.get("borrar_linea"):
                c.execute("DELETE FROM manuales WHERE ref_doc=? AND aviso_id=? AND pagado=0", (_norm(b.get("numero")), aid))
        return {"ok": True}

    def _corto(n):
        # DISTRIPLUS S.L. -> DISTRIPLUS; FERMASA 2025 / FERMASA INMUEBLES se distinguen
        p = [w for w in n.replace(",", " ").split() if w.upper().rstrip(".") not in ("S.L", "SL", "S.L.U", "SLU", "SA", "S.A", "CASTELLON", "CASTELLÓN")]
        return " ".join(p[:2]) if p and p[0].upper() == "FERMASA" else (p[0] if p else n)

    def ctx(request, company="all"):
        u = current_user(request)
        cids, _ = scope(u, company)
        return u, cids

    def _forma_y_origen(out, cids):
        """Para «Vencidas»: forma de pago de la ficha del cliente (si la factura no la lleva) y de dónde salió el pedido (tienda, web…)."""
        try:
            pids = list({e["partner_id"] for e in out if e.get("partner_id")})
            fichas = {p["id"]: p for p in odoo.search_read("res.partner", [("id", "in", pids)], ["property_payment_term_id", "commercial_partner_id"], company_ids=cids)} if pids else {}
            coms = list({p["commercial_partner_id"][0] for p in fichas.values() if p.get("commercial_partner_id")} - set(fichas))
            if coms:
                fichas.update({p["id"]: p for p in odoo.search_read("res.partner", [("id", "in", coms)], ["property_payment_term_id", "commercial_partner_id"], company_ids=cids)})
            def term(pid):
                p = fichas.get(pid) or {}
                t = p.get("property_payment_term_id")
                if not t and p.get("commercial_partner_id"):
                    t = (fichas.get(p["commercial_partner_id"][0]) or {}).get("property_payment_term_id")
                return t[1] if t else ""
            mids = list({e["move_id"] for e in out if e.get("move_id")})
            ls = odoo.search_read("account.move.line", [("move_id", "in", mids), ("sale_line_ids", "!=", False)], ["move_id", "sale_line_ids"], company_ids=cids) if mids else []
            sol = list({x for l in ls for x in l["sale_line_ids"]})
            so_de = {r["id"]: r["order_id"][0] for r in odoo.search_read("sale.order.line", [("id", "in", sol)], ["order_id"], company_ids=cids)} if sol else {}
            sos = {r["id"]: r for r in odoo.search_read("sale.order", [("id", "in", list(set(so_de.values())))], ["name", "user_id", "create_uid", "website_id"], company_ids=cids)} if so_de else {}
            ped = {}
            for l in ls:
                for x in l["sale_line_ids"]:
                    o = sos.get(so_de.get(x))
                    if o:
                        ped.setdefault(l["move_id"][0], {})[o["id"]] = o
            for e in out:
                e["forma_ficha"] = term(e.get("partner_id"))
                ps = list((ped.get(e.get("move_id")) or {}).values())
                if ps:
                    quien = " ".join(((o.get("create_uid") or [0, ""])[1] or "") for o in ps).upper()
                    m = re.search(r"\bT\s?([123])\b|TIENDA\s?([123])", quien)
                    e["origen_ped"] = ("web" if any(o.get("website_id") for o in ps) else
                                       f"Tienda {m.group(1) or m.group(2)}" if m else "Almacén" if re.search(r"FOLDER A\b|ALMAC", quien) else "")
                    e["pedidos"] = ", ".join(o["name"] for o in ps)
        except Exception as ex:
            print("[vencimientos] forma/origen:", ex, flush=True)

    @app.get("/api/vencimientos")
    def lista(request: Request, company: str = "all", tipo: str = "pagos", hasta: str = "", incluir_pagados: int = 0, vencidas: int = 0, ocultas: int = 0):
        """vencidas=1 (cobros): facturas de clientes que vencieron antes de empezar el panel (DESDE) y siguen sin cobrar.
        ocultas=1: incluye las escondidas (las que se da por hecho que no se van a cobrar)."""
        u, cids = ctx(request, company)
        hasta = hasta or (dt.date.today() + dt.timedelta(days=120)).isoformat()

        def run():
            cuenta = "liability_payable" if tipo == "pagos" else "asset_receivable"
            ls = odoo.search_read("account.move.line", [("account_type", "=", cuenta), ("parent_state", "=", "posted"), ("reconciled", "=", False),
                                                        ("amount_residual", "!=", 0), ("company_id", "in", cids)],
                                  ["move_id", "partner_id", "date_maturity", "date", "amount_residual", "company_id", "ref", "name"], company_ids=cids, limit=5000)
            mids = list({l["move_id"][0] for l in ls})
            mv = {m["id"]: m for m in odoo.search_read("account.move", [("id", "in", mids)], ["name", "ref", "move_type", "invoice_date", "payment_state",
                                                                                          "preferred_payment_method_line_id" if False else "invoice_payment_term_id"],
                                                         company_ids=cids)} if mids else {}
            with con() as c:
                marcas = {r["aml_id"]: dict(r) for r in c.execute("SELECT * FROM marcas").fetchall()}
                escondidas = {r["aml_id"]: r["usuario"] for r in c.execute("SELECT aml_id, usuario FROM ocultas")}
            out = []
            for l in ls:
                m = mv.get(l["move_id"][0], {})
                if tipo == "cobros" and m.get("payment_state") == "in_payment":
                    continue   # ya va en una remesa (o cobro en curso): la remesa sale como un solo cobro apuntado
                imp = -l["amount_residual"] if tipo == "pagos" else l["amount_residual"]
                f = l.get("date_maturity") or l.get("date")
                mk = marcas.get(l["id"], {})
                out.append({"id": f"o{l['id']}", "aml_id": l["id"], "origen": "odoo", "empresa": l["company_id"][0], "empresa_n": "",
                            "fecha": mk.get("fecha_prevista") or f, "vence": f, "tercero": (l.get("partner_id") or [0, "—"])[1],
                            "partner_id": (l.get("partner_id") or [None])[0], "prevista": mk.get("fecha_prevista") or "",
                            "concepto": (m.get("name") or l["move_id"][1]) + (f" · {m['ref']}" if m.get("ref") else ""), "importe": round(imp, 2),
                            "move_id": l["move_id"][0], "tipo_doc": m.get("move_type"), "forma": (m.get("invoice_payment_term_id") or [0, ""])[1],
                            "nota": mk.get("nota") or "", "pagado": False, "oculta": l["id"] in escondidas})
            if not ocultas:
                out = [e for e in out if not e.get("oculta")]
            if vencidas:
                out = [e for e in out if (e["vence"] or "9999") < DESDE]
                _forma_y_origen(out, cids)
            if False:   # (quitado) borradores: en Vencimientos solo lo validado en contabilidad (pendientes de contabilizar), con su vencimiento
                try:
                    for m in odoo.search_read("account.move", [("move_type", "in", ["in_invoice", "in_refund"]), ("state", "=", "draft"), ("invoice_date_due", "!=", False),
                                                               ("partner_id", "!=", False), ("company_id", "in", cids)],
                                              ["name", "ref", "partner_id", "invoice_date_due", "amount_total", "company_id", "move_type"], company_ids=cids, limit=500):
                        out.append({"id": f"b{m['id']}", "origen": "borrador", "empresa": m["company_id"][0], "empresa_n": "",
                                    "fecha": m["invoice_date_due"], "vence": m["invoice_date_due"], "tercero": m["partner_id"][1],
                                    "concepto": "Factura " + (m.get("ref") or "sin nº") + " (borrador, falta contabilizar)",
                                    "importe": round(m["amount_total"] * (-1 if m["move_type"] == "in_refund" else 1), 2), "move_id": m["id"],
                                    "tipo_doc": m["move_type"], "forma": "", "nota": "", "pagado": False})
                except Exception as ex:
                    print("[vencimientos] borradores:", ex, flush=True)
            with con() as c:
                q = "SELECT * FROM manuales WHERE tipo=? AND empresa IN (%s)" % ",".join("?" * len(cids)) + (" AND 0" if vencidas else "")
                if not incluir_pagados:
                    q += " AND pagado=0"
                for r in c.execute(q, [tipo] + list(cids)).fetchall():
                    if r["usuario"] == "correo":   # apuntados solos desde los correos de proveedor: no salen hasta que la factura esté validada
                        continue
                    out.append({"id": f"m{r['id']}", "origen": "manual", "empresa": r["empresa"], "empresa_n": "", "fecha": r["fecha"], "vence": r["fecha"],
                                "tercero": r["tercero"] or "", "concepto": r["concepto"], "importe": r["importe"], "nota": r["nota"] or "", "pagado": bool(r["pagado"]),
                                "grupo": r["grupo"]})
            emp = {c["id"]: _corto(c["name"]) for c in odoo.search_read("res.company", [("id", "in", cids)], ["name"], company_ids=cids, order="id")}
            for e in out:
                e["empresa_n"] = e["empresa_n"] or emp.get(e["empresa"], "")
            # Juan empieza de cero el 20/12/2026: lo que venció antes no sale (lo que venza a partir de ahí sí, aunque se pase)
            # las anteriores solo entran si se les ha puesto fecha prevista de cobro (se meten en la previsión desde «Vencidas»)
            if not vencidas:
                out = [e for e in out if ((e["vence"] or e["fecha"] or "9999") >= DESDE or e.get("prevista"))
                       and ((e["fecha"] or "9999") <= hasta or (e["fecha"] or "") < dt.date.today().isoformat())]
            out.sort(key=lambda e: (e["fecha"] or "9999", -e["importe"]))
            if tipo == "cobros":   # marcas de NO RECLAMAR y reclamaciones ya enviadas, para verlas en la lista
                with con() as c:
                    nor = {r["partner_id"] for r in c.execute("SELECT partner_id FROM no_reclamar")}
                    rec = {r["move_id"]: {"ultima": r["t"], "veces": r["n"]} for r in c.execute("SELECT move_id, MAX(cuando) t, COUNT(*) n FROM reclamos GROUP BY move_id")}
                for e in out:
                    if e["origen"] == "odoo":
                        e["no_reclamar"] = e.get("partner_id") in nor
                        e["reclamada"] = rec.get(e.get("move_id"))
            return {"vencimientos": out, "empresas": [{"id": k, "nombre": v} for k, v in emp.items()], "hoy": dt.date.today().isoformat()}
        return guard(run)

    def _sumar_mes(f, n):
        y, m = f.year + (f.month - 1 + n) // 12, (f.month - 1 + n) % 12 + 1
        import calendar
        return dt.date(y, m, min(f.day, calendar.monthrange(y, m)[1]))

    @app.post("/api/vencimientos/manual")
    async def crear(request: Request):
        """{empresa, tipo pagos|cobros, concepto, tercero, fecha, importe, nota, repetir (nº de meses), cada (1 mensual, 3 trimestral…)}"""
        u, cids = ctx(request)
        b = await request.json()
        emp = int(b.get("empresa") or 0)
        if emp not in cids:
            raise HTTPException(403, "Empresa no permitida")
        try:
            f0 = dt.date.fromisoformat(b["fecha"])
            imp = float(str(b["importe"]).replace(",", "."))
        except Exception:
            raise HTTPException(400, "Falta la fecha o el importe")
        if not (b.get("concepto") or "").strip():
            raise HTTPException(400, "Falta el concepto")
        n = max(1, min(int(b.get("repetir") or 1), 120))
        cada = max(1, min(int(b.get("cada") or 1), 12))
        import time
        import secrets
        grupo = secrets.token_hex(4) if n > 1 else None
        with lock, con() as c:
            for i in range(n):
                c.execute("INSERT INTO manuales (empresa, tipo, concepto, tercero, fecha, importe, nota, grupo, usuario, creado) VALUES (?,?,?,?,?,?,?,?,?,?)",
                          (emp, "cobros" if b.get("tipo") == "cobros" else "pagos", b["concepto"].strip() + (f" ({i + 1}/{n})" if n > 1 else ""),
                           (b.get("tercero") or "").strip(), _sumar_mes(f0, i * cada).isoformat(), round(imp, 2), b.get("nota") or "", grupo, u, time.time()))
        return {"ok": True, "creados": n}

    @app.post("/api/vencimientos/manual/{vid}")
    async def editar(vid: int, request: Request):
        u, cids = ctx(request)
        b = await request.json()
        with lock, con() as c:
            r = c.execute("SELECT * FROM manuales WHERE id=?", (vid,)).fetchone()
            if not r or r["empresa"] not in cids:
                raise HTTPException(404)
            if b.get("borrar"):
                if b.get("todos") and r["grupo"]:
                    c.execute("DELETE FROM manuales WHERE grupo=? AND pagado=0", (r["grupo"],))
                else:
                    c.execute("DELETE FROM manuales WHERE id=?", (vid,))
                return {"ok": True}
            campos = {k: b[k] for k in ("concepto", "tercero", "fecha", "importe", "nota", "pagado") if k in b}
            if "importe" in campos:
                campos["importe"] = round(float(str(campos["importe"]).replace(",", ".")), 2)
            if "pagado" in campos:
                campos["pagado"] = 1 if campos["pagado"] else 0
            if campos:
                c.execute("UPDATE manuales SET " + ", ".join(f"{k}=?" for k in campos) + " WHERE id=?", list(campos.values()) + [vid])
        return {"ok": True}

    @app.post("/api/vencimientos/ocultar")
    async def ocultar(request: Request):
        """{aml_id, valor}: esconder (o volver a enseñar) un cobro que no se va a cobrar. Solo en el panel, no toca Odoo."""
        u, _ = ctx(request)
        b = await request.json()
        aid = int(b["aml_id"])
        with lock, con() as c:
            if b.get("valor", True):
                c.execute("INSERT OR REPLACE INTO ocultas VALUES (?,?,?)", (aid, u, time.time()))
            else:
                c.execute("DELETE FROM ocultas WHERE aml_id=?", (aid,))
        return {"ok": True}

    @app.post("/api/vencimientos/odoo/{aml_id}")
    async def marcar_odoo(aml_id: int, request: Request):
        """Nota o fecha prevista de pago para un vencimiento de Odoo (no toca Odoo)."""
        u, _ = ctx(request)
        b = await request.json()
        with lock, con() as c:
            c.execute("INSERT OR REPLACE INTO marcas VALUES (?,?,?,?)", (aml_id, b.get("nota") or "", b.get("fecha_prevista") or None, u))
        return {"ok": True}


    # ---------- Previsión de tesorería: cobros y pagos como un extracto (debe / haber / saldo) ----------
    def tipo_cobro(forma):
        n = (forma or "").lower()
        if "contado" in n or "inmediat" in n:
            return "contado"
        if any(w in n for w in ("transfer", "confirming")):
            return "transferencia"
        if any(w in n for w in ("recibo", "remesa", "domicil", "sepa", "giro", "banco", "fin del mes", "fin de mes", "pago dia", "pago día", "dias", "días")):
            return "remesa"
        if "tarjeta" in n:
            return "tarjeta"
        return "transferencia" if not n else "otros"

    def dia_remesa(f):
        """Las remesas de giro se suelen pasar el día 30 (o el último del mes) del mes en que vencen."""
        import calendar
        d = dt.date.fromisoformat(f)
        return dt.date(d.year, d.month, min(30, calendar.monthrange(d.year, d.month)[1])).isoformat()

    @app.get("/api/prevision")
    def prevision(request: Request, company: str = "all", desde: str = "", hasta: str = "", saldo: float = 0):
        u, cids = ctx(request, company)
        hoy = dt.date.today().isoformat()
        desde = desde or hoy
        hasta = hasta or (dt.date.today() + dt.timedelta(days=60)).isoformat()
        cob = lista(request, company, "cobros", hasta, 0)
        pag = lista(request, company, "pagos", hasta, 0)
        if not isinstance(cob, dict) or not isinstance(pag, dict):
            raise HTTPException(502, "No se han podido leer los vencimientos")
        with con() as c:
            nor = {r["partner_id"] for r in c.execute("SELECT partner_id FROM no_reclamar")}
            rec = {}
            for r in c.execute("SELECT move_id, MAX(cuando) t, COUNT(*) n FROM reclamos GROUP BY move_id"):
                rec[r["move_id"]] = {"ultima": r["t"], "veces": r["n"]}
        dentro = lambda f: (f or "9999") <= hasta and ((f or "") >= desde or (f or "") < hoy)
        suelto = lambda v: v["origen"] == "odoo" and not re.search(r"invoice|refund", v.get("tipo_doc") or "")   # asiento de apertura, cobros sin conciliar…
        movs, remesas = [], {}
        for v in cob["vencimientos"]:
            if v.get("pagado") or not dentro(v["fecha"]) or suelto(v):
                continue
            t = tipo_cobro(v.get("forma")) if v["origen"] == "odoo" else "otros"
            v.update(tipo=t, no_reclamar=v.get("partner_id") in nor, reclamada=rec.get(v.get("move_id")))
            if t == "remesa":
                d = dia_remesa(v["vence"] or v["fecha"])
                k = (d, v["empresa"])
                remesas.setdefault(k, {"fecha": d, "empresa": v["empresa"], "empresa_n": v["empresa_n"], "items": []})["items"].append(v)
            else:
                movs.append({"fecha": v["fecha"], "clase": "cobro", "tipo": t, "haber": v["importe"], "debe": 0, "v": v})
        for (d, e), r in remesas.items():
            movs.append({"fecha": d, "clase": "cobro", "tipo": "remesa", "haber": round(sum(x["importe"] for x in r["items"]), 2), "debe": 0,
                         "remesa": r})
        for v in pag["vencimientos"]:
            if v.get("pagado") or not dentro(v["fecha"]) or suelto(v):
                continue
            movs.append({"fecha": v["fecha"], "clase": "pago", "tipo": "pago", "debe": v["importe"], "haber": 0, "v": v})
        movs.sort(key=lambda m: (m["fecha"] or "9999", m["clase"] != "cobro"))
        s_ = float(saldo or 0)
        for m in movs:
            s_ = round(s_ + m["haber"] - m["debe"], 2)
            m["saldo"] = s_
        tot = lambda f: round(sum(f(m) for m in movs), 2)
        return {"movs": movs, "hoy": hoy, "desde": desde, "hasta": hasta, "saldo_inicial": saldo, "empresas": cob["empresas"],
                "resumen": {"cobros": tot(lambda m: m["haber"]), "pagos": tot(lambda m: m["debe"]), "final": s_,
                            "remesa": tot(lambda m: m["haber"] if m["tipo"] == "remesa" else 0),
                            "contado": tot(lambda m: m["haber"] if m["tipo"] == "contado" else 0),
                            "transferencia": tot(lambda m: m["haber"] if m["tipo"] == "transferencia" else 0),
                            "minimo": min([m["saldo"] for m in movs] or [s_])}}

    def solo_admin(request):
        u = current_user(request)
        if not getattr(app.state, "es_admin", lambda x: x == "administrador")(u):
            raise HTTPException(403, "Solo el administrador")
        return u

    @app.post("/api/prevision/vencimiento")
    async def cambiar_vto(request: Request):
        """{aml_id, fecha}: cambia el vencimiento del recibo en Odoo (fecha de vencimiento de la línea a cobrar)."""
        u = solo_admin(request)
        b = await request.json()
        aid, f = int(b["aml_id"]), b.get("fecha") or ""
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", f):
            raise HTTPException(400, "Fecha no válida")

        def run():
            l = odoo.search_read("account.move.line", [("id", "=", aid)], ["company_id", "move_id"], company_ids=T)
            if not l:
                raise HTTPException(404, "No encuentro ese vencimiento")
            cid = l[0]["company_id"][0]
            odoo.call("account.move.line", "write", [cid], ids=[aid], vals={"date_maturity": f})
            try:
                odoo.call("account.move", "message_post", [cid], ids=[l[0]["move_id"][0]], body=f"Vencimiento cambiado al {f[8:10]}/{f[5:7]}/{f[:4]} desde el panel ({u}).",
                          message_type="comment", subtype_xmlid="mail.mt_note")
            except Exception:
                pass
            return {"ok": True}
        return guard(run)

    @app.post("/api/prevision/no_reclamar")
    async def no_reclamar(request: Request):
        u = solo_admin(request)
        b = await request.json()
        pid = int(b["partner_id"])
        with lock, con() as c:
            if b.get("valor"):
                c.execute("INSERT OR REPLACE INTO no_reclamar VALUES (?,?,?)", (pid, u, time.time()))
            else:
                c.execute("DELETE FROM no_reclamar WHERE partner_id=?", (pid,))
        return {"ok": True}

    @app.post("/api/prevision/reclamar")
    async def reclamar(request: Request):
        """{move_id} o {move_ids: [...]}: manda al cliente UNA carta de «no hemos recibido el pago» con todas las facturas adjuntas
        y la cuenta de la empresa. Si las facturas son de empresas distintas, sale un correo por empresa (cada una con su cuenta)."""
        u = solo_admin(request)
        b = await request.json()
        mids = [int(x) for x in (b.get("move_ids") or [b.get("move_id")]) if x]
        if not mids:
            raise HTTPException(400, "No hay facturas marcadas")

        fx = lambda d: f"{d[8:10]}/{d[5:7]}/{d[:4]}" if d else ""
        eur = lambda x: f"{x:,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")

        def pdf(mid, cid):
            """El PDF oficial de la factura como adjunto de Odoo (si no existe, se genera como «Imprimir» de Odoo, sin mandar nada)."""
            from .odoo import pdf_oficial
            lee = lambda: (odoo.search_read("account.move", [("id", "=", mid)], ["invoice_pdf_report_id"], [cid]) or [{}])[0].get("invoice_pdf_report_id")
            a = lee()
            if not a:
                pdf_oficial(odoo, mid, cid)
                a = lee()
            if a:
                return a[0]
            att = odoo.search_read("ir.attachment", [("res_model", "=", "account.move"), ("res_id", "=", mid), ("mimetype", "=", "application/pdf")], ["id"],
                                   company_ids=[cid], order="id desc", limit=1)
            return att[0]["id"] if att else None

        def run():
            ms = odoo.search_read("account.move", [("id", "in", mids)], ["name", "company_id", "partner_id", "amount_residual", "amount_total", "invoice_date",
                                                                         "invoice_date_due", "commercial_partner_id", "partner_bank_id", "state", "move_type"], company_ids=T)
            ms = [m for m in ms if m["state"] == "posted" and m["move_type"] in ("out_invoice", "out_refund") and m["amount_residual"]]
            if not ms:
                raise HTTPException(400, "No hay facturas de cliente contabilizadas pendientes")
            if not any(m["move_type"] == "out_invoice" for m in ms):
                raise HTTPException(400, "Eso es un abono a favor del cliente: no se reclama")
            if len({m["commercial_partner_id"][0] for m in ms}) > 1:
                raise HTTPException(400, "Las facturas marcadas son de clientes distintos: reclama cada cliente por separado")
            m0 = ms[0]
            with con() as c:
                if c.execute("SELECT 1 FROM no_reclamar WHERE partner_id IN (%s)" % ",".join("?" * len({m["partner_id"][0] for m in ms} | {m0["commercial_partner_id"][0]})),
                             list({m["partner_id"][0] for m in ms} | {m0["commercial_partner_id"][0]})).fetchone():
                    raise HTTPException(400, "Este cliente está marcado como NO RECLAMAR")
            pids = list({m["partner_id"][0] for m in ms} | {m0["commercial_partner_id"][0]})
            ps = {p["id"]: p for p in odoo.search_read("res.partner", [("id", "in", pids)], ["email", "name"], company_ids=T)}
            email = next((ps[m["partner_id"][0]]["email"] for m in ms if ps.get(m["partner_id"][0], {}).get("email")), None) \
                or (ps.get(m0["commercial_partner_id"][0]) or {}).get("email")
            if not email:
                raise HTTPException(400, "El cliente no tiene email en su ficha")
            enviados = []
            for cid in sorted({m["company_id"][0] for m in ms}):
                grupo = sorted([m for m in ms if m["company_id"][0] == cid], key=lambda m: m["invoice_date_due"] or "")
                empresa = grupo[0]["company_id"][1]
                iban = ""
                bk = next((m["partner_bank_id"][0] for m in grupo if m.get("partner_bank_id")), None)
                if bk:
                    iban = odoo.search_read("res.partner.bank", [("id", "=", bk)], ["acc_number"], company_ids=[cid])[0]["acc_number"]
                if not iban:
                    co = odoo.search_read("res.company", [("id", "=", cid)], ["partner_id"], company_ids=[cid])[0]
                    bs = odoo.search_read("res.partner.bank", [("partner_id", "=", co["partner_id"][0])], ["acc_number"], company_ids=[cid], limit=1)
                    iban = bs[0]["acc_number"] if bs else ""
                sig = lambda m: -1 if m["move_type"] == "out_refund" else 1
                total = round(sum(sig(m) * m["amount_residual"] for m in grupo), 2)
                atts = [a for a in (pdf(m["id"], cid) for m in grupo) if a]
                if len(atts) < len(grupo):
                    raise HTTPException(502, "No he podido sacar el PDF de alguna factura; no se ha mandado nada para no enviar el correo sin la factura")
                if len(grupo) == 1:
                    m = grupo[0]
                    intro = (f"<p>Revisando nuestras cuentas, no nos consta el pago de la factura <b>{m['name']}</b> del {fx(m['invoice_date'])}, "
                             f"por importe de <b>{eur(m['amount_residual'])}</b>, con vencimiento el {fx(m['invoice_date_due'])}.</p>"
                             "<p>Muchas veces es porque la factura no les ha llegado por correo, así que se la volvemos a adjuntar.</p>")
                    asunto = f"{empresa} · Factura {m['name']} pendiente de pago"
                else:
                    filas = "".join(f"<tr><td style='padding:3px 10px 3px 0'>{'Abono ' if sig(m) < 0 else ''}{m['name']}</td><td style='padding:3px 10px'>{fx(m['invoice_date'])}</td>"
                                    f"<td style='padding:3px 10px'>{fx(m['invoice_date_due'])}</td><td style='padding:3px 0 3px 10px;text-align:right'>{eur(sig(m) * m['amount_residual'])}</td></tr>"
                                    for m in grupo)
                    intro = ("<p>Revisando nuestras cuentas, no nos consta el pago de las siguientes facturas:</p>"
                             "<table style='border-collapse:collapse;font-size:14px'><tr style='font-weight:bold'><td style='padding:3px 10px 3px 0'>Factura</td><td style='padding:3px 10px'>Fecha</td>"
                             f"<td style='padding:3px 10px'>Vencimiento</td><td style='padding:3px 0 3px 10px;text-align:right'>Pendiente</td></tr>{filas}"
                             f"<tr style='font-weight:bold;border-top:1px solid #999'><td colspan='3' style='padding:5px 10px 3px 0'>Total pendiente</td><td style='padding:5px 0 3px 10px;text-align:right'>{eur(total)}</td></tr></table>"
                             "<p>Muchas veces es porque las facturas no les han llegado por correo, así que les adjuntamos las facturas pendientes.</p>")
                    asunto = f"{empresa} · {len(grupo)} facturas pendientes de pago ({eur(total)})"
                cuerpo = ("<p>Buenos días,</p>" + intro
                          + (f"<p>Pueden realizar el pago por transferencia a la cuenta de {empresa}:<br><b>{iban}</b></p>" if iban else "")
                          + "<p>Si lo necesitan, les enviamos el certificado de titularidad de la cuenta.</p>"
                          f"<p>Si ya lo han pagado, por favor no tengan en cuenta este correo.</p><p>Muchas gracias y un saludo,<br>{empresa}<br>info@foldercastellon.es</p>")
                vals = {"subject": asunto, "email_to": email, "email_from": "info@foldercastellon.es", "mail_server_id": 1, "body_html": cuerpo,
                        "auto_delete": False, "model": "account.move", "res_id": grupo[0]["id"]}
                if atts:
                    vals["attachment_ids"] = [[6, 0, atts]]
                mm = odoo.call("mail.mail", "create", [cid], vals_list=[vals])
                mm = mm[0] if isinstance(mm, list) else mm
                odoo.call("mail.mail", "send", [cid], ids=[mm])
                st = odoo.search_read("mail.mail", [("id", "=", mm)], ["state", "failure_reason"], company_ids=[cid])
                if st and st[0]["state"] == "exception":
                    raise HTTPException(502, "No se ha podido enviar: " + (st[0].get("failure_reason") or "")[:200])
                nombres = ", ".join(m["name"] for m in grupo)
                for m in grupo:
                    try:
                        odoo.call("account.move", "message_post", [cid], ids=[m["id"]], body=f"Reclamado el pago al cliente por email ({email}) desde el panel ({u})"
                                  + (f", junto con: {nombres}." if len(grupo) > 1 else "."), message_type="comment", subtype_xmlid="mail.mt_note")
                    except Exception:
                        pass
                with lock, con() as c:
                    for m in grupo:
                        c.execute("INSERT INTO reclamos (move_id, email, usuario, cuando) VALUES (?,?,?,?)", (m["id"], email, u, time.time()))
                enviados.append({"empresa": empresa, "facturas": len(grupo), "adjuntos": len(atts), "total": total, "iban": iban})
            return {"ok": True, "email": email, "envios": enviados, "adjunto": all(e["adjuntos"] == e["facturas"] for e in enviados), "iban": enviados[0]["iban"]}
        return guard(run)
