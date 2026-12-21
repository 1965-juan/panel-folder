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

    @app.get("/api/vencimientos")
    def lista(request: Request, company: str = "all", tipo: str = "pagos", hasta: str = "", incluir_pagados: int = 0):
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
                            "concepto": (m.get("name") or l["move_id"][1]) + (f" · {m['ref']}" if m.get("ref") else ""), "importe": round(imp, 2),
                            "move_id": l["move_id"][0], "tipo_doc": m.get("move_type"), "forma": (m.get("invoice_payment_term_id") or [0, ""])[1],
                            "nota": mk.get("nota") or "", "pagado": False})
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
                q = "SELECT * FROM manuales WHERE tipo=? AND empresa IN (%s)" % ",".join("?" * len(cids))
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
            out = [e for e in out if (e["vence"] or e["fecha"] or "9999") >= DESDE and ((e["fecha"] or "9999") <= hasta or (e["fecha"] or "") < dt.date.today().isoformat())]
            out.sort(key=lambda e: (e["fecha"] or "9999", -e["importe"]))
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

    @app.post("/api/vencimientos/odoo/{aml_id}")
    async def marcar_odoo(aml_id: int, request: Request):
        """Nota o fecha prevista de pago para un vencimiento de Odoo (no toca Odoo)."""
        u, _ = ctx(request)
        b = await request.json()
        with lock, con() as c:
            c.execute("INSERT OR REPLACE INTO marcas VALUES (?,?,?,?)", (aml_id, b.get("nota") or "", b.get("fecha_prevista") or None, u))
        return {"ok": True}
