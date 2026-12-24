"""Compras: subir albaranes y facturas de proveedor (PDF), recibir albaranes contra el pedido de compra,
revisión de facturas en borrador para Mayte y lista de facturas recurrentes del mes.

- Las facturas se suben a Odoo como borrador y Odoo las lee solo (OCR activado en todas las empresas).
- Los albaranes se guardan en el panel y se enlazan con la recepción del pedido de compra; al recibirlos,
  el PDF queda adjunto a la recepción en Odoo.
"""
import base64
import datetime as dt
import json
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path

from fastapi import Request, HTTPException, UploadFile, File, Form
from fastapi.responses import FileResponse


def setup(app, *, data_dir: Path, odoo, current_user, scope, guard, es_admin, demo):
    carpeta = data_dir / "compras"
    carpeta.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "compras.db"
    lock = threading.Lock()

    def con():
        c = sqlite3.connect(db_path, timeout=20)
        c.row_factory = sqlite3.Row
        c.executescript("""
        CREATE TABLE IF NOT EXISTS docs (id TEXT PRIMARY KEY, tipo TEXT, nombre TEXT, fichero TEXT, empresa INTEGER,
            subido REAL, usuario TEXT, estado TEXT, odoo_model TEXT, odoo_id INTEGER, nota TEXT);
        CREATE TABLE IF NOT EXISTS recurrentes (id INTEGER PRIMARY KEY AUTOINCREMENT, empresa INTEGER, empresa_nombre TEXT,
            partner_id INTEGER, partner_nombre TEXT, concepto TEXT, importe REAL, dia INTEGER, activo INTEGER DEFAULT 1);
        CREATE TABLE IF NOT EXISTS recurrentes_marcas (rid INTEGER, mes TEXT, nota TEXT, PRIMARY KEY (rid, mes));
        CREATE TABLE IF NOT EXISTS factura_marcas (move_id INTEGER PRIMARY KEY, tipo TEXT, usuario TEXT, cuando REAL, nota TEXT);
        CREATE TABLE IF NOT EXISTS ajustes (k TEXT PRIMARY KEY, v TEXT);
        CREATE TABLE IF NOT EXISTS po_ocultos (po_id INTEGER PRIMARY KEY, usuario TEXT, cuando REAL);
        """)
        try:
            c.execute("ALTER TABLE docs ADD COLUMN lectura TEXT")
        except sqlite3.OperationalError:
            pass
        try:
            c.execute("ALTER TABLE docs ADD COLUMN compra TEXT")
        except sqlite3.OperationalError:
            pass
        try:
            c.execute("ALTER TABLE docs ADD COLUMN recepcion TEXT")
        except sqlite3.OperationalError:
            pass
        try:
            c.execute("ALTER TABLE docs ADD COLUMN factura_id INTEGER")
        except sqlite3.OperationalError:
            pass
        try:   # 1 = el albarán se sube con la mercancía ya aquí (se cuadra y se da entrada); 0 = llegará después
            c.execute("ALTER TABLE docs ADD COLUMN llegado INTEGER DEFAULT 0")
        except sqlite3.OperationalError:
            pass
        return c

    # fotos de albaranes (móvil): se guardan tal cual y Claude las lee igual que un PDF
    FOTOS = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}

    def _mime(fichero):
        return FOTOS.get(Path(fichero or "").suffix.lower(), "application/pdf")

    def _tipo_foto(nombre, datos):
        ext = Path(nombre or "").suffix.lower()
        if datos[:3] == b"\xff\xd8\xff":
            return ".jpg"
        if datos[:8] == b"\x89PNG\r\n\x1a\n":
            return ".png"
        if datos[:4] == b"RIFF" and datos[8:12] == b"WEBP":
            return ".webp"
        return ext if ext in FOTOS else None

    def ctx(request, company="all"):
        u = current_user(request)
        cids, _ = scope(u, company)
        return u, cids

    def una_empresa(request, company):
        u, cids = ctx(request, company)
        if company in ("", "all", None):
            return u, cids[0], cids
        return u, int(company), cids

    # ---------- subir PDF ----------
    def recuperar_huerfanos():
        """PDF guardados en disco sin fila en la base (subidas que fallaron al guardar): se vuelven a dar de alta,
        enlazados con su factura de Odoo si se llegó a crear (se busca el adjunto por su huella)."""
        import hashlib
        try:
            with con() as c:
                conocidos = {r["fichero"] for r in c.execute("SELECT fichero FROM docs").fetchall()}
            for f in sorted(carpeta.glob("*.pdf")):
                if f.name in conocidos:
                    continue
                datos = f.read_bytes()
                sha = hashlib.sha1(datos).hexdigest()
                tipo, nombre, emp, model, oid, estado = "albaran", f"recuperado_{time.strftime('%d%m_%H%M', time.localtime(f.stat().st_mtime))}.pdf", 1, None, None, "pendiente"
                try:
                    at = odoo.search_read("ir.attachment", [("checksum", "=", sha), ("res_model", "=", "account.move"), ("res_id", "!=", 0)],
                                          ["name", "res_id", "company_id"], company_ids=[1, 2, 3, 4, 5], limit=1)
                    if at:
                        mv = odoo.search_read("account.move", [("id", "=", at[0]["res_id"])], ["company_id"], company_ids=[1, 2, 3, 4, 5])
                        tipo, nombre, model, oid, estado = "factura", at[0]["name"], "account.move", at[0]["res_id"], "en_odoo"
                        emp = mv[0]["company_id"][0] if mv else 1
                    else:
                        at = odoo.search_read("ir.attachment", [("checksum", "=", sha)], ["name"], company_ids=[1, 2, 3, 4, 5], limit=1)
                        if at:
                            nombre = at[0]["name"].replace("MAIL_", "")
                except Exception:
                    pass
                with lock, con() as c:
                    c.execute("INSERT OR IGNORE INTO docs (id, tipo, nombre, fichero, empresa, subido, usuario, estado, odoo_model, odoo_id, nota) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                              (f.stem, tipo, nombre, f.name, emp, f.stat().st_mtime, "recuperado", estado, model, oid, None))
        except Exception as e:
            print("recuperar_huerfanos:", e)
    if not demo:
        threading.Thread(target=recuperar_huerfanos, daemon=True).start()

    LEYENDO = set()

    SEM_LEER = threading.Semaphore(3)

    def leer_en_segundo_plano(did):
        if demo or did in LEYENDO:
            return
        LEYENDO.add(did)

        def run():
            try:
                with con() as c:
                    r = c.execute("SELECT fichero, lectura FROM docs WHERE id=?", (did,)).fetchone()
                if not r or r["lectura"]:
                    return
                with SEM_LEER:   # de 3 en 3, para no saturar a Claude cuando entran muchas a la vez
                    datos = leer_con_claude((carpeta / r["fichero"]).read_bytes(), _mime(r["fichero"]))
                with lock, con() as c:
                    if datos.get("error"):
                        c.execute("UPDATE docs SET lectura=? WHERE id=?", (json.dumps({"error": str(datos["error"])[:300]}, ensure_ascii=False), did))
                    else:
                        c.execute("UPDATE docs SET lectura=? WHERE id=?", (json.dumps(datos, ensure_ascii=False), did))
                if not datos.get("error"):
                    try:
                        crear_factura_odoo(did, datos)
                    except Exception as e:
                        with lock, con() as c:
                            c.execute("UPDATE docs SET estado='error', nota=? WHERE id=?", (f"No se pudo crear la factura en Odoo: {e}"[:300], did))
                    # Atramentum: si se sube su factura como ALBARÁN (para cuadrar el pedido), la factura de Logipaper se crea sola también
                    try:
                        with con() as c:
                            d0 = c.execute("SELECT tipo, nombre, fichero FROM docs WHERE id=?", (did,)).fetchone()
                        if d0 and d0["tipo"] == "albaran" and re.search(r"atramentum", datos.get("proveedor") or "", re.I) and (datos.get("tipo") or "factura") == "factura":
                            alta_doc(d0["nombre"] or "Atramentum.pdf", (carpeta / d0["fichero"]).read_bytes(), "factura", 4, "automático")
                    except Exception as e:
                        print("[compras] atramentum factura", did, e, flush=True)
                    auto_en_marcha(did)
            except Exception as e:
                try:
                    with lock, con() as c:
                        c.execute("UPDATE docs SET lectura=? WHERE id=?", (json.dumps({"error": str(e)[:300]}, ensure_ascii=False), did))
                except Exception:
                    pass
            finally:
                LEYENDO.discard(did)
        threading.Thread(target=run, daemon=True).start()

    TODAS = [1, 2, 3, 4, 5]
    REPARADAS = set()

    def poner_pdf(model, rid, nombre, datos, cids):
        """Adjunta el PDF al registro de Odoo de forma que se VEA: mensaje en el historial con el PDF y PDF principal
        (el que Odoo enseña al lado de la factura)."""
        ext = ".pdf" if datos.startswith(b"%PDF") else (_tipo_foto(nombre, datos) or ".pdf")
        mt = _mime("x" + ext)
        if ext != ".pdf" and not (nombre or "").lower().endswith(ext):
            nombre = (nombre or "albaran") + ext
        att = odoo.call("ir.attachment", "create", cids, vals_list=[{"name": nombre or "documento.pdf", "res_model": model, "res_id": rid,
                                                                     "mimetype": mt, "datas": base64.b64encode(datos).decode()}])
        att = att[0] if isinstance(att, list) else att
        try:
            odoo.call(model, "message_post", cids, ids=[rid], body=f"Documento subido desde el Panel Folder: {nombre}", attachment_ids=[att])
        except Exception:
            pass
        try:
            odoo.call(model, "write", cids, ids=[rid], vals={"message_main_attachment_id": att})
        except Exception:
            pass
        return att

    def arreglar_pdf_principal(model, rid, cids):
        """Facturas a las que se adjuntó el PDF pero Odoo no lo enseña: se marca como PDF principal."""
        m = odoo.search_read(model, [("id", "=", rid)], ["message_main_attachment_id"], company_ids=cids)
        if not m or m[0].get("message_main_attachment_id"):
            return False
        at = odoo.search_read("ir.attachment", [("res_model", "=", model), ("res_id", "=", rid), ("mimetype", "=", "application/pdf")], ["id"], company_ids=cids, limit=1, order="id")
        if not at:
            return False
        odoo.call(model, "write", cids, ids=[rid], vals={"message_main_attachment_id": at[0]["id"]})
        return True

    def pedido_de_marca(marca):
        """Para marcas 'pedido' (factura de una empresa con pedido de otra): (nombre, recibido_entero)."""
        try:
            n = json.loads(marca.get("nota") or "{}")
        except Exception:
            return None, False
        ids = n.get("pedido_ids") or [n.get("pedido_id")]
        po = odoo.search_read("purchase.order", [("id", "in", ids)], ["name", "receipt_status"], company_ids=TODAS)
        return (", ".join(p["name"] for p in po), all(p["receipt_status"] == "full" for p in po)) if po else (n.get("pedido"), False)

    def empresa_del_pdf(lec, por_defecto):
        nif = re.sub(r"[^A-Z0-9]", "", (lec.get("nif_cliente") or "").upper())
        nif = nif[2:] if nif.startswith("ES") else nif
        cs = odoo.search_read("res.company", [], ["name", "vat"], company_ids=TODAS)
        if len(nif) >= 8:
            for c in cs:
                v = re.sub(r"[^A-Z0-9]", "", (c.get("vat") or "").upper())
                if v.endswith(nif):
                    return c["id"]
        nom = (lec.get("cliente") or "").lower()
        for c in cs:
            if c["name"].split()[0].lower() in nom:
                return c["id"]
        return por_defecto

    def a_nombre_de_otro(lec):
        """Si el PDF va dirigido claramente a otro (NIF del destinatario que no es de ninguna de nuestras empresas), devuelve su nombre."""
        nif = re.sub(r"[^A-Z0-9]", "", (lec.get("nif_cliente") or "").upper())
        nif = nif[2:] if nif.startswith("ES") else nif
        nom = (lec.get("cliente") or "").strip()
        # «Folder Castellón» es nuestro nombre comercial; «Folder Papelerías S.A.» (la central) NO es nuestra
        if re.search(r"DISTRIPLUS|LOGIPAPER|INGRAF|FERMASA|FOLDER\s+CASTELL", nom, re.I):
            return None
        if len(nif) < 8:
            return None   # sin NIF del destinatario no se puede saber: se trata como siempre
        cs = odoo.search_read("res.company", [], ["vat"], company_ids=TODAS)
        if any(re.sub(r"[^A-Z0-9]", "", (c.get("vat") or "").upper()).endswith(nif) for c in cs):
            return None
        return f"{nom or 'otro cliente'} ({nif})"

    def factura_existente(partner_id, numero):
        """¿Ya hay en Odoo una factura de ese proveedor con ese número? (se compara sin espacios ni guiones: «A - 059272» = «A-059272»)."""
        n = re.sub(r"[^A-Z0-9]", "", (numero or "").upper())
        if not partner_id or len(n) < 3:
            return None
        for m in odoo.search_read("account.move", [("partner_id", "child_of", partner_id), ("move_type", "in", ["in_invoice", "in_refund"]), ("state", "!=", "cancel"),
                                                   ("ref", "ilike", n[-5:])], ["name", "ref", "company_id", "state"], company_ids=TODAS, limit=50):
            if re.sub(r"[^A-Z0-9]", "", (m.get("ref") or "").upper()) == n:
                return m
        return None

    # --- plazo de pago de cada proveedor (días desde la fecha de factura): el vencimiento se pone solo ---
    with con() as _c:
        _c.execute("CREATE TABLE IF NOT EXISTS prov_plazo (partner_id INTEGER PRIMARY KEY, dias INTEGER, usuario TEXT, cuando REAL)")
        # acreedores de gastos fijos (luz, teléfono, asesoría, alquileres…): sus facturas pasan directas a Mayte, sin el OK de Juan
        _c.execute("CREATE TABLE IF NOT EXISTS acreedor_auto (partner_id INTEGER PRIMARY KEY, nombre TEXT, usuario TEXT, cuando REAL)")

    def es_acreedor_auto(pid):
        if not pid:
            return False
        try:
            com = odoo.search_read("res.partner", [("id", "=", pid)], ["commercial_partner_id"], company_ids=TODAS)
            com = com[0]["commercial_partner_id"][0] if com else pid
        except Exception:
            com = pid
        with con() as c:
            return bool(c.execute("SELECT 1 FROM acreedor_auto WHERE partner_id IN (?,?)", (pid, com)).fetchone())

    def pasar_acreedor(mid, nombre=""):
        ok_juan(mid, True)
        with lock, con() as c:
            if not c.execute("SELECT 1 FROM factura_marcas WHERE move_id=?", (mid,)).fetchone():
                c.execute("INSERT INTO factura_marcas VALUES (?,?,?,?,?)", (mid, "gasto", "automático", time.time(), f"Acreedor fijo {nombre}: pasa directo a contabilidad".strip()))

    def _comercial(pid):
        r = odoo.search_read("res.partner", [("id", "=", pid)], ["commercial_partner_id"], company_ids=TODAS)
        return r[0]["commercial_partner_id"][0] if r else pid

    def plazo_de(pid):
        if not pid:
            return None
        with con() as c:
            r = c.execute("SELECT dias FROM prov_plazo WHERE partner_id IN (?, ?)", (pid, _comercial(pid))).fetchone()
        return r["dias"] if r else None

    def vence_auto(mid):
        """Pone el vencimiento según el plazo del proveedor (si lo tiene configurado). Devuelve la fecha puesta o None."""
        m = odoo.search_read("account.move", [("id", "=", mid)], ["partner_id", "invoice_date", "company_id", "state"], company_ids=TODAS)
        if not m or not m[0]["partner_id"] or not m[0]["invoice_date"] or m[0]["state"] == "cancel":
            return None
        dias = plazo_de(m[0]["partner_id"][0])
        if dias is None:
            return None
        f0, dias = dt.date.fromisoformat(m[0]["invoice_date"]), int(dias)
        if dias and dias % 30 == 0:   # giros a 30/60/90: mismo día del mes que toque (7/12 -> 7/01)
            import calendar
            mm = f0.month - 1 + dias // 30
            y, mo = f0.year + mm // 12, mm % 12 + 1
            v = str(dt.date(y, mo, min(f0.day, calendar.monthrange(y, mo)[1])))
        else:
            v = str(f0 + dt.timedelta(days=dias))
        odoo.call("account.move", "write", [m[0]["company_id"][0]], ids=[mid], vals={"invoice_payment_term_id": False, "invoice_date_due": v})
        return v

    # ---- paso previo: las facturas nuevas entran en el diario «Pendiente OK Juan» y pasan a «Compras» (Mayte) cuando Juan las valida ----
    POK = "POKJ"
    _diarios = {}

    def diario(cid, pendiente):
        k = (cid, bool(pendiente))
        if k not in _diarios:
            js = odoo.search_read("account.journal", [("type", "=", "purchase"), ("company_id", "=", cid)], ["code"], company_ids=[cid], order="sequence, id")
            norm = [j["id"] for j in js if j["code"] != POK]
            pend = [j["id"] for j in js if j["code"] == POK]
            _diarios[(cid, False)] = norm[0] if norm else None
            _diarios[(cid, True)] = pend[0] if pend else _diarios[(cid, False)]
        return _diarios[k]

    def ok_juan(mid, si=True):
        """si=True: la factura (borrador) pasa al diario normal de compras → la ve Mayte. si=False: vuelve a «Pendiente OK Juan»."""
        try:
            m = odoo.search_read("account.move", [("id", "=", int(mid)), ("state", "=", "draft")], ["company_id", "journal_id"], company_ids=TODAS)
            if not m:
                return
            cid = m[0]["company_id"][0]
            dest = diario(cid, not si)
            if dest and m[0]["journal_id"][0] != dest:
                try:
                    odoo.call("account.move", "write", [cid], ids=[int(mid)], vals={"journal_id": dest})
                except Exception:
                    # borrador que ya tuvo número (se publicó y volvió a borrador): Odoo no deja cambiar el diario sin quitarle el nombre
                    odoo.call("account.move", "write", [cid], ids=[int(mid)], vals={"name": "/", "journal_id": dest})
        except Exception as e:
            print("[compras] ok_juan", mid, e, flush=True)

    app.state.compras_ok_juan = ok_juan

    def crear_factura_odoo(did, lec):
        """Crea la factura de proveedor en borrador en la empresa a la que va dirigido el PDF, con sus líneas, y adjunta el PDF."""
        with con() as c:
            r = c.execute("SELECT * FROM docs WHERE id=?", (did,)).fetchone()
        if not r or r["tipo"] != "factura" or r["odoo_id"] or (lec.get("tipo") and lec["tipo"] not in ("factura", "")):
            return
        cid = empresa_del_pdf(lec, r["empresa"])
        # factura emitida por una de nuestras empresas (de venta, reenviada por correo): no es una compra
        if re.search(r"DISTRIPLUS|LOGIPAPER|INGRAF|FERMASA", (lec.get("proveedor") or ""), re.I):
            with lock, con() as c:
                c.execute("UPDATE docs SET estado='descartado', nota=? WHERE id=?", (f"Factura emitida por {lec.get('proveedor')}: es nuestra (de venta), no se mete en compras", did))
            return
        # factura a nombre de otro (p. ej. Sadival factura al cliente final y nosotros solo hacemos de intermediarios): no se mete
        otro = a_nombre_de_otro(lec)
        if otro:
            with lock, con() as c:
                c.execute("UPDATE docs SET estado='descartado', nota=? WHERE id=?", (f"Va a nombre de {otro}, no de una de nuestras empresas: no es factura nuestra (intermediarios)", did))
            return
        prov = _buscar_proveedor(lec, TODAS)
        # ¿ya existe esa factura del proveedor en Odoo? (mismo proveedor y nº) -> no se duplica, se enlaza
        if prov and ((lec.get("numero") or "").strip() or lec.get("fecha")):
            num = (lec.get("numero") or "").strip()
            base_dom = [("partner_id", "child_of", prov["id"]), ("move_type", "in", ["in_invoice", "in_refund"]), ("state", "!=", "cancel")]
            ya = odoo.search_read("account.move", base_dom + [("ref", "=ilike", num)], ["name", "company_id"], company_ids=TODAS, limit=1) if num else []
            if not ya and num:
                x = factura_existente(prov["id"], num)
                ya = [x] if x else []
            pref = re.split(r"[*]", num)[0].strip()
            if not ya and "*" in num and len(pref) >= 4:   # número tapado (Telefónica: FMPVAKJ004****)
                ya = odoo.search_read("account.move", base_dom + [("ref", "=ilike", pref + "%")] + ([("invoice_date", "=", lec["fecha"])] if lec.get("fecha") else []),
                                      ["name", "company_id"], company_ids=TODAS, limit=1)
            if not ya and lec.get("fecha") and lec.get("total") not in (None, ""):   # mismo proveedor, mismo día y mismo total
                t = abs(_num(lec.get("total")))
                ya = odoo.search_read("account.move", base_dom + [("invoice_date", "=", lec["fecha"]), ("amount_total", ">=", t - 0.05), ("amount_total", "<=", t + 0.05)],
                                      ["name", "company_id"], company_ids=TODAS, limit=1)
            if ya:
                with lock, con() as c:
                    c.execute("UPDATE docs SET empresa=?, estado='en_odoo', odoo_model='account.move', odoo_id=?, nota=? WHERE id=?",
                              (ya[0]["company_id"][0], ya[0]["id"], f"Esta factura ya estaba en Odoo ({ya[0]['name'] or 'borrador'}): no se ha duplicado", did))
                return
        abono = _num(lec.get("total")) < 0
        tax_cache = {}

        def imp(iva):
            if not iva:   # líneas sin IVA (p. ej. envíos DHL «sin IVA» de Folder): sin impuesto, como las mete Mayte
                return []
            if iva not in tax_cache:
                ts = odoo.search_read("account.tax", [("type_tax_use", "=", "purchase"), ("amount", "=", iva), ("company_id", "=", cid), ("amount_type", "=", "percent")],
                                      ["name"], company_ids=[cid], order="sequence, id")
                pref = [t for t in ts if re.search(r"\bG\b|bienes", t["name"], re.I)] or [t for t in ts if not re.search(r"servic|invers|intra|import|ISP|exent|recargo", t["name"], re.I)] or ts
                tax_cache[iva] = [pref[0]["id"]] if pref else []
            return tax_cache[iva]
        lineas = []
        for l in lec.get("lineas") or []:
            q, pr = _num(l.get("cantidad")) or 1, _num(l.get("precio"))
            if not pr and _num(l.get("importe")):
                pr = _num(l["importe"]) / q
            nombre = (f"[{l['ref']}] " if l.get("ref") else "") + (l.get("descripcion") or "Según factura")
            lineas.append([0, 0, {"name": nombre[:250], "quantity": abs(q), "price_unit": abs(pr), "discount": _num(l.get("descuento")),
                                  "tax_ids": [[6, 0, imp(_iva_de(l))]]}])
        if _num(lec.get("portes")):
            lineas.append([0, 0, {"name": "Portes", "quantity": 1, "price_unit": abs(_num(lec["portes"])), "tax_ids": [[6, 0, imp(21.0)]]}])
        if not lineas and _num(lec.get("base")):
            lineas.append([0, 0, {"name": "Según factura adjunta", "quantity": 1, "price_unit": abs(_num(lec["base"])), "tax_ids": [[6, 0, imp(21.0)]]}])
        vals = {"move_type": "in_refund" if abono else "in_invoice", "journal_id": diario(cid, True), "invoice_line_ids": lineas}
        if prov:
            vals["partner_id"] = prov["id"]
        if lec.get("numero"):
            vals["ref"] = lec["numero"]
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", lec.get("fecha") or ""):
            vals["invoice_date"] = lec["fecha"]
        mid = odoo.call("account.move", "create", [cid], vals_list=[vals], context={"default_move_type": vals["move_type"]})
        mid = mid[0] if isinstance(mid, list) else mid
        poner_pdf("account.move", mid, r["nombre"] or "factura.pdf", (carpeta / r["fichero"]).read_bytes(), [cid])
        try:
            vence_auto(mid)
        except Exception:
            pass
        with lock, con() as c:
            c.execute("UPDATE docs SET empresa=?, estado='en_odoo', odoo_model='account.move', odoo_id=? WHERE id=?", (cid, mid, did))
        if prov and re.search(r"atramentum", prov.get("name") or prov.get("display_name") or "", re.I):
            atramentum_auto(mid, prov["id"], r)
        elif prov and es_acreedor_auto(prov["id"]):
            pasar_acreedor(mid, prov.get("name") or "")

    def atramentum_auto(mid, pid, r):
        """Atramentum solo manda facturas (sin albarán): la factura (de Logipaper) se da por buena sola, vence a 30 días (giro)
        y el mismo PDF entra como ALBARÁN en Distriplus para cuadrar su pedido de compra y que almacén lo reciba."""
        try:
            with lock, con() as c:
                if not c.execute("SELECT 1 FROM prov_plazo WHERE partner_id=?", (pid,)).fetchone():
                    c.execute("INSERT INTO prov_plazo VALUES (?,?,?,?)", (pid, 30, "automático", time.time()))
            vence_auto(mid)
            ok_juan(mid, True)   # pasa a Mayte sin esperar el OK de Juan
            with lock, con() as c:
                c.execute("INSERT OR REPLACE INTO factura_marcas VALUES (?,?,?,?,?)",
                          (mid, "validada", "automático", time.time(), "Atramentum: validada sola (la factura hace de albarán)"))
            alta_doc(r["nombre"] or "Atramentum.pdf", (carpeta / r["fichero"]).read_bytes(), "albaran", 1, "automático")
        except Exception as e:
            print("[compras] atramentum", mid, e, flush=True)

    def ya_subido(datos, tipo=None):
        """Mismo PDF ya en la bandeja (no descartado): se compara el contenido, no el nombre.
        Con tipo: solo cuenta si se subió como ese tipo (la factura de Atramentum entra por correo como FACTURA y la tienda la sube como ALBARÁN para cuadrar el pedido)."""
        import hashlib
        h = hashlib.sha1(datos).hexdigest()
        with con() as c:
            rs = c.execute("SELECT id, nombre, fichero, subido, tipo FROM docs WHERE estado != 'descartado' AND subido > ?", (time.time() - 120 * 86400,)).fetchall()
        if tipo:
            rs = [r for r in rs if r["tipo"] == tipo]
        for r in rs:
            f = carpeta / r["fichero"]
            try:
                if f.exists() and f.stat().st_size == len(datos) and hashlib.sha1(f.read_bytes()).hexdigest() == h:
                    return dict(r)
            except Exception:
                pass
        return None

    def alta_doc(nombre, datos, tipo, empresa, usuario):
        """Da de alta un PDF en la bandeja de Compras (lo usa también el correo) y lo manda a leer."""
        rep = ya_subido(datos, tipo)
        if rep:   # el mismo PDF ya está en la bandeja (llegó por otro correo o se subió a mano): no se duplica
            return rep["id"]
        did = secrets.token_hex(8)
        (carpeta / f"{did}.pdf").write_bytes(datos)
        with lock, con() as c:
            c.execute("INSERT INTO docs (id, tipo, nombre, fichero, empresa, subido, usuario, estado, odoo_model, odoo_id, nota) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (did, tipo, nombre, f"{did}.pdf", empresa, time.time(), usuario, "pendiente", None, None, None))
        leer_en_segundo_plano(did)
        return did
    app.state.compras_alta = alta_doc

    @app.post("/api/compras/subir")
    async def subir(request: Request, tipo: str = Form(...), company: str = Form("all"), llegado: str = Form(""), archivos: list[UploadFile] = File(...)):
        """Sin elegir empresa: el albarán va a la empresa de su pedido y la factura a la que pone el PDF (se decide al cruzarla)."""
        u, cid, cids = una_empresa(request, company)
        cid = 1
        if tipo not in ("albaran", "factura"):
            raise HTTPException(400, "Tipo no válido")
        out = []
        for f in archivos:
            datos = await f.read()
            if not datos:
                continue
            ext = ".pdf"
            if not (f.filename or "").lower().endswith(".pdf") and not datos.startswith(b"%PDF"):
                ext = _tipo_foto(f.filename, datos) if tipo == "albaran" else None
                if not ext:
                    out.append({"nombre": f.filename, "error": "No es un PDF ni una foto (JPG/PNG)" if tipo == "albaran" else "No es un PDF"})
                    continue
            igual = ya_subido(datos, tipo)
            if igual:
                out.append({"nombre": f.filename, "error": f"Este PDF ya está subido ({igual['nombre']}, {time.strftime('%d/%m %H:%M', time.localtime(igual['subido']))}). No lo subo otra vez."})
                continue
            did = secrets.token_hex(8)
            fich = carpeta / f"{did}{ext}"
            fich.write_bytes(datos)
            item = {"id": did, "nombre": f.filename, "tipo": tipo}
            estado, model, oid = "pendiente", None, None
            if tipo == "factura" and not demo and False:  # ahora se crea tras leer el PDF (empresa según el CIF del destinatario)
                try:
                    jr = odoo.search_read("account.journal", [("type", "=", "purchase"), ("company_id", "=", cid)], ["id"], company_ids=[cid], limit=1)
                    att = odoo.call("ir.attachment", "create", [cid], vals_list=[{
                        "name": f.filename or "factura.pdf", "datas": base64.b64encode(datos).decode(), "mimetype": "application/pdf"}])
                    att = att[0] if isinstance(att, list) else att
                    act = odoo.call("account.journal", "create_document_from_attachment", [cid], ids=[jr[0]["id"]], attachment_ids=[att],
                                    context={"default_move_type": "in_invoice", "allowed_company_ids": [cid]})
                    oid = (act or {}).get("res_id")
                    if not oid:
                        dom = (act or {}).get("domain") or []
                        ids = next((d[2] for d in dom if isinstance(d, (list, tuple)) and d[0] == "id"), [])
                        oid = ids[0] if ids else None
                    model, estado = "account.move", "en_odoo"
                except Exception as e:
                    estado = "error"
                    item["error"] = f"No se pudo subir a Odoo: {e}"[:300]
            elif tipo == "factura" and demo:
                model, oid, estado = "account.move", 9001, "en_odoo"
            with lock, con() as c:
                c.execute("INSERT INTO docs (id, tipo, nombre, fichero, empresa, subido, usuario, estado, odoo_model, odoo_id, nota) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                          (did, tipo, f.filename, fich.name, cid, time.time(), u, estado, model, oid, item.get("error")))
                if tipo == "albaran" and llegado == "1":
                    c.execute("UPDATE docs SET llegado=1 WHERE id=?", (did,))
            item.update(estado=estado, odoo_id=oid)
            out.append(item)
            leer_en_segundo_plano(did)
        return out

    def solo_albaranes(u):
        """Almacén y tiendas: de los documentos subidos solo ven albaranes (nada de facturas de acreedores: leasing, bancos…)."""
        if es_admin(u):
            return False
        if getattr(app.state, "sin_facturas", lambda x: True)(u):
            return True
        return "facturacion" not in getattr(app.state, "modulos_de", lambda x: [])(u)

    @app.get("/api/compras/docs")
    def docs(request: Request, tipo: str = "", estado: str = "", company: str = "all"):
        u_, cids = ctx(request, company)
        q = "SELECT * FROM docs WHERE empresa IN (%s)" % ",".join("?" * len(cids))
        args = list(cids)
        if solo_albaranes(u_):
            q += " AND COALESCE(tipo, '') != 'factura'"
        if tipo:
            q += " AND tipo=?"; args.append(tipo)
        if estado:
            q += " AND estado=?"; args.append(estado)
        with con() as c:
            out = []
            for r in c.execute(q + " ORDER BY subido DESC LIMIT 200", args).fetchall():
                d = dict(r)
                d.pop("lectura", None)
                d["compra"] = json.loads(d["compra"]) if d.get("compra") else None
                out.append(d)
            return out

    @app.get("/api/compras/pdf/{did}")
    def pdf(did: str, request: Request):
        u_ = current_user(request)
        with con() as c:
            r = c.execute("SELECT fichero, nombre, tipo FROM docs WHERE id=?", (did,)).fetchone()
        # almacén no ve facturas, pero sí los albaranes / packing lists aunque se hayan leído como factura (Atramentum)
        es_alb = bool(r) and bool(re.search(r"packing|albar|delivery|entrega", r["nombre"] or "", re.I))
        if not r or (solo_albaranes(u_) and r["tipo"] == "factura" and not es_alb):
            raise HTTPException(404)
        return FileResponse(carpeta / r["fichero"], media_type=_mime(r["fichero"]), filename=r["nombre"],
                            content_disposition_type="inline")

    def leer_con_claude(datos, mime="application/pdf"):
        import os as _os
        import httpx as _hx
        cf = data_dir / "claude_clave.txt"
        k = re.findall(r"sk-ant-[A-Za-z0-9_\-]+", cf.read_text(errors="ignore")) if cf.exists() else []
        if not k:
            raise HTTPException(400, "Falta la clave de Claude en el NAS")
        pide = ("Lee este documento de proveedor (factura, albarán o confirmación de pedido) y devuelve SOLO un JSON con: "
                '{"tipo": "factura|albaran|pedido", "proveedor": "", "nif_proveedor": "", "cliente": "", "nif_cliente": "", "numero": "", "fecha": "AAAA-MM-DD", '
                '"lineas": [{"ref": "", "ean": "", "descripcion": "", "cantidad": 0, "precio": 0, "descuento": 0, "iva": 21, "importe": 0}], '
                '"base": 0, "iva_total": 0, "total": 0, "portes": 0}. Precios unitarios sin IVA y ya con el descuento de línea aplicado en "precio" '
                'solo si el documento no muestra el descuento aparte. "cliente"/"nif_cliente" es a quién va dirigido el documento (el comprador). '
                'En un abono o factura rectificativa los importes van en negativo. Números con punto decimal. No inventes nada: si un dato no está, déjalo vacío.')
        doc = ({"type": "image", "source": {"type": "base64", "media_type": mime, "data": base64.b64encode(datos).decode()}} if mime.startswith("image/")
               else {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": base64.b64encode(datos).decode()}})

        def pedir(texto, maxt):
            r = _hx.post(_os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com") + "/v1/messages", timeout=300, headers={
                "x-api-key": k[0], "anthropic-version": "2023-06-01", "content-type": "application/json"},
                json={"model": _os.environ.get("PANEL_MODEL", "claude-sonnet-5-5"), "max_tokens": maxt, "messages": [{"role": "user", "content": [doc, {"type": "text", "text": texto}]}]})
            if r.status_code != 200:
                raise HTTPException(502, f"Claude respondió {r.status_code}: {r.text[:200]}")
            txt = "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text")
            m = re.search(r"\{[\s\S]*\}", txt)
            return json.loads(m.group(0)) if m else None

        try:
            res = pedir(pide, 16000)
            if res:
                return res
        except HTTPException:
            raise
        except Exception:
            pass
        # facturas muy largas (Folder: muchos albaranes por factura): la factura manda, basta con la cabecera y los totales
        try:
            res = pedir("Es un documento largo. Devuelve SOLO un JSON con la cabecera y los totales, sin líneas: "
                        '{"tipo": "factura|albaran|pedido", "proveedor": "", "nif_proveedor": "", "cliente": "", "nif_cliente": "", "numero": "", "fecha": "AAAA-MM-DD", '
                        '"lineas": [], "base": 0, "iva_total": 0, "total": 0, "portes": 0, "albaranes": ["números de albarán que incluye"]}. Números con punto decimal. '
                        'Si hay varios tipos de IVA, suma las bases en "base". No inventes nada.', 4000)
            if res:
                res["solo_totales"] = True
                return res
        except HTTPException:
            raise
        except Exception as e:
            return {"error": f"No he podido leer el PDF: {str(e)[:200]}"}
        return {"error": "No he podido leer el PDF"}

    @app.post("/api/compras/docs/{did}/leer")
    def doc_leer(did: str, request: Request):
        """Lee el PDF con Claude y devuelve sus datos (proveedor, número, líneas…)."""
        current_user(request)
        with con() as c:
            r = c.execute("SELECT fichero FROM docs WHERE id=?", (did,)).fetchone()
        if not r:
            raise HTTPException(404)
        datos = leer_con_claude((carpeta / r["fichero"]).read_bytes(), _mime(r["fichero"]))
        with lock, con() as c:
            c.execute("UPDATE docs SET lectura=? WHERE id=?", (json.dumps(datos, ensure_ascii=False), did))
        return datos

    @app.post("/api/compras/docs/{did}/a_factura")
    def doc_a_factura(did: str, request: Request, company: str = "all"):
        """Un PDF subido como albarán que en realidad es una factura: lo manda a Odoo como factura en borrador."""
        u, cid, cids = una_empresa(request, company)
        with con() as c:
            r = c.execute("SELECT * FROM docs WHERE id=?", (did,)).fetchone()
        if not r:
            raise HTTPException(404)
        datos = (carpeta / r["fichero"]).read_bytes()

        def run():
            emp = r["empresa"] or cid
            att = odoo.call("ir.attachment", "create", [emp], vals_list=[{"name": r["nombre"], "datas": base64.b64encode(datos).decode(), "mimetype": "application/pdf"}])
            att = att[0] if isinstance(att, list) else att
            act = odoo.call("account.journal", "create_document_from_attachment", [emp], ids=[diario(emp, True)], attachment_ids=[att],
                                context={"default_move_type": "in_invoice", "allowed_company_ids": [emp]})
            oid = (act or {}).get("res_id")
            with lock, con() as c:
                c.execute("UPDATE docs SET tipo='factura', estado='en_odoo', odoo_model='account.move', odoo_id=? WHERE id=?", (oid, did))
            return {"ok": True, "factura_id": oid}
        return guard(run)

    @app.post("/api/compras/docs/{did}/adjuntar")
    async def doc_adjuntar(did: str, request: Request):
        """{move_ids:[...]}: adjunta el PDF subido a facturas que ya están en Odoo (p. ej. un PDF con varias facturas) y lo da por pasado."""
        u = current_user(request)
        b = await request.json()
        ids = [int(i) for i in b.get("move_ids") or []]
        with con() as c:
            r = c.execute("SELECT * FROM docs WHERE id=?", (did,)).fetchone()
        if not r or not ids:
            raise HTTPException(404)
        datos = base64.b64encode((carpeta / r["fichero"]).read_bytes()).decode()

        def run():
            ms = odoo.search_read("account.move", [("id", "in", ids)], ["company_id", "name", "ref"], [1, 2, 3, 4, 5])
            for m in ms:
                cid = m["company_id"][0]
                odoo.call("ir.attachment", "create", [cid], vals_list=[{"name": r["nombre"], "datas": datos, "mimetype": "application/pdf",
                                                                       "res_model": "account.move", "res_id": m["id"]}])
            with lock, con() as c:
                c.execute("UPDATE docs SET estado='en_odoo', odoo_model='account.move', odoo_id=?, nota=? WHERE id=?",
                          (ids[0], "Facturas: " + ", ".join(m.get("ref") or m["name"] for m in ms), did))
            return {"ok": True, "n": len(ms)}
        return guard(run)

    # ---------- PDF -> pedido de compra (y factura en borrador enlazada) ----------
    def _doc(did):
        with con() as c:
            r = c.execute("SELECT * FROM docs WHERE id=?", (did,)).fetchone()
        if not r:
            raise HTTPException(404, "Documento no encontrado")
        return r

    def _lectura(r, releer=False):
        if r["lectura"] and not releer and not json.loads(r["lectura"]).get("error"):
            return json.loads(r["lectura"])
        datos = leer_con_claude((carpeta / r["fichero"]).read_bytes(), _mime(r["fichero"]))
        if datos.get("error"):
            raise HTTPException(502, "No he podido leer el PDF: " + str(datos["error"])[:200])
        with lock, con() as c:
            c.execute("UPDATE docs SET lectura=? WHERE id=?", (json.dumps(datos, ensure_ascii=False), r["id"]))
        return datos

    def _num(v):
        try:
            return float(str(v).replace(",", ".")) if v not in (None, "") else 0.0
        except ValueError:
            return 0.0

    def _buscar_proveedor(lec, cids):
        nif = re.sub(r"[^A-Z0-9]", "", (lec.get("nif_proveedor") or "").upper())
        if nif.startswith("ES"):
            nif = nif[2:]
        nucleo = re.sub(r"\D", "", nif)  # sin la letra: a veces el PDF pone A y Odoo B (o al revés)
        F = ["display_name", "vat", "supplier_rank"]
        if len(nif) >= 8:
            ps = odoo.search_read("res.partner", [("vat", "ilike", nif), ("parent_id", "=", False)], F, company_ids=cids, limit=5)
            if not ps and len(nucleo) >= 7:
                ps = odoo.search_read("res.partner", [("vat", "ilike", nucleo), ("parent_id", "=", False)], F, company_ids=cids, limit=5)
            if ps:
                return sorted(ps, key=lambda p: -(p.get("supplier_rank") or 0))[0]
        nom = (lec.get("proveedor") or "").strip()
        palabras = [w for w in re.findall(r"[\wÁÉÍÓÚÑáéíóúñ]{4,}", nom) if w.upper() not in ("S.L.", "SLU", "S.A.", "SOCIEDAD", "LIMITADA")]
        if palabras:
            ps = odoo.search_read("res.partner", [("name", "ilike", palabras[0]), ("parent_id", "=", False)], F, company_ids=cids, limit=8)
            if len(ps) > 1 and len(palabras) > 1:  # afinar con la segunda palabra del nombre
                fino = [p for p in ps if palabras[1].lower() in p["display_name"].lower()]
                ps = fino or ps
            if len(ps) > 1:  # el que tenga CIF / sea proveedor
                fino = [p for p in ps if p.get("vat")] or [p for p in ps if p.get("supplier_rank")]
                ps = fino if len(fino) == 1 else ps
            if len(ps) == 1:
                return ps[0]
        return None

    # ---------- Cuadrar un albarán/factura con el pedido de compra abierto del proveedor ----------
    # Procedimiento de Juan: identificar cada línea (EAN > ref. interna/código proveedor > nombre), dejar el pedido
    # exactamente como el documento (cantidad, precio, dto.), añadir lo que falte, pasar lo que no viene a un pedido
    # "Pendiente de Pxxxxx", poner el nº del documento en la referencia del proveedor y confirmar. La entrada queda
    # en Recepciones para que almacén la compruebe. No se crean artículos nuevos desde aquí.
    _campos = {}

    def _iva_de(l):
        """IVA de una línea leída del PDF: si no viene, 21 %; si viene 0 (envíos sin IVA, exentos…), 0 de verdad."""
        v = l.get("iva")
        return 21.0 if v in (None, "") else _num(v)

    def _tiene_campo(model, campo, cid):
        if model not in _campos:
            _campos[model] = set(odoo.call(model, "fields_get", [cid], attributes=["type"]).keys())
        return campo in _campos[model]

    def _impuesto(cid, iva, cache={}):
        k = (cid, round(iva, 2))
        if k not in cache:
            ts = odoo.search_read("account.tax", [("type_tax_use", "=", "purchase"), ("amount", "=", iva), ("company_id", "=", cid), ("amount_type", "=", "percent")],
                                  ["name"], company_ids=[cid], order="sequence, id")
            pref = [t for t in ts if re.search(r"\bG\b|bienes", t["name"], re.I)] or [t for t in ts if not re.search(r"servic|invers|intra|import|ISP|exent|recargo", t["name"], re.I)] or ts
            cache[k] = pref[0]["id"] if pref else None
        return cache[k]

    def _ean13(base12):
        s = sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(base12))
        return base12 + str((10 - s % 10) % 10)

    # reglas de EAN por proveedor (partner_id): Dohe 8421938 + código 5 cifras; Poessa 843017 + código 6 cifras
    EAN_PROV = {7290: ("8421938", 5), 7140: ("843017", 6)}

    def _tokens(t):
        return set(w for w in re.findall(r"[a-z0-9]+", (t or "").lower()) if len(w) >= 2)

    def _casar_con_pedido(l, partner_id, cids, po_lines):
        """Primero contra lo pedido: si el EAN (o cualquiera de sus códigos de barras), nuestra referencia o el código del proveedor
        es el de un artículo del pedido, es ese artículo (aunque el EAN del documento sea otro: luego se le añade a su ficha)."""
        pids = list({pl["product_id"][0] for pl in po_lines if pl.get("product_id")})
        if not pids:
            return None
        ref = re.sub(r"^0+", "", str(l.get("ref") or "").strip()).lower()
        ean = re.sub(r"\D", "", str(l.get("ean") or "")).lstrip("0")
        pp = odoo.search_read("product.product", [("id", "in", pids)], ["display_name", "default_code", "barcode", "product_tmpl_id"], company_ids=cids)
        if not ref and len(ean) < 7:
            return _parecido_pedido(l, po_lines, pp)
        bcs = {}
        try:
            for b in odoo.search_read("product.barcode", [("product_id", "in", pids)], ["name", "product_id"], company_ids=cids):
                bcs.setdefault(b["product_id"][0], set()).add(re.sub(r"\D", "", b["name"] or "").lstrip("0"))
        except Exception:
            pass
        cods = {}
        if partner_id:
            for si in odoo.search_read("product.supplierinfo", [("partner_id", "=", partner_id), ("product_tmpl_id", "in", [x["product_tmpl_id"][0] for x in pp])],
                                       ["product_tmpl_id", "product_code"], company_ids=cids):
                if si.get("product_code"):
                    cods.setdefault(si["product_tmpl_id"][0], set()).add(re.sub(r"^0+", "", si["product_code"].strip()).lower())
        for x in pp:
            eans = {re.sub(r"\D", "", x.get("barcode") or "").lstrip("0")} | bcs.get(x["id"], set())
            if len(ean) >= 7 and ean in eans:
                return x["id"], x["display_name"], "lo pedido (EAN)"
        for x in pp:
            if ref and (ref == re.sub(r"^0+", "", (x.get("default_code") or "").strip()).lower() or ref in cods.get(x["product_tmpl_id"][0], set())):
                return x["id"], x["display_name"], "lo pedido (referencia)"
        # por la descripción: si lo que viene se parece claramente a un artículo del pedido, es ese (luego se le añaden sus códigos)
        hit = _parecido_pedido(l, po_lines, pp)
        if hit:
            return hit
        return None

    _VACIAS = {"de", "del", "la", "el", "los", "las", "con", "sin", "para", "y", "en", "a", "x", "ud", "uds", "unid", "unidades", "pack", "caja",
               "color", "punta", "tinta", "cartucho", "toner", "boligrafo", "bolig", "rotulador", "rotul", "marcador", "generico", "original", "compatible", "comp"}

    def _norm(t):
        t = (t or "").lower()
        for a, b in (("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"), ("ú", "u"), ("ñ", "n")):
            t = t.replace(a, b)
        return t

    def _tokens(t):
        t = re.sub(r"\[[^\]]*\]", " ", _norm(t))
        return {w for w in re.findall(r"[a-z0-9]+(?:/[a-z0-9]+)?", t) if len(w) >= 2 and w not in _VACIAS}

    def _cod(t):
        m = re.match(r"\s*\[([^\]]+)\]", t or "")
        return _norm(m.group(1)).strip() if m else ""

    def _compat(t):
        return bool(re.search(r"generic|compatib|\bcomp\b|\(p\)|\(u\)|\*\*\*", _norm(t)))

    COLORES = {"rojo": "rojo", "roja": "rojo", "red": "rojo", "verde": "verde", "green": "verde", "azul": "azul", "blue": "azul", "negro": "negro", "negra": "negro",
               "black": "negro", "amarillo": "amarillo", "yellow": "amarillo", "naranja": "naranja", "orange": "naranja", "rosa": "rosa", "pink": "rosa",
               "violeta": "violeta", "morado": "violeta", "lila": "violeta", "purple": "violeta", "blanco": "blanco", "white": "blanco", "gris": "gris", "grey": "gris",
               "marron": "marron", "marrón": "marron", "brown": "marron", "turquesa": "turquesa", "fucsia": "rosa", "burdeos": "rojo", "borgo": "rojo", "granate": "rojo",
               "plata": "plata", "oro": "oro", "dorado": "oro"}

    def _colores(t):
        ws = re.findall(r"[a-záéíóúñ]+", (t or "").lower())
        return {COLORES[w] for w in ws if w in COLORES}

    def _parecido_pedido(l, po_lines, pp=None):
        """Lo que viene se parece claramente a un artículo del pedido (palabras en común, modelo, código entre corchetes,
        original/compatible y cantidad): es ese artículo. Si hay duda entre dos, no se elige ninguno."""
        desc = l.get("descripcion") or ""
        if l.get("ref") and not _cod(desc):
            desc = f"[{l['ref']}] {desc}"
        d = _tokens(desc)
        if len(d) < 2:
            return None
        nombres = {x["id"]: x["display_name"] for x in (pp or [])}
        q = float(l.get("cantidad") or 0)
        cand = []
        for pl in po_lines:
            if not pl.get("product_id"):
                continue
            pid = pl["product_id"][0]
            n = nombres.get(pid) or pl["product_id"][1]
            t = _tokens(n) | _tokens(pl.get("name") or "")
            if not t:
                continue
            com = d & t
            sc = 2 * len(com) / (len(d) + len(t))
            if any(re.search(r"\d", w) and re.search(r"[a-z]", w) and len(w) >= 3 for w in com):
                sc += 0.35
            if any(w.isdigit() and len(w) >= 2 for w in com):
                sc += 0.15
            if _cod(desc) and _cod(desc) in (_cod(n), _cod(pl.get("name") or "")):
                sc += 1
            if _compat(desc) != _compat(n):
                sc -= 0.4
            if q and abs(float(pl.get("product_qty") or 0) - q) < 0.001:
                sc += 0.15
            cd, cn = _colores(desc), _colores(n + " " + (pl.get("name") or ""))
            if cd and cn and not (cd & cn):   # viene verde y lo pedido era rojo: no es lo mismo
                sc -= 1
            cand.append((sc, pid, n))
        cand.sort(key=lambda x: -x[0])
        if cand and cand[0][0] >= 0.6 and (len(cand) == 1 or cand[0][0] - cand[1][0] >= 0.15):
            return cand[0][1], cand[0][2], "lo pedido (por la descripción)"
        return None

    def _identificar(l, partner_id, cids, po_lines):
        """Devuelve (product_id, nombre, como) o (None, None, None)."""
        if po_lines:
            try:
                hit = _casar_con_pedido(l, partner_id, cids, po_lines)
                if hit:
                    return hit
            except Exception as e:
                print("[compras] casar con pedido:", e, flush=True)
        if l.get("odoo_id"):
            pp = odoo.search_read("product.product", [("id", "=", int(l["odoo_id"]))], ["display_name"], company_ids=cids, limit=1)
            if pp:
                return pp[0]["id"], pp[0]["display_name"], "web (revisar)"
        ref = str(l.get("ref") or "").strip()
        ean = re.sub(r"\D", "", str(l.get("ean") or ""))
        if not ean and partner_id in EAN_PROV and ref.isdigit():
            pre, n = EAN_PROV[partner_id]
            if len(ref) <= n:
                ean = _ean13(pre + ref.zfill(n))
        if len(ean) >= 8:
            pp = odoo.search_read("product.product", [("barcode", "=", ean)], ["display_name"], company_ids=cids, limit=1)
            if not pp:
                try:
                    pb = odoo.search_read("product.barcode", [("name", "=", ean)], ["product_id"], company_ids=cids, limit=1)
                    if pb and pb[0].get("product_id"):
                        pp = [{"id": pb[0]["product_id"][0], "display_name": pb[0]["product_id"][1]}]
                except Exception:
                    pass
            if pp:
                return pp[0]["id"], pp[0]["display_name"], "EAN"
        if ref:
            pp = odoo.search_read("product.product", [("default_code", "=ilike", ref)], ["display_name"], company_ids=cids, limit=2)
            if len(pp) == 1:
                return pp[0]["id"], pp[0]["display_name"], "referencia"
            if partner_id:
                si = odoo.search_read("product.supplierinfo", [("partner_id", "=", partner_id), ("product_code", "=", ref)], ["product_id", "product_tmpl_id"], company_ids=cids, limit=10)
                if len(si) > 1:   # el mismo código de proveedor en varios artículos (duplicados): el bueno es el de nuestra referencia y EAN
                    tm = odoo.search_read("product.template", [("id", "in", [x["product_tmpl_id"][0] for x in si]), ("active", "=", True)],
                                          ["default_code", "barcode", "qty_available"], company_ids=cids)
                    def nota_t(t):
                        return ((t.get("barcode") or "") == ean) * 100 + (bool(t.get("default_code")) and (t.get("default_code") or "").lstrip("0") != ref.lstrip("0")) * 10 \
                            + bool(t.get("barcode")) * 5 + ((t.get("qty_available") or 0) > 0)
                    if tm:
                        mejor_t = max(tm, key=nota_t)
                        si = [x for x in si if x["product_tmpl_id"][0] == mejor_t["id"]] or si
                if si:
                    if si[0].get("product_id"):
                        return si[0]["product_id"][0], si[0]["product_id"][1], "cód. proveedor"
                    pp = odoo.search_read("product.product", [("product_tmpl_id", "=", si[0]["product_tmpl_id"][0])], ["display_name"], company_ids=cids, limit=1)
                    if pp:
                        return pp[0]["id"], pp[0]["display_name"], "cód. proveedor"
        # contra las líneas del pedido: que estén todos los números de la descripción y alguna palabra
        desc = l.get("descripcion") or ""
        td = _tokens(desc + " " + ref)
        nums = {w for w in td if re.search(r"\d", w)}
        mejor, punt = None, 0
        for pl in po_lines:
            tp = _tokens(pl["name"] + " " + (pl["product_id"][1] if pl.get("product_id") else ""))
            if nums and not (nums & tp):
                continue
            comunes = len(td & tp)
            if comunes >= 2 and comunes > punt:
                mejor, punt = pl, comunes
        if mejor:
            return mejor["product_id"][0], mejor["product_id"][1], "nombre (revisar)"
        if len(desc) >= 6:
            pp = odoo.search_read("product.product", [("name", "=ilike", desc)], ["display_name"], company_ids=cids, limit=2)
            if len(pp) == 1:
                return pp[0]["id"], pp[0]["display_name"], "nombre"
        return None, None, None

    def _candidatos(l, cids, n=10):
        """Artículos de Odoo que se parecen a la línea (por números de modelo, referencia y palabras), para que la IA elija."""
        ref = str(l.get("ref") or "").strip()
        desc = l.get("descripcion") or ""
        td = _tokens(desc + " " + ref)
        claves = sorted({w for w in td if re.search(r"\d", w) and len(w) >= 3}, key=len, reverse=True)[:4]
        if ref and len(ref) >= 3:
            claves = [ref] + [c for c in claves if c != ref.lower()]
        marcas = [w for w in td if not re.search(r"\d", w) and len(w) >= 4][:3]
        vistos = {}
        for k in claves[:4]:
            dom = ["|", "|", ("name", "ilike", k), ("default_code", "ilike", k), ("barcode", "ilike", k)]
            for p in odoo.search_read("product.product", dom, ["display_name", "default_code", "barcode"], company_ids=cids, limit=25):
                vistos[p["id"]] = p
        if not vistos and marcas:
            dom = [("name", "ilike", marcas[0])] + ([("name", "ilike", marcas[1])] if len(marcas) > 1 else [])
            for p in odoo.search_read("product.product", dom, ["display_name", "default_code", "barcode"], company_ids=cids, limit=25):
                vistos[p["id"]] = p
        pun = sorted(vistos.values(), key=lambda p: -len(td & _tokens(p["display_name"] + " " + (p.get("default_code") or ""))))
        return [{"id": p["id"], "nombre": p["display_name"], "ref": p.get("default_code") or "", "ean": p.get("barcode") or ""} for p in pun[:n]]

    def investigar_faltan(did, info, cids):
        """Para las líneas sin identificar y sin EAN: candidatos de Odoo + web del fabricante (Claude). Guarda lo averiguado en la lectura
        (odoo_id si es un artículo que ya teníamos, EAN, nombre, foto) para que el cuadre pueda terminar sin duplicar artículos."""
        inv = getattr(app.state, "investigar_linea", None)
        if not inv:
            return 0
        r = _doc(did)
        lec = json.loads(r["lectura"] or "{}")
        ld = lec.get("lineas") or []
        L = info.get("lineas") or []
        # se vuelven a intentar las que fallaron (p. ej. sin saldo en la API de Claude)
        tareas = [i for i, l in enumerate(L) if i < len(ld) and not l.get("product_id") and len(re.sub(r"\D", "", l.get("ean") or "")) < 8
                  and (not ld[i].get("ia") or ld[i]["ia"].get("error"))]
        if not tareas:
            return 0
        prov = (info.get("proveedor") or {}).get("display_name") or lec.get("proveedor") or ""
        from concurrent.futures import ThreadPoolExecutor

        def uno(i):
            l = L[i]
            cand = _candidatos(l, cids)
            try:
                w = inv({k: l.get(k) for k in ("ref", "ean", "descripcion", "cantidad", "precio")}, prov, cand)
            except Exception as e:
                w = {"error": str(e)[:150]}
            w["candidatos"] = [c["id"] for c in cand]
            return i, w
        with ThreadPoolExecutor(3) as ex:
            res = list(ex.map(uno, tareas))
        for i, w in res:
            seguro = bool(w.get("seguro")) and not w.get("error")
            x = {k: w.get(k) for k in ("ean", "ref_fabricante", "marca", "nombre", "descripcion", "url_ficha", "foto_id", "nota", "error")}
            x["seguro"] = seguro
            ld[i]["ia"] = x
            oid = w.get("odoo_id")
            if seguro and oid and int(oid) in w["candidatos"]:
                ld[i]["odoo_id"] = int(oid)
            ean = re.sub(r"\D", "", str(w.get("ean") or ""))
            if seguro and len(ean) in (8, 12, 13, 14) and not re.sub(r"\D", "", str(ld[i].get("ean") or "")):
                ld[i]["ean"] = ean
        lec["lineas"] = ld
        with lock, con() as c:
            c.execute("UPDATE docs SET lectura=? WHERE id=?", (json.dumps(lec, ensure_ascii=False), did))
        return len(res)

    PACK_RE = re.compile(r"\b(EXPOSITOR(?:ES)?|EXP\.?|CUBO|CAJA|CJ\.?|PACK|ESTUCHE|BLISTER|DISPLAY|EXPO)\s*(?:DE\s*)?(\d{1,4})\b", re.I)

    def pack_de(desc):
        m = PACK_RE.search(desc or "")
        if not m:
            return None
        n = int(m.group(2))
        return (n, m.group(1).rstrip(".").upper()) if n > 1 else None

    def unidades_pack(l, pl):
        """Si el documento va por expositores/cajas y el pedido por unidades: (cantidad×n, precio÷n) cuando cuadra con lo pedido."""
        pk = pack_de(l.get("descripcion"))
        if not pk or not pl:
            return None
        n, que = pk
        q, p = _num(l.get("cantidad")), _num(l.get("precio"))
        pq, pp = pl.get("product_qty") or 0, pl.get("price_unit") or 0
        if q <= 0:
            return None
        if abs(q * n - pq) < 0.01 or (pp and abs(p / n - pp) / pp < 0.3 and abs(q - pq) > 0.01):
            return {"cantidad": round(q * n, 4), "precio": round(p / n, 5), "nota": f"{q:g} {que.lower()} × {n} = {q * n:g} unidades a {p / n:.4f} €"}
        return None

    def _pedidos_abiertos(partner_id, cids):
        return odoo.search_read("purchase.order", [("partner_id", "child_of", partner_id), ("state", "in", ["draft", "sent", "to approve"])],
                                ["name", "date_order", "amount_untaxed", "origin", "company_id", "partner_ref"], company_ids=cids, order="id asc")

    def _lineas_pedido(po_id, cids):
        return odoo.search_read("purchase.order.line", [("order_id", "=", po_id), ("display_type", "=", False)],
                                ["product_id", "name", "product_qty", "price_unit", "discount", "price_subtotal"], company_ids=cids)

    def analizar(r, cids, releer=False, pedido=0, partner_id=0):
        """Cruza el documento con los pedidos del proveedor (solo consulta)."""
        lec = _lectura(r, bool(releer))
        num = (lec.get("numero") or "").strip()
        info = {"doc": {"id": r["id"], "nombre": r["nombre"]},
                "lectura": {k: lec.get(k) for k in ("tipo", "proveedor", "nif_proveedor", "numero", "fecha", "base", "iva_total", "total", "portes")}}
        if r["compra"]:
            info["compra"] = json.loads(r["compra"]); return info
        if num:
            ya = odoo.search_read("purchase.order", [("partner_ref", "=ilike", num), ("state", "in", ["purchase", "done"])], ["name"], company_ids=cids, limit=1)
            if ya:
                info["ya_cuadrado"] = ya[0]["name"]
                return info
        prov = None
        if partner_id:
            pp = odoo.search_read("res.partner", [("id", "=", int(partner_id))], ["display_name", "vat"], company_ids=cids)
            prov = pp[0] if pp else None
        prov = prov or _buscar_proveedor(lec, cids)
        info["proveedor"] = prov
        if not prov:
            return info
        abiertos = _pedidos_abiertos(prov["id"], cids)
        if r["tipo"] == "factura":
            # una factura que llega antes que el material: también se cruza con los pedidos ya lanzados que aún no han llegado
            abiertos = abiertos + odoo.search_read("purchase.order", [("partner_id", "child_of", prov["id"]), ("state", "=", "purchase"), ("receipt_status", "=", "pending"),
                                                                     ("invoice_status", "!=", "invoiced")],
                                                   ["name", "date_order", "amount_untaxed", "origin", "company_id", "partner_ref", "state"], company_ids=cids, order="id asc")
        info["pedidos_abiertos"] = [{"id": p["id"], "name": p["name"], "fecha": (p["date_order"] or "")[:10], "base": p["amount_untaxed"],
                                     "origen": p.get("origin") or "", "empresa": p["company_id"][1]} for p in abiertos]
        info["confirmados"] = [p["name"] for p in odoo.search_read("purchase.order", [("partner_id", "child_of", prov["id"]), ("state", "=", "purchase"),
                                                                                       ("receipt_status", "in", ["pending", "partial"])], ["name"], company_ids=cids, limit=5)]
        # pedido elegido: el indicado o el que más líneas casa
        lineas_doc = lec.get("lineas") or []
        cand = [p for p in abiertos if not pedido or p["id"] == pedido]
        mejor = None
        for p in cand:
            pls = _lineas_pedido(p["id"], cids)
            ids = {pl["product_id"][0] for pl in pls if pl.get("product_id")}
            res = []
            for l in lineas_doc:
                pid, nom, como = _identificar(l, prov["id"], cids, pls)
                res.append((l, pid, nom, como))
            score = sum(1 for x in res if x[1] in ids)
            if mejor is None or score > mejor[0]:
                mejor = (score, p, pls, res)
        # ¿es de un pedido ya confirmado que está esperando mercancía? (no se crea otro pedido)
        conf = odoo.search_read("purchase.order", [("partner_id", "child_of", prov["id"]), ("state", "in", ["purchase", "done"]),
                                                   "|", ("receipt_status", "in", ["pending", "partial"]), ("invoice_status", "=", "to invoice")],
                                ["name", "picking_ids"], company_ids=cids, limit=8, order="id desc")
        for p in (conf if r["tipo"] != "factura" else []):
            pls_c = _lineas_pedido(p["id"], cids)
            ids_c = {pl["product_id"][0] for pl in pls_c if pl.get("product_id")}
            res_c = [(l,) + _identificar(l, prov["id"], cids, pls_c) for l in lineas_doc]
            sc = sum(1 for x in res_c if x[1] in ids_c)
            if sc and (mejor is None or sc > mejor[0]):
                if sc < len(lineas_doc):   # el albarán trae cosas que no están en ese pedido: no se da por cuadrado solo
                    if sc * 2 < len(lineas_doc):
                        continue   # coincide alguna línea suelta (artículos que se piden siempre): no es de ese pedido
                    info["confirmado_parcial"] = {"id": p["id"], "name": p["name"], "coinciden": sc, "lineas_doc": len(lineas_doc)}
                    continue
                pk = odoo.search_read("stock.picking", [("id", "in", p["picking_ids"]), ("state", "not in", ["done", "cancel"])], ["name"], company_ids=cids) if p["picking_ids"] else []
                info["confirmado"] = {"id": p["id"], "name": p["name"], "recepciones": [x["name"] for x in pk], "coinciden": sc, "lineas_doc": len(lineas_doc)}
        if mejor is None:  # sin pedido abierto: identificar igualmente para crear uno con lo identificado
            res = [(l,) + _identificar(l, prov["id"], cids, []) for l in lineas_doc]
            mejor = (0, None, [], res)
        _, po, pls, res = mejor
        usados, out = set(), []
        for l, pid, nom, como in res:
            pl = next((x for x in pls if x.get("product_id") and x["product_id"][0] == pid and x["id"] not in usados), None)
            if pl:
                usados.add(pl["id"])
            # siempre en unidades: «EXPOSITOR 16», «CUBO 40», «PACK 8», «CAJA 100»… se pasa a unidades si cuadra con lo pedido
            cv = unidades_pack(l, pl)
            if cv:
                l = dict(l, cantidad=cv["cantidad"], precio=cv["precio"], _conv=cv["nota"])
            elif pack_de(l.get("descripcion")) and not pl:
                l = dict(l, _conv=f"⚠️ va por {pack_de(l.get('descripcion'))[1].lower()} de {pack_de(l.get('descripcion'))[0]} unidades: revisa las unidades a mano")
            out.append({"conversion": l.get("_conv") or "", "ref": str(l.get("ref") or ""), "ean": str(l.get("ean") or ""), "descripcion": l.get("descripcion") or "",
                        "cantidad": _num(l.get("cantidad")), "precio": _num(l.get("precio")), "descuento": _num(l.get("descuento")),
                        "iva": _iva_de(l), "product_id": pid, "producto": nom, "como": como, "ia": l.get("ia"),
                        "po_line": pl["id"] if pl else None, "pedido_cant": pl["product_qty"] if pl else None,
                        "pedido_precio": pl["price_unit"] if pl else None, "pedido_dto": pl.get("discount") if pl else None})
        # líneas sin identificar frente a lo pedido que no ha casado: si la ref del proveedor sale en el nombre del artículo,
        # o coincide la cantidad y el precio neto (con descuento) se parece, es ese artículo
        for o in out:
            if o["product_id"]:
                continue
            libres = [x for x in pls if x.get("product_id") and x["id"] not in usados]
            if not libres:
                break
            ref = re.sub(r"^0+", "", o["ref"] or "")
            neto = o["precio"] * (1 - (o["descuento"] or 0) / 100)
            def _pn(x):
                return (x["price_unit"] or 0) * (1 - (x.get("discount") or 0) / 100)
            pl = next((x for x in libres if len(ref) >= 4 and re.search(r"(?<!\d)0*" + re.escape(ref) + r"(?!\d)", x["product_id"][1] or "")), None)
            if not pl:
                cs = [x for x in libres if abs((x["product_qty"] or 0) - o["cantidad"]) < 0.001 and neto and _pn(x) and abs(_pn(x) - neto) / neto <= 0.15]
                pl = cs[0] if len(cs) == 1 else None
            if pl:
                usados.add(pl["id"])
                o.update(product_id=pl["product_id"][0], producto=pl["product_id"][1], como="lo pedido (misma cantidad y precio)",
                         po_line=pl["id"], pedido_cant=pl["product_qty"], pedido_precio=pl["price_unit"], pedido_dto=pl.get("discount"))
        info["pedido"] = {"id": po["id"], "name": po["name"], "origen": po.get("origin") or "", "empresa": po["company_id"][0],
                          "lanzado": po.get("state") == "purchase"} if po else None
        info["lineas"] = out
        try:
            margenes(out)
        except Exception as e:
            print("[compras] margen:", e, flush=True)
        info["no_vienen"] = [{"id": x["id"], "producto": x["product_id"][1] if x.get("product_id") else x["name"], "cantidad": x["product_qty"],
                              "precio": x["price_unit"]} for x in pls if x["id"] not in usados]
        return info

    MARGEN_MIN = 30.0

    def margenes(lineas):
        """Beneficio de cada línea: PVP del artículo (sin IVA) frente al precio de compra del documento. Aviso si baja del 30 %,
        salvo artículos del catálogo de Folder (ahí manda el PVP de Folder)."""
        pids = list({l["product_id"] for l in lineas if l.get("product_id")})
        if not pids:
            return
        pp = {x["id"]: x for x in odoo.search_read("product.product", [("id", "in", pids)], ["list_price", "product_tmpl_id", "type"], [1])}
        tms = list({x["product_tmpl_id"][0] for x in pp.values()})
        fol = {s["product_tmpl_id"][0] for s in odoo.search_read("product.supplierinfo", [("product_tmpl_id", "in", tms), ("partner_id", "=", 7007)],
                                                                 ["product_tmpl_id"], TODAS)}
        for l in lineas:
            x = pp.get(l.get("product_id"))
            coste = _num(l.get("precio")) * (1 - _num(l.get("descuento")) / 100)
            if not x or coste <= 0 or x.get("type") == "service":
                continue
            pvp = x.get("list_price") or 0
            l["pvp"] = round(pvp, 2)
            l["margen"] = round((pvp - coste) / coste * 100, 1) if pvp else None
            l["cat_folder"] = x["product_tmpl_id"][0] in fol
            l["margen_bajo"] = (l["margen"] is None or l["margen"] < MARGEN_MIN) and not l["cat_folder"]
            l["pvp_minimo"] = round(coste * (1 + MARGEN_MIN / 100), 2)

    def completar_codigos(lineas, partner_id):
        hechos = []
        for l in lineas:
            if not l.get("product_id") or l.get("crear"):
                continue
            pid = int(l["product_id"])
            ean = re.sub(r"\D", "", str(l.get("ean") or ""))
            if len(ean) in (8, 12, 13, 14):
                x = odoo.search_read("product.product", [("id", "=", pid)], ["barcode", "product_tmpl_id", "display_name"], company_ids=TODAS)
                if not x:
                    continue
                x = x[0]
                mios = {re.sub(r"\D", "", x.get("barcode") or "").lstrip("0")}
                otros = odoo.search_read("product.barcode", [("name", "in", [ean, ean.lstrip("0"), ean.zfill(13)])], ["product_id"], company_ids=TODAS)
                mios |= {ean.lstrip("0") for b in otros if b.get("product_id") and b["product_id"][0] == pid}
                if ean.lstrip("0") not in mios:
                    ajeno = [b for b in otros if b.get("product_id") and b["product_id"][0] != pid] or \
                        odoo.search_read("product.product", [("barcode", "in", [ean, ean.lstrip("0"), ean.zfill(13)]), ("id", "!=", pid)], ["display_name"], company_ids=TODAS, limit=1)
                    if ajeno:
                        nom = ajeno[0]["product_id"][1] if "product_id" in ajeno[0] else ajeno[0]["display_name"]
                        hechos.append(f"⚠️ El código de barras {ean} ya lo tiene otro artículo ({nom}): revisa si están duplicados")
                    elif not x.get("barcode"):
                        odoo.call("product.product", "write", TODAS, ids=[pid], vals={"barcode": ean})
                        hechos.append(f"Código de barras {ean} puesto a {x['display_name']}")
                    else:
                        odoo.call("product.barcode", "create", TODAS, vals_list=[{"name": ean, "product_id": pid, "product_tmpl_id": x["product_tmpl_id"][0]}])
                        hechos.append(f"Código de barras {ean} añadido a {x['display_name']} (ya tenía {x['barcode']})")
            ref = str(l.get("ref") or "").strip()
            if ref and partner_id:
                tm = odoo.search_read("product.product", [("id", "=", pid)], ["product_tmpl_id"], company_ids=TODAS)
                if tm:
                    tid = tm[0]["product_tmpl_id"][0]
                    si = odoo.search_read("product.supplierinfo", [("partner_id", "=", partner_id), ("product_tmpl_id", "=", tid)], ["product_code"], company_ids=TODAS)
                    if si and not any((s.get("product_code") or "").strip() for s in si):
                        odoo.call("product.supplierinfo", "write", TODAS, ids=[si[0]["id"]], vals={"product_code": ref})
        return hechos

    def aplicar_cuadre(r, cids, u, partner_id, po_id, lineas, no_vienen="pendiente"):
        """Deja el pedido igual que el documento, crea lo nuevo con EAN, pasa lo que no viene a pendiente, confirma y enlaza la factura."""
        did = r["id"]
        lec = json.loads(r["lectura"]) if r["lectura"] else {}
        avisos = []
        # artículos nuevos: solo si traen EAN y ese EAN no existe en Odoo (así no se duplica nada)
        creados = []
        for l in lineas:
            if l.get("product_id") or not l.get("crear"):
                continue
            ia = l.get("ia") or {}
            # EAN: el del documento o, si no trae, el que encontró la búsqueda en la web del fabricante
            ean = re.sub(r"\D", "", str(l.get("ean") or "")) or (re.sub(r"\D", "", str(ia.get("ean") or "")) if ia.get("seguro") else "")
            if len(ean) >= 8:
                ya = odoo.search_read("product.product", [("barcode", "=", ean)], ["display_name"], company_ids=TODAS, limit=1)
                if ya:
                    l["product_id"], l["producto"] = ya[0]["id"], ya[0]["display_name"]
                    continue
            elif l.get("ref") and partner_id:
                # sin EAN: que no exista ya con ese código de proveedor (así no se duplica)
                si = odoo.search_read("product.supplierinfo", [("partner_id", "=", partner_id), ("product_code", "=", l["ref"])], ["product_tmpl_id"], company_ids=TODAS, limit=1)
                pp = odoo.search_read("product.product", [("product_tmpl_id", "=", si[0]["product_tmpl_id"][0])], ["display_name"], company_ids=TODAS, limit=1) if si else []
                if pp:
                    l["product_id"], l["producto"] = pp[0]["id"], pp[0]["display_name"]
                    continue
            nombre = (ia.get("nombre") if ia.get("seguro") and ia.get("nombre") else "") or l.get("descripcion") or l.get("ref") or "Artículo nuevo"
            vals = {"name": nombre[:120], "purchase_ok": True, "sale_ok": True,
                    "type": "consu", "standard_price": round(_num(l.get("precio")) * (1 - _num(l.get("descuento")) / 100), 4),
                    "seller_ids": [[0, 0, {"partner_id": partner_id, "product_code": l.get("ref") or False, "price": _num(l.get("precio")),
                                           "discount": _num(l.get("descuento")), "company_id": 1}]]}
            if len(ean) >= 8:
                vals["barcode"] = ean
            if _tiene_campo("product.product", "is_storable", 1):
                vals["is_storable"] = True
            cod = (ia.get("ref_fabricante") if ia.get("seguro") else "") or l.get("ref")
            if cod and not odoo.search_read("product.product", [("default_code", "=", cod)], ["id"], company_ids=TODAS, limit=1):
                vals["default_code"] = cod
            if ia.get("seguro") and ia.get("descripcion"):
                vals["description_sale"] = ia["descripcion"][:300]
            # que las tiendas lo puedan vender en el TPV y se sepa de qué proveedor es
            if _tiene_campo("product.product", "available_in_pos", 1):
                vals["available_in_pos"] = True
            if _tiene_campo("product.product", "x_studio_proveedor", 1):
                try:
                    vals["x_studio_proveedor"] = odoo.search_read("res.partner", [("id", "=", partner_id)], ["name"], company_ids=TODAS)[0]["name"][:60]
                except Exception:
                    pass
            pid = odoo.call("product.product", "create", [1], vals_list=[vals])
            l["product_id"] = pid[0] if isinstance(pid, list) else pid
            l["producto"] = vals["name"]
            fd = getattr(app.state, "fichas_fotos", None)
            if ia.get("seguro") and ia.get("foto_id") and fd and (fd / ia["foto_id"]).exists():
                try:
                    tm = odoo.search_read("product.product", [("id", "=", l["product_id"])], ["product_tmpl_id"], company_ids=[1])[0]["product_tmpl_id"][0]
                    odoo.call("product.template", "write", [1], ids=[tm], vals={"image_1920": base64.b64encode((fd / ia["foto_id"]).read_bytes()).decode()})
                except Exception as e:
                    avisos.append(f"Foto de {vals['name']}: {str(e)[:80]}")
            creados.append(vals["name"] + ("" if len(ean) >= 8 else " (sin EAN)"))
        # artículos que ya teníamos pero el documento trae otro código de barras o código de proveedor: se añaden a SU ficha (no se crea otro)
        try:
            avisos += completar_codigos(lineas, partner_id)
        except Exception as e:
            print("[compras] completar códigos:", e, flush=True)
        if po_id:
            po = odoo.search_read("purchase.order", [("id", "=", po_id)], ["name", "state", "company_id", "picking_type_id", "origin", "receipt_status"], company_ids=cids)
            lanzado_ok = bool(po) and r["tipo"] == "factura" and po[0]["state"] == "purchase" and po[0].get("receipt_status") == "pending"
            if not po or (po[0]["state"] not in ("draft", "sent", "to approve") and not lanzado_ok):
                raise HTTPException(400, "El pedido ya no está abierto: vuelve a abrir el documento")
            po = po[0]
            cid = po["company_id"][0]
        else:
            cid = 1 if 1 in cids else r["empresa"]
            nuevo = odoo.call("purchase.order", "create", cids, vals_list=[{"partner_id": partner_id, "company_id": cid}])
            nuevo = nuevo[0] if isinstance(nuevo, list) else nuevo
            po = odoo.search_read("purchase.order", [("id", "=", nuevo)], ["name", "state", "company_id", "picking_type_id", "origin"], company_ids=cids)[0]
        ftax = "tax_ids" if _tiene_campo("purchase.order.line", "tax_ids", cid) else "taxes_id"
        pls = {x["id"]: x for x in odoo.search_read("purchase.order.line", [("order_id", "=", po["id"]), ("display_type", "=", False)],
                                                     ["product_id", "name", "product_qty", "price_unit", "discount", ftax, "product_uom_id" if _tiene_campo("purchase.order.line", "product_uom_id", cid) else "product_uom"], company_ids=cids)}
        uom_f = "product_uom_id" if _tiene_campo("purchase.order.line", "product_uom_id", cid) else "product_uom"
        # artículos elegidos a mano que ya estaban en el pedido: usar esa línea
        usados = {int(l["po_line"]) for l in lineas if l.get("po_line")}
        for l in lineas:
            if not l.get("po_line"):
                x = next((k for k, x in pls.items() if k not in usados and x.get("product_id") and x["product_id"][0] == int(l["product_id"])), None)
                if x:
                    l["po_line"] = x; usados.add(x)
        # 1) lo que no viene -> pedido "Pendiente de Pxxxxx" (antes de quitarlo del original)
        sobran = [x for k, x in pls.items() if k not in usados]
        pendiente = None
        if sobran and no_vienen != "cancelar":
            vals = {"partner_id": partner_id, "company_id": cid, "origin": f"Pendiente de {po['name']}",
                    "order_line": [[0, 0, {"product_id": x["product_id"][0], "name": x["name"], "product_qty": x["product_qty"], "price_unit": x["price_unit"],
                                           "discount": x.get("discount") or 0, ftax: [[6, 0, x.get(ftax) or []]],
                                           uom_f: (x.get(uom_f) or [False])[0]}] for x in sobran if x.get("product_id")]}
            if po.get("picking_type_id"):
                vals["picking_type_id"] = po["picking_type_id"][0]
            # si ya hay un «Pendiente de» en borrador de este pedido (doble clic, o se cuadra dos veces), no se crea otro:
            # se le añade solo lo que aún no lleva
            ya_p = odoo.search_read("purchase.order", [("origin", "=", vals["origin"]), ("partner_id", "=", partner_id), ("state", "=", "draft")],
                                    ["id", "name", "order_line"], company_ids=cids, limit=1)
            if ya_p:
                tiene = {l["product_id"][0] for l in odoo.search_read("purchase.order.line", [("order_id", "=", ya_p[0]["id"])], ["product_id"], company_ids=cids)
                         if l.get("product_id")}
                nuevas_l = [c for c in vals["order_line"] if c[2]["product_id"] not in tiene]
                if nuevas_l:
                    odoo.call("purchase.order", "write", cids, ids=[ya_p[0]["id"]], vals={"order_line": nuevas_l})
                pendiente = ya_p[0]["name"]
            else:
                pn = odoo.call("purchase.order", "create", cids, vals_list=[vals])
                pn = pn[0] if isinstance(pn, list) else pn
                pendiente = odoo.search_read("purchase.order", [("id", "=", pn)], ["name"], company_ids=cids)[0]["name"]
        # para el informe: qué cambia respecto al pedido y qué pasa a pendiente
        cambios = []
        for l in lineas:
            x = pls.get(int(l["po_line"])) if l.get("po_line") else None
            if not x:
                continue
            ca, cn, pa, pn_ = x["product_qty"], _num(l["cantidad"]), x["price_unit"], _num(l["precio"])
            if abs(ca - cn) > 0.0001 or abs(pa - pn_) > 0.00005 or abs((x.get("discount") or 0) - _num(l.get("descuento"))) > 0.001:
                cambios.append({"articulo": x["product_id"][1] if x.get("product_id") else x["name"], "cant_antes": ca, "cant": cn,
                                "precio_antes": pa, "precio": pn_, "dto_antes": x.get("discount") or 0, "dto": _num(l.get("descuento"))})
        a_pendiente = [{"articulo": x["product_id"][1] if x.get("product_id") else x["name"], "cant": x["product_qty"]} for x in sobran]
        # 2) dejar el pedido igual que el documento
        cmds = [[2, x["id"]] for x in sobran]
        t = _impuesto(cid, 21.0)
        nuevas = []
        for l in lineas:
            v = {"product_qty": _num(l["cantidad"]), "price_unit": _num(l["precio"]), "discount": _num(l.get("descuento"))}
            if l.get("po_line") and int(l["po_line"]) in pls:
                cmds.append([1, int(l["po_line"]), v])
            else:
                iv = _iva_de(l)
                ti = (_impuesto(cid, iv) or t) if iv else None
                v.update({"product_id": int(l["product_id"]), ftax: [[6, 0, [ti] if ti else []]]})
                cmds.append([0, 0, v]); nuevas.append(l.get("producto") or l.get("descripcion"))
        num = (lec.get("numero") or "").strip() or (r["nombre"] or "")
        odoo.call("purchase.order", "write", cids, ids=[po["id"]], vals={"order_line": cmds, "partner_ref": num})
        # 3) que la base cuadre al céntimo con el documento (ajuste del 4º decimal del precio)
        base_doc = _num(lec.get("base")) - _num(lec.get("portes"))
        pod = odoo.search_read("purchase.order", [("id", "=", po["id"])], ["amount_untaxed", "amount_tax", "amount_total"], company_ids=cids)[0]
        dif = round(base_doc - pod["amount_untaxed"], 2) if base_doc > 0 else 0
        if dif and abs(dif) <= 0.03:
            ls = odoo.search_read("purchase.order.line", [("order_id", "=", po["id"]), ("display_type", "=", False)], ["product_qty", "price_unit", "discount"], company_ids=cids)
            ls = [x for x in ls if x["product_qty"]]
            if ls:
                x = max(ls, key=lambda x: x["product_qty"])
                f = x["product_qty"] * (1 - (x.get("discount") or 0) / 100)
                odoo.call("purchase.order.line", "write", cids, ids=[x["id"]], vals={"price_unit": round(x["price_unit"] + dif / f, 4)})
                pod = odoo.search_read("purchase.order", [("id", "=", po["id"])], ["amount_untaxed", "amount_tax", "amount_total"], company_ids=cids)[0]
        if base_doc > 0 and abs(pod["amount_untaxed"] - base_doc) > 0.005:
            avisos.append(f"La base del pedido ({pod['amount_untaxed']:.2f} €) no cuadra con la del documento ({base_doc:.2f} €)")
        if _num(lec.get("iva_total")) and abs(pod["amount_tax"] - _num(lec["iva_total"])) > 0.005:
            avisos.append(f"IVA: Odoo {pod['amount_tax']:.2f} € / documento {_num(lec['iva_total']):.2f} €")
        if _num(lec.get("portes")):
            avisos.append(f"El documento lleva {_num(lec['portes']):.2f} € de portes: no se han metido en el pedido")
        # 4) confirmar: crea la entrada para almacén
        if odoo.search_read("purchase.order", [("id", "=", po["id"])], ["state"], company_ids=cids)[0]["state"] in ("draft", "sent", "to approve"):
            odoo.call("purchase.order", "button_confirm", cids, ids=[po["id"]])
        pod = odoo.search_read("purchase.order", [("id", "=", po["id"])], ["name", "state", "picking_ids", "amount_untaxed", "amount_total"], company_ids=cids)[0]
        picks = odoo.search_read("stock.picking", [("id", "in", pod["picking_ids"]), ("state", "not in", ["done", "cancel"])], ["name"], company_ids=cids) if pod["picking_ids"] else []
        poner_pdf("purchase.order", po["id"], r["nombre"] or "documento.pdf", (carpeta / r["fichero"]).read_bytes(), cids)
        # 5) fichas: línea de proveedor con precio, dto. y código; coste si está a 0
        for l in lineas:
            try:
                tm = odoo.search_read("product.product", [("id", "=", int(l["product_id"]))], ["product_tmpl_id"], company_ids=cids)[0]["product_tmpl_id"][0]
                sv = {"price": _num(l["precio"]), "discount": _num(l.get("descuento"))}
                if l.get("ref"):
                    sv["product_code"] = l["ref"]
                si = odoo.search_read("product.supplierinfo", [("partner_id", "=", partner_id), ("product_tmpl_id", "=", tm), ("company_id", "in", [cid, False])], ["id"], company_ids=cids, limit=1)
                if si:
                    odoo.call("product.supplierinfo", "write", cids, ids=[si[0]["id"]], vals=sv)
                else:
                    odoo.call("product.supplierinfo", "create", cids, vals_list=[dict(sv, partner_id=partner_id, product_tmpl_id=tm, company_id=cid)])
                neto = round(_num(l["precio"]) * (1 - _num(l.get("descuento")) / 100), 4)
                for c in (1, 4, 5):
                    if c in cids:
                        cp = odoo.search_read("product.product", [("id", "=", int(l["product_id"]))], ["standard_price"], company_ids=[c])
                        if cp and not cp[0]["standard_price"]:
                            odoo.call("product.product", "write", [c], ids=[int(l["product_id"])], vals={"standard_price": neto})
            except Exception as e:
                avisos.append(f"Ficha de {l.get('producto')}: {str(e)[:120]}")
        if creados:
            avisos.append(f"{len(creados)} artículos nuevos creados: revisad su precio de venta y completad las fichas (botón 📷 Fichas)")
        try:   # beneficio mínimo del 30 % (salvo catálogo Folder): aviso y nota en el pedido
            margenes(lineas)
            bajos = [l for l in lineas if l.get("margen_bajo") and l.get("product_id") and not l.get("saltar")]
            if bajos:
                txt = "; ".join(f"{(l.get('producto') or l.get('descripcion') or '')[:45]} (compra {_num(l.get('precio')):.2f} €, PVP {l.get('pvp') or 0:.2f} €, "
                                f"{l.get('margen') if l.get('margen') is not None else '—'} %, mínimo {l.get('pvp_minimo') or 0:.2f} €)" for l in bajos[:15])
                avisos.append("⚠️ Margen por debajo del 30 %: " + txt)
                try:
                    odoo.call("purchase.order", "message_post", [pod.get("company_id", [1])[0] if isinstance(pod.get("company_id"), list) else 1], ids=[po["id"]],
                              message_type="comment", subtype_xmlid="mail.mt_note", body="⚠️ Margen por debajo del 30 %: " + txt)
                except Exception:
                    pass
        except Exception as e:
            print("[compras] margen:", e, flush=True)
        res = {"pedido": pod["name"], "pedido_id": po["id"], "estado": pod["state"], "recepciones": [p["name"] for p in picks], "creados": creados,
               "pendiente": pendiente, "base": pod["amount_untaxed"], "total": pod["amount_total"], "anadidas": nuevas,
               "cambios": cambios, "a_pendiente": a_pendiente, "proveedor": odoo.search_read("res.partner", [("id", "=", partner_id)], ["name"], company_ids=cids)[0]["name"],
               "documento": (lec.get("numero") or r["nombre"] or ""),
               "avisos": avisos, "por": u, "cuando": time.time()}
        if r["odoo_model"] == "account.move" and r["odoo_id"]:
            try:
                en = enlazar_factura(r["odoo_id"], po["id"], u)
                res["factura"] = f"Factura enlazada con {en['pedido']} y pasada a Mayte"
                # la ha cuadrado Juan: no hace falta otro OK, pasa directa a contabilidad
                with lock, con() as c:
                    c.execute("INSERT OR REPLACE INTO factura_marcas VALUES (?,?,?,?,?)", (r["odoo_id"], "validada", u, time.time(), json.dumps({"pedido_ids": [po["id"]], "cuadre": did})))
                ok_juan(r["odoo_id"])
            except Exception as e:
                res["avisos"].append(f"No se pudo enlazar la factura con el pedido: {str(e)[:150]}")
        with lock, con() as c:
            c.execute("UPDATE docs SET compra=? WHERE id=?", (json.dumps(res, ensure_ascii=False), did))
        return res

    def sumar_a_confirmado(did, po_id, partner_id):
        """El albarán es de un pedido ya lanzado pero trae más cosas: se añaden al pedido (salen en su misma entrada) y se ajustan
        cantidades/precios de lo que coincide. Solo si todas las líneas están identificadas con seguridad (EAN, referencia o código de proveedor)."""
        r = _doc(did)
        lec = json.loads(r["lectura"] or "{}")
        pls = _lineas_pedido(po_id, TODAS)
        po = odoo.search_read("purchase.order", [("id", "=", po_id)], ["name", "company_id", "picking_ids"], company_ids=TODAS)[0]
        c = [po["company_id"][0]]
        anad, camb = [], []
        for l in lec.get("lineas") or []:
            pid, nom, como = _identificar(l, partner_id, TODAS, pls)
            if not pid or "revisar" in (como or ""):
                return False
            q, pr, dto = _num(l.get("cantidad")), _num(l.get("precio")), _num(l.get("descuento"))
            pl = next((x for x in pls if x.get("product_id") and x["product_id"][0] == pid), None)
            if pl:
                v = {}
                if q > pl["product_qty"]:
                    v["product_qty"] = q
                if pr and abs(pr - pl["price_unit"]) > 0.0001:
                    v["price_unit"] = pr
                if v:
                    odoo.call("purchase.order.line", "write", c, ids=[pl["id"]], vals=v)
                    camb.append(nom)
            else:
                odoo.call("purchase.order.line", "create", c, vals_list=[{"order_id": po_id, "product_id": pid, "product_qty": q or 1,
                                                                          "price_unit": pr, "discount": dto}])
                anad.append(nom)
        pk = odoo.search_read("stock.picking", [("purchase_id", "=", po_id), ("state", "not in", ["done", "cancel"])], ["name"], company_ids=TODAS)
        comp = {"pedido": po["name"], "pedido_id": po_id, "recepciones": [x["name"] for x in pk], "ya_estaba": True, "auto": True,
                "anadidas": anad, "cambios": [{"articulo": x} for x in camb]}
        if lec.get("numero"):
            try:
                odoo.call("purchase.order", "write", c, ids=[po_id], vals={"partner_ref": lec["numero"]})
            except Exception:
                pass
        with lock, con() as cx:
            cx.execute("UPDATE docs SET compra=?, nota=NULL WHERE id=?", (json.dumps(comp, ensure_ascii=False), did))
        return True

    def recibir_albaran(did, cantidades=None):
        """El albarán del proveedor valida la entrada: lo que trae entra en stock en la empresa del pedido (sea cual sea).
        Lo que el pedido tenía y no viene queda pendiente en otra entrada. El albarán queda esperando su factura."""
        r = _doc(did)
        if r["tipo"] != "albaran" or not r["compra"] or r["recepcion"]:
            return None
        comp = json.loads(r["compra"])
        po_id = comp.get("pedido_id")
        if not po_id:
            return None
        po = odoo.search_read("purchase.order", [("id", "=", po_id)], ["name", "company_id", "partner_id"], company_ids=TODAS)
        if not po:
            return None
        po = po[0]
        c1 = [po["company_id"][0]]
        pks = odoo.search_read("stock.picking", [("purchase_id", "=", po_id), ("picking_type_code", "=", "incoming"), ("state", "not in", ["done", "cancel"])],
                               ["name", "move_ids"], company_ids=c1, order="id")
        if not pks:
            return None
        # cuánto trae el albarán de cada artículo
        if cantidades is None:
            lec = json.loads(r["lectura"] or "{}")
            pls = _lineas_pedido(po_id, c1)
            cantidades = {}
            for l in lec.get("lineas") or []:
                pid, _n, como = _identificar(l, po["partner_id"][0], TODAS, pls)
                if pid:
                    cantidades[pid] = cantidades.get(pid, 0) + _num(l.get("cantidad"))
        if not cantidades:
            raise HTTPException(400, "No sé qué artículos trae el albarán: recíbelo a mano en Recepciones")
        resto = dict(cantidades)
        pk = pks[0]
        mvs = odoo.search_read("stock.move", [("id", "in", pk["move_ids"]), ("state", "not in", ["cancel", "done"])], ["product_id", "product_uom_qty"], company_ids=c1)
        hay = False
        lineas_rec = []
        for m in mvs:
            pid = m["product_id"][0]
            q = round(min(m["product_uom_qty"], max(resto.get(pid, 0), 0)), 4)
            resto[pid] = resto.get(pid, 0) - q
            odoo.call("stock.move", "write", c1, ids=[m["id"]], vals={"quantity": q, "picked": q > 0})
            hay = hay or q > 0
            lineas_rec.append({"articulo": m["product_id"][1], "pedido": m["product_uom_qty"], "recibido": q})
        if not hay:
            raise HTTPException(400, "Lo que trae el albarán no está en la entrada del pedido: recíbelo a mano en Recepciones")
        num = (json.loads(r["lectura"] or "{}").get("numero") or "").strip()
        if num:
            try:
                odoo.call("stock.picking", "write", c1, ids=[pk["id"]], vals={"origin": f"{po['name']} · Albarán {num}"})
            except Exception:
                pass
        res = odoo.call("stock.picking", "button_validate", c1, ids=[pk["id"]])
        pendiente = False
        if isinstance(res, dict) and res.get("res_model") == "stock.backorder.confirmation":
            wctx = dict(res.get("context") or {}, allowed_company_ids=c1)
            w = odoo.call("stock.backorder.confirmation", "create", None, vals_list=[{}], context=wctx)
            w = w[0] if isinstance(w, list) else w
            odoo.call("stock.backorder.confirmation", "process", None, ids=[w], context=wctx)
            pendiente = True
        elif isinstance(res, dict) and res.get("res_model"):
            raise HTTPException(400, f"Odoo pide confirmar algo más ({res.get('name')}): termínalo en Recepciones")
        try:
            poner_pdf("stock.picking", pk["id"], r["nombre"] or "albaran.pdf", (carpeta / r["fichero"]).read_bytes(), c1)
        except Exception:
            pass
        rec = {"picking": pk["name"], "picking_id": pk["id"], "por": "con el albarán", "cuando": time.time(), "albaran": num, "lineas": lineas_rec,
               "queda_pendiente": pendiente, "cancelado": False, "servir": [], "servir_pedidos": [], "faltas": [], "auto": True}
        with lock, con() as c:
            c.execute("UPDATE docs SET recepcion=?, empresa=?, nota=NULL WHERE id=?", (json.dumps(rec, ensure_ascii=False), c1[0], did))
        return rec

    def recibir_seguro(did):
        try:
            recibir_albaran(did)
        except Exception as e:
            with lock, con() as c:
                c.execute("UPDATE docs SET nota=? WHERE id=?", (f"Cuadrado, pero no se pudo dar entrada solo: {getattr(e, 'detail', None) or str(e)[:150]}. Valídala en la pestaña Recepciones"[:300], did))

    def para_almacen(did):
        """NORMA: subir un albarán nunca da entrada. Se cuadra el pedido con él y la recepción queda «albarán contrastado» para que
        almacén cuente lo que llega y pulse Recibir."""
        try:
            cp = json.loads(_doc(did)["compra"] or "{}")
            pk = odoo.search_read("stock.picking", [("purchase_id", "=", cp.get("pedido_id")), ("state", "in", ["assigned", "confirmed", "waiting"])], ["name"],
                                  company_ids=TODAS) if cp.get("pedido_id") else []
            # sin ✅: almacén lo leía como «ya recibido». Aún NO está recibido: falta que lo cuenten y pulsen Recibir
            t = (f"⏳ SIN RECIBIR · falta contar el material y pulsar Recibir en {', '.join(x['name'] for x in pk)} (ya está cruzado con el pedido {cp.get('pedido')})"
                 if pk else f"Cruzado con el pedido {cp.get('pedido')}")
        except Exception:
            t = "⏳ SIN RECIBIR · falta contar el material y pulsar Recibir en Recepciones"
        with lock, con() as c:
            c.execute("UPDATE docs SET nota=? WHERE id=?", (t[:300], did))

    def tras_cuadrar(did, llegado=None):
        """Mercancía ya aquí (el albarán vino en la caja): se da entrada con lo que dice el albarán y se cierra el ciclo.
        Si llegará después: el pedido queda contrastado y almacén lo recibe al contar lo que llegue."""
        if llegado is None:
            with con() as c:
                r = c.execute("SELECT llegado FROM docs WHERE id=?", (did,)).fetchone()
            llegado = bool(r and r["llegado"])
        if llegado:
            recibir_seguro(did)
        else:
            para_almacen(did)

    def auto_cuadrar(did):
        """Al subir un albarán o factura: se cruza solo con compras. Si todo está identificado (o es nuevo con EAN) y la base cuadra,
        deja el pedido igual que el documento, mete lo nuevo, pasa lo que no llega a pendiente y saca la entrada para almacén.
        Si algo no cuadra, lo deja en la bandeja diciendo qué falta."""
        def nota(t):
            with lock, con() as c:
                c.execute("UPDATE docs SET nota=? WHERE id=?", (t[:300], did))
        try:
            r = _doc(did)
            if r["compra"] or r["estado"] == "descartado":
                return
            info = analizar(r, TODAS)
            if info.get("compra"):
                return
            if info.get("ya_cuadrado"):
                po = odoo.search_read("purchase.order", [("name", "=", info["ya_cuadrado"])], ["picking_ids"], company_ids=TODAS, limit=1)
                comp = {"pedido": info["ya_cuadrado"], "pedido_id": po[0]["id"] if po else None, "ya_estaba": True}
                if po and r["odoo_model"] == "account.move" and r["odoo_id"]:
                    try:
                        enlazar_factura(r["odoo_id"], po[0]["id"], "automático")
                    except Exception:
                        pass
                # ese pedido ya estaba contrastado con su albarán: NO se da entrada sola (en almacén se cuenta lo que llega y se pulsa Recibir)
                pend = odoo.search_read("stock.picking", [("purchase_id", "=", comp["pedido_id"]), ("state", "in", ["assigned", "confirmed", "waiting"])],
                                        ["name"], company_ids=TODAS) if comp["pedido_id"] else []
                aviso = (f"NO HACE FALTA: el pedido {info['ya_cuadrado']} ya tiene su albarán contrastado. Ve a Recepciones → {pend[0]['name']}, cuenta lo que ha llegado y pulsa Recibir"
                         if pend else f"YA RECIBIDO: el pedido {info['ya_cuadrado']} ya se recibió. No hace falta este albarán")
                with lock, con() as c:
                    c.execute("UPDATE docs SET compra=?, nota=? WHERE id=?", (json.dumps(comp, ensure_ascii=False), aviso if r["tipo"] == "albaran" else None, did))
                return
            if not info.get("proveedor"):
                return nota("No encuentro el proveedor en Odoo: pulsa Cuadrar y elígelo")
            # NORMA: si el pedido de ese proveedor ya tiene su albarán contrastado (lo hizo compras antes de que llegara), no se vuelve a cuadrar:
            # en almacén solo se comprueba lo que ha llegado. Este albarán (la foto) se queda aparte con el aviso.
            if r["tipo"] == "albaran":
                with con() as c:
                    ya_doc = {}
                    for d in c.execute("SELECT id, compra FROM docs WHERE compra IS NOT NULL AND id != ? AND estado != 'descartado'", (did,)).fetchall():
                        try:
                            ya_doc[json.loads(d["compra"]).get("pedido_id")] = d["id"]
                        except Exception:
                            pass
                pend = odoo.search_read("stock.picking", [("picking_type_code", "=", "incoming"), ("partner_id", "child_of", info["proveedor"]["id"]),
                                                          "|", ("state", "in", ["assigned", "confirmed", "waiting"]),
                                                          "&", ("state", "=", "done"), ("date_done", ">=", str(dt.date.today() - dt.timedelta(days=2)))],
                                        ["name", "state", "purchase_id"], company_ids=TODAS)
                # solo si ESTE albarán es de ese pedido (Folder manda varios albaranes seguidos de pedidos distintos)
                de_este = {x.get("id") for x in (info.get("pedido"), info.get("confirmado"), info.get("confirmado_parcial")) if x}
                ya = [p for p in pend if p.get("purchase_id") and p["purchase_id"][0] in ya_doc and p["purchase_id"][0] in de_este]
                if ya:
                    p = ya[0]
                    if p["state"] == "done":
                        return nota(f"YA RECIBIDO: el pedido {p['purchase_id'][1]} ya se recibió ({p['name']}). No hace falta este albarán: si quieres, enlázalo o descártalo")
                    return nota(f"NO HACE FALTA: el pedido {p['purchase_id'][1]} ya tiene su albarán contrastado. Ve a Recepciones → {p['name']}, comprueba lo que ha llegado y pulsa Recibir. Este puedes descartarlo")
            if not info.get("confirmado") and info.get("confirmado_parcial"):
                cp = info["confirmado_parcial"]
                try:   # no se crea otro pedido: lo que trae el albarán y no estaba se añade a ese pedido ya lanzado
                    hecho = sumar_a_confirmado(did, cp["id"], info["proveedor"]["id"])
                    if hecho:
                        if r["tipo"] == "albaran":
                            tras_cuadrar(did)
                        return
                except Exception as e:
                    return nota(f"Es del pedido {cp['name']} pero no pude añadirle lo que falta: {str(e)[:120]}. Pulsa Cuadrar")
                return nota(f"Parece del pedido ya confirmado {cp['name']}, pero solo coinciden {cp['coinciden']} de {cp['lineas_doc']} líneas. Pulsa Cuadrar")
            if info.get("confirmado"):
                cf = info["confirmado"]
                comp = {"pedido": cf["name"], "pedido_id": cf["id"], "recepciones": cf["recepciones"], "ya_estaba": True, "auto": True}
                if r["odoo_model"] == "account.move" and r["odoo_id"]:
                    try:
                        enlazar_factura(r["odoo_id"], cf["id"], "automático")
                    except Exception as e:
                        comp["aviso"] = str(e)[:150]
                with lock, con() as c:
                    c.execute("UPDATE docs SET compra=?, nota=NULL WHERE id=?", (json.dumps(comp, ensure_ascii=False), did))
                if r["tipo"] == "albaran":
                    tras_cuadrar(did)
                return
            if r["tipo"] == "factura" and not info.get("pedido"):
                # una factura sin pedido abierto no crea pedidos ni entradas sola: se cruza con sus albaranes, se valida o es un gasto.
                # Si es de un pedido abierto (lo normal en almacén), sigue como un albarán: se cuadra sola y almacén solo cuenta.
                with lock, con() as c:
                    c.execute("UPDATE docs SET nota=NULL WHERE id=?", (did,))
                return
            L = info.get("lineas") or []
            if not L:
                return nota("No he sacado líneas del PDF: pulsa Cuadrar para revisarlo")
            if any(not l.get("product_id") and len(re.sub(r"\D", "", l.get("ean") or "")) < 8 and (not l.get("ia") or (l.get("ia") or {}).get("error")) for l in L):
                nota("Buscando en Odoo y en la web del fabricante los artículos que no conozco…")
                if investigar_faltan(did, info, TODAS):
                    info = analizar(_doc(did), TODAS, pedido=(info.get("pedido") or {}).get("id") or 0, partner_id=info["proveedor"]["id"])
                    L = info.get("lineas") or []
            dudosas = [l for l in L if l.get("product_id") and "revisar" in (l.get("como") or "")]
            if dudosas:   # identificado solo por parecido: que lo mire una persona antes de meter stock en un artículo que no es
                return nota(f"{len(dudosas)} línea(s) identificadas solo por el nombre (" + "; ".join((x.get("descripcion") or "")[:30] for x in dudosas[:3])
                            + "). Pulsa Cuadrar y comprueba que el artículo es el mismo (referencia / EAN)")
            # nunca se crea un artículo solo: lo que no está en el pedido ni se reconoce lo decide una persona
            # (si es uno que ya tenemos con otro código, se elige y se le añade el código; si es nuevo, «es nuevo, crearlo»)
            faltan = [l.get("descripcion") or l.get("ref") or "?" for l in L if not l.get("product_id")]
            if faltan:
                return nota(f"⚠️ {len(faltan)} línea(s) que no están en el pedido ni las reconozco: " + "; ".join(x[:40] for x in faltan[:4])
                            + ". Pulsa Cuadrar: si es un artículo que ya tenemos, elígelo con «buscar» (se le añade este código); si es nuevo, «es nuevo, crearlo»")
            if any("credit balance" in str((l.get("ia") or {}).get("error") or "") for l in L):
                return nota("Se ha acabado el saldo de la API de Claude: no puedo buscar los artículos en la web. Recargad el saldo y pulsad 🤖 Terminar automático")
            if faltan:
                return nota(f"Falta identificar {len(faltan)} línea(s): " + "; ".join(x[:40] for x in faltan[:4]) + ". Pulsa Cuadrar")
            lec = json.loads(_doc(did)["lectura"] or "{}")
            base_doc = _num(lec.get("base")) - _num(lec.get("portes"))
            base = sum(round(_num(l["cantidad"]) * _num(l["precio"]) * (1 - _num(l.get("descuento")) / 100), 2) for l in L)
            if base_doc and abs(base - base_doc) > max(0.05, base_doc * 0.01):
                return nota(f"Las líneas suman {base:.2f} € y el documento dice {base_doc:.2f} €: pulsa Cuadrar y revísalo")
            res = aplicar_cuadre(_doc(did), TODAS, "automático", info["proveedor"]["id"], (info.get("pedido") or {}).get("id") or 0, L)
            with lock, con() as c:
                c.execute("UPDATE docs SET nota=NULL WHERE id=?", (did,))
            if r["tipo"] == "albaran":
                tras_cuadrar(did)
        except Exception as e:
            nota(f"No se pudo cuadrar solo: {str(e)[:200]}. Pulsa Cuadrar")

    @app.post("/api/compras/docs/{did}/proveedor_nuevo")
    def proveedor_nuevo(did: str, request: Request):
        """El proveedor del PDF no existe en Odoo: se crea con su nombre y CIF, se pone en la factura y se vuelve a cuadrar."""
        u, cids = ctx(request, "all")
        r = _doc(did)
        lec = json.loads(r["lectura"] or "{}")
        nombre = (lec.get("proveedor") or "").strip()
        if not nombre:
            raise HTTPException(400, "El PDF no trae el nombre del proveedor")

        def run():
            nif = re.sub(r"[^A-Z0-9]", "", (lec.get("nif_proveedor") or "").upper())
            if nif and not nif[:2].isalpha():
                nif = "ES" + nif
            ya = _buscar_proveedor(lec, TODAS)
            if ya:
                pid = ya["id"]
            else:
                vals = {"name": nombre, "is_company": True, "supplier_rank": 1}
                if nif:
                    vals["vat"] = nif
                try:
                    pid = odoo.call("res.partner", "create", TODAS, vals_list=[vals])
                except Exception:
                    vals.pop("vat", None)
                    vals["comment"] = f"CIF según factura: {lec.get('nif_proveedor')}"
                    pid = odoo.call("res.partner", "create", TODAS, vals_list=[vals])
                pid = pid[0] if isinstance(pid, list) else pid
            if r["odoo_model"] == "account.move" and r["odoo_id"]:
                st = odoo.search_read("account.move", [("id", "=", r["odoo_id"])], ["state"], company_ids=TODAS)
                if st and st[0]["state"] == "draft":
                    odoo.call("account.move", "write", TODAS, ids=[r["odoo_id"]], vals={"partner_id": pid})
            with lock, con() as c:
                c.execute("UPDATE docs SET nota=NULL WHERE id=?", (did,))
            threading.Thread(target=auto_cuadrar, args=(did,), daemon=True).start()
            return {"ok": True, "partner_id": pid, "nombre": nombre}
        return guard(run)

    @app.post("/api/compras/docs/{did}/cuadrar")
    async def doc_cuadrar(did: str, request: Request, releer: int = 0, pedido: int = 0):
        """Lee el documento y lo cruza con el pedido abierto del proveedor. Solo consulta, no cambia nada."""
        u, cids = ctx(request, "all")
        cids = TODAS
        r = _doc(did)
        b = {}
        try:
            b = await request.json()
        except Exception:
            pass

        return guard(lambda: analizar(r, cids, bool(releer), pedido, int(b.get("partner_id") or 0)))

    @app.post("/api/compras/docs/{did}/cuadrar/aplicar")
    async def doc_cuadrar_aplicar(did: str, request: Request):
        u, cids = ctx(request, "all")
        cids = TODAS
        b = await request.json()
        r = _doc(did)
        if r["compra"]:
            raise HTTPException(400, "Este documento ya está cuadrado: " + json.loads(r["compra"]).get("pedido", ""))
        partner_id = int(b.get("partner_id") or 0)
        po_id = int(b.get("pedido_id") or 0)
        lineas = [l for l in (b.get("lineas") or []) if (l.get("product_id") or l.get("crear")) and _num(l.get("cantidad")) > 0 and not l.get("saltar")]
        if not partner_id or not lineas:
            raise HTTPException(400, "Falta el proveedor o no hay líneas identificadas")

        nv = "cancelar" if b.get("no_vienen") == "cancelar" else "pendiente"

        def run():
            res = aplicar_cuadre(r, TODAS, u, partner_id, po_id, lineas, nv)
            if r["tipo"] == "albaran":
                lleg = bool(b.get("llegado")) if b.get("llegado") is not None else bool(r["llegado"] if "llegado" in r.keys() else 0)
                tras_cuadrar(did, lleg)
                res["recibido"] = lleg
                res["avisos"].append("Cuadrado y recibido: mercancía dentro, ciclo cerrado" if lleg else
                                     "Cuadrado. La entrada la hace almacén en Recepciones cuando cuente lo que ha llegado")
            return res
        return guard(run)

    @app.delete("/api/compras/docs/{did}")
    def borrar_doc(did: str, request: Request):
        current_user(request)
        with lock, con() as c:
            c.execute("UPDATE docs SET estado='descartado' WHERE id=?", (did,))
        return {"ok": True}

    # ---------- recepciones (albaranes) ----------
    @app.post("/api/compras/recepciones/{pid}/cancelar")
    def recepcion_cancelar(pid: int, request: Request):
        """La entrada no va a llegar: se cancela en Odoo (solo si no está hecha). El pedido de compra se queda."""
        u, _ = ctx(request, "all")

        def run():
            pk = odoo.search_read("stock.picking", [("id", "=", pid), ("picking_type_code", "=", "incoming")], ["name", "state", "company_id", "purchase_id"], company_ids=TODAS)
            if not pk:
                raise HTTPException(404, "No encuentro esa entrada")
            pk = pk[0]
            if pk["state"] in ("done", "cancel"):
                raise HTTPException(400, f"{pk['name']} ya está {'recibida' if pk['state'] == 'done' else 'cancelada'}")
            c1 = [pk["company_id"][0]]
            odoo.call("stock.picking", "action_cancel", c1, ids=[pid])
            try:
                odoo.call("stock.picking", "message_post", c1, ids=[pid], body=f"Cancelada desde el Panel Folder (no va a llegar) — {u}")
            except Exception:
                pass
            return {"ok": True, "ref": pk["name"]}
        return guard(run)

    @app.get("/api/compras/recepciones")
    def recepciones(request: Request, company: str = "all"):
        _, cids = ctx(request, company)

        def run():
            pk = odoo.search_read("stock.picking", [("picking_type_code", "=", "incoming"), ("state", "in", ["assigned", "confirmed", "waiting"])],
                                  ["name", "partner_id", "origin", "scheduled_date", "backorder_id", "company_id", "purchase_id", "move_ids"],
                                  company_ids=cids, order="scheduled_date asc", limit=200)
            mids = [m for p in pk for m in p.get("move_ids", [])]
            mv = odoo.search_read("stock.move", [("id", "in", mids)], ["picking_id", "product_id", "product_uom_qty", "quantity", "purchase_line_id"],
                                  company_ids=cids) if mids else []
            lines = {}
            for m in mv:
                lines.setdefault(m["picking_id"][0], []).append({"move_id": m["id"], "producto": m["product_id"][1], "product_id": m["product_id"][0],
                                                                 "pedido": m["product_uom_qty"]})
            hoy = dt.date.today()
            docs_po = {}
            with con() as c:
                for d in c.execute("SELECT id, nombre, compra, tipo FROM docs WHERE compra IS NOT NULL").fetchall():
                    try:
                        cp = json.loads(d["compra"])
                        docs_po[cp.get("pedido_id")] = {"id": d["id"], "nombre": d["nombre"], "de_factura": d["tipo"] == "factura" and not cp.get("ya_estaba")}
                    except Exception:
                        pass
            out = []
            propias = ("DISTRIPLUS", "LOGIPAPER", "INGRAF", "FERMASA")
            # un pedido lanzado desde el Panel AC / tablero y cuadrado luego con la factura sigue siendo un pedido normal: almacén lo recibe
            pos_ids = [pid for pid in {(p.get("purchase_id") or [0])[0] for p in pk} if (docs_po.get(pid) or {}).get("de_factura")]
            if pos_ids:
                for x in odoo.search_read("purchase.order", [("id", "in", pos_ids)], ["origin"], company_ids=cids):
                    o = (x.get("origin") or "")
                    if o.startswith(("AC Panel", "Pendiente de", "Tablero")) or " — S" in o:
                        docs_po[x["id"]]["de_factura"] = False
            for p in pk:
                # solo entradas de proveedor: con pedido de compra, que no sea entre nuestras empresas ni un pedido hecho desde una factura de gasto
                po_ = (p.get("purchase_id") or [0])[0]
                if not po_ or any(x in ((p.get("partner_id") or [0, ""])[1] or "").upper() for x in propias) or (docs_po.get(po_) or {}).get("de_factura"):
                    continue
                fecha = (p.get("scheduled_date") or "")[:10]
                dias = (hoy - dt.date.fromisoformat(fecha)).days if fecha else 0
                out.append({"id": p["id"], "ref": p["name"], "proveedor": (p.get("partner_id") or [0, "—"])[1],
                            "partner_id": (p.get("partner_id") or [0])[0], "origen": p.get("origin") or "",
                            "pedido": (p.get("purchase_id") or [0, ""])[1], "fecha": fecha, "dias": dias,
                            "pendiente_de": (p.get("backorder_id") or [0, ""])[1], "empresa": p["company_id"][1],
                            "lineas": lines.get(p["id"], []), "doc": docs_po.get((p.get("purchase_id") or [0])[0])})
            return out
        return guard(run)

    @app.get("/compras/informe/{did}")
    def informe(did: str, request: Request):
        """Informe del albarán para almacén: qué se ha cuadrado y cambiado en el pedido, qué se ha recibido,
        qué queda pendiente y qué tareas quedan por hacer. Se puede imprimir."""
        from fastapi.responses import HTMLResponse
        from html import escape as e
        _, cids = ctx(request, "all")
        with con() as c:
            r = c.execute("SELECT * FROM docs WHERE id=?", (did,)).fetchone()
        if not r:
            raise HTTPException(404, "No encuentro el documento")
        r = dict(r)
        lec = json.loads(r["lectura"]) if r.get("lectura") else {}
        comp = json.loads(r["compra"]) if r.get("compra") else {}
        rec = json.loads(r["recepcion"]) if r.get("recepcion") else {}
        n = lambda v: (f"{v:.2f}".rstrip("0").rstrip(".") if isinstance(v, (int, float)) else e(str(v)))
        eu = lambda v: f"{(v or 0):,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")
        eu4 = lambda v: f"{(v or 0):.4f}".rstrip("0").rstrip(".").replace(".", ",") + " €"
        fecha = lambda t: time.strftime("%d/%m/%Y %H:%M", time.localtime(t)) if t else ""
        tareas, hechas = [], []
        # estado real de la entrada en Odoo
        pendientes_rec = []
        try:
            if comp.get("recepciones"):
                for p in odoo.search_read("stock.picking", [("name", "in", comp["recepciones"])], ["name", "state"], company_ids=cids):
                    if p["state"] not in ("done", "cancel"):
                        pendientes_rec.append(p["name"])
            if comp.get("pedido_id"):
                for p in odoo.search_read("stock.picking", [("purchase_id", "=", comp["pedido_id"]), ("state", "not in", ["done", "cancel"])], ["name"], company_ids=cids):
                    if p["name"] not in pendientes_rec:
                        pendientes_rec.append(p["name"])
        except Exception:
            pass
        if not comp:
            tareas.append("Cuadrar el albarán con el pedido de compra (Bandeja → ⇄ Cuadrar con pedido).")
        else:
            hechas.append(f"Albarán cuadrado con el pedido {e(comp.get('pedido', ''))} ({fecha(comp.get('cuando'))}{', ' + e(comp.get('por', '')) if comp.get('por') else ''}).")
        if rec:
            hechas.append(f"Material recibido en Odoo: entrada {e(rec.get('picking', ''))} ({fecha(rec.get('cuando'))}, {e(rec.get('por', ''))}).")
        if pendientes_rec:
            tareas.append(f"Recibir el material en la pestaña Recepciones: {e(', '.join(pendientes_rec))}" + (" (es lo que quedó pendiente de este pedido)." if rec else "."))
        elif comp and not rec:
            hechas.append("La entrada de este pedido ya está recibida en Odoo.")
        if comp.get("pendiente"):
            tareas.append(f"Lo que no ha venido sigue pedido al proveedor en {e(comp['pendiente'])} (borrador): revisad en Compras si se reclama o se lanza.")
        if comp.get("creados"):
            tareas.append(f"Revisar el precio de venta y completar la ficha de {len(comp['creados'])} artículo(s) nuevo(s) (botón 📷 Fichas).")
        if rec.get("servir"):
            tareas.append(f"Servir {len(rec['servir'])} línea(s) que esperaban este material (Panel AC).")
        for a in comp.get("avisos") or []:
            if "artículos nuevos" not in a:
                tareas.append("Revisar: " + e(a))
        filas = lambda cab, ls: f"<table><thead><tr>{''.join(f'<th>{h}</th>' for h in cab)}</tr></thead><tbody>{''.join(ls)}</tbody></table>"
        sec = []
        if comp.get("cambios"):
            ls = []
            for x in comp["cambios"]:
                ca = "" if abs(x["cant_antes"] - x["cant"]) < 0.0001 else f"{n(x['cant_antes'])} → <b>{n(x['cant'])}</b>"
                pr = "" if abs(x["precio_antes"] - x["precio"]) < 0.00005 else f"{eu4(x['precio_antes'])} → <b>{eu4(x['precio'])}</b>"
                dt_ = "" if abs((x.get("dto_antes") or 0) - (x.get("dto") or 0)) < 0.001 else f"{n(x.get('dto_antes') or 0)}% → <b>{n(x.get('dto') or 0)}%</b>"
                ls.append(f"<tr><td>{e(x['articulo'])}</td><td>{ca or '='}</td><td>{pr or '='}</td><td>{dt_ or '='}</td></tr>")
            sec.append("<h2>✏️ Cambios en el pedido de compra</h2>" + filas(["Artículo", "Cantidad", "Precio", "Dto."], ls))
        if comp.get("anadidas"):
            sec.append("<h2>➕ Añadido al pedido (venía en el albarán y no estaba pedido)</h2><ul>" + "".join(f"<li>{e(x or '')}</li>" for x in comp["anadidas"]) + "</ul>")
        if comp.get("creados"):
            sec.append("<h2>🆕 Artículos nuevos creados en Odoo</h2><ul>" + "".join(f"<li>{e(x)}</li>" for x in comp["creados"]) + "</ul>")
        if comp.get("a_pendiente"):
            sec.append((f"<h2>⏳ No ha venido (queda pedido en {e(comp.get('pendiente'))})</h2>" if comp.get("pendiente") else "<h2>✖ No ha venido y se ha cancelado (no se vuelve a pedir)</h2>")
                       + filas(["Artículo", "Cantidad"], [f"<tr><td>{e(x['articulo'])}</td><td>{n(x['cant'])}</td></tr>" for x in comp["a_pendiente"]]))
        if rec.get("lineas"):
            ls = []
            for x in rec["lineas"]:
                d = x["recibido"] - x["pedido"]
                ls.append(f"<tr class=\"{'mal' if d < -0.0001 else ''}\"><td>{e(x['articulo'])}</td><td>{n(x['pedido'])}</td><td>{n(x['recibido'])}</td>"
                          f"<td>{'' if abs(d) < 0.0001 else ('faltan ' + n(-d) if d < 0 else 'sobran ' + n(d))}</td></tr>")
            sec.append(f"<h2>📦 Recibido en almacén ({e(rec.get('picking', ''))})</h2>" + filas(["Artículo", "Esperado", "Recibido", "Diferencia"], ls)
                       + ("<p class='nota'>Lo que faltaba queda pendiente en una entrada nueva.</p>" if rec.get("queda_pendiente")
                          else "<p class='nota'>Lo que faltaba se ha cancelado: no queda pendiente de recibir.</p>" if rec.get("cancelado") else ""))
        sp_vivo = None
        if rec.get("picking_id"):
            try:   # en vivo: con el stock de ahora (lo ya servido desaparece)
                pr = {m["product_id"][0] for m in odoo.search_read("stock.move", [("picking_id", "=", rec["picking_id"]), ("quantity", ">", 0)], ["product_id"], company_ids=cids)}
                sp_vivo = calc_servir(pr, cids)[1] if pr else []
            except Exception:
                sp_vivo = None
        if sp_vivo is not None:
            sec.append(servir_html(sp_vivo, e, n) if sp_vivo else "<h2>🚚 Ya se puede servir</h2><p class='nota'>Nada pendiente: ya está todo servido o nadie lo esperaba.</p>")
        elif rec.get("servir_pedidos"):
            sec.append(servir_html(rec["servir_pedidos"], e, n))
        elif rec.get("servir"):
            sec.append("<h2>🚚 Ya se puede servir</h2>" + filas(["Para", "Pedido", "Artículo", "Pend."],
                       [f"<tr><td>{e(x['quien'])}</td><td>{e(x['ref'])}</td><td>{e(x['producto'])}</td><td>{n(x['pendiente'])}</td></tr>" for x in rec["servir"]]))
        if not comp and lec.get("lineas"):
            sec.append("<h2>📄 Lo que trae el albarán</h2>" + filas(["Ref.", "Artículo", "Cant."],
                       [f"<tr><td>{e(str(x.get('ref') or ''))}</td><td>{e(str(x.get('descripcion') or ''))}</td><td>{n(x.get('cantidad') or 0)}</td></tr>" for x in lec["lineas"]]))
        html = f"""<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Informe albarán {e(comp.get('documento') or lec.get('numero') or r['nombre'] or '')}</title><style>
body{{font-family:Arial,Helvetica,sans-serif;color:#222;margin:0;background:#f3f1f4}}.p{{max-width:900px;margin:0 auto;background:#fff;padding:22px 28px}}
h1{{color:#5B2D82;font-size:21px;margin:0 0 4px}}h2{{font-size:15px;color:#5B2D82;margin:22px 0 6px;border-bottom:2px solid #F39200;padding-bottom:3px}}
.sub{{color:#666;font-size:13px}}table{{width:100%;border-collapse:collapse;font-size:13px}}th,td{{border-bottom:1px solid #e5e1ea;padding:5px 6px;text-align:left}}
th{{background:#f6f1fb}}tr.mal td{{background:#fdecea}}ul{{margin:4px 0;padding-left:20px;font-size:13px}}.nota{{font-size:12px;color:#666}}
.caja{{border-radius:8px;padding:10px 14px;margin-top:12px;font-size:14px}}.pend{{background:#fff3df;border-left:4px solid #F39200}}.ok{{background:#eaf7ee;border-left:4px solid #1F7A4D}}
.caja li{{margin:3px 0}}h3{{font-size:14px;margin:14px 0 6px}}.svg{{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:8px}}
.sv{{display:block;border-radius:8px;padding:8px 10px;text-decoration:none;color:#222;border:1px solid #e5e1ea;font-size:13px}}.sv:hover{{box-shadow:0 2px 8px rgba(0,0,0,.12)}}
.sv.ok{{background:#eaf7ee;border-left:4px solid #1F7A4D}}.sv.pa{{background:#fff3df;border-left:4px solid #F39200}}.sv-h{{display:flex;justify-content:space-between;gap:6px}}.sv-h span{{color:#5B2D82;white-space:nowrap}}
.sv ul{{margin:4px 0 0;padding-left:18px}}.sv-f{{color:#b42318;font-size:12px;margin-top:4px}}.sv-o{{color:#1F7A4D;font-size:12px;margin-top:4px}}.bot{{margin-top:18px}}button{{background:#5B2D82;color:#fff;border:0;border-radius:6px;padding:8px 14px;font-size:14px;cursor:pointer}}
@media print{{.bot{{display:none}}body{{background:#fff}}.p{{padding:0}}}}</style></head><body><div class="p">
<h1>Informe de albarán · {e(comp.get('proveedor') or lec.get('proveedor') or '')}</h1>
<div class="sub">Albarán nº <b>{e(comp.get('documento') or lec.get('numero') or '')}</b>{(' del ' + e(lec['fecha'][8:10] + '/' + lec['fecha'][5:7] + '/' + lec['fecha'][:4])) if lec.get('fecha') else ''}
 · Pedido de compra <b>{e(comp.get('pedido') or '—')}</b>{(' · base ' + eu(comp.get('base'))) if comp.get('base') else ''}
 · Subido por {e(r.get('usuario') or '')} el {fecha(r.get('subido'))} · <a href="/api/compras/pdf/{did}" target="_blank">ver albarán</a></div>
<div class="caja {'pend' if tareas else 'ok'}"><b>{'⚠️ Queda pendiente por hacer:' if tareas else '✅ No queda nada pendiente con este albarán.'}</b>
{('<ul>' + ''.join(f'<li>{t}</li>' for t in tareas) + '</ul>') if tareas else ''}</div>
{('<div class="caja ok"><b>Hecho:</b><ul>' + ''.join(f'<li>{h}</li>' for h in hechas) + '</ul></div>') if hechas else ''}
{''.join(sec) or '<p class="sub">Todavía no se ha cuadrado ni recibido nada de este albarán.</p>'}
<div class="bot"><button onclick="print()">🖨 Imprimir</button></div></div>
<script>let _v=0;document.addEventListener('visibilitychange',()=>{{if(document.visibilityState==='visible'&&Date.now()-_v>3000){{_v=Date.now();location.reload();}}}});</script></body></html>"""
        return HTMLResponse(html)

    def calc_servir(prods, cids):
        """Qué pedidos de clientes y reposiciones de tiendas esperaban estos artículos, y si ya pueden salir enteros con el stock actual."""
        servir, servir_pedidos = [], []
        try:
            d = odoo.call_kw("sale.order", "get_panel_data", [], company_ids=cids)
            # el Panel AC de Odoo a veces sigue dando como pendiente lo ya servido: se corrige con lo que dice Odoo de verdad
            try:
                mids = [l["move_id"] for p in d.get("reposicion", []) for l in p.get("lines", []) if l.get("move_id")]
                hechos = {m["id"] for m in odoo.search_read("stock.move", [("id", "in", mids), ("state", "in", ["done", "cancel"])], ["id"],
                                                             company_ids=[1, 2, 3, 4, 5], limit=len(mids) + 1)} if mids else set()
                lids = [l["line_id"] for o in d.get("orders", []) for l in o.get("lines", []) if l.get("line_id")]
                real = {x["id"]: max(0, (x.get("product_uom_qty") or 0) - (x.get("qty_delivered") or 0))
                        for x in odoo.search_read("sale.order.line", [("id", "in", lids)], ["product_uom_qty", "qty_delivered"],
                                                  company_ids=[1, 2, 3, 4, 5], limit=len(lids) + 1)} if lids else {}
                for p in d.get("reposicion", []):
                    for l in p.get("lines", []):
                        if l.get("move_id") in hechos:
                            l["qty_pending"] = 0
                for o in d.get("orders", []):
                    for l in o.get("lines", []):
                        if l.get("line_id") in real:
                            l["qty_pending"] = min(l.get("qty_pending") or 0, real[l["line_id"]])
            except Exception:
                pass
            locs = [str(x["id"]) for x in d.get("locations", []) if not x.get("read_only")]
            hay = lambda l: sum(max(0, (l.get("stock_by_loc") or {}).get(k, 0) or 0) for k in locs)

            def grupo(tipo, quien, ref, ls):
                llegan = [l for l in ls if l["product_id"] in prods and (l.get("qty_pending") or 0) > 0]
                if not llegan:
                    return
                for l in llegan:
                    servir.append({"quien": quien, "ref": ref, "producto": l["product_name"], "pendiente": l["qty_pending"]})
                falta = [l for l in ls if l["qty_pending"] > 0 and hay(l) < l["qty_pending"] - 1e-6]
                servir_pedidos.append({"tipo": tipo, "quien": quien, "ref": ref, "completo": not falta,
                                       "llegan": [{"producto": l["product_name"], "pendiente": l["qty_pending"]} for l in llegan],
                                       "otras": len([l for l in ls if l["product_id"] not in prods and l["qty_pending"] > 0]),
                                       "faltan": [{"producto": l["product_name"], "pendiente": l["qty_pending"]} for l in falta][:8]})
            for o in d.get("orders", []):
                grupo("tienda" if "logipaper" in (o["partner_name"] or "").lower() else "cliente", o["partner_name"], o["order_name"], o["lines"])
            for p in d.get("reposicion", []):
                grupo("tienda", p["store_name"], p["picking_name"], p["lines"])
        except Exception:
            pass
        return servir, servir_pedidos

    @app.get("/api/compras/servir/{did}")
    def servir_vivo(did: str, request: Request):
        """Lo que se puede servir ahora con lo que entró en la recepción de este albarán (en vivo)."""
        _, cids = ctx(request, "all")
        with con() as c:
            r = c.execute("SELECT recepcion FROM docs WHERE id=?", (did,)).fetchone()
        rec = json.loads(r["recepcion"]) if r and r["recepcion"] else {}
        if not rec.get("picking_id"):
            return []

        def run():
            pr = {m["product_id"][0] for m in odoo.search_read("stock.move", [("picking_id", "=", rec["picking_id"]), ("quantity", ">", 0)], ["product_id"], company_ids=cids)}
            return calc_servir(pr, cids)[1] if pr else []
        return guard(run)

    def servir_html(sp, e, n):
        """Lo que se puede servir con lo recibido, en tarjetas: clientes que salen enteros, tiendas y clientes con más cosas pendientes.
        Cada tarjeta abre el Panel AC (en otra pestaña) ya filtrado por ese pedido."""
        def tarjeta(x):
            ls = "".join(f"<li>{e(l['producto'])} <b>×{n(l['pendiente'])}</b></li>" for l in x["llegan"])
            extra = ""
            if not x["completo"]:
                extra = "<div class='sv-f'>Le falta: " + ", ".join(f"{e(l['producto'][:40])} ×{n(l['pendiente'])}" for l in x["faltan"]) + "</div>"
            elif x["otras"]:
                extra = f"<div class='sv-o'>+ {x['otras']} artículo(s) más que ya había en stock: sale entero</div>"
            return (f"<a class='sv {'ok' if x['completo'] else 'pa'}' href='/?r=sv#ac?q={e(x['ref'])}' target='_blank'>"
                    f"<div class='sv-h'><b>{e(x['quien'])}</b><span>{e(x['ref'])} ↗</span></div><ul>{ls}</ul>{extra}</a>")
        cli_ok = [x for x in sp if x["tipo"] == "cliente" and x["completo"]]
        tie = [x for x in sp if x["tipo"] == "tienda"]
        cli_pa = [x for x in sp if x["tipo"] == "cliente" and not x["completo"]]
        out = "<h2>🚚 Ya se puede servir</h2><p class='nota'>Pulsa una tarjeta para abrir ese pedido en el Panel AC (se abre aparte).</p>"
        for tit, ls in (("🟢 Clientes que ya se pueden servir enteros", cli_ok), ("🏬 Tiendas", tie), ("🟠 Clientes con más cosas pendientes (servir parcial o esperar)", cli_pa)):
            if ls:
                out += f"<h3>{tit} ({len(ls)})</h3><div class='svg'>" + "".join(tarjeta(x) for x in ls) + "</div>"
        return out

    @app.post("/api/compras/pvp")
    async def cambiar_pvp(request: Request):
        """Subir el PVP (sin IVA) de un artículo cuando el margen no llega al 30 %. Solo administración y almacén."""
        u_, _ = ctx(request, "all")
        if not (es_admin(u_) or u_ == "almacen"):
            raise HTTPException(403, "Solo administración o almacén pueden cambiar el PVP")
        b = await request.json()
        pid, pvp = int(b["product_id"]), round(float(b["pvp"]), 4)
        if pvp <= 0:
            raise HTTPException(400, "PVP no válido")
        def run():
            pp = odoo.search_read("product.product", [("id", "=", pid)], ["product_tmpl_id", "list_price", "display_name"], TODAS)
            if not pp:
                raise HTTPException(404, "Artículo no encontrado")
            antes = pp[0]["list_price"]
            tid = pp[0]["product_tmpl_id"][0]
            odoo.call("product.template", "write", TODAS, ids=[tid], vals={"list_price": pvp})
            try:
                odoo.call("product.template", "message_post", TODAS, ids=[tid], body=f"PVP cambiado desde el panel ({u_}): {antes:.2f} → {pvp:.2f} € (margen mínimo 30 %)",
                          message_type="comment", subtype_xmlid="mail.mt_note")
            except Exception:
                pass
            return {"ok": True, "antes": antes, "pvp": pvp, "articulo": pp[0]["display_name"]}
        return guard(run)

    @app.post("/api/compras/recibir")
    async def recibir(request: Request, company: str = "all"):
        u_rec, cids = ctx(request, company)
        b = await request.json()
        pid = int(b["picking_id"])
        cant = {int(k): float(v or 0) for k, v in (b.get("cantidades") or {}).items()}

        def run():
            pk = odoo.search_read("stock.picking", [("id", "=", pid)], ["company_id", "name", "origin", "move_ids"], company_ids=cids)
            if not pk:
                raise HTTPException(404, "Recepción no encontrada")
            pk = pk[0]
            c1 = [pk["company_id"][0]]
            # artículos que han llegado y no estaban en el pedido (material para stock pedido de más, o mal leído del PDF):
            # se añaden al pedido de compra (Odoo crea su línea en esta misma entrada) y se reciben con lo demás
            extras = [(int(x["product_id"]), float(x.get("qty") or 0)) for x in (b.get("extras") or []) if x.get("product_id") and float(x.get("qty") or 0) > 0]
            if extras:
                po = odoo.search_read("stock.picking", [("id", "=", pid)], ["purchase_id"], company_ids=c1)[0].get("purchase_id")
                if not po:
                    raise HTTPException(400, "Esta entrada no tiene pedido de compra: no puedo añadirle artículos")
                antes = set(pk["move_ids"])
                odoo.call("purchase.order", "write", c1, ids=[po[0]],
                          vals={"order_line": [[0, 0, {"product_id": p, "product_qty": q}] for p, q in extras]})
                pk2 = odoo.search_read("stock.picking", [("id", "=", pid)], ["move_ids"], company_ids=c1)[0]
                nuevos = odoo.search_read("stock.move", [("id", "in", [m for m in pk2["move_ids"] if m not in antes])], ["product_id", "product_uom_qty"], company_ids=c1)
                pendientes_ex = dict(extras)
                for m in nuevos:
                    p = m["product_id"][0]
                    if p in pendientes_ex:
                        cant[m["id"]] = pendientes_ex.pop(p)
                if pendientes_ex:
                    raise HTTPException(400, "Añadí los artículos al pedido pero Odoo no los ha puesto en esta entrada: revisa el pedido " + po[1])
                pk["move_ids"] = pk2["move_ids"]
                try:
                    odoo.call("purchase.order", "message_post", c1, ids=[po[0]],
                              body=f"Añadido al recibir en almacén ({u_rec}): " + ", ".join(f"{m['product_id'][1]} ×{cant[m['id']]:g}" for m in nuevos if m["id"] in cant))
                except Exception:
                    pass
            if not any(v > 0 for v in cant.values()):
                raise HTTPException(400, "No has puesto ninguna cantidad recibida")
            # las líneas canceladas (p. ej. lo pasado a otro pedido) o ya hechas no se tocan: Odoo no deja escribir en ellas
            mvs = {m["id"]: m for m in odoo.search_read("stock.move", [("id", "in", pk["move_ids"]), ("state", "not in", ["cancel", "done"])],
                                                          ["product_id", "product_uom_qty", "purchase_line_id"], company_ids=c1)}
            # qué hacer con lo que no ha llegado, línea a línea: pendiente (misma entrada) | cancelar | po:<id> (otro pedido) | nuevo (pedido nuevo sin lanzar)
            glob = "cancelar" if b.get("faltan") == "cancelar" else "pendiente"
            dest_in = {int(k): v for k, v in (b.get("destinos") or {}).items()}
            faltas = {}
            for mid, m in mvs.items():
                f = round(m["product_uom_qty"] - cant.get(mid, 0), 4)
                if f > 0:
                    faltas[mid] = (f, dest_in.get(mid) or glob)
            for mid in mvs:
                q = cant.get(mid, 0)
                odoo.call("stock.move", "write", c1, ids=[mid], vals={"quantity": q, "picked": q > 0})
            if b.get("albaran"):
                odoo.call("stock.picking", "write", c1, ids=[pid], vals={"origin": f"{pk.get('origin') or ''} · Albarán {b['albaran']}".strip(" ·")})
            todo_pend = all(d == "pendiente" for _, d in faltas.values())
            res = odoo.call("stock.picking", "button_validate", c1, ids=[pid])
            pendiente = False
            if isinstance(res, dict) and res.get("res_model") == "stock.backorder.confirmation":
                wctx = dict(res.get("context") or {}, allowed_company_ids=c1)
                w = odoo.call("stock.backorder.confirmation", "create", None, vals_list=[{}], context=wctx)
                w = w[0] if isinstance(w, list) else w
                if todo_pend:
                    odoo.call("stock.backorder.confirmation", "process", None, ids=[w], context=wctx)
                    pendiente = True
                else:   # se cierra la entrada y cada falta se lleva a donde se ha dicho
                    odoo.call("stock.backorder.confirmation", "process_cancel_backorder", None, ids=[w], context=wctx)
            elif isinstance(res, dict) and res.get("res_model"):
                raise HTTPException(400, f"Odoo pide confirmar algo más ({res.get('name')}). Termínalo en Odoo.")
            movidas = []
            if faltas and not todo_pend:
                movidas = repartir_faltas(pk, mvs, faltas, c1, b.get("albaran") or "")
                pendiente = any(x["a"] for x in movidas if x["destino"] == "pendiente")
            # adjuntar el PDF del albarán a la recepción
            if b.get("doc_id"):
                with con() as c:
                    r = c.execute("SELECT fichero, nombre FROM docs WHERE id=?", (b["doc_id"],)).fetchone()
                if r:
                    poner_pdf("stock.picking", pid, r["nombre"] or "albaran.pdf", (carpeta / r["fichero"]).read_bytes(), c1)
                    with lock, con() as c:
                        c.execute("UPDATE docs SET estado='recibido', odoo_model='stock.picking', odoo_id=? WHERE id=?", (pid, b["doc_id"]))
            # qué se puede servir ahora con lo que ha entrado
            prods = {m["product_id"][0] for m in odoo.search_read("stock.move", [("id", "in", pk["move_ids"])], ["product_id"], company_ids=c1)
                     if cant.get(m["id"], 0) > 0}
            servir, servir_pedidos = calc_servir(prods, cids)
            # para el informe del almacén: lo pedido y lo recibido, lo que queda pendiente y lo que ya se puede servir
            try:
                mv = odoo.search_read("stock.move", [("id", "in", pk["move_ids"])], ["product_id", "product_uom_qty"], company_ids=c1)
                rec = {"picking": pk["name"], "picking_id": pid, "por": u_rec, "cuando": time.time(), "albaran": b.get("albaran") or "",
                       "lineas": [{"articulo": m["product_id"][1], "pedido": m["product_uom_qty"], "recibido": cant.get(m["id"], 0)} for m in mv],
                       "queda_pendiente": pendiente, "cancelado": b.get("faltan") == "cancelar" or any(x["destino"] == "cancelar" for x in movidas),
                       "servir": servir, "servir_pedidos": servir_pedidos, "faltas": movidas}
                po_id = (odoo.search_read("stock.picking", [("id", "=", pid)], ["purchase_id"], company_ids=c1)[0].get("purchase_id") or [0])[0]
                with lock, con() as c:
                    dids = [b["doc_id"]] if b.get("doc_id") else []
                    if not dids and po_id:
                        for d in c.execute("SELECT id, compra FROM docs WHERE compra IS NOT NULL").fetchall():
                            try:
                                if json.loads(d["compra"]).get("pedido_id") == po_id:
                                    dids.append(d["id"])
                            except Exception:
                                pass
                    for d in dids:
                        c.execute("UPDATE docs SET recepcion=? WHERE id=?", (json.dumps(rec, ensure_ascii=False), d))
                rec_doc = dids[0] if dids else None
            except Exception:
                rec_doc = None
            return {"ok": True, "queda_pendiente": pendiente, "servir": servir, "servir_pedidos": servir_pedidos, "informe": rec_doc, "faltas": movidas}
        return guard(run)

    def repartir_faltas(pk, mvs, faltas, c1, albaran):
        """Tras cerrar la entrada sin pendiente: rebaja en el pedido lo que no ha llegado (así el pedido = lo recibido, para cuadrar la factura)
        y lo lleva a su destino: el mismo pedido (línea nueva, vuelve a salir en Recepciones), otro pedido abierto del proveedor o uno nuevo sin lanzar."""
        po_id = (odoo.search_read("stock.picking", [("id", "=", pk["id"])], ["purchase_id"], company_ids=c1)[0].get("purchase_id") or [0])[0]
        po = odoo.search_read("purchase.order", [("id", "=", po_id)], ["name", "partner_id", "company_id", "picking_type_id"], company_ids=c1)[0] if po_id else None
        plids = [m["purchase_line_id"][0] for m in mvs.values() if m.get("purchase_line_id")]
        pls = {p["id"]: p for p in odoo.search_read("purchase.order.line", [("id", "in", plids)],
                                                    ["product_id", "name", "product_qty", "qty_received", "price_unit", "discount", "tax_ids"],
                                                    company_ids=c1)} if plids else {}
        nuevo = None
        out = []
        for mid, (f, dest) in faltas.items():
            m = mvs[mid]
            pl = pls.get((m.get("purchase_line_id") or [0])[0])
            item = {"articulo": m["product_id"][1], "cant": f, "destino": dest, "a": ""}
            if pl:
                q = max(round(pl["product_qty"] - f, 4), pl["qty_received"])
                odoo.call("purchase.order.line", "write", c1, ids=[pl["id"]], vals={"product_qty": q})
                pl["product_qty"] = q
            if dest == "cancelar" or not pl or not po:
                item["a"] = "eliminado"
                out.append(item)
                continue
            if dest == "pendiente":
                destino = po_id
            elif dest.startswith("po:"):
                destino = int(dest[3:])
            else:
                if not nuevo:
                    n = odoo.call("purchase.order", "create", c1, vals_list=[{
                        "partner_id": po["partner_id"][0], "company_id": po["company_id"][0], "picking_type_id": po["picking_type_id"][0],
                        "origin": f"Pendiente de {po['name']}" + (f" (albarán {albaran})" if albaran else "")}])
                    nuevo = n[0] if isinstance(n, list) else n
                destino = nuevo
            vals = {"order_id": destino, "product_id": pl["product_id"][0], "name": pl["name"], "product_qty": f, "price_unit": pl["price_unit"],
                    "discount": pl.get("discount") or 0, "tax_ids": [[6, 0, pl.get("tax_ids") or []]]}
            ex = odoo.search_read("purchase.order.line", [("order_id", "=", destino), ("product_id", "=", pl["product_id"][0]), ("display_type", "=", False)],
                                  ["product_qty"], company_ids=c1, limit=1) if destino != po_id else []
            if ex:   # ya estaba en ese pedido: se suma
                odoo.call("purchase.order.line", "write", c1, ids=[ex[0]["id"]], vals={"product_qty": ex[0]["product_qty"] + f})
            else:
                odoo.call("purchase.order.line", "create", c1, vals_list=[vals])
            item["a"] = odoo.search_read("purchase.order", [("id", "=", destino)], ["name"], company_ids=c1)[0]["name"]
            out.append(item)
        return out

    @app.get("/api/compras/recibir/destinos")
    def recibir_destinos(request: Request, picking_id: int, company: str = "all"):
        """Pedidos abiertos del mismo proveedor a los que se puede pasar lo que no ha llegado."""
        _, cids = ctx(request, company)

        def run():
            pk = odoo.search_read("stock.picking", [("id", "=", picking_id)], ["partner_id", "purchase_id", "company_id"], company_ids=cids)
            if not pk or not pk[0].get("partner_id"):
                return []
            pk = pk[0]
            com = odoo.search_read("res.partner", [("id", "=", pk["partner_id"][0])], ["commercial_partner_id"], company_ids=cids)[0]["commercial_partner_id"][0]
            ps = odoo.search_read("purchase.order", [("partner_id", "child_of", com), ("company_id", "=", pk["company_id"][0]),
                                                     ("id", "!=", (pk.get("purchase_id") or [0])[0]),
                                                     "|", ("state", "in", ["draft", "sent"]), "&", ("state", "=", "purchase"), ("receipt_status", "in", ["pending", "partial"])],
                                  ["name", "state", "amount_untaxed", "origin", "date_order"], company_ids=[pk["company_id"][0]], order="id desc", limit=15)
            return [{"id": p["id"], "name": p["name"], "lanzado": p["state"] == "purchase", "base": p["amount_untaxed"], "origen": p.get("origin") or ""} for p in ps]
        return guard(run)

    # ---------- acreedores de gastos fijos: pasan directos a Mayte ----------
    @app.get("/api/compras/acreedores")
    def acreedores(request: Request):
        u_ = current_user(request)
        if not (es_admin(u_) or u_ == "contabilidad"):
            raise HTTPException(403, "Solo administración y contabilidad")

        def run():
            with con() as c:
                lista = [dict(r) for r in c.execute("SELECT * FROM acreedor_auto ORDER BY nombre")]
            ya = {a["partner_id"] for a in lista}
            # sugerencias: proveedores con facturas este año y sin ningún pedido de compra (no son de mercadería)
            mv = odoo.search_read("account.move", [("move_type", "=", "in_invoice"), ("state", "!=", "cancel"), ("invoice_date", ">=", f"{dt.date.today().year}-01-01")],
                                  ["commercial_partner_id", "amount_total"], company_ids=TODAS, limit=5000)
            cnt = {}
            for m in mv:
                if m.get("commercial_partner_id"):
                    k = m["commercial_partner_id"][0]
                    x = cnt.setdefault(k, {"partner_id": k, "nombre": m["commercial_partner_id"][1], "n": 0, "total": 0})
                    x["n"] += 1; x["total"] = round(x["total"] + m["amount_total"], 2)
            con_po = {p["partner_id"][0] for p in odoo.search_read("purchase.order", [("partner_id", "in", list(cnt))], ["partner_id"], company_ids=TODAS, limit=20000)} if cnt else set()
            sug = sorted([x for k, x in cnt.items() if k not in ya and k not in con_po and x["n"] >= 2], key=lambda x: -x["n"])[:40]
            return {"lista": lista, "sugeridos": sug}
        return guard(run)

    @app.post("/api/compras/acreedores")
    async def acreedores_set(request: Request):
        """{partner_id, nombre, quitar}: Juan o Mayte marcan un acreedor de gastos fijos. Sus borradores pendientes pasan ya a contabilidad."""
        u_ = current_user(request)
        if not (es_admin(u_) or u_ == "contabilidad"):
            raise HTTPException(403, "Solo administración y contabilidad")
        b = await request.json()
        pid = int(b["partner_id"])
        if b.get("quitar"):
            with lock, con() as c:
                c.execute("DELETE FROM acreedor_auto WHERE partner_id=?", (pid,))
            return {"ok": True}

        def run():
            nombre = (b.get("nombre") or "").strip() or odoo.search_read("res.partner", [("id", "=", pid)], ["name"], company_ids=TODAS)[0]["name"]
            with lock, con() as c:
                c.execute("INSERT OR REPLACE INTO acreedor_auto VALUES (?,?,?,?)", (pid, nombre[:120], u_, time.time()))
            n = 0
            for m in odoo.search_read("account.move", [("partner_id", "child_of", pid), ("move_type", "in", ["in_invoice", "in_refund"]), ("state", "=", "draft")],
                                      ["id"], company_ids=TODAS):
                pasar_acreedor(m["id"], nombre); n += 1
            return {"ok": True, "pasadas": n}
        return guard(run)

    # ---------- facturas para Mayte ----------
    @app.get("/api/compras/facturas")
    def facturas(request: Request, company: str = "all"):
        u_, cids = ctx(request, company)
        solo_mercaderia = not es_admin(u_)   # almacén y tiendas: solo compras de mercadería (nada de leasing, bancos, suministros…)
        if solo_albaranes(u_):   # facturas: solo contabilidad y administrador
            return []

        def run():
            dom = [("move_type", "in", ["in_invoice", "in_refund"]), ("state", "=", "draft")]
            if u_ == "contabilidad":   # Mayte solo ve lo que ya tiene el OK de Juan
                pend = [diario(c_, True) for c_ in (1, 2, 4, 5) if diario(c_, True) != diario(c_, False)]
                if pend:
                    dom.append(("journal_id", "not in", pend))
            mv = odoo.search_read("account.move", dom,
                                  ["partner_id", "ref", "invoice_date", "invoice_date_due", "amount_untaxed", "amount_total", "company_id",
                                   "invoice_origin", "extract_state", "create_date", "move_type", "invoice_line_ids"],
                                  company_ids=cids, order="create_date desc", limit=150)
            lids = [l for m in mv for l in m.get("invoice_line_ids", [])]
            ln = odoo.search_read("account.move.line", [("id", "in", lids), ("display_type", "=", "product")],
                                  ["move_id", "product_id", "name", "quantity", "price_unit", "price_subtotal", "purchase_line_id", "account_id"],
                                  company_ids=cids) if lids else []
            if solo_mercaderia and mv:
                # mercadería = alguna línea con pedido de compra, con un artículo físico (no servicio) o a una cuenta de compras (60x)
                prods = list({l["product_id"][0] for l in ln if l.get("product_id")})
                fisico = {p["id"] for p in odoo.search_read("product.product", [("id", "in", prods), ("type", "!=", "service")], ["id"],
                                                            company_ids=cids, limit=len(prods) + 1)} if prods else set()
                buenas = {l["move_id"][0] for l in ln if l.get("purchase_line_id") or (l.get("product_id") and l["product_id"][0] in fisico)
                          or str((l.get("account_id") or [0, ""])[1]).startswith("60")}
                mv = [m for m in mv if m["id"] in buenas]
                ln = [l for l in ln if l["move_id"][0] in buenas]
            pls = [l["purchase_line_id"][0] for l in ln if l.get("purchase_line_id")]
            pol = {p["id"]: p for p in odoo.search_read("purchase.order.line", [("id", "in", pls)],
                                                        ["order_id", "product_qty", "qty_received", "qty_invoiced", "price_unit"], company_ids=cids)} if pls else {}
            por_factura = {}
            for l in ln:
                por_factura.setdefault(l["move_id"][0], []).append(l)
            # adjuntos (para ver el PDF en Odoo)
            atts = odoo.search_read("ir.attachment", [("res_model", "=", "account.move"), ("res_id", "in", [m["id"] for m in mv]),
                                                      ("mimetype", "=", "application/pdf")], ["res_id"], company_ids=cids) if mv else []
            con_pdf = {a["res_id"]: a["id"] for a in atts}
            with con() as c:
                marcas = {r["move_id"]: {"tipo": r["tipo"], "usuario": r["usuario"], "cuando": r["cuando"], "nota": r["nota"]} for r in c.execute("SELECT * FROM factura_marcas").fetchall()}
            out = []
            for m in mv:
                lineas, avisos, pedidos = [], [], set()
                for l in por_factura.get(m["id"], []):
                    item = {"producto": (l.get("product_id") or [0, l.get("name") or ""])[1], "cantidad": l["quantity"],
                            "precio": l["price_unit"], "importe": l["price_subtotal"]}
                    p = pol.get((l.get("purchase_line_id") or [0])[0])
                    if p:
                        pedidos.add(p["order_id"][1])
                        item["recibido"] = p["qty_received"]
                        item["pedido"] = p["product_qty"]
                        item["precio_pedido"] = p["price_unit"]
                        if l["quantity"] > p["qty_received"] + 1e-6:
                            avisos.append(f"{item['producto'][:40]}: se facturan {l['quantity']:g} y han llegado {p['qty_received']:g}")
                        if abs(l["price_unit"] - p["price_unit"]) > 0.005:
                            avisos.append(f"{item['producto'][:40]}: precio {l['price_unit']:.2f} y en el pedido {p['price_unit']:.2f}")
                    lineas.append(item)
                faltan = []
                if not m.get("partner_id"):
                    faltan.append("proveedor")
                if not m.get("invoice_date"):
                    faltan.append("fecha de factura")
                if not m.get("ref"):
                    faltan.append("nº de factura")
                leyendo = m.get("extract_state") in ("waiting_extraction", "extract_not_ready")
                ls = por_factura.get(m["id"], [])
                if not pedidos:
                    recepcion = "sin_pedido"
                elif any(l["quantity"] > (pol.get((l.get("purchase_line_id") or [0])[0]) or {}).get("qty_received", 0) + 1e-6 for l in ls if l.get("purchase_line_id")):
                    recepcion = "pendiente"
                else:
                    recepcion = "recibido"
                marca = marcas.get(m["id"])
                if marca and marca["tipo"] == "pedido":
                    pn, rec = pedido_de_marca(marca)
                    pedidos.add(pn or "")
                    recepcion = "recibido" if rec else "pendiente"
                    entrada_ok = rec
                else:
                    entrada_ok = recepcion == "recibido" or bool(marca)
                estado = "leyendo" if leyendo else ("diferencias" if avisos or faltan or not entrada_ok else "ok")
                out.append({"id": m["id"], "proveedor": (m.get("partner_id") or [0, "Sin proveedor"])[1], "numero": m.get("ref") or "",
                            "fecha": m.get("invoice_date") or "", "vence": m.get("invoice_date_due") or "",
                            "base": m["amount_untaxed"], "total": m["amount_total"], "empresa": m["company_id"][1],
                            "abono": m["move_type"] == "in_refund", "pedidos": sorted(pedidos) or ([m["invoice_origin"]] if m.get("invoice_origin") else []),
                            "lineas": lineas, "avisos": avisos, "faltan": faltan, "estado": estado, "pdf": con_pdf.get(m["id"]),
                            "sin_pedido": not pedidos, "recepcion": recepcion, "marca": marca, "entrada_ok": entrada_ok})
            return out
        return guard(run)

    @app.post("/api/compras/facturas/{mid}/ok")
    def factura_ok(mid: int, request: Request, company: str = "all"):
        _, cids = ctx(request, company)

        def run():
            m = odoo.search_read("account.move", [("id", "=", mid), ("state", "=", "draft")], ["company_id", "partner_id", "invoice_date"], company_ids=cids)
            if not m:
                raise HTTPException(404, "La factura ya no está en borrador")
            if not m[0].get("partner_id") or not m[0].get("invoice_date"):
                raise HTTPException(400, "Falta el proveedor o la fecha: complétalo en Odoo antes de darle el OK")
            with con() as c:
                marca = c.execute("SELECT tipo, nota FROM factura_marcas WHERE move_id=?", (mid,)).fetchone()
            if marca and marca["tipo"] == "pedido":
                pn, rec = pedido_de_marca(dict(marca))
                if not rec:
                    raise HTTPException(400, f"Almacén todavía no ha recibido todo el pedido {pn}. Si ha llegado, que lo reciban en Recepciones o márcalo como recibido")
            elif not marca:
                ln = odoo.search_read("account.move.line", [("move_id", "=", mid), ("display_type", "=", "product")], ["quantity", "purchase_line_id"], company_ids=cids)
                pls = [l["purchase_line_id"][0] for l in ln if l.get("purchase_line_id")]
                if not pls:
                    raise HTTPException(400, "Esta factura no está cuadrada con ningún pedido: cuádrala con su albarán/pedido, o márcala como gasto o como material recibido")
                rec = {p["id"]: p["qty_received"] for p in odoo.search_read("purchase.order.line", [("id", "in", pls)], ["qty_received"], company_ids=cids)}
                if any(l["quantity"] > rec.get((l.get("purchase_line_id") or [0])[0], 0) + 1e-6 for l in ln if l.get("purchase_line_id")):
                    raise HTTPException(400, "Almacén todavía no ha recibido todo el material de esta factura. Si ha llegado, que lo reciban en Recepciones o márcalo como recibido")
            ok_juan(mid)
            odoo.call("account.move", "action_post", [m[0]["company_id"][0]], ids=[mid])
            with lock, con() as c:
                c.execute("UPDATE docs SET estado='contabilizada' WHERE odoo_model='account.move' AND odoo_id=?", (mid,))
            return {"ok": True}
        return guard(run)

    @app.post("/api/compras/facturas/{mid}/marcar")
    async def factura_marcar(mid: int, request: Request):
        """tipo: 'gasto' (no lleva entrada de material), 'recibido' (el material llegó sin pasar por compras) o '' para quitar la marca."""
        u, cids = ctx(request, "all")
        b = await request.json()
        tipo = b.get("tipo") or ""
        if tipo not in ("", "gasto", "recibido", "validada"):
            raise HTTPException(400, "Marca no válida")
        with lock, con() as c:
            if tipo:
                c.execute("INSERT OR REPLACE INTO factura_marcas VALUES (?,?,?,?,?)", (mid, tipo, u, time.time(), b.get("nota") or ""))
            else:
                c.execute("DELETE FROM factura_marcas WHERE move_id=?", (mid,))
        ok_juan(mid, bool(tipo))
        return {"ok": True}

    @app.get("/api/compras/facturas/{mid}/pedidos")
    def factura_pedidos(mid: int, request: Request):
        """Pedidos de compra del proveedor de la factura que todavía tienen algo sin facturar."""
        _, cids = ctx(request, "all")

        def run():
            m = odoo.search_read("account.move", [("id", "=", mid)], ["partner_id", "ref", "amount_untaxed"], company_ids=cids)
            if not m or not m[0].get("partner_id"):
                raise HTTPException(400, "La factura no tiene proveedor: ponlo en Odoo primero")
            ps = odoo.search_read("purchase.order", [("partner_id", "child_of", m[0]["partner_id"][0]), ("state", "in", ["purchase", "done"]),
                                                     ("invoice_status", "in", ["to invoice", "no"])],
                                  ["name", "date_order", "amount_untaxed", "partner_ref", "receipt_status", "invoice_status", "company_id"], company_ids=TODAS, order="id desc", limit=15)
            return {"factura": {"ref": m[0].get("ref"), "base": m[0]["amount_untaxed"], "proveedor": m[0]["partner_id"][1]},
                    "pedidos": [{"id": p["id"], "name": p["name"], "fecha": (p["date_order"] or "")[:10], "base": p["amount_untaxed"], "ref": p.get("partner_ref") or "",
                                 "recibido": p.get("receipt_status"), "facturable": p.get("invoice_status") == "to invoice",
                                 "empresa": p["company_id"][1],
                                 "coincide": bool(m[0].get("ref") and (p.get("partner_ref") or "").strip().lower() == m[0]["ref"].strip().lower())} for p in ps]}
        return guard(run)

    @app.post("/api/compras/facturas/{mid}/enlazar")
    async def factura_enlazar(mid: int, request: Request):
        """Cuadra la factura con un pedido: las líneas de la factura pasan a ser las del pedido (lo pedido que falte por facturar).
        Si el pedido es de otra empresa (compras en Distriplus, factura en Logipaper) no se tocan las líneas: se apunta el cruce."""
        _u, _cids = ctx(request, "all")
        b = await request.json()
        po_ids = [int(x) for x in (b.get("pedido_ids") or [b.get("pedido_id")]) if x]
        if not po_ids:
            raise HTTPException(400, "Elige al menos un albarán/pedido")

        return guard(lambda: enlazar_factura(mid, po_ids, _u))

    def enlazar_factura(mid, po_ids, _u):
        """Una factura puede llevar uno o varios albaranes (pedidos): sus líneas pasan a ser lo recibido de todos ellos que falte por facturar."""
        cids = TODAS
        if isinstance(po_ids, int):
            po_ids = [po_ids]
        if True:
            m = odoo.search_read("account.move", [("id", "=", mid), ("state", "=", "draft")], ["company_id"], company_ids=cids)
            if not m:
                raise HTTPException(404, "La factura ya no está en borrador")
            pco = odoo.search_read("purchase.order", [("id", "in", po_ids)], ["name", "company_id", "amount_untaxed", "partner_ref"], company_ids=TODAS)
            nombres = ", ".join(p["name"] + (f" ({p['partner_ref']})" if p.get("partner_ref") else "") for p in pco)
            if pco and any(p["company_id"][0] != m[0]["company_id"][0] for p in pco):
                # pedidos de Distriplus (almacén central) pagados por otra empresa: Odoo no deja enlazarlos, lo apunta el panel
                with lock, con() as c:
                    c.execute("INSERT OR REPLACE INTO factura_marcas VALUES (?,?,?,?,?)",
                              (mid, "pedido", _u, time.time(), json.dumps({"pedido_id": pco[0]["id"], "pedido_ids": [p["id"] for p in pco],
                                                                          "pedido": nombres, "empresa_pedido": pco[0]["company_id"][0]})))
                t = odoo.search_read("account.move", [("id", "=", mid)], ["amount_untaxed", "amount_total"], company_ids=cids)[0]
                return {"ok": True, "pedido": nombres + " (" + pco[0]["company_id"][1] + ")", "base": t["amount_untaxed"], "total": t["amount_total"],
                        "base_pedido": round(sum(p["amount_untaxed"] for p in pco), 2)}
            pol = odoo.search_read("purchase.order.line", [("order_id", "in", po_ids), ("display_type", "=", False)],
                                   ["order_id", "product_id", "name", "product_qty", "qty_invoiced", "qty_received", "price_unit", "discount", "tax_ids"], company_ids=cids)
            # lo que ya está en ESTA factura no cuenta como facturado (se va a sustituir)
            propias = {}
            for x in odoo.search_read("account.move.line", [("move_id", "=", mid), ("purchase_line_id", "!=", False)], ["purchase_line_id", "quantity"], company_ids=cids):
                propias[x["purchase_line_id"][0]] = propias.get(x["purchase_line_id"][0], 0) + x["quantity"]
            lineas = []
            for pl in pol:
                base_q = pl["qty_received"] if pl["qty_received"] > 0 else pl["product_qty"]   # se factura lo que ha llegado
                q = round(base_q - (pl["qty_invoiced"] - propias.get(pl["id"], 0)), 4)
                if q > 0 and pl.get("product_id"):
                    lineas.append([0, 0, {"purchase_line_id": pl["id"], "product_id": pl["product_id"][0], "name": pl["name"], "quantity": q,
                                          "price_unit": pl["price_unit"], "discount": pl.get("discount") or 0, "tax_ids": [[6, 0, pl.get("tax_ids") or []]]}])
            if not lineas:
                raise HTTPException(400, "Esos pedidos ya están facturados enteros")
            odoo.call("account.move", "write", cids, ids=[mid], vals={"invoice_line_ids": [[5, 0, 0]] + lineas, "invoice_origin": ", ".join(p["name"] for p in pco)},
                      context={"default_move_type": "in_invoice"})
            t = odoo.search_read("account.move", [("id", "=", mid)], ["amount_untaxed", "amount_total"], company_ids=cids)[0]
            with lock, con() as c:   # los albaranes del panel quedan como facturados
                for d in c.execute("SELECT id, compra FROM docs WHERE compra IS NOT NULL").fetchall():
                    try:
                        if json.loads(d["compra"]).get("pedido_id") in po_ids:
                            c.execute("UPDATE docs SET factura_id=? WHERE id=?", (mid, d["id"]))
                    except Exception:
                        pass
            return {"ok": True, "pedido": nombres, "base": t["amount_untaxed"], "total": t["amount_total"]}

    EMP_NOMBRE = {1: "DISTRIPLUS", 4: "LOGIPAPER", 5: "INGRAF", 2: "FERMASA 2025", 3: "FERMASA INMUEBLES"}

    def corte_y_ocultos():
        with con() as c:
            r = c.execute("SELECT v FROM ajustes WHERE k='corte_albaranes'").fetchone()
            oc = {x["po_id"] for x in c.execute("SELECT po_id FROM po_ocultos").fetchall()}
        return (r["v"] if r else ""), oc

    def corte_ts(f):
        try:
            return dt.datetime.fromisoformat(f).timestamp()
        except Exception:
            return 0

    @app.post("/api/compras/corte")
    async def compras_corte(request: Request):
        """{fecha}: los albaranes/pedidos anteriores a esa fecha dejan de salir para cruzar (lo atrasado). No toca Odoo. Vacío = quitar el corte."""
        u, _ = ctx(request, "all")
        b = await request.json()
        f = (b.get("fecha") or "")[:10]
        if f:
            dt.date.fromisoformat(f)
        with lock, con() as c:
            c.execute("INSERT OR REPLACE INTO ajustes VALUES ('corte_albaranes', ?)", (f,))
        return {"ok": True, "fecha": f}

    @app.post("/api/compras/pedidos/ocultar")
    async def pedidos_ocultar(request: Request):
        """{pedido_ids, quitar?}: pedidos de compra que ya no se cruzan desde el panel (atrasados, ya facturados por otra vía…). No toca Odoo."""
        u, _ = ctx(request, "all")
        b = await request.json()
        ids = [int(x) for x in b.get("pedido_ids") or [] if x]
        with lock, con() as c:
            for i in ids:
                if b.get("quitar"):
                    c.execute("DELETE FROM po_ocultos WHERE po_id=?", (i,))
                else:
                    c.execute("INSERT OR REPLACE INTO po_ocultos VALUES (?,?,?)", (i, u, time.time()))
        return {"ok": True, "n": len(ids)}

    @app.get("/api/compras/corte")
    def compras_corte_ver(request: Request):
        ctx(request, "all")
        f, oc = corte_y_ocultos()
        return {"fecha": f, "ocultos": len(oc)}

    @app.get("/api/compras/facturas/{mid}/cruce")
    def factura_cruce(mid: int, request: Request):
        """Albaranes recibidos y sin facturar del proveedor de la factura, en cualquier empresa, para marcar los que lleva."""
        ctx(request, "all")

        def run():
            m = odoo.search_read("account.move", [("id", "=", mid)], ["partner_id", "ref", "amount_untaxed", "amount_total", "company_id", "invoice_date", "state"], company_ids=TODAS)
            if not m:
                raise HTTPException(404, "No encuentro la factura en Odoo")
            m = m[0]
            if not m.get("partner_id"):
                raise HTTPException(400, "La factura no tiene proveedor: pulsa «Cuadrar» o ponlo en Odoo")
            com = odoo.search_read("res.partner", [("id", "=", m["partner_id"][0])], ["commercial_partner_id"], company_ids=TODAS)[0]["commercial_partner_id"][0]
            ps = odoo.search_read("purchase.order", [("partner_id", "child_of", com), ("state", "in", ["purchase", "done"]), ("invoice_status", "=", "to invoice")],
                                  ["name", "date_order", "partner_ref", "company_id", "receipt_status", "origin"], company_ids=TODAS, order="date_order desc", limit=60)
            with con() as c:
                ya = set()
                for mk in c.execute("SELECT nota FROM factura_marcas WHERE tipo='pedido'").fetchall():
                    try:
                        n = json.loads(mk["nota"] or "{}")
                        ya.update(n.get("pedido_ids") or [n.get("pedido_id")])
                    except Exception:
                        pass
            corte, ocultos = corte_y_ocultos()
            ps = [p for p in ps if p["id"] not in ya and p["id"] not in ocultos and (not corte or (p["date_order"] or "")[:10] >= corte)]
            pls = odoo.search_read("purchase.order.line", [("order_id", "in", [p["id"] for p in ps]), ("display_type", "=", False)],
                                   ["order_id", "qty_received", "qty_invoiced", "price_unit", "discount", "product_qty"], company_ids=TODAS) if ps else []
            imp = {}
            for l in pls:
                q = (l["qty_received"] or 0) - (l["qty_invoiced"] or 0)
                if q > 0:
                    imp[l["order_id"][0]] = imp.get(l["order_id"][0], 0) + q * l["price_unit"] * (1 - (l.get("discount") or 0) / 100)
            ref = (m.get("ref") or "").strip().lower()
            alb = [{"id": p["id"], "pedido": p["name"], "albaran": p.get("partner_ref") or "", "fecha": (p["date_order"] or "")[:10],
                    "base": round(imp.get(p["id"], 0), 2), "empresa_id": p["company_id"][0], "empresa": EMP_NOMBRE.get(p["company_id"][0], p["company_id"][1]),
                    "recibido": p.get("receipt_status")} for p in ps if imp.get(p["id"], 0) > 0.004]
            return {"factura": {"id": mid, "proveedor": m["partner_id"][1], "numero": m.get("ref") or "", "base": m["amount_untaxed"], "total": m["amount_total"],
                                "fecha": m.get("invoice_date") or "", "empresa_id": m["company_id"][0], "empresa": EMP_NOMBRE.get(m["company_id"][0], m["company_id"][1])},
                    "albaranes": alb, "empresas": [{"id": k, "nombre": v} for k, v in EMP_NOMBRE.items() if k in (1, 4, 5)]}
        return guard(run)

    def factura_a_empresa(mid, emp, u):
        """La factura se factura en otra empresa: se hace el borrador allí (mismo proveedor, nº, fecha y PDF) y se cancela el borrador de antes."""
        m = odoo.search_read("account.move", [("id", "=", mid), ("state", "=", "draft")], ["partner_id", "ref", "invoice_date", "move_type", "company_id", "message_main_attachment_id"], company_ids=TODAS)
        if not m:
            raise HTTPException(400, "La factura ya no está en borrador")
        m = m[0]
        if m["company_id"][0] == emp:
            return mid
        vals = {"move_type": m["move_type"], "journal_id": diario(emp, True), "partner_id": m["partner_id"][0], "company_id": emp}
        if m.get("ref"):
            vals["ref"] = m["ref"]
        if m.get("invoice_date"):
            vals["invoice_date"] = m["invoice_date"]
        nuevo = odoo.call("account.move", "create", [emp], vals_list=[vals], context={"default_move_type": m["move_type"]})
        nuevo = nuevo[0] if isinstance(nuevo, list) else nuevo
        with con() as c:
            d = c.execute("SELECT id, nombre, fichero FROM docs WHERE odoo_model='account.move' AND odoo_id=?", (mid,)).fetchone()
        if d and d["fichero"] and (carpeta / d["fichero"]).exists():
            poner_pdf("account.move", nuevo, d["nombre"] or "factura.pdf", (carpeta / d["fichero"]).read_bytes(), [emp])
        try:
            odoo.call("account.move", "button_cancel", [m["company_id"][0]], ids=[mid])
            odoo.call("account.move", "message_post", [m["company_id"][0]], ids=[mid], body=f"Anulada desde el Panel Folder: se factura en otra empresa (borrador nuevo id {nuevo}) — {u}")
        except Exception:
            pass
        with lock, con() as c:
            c.execute("UPDATE docs SET odoo_id=?, empresa=? WHERE odoo_model='account.move' AND odoo_id=?", (nuevo, emp, mid))
        return nuevo

    @app.post("/api/compras/facturas/{mid}/cruzar")
    async def factura_cruzar(mid: int, request: Request):
        """{pedido_ids, empresa}: la factura se queda en la empresa elegida y se cruza con esos albaranes. Sale del panel."""
        u, _ = ctx(request, "all")
        b = await request.json()
        po_ids = [int(x) for x in b.get("pedido_ids") or [] if x]
        emp = int(b.get("empresa") or 0)
        if not po_ids:
            raise HTTPException(400, "Marca al menos un albarán")
        if emp not in (1, 4, 5):
            raise HTTPException(400, "Elige en qué empresa se factura")

        def run():
            nuevo = factura_a_empresa(mid, emp, u)
            res = enlazar_factura(nuevo, po_ids, u)
            with lock, con() as c:
                for d in c.execute("SELECT id, compra FROM docs WHERE compra IS NOT NULL").fetchall():
                    try:
                        if json.loads(d["compra"]).get("pedido_id") in po_ids:
                            c.execute("UPDATE docs SET factura_id=? WHERE id=?", (nuevo, d["id"]))
                    except Exception:
                        pass
            res["factura_id"] = nuevo
            res["empresa"] = EMP_NOMBRE.get(emp)
            return res
        return guard(run)

    @app.get("/api/compras/bandeja")
    def bandeja(request: Request, company: str = "all", dias: int = 45):
        """Todo lo subido con su lectura y en qué paso está, de todas las empresas:
        albarán -> cuadrado con su pedido, entrada hecha y esperando su factura; factura -> cruzada con sus albaranes o marcada como gasto
        (entonces sale del panel: Mayte la valida desde los borradores de Odoo)."""
        u_, _ = ctx(request, company)
        solo_alb = solo_albaranes(u_)   # solo contabilidad y administrador ven facturas
        cids = TODAS
        dias = max(dias, 120)
        desde = time.time() - dias * 86400
        with con() as c:
            ds = [dict(r) for r in c.execute(("SELECT * FROM docs WHERE estado != 'descartado' AND subido >= ? AND empresa IN (%s)" + (" AND tipo='albaran'" if solo_alb else "") + " ORDER BY subido DESC")
                                              % ",".join("?" * len(cids)), [desde] + list(cids)).fetchall()]
            marcas = {r["move_id"]: {"tipo": r["tipo"], "usuario": r["usuario"], "nota": r["nota"]} for r in c.execute("SELECT * FROM factura_marcas").fetchall()}

        def run():
            for d in ds:
                d["lectura"] = json.loads(d["lectura"]) if d.get("lectura") else None
                d["compra"] = json.loads(d["compra"]) if d.get("compra") else None
                if d["lectura"] is None and d["fichero"]:
                    leer_en_segundo_plano(d["id"])
            # albaranes ya metidos por otra vía: pedido confirmado con el nº del documento como ref. del proveedor
            nums = {(d["lectura"] or {}).get("numero", "").strip(): d for d in ds if d["lectura"] and not d["compra"] and (d["lectura"].get("numero") or "").strip()}
            if nums:
                pos = odoo.search_read("purchase.order", [("partner_ref", "in", list(nums)), ("state", "in", ["purchase", "done"])], ["name", "partner_ref", "picking_ids"], company_ids=cids)
                for po in pos:
                    d = nums.get((po.get("partner_ref") or "").strip())
                    if d and d["tipo"] == "albaran":
                        d["compra"] = {"pedido": po["name"], "pedido_id": po["id"], "ya_estaba": True}
                        with lock, con() as c:
                            c.execute("UPDATE docs SET compra=? WHERE id=?", (json.dumps(d["compra"], ensure_ascii=False), d["id"]))
            # estado de las entradas de los pedidos
            po_ids = [d["compra"]["pedido_id"] for d in ds if d["compra"] and d["compra"].get("pedido_id")]
            pick = {}
            po_fact = {}
            if po_ids:
                for pk in odoo.search_read("stock.picking", [("purchase_id", "in", po_ids), ("picking_type_code", "=", "incoming")], ["name", "state", "purchase_id"], company_ids=cids):
                    pick.setdefault(pk["purchase_id"][0], []).append(pk)
                po_fact = {p["id"]: p["invoice_status"] for p in odoo.search_read("purchase.order", [("id", "in", po_ids)], ["invoice_status"], company_ids=cids)}
            corte, ocultos = corte_y_ocultos()
            cruzados = set(ocultos)   # pedidos cruzados con una factura de otra empresa (lo apunta el panel) u ocultados a mano
            for mk in marcas.values():
                if mk["tipo"] == "pedido":
                    try:
                        n = json.loads(mk.get("nota") or "{}")
                        cruzados.update(n.get("pedido_ids") or [n.get("pedido_id")])
                    except Exception:
                        pass
            # facturas en Odoo
            mids = [d["odoo_id"] for d in ds if d["odoo_model"] == "account.move" and d["odoo_id"]]
            FM = ["state", "name", "partner_id", "ref", "amount_total", "amount_untaxed", "invoice_date", "invoice_origin", "move_type"]
            mv = {m["id"]: m for m in odoo.search_read("account.move", [("id", "in", mids)], FM, company_ids=cids)} if mids else {}
            # factura borrada y rehecha en Odoo: volver a enlazarla por su nº
            for d in ds:
                if d["odoo_model"] == "account.move" and d["odoo_id"] and d["odoo_id"] not in mv and (d["lectura"] or {}).get("numero"):
                    otra = odoo.search_read("account.move", [("ref", "=ilike", d["lectura"]["numero"].strip()), ("move_type", "in", ["in_invoice", "in_refund"]),
                                                             ("state", "!=", "cancel")], FM, company_ids=cids, limit=1)
                    if otra:
                        mv[otra[0]["id"]] = otra[0]
                        d["odoo_id"] = otra[0]["id"]; mids.append(otra[0]["id"])
                        with lock, con() as c:
                            c.execute("UPDATE docs SET odoo_id=? WHERE id=?", (otra[0]["id"], d["id"]))
            ln = odoo.search_read("account.move.line", [("move_id", "in", mids), ("display_type", "=", "product")], ["move_id", "quantity", "purchase_line_id"], company_ids=cids) if mids else []
            pls = [l["purchase_line_id"][0] for l in ln if l.get("purchase_line_id")]
            pol = {p["id"]: p for p in odoo.search_read("purchase.order.line", [("id", "in", pls)], ["qty_received", "order_id"], company_ids=cids)} if pls else {}
            por_mv = {}
            for l in ln:
                por_mv.setdefault(l["move_id"][0], []).append(l)
            for d in ds:
                if d["odoo_model"] == "account.move" and d["odoo_id"] in mv and d["odoo_id"] not in REPARADAS:
                    REPARADAS.add(d["odoo_id"])
                    try:
                        if not arreglar_pdf_principal("account.move", d["odoo_id"], TODAS):
                            m_ = odoo.search_read("account.move", [("id", "=", d["odoo_id"])], ["message_main_attachment_id"], company_ids=TODAS)
                            if m_ and not m_[0].get("message_main_attachment_id") and d.get("fichero") and (carpeta / d["fichero"]).exists():
                                poner_pdf("account.move", d["odoo_id"], d["nombre"], (carpeta / d["fichero"]).read_bytes(), TODAS)
                    except Exception:
                        pass
            out = []
            for d in ds:
                lec = d["lectura"] or {}
                e = {"id": d["id"], "tipo": d["tipo"], "nombre": d["nombre"], "usuario": d["usuario"], "subido": d["subido"], "empresa": d["empresa"],
                     "proveedor": lec.get("proveedor") or "", "numero": lec.get("numero") or "", "fecha": lec.get("fecha") or "", "total": lec.get("total"),
                     "base": lec.get("base"), "tipo_leido": lec.get("tipo") or "", "odoo_id": d["odoo_id"], "compra": d["compra"], "acciones": []}
                if d["estado"] == "error":
                    e.update(paso="error", texto=d.get("nota") or "No se pudo subir a Odoo", acciones=["descartar"])
                elif d["lectura"] is None:
                    e.update(paso="leyendo", texto="Leyendo el PDF…")
                elif lec.get("error") and not d["odoo_id"]:
                    clave_mal = "401" in lec["error"] or "x-api-key" in lec["error"] or "clave" in lec["error"].lower()
                    e.update(paso="error", texto=("No se ha podido leer: la clave de Claude del panel no vale. Cámbiala en Ajustes → Clave de Claude y se leerá sola"
                                                  if clave_mal else "No he podido leer el PDF: " + lec["error"][:150] + (". Pon el proveedor a mano" if d["tipo"] == "factura" else "")),
                             acciones=(["proveedor"] if d["tipo"] == "factura" else []) + ["releer", "descartar"])
                elif d["tipo"] == "albaran":
                    if not d["compra"]:
                        e.update(paso="pendiente", texto="Falta cuadrarlo con su pedido de compra", acciones=["auto", "cuadrar", "descartar"])
                    else:
                        pk = pick.get(d["compra"].get("pedido_id"), [])
                        abiertas = [x["name"] for x in pk if x["state"] not in ("done", "cancel")]
                        suyas = d["compra"].get("recepciones") or []   # la entrada de ESTE albarán; lo que quede en otra entrada es lo que no vino
                        suya_hecha = bool(suyas) and all(x["state"] in ("done", "cancel") for x in pk if x["name"] in suyas) and any(x["name"] in suyas for x in pk)
                        if (pk and not abiertas) or suya_hecha or d.get("recepcion"):
                            pid_ = d["compra"].get("pedido_id")
                            facturado = d.get("factura_id") or pid_ in cruzados or po_fact.get(pid_) in ("invoiced", "no") or (corte and d["subido"] < corte_ts(corte))
                            if facturado:
                                e.update(paso="terminado", texto=f"Cuadrado con {d['compra']['pedido']}, recibido y cruzado con su factura"
                                         + (f" · lo que no vino sigue pendiente en {', '.join(abiertas)}" if abiertas else ""))
                            else:
                                e["acciones"] = ["ocultar"]
                                e.update(paso="sin_factura", texto=f"Entrada hecha ({d['compra']['pedido']}). Esperando la factura del proveedor para cruzarla"
                                         + (f" · lo que no vino sigue pendiente en {', '.join(abiertas)}" if abiertas else ""))
                        else:
                            e.update(paso="espera", texto=f"Cuadrado con {d['compra']['pedido']}. Falta validar la entrada {', '.join(abiertas) or ''} en la pestaña Recepciones",
                                     acciones=["fichas"])
                else:
                    m = mv.get(d["odoo_id"])
                    if not m and d["odoo_id"]:  # puede ser de una empresa que no está en el filtro: se mira en todas
                        otra = odoo.search_read("account.move", [("id", "=", d["odoo_id"])], FM, company_ids=TODAS)
                        m = otra[0] if otra else None
                    if not m and not d["odoo_id"]:
                        e.update(paso="pendiente", texto=f"No la he podido pasar a Odoo ({'el PDF parece ' + lec['tipo'] if lec.get('tipo') and lec.get('tipo') != 'factura' else 'sin datos suficientes'}): pon el proveedor a mano y se crea el borrador",
                                 acciones=["proveedor", "releer", "descartar"])
                    elif not m or m["state"] == "cancel":
                        e.update(paso="error", texto="La factura ya no está en Odoo (borrada o cancelada)", acciones=["descartar"])
                    elif m["state"] == "posted":
                        e.update(paso="terminado", texto=f"Contabilizada {m['name']}" + (f" · pedido {m['invoice_origin']}" if m.get("invoice_origin") else ""))
                    else:
                        ls = por_mv.get(m["id"], [])
                        con_po = [l for l in ls if l.get("purchase_line_id")]
                        pedidos = sorted({pol[l["purchase_line_id"][0]]["order_id"][1] for l in con_po if l["purchase_line_id"][0] in pol})
                        marca = marcas.get(m["id"])
                        e["marca"] = marca
                        e["pedidos"] = pedidos
                        if marca and marca["tipo"] == "pedido":
                            pn, rec = pedido_de_marca(marca)
                            e.update(paso="terminado", texto=f"Cruzada con {pn}. En borradores de Odoo para que Mayte la valide", acciones=["quitar_marca"])
                        elif marca:
                            e.update(paso="terminado", texto={"gasto": "Gasto, sin material", "validada": "Validada sin cruzar con albaranes"}.get(marca["tipo"], "Material marcado como recibido")
                                     + f" ({marca['usuario']}). En borradores de Odoo para que Mayte la valide",
                                     acciones=["quitar_marca"])
                        elif not con_po:
                            e.update(paso="pendiente", texto="Crúzala con sus albaranes (eliges en qué empresa se factura), márcala como gasto si no lleva material o valídala sin cruzar",
                                     acciones=["cruzar", "gasto", "validar", "cuadrar"])
                        else:
                            e.update(paso="terminado", texto=f"Cruzada con {', '.join(pedidos)}. En borradores de Odoo para que Mayte la valide")
                        if _num(lec.get("total")) < 0 and m.get("move_type") == "in_invoice":
                            e["texto"] += " · ⚠️ El PDF es un ABONO (importe negativo) pero en Odoo está como factura: hay que pasarla a factura rectificativa"
                        if not m.get("invoice_date") or not m.get("partner_id"):
                            e["texto"] += " · en Odoo falta " + ", ".join(x for x, v in (("proveedor", m.get("partner_id")), ("fecha", m.get("invoice_date"))) if not v)
                            if not m.get("partner_id") and "proveedor" not in e["acciones"]:
                                e["acciones"] = ["proveedor"] + [a for a in e["acciones"] if a != "cruzar"]
                    if m:
                        e["odoo_total"] = m["amount_total"]
                        e["proveedor"] = e["proveedor"] or (m.get("partner_id") or [0, ""])[1]
                if d.get("nota") and e.get("paso") in ("pendiente", "leyendo", "espera"):
                    e["aviso"] = d["nota"]
                if d["id"] in TRABAJANDO:
                    e["trabajando"] = True
                    e["acciones"] = [x for x in e["acciones"] if x != "auto"]
                out.append(e)
            return out
        return guard(run)

    def releer_fallidos():
        """Tras cambiar la clave de Claude: vuelve a leer los documentos que fallaron al leerse."""
        with lock, con() as c:
            ids = [r["id"] for r in c.execute("SELECT id, lectura, odoo_id FROM docs WHERE lectura LIKE '%\"error\"%' AND (odoo_id IS NULL OR odoo_id=0) AND estado!='descartado'").fetchall()]
            for i in ids:
                c.execute("UPDATE docs SET lectura=NULL WHERE id=?", (i,))
        for i in ids:
            leer_en_segundo_plano(i)
        return len(ids)

    app.state.releer_fallidos = releer_fallidos

    TRABAJANDO = set()

    def auto_en_marcha(did):
        if did in TRABAJANDO:
            return
        TRABAJANDO.add(did)
        try:
            auto_cuadrar(did)
        finally:
            TRABAJANDO.discard(did)

    @app.post("/api/compras/docs/{did}/auto")
    def doc_auto(did: str, request: Request):
        """Vuelve a intentar el cuadre automático (buscando en la web del fabricante lo que no se conozca)."""
        ctx(request, "all")
        _doc(did)
        threading.Thread(target=auto_en_marcha, args=(did,), daemon=True).start()
        return {"ok": True}

    @app.post("/api/compras/docs/{did}/releer")
    def doc_releer(did: str, request: Request):
        ctx(request, "all")
        with lock, con() as c:
            c.execute("UPDATE docs SET lectura=NULL WHERE id=?", (did,))
        leer_en_segundo_plano(did)
        return {"ok": True}

    # ---------- facturas recurrentes ----------
    @app.get("/api/compras/recurrentes")
    def recurrentes(request: Request, mes: str = "", company: str = "all"):
        _, cids = ctx(request, company)
        mes = mes or dt.date.today().strftime("%Y-%m")
        y, m = map(int, mes.split("-"))
        ini = dt.date(y, m, 1)
        fin = (ini + dt.timedelta(days=32)).replace(day=1)
        with con() as c:
            rs = [dict(r) for r in c.execute("SELECT * FROM recurrentes WHERE activo=1 AND empresa IN (%s) ORDER BY dia, partner_nombre"
                                              % ",".join("?" * len(cids)), cids).fetchall()]
            marcas = {r["rid"]: r["nota"] for r in c.execute("SELECT * FROM recurrentes_marcas WHERE mes=?", (mes,)).fetchall()}

        def run():
            pids = list({r["partner_id"] for r in rs if r["partner_id"]})
            mv = odoo.search_read("account.move", [("move_type", "=", "in_invoice"), ("state", "!=", "cancel"), ("partner_id", "in", pids),
                                                   "|", "&", ("invoice_date", ">=", ini.isoformat()), ("invoice_date", "<", fin.isoformat()),
                                                   "&", ("invoice_date", "=", False), ("create_date", ">=", ini.isoformat())],
                                  ["partner_id", "ref", "invoice_date", "amount_total", "company_id", "state"], company_ids=cids) if pids else []
            usados = set()
            hoy = dt.date.today()
            for r in rs:
                f = next((x for x in mv if x["partner_id"][0] == r["partner_id"] and x["company_id"][0] == r["empresa"] and x["id"] not in usados), None)
                if f:
                    usados.add(f["id"])
                    r.update(llegada=True, factura={"id": f["id"], "numero": f.get("ref") or "", "fecha": f.get("invoice_date") or "",
                                                    "total": f["amount_total"], "borrador": f["state"] == "draft"})
                elif r["id"] in marcas:
                    r.update(llegada=True, manual=marcas[r["id"]] or "Marcada a mano")
                else:
                    r["llegada"] = False
                    r["retraso"] = ini.year == hoy.year and ini.month == hoy.month and hoy.day > (r["dia"] or 31) or ini < hoy.replace(day=1)
            return {"mes": mes, "lista": rs}
        return guard(run)

    @app.post("/api/compras/recurrentes")
    async def recurrente_guardar(request: Request):
        u, cids = ctx(request)
        b = await request.json()
        emp = int(b.get("empresa") or cids[0])
        if emp not in cids:
            raise HTTPException(403, "Empresa no permitida")
        vals = (emp, b.get("empresa_nombre") or "", int(b["partner_id"]) if b.get("partner_id") else None, b.get("partner_nombre") or "",
                b.get("concepto") or "", float(b.get("importe") or 0), int(b.get("dia") or 0))
        with lock, con() as c:
            if b.get("id"):
                c.execute("UPDATE recurrentes SET empresa=?, empresa_nombre=?, partner_id=?, partner_nombre=?, concepto=?, importe=?, dia=? WHERE id=?",
                          vals + (int(b["id"]),))
            else:
                c.execute("INSERT INTO recurrentes (empresa, empresa_nombre, partner_id, partner_nombre, concepto, importe, dia) VALUES (?,?,?,?,?,?,?)", vals)
        return {"ok": True}

    @app.delete("/api/compras/recurrentes/{rid}")
    def recurrente_borrar(rid: int, request: Request):
        current_user(request)
        with lock, con() as c:
            c.execute("UPDATE recurrentes SET activo=0 WHERE id=?", (rid,))
        return {"ok": True}

    @app.post("/api/compras/recurrentes/{rid}/marca")
    async def recurrente_marca(rid: int, request: Request):
        current_user(request)
        b = await request.json()
        with lock, con() as c:
            if b.get("quitar"):
                c.execute("DELETE FROM recurrentes_marcas WHERE rid=? AND mes=?", (rid, b["mes"]))
            else:
                c.execute("INSERT OR REPLACE INTO recurrentes_marcas VALUES (?,?,?)", (rid, b["mes"], b.get("nota") or ""))
        return {"ok": True}

    @app.post("/api/compras/docs/{did}/poner_proveedor")
    async def poner_proveedor(did: str, request: Request):
        """Factura que no se ha leído bien: se elige el proveedor a mano (y empresa, nº y fecha). Si no estaba en Odoo, se crea el borrador con su PDF."""
        u, _ = ctx(request, "all")
        b = await request.json()
        pid = int(b.get("partner_id") or 0)
        if not pid:
            raise HTTPException(400, "Elige el proveedor")
        r = _doc(did)
        numero = (b.get("numero") or "").strip()
        fecha = (b.get("fecha") or "").strip()
        if fecha and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", fecha):
            raise HTTPException(400, "Fecha no válida")

        def run():
            prov = odoo.search_read("res.partner", [("id", "=", pid)], ["name"], company_ids=TODAS)[0]["name"]
            mid = r["odoo_id"] if r["odoo_model"] == "account.move" else None
            m = odoo.search_read("account.move", [("id", "=", mid)], ["state", "ref", "invoice_date", "company_id"], company_ids=TODAS) if mid else []
            if m and m[0]["state"] == "draft":
                v = {"partner_id": pid}
                if numero:
                    v["ref"] = numero
                if fecha:
                    v["invoice_date"] = fecha
                odoo.call("account.move", "write", [m[0]["company_id"][0]], ids=[mid], vals=v)
                emp = m[0]["company_id"][0]
            else:
                ya = factura_existente(pid, numero)
                if ya:   # ya la metió contabilidad (o entró por otro sitio): no se duplica, se enlaza
                    with lock, con() as c:
                        c.execute("UPDATE docs SET estado='en_odoo', odoo_model='account.move', odoo_id=?, empresa=?, nota=? WHERE id=?",
                                  (ya["id"], ya["company_id"][0], f"Esta factura ya estaba en Odoo ({ya['name'] or 'borrador'}): no se ha duplicado", did))
                    return {"ok": True, "ya_estaba": ya["name"] or "borrador", "factura_id": ya["id"]}
                emp = int(b.get("empresa") or 1)
                if emp not in (1, 4, 5):
                    raise HTTPException(400, "Elige la empresa")
                vals = {"move_type": "in_invoice", "journal_id": diario(emp, True), "partner_id": pid}
                if numero:
                    vals["ref"] = numero
                if fecha:
                    vals["invoice_date"] = fecha
                mid = odoo.call("account.move", "create", [emp], vals_list=[vals], context={"default_move_type": "in_invoice"})
                mid = mid[0] if isinstance(mid, list) else mid
                poner_pdf("account.move", mid, r["nombre"] or "factura.pdf", (carpeta / r["fichero"]).read_bytes(), [emp])
            try:
                vence_auto(mid)
            except Exception:
                pass
            try:
                lec = json.loads(r["lectura"] or "{}")
            except Exception:
                lec = {}
            if lec.get("error"):
                lec = {}
            lec.update({"tipo": "factura", "proveedor": prov})
            if numero:
                lec["numero"] = numero
            if fecha:
                lec["fecha"] = fecha
            with lock, con() as c:
                c.execute("UPDATE docs SET tipo='factura', estado='en_odoo', odoo_model='account.move', odoo_id=?, empresa=?, lectura=?, nota=NULL WHERE id=?",
                          (mid, emp, json.dumps(lec, ensure_ascii=False), did))
            return {"ok": True, "factura_id": mid, "proveedor": prov, "empresa": EMP_NOMBRE.get(emp)}
        return guard(run)

    # ---------- TABLERO DE CUADRE: por proveedor, albaranes recibidos sin factura frente a sus facturas ----------
    def tolerancia():
        with con() as c:
            r = c.execute("SELECT v FROM ajustes WHERE k='tolerancia_cuadre'").fetchone()
        try:
            return float(r["v"]) if r else 5.0
        except Exception:
            return 5.0

    def base_de_factura(mid, defecto):
        """La base de la factura tal como viene en el PDF (lectura del panel); si no, la del borrador de Odoo."""
        with con() as c:
            d = c.execute("SELECT lectura FROM docs WHERE odoo_model='account.move' AND odoo_id=? AND lectura IS NOT NULL", (mid,)).fetchone()
        try:
            lec = json.loads(d["lectura"]) if d else {}
            if lec.get("base") not in (None, "", 0):
                return round(float(lec["base"]), 2), "pdf"
        except Exception:
            pass
        return round(defecto or 0, 2), "odoo"

    def pendiente_pos(po_ids):
        """Base de lo recibido y aún sin facturar de esos pedidos de compra."""
        pls = odoo.search_read("purchase.order.line", [("order_id", "in", po_ids), ("display_type", "=", False)],
                               ["order_id", "qty_received", "qty_invoiced", "price_unit", "discount"], company_ids=TODAS) if po_ids else []
        imp = {}
        for l in pls:
            q = (l["qty_received"] or 0) - (l["qty_invoiced"] or 0)
            if q > 0:
                imp[l["order_id"][0]] = imp.get(l["order_id"][0], 0) + q * l["price_unit"] * (1 - (l.get("discount") or 0) / 100)
        return imp

    @app.get("/api/compras/tablero")
    def tablero(request: Request):
        u_, _ = ctx(request, "all")
        if solo_albaranes(u_) or not es_admin(u_):
            raise HTTPException(403, "Solo administración y contabilidad")
        return guard(datos_tablero)

    def datos_tablero():
        if True:
            hoy = dt.date.today()
            mias = {c["partner_id"][0] for c in odoo.search_read("res.company", [], ["partner_id"], company_ids=TODAS)}
            corte, ocultos = corte_y_ocultos()
            with con() as c:
                ya = set()
                marcas = {}
                for mk in c.execute("SELECT * FROM factura_marcas").fetchall():
                    marcas[mk["move_id"]] = dict(mk)
                    if mk["tipo"] == "pedido":
                        try:
                            n = json.loads(mk["nota"] or "{}")
                            ya.update(n.get("pedido_ids") or [n.get("pedido_id")])
                        except Exception:
                            pass
            ps = odoo.search_read("purchase.order", [("state", "in", ["purchase", "done"]), ("invoice_status", "=", "to invoice")],
                                  ["name", "date_order", "partner_ref", "partner_id", "company_id", "receipt_status", "date_approve"], company_ids=TODAS, limit=2000)
            ps = [p for p in ps if p["id"] not in ya and p["id"] not in ocultos and (not corte or (p["date_order"] or "")[:10] >= corte)]
            imp = pendiente_pos([p["id"] for p in ps])
            ps = [p for p in ps if imp.get(p["id"], 0) > 0.004]
            fac = odoo.search_read("account.move", [("move_type", "in", ["in_invoice", "in_refund"]), ("state", "=", "draft")],
                                   ["partner_id", "ref", "invoice_date", "invoice_date_due", "amount_untaxed", "amount_total", "company_id", "invoice_origin", "move_type", "create_date", "journal_id"],
                                   company_ids=TODAS, limit=500)
            pokj = set()
            for c_ in (1, 2, 4, 5):
                try:
                    if diario(c_, True) != diario(c_, False):
                        pokj.add(diario(c_, True))
                except Exception:
                    pass
            con_pedido = {l["move_id"][0] for l in odoo.search_read("account.move.line", [("move_id", "in", [f["id"] for f in fac]), ("purchase_line_id", "!=", False)],
                                                                     ["move_id"], company_ids=TODAS)} if fac else set()
            atts = {a["res_id"]: a["id"] for a in odoo.search_read("ir.attachment", [("res_model", "=", "account.move"), ("res_id", "in", [f["id"] for f in fac]),
                                                                                    ("mimetype", "=", "application/pdf")], ["res_id"], company_ids=TODAS)} if fac else {}
            refs = list({(f.get("ref") or "").strip() for f in fac if (f.get("ref") or "").strip()})
            dup = {}
            if refs:
                for m in odoo.search_read("account.move", [("move_type", "in", ["in_invoice", "in_refund"]), ("state", "!=", "cancel"), ("ref", "in", refs)],
                                          ["ref", "partner_id", "name", "state"], company_ids=TODAS):
                    dup.setdefault(((m.get("ref") or "").strip().lower(), (m.get("partner_id") or [0])[0]), []).append(m)
            pids = list({x["partner_id"][0] for x in ps + fac if x.get("partner_id")})
            com = {p["id"]: (p["commercial_partner_id"][0], p["commercial_partner_id"][1]) for p in odoo.search_read("res.partner", [("id", "in", pids)], ["commercial_partner_id"], company_ids=TODAS)} if pids else {}
            provs = {}

            def prov(pid):
                cid_, nom = com.get(pid, (pid, "?"))
                return provs.setdefault(cid_, {"id": cid_, "nombre": nom, "entre_empresas": cid_ in mias, "albaranes": [], "facturas": []})

            for p in ps:
                dias = (hoy - dt.date.fromisoformat((p.get("date_approve") or p["date_order"] or str(hoy))[:10])).days
                prov(p["partner_id"][0])["albaranes"].append({"id": p["id"], "pedido": p["name"], "albaran": p.get("partner_ref") or "", "fecha": (p["date_order"] or "")[:10],
                                                              "base": round(imp[p["id"]], 2), "empresa_id": p["company_id"][0], "empresa": EMP_NOMBRE.get(p["company_id"][0], ""),
                                                              "recibido": p.get("receipt_status"), "dias": dias})
            gastos, sin_prov, por_ok = [], [], []
            for f in fac:
                mk = marcas.get(f["id"]) or {}
                if mk.get("tipo") == "quitada":   # quitada de la lista a mano (ya hecha por otro lado, etc.)
                    continue
                base, fuente = base_de_factura(f["id"], f["amount_untaxed"])
                sg = -1 if f["move_type"] == "in_refund" else 1
                x = {"id": f["id"], "numero": f.get("ref") or "", "fecha": f.get("invoice_date") or "", "vence": f.get("invoice_date_due") or "",
                     "base": round(sg * base, 2), "base_fuente": fuente, "base_odoo": round(sg * f["amount_untaxed"], 2), "total": round(sg * f["amount_total"], 2),
                     "empresa_id": f["company_id"][0], "empresa": EMP_NOMBRE.get(f["company_id"][0], ""), "pdf": atts.get(f["id"]), "abono": sg < 0,
                     "cuadrada": f["id"] in con_pedido or mk.get("tipo") in ("pedido", "recibido", "sin_cruzar", "validada"), "marca": mk.get("tipo") or "",
                     "pedidos": f.get("invoice_origin") or "", "proveedor": (f.get("partner_id") or [0, ""])[1],
                     "pendiente_ok": (f.get("journal_id") or [0])[0] in pokj}
                por_ok.append(x) if x["pendiente_ok"] else None
                otras = [m for m in dup.get(((f.get("ref") or "").strip().lower(), (f.get("partner_id") or [0])[0]), []) if m["id"] != f["id"]]
                if otras:
                    x["duplicada"] = ", ".join((m["name"] if m["name"] and m["name"] != "/" else "otro borrador") + (" contabilizada" if m["state"] == "posted" else "") for m in otras)
                if not f.get("partner_id"):
                    sin_prov.append(x)
                elif mk.get("tipo") == "gasto":
                    gastos.append(x)
                else:
                    prov(f["partner_id"][0])["facturas"].append(x)
            # facturas YA CONTABILIZADAS en Odoo sin enlazar a los albaranes (las metió contabilidad a mano): se proponen sus albaranes por importe
            tol = tolerancia()
            con_alb = [pv for pv in provs.values() if pv["albaranes"] and not pv["entre_empresas"]]
            if con_alb:
                with con() as c:
                    usadas = {r["move_id"] for r in c.execute("SELECT move_id FROM fac_usadas").fetchall()}
                desde = min(a["fecha"] for pv in con_alb for a in pv["albaranes"] if a["fecha"]) or str(hoy)
                desde = str(dt.date.fromisoformat(desde) - dt.timedelta(days=10))
                post = odoo.search_read("account.move", [("move_type", "in", ["in_invoice", "in_refund"]), ("state", "=", "posted"), ("invoice_date", ">=", desde),
                                                         ("partner_id", "child_of", [pv["id"] for pv in con_alb]), ("invoice_origin", "in", [False, ""])],
                                        ["partner_id", "ref", "name", "invoice_date", "invoice_date_due", "amount_untaxed", "amount_total", "move_type", "company_id", "payment_state"],
                                        company_ids=TODAS, limit=1000)
                post = [m for m in post if m["id"] not in usadas]
                if post:
                    enl = {l["move_id"][0] for l in odoo.search_read("account.move.line", [("move_id", "in", [m["id"] for m in post]), ("purchase_line_id", "!=", False)], ["move_id"], company_ids=TODAS)}
                    post = [m for m in post if m["id"] not in enl]
                    patt = {a["res_id"]: a["id"] for a in odoo.search_read("ir.attachment", [("res_model", "=", "account.move"), ("res_id", "in", [m["id"] for m in post]),
                                                                                             ("mimetype", "=", "application/pdf")], ["res_id"], company_ids=TODAS)}
                    pc = {p["id"]: p["commercial_partner_id"][0] for p in odoo.search_read("res.partner", [("id", "in", list({m["partner_id"][0] for m in post}))], ["commercial_partner_id"], company_ids=TODAS)}
                    for pv in con_alb:
                        mias_f = sorted([m for m in post if pc.get(m["partner_id"][0]) == pv["id"]], key=lambda m: m["invoice_date"])
                        libres = {a["id"]: a for a in pv["albaranes"]}
                        lista = []
                        for m in mias_f:
                            sg = -1 if m["move_type"] == "in_refund" else 1
                            sug = emparejar(sg * m["amount_untaxed"], m["invoice_date"], list(libres.values()), tol)
                            for i in sug:
                                libres.pop(i, None)
                            lista.append({"id": m["id"], "numero": m.get("ref") or m["name"], "asiento": m["name"], "fecha": m["invoice_date"], "vence": m.get("invoice_date_due") or "",
                                          "base": round(sg * m["amount_untaxed"], 2), "total": round(sg * m["amount_total"], 2), "pdf": patt.get(m["id"]),
                                          "empresa": EMP_NOMBRE.get(m["company_id"][0], ""), "pagada": m.get("payment_state") in ("paid", "in_payment"), "sugeridos": sug})
                        # primero las que tienen pareja, luego las demás (pueden ser de albaranes ya facturados antes o de gastos)
                        pv["contabilizadas"] = sorted(lista, key=lambda f: (not f["sugeridos"], f["fecha"]))
            emails = {p["id"]: p.get("email") or "" for p in odoo.search_read("res.partner", [("id", "in", list(provs))], ["email"], company_ids=TODAS)} if provs else {}
            # proveedores con facturas y sin ningún albarán pendiente ni pedido: son gastos (luz, renting, teléfono…), a validar aparte
            out = []
            with con() as c:
                plz = {r["partner_id"]: r["dias"] for r in c.execute("SELECT partner_id, dias FROM prov_plazo").fetchall()}
            for pv in provs.values():
                pv["email"] = emails.get(pv["id"], "")
                pv["plazo"] = plz.get(pv["id"])
                pv.setdefault("contabilizadas", [])
                pv["n_parejas"] = sum(1 for f in pv["contabilizadas"] if f["sugeridos"])
                pend = [f for f in pv["facturas"] if not f["cuadrada"]]
                if not pv["albaranes"] and pend and not pv["entre_empresas"]:
                    for f in pend:
                        f["sugerido_gasto"] = True
                    gastos += pend
                    pv["facturas"] = [f for f in pv["facturas"] if f["cuadrada"]]
                pend = [f for f in pv["facturas"] if not f["cuadrada"]]
                if not pv["albaranes"] and not pend:   # nada que hacer con este proveedor (lo ya cuadrado espera solo a contabilidad)
                    continue
                viejo = max([a["dias"] for a in pv["albaranes"]] or [0])
                pv["base_albaranes"] = round(sum(a["base"] for a in pv["albaranes"]), 2)
                pv["base_facturas"] = round(sum(f["base"] for f in pend), 2)
                pv["dias_max"] = viejo
                pv["semaforo"] = ("verde" if not pend and not pv["albaranes"] else
                                  "naranja" if pend and pv["albaranes"] else
                                  "azul" if pv["n_parejas"] else
                                  "rojo" if (pend and not pv["albaranes"]) or viejo > 30 else "gris")
                out.append(pv)
            orden = {"naranja": 0, "azul": 1, "rojo": 2, "gris": 3, "verde": 4}
            out.sort(key=lambda p: (p["entre_empresas"], orden[p["semaforo"]], -p["base_facturas"], -p["base_albaranes"]))
            return {"proveedores": out, "gastos": sorted(gastos, key=lambda f: f["fecha"] or ""), "sin_proveedor": sin_prov, "tolerancia": tolerancia(),
                    "por_ok": sorted(por_ok, key=lambda f: (not f["cuadrada"], f["proveedor"], f["fecha"] or "")),
                    "resumen": {"albaranes": sum(len(p["albaranes"]) for p in out if not p["entre_empresas"]),
                                "base_albaranes": round(sum(p["base_albaranes"] for p in out if not p["entre_empresas"]), 2),
                                "facturas": sum(1 for p in out for f in p["facturas"] if not f["cuadrada"]) + len(sin_prov), "gastos": len(gastos),
                                "parejas": sum(p["n_parejas"] for p in out),
                                "alb_con_pareja": sum(len(f["sugeridos"]) for p in out for f in p["contabilizadas"])}}

    def emparejar(base, fecha, albs, tol):
        """Albaranes que suman la base de la factura (dentro del margen): uno solo, una racha seguida por fecha o una combinación de hasta 5.
        Solo albaranes de hasta 75 días antes de la factura (o 7 después). Se prefiere el menor número de albaranes y los más cercanos en fecha."""
        import itertools
        try:
            f = dt.date.fromisoformat(fecha)
        except Exception:
            return []
        cand = [a for a in albs if a["fecha"] and -7 <= (f - dt.date.fromisoformat(a["fecha"])).days <= 75]
        cand.sort(key=lambda a: a["fecha"])
        if not cand or base <= 0:
            return []
        lim = min(tol, max(0.5, abs(base) * 0.01))   # en importes pequeños no se acepta un margen de 5 € entero
        dist = lambda a: abs((f - dt.date.fromisoformat(a["fecha"])).days)
        uno = sorted([a for a in cand if abs(a["base"] - base) <= lim], key=lambda a: (abs(a["base"] - base), dist(a)))
        if uno:
            return [uno[0]["id"]]
        mejor = None
        for i in range(len(cand)):           # rachas seguidas (factura mensual de varios albaranes)
            s = 0
            for j in range(i, len(cand)):
                s += cand[j]["base"]
                if abs(s - base) <= lim and j > i:
                    k = [a["id"] for a in cand[i:j + 1]]
                    if not mejor or len(k) < len(mejor):
                        mejor = k
                if s > base + lim:
                    break
        if mejor:
            return mejor
        cerca = sorted(cand, key=dist)[:14]
        for n in range(2, 6):
            for comb in itertools.combinations(cerca, n):
                if abs(sum(a["base"] for a in comb) - base) <= lim:
                    return [a["id"] for a in comb]
        return []

    def dar_facturados(move_id, po_ids, u):
        m = odoo.search_read("account.move", [("id", "=", move_id)], ["name", "ref"], company_ids=TODAS)
        ref = (m[0].get("ref") or m[0]["name"]) if m else str(move_id)
        with lock, con() as c:
            for i in po_ids:
                c.execute("INSERT OR REPLACE INTO po_ocultos VALUES (?,?,?)", (i, u, time.time()))
            c.execute("INSERT OR REPLACE INTO fac_usadas VALUES (?,?,?,?)", (move_id, json.dumps(po_ids), u, time.time()))
        for po in odoo.search_read("purchase.order", [("id", "in", po_ids)], ["company_id"], company_ids=TODAS):
            try:
                odoo.call("purchase.order", "message_post", [po["company_id"][0]], ids=[po["id"]], body=f"Facturado en la factura del proveedor {ref} (ya contabilizada). Cuadrado en el panel por {u}.")
            except Exception:
                pass
        return ref

    @app.post("/api/compras/tablero/ya_facturado")
    async def tablero_ya_facturado(request: Request):
        """{move_id, pedido_ids} o {todas: true}: albaranes ya facturados en una factura contabilizada → dejan de salir como pendientes.
        Con move_id y sin pedidos: la factura no es de ningún albarán pendiente y se quita de la lista."""
        u, _ = ctx(request, "all")
        b = await request.json()

        def run():
            if b.get("todas"):
                t = datos_tablero()
                n, alb = 0, 0
                for p in t["proveedores"]:
                    for f in p.get("contabilizadas") or []:
                        if f["sugeridos"]:
                            dar_facturados(f["id"], f["sugeridos"], u)
                            n += 1
                            alb += len(f["sugeridos"])
                return {"ok": True, "facturas": n, "albaranes": alb}
            mid = int(b.get("move_id") or 0)
            pos = [int(x) for x in b.get("pedido_ids") or []]
            return {"ok": True, "factura": dar_facturados(mid, pos, u), "albaranes": len(pos)}
        return guard(run)

    with con() as _c:
        _c.execute("CREATE TABLE IF NOT EXISTS fac_usadas (move_id INTEGER PRIMARY KEY, po_ids TEXT, usuario TEXT, cuando REAL)")

    def poner_vence(mid, vence):
        if not vence:   # sin fecha a mano: la del plazo del proveedor
            try:
                vence_auto(mid)
            except Exception:
                pass
            return
        m = odoo.search_read("account.move", [("id", "=", mid)], ["company_id"], company_ids=TODAS)[0]
        odoo.call("account.move", "write", [m["company_id"][0]], ids=[mid], vals={"invoice_payment_term_id": False, "invoice_date_due": vence})

    @app.post("/api/compras/tablero/tolerancia")
    async def tablero_tolerancia(request: Request):
        u_, _ = ctx(request, "all")
        if not es_admin(u_):
            raise HTTPException(403)
        v = float((await request.json()).get("euros") or 0)
        with lock, con() as c:
            c.execute("INSERT OR REPLACE INTO ajustes VALUES ('tolerancia_cuadre', ?)", (str(max(0, v)),))
        return {"ok": True}

    @app.post("/api/compras/tablero/cuadrar")
    async def tablero_cuadrar(request: Request):
        """{factura_id, pedido_ids, empresa?, base_factura, vence, forzar}: la FACTURA manda. Se cruza con esos albaranes y, si lo recibido no da
        lo mismo que la factura, la diferencia va en una línea de ajuste (dentro del margen de tolerancia, o si se fuerza tras revisarlo)."""
        u, _ = ctx(request, "all")
        b = await request.json()
        mid = int(b.get("factura_id") or 0)
        po_ids = [int(x) for x in b.get("pedido_ids") or [] if x]
        if not mid or not po_ids:
            raise HTTPException(400, "Marca la factura y al menos un albarán")

        def run():
            m0 = odoo.search_read("account.move", [("id", "=", mid), ("state", "=", "draft")], ["amount_untaxed", "company_id", "move_type"], company_ids=TODAS)
            if not m0:
                raise HTTPException(400, "La factura ya no está en borrador")
            base_fac = float(b.get("base_factura") or base_de_factura(mid, m0[0]["amount_untaxed"])[0])
            imp = pendiente_pos(po_ids)
            base_alb = round(sum(imp.values()), 2)
            diff = round(base_fac - base_alb, 2)
            tol = tolerancia()
            if abs(diff) > tol and not b.get("forzar"):
                return {"ok": False, "diferencia": diff, "tolerancia": tol, "base_factura": base_fac, "base_albaranes": base_alb}
            pco = odoo.search_read("purchase.order", [("id", "in", po_ids)], ["company_id"], company_ids=TODAS)
            emp = int(b.get("empresa") or 0) or pco[0]["company_id"][0]
            nuevo = factura_a_empresa(mid, emp, u)
            res = enlazar_factura(nuevo, po_ids, u)
            ajuste = 0
            if "base_pedido" not in res and abs(diff) >= 0.01:   # mismas empresas: las líneas son las del pedido → se ajusta a lo que dice la factura
                ln = odoo.search_read("account.move.line", [("move_id", "=", nuevo), ("display_type", "=", "product")], ["account_id", "tax_ids"], company_ids=TODAS, limit=1)
                vals = {"name": "Ajuste a la factura del proveedor (redondeos / diferencia con los albaranes)", "quantity": 1, "price_unit": diff}
                if ln:
                    vals.update(account_id=ln[0]["account_id"][0], tax_ids=[[6, 0, ln[0].get("tax_ids") or []]])
                odoo.call("account.move", "write", [emp], ids=[nuevo], vals={"invoice_line_ids": [[0, 0, vals]]}, context={"default_move_type": m0[0]["move_type"]})
                ajuste = diff
            poner_vence(nuevo, b.get("vence"))
            with lock, con() as c:
                c.execute("INSERT OR REPLACE INTO factura_marcas VALUES (?,?,?,?,?)", (nuevo, "validada", u, time.time(),
                          json.dumps({"pedido_ids": po_ids, "ajuste": ajuste, "base_factura": base_fac, "base_albaranes": base_alb})))
            ok_juan(nuevo)
            try:
                odoo.call("account.move", "message_post", [emp], ids=[nuevo], body=f"Cuadrada en el panel por {u} con {res.get('pedido')}: base factura {base_fac:.2f} €, "
                          f"albaranes {base_alb:.2f} €" + (f", ajuste {ajuste:+.2f} €" if ajuste else "") + (f". Vence {b.get('vence')}" if b.get("vence") else "") + ". Queda en borrador para contabilidad.")
            except Exception:
                pass
            t = odoo.search_read("account.move", [("id", "=", nuevo)], ["amount_untaxed", "amount_total"], company_ids=TODAS)[0]
            return {"ok": True, "factura_id": nuevo, "ajuste": ajuste, "base": t["amount_untaxed"], "total": t["amount_total"], "pedido": res.get("pedido")}
        return guard(run)

    @app.post("/api/compras/facturas/{mid}/doc")
    def factura_doc(mid: int, request: Request):
        """El documento del panel de esta factura (para cruzarla con el pedido de compra). Si entró por otra vía, se crea con su PDF de Odoo."""
        u, _ = ctx(request, "all")
        with con() as c:
            r = c.execute("SELECT id FROM docs WHERE odoo_model='account.move' AND odoo_id=? AND estado!='descartado' ORDER BY subido DESC LIMIT 1", (mid,)).fetchone()
        if r:
            return {"id": r["id"]}

        def run():
            m = odoo.search_read("account.move", [("id", "=", mid)], ["company_id", "ref", "partner_id"], company_ids=TODAS)
            if not m:
                raise HTTPException(404, "No encuentro la factura")
            at = odoo.search_read("ir.attachment", [("res_model", "=", "account.move"), ("res_id", "=", mid), ("mimetype", "=", "application/pdf")],
                                  ["name", "datas"], company_ids=TODAS, limit=1)
            if not at:
                raise HTTPException(400, "La factura no tiene PDF en Odoo: no se puede leer")
            did = secrets.token_hex(8)
            carpeta.mkdir(parents=True, exist_ok=True)
            (carpeta / f"{did}.pdf").write_bytes(base64.b64decode(at[0]["datas"]))
            with lock, con() as c:
                c.execute("INSERT INTO docs (id, tipo, nombre, fichero, empresa, subido, usuario, estado, odoo_model, odoo_id, nota) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                          (did, "factura", at[0]["name"] or "factura.pdf", f"{did}.pdf", m[0]["company_id"][0], time.time(), u, "en_odoo", "account.move", mid, None))
            return {"id": did}
        return guard(run)

    @app.post("/api/compras/tablero/quitar")
    async def tablero_quitar(request: Request):
        """{factura_id, motivo}: deja de salir en la lista sin tocarla en Odoo (sigue en «Pendiente OK Juan», Mayte no la ve)."""
        u, _ = ctx(request, "all")
        b = await request.json()
        mid = int(b.get("factura_id") or 0)
        motivo = (b.get("motivo") or "").strip()[:200] or "Quitada de la lista"
        with lock, con() as c:
            c.execute("INSERT OR REPLACE INTO factura_marcas VALUES (?,?,?,?,?)", (mid, "quitada", u, time.time(), motivo))
        try:
            m = odoo.search_read("account.move", [("id", "=", mid)], ["company_id"], company_ids=TODAS)[0]
            odoo.call("account.move", "message_post", [m["company_id"][0]], ids=[mid], body=f"Quitada de la lista del panel por {u}: {motivo}",
                      message_type="comment", subtype_xmlid="mail.mt_note")
        except Exception:
            pass
        return {"ok": True}

    @app.post("/api/compras/tablero/no_nuestra")
    async def tablero_no_nuestra(request: Request):
        """{factura_id, motivo}: factura que no es nuestra (p. ej. a nombre de Folder Papelerías, somos intermediarios):
        se cancela el borrador en Odoo con una nota y se descarta en Compras. Mayte no la ve."""
        u, _ = ctx(request, "all")
        b = await request.json()
        mid = int(b.get("factura_id") or 0)
        motivo = (b.get("motivo") or "").strip()[:200] or "No es factura nuestra (va a nombre de otro: somos intermediarios)"

        def run():
            m = odoo.search_read("account.move", [("id", "=", mid), ("move_type", "in", ["in_invoice", "in_refund"])], ["state", "company_id"], TODAS)
            if not m:
                raise HTTPException(404, "No encuentro la factura")
            if m[0]["state"] != "draft":
                raise HTTPException(400, "Ya está contabilizada: eso lo tiene que anular contabilidad")
            cid = m[0]["company_id"][0]
            odoo.call("account.move", "button_cancel", [cid], ids=[mid])
            try:
                odoo.call("account.move", "message_post", [cid], ids=[mid], body=f"Cancelada desde el panel por {u}: {motivo}",
                          message_type="comment", subtype_xmlid="mail.mt_note")
            except Exception:
                pass
            with lock, con() as c:
                c.execute("UPDATE docs SET estado='descartado', nota=? WHERE odoo_model='account.move' AND odoo_id=?", (motivo, mid))
                c.execute("INSERT OR REPLACE INTO factura_marcas VALUES (?,?,?,?,?)", (mid, "no_nuestra", u, time.time(), motivo))
            return {"ok": True}
        return guard(run)

    @app.post("/api/compras/tablero/gasto")
    async def tablero_gasto(request: Request):
        """{factura_id, vence}: factura de gasto (sin albarán) revisada: queda en borrador, marcada y con su vencimiento."""
        u, _ = ctx(request, "all")
        b = await request.json()
        mid = int(b.get("factura_id") or 0)

        def run():
            poner_vence(mid, b.get("vence"))
            with lock, con() as c:
                c.execute("INSERT OR REPLACE INTO factura_marcas VALUES (?,?,?,?,?)", (mid, "gasto", u, time.time(), "validada como gasto en el tablero"))
            ok_juan(mid)
            return {"ok": True}
        return guard(run)

    @app.post("/api/compras/tablero/proveedor")
    async def tablero_proveedor(request: Request):
        """{factura_id, partner_id}: ponerle el proveedor a una factura en borrador que llegó sin él."""
        ctx(request, "all")
        b = await request.json()

        def run():
            m = odoo.search_read("account.move", [("id", "=", int(b["factura_id"])), ("state", "=", "draft")], ["company_id"], company_ids=TODAS)
            if not m:
                raise HTTPException(400, "La factura ya no está en borrador")
            odoo.call("account.move", "write", [m[0]["company_id"][0]], ids=[m[0]["id"]], vals={"partner_id": int(b["partner_id"])})
            try:
                vence_auto(m[0]["id"])
            except Exception:
                pass
            return {"ok": True}
        return guard(run)

    @app.get("/api/compras/plazos")
    async def plazos_lista(request: Request):
        ctx(request, "all")
        with con() as c:
            rs = [dict(r) for r in c.execute("SELECT partner_id, dias, usuario, cuando FROM prov_plazo").fetchall()]
        if rs:
            nom = {p["id"]: p["name"] for p in odoo.search_read("res.partner", [("id", "in", [r["partner_id"] for r in rs])], ["name"], company_ids=TODAS)}
            for r in rs:
                r["nombre"] = nom.get(r["partner_id"], "?")
        return sorted(rs, key=lambda r: r["nombre"])

    @app.post("/api/compras/plazos")
    async def plazos_poner(request: Request):
        """{partner_id, dias}: plazo de pago del proveedor (días desde la fecha de factura). dias vacío = quitarlo.
        Se aplica a sus facturas en borrador y, desde ahora, a las que entren."""
        u, _ = ctx(request, "all")
        b = await request.json()
        pid = int(b.get("partner_id") or 0)
        if not pid:
            raise HTTPException(400, "Falta el proveedor")
        d = b.get("dias")

        def run():
            cp = _comercial(pid)
            with lock, con() as c:
                if d in (None, ""):
                    c.execute("DELETE FROM prov_plazo WHERE partner_id IN (?, ?)", (pid, cp))
                    return {"ok": True, "aplicadas": 0}
                c.execute("INSERT OR REPLACE INTO prov_plazo VALUES (?,?,?,?)", (cp, max(0, int(d)), u, time.time()))
            bor = odoo.search_read("account.move", [("partner_id", "child_of", cp), ("move_type", "in", ["in_invoice", "in_refund"]), ("state", "=", "draft")],
                                   ["id"], company_ids=TODAS, limit=200)
            n = sum(1 for m in bor if vence_auto(m["id"]))
            return {"ok": True, "aplicadas": n}
        return guard(run)

    @app.post("/api/compras/tablero/sin_cruzar")
    async def tablero_sin_cruzar(request: Request):
        """{factura_id, vence, motivo, pedido_ids?}: factura revisada que no se cruza con albaranes (por el motivo que sea): queda en borrador
        para contabilidad, con su vencimiento; y si se indican, esos albaranes se dan por pasados."""
        u, _ = ctx(request, "all")
        b = await request.json()
        mid = int(b.get("factura_id") or 0)

        def run():
            poner_vence(mid, b.get("vence"))
            pos = [int(x) for x in b.get("pedido_ids") or []]
            with lock, con() as c:
                c.execute("INSERT OR REPLACE INTO factura_marcas VALUES (?,?,?,?,?)", (mid, "sin_cruzar", u, time.time(), json.dumps({"motivo": b.get("motivo") or "", "pedido_ids": pos})))
                for i in pos:
                    c.execute("INSERT OR REPLACE INTO po_ocultos VALUES (?,?,?)", (i, u, time.time()))
            ok_juan(mid)
            try:
                m = odoo.search_read("account.move", [("id", "=", mid)], ["company_id"], company_ids=TODAS)[0]
                odoo.call("account.move", "message_post", [m["company_id"][0]], ids=[mid], body=f"Validada en el panel por {u} sin cruzar con albaranes" + (f": {b.get('motivo')}" if b.get("motivo") else "") + ". Queda en borrador para contabilidad.")
            except Exception:
                pass
            return {"ok": True}
        return guard(run)

    @app.post("/api/compras/tablero/vence")
    async def tablero_vence(request: Request):
        ctx(request, "all")
        b = await request.json()
        return guard(lambda: (poner_vence(int(b.get("factura_id") or 0), b.get("vence")), {"ok": True})[1])

    @app.get("/api/compras/recibidas")
    def recibidas(request: Request, dias: int = 3, company: str = "all"):
        """Entradas de proveedor ya recibidas estos días (a mano o solas al subir el albarán), para ver para quién es lo que ha llegado."""
        _, cids = ctx(request, company)

        def run():
            desde = (dt.datetime.utcnow() - dt.timedelta(days=dias)).strftime("%Y-%m-%d %H:%M:%S")
            pk = odoo.search_read("stock.picking", [("picking_type_code", "=", "incoming"), ("state", "=", "done"), ("date_done", ">=", desde), ("purchase_id", "!=", False)],
                                  ["name", "partner_id", "origin", "date_done", "purchase_id", "company_id", "move_ids"], company_ids=cids, order="date_done desc", limit=60)
            propias = ("DISTRIPLUS", "LOGIPAPER", "INGRAF", "FERMASA")
            por_pk = {}
            with con() as c:
                for d in c.execute("SELECT id, recepcion FROM docs WHERE recepcion IS NOT NULL").fetchall():
                    try:
                        rc = json.loads(d["recepcion"])
                        por_pk[rc.get("picking_id")] = {"doc": d["id"], "por": rc.get("por") or ""}
                    except Exception:
                        pass
                for d in c.execute("SELECT id, odoo_id FROM docs WHERE odoo_model='stock.picking' AND odoo_id IS NOT NULL").fetchall():
                    por_pk.setdefault(d["odoo_id"], {"doc": d["id"], "por": ""})
            out = []
            for p in pk:
                prov = (p.get("partner_id") or [0, ""])[1] or ""
                if any(x in prov.upper() for x in propias) or p["name"].startswith("IMPT/"):
                    continue
                x = por_pk.get(p["id"]) or {}
                out.append({"id": p["id"], "ref": p["name"], "proveedor": prov, "pedido": p["purchase_id"][1], "origen": p.get("origin") or "",
                            "cuando": p["date_done"], "lineas": len(p.get("move_ids") or []), "doc": x.get("doc"), "solo": x.get("por") == "con el albarán"})
            return out
        return guard(run)

    @app.get("/api/compras/servir_picking/{pid}")
    def servir_picking(pid: int, request: Request):
        """Para quién es lo que entró en esa recepción: pedidos de clientes y tiendas que lo esperaban."""
        _, cids = ctx(request, "all")

        def run():
            pr = {m["product_id"][0] for m in odoo.search_read("stock.move", [("picking_id", "=", pid), ("quantity", ">", 0)], ["product_id"], company_ids=TODAS)}
            return calc_servir(pr, cids)[1] if pr else []
        return guard(run)

    @app.post("/api/compras/docs/{did}/es_de")
    async def doc_es_de(did: str, request: Request):
        """{picking}: el albarán se subió después de validar la recepción en Odoo: se adjunta a esa recepción y sale de 'por recibir'."""
        u, _ = ctx(request, "all")
        b = await request.json()

        def run():
            pk = odoo.search_read("stock.picking", ["|", ("name", "=", str(b.get("picking") or "")), ("id", "=", int(b.get("picking_id") or 0))],
                                  ["company_id", "name"], company_ids=TODAS)
            if not pk:
                raise HTTPException(404, "Recepción no encontrada")
            with con() as c:
                r = c.execute("SELECT fichero, nombre FROM docs WHERE id=?", (did,)).fetchone()
            if not r:
                raise HTTPException(404, "Documento no encontrado")
            poner_pdf("stock.picking", pk[0]["id"], r["nombre"] or "albaran.pdf", (carpeta / r["fichero"]).read_bytes(), [pk[0]["company_id"][0]])
            with lock, con() as c:
                c.execute("UPDATE docs SET estado='recibido', odoo_model='stock.picking', odoo_id=?, nota=? WHERE id=?",
                          (pk[0]["id"], f"Recepción {pk[0]['name']} (enlazado por {u})", did))
            return {"ok": True, "recepcion": pk[0]["name"]}
        return guard(run)

    @app.get("/api/compras/proveedores")
    def proveedores(request: Request, q: str = "", company: str = "all"):
        _, cids = ctx(request, company)
        if len(q.strip()) < 2:
            return []
        return guard(lambda: odoo.search_read("res.partner", ["|", ("name", "ilike", q), ("vat", "ilike", q)], ["display_name", "vat"],
                                              company_ids=cids, limit=12))


def setup_fotos(app, *, odoo, current_user, scope, guard):
    """Subir el Excel de un proveedor con fotos incrustadas (como el de Depesche) y ponerlas en los artículos por EAN."""
    import io
    import zipfile
    import xml.etree.ElementTree as ET
    from fastapi.responses import HTMLResponse

    NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
          "xdr": "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing",
          "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
          "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}

    def leer_excel(datos):
        z = zipfile.ZipFile(io.BytesIO(datos))
        ss = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", NS):
                ss.append("".join(t.text or "" for t in si.iter("{%s}t" % NS["m"])))
        sheet = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
        filas = {}
        for row in sheet.iter("{%s}row" % NS["m"]):
            n = int(row.get("r"))
            for c in row.findall("m:c", NS):
                col = re.match(r"[A-Z]+", c.get("r")).group(0)
                v = c.find("m:v", NS)
                val = (v.text if v is not None else "") or ""
                if c.get("t") == "s" and val:
                    val = ss[int(val)]
                elif c.get("t") == "inlineStr":
                    val = "".join(t.text or "" for t in c.iter("{%s}t" % NS["m"]))
                filas.setdefault(n, {})[col] = val.strip()
        cab = filas.get(1, {})
        col_ean = next((k for k, v in cab.items() if "EAN" in v.upper() or "BARRAS" in v.upper()), None)
        col_ref = next((k for k, v in cab.items() if v.upper().replace(".", "") in ("ART NO", "ARTNO", "REF", "REFERENCIA", "CÓDIGO", "CODIGO")), None)
        # imágenes y su fila
        rels = ET.fromstring(z.read("xl/drawings/_rels/drawing1.xml.rels"))
        rid2f = {r.get("Id"): "xl/drawings/" + r.get("Target") for r in rels}
        dr = ET.fromstring(z.read("xl/drawings/drawing1.xml"))
        fotos = []
        for anc in list(dr):
            fr = anc.find("xdr:from", NS)
            blip = anc.find(".//a:blip", NS)
            if fr is None or blip is None:
                continue
            fila = int(fr.find("xdr:row", NS).text) + 1
            f = rid2f.get(blip.get("{%s}embed" % NS["r"]), "")
            f = f.replace("xl/drawings/../", "xl/")
            if f in z.namelist():
                fotos.append((fila, z.read(f)))
        return [{"fila": fi, "ean": filas.get(fi, {}).get(col_ean, "") if col_ean else "", "ref": filas.get(fi, {}).get(col_ref, "") if col_ref else "",
                 "foto": b} for fi, b in fotos], bool(col_ean)

    @app.post("/api/compras/fotos_excel")
    async def fotos_excel(request: Request, archivo: UploadFile = File(...), sobrescribir: str = Form("no")):
        u = current_user(request)
        cids, _ = scope(u, "all")
        datos = await archivo.read()

        def run():
            try:
                items, hay_ean = leer_excel(datos)
            except Exception as e:
                raise HTTPException(400, f"No he podido leer el Excel: {e}")
            if not hay_ean:
                raise HTTPException(400, "El Excel no tiene una columna EAN / código de barras")
            out = {"fotos": len(items), "puestas": 0, "ya_tenian": 0, "no_encontrados": []}
            for it in items:
                ean = re.sub(r"\D", "", it["ean"])
                if not ean:
                    continue
                p = odoo.search_read("product.product", ["|", ("barcode", "=", ean), ("barcode", "=", "0" + ean)],
                                     ["product_tmpl_id", "image_128"], company_ids=cids, limit=1)
                if not p:
                    out["no_encontrados"].append(it["ref"] or ean)
                    continue
                if p[0].get("image_128") and sobrescribir != "si":
                    out["ya_tenian"] += 1
                    continue
                odoo.call("product.template", "write", cids, ids=[p[0]["product_tmpl_id"][0]], vals={"image_1920": base64.b64encode(it["foto"]).decode()})
                out["puestas"] += 1
            return out
        return guard(run)

    @app.get("/compras/fotos")
    def fotos_pagina(request: Request):
        current_user(request)
        return HTMLResponse("""<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>Fotos desde Excel</title>
<style>body{font:15px -apple-system,Segoe UI,sans-serif;background:#3A1F73;display:grid;place-items:center;min-height:100vh;margin:0}
.c{background:#fff;border-radius:14px;padding:28px;max-width:460px;display:flex;flex-direction:column;gap:12px}h2{margin:0;color:#3A1F73}
button{background:#F39A2B;color:#fff;border:0;border-radius:8px;padding:11px;font-weight:700;font-size:15px;cursor:pointer}#r{font-weight:600;white-space:pre-wrap}</style>
<div class=c><h2>Fotos de artículos desde Excel</h2><p>Sube el Excel del proveedor que trae las fotos dentro (por ejemplo el de Depesche). Cada foto se pone en el artículo de Odoo con el mismo código de barras (EAN).</p>
<input type=file id=f accept=".xlsx"><label><input type=checkbox id=s> Cambiar también las fotos que ya tengan</label><button id=b>Poner fotos</button><p id=r></p><a href="/#compras">← Volver al panel</a></div>
<script>b.onclick=async()=>{if(!f.files[0])return r.textContent='Elige el Excel';r.textContent='Subiendo y poniendo fotos…';const fd=new FormData();fd.append('archivo',f.files[0]);fd.append('sobrescribir',s.checked?'si':'no');
const x=await fetch('/api/compras/fotos_excel',{method:'POST',body:fd});const j=await x.json();
r.textContent=x.ok?`Hecho: ${j.puestas} fotos puestas de ${j.fotos}.`+(j.ya_tenian?`\\n${j.ya_tenian} ya tenían foto (no tocadas).`:'')+(j.no_encontrados.length?`\\nNo están en Odoo: ${j.no_encontrados.join(', ')}`:''):'Error: '+(j.detail||x.status)}</script>""")
