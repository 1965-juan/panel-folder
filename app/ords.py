"""ORD de los clientes: cuando un cliente manda (o le pedimos) su nº de pedido/ORD por correo, se busca a qué pedido nuestro
se refiere y se le pone solo. Si hay dudas, se deja propuesto para elegir con un clic."""
import json
import re
import sqlite3
import threading
import time

from fastapi import HTTPException, Request

T = [1, 2, 3, 4, 5]
RX_ORD = re.compile(r"\bORD(?:EN)?[\s\.:º°#nN\-]*(\d{5,})", re.I)
RX_64 = re.compile(r"\b(64\d{8})\b")
RX_OC = re.compile(r"orden\s+de\s+compra[^0-9\n]{0,20}(\d{5,})", re.I)
RX_SO = re.compile(r"\bS0?(\d{4,5})\b")
RX_IMP = re.compile(r"\b(\d{1,3}(?:[.\s]\d{3})*,\d{2}|\d+\.\d{2})\b")
GENERICOS = {"gmail.com", "hotmail.com", "hotmail.es", "yahoo.es", "yahoo.com", "outlook.com", "outlook.es", "icloud.com", "live.com", "telefonica.net"}
VACIAS = {"de", "del", "la", "el", "los", "las", "con", "para", "y", "en", "a", "un", "una", "por", "que", "nos", "os", "se"}


def setup(app, *, odoo, current_user, guard, es_admin, data_dir):
    lock = threading.Lock()
    db = data_dir / "ords.db"
    seg_db = data_dir / "seguimiento.db"

    def con():
        c = sqlite3.connect(db, timeout=20)
        c.row_factory = sqlite3.Row
        c.execute("""CREATE TABLE IF NOT EXISTS ord (hist_id TEXT PRIMARY KEY, ord TEXT, de TEXT, asunto TEXT, ts REAL, partner TEXT,
                     estado TEXT, pedido TEXT, pedido_id INTEGER, cand TEXT, nota TEXT, cuando REAL, usuario TEXT)""")
        return c

    def ords_de(t):
        out = []
        for m in RX_ORD.finditer(t or ""):
            out.append("ORD" + m.group(1))
        for m in RX_OC.finditer(t or ""):
            out.append("ORD" + m.group(1))
        for m in RX_64.finditer(t or ""):
            out.append(m.group(1))
        return list(dict.fromkeys(out))

    def tokens(t):
        t = (t or "").lower()
        for a, b in (("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"), ("ú", "u"), ("ñ", "n")):
            t = t.replace(a, b)
        return {w for w in re.findall(r"[a-z0-9]{3,}", re.sub(r"\[[^\]]*\]", " ", t)) if w not in VACIAS}

    def clientes(email):
        email = (email or "").lower().strip()
        if "@" not in email:
            return set()
        ps = odoo.search_read("res.partner", [("email", "ilike", email)], ["commercial_partner_id"], T, limit=20)
        dom = email.split("@")[1]
        if not ps and dom not in GENERICOS:
            ps = odoo.search_read("res.partner", [("email", "ilike", "@" + dom)], ["commercial_partner_id"], T, limit=20)
        coms = {p["commercial_partner_id"][0] for p in ps}
        if coms:   # sus otras fichas con el mismo CIF (Gimeno tiene varias)
            vats = {p["vat"] for p in odoo.search_read("res.partner", [("id", "in", list(coms))], ["vat"], T) if p.get("vat")}
            if vats:
                coms |= {p["id"] for p in odoo.search_read("res.partner", [("vat", "in", list(vats)), ("parent_id", "=", False)], ["id"], T, limit=50)}
        return coms

    def ya_usada(o):
        num = re.sub(r"\D", "", o)
        so = odoo.search_read("sale.order", [("client_order_ref", "ilike", num)], ["name"], T, limit=1)
        if so:
            return so[0]["name"]
        mv = odoo.search_read("account.move", [("ref", "ilike", num), ("move_type", "=", "out_invoice"), ("state", "!=", "cancel")], ["name"], T, limit=1)
        return mv[0]["name"] if mv else None

    def entrega(s):
        """Nombre corto de la dirección de entrega (FACSA ALMUNIA, SEDE CS…), si es distinta del cliente."""
        e = s.get("partner_shipping_id")
        if not e or e[0] == s["partner_id"][0]:
            return ""
        n = e[1]
        return n.split(", ", 1)[1] if ", " in n else n

    def candidatos(coms, texto, que):
        sos = [] if not coms else odoo.search_read("sale.order", [("partner_id", "child_of", list(coms)), ("state", "in", ["draft", "sent", "sale"]),
                                              ("date_order", ">=", time.strftime("%Y-%m-%d", time.localtime(time.time() - 150 * 86400)))],
                               ["name", "client_order_ref", "amount_untaxed", "amount_total", "date_order", "company_id", "partner_id", "state", "invoice_status",
                                "partner_shipping_id"], T, order="date_order desc", limit=60)
        sos = [s for s in sos if not ords_de(s.get("client_order_ref") or "")]
        # los pedidos que el correo nombra (S03105…) entran siempre, aunque la ficha del cliente sea otra (Fobesa tiene dos CIF)
        nombrados = ["S" + m.group(1).zfill(5) for m in RX_SO.finditer(texto or "")]
        if nombrados:
            ya = {s["id"] for s in sos}
            sos += [s for s in odoo.search_read("sale.order", [("name", "in", nombrados), ("state", "in", ["draft", "sent", "sale"])],
                                                ["name", "client_order_ref", "amount_untaxed", "amount_total", "date_order", "company_id", "partner_id", "state",
                                                 "invoice_status", "partner_shipping_id"], T) if s["id"] not in ya]
        if not sos:
            return sorted(rechazadas(coms, texto, (), tokens(que) | tokens(texto)), key=lambda x: -x["score"])
        lineas = {}
        for l in odoo.search_read("sale.order.line", [("order_id", "in", [s["id"] for s in sos]), ("display_type", "=", False)], ["order_id", "name"], T, limit=2000):
            lineas.setdefault(l["order_id"][0], set()).update(tokens(l["name"]))
        nums_so = {m.group(1).lstrip("0") for m in RX_SO.finditer(texto or "")}
        imps = set()
        for m in RX_IMP.finditer(texto or ""):
            try:
                imps.add(round(float(m.group(1).replace(" ", "").replace(".", "").replace(",", ".")) if "," in m.group(1) else float(m.group(1)), 2))
            except ValueError:
                pass
        tq = tokens(que) | tokens(texto)
        out = []
        for s in sos:
            sc, por = 0.0, []
            if s["name"].lstrip("S").lstrip("0") in nums_so:
                sc += 10; por.append("el correo nombra el pedido")
            if any(abs(i - s["amount_untaxed"]) < 0.02 or abs(i - s["amount_total"]) < 0.02 for i in imps):
                sc += 5; por.append("coincide el importe")
            tl = lineas.get(s["id"], set())
            if tl and tq:
                r = len(tl & tq) / max(1, len(tl))
                if r >= 0.3:
                    sc += 3 * r; por.append(f"coinciden artículos ({int(r * 100)} %)")
            env = entrega(s)
            te = tokens(env) - tokens(s["partner_id"][1]) - {"sede", "sociedad", "almacen", "oficina", "delegacion"}
            if te and te & tq:
                sc += 4; por.append(f"coincide la entrega ({env})")
            otra = ords_de(s.get("client_order_ref") or "")
            if otra:
                por.append(f"ya tiene {otra[0]}")
            out.append({"id": s["id"], "otra": otra[0] if otra else None, "pedido": s["name"], "importe": s["amount_total"], "fecha": (s["date_order"] or "")[:10], "empresa": s["company_id"][1].split()[0],
                        "cliente": s["partner_id"][1], "entrega": env, "estado": s["state"], "score": round(sc, 2), "por": por})
        out += rechazadas(coms, texto, imps, tq)
        out.sort(key=lambda x: x["fecha"], reverse=True)
        out.sort(key=lambda x: -x["score"])
        return out

    def rechazadas(coms, texto, imps=(), tq=()):
        """Facturas rechazadas en el portal de Gimeno y sin resolver: la ORD que manda el cliente puede ser para una de ellas."""
        f = data_dir / "cruce_gimeno.db"
        if not f.exists():
            return []
        try:
            c = sqlite3.connect(f, timeout=20); c.row_factory = sqlite3.Row
            rs = {r["move_id"]: dict(r) for r in c.execute("SELECT numero, move_id, motivo FROM rech WHERE gestion != 'resuelta' AND move_id IS NOT NULL")}
            c.close()
        except Exception:
            return []
        if not rs:
            return []
        dom = [("id", "in", list(rs)), ("state", "=", "posted")]
        mvs = odoo.search_read("account.move", dom, ["name", "ref", "amount_untaxed", "amount_total", "invoice_date", "company_id", "partner_id", "partner_shipping_id",
                                                     "commercial_partner_id", "invoice_origin"], T)
        nombra = {m.group(0).upper() for m in re.finditer(r"\b[A-Z0-9]{1,4}/\d{4}/\d{3,6}\b", texto or "", re.I)}
        out = []
        for m in mvs:
            dice = m["name"].upper() in nombra
            if coms and m["commercial_partner_id"][0] not in coms and not dice:
                continue
            if not coms and not dice:
                continue
            sc, por = 2.0, [f"factura rechazada: {(rs[m['id']]['motivo'] or '')[:80]}"]
            if dice:
                sc += 10; por.insert(0, "el correo nombra la factura")
            if any(abs(i - m["amount_untaxed"]) < 0.02 or abs(i - m["amount_total"]) < 0.02 for i in imps):
                sc += 5; por.append("coincide el importe")
            env = entrega({"partner_shipping_id": m.get("partner_shipping_id"), "partner_id": m["partner_id"]})
            te = tokens(env) - tokens(m["partner_id"][1]) - {"sede", "sociedad", "almacen", "oficina", "delegacion"}
            if te and te & set(tq):
                sc += 4; por.append(f"coincide la entrega ({env})")
            otra = ords_de(m.get("ref") or "")
            out.append({"id": m["id"], "tipo": "factura", "otra": otra[0] if otra else (m.get("ref") or None), "pedido": m["name"], "origen": m.get("invoice_origin") or "",
                        "importe": m["amount_total"], "fecha": m["invoice_date"] or "", "empresa": m["company_id"][1].split()[0], "cliente": m["partner_id"][1],
                        "entrega": env, "estado": "rechazada", "score": round(sc, 2), "por": por})
        return out

    def poner(order_id, o, usuario):
        """Pone la ORD en el pedido y en sus facturas (borrador o validadas) que no la tengan."""
        so = odoo.search_read("sale.order", [("id", "=", order_id)], ["name", "company_id", "client_order_ref", "invoice_ids"], T)[0]
        cid = so["company_id"][0]
        odoo.call("sale.order", "write", [cid], ids=[order_id], vals={"client_order_ref": o})
        fact = []
        if so.get("invoice_ids"):
            for m in odoo.search_read("account.move", [("id", "in", so["invoice_ids"]), ("state", "!=", "cancel"), ("move_type", "=", "out_invoice")], ["name", "ref"], [cid]):
                if not ords_de(m.get("ref") or ""):
                    odoo.call("account.move", "write", [cid], ids=[m["id"]], vals={"ref": o})
                    fact.append(m["name"] or "borrador")
        try:
            odoo.call("sale.order", "message_post", [cid], ids=[order_id], body=f"{o} puesta desde el panel ({usuario}) al llegar por correo.",
                      message_type="comment", subtype_xmlid="mail.mt_note")
        except Exception:
            pass
        return so["name"], fact

    def poner_factura(move_id, o, usuario):
        m = odoo.search_read("account.move", [("id", "=", move_id)], ["name", "company_id", "invoice_origin", "line_ids"], T)[0]
        cid = m["company_id"][0]
        odoo.call("account.move", "write", [cid], ids=[move_id], vals={"ref": o})
        sos = []
        if m.get("invoice_origin"):
            for so in odoo.search_read("sale.order", [("name", "in", [x.strip() for x in m["invoice_origin"].split(",")])], ["name"], [cid]):
                odoo.call("sale.order", "write", [cid], ids=[so["id"]], vals={"client_order_ref": o}); sos.append(so["name"])
        try:
            odoo.call("account.move", "message_post", [cid], ids=[move_id], body=f"{o} puesta desde el panel ({usuario}) al llegar por correo.", message_type="comment",
                      subtype_xmlid="mail.mt_note")
        except Exception:
            pass
        return m["name"], sos

    def revisar():
        """Mira el correo de los últimos 45 días: cada ORD nueva se busca y, si el pedido está claro, se pone sola."""
        if not seg_db.exists():
            return 0
        s = sqlite3.connect(seg_db, timeout=30)
        s.row_factory = sqlite3.Row
        filas = s.execute("""SELECT id, de, asunto, ts, texto, ref, que, cli FROM hist WHERE enviado=0 AND ts>? AND
                             (ref LIKE '%ORD%' OR ref LIKE '%64%' OR asunto LIKE '%ORD%' OR texto LIKE '%ORD%' OR texto LIKE '%orden de compra%')
                             ORDER BY ts""", (time.time() - 45 * 86400,)).fetchall()
        s.close()
        with con() as c:
            hechos = {r["hist_id"] for r in c.execute("SELECT hist_id FROM ord")}
        n = 0
        for f in filas:
            if f["id"] in hechos:
                continue
            txt = "\n".join([f["ref"] or "", f["asunto"] or "", (f["texto"] or "").split("[mensaje citado]")[0][:6000]])
            os_ = ords_de(txt)
            if not os_:
                continue
            o = os_[0]
            with con() as c:
                previa = c.execute("SELECT estado, pedido FROM ord WHERE ord=? AND estado IN ('puesta','ya_estaba') LIMIT 1", (o,)).fetchone()
                otra_dud = c.execute("SELECT hist_id FROM ord WHERE ord=? AND estado='dudas' LIMIT 1", (o,)).fetchone()
            if previa or otra_dud:   # la misma ORD en otro correo del hilo: no se repite
                with lock, con() as c:
                    c.execute("INSERT OR REPLACE INTO ord (hist_id, ord, de, asunto, ts, estado, pedido, nota, cuando, usuario) VALUES (?,?,?,?,?,?,?,?,?,?)",
                              (f["id"], o, f["de"], (f["asunto"] or "")[:200], f["ts"], "repetida", previa["pedido"] if previa else None, "otro correo del mismo hilo",
                               time.time(), "automático"))
                continue
            rec = {"hist_id": f["id"], "ord": o, "de": f["de"], "asunto": (f["asunto"] or "")[:200], "ts": f["ts"], "partner": f["cli"] or "", "estado": "", "pedido": None,
                   "pedido_id": None, "cand": "[]", "nota": "", "cuando": time.time(), "usuario": "automático"}
            try:
                ya = ya_usada(o)
                if ya:
                    rec.update(estado="ya_estaba", pedido=ya, nota=f"Ya estaba puesta en {ya}")
                else:
                    coms = clientes(f["de"])
                    cand = candidatos(coms, txt, f["que"] or "")
                    rec["cand"] = json.dumps(cand[:6], ensure_ascii=False)
                    if not cand and not coms:
                        rec.update(estado="dudas", nota="No sé de qué cliente es el correo")
                    elif not cand:
                        rec.update(estado="dudas", nota="El cliente no tiene pedidos abiertos sin ORD")
                    else:
                        b = cand[0]
                        segundo = cand[1]["score"] if len(cand) > 1 else 0
                        if b.get("tipo") == "factura":
                            rec.update(estado="dudas", nota=f"Puede ser para la factura rechazada {b['pedido']}: compruébalo")
                        elif b["score"] >= 3 and b["score"] - segundo >= 2 and not b.get("otra"):
                            nom, fact = poner(b["id"], o, "automático")
                            rec.update(estado="puesta", pedido=nom, pedido_id=b["id"],
                                       nota=", ".join(b["por"]) + (f" · también en la factura {', '.join(fact)}" if fact else ""))
                        else:
                            rec.update(estado="dudas", nota="Hay varios pedidos posibles: elige" if len(cand) > 1 else "Solo hay un pedido abierto, pero no lo puedo confirmar: compruébalo")
            except Exception as e:
                rec.update(estado="dudas", nota=f"Error: {str(e)[:150]}")
            with lock, con() as c:
                c.execute("INSERT OR REPLACE INTO ord VALUES (:hist_id,:ord,:de,:asunto,:ts,:partner,:estado,:pedido,:pedido_id,:cand,:nota,:cuando,:usuario)", rec)
            n += 1
        return n

    def bucle():
        time.sleep(240)
        try:   # lo que estaba en duda se vuelve a mirar con lo último (al reiniciar)
            with lock, con() as c:
                c.execute("DELETE FROM ord WHERE estado IN ('dudas','repetida')")
        except Exception:
            pass
        while True:
            try:
                revisar()
            except Exception as e:
                print("[ords]", e, flush=True)
            time.sleep(900)
    threading.Thread(target=bucle, daemon=True).start()

    def solo_admin(request):
        u = current_user(request)
        if not es_admin(u):
            raise HTTPException(403, "Solo el administrador")
        return u

    cache_gim = {}

    @app.get("/api/ords/pide_ord")
    def pide_ord(request: Request):
        """Clientes (empresa) que exigen ORD en la factura: Grupo Gimeno. Para marcar en rojo/verde en Facturar albaranes."""
        current_user(request)

        def run():
            if cache_gim.get("t", 0) > time.time() - 1800:
                return {"ids": cache_gim["ids"]}
            nombres = ("nealis", "fobesa", "facsa", "fomento urbano", "genera facility", "obremo", "inturex", "intelier", "aguas de benic", "gimeno",
                       "aguas canalizadas", "aigua sa figuereta")
            dom = ["|", ("category_id.name", "ilike", "e-Factura Gimeno"), ("email", "ilike", "nealis.com")]
            ps = odoo.search_read("res.partner", dom, ["commercial_partner_id"], T, limit=3000)
            for n in nombres:
                ps += odoo.search_read("res.partner", [("name", "ilike", n), ("parent_id", "=", False)], ["commercial_partner_id"], T, limit=200)
            coms = {p["commercial_partner_id"][0] for p in ps}
            hijos = {p["id"] for p in odoo.search_read("res.partner", [("commercial_partner_id", "in", list(coms)), ("active", "in", [True, False])], ["id"], T, limit=10000)}
            ids = sorted(coms | hijos)
            cache_gim.update(t=time.time(), ids=ids)
            return {"ids": ids}
        return guard(run)

    @app.get("/api/ords/de_cliente")
    def de_cliente(request: Request, partner_id: int):
        """ORD que han llegado por correo de las personas de ese cliente (últimos 45 días), para ponerla al facturar."""
        solo_admin(request)

        def run():
            ps = odoo.search_read("res.partner", ["|", ("commercial_partner_id", "=", partner_id), ("id", "=", partner_id)], ["email", "vat"], T, limit=500)
            vats = {p["vat"] for p in ps if p.get("vat")}
            if vats:
                ps += odoo.search_read("res.partner", [("vat", "in", list(vats))], ["email"], T, limit=500)
                ps += odoo.search_read("res.partner", [("commercial_partner_id.vat", "in", list(vats))], ["email"], T, limit=2000)
            mails = {(p.get("email") or "").lower().strip() for p in ps if p.get("email")}
            doms = {m.split("@")[1] for m in mails if "@" in m} - set(GENERICOS)
            with con() as c:
                rs = c.execute("SELECT * FROM ord WHERE estado != 'descartada' ORDER BY ts DESC LIMIT 400").fetchall()
            out = []
            for r in rs:
                de = (r["de"] or "").lower()
                if de in mails or (("@" in de) and de.split("@")[1] in doms):
                    out.append({"hist_id": r["hist_id"], "ord": r["ord"], "de": r["de"], "asunto": r["asunto"], "estado": r["estado"], "pedido": r["pedido"],
                                "fecha": time.strftime("%d/%m/%Y", time.localtime(r["ts"] or 0)), "ya_usada": ya_usada(r["ord"]) if r["estado"] != "puesta" else r["pedido"]})
            return out[:30]
        return guard(run)

    def seguimiento(puestas):
        """Qué ha pasado después de poner la ORD: el panel solo la escribe en el pedido y en su factura; no factura ni envía.
        sigue = 'pedido' (sin facturar), 'borrador', 'sin_enviar' (validada y sin mandar), 'enviada' (ya está), 'cancelado'."""
        if not puestas:
            return
        try:
            noms = list({r["pedido"] for r in puestas})
            sos = {x["name"]: x for x in odoo.search_read("sale.order", [("name", "in", noms)], ["name", "state", "invoice_ids"], T)}
            mids = {i for x in sos.values() for i in x["invoice_ids"]}
            ms = odoo.search_read("account.move", ["|", ("id", "in", list(mids)), ("name", "in", noms)], ["name", "state", "is_move_sent", "move_type", "ref"], T) if (mids or noms) else []
            por_id = {m["id"]: m for m in ms}
            por_nom = {m["name"]: m for m in ms}
            no_subidas, cruce_ok = set(), False
            try:   # lo que el último cruce con el portal e-Factura de Gimeno dice que no ha llegado
                cr = json.load(open(data_dir / "cruce_gimeno_ultimo.json"))
                no_subidas = {x["numero"] for x in (cr.get("bloques") or {}).get("no_subida", [])}
                cruce_ok = True
            except Exception:
                pass
            for r in puestas:
                so = sos.get(r["pedido"])
                if so:
                    if so["state"] == "cancel":
                        r.update(sigue="cancelado", sigue_txt="pedido cancelado")
                        continue
                    fs = [por_id[i] for i in so["invoice_ids"] if i in por_id and por_id[i]["move_type"] == "out_invoice" and por_id[i]["state"] != "cancel"]
                else:
                    fs = [m for m in [por_nom.get(r["pedido"])] if m and m["state"] != "cancel"]
                if not fs:
                    r.update(sigue="pedido", sigue_txt="📦 pedido sin facturar: la ORD saldrá en la factura cuando lo factures")
                elif any(m["state"] == "draft" for m in fs):
                    r.update(sigue="borrador", sigue_txt="🧾 factura en borrador: falta validarla y enviarla")
                elif not all(m.get("is_move_sent") for m in fs):
                    r.update(sigue="sin_enviar", sigue_txt="✉️ factura " + ", ".join(m["name"] for m in fs if not m.get("is_move_sent")) + " validada SIN ENVIAR")
                elif any(m["name"] in no_subidas for m in fs):
                    r.update(sigue="no_subida", sigue_txt="📤 factura " + ", ".join(m["name"] for m in fs if m["name"] in no_subidas)
                             + " enviada, pero el portal de Gimeno todavía no la tiene (mira Cruce de facturas)")
                else:
                    r.update(sigue="enviada", sigue_txt="✅ factura " + ", ".join(m["name"] for m in fs) + " enviada" + (" y en el portal" if cruce_ok else ""))
        except Exception as ex:
            print("[ords] seguimiento:", ex, flush=True)

    @app.get("/api/ords")
    def lista(request: Request, revisar_ya: int = 0):
        solo_admin(request)

        def run():
            if revisar_ya:
                revisar()
            with con() as c:
                rs = [dict(r) for r in c.execute("SELECT * FROM ord WHERE ts>? ORDER BY ts DESC", (time.time() - 30 * 86400,))]
            for r in rs:
                r["cand"] = json.loads(r["cand"] or "[]")
            rs = [r for r in rs if r["estado"] != "repetida"]
            seguimiento([r for r in rs if r["estado"] == "puesta" and r.get("pedido")])
            return {"ords": rs}
        return guard(run)

    @app.post("/api/ords/poner")
    async def poner_api(request: Request):
        """{hist_id, order_id}: poner esa ORD en ese pedido (elegido a mano)."""
        u = solo_admin(request)
        b = await request.json()
        with con() as c:
            r = c.execute("SELECT * FROM ord WHERE hist_id=?", (b["hist_id"],)).fetchone()
        if not r:
            raise HTTPException(404, "No encuentro ese correo")

        o = re.sub(r"\s+", "", (b.get("ord") or r["ord"] or "")).upper()
        if not o:
            raise HTTPException(400, "Falta la ORD")

        def run():
            if o != r["ord"]:
                ya = ya_usada(o)
                if ya and not b.get("forzar"):
                    raise HTTPException(409, f"La {o} ya está puesta en {ya}")
                with lock, con() as c:
                    c.execute("UPDATE ord SET ord=? WHERE hist_id=?", (o, b["hist_id"]))
            if b.get("move_id"):
                nom, sos = poner_factura(int(b["move_id"]), o, u)
                fact = []
                with lock, con() as c:
                    c.execute("UPDATE ord SET estado='puesta', pedido=?, pedido_id=NULL, nota=?, usuario=?, cuando=? WHERE hist_id=?",
                              (nom, "puesta en la factura rechazada" + (f" y en el pedido {', '.join(sos)}" if sos else "") + " · hay que volver a mandarla", u, time.time(), b["hist_id"]))
                return {"ok": True, "pedido": nom, "facturas": [], "pedidos": sos, "es_factura": True}
            nom, fact = poner(int(b["order_id"]), o, u)
            with lock, con() as c:
                c.execute("UPDATE ord SET estado='puesta', pedido=?, pedido_id=?, nota=?, usuario=?, cuando=? WHERE hist_id=?",
                          (nom, int(b["order_id"]), "puesta a mano" + (f" · también en la factura {', '.join(fact)}" if fact else ""), u, time.time(), b["hist_id"]))
                c.execute("UPDATE ord SET estado='repetida', pedido=? WHERE ord=? AND hist_id!=? AND estado='dudas'", (nom, r["ord"], b["hist_id"]))
            return {"ok": True, "pedido": nom, "facturas": fact}
        return guard(run)

    def lineas_de(ids):
        out = {}
        if not ids:
            return out
        for l in odoo.search_read("sale.order.line", [("order_id", "in", ids)], ["order_id", "name", "product_uom_qty", "price_unit", "price_subtotal", "display_type"],
                                  T, limit=3000, order="order_id, sequence, id"):
            out.setdefault(l["order_id"][0], []).append({"art": (l["name"] or "").split("\n")[0][:120], "cant": l["product_uom_qty"], "precio": l["price_unit"],
                                                         "imp": l["price_subtotal"], "seccion": bool(l.get("display_type"))})
        return out

    @app.get("/api/ords/detalle")
    def detalle(request: Request, hist_id: str):
        """El correo entero y los pedidos abiertos del cliente con lo que llevan, para elegir a la vista."""
        solo_admin(request)
        with con() as c:
            r = c.execute("SELECT * FROM ord WHERE hist_id=?", (hist_id,)).fetchone()
        if not r:
            raise HTTPException(404, "No encuentro ese correo")

        def run():
            s = sqlite3.connect(seg_db, timeout=30)
            s.row_factory = sqlite3.Row
            f = s.execute("SELECT id, de, asunto, ts, texto, ref, que, cli FROM hist WHERE id=?", (hist_id,)).fetchone()
            s.close()
            texto = (f["texto"] if f else "") or ""
            txt = "\n".join([(f["ref"] if f else "") or "", r["asunto"] or "", texto.split("[mensaje citado]")[0][:6000]])
            coms = clientes(r["de"])
            cand = candidatos(coms, txt, (f["que"] if f else "") or "")
            if r["pedido_id"] and not any(c_["id"] == r["pedido_id"] for c_ in cand):
                so = odoo.search_read("sale.order", [("id", "=", r["pedido_id"])], ["name", "client_order_ref", "amount_total", "date_order", "company_id", "partner_id", "state", "partner_shipping_id"], T)
                if so:
                    s_ = so[0]
                    cand.insert(0, {"id": s_["id"], "otra": s_.get("client_order_ref") or None, "pedido": s_["name"], "importe": s_["amount_total"], "fecha": (s_["date_order"] or "")[:10],
                                    "empresa": s_["company_id"][1].split()[0], "cliente": s_["partner_id"][1], "entrega": entrega(s_), "estado": s_["state"], "score": 0, "por": ["donde se puso"]})
            cand = cand[:12]
            L = lineas_de([c_["id"] for c_ in cand if c_.get("tipo") != "factura"])
            F = {}
            fids = [c_["id"] for c_ in cand if c_.get("tipo") == "factura"]
            if fids:
                for l in odoo.search_read("account.move.line", [("move_id", "in", fids), ("display_type", "in", ["product", "line_section"])],
                                          ["move_id", "name", "quantity", "price_unit", "price_subtotal", "display_type"], T, limit=1000, order="sequence, id"):
                    F.setdefault(l["move_id"][0], []).append({"art": (l["name"] or "").split("\n")[0][:120], "cant": l["quantity"], "precio": l["price_unit"],
                                                              "imp": l["price_subtotal"], "seccion": l["display_type"] == "line_section"})
            for c_ in cand:
                c_["lineas"] = (F if c_.get("tipo") == "factura" else L).get(c_["id"], [])
            usada = ya_usada(r["ord"])
            return {"ord": r["ord"], "estado": r["estado"], "pedido": r["pedido"], "nota": r["nota"], "de": r["de"], "asunto": r["asunto"],
                    "fecha": time.strftime("%d/%m/%Y %H:%M", time.localtime(r["ts"] or 0)), "texto": texto[:20000], "cliente": (f["cli"] if f else "") or "",
                    "ya_usada": usada, "pedidos": cand}  # incluye las facturas rechazadas (tipo=factura)
        return guard(run)

    @app.get("/api/ords/buscar_pedido")
    def buscar_pedido(request: Request, q: str):
        solo_admin(request)

        def run():
            qq = q.strip()
            dom = ["|", "|", ("name", "ilike", qq), ("partner_id", "ilike", qq), ("partner_shipping_id", "ilike", qq)]
            sos = odoo.search_read("sale.order", [("state", "in", ["draft", "sent", "sale"])] + dom, ["name", "client_order_ref", "amount_total", "date_order", "company_id",
                                                                                                    "partner_id", "state", "partner_shipping_id"], T, order="date_order desc", limit=10)
            L = lineas_de([s["id"] for s in sos])
            return [{"id": s["id"], "otra": s.get("client_order_ref") or None, "pedido": s["name"], "importe": s["amount_total"], "fecha": (s["date_order"] or "")[:10],
                     "empresa": s["company_id"][1].split()[0], "cliente": s["partner_id"][1], "entrega": env, "estado": s["state"], "score": 0, "por": ["buscado a mano"],
                     "lineas": L.get(s["id"], [])} for s in sos]
        return guard(run)

    @app.post("/api/ords/descartar")
    async def descartar(request: Request):
        u = solo_admin(request)
        b = await request.json()
        with lock, con() as c:
            c.execute("UPDATE ord SET estado='descartada', usuario=?, cuando=? WHERE hist_id=?", (u, time.time(), b["hist_id"]))
        return {"ok": True}
