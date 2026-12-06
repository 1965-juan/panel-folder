"""Repaso de correos de un cliente contra Odoo: qué pidió por correo (pedidos y presupuestos) y si está en Odoo y facturado.
Claude lee las conversaciones por lotes y las cruza con un listado compacto de los pedidos y facturas del cliente.
Solo administración. Resultado en data/repaso_<dominio>.json
"""
import json
import re
import sqlite3
import threading
import time

from fastapi import Request, HTTPException

PROMPT = """Eres administrativo de Folder Castellón / Ingraf (imprenta, papelería). Te paso conversaciones de correo de un cliente y el listado de sus
pedidos y facturas en Odoo. Para CADA conversación decide:
- tipo: "pedido" (piden material/trabajo en firme, con o sin ORD), "presupuesto" (piden precio), u "otro" (consultas, facturas, avisos, temas personales, envío de ORD de algo ya hecho sin más datos…)
- fecha (AAAA-MM-DD del primer correo que pide), quien (persona), poblacion (punto de entrega/delegación si se sabe), que (artículos y cantidades, corto), ord (si aparece)
- odoo: el pedido (S0xxxx) y/o factura de Odoo que corresponde, buscando por ORD, artículos, cantidades, población y fechas cercanas. Vacío si no lo encuentras.
- estado: "facturado" | "en_odoo_sin_facturar" | "no_en_odoo" | "presupuesto_sin_respuesta" | "no_aplica"
- nota: una frase si hay algo raro (p.ej. "piden la factura", "ORD anulada y sustituida por otra", "dudoso").
Sé prudente: si la conversación solo menciona algo ya facturado (reclaman factura, mandan ORD de un pedido que está en Odoo), indícalo.
Responde SOLO con un JSON: [{"hilo": n, "tipo": "...", "fecha": "...", "quien": "...", "poblacion": "...", "que": "...", "ord": "...", "odoo": "...", "estado": "...", "nota": "..."}]"""


def setup(app, *, data_dir, odoo, current_user, scope):
    import os
    import httpx
    ESTADO = {}
    modelo = os.environ.get("PANEL_MODEL") or os.environ.get("WA_MODEL") or "claude-sonnet-5-5"
    http = httpx.Client(timeout=240)

    def clave():
        f = data_dir / "claude_clave.txt"
        m = re.findall(r"sk-ant-[A-Za-z0-9_\-]+", f.read_text(errors="ignore")) if f.exists() else []
        return m[0] if m else ""

    def norm(s):
        return re.sub(r"\s+", " ", re.sub(r"^((re|rv|fw|fwd|reenv|tr|aw)\s*:\s*)+", "", s or "", flags=re.I)).strip().lower()

    def hilos(de, desde):
        d = time.mktime(time.strptime(desde, "%Y-%m-%d"))
        filas, vistos = [], set()
        for f, q in (("seguimiento.db", "SELECT de, nombre, asunto, ts, texto FROM hist WHERE enviado=0 AND de LIKE ? AND ts>=?"),
                     ("correo.db", "SELECT de, nombre, asunto, recibido AS ts, texto FROM mensajes WHERE de LIKE ? AND recibido>=?")):
            p = data_dir / f
            if not p.exists():
                continue
            c = sqlite3.connect(p, timeout=20); c.row_factory = sqlite3.Row
            for r in c.execute(q, (f"%{de}%", d)).fetchall():
                k = (r["asunto"], r["de"], int((r["ts"] or 0) // 60))
                if k not in vistos:
                    vistos.add(k); filas.append(dict(r))
            c.close()
        th = {}
        for r in sorted(filas, key=lambda x: x["ts"] or 0):
            th.setdefault(norm(r["asunto"]), []).append(r)
        out = []
        for k, ms in th.items():
            txt = []
            for m in ms[:6]:
                t = re.sub(r"\S+@\S+|<[^>]*>|https?://\S+", "", m["texto"] or "")
                t = re.split(r"\n\s*(De|From|Enviado el|El .{5,60} escribió):", t)[0]
                t = re.sub(r"\s+", " ", t).strip()[:700]
                txt.append(f"[{time.strftime('%Y-%m-%d', time.localtime(m['ts'] or 0))} · {m['nombre'] or m['de']}] {t}")
            out.append({"asunto": ms[0]["asunto"] or "", "n": len(ms), "desde": time.strftime('%Y-%m-%d', time.localtime(ms[0]["ts"] or 0)), "texto": "\n".join(txt)[:3000]})
        return out

    def catalogo(nombre):
        T = [1, 2, 3, 4, 5]
        cps = {p["commercial_partner_id"][0] for p in odoo.search_read("res.partner", [("name", "ilike", nombre)], ["commercial_partner_id"], T)}
        gf = {p["id"] for p in odoo.search_read("res.partner", [("ref", "=", "GF")], ["id"], T)} if nombre.lower() == "facsa" else set()
        cps |= gf
        so = odoo.search_read("sale.order", [("partner_id.commercial_partner_id", "in", list(cps)), ("state", "!=", "cancel"), ("date_order", ">=", "2025-11-01")],
                              ["name", "date_order", "client_order_ref", "partner_shipping_id", "invoice_status", "delivery_status", "state", "invoice_ids", "amount_untaxed"], T, limit=2000)
        sl = odoo.search_read("sale.order.line", [("order_id", "in", [s["id"] for s in so]), ("display_type", "=", False)], ["order_id", "name", "product_uom_qty"], T, limit=10000)
        inv_ids = list({i for s in so for i in s["invoice_ids"]})
        inv = {i["id"]: i for i in odoo.search_read("account.move", [("id", "in", inv_ids)], ["name", "state", "ref", "invoice_date"], T)} if inv_ids else {}
        # facturas del cliente sin pedido (hechas a mano)
        sueltas = odoo.search_read("account.move", [("commercial_partner_id", "in", list(cps)), ("move_type", "=", "out_invoice"), ("state", "=", "posted"),
                                                    ("invoice_origin", "=", False), ("invoice_date", ">=", "2025-11-01")], ["id", "name", "ref", "invoice_date", "amount_untaxed"], T, limit=500)
        sll = odoo.search_read("account.move.line", [("move_id", "in", [s["id"] for s in sueltas]), ("display_type", "=", "product")], ["move_id", "name", "quantity"], T, limit=5000) if sueltas else []
        lin = {}
        for l in sl:
            nom = re.sub(r"\s+", " ", l["name"] or "")[:70]
            lin.setdefault(l["order_id"][0], []).append(f"{nom} x{l['product_uom_qty']:g}")
        filas = []
        for s in sorted(so, key=lambda x: x["date_order"]):
            fac = ", ".join(f"{inv[i]['name']}({inv[i]['state']})" for i in s["invoice_ids"] if i in inv) or ""
            est = "FACTURADO " + fac if s["invoice_status"] == "invoiced" else ("presupuesto" if s["state"] in ("draft", "sent") else f"SIN FACTURAR (servido:{s['delivery_status'] or 'no'}) {fac}")
            ent = (s.get("partner_shipping_id") or [0, ""])[1]
            filas.append(f"{s['name']} | {s['date_order'][:10]} | {ent[-40:]} | ref:{s['client_order_ref'] or '-'} | {s['amount_untaxed']:.2f}€ | {est} | " + "; ".join(lin.get(s["id"], [])[:8]))
        sl2 = {}
        for l in sll:
            nom = re.sub(r"\s+", " ", l["name"] or "")[:70]
            sl2.setdefault(l["move_id"][0], []).append(f"{nom} x{l['quantity']:g}")
        for f in sueltas:
            filas.append(f"FACTURA SIN PEDIDO {f['name']} | {f['invoice_date']} | ref:{f['ref'] or '-'} | {f['amount_untaxed']:.2f}€ | " + "; ".join(sl2.get(f["id"], [])[:8]))
        return "\n".join(filas)

    def claude(sistema, usuario):
        r = http.post("https://api.anthropic.com/v1/messages", headers={"x-api-key": clave(), "anthropic-version": "2023-06-01", "content-type": "application/json"},
                      json={"model": modelo, "max_tokens": 6000, "system": [{"type": "text", "text": sistema, "cache_control": {"type": "ephemeral"}}],
                            "messages": [{"role": "user", "content": usuario}]})
        r.raise_for_status()
        t = "".join(b.get("text", "") for b in r.json().get("content", []))
        m = re.search(r"\[[\s\S]*\]", t)
        return json.loads(m.group(0)) if m else []

    def trabajo(clave_r, de, nombre, desde):
        st = ESTADO[clave_r]
        try:
            hs = hilos(de, desde)
            st.update(total=len(hs), fase="leyendo Odoo")
            cat = catalogo(nombre)
            sistema = PROMPT + "\n\nPEDIDOS Y FACTURAS EN ODOO DEL CLIENTE (nº | fecha | entrega | ref/ORD | base | estado | líneas):\n" + cat
            res = []
            for i in range(0, len(hs), 6):
                lote = hs[i:i + 6]
                st.update(fase=f"repasando {i + 1}-{i + len(lote)} de {len(hs)}")
                u = "\n\n".join(f"### HILO {i + j + 1} · asunto: {h['asunto']} · {h['n']} correos\n{h['texto']}" for j, h in enumerate(lote))
                try:
                    out = claude(sistema, u)
                except Exception as ex:
                    out = [{"hilo": i + j + 1, "estado": "error", "nota": str(ex)[:120]} for j in range(len(lote))]
                for o in out:
                    try:
                        o["asunto"] = hs[int(o.get("hilo")) - 1]["asunto"]
                    except Exception:
                        pass
                res += out
                st["hechos"] = i + len(lote)
            st.update(fase="terminado", resultado=res, fin=time.strftime("%d/%m %H:%M"))
            (data_dir / f"repaso_{re.sub(r'[^a-z0-9]', '_', de.lower())}.json").write_text(json.dumps(st, ensure_ascii=False))
        except Exception as ex:
            st.update(fase="error", error=str(ex)[:300])

    # ---------- GestProv: trabajos pedidos a proveedor que no están marcados como facturados ----------
    PROMPT_GP = """Te paso trabajos de imprenta que pedimos a proveedores (GestProv: ref, fecha, estado, coste del proveedor, cliente : descripción)
y los pedidos y facturas de venta en Odoo de esos clientes. Para CADA trabajo di si se lo hemos FACTURADO al cliente.
Busca por cliente, artículo, cantidades y fechas (la venta suele ser de la misma semana o unas semanas después; FOVASA = Fobesa Medioambiente; nombres de
poblaciones como «FACSA ONDA» son puntos de entrega de FACSA). estado: "facturado" | "en_odoo_sin_facturar" | "no_en_odoo" | "dudoso".
Responde SOLO con JSON: [{"ref": "PED-xxx", "cliente": "...", "que": "...", "odoo": "S0xxxx / factura", "estado": "...", "nota": "..."}]"""

    def catalogo_partners(nombres):
        T = [1, 2, 3, 4, 5]
        cps = set()
        for n in nombres:
            n = n.strip()
            if len(n) < 3:
                continue
            alias = {"FOVASA": "fobesa", "MARRAXI": "facsa", "MARRATXI": "facsa"}.get(n.upper().split()[0], None)
            for q in {alias, n, n.split()[0] if len(n.split()[0]) >= 4 else None} - {None}:
                cps |= {p["commercial_partner_id"][0] for p in odoo.search_read("res.partner", [("name", "ilike", q)], ["commercial_partner_id"], T, limit=60)}
        if not cps:
            return ""
        so = odoo.search_read("sale.order", [("partner_id.commercial_partner_id", "in", list(cps)), ("state", "!=", "cancel"), ("date_order", ">=", "2025-11-01")],
                              ["name", "date_order", "partner_id", "partner_shipping_id", "invoice_status", "state", "invoice_ids", "amount_untaxed", "client_order_ref"], T, limit=1500)
        sl = odoo.search_read("sale.order.line", [("order_id", "in", [s["id"] for s in so]), ("display_type", "=", False)], ["order_id", "name", "product_uom_qty"], T, limit=8000)
        inv_ids = list({i for s in so for i in s["invoice_ids"]})
        inv = {i["id"]: i["name"] for i in odoo.search_read("account.move", [("id", "in", inv_ids), ("state", "=", "posted")], ["name"], T)} if inv_ids else {}
        lin = {}
        for l in sl:
            nom = re.sub(r"\s+", " ", l["name"] or "")[:60]
            lin.setdefault(l["order_id"][0], []).append(f"{nom} x{l['product_uom_qty']:g}")
        filas = []
        for s in sorted(so, key=lambda x: x["date_order"]):
            fac = ", ".join(inv[i] for i in s["invoice_ids"] if i in inv)
            est = ("FACTURADO " + fac) if s["invoice_status"] == "invoiced" or fac else ("presupuesto" if s["state"] in ("draft", "sent") else "SIN FACTURAR")
            filas.append(f"{s['name']} | {s['date_order'][:10]} | {s['partner_id'][1][:30]} → {(s.get('partner_shipping_id') or [0, ''])[1][-25:]} | {s['amount_untaxed']:.2f}€ | {est} | " + "; ".join(lin.get(s["id"], [])[:6]))
        sueltas = odoo.search_read("account.move", [("commercial_partner_id", "in", list(cps)), ("move_type", "=", "out_invoice"), ("state", "=", "posted"),
                                                    ("invoice_origin", "=", False), ("invoice_date", ">=", "2025-11-01")], ["id", "name", "invoice_date", "amount_untaxed", "partner_id"], T, limit=300)
        if sueltas:
            sll = odoo.search_read("account.move.line", [("move_id", "in", [s["id"] for s in sueltas]), ("display_type", "=", "product")], ["move_id", "name", "quantity"], T, limit=3000)
            l2 = {}
            for l in sll:
                nom = re.sub(r"\s+", " ", l["name"] or "")[:60]
                l2.setdefault(l["move_id"][0], []).append(f"{nom} x{l['quantity']:g}")
            for f in sueltas:
                filas.append(f"FACTURA SIN PEDIDO {f['name']} | {f['invoice_date']} | {f['partner_id'][1][:30]} | {f['amount_untaxed']:.2f}€ | " + "; ".join(l2.get(f["id"], [])[:6]))
        return "\n".join(filas)

    def trabajo_gp(k):
        st = ESTADO[k]
        try:
            from .gestprov import URL, _de
            j = http.get(URL + "?mask.fieldPaths=ped&mask.fieldPaths=p", timeout=60).json()
            d = {a: _de(b) for a, b in (j.get("fields") or {}).items()}
            provs = {p.get("id"): p.get("nombre") or p.get("name") or "" for p in d.get("p") or []}
            hoy = time.strftime("%Y-%m-%d", time.localtime(time.time() - 7 * 86400))
            items = [p for p in d.get("ped") or [] if p.get("estado") in ("delivered", "production") or (p.get("estado") == "pending" and (p.get("fechaCreacion") or "") <= hoy)]
            items.sort(key=lambda p: ((p.get("descripcion") or "").split(":")[0].strip().upper(), p.get("fechaCreacion") or ""))
            st.update(total=len(items))
            res = []
            grupos = {}
            for p in items:
                grupos.setdefault((p.get("descripcion") or "").split(":")[0].strip().upper()[:25], []).append(p)
            hechos = 0
            for cli, ps in grupos.items():
                for i in range(0, len(ps), 10):
                    lote = ps[i:i + 10]
                    st.update(fase=f"repasando {cli} ({hechos + 1}-{hechos + len(lote)} de {len(items)})")
                    cat = catalogo_partners([cli]) or "(no encuentro ese cliente en Odoo)"
                    def fila(p):
                        desc = re.sub(r"\s+", " ", p.get("descripcion") or "")[:200]
                        return f"{p.get('ref')} | {p.get('fechaCreacion')} | {p.get('estado')} | coste {p.get('importe')} € | prov {provs.get(p.get('proveedorId'), '')} | {desc} | notas: {(p.get('notas') or '')[:80]}"
                    u = "\n".join(fila(p) for p in lote)
                    try:
                        out = claude(PROMPT_GP + "\n\nVENTAS EN ODOO DE ESTE CLIENTE:\n" + cat, u)
                    except Exception as ex:
                        out = [{"ref": p.get("ref"), "estado": "error", "nota": str(ex)[:100]} for p in lote]
                    gp = {p.get("ref") + "|" + (p.get("fechaCreacion") or ""): p for p in lote}
                    for o in out:
                        src = next((p for p in lote if p.get("ref") == o.get("ref")), None)
                        if src:
                            o.update(fecha=src.get("fechaCreacion"), gp_estado=src.get("estado"), coste=src.get("importe"), descripcion=(src.get("descripcion") or "")[:160])
                    res += out
                    hechos += len(lote)
                    st["hechos"] = hechos
            st.update(fase="terminado", resultado=res, fin=time.strftime("%d/%m %H:%M"))
            (data_dir / "repaso_gestprov.json").write_text(json.dumps(st, ensure_ascii=False))
        except Exception as ex:
            st.update(fase="error", error=str(ex)[:300])

    # ---------- pantalla de trabajo: lo encontrado por los repasos, para ir marcando ----------
    def db():
        c = sqlite3.connect(data_dir / "repaso.db", timeout=20)
        c.row_factory = sqlite3.Row
        c.execute("CREATE TABLE IF NOT EXISTS marcas (clave TEXT PRIMARY KEY, estado TEXT, nota TEXT, quien TEXT, cuando REAL)")
        return c

    def filas():
        out = []
        for f, origen in (("repaso_facsa_com.json", "Correo FACSA"), ("repaso_gestprov.json", "GestProv")):
            p = data_dir / f
            if not p.exists():
                continue
            vistos = set()
            for x in json.loads(p.read_text()).get("resultado") or []:
                if origen == "GestProv":
                    if x.get("estado") == "facturado" or x.get("gp_estado") == "pending":
                        continue
                    d = x.get("descripcion") or ""
                    clave = "gp:" + str(x.get("ref")) + ":" + str(x.get("fecha"))
                    nota = {"delivered": "Entregado por el proveedor. ", "production": "En producción. "}.get(x.get("gp_estado"), "") + (x.get("nota") or "")
                    out.append({"clave": clave, "origen": f"GestProv {x.get('ref') or ''}", "fecha": x.get("fecha") or "", "cliente": x.get("cliente") or d.split(":")[0],
                                "que": d.split(":", 1)[1].strip() if ":" in d else d, "ord": "", "coste": x.get("coste"), "odoo": x.get("odoo") or "",
                                "situacion": x.get("estado"), "nota": nota})
                else:
                    if x.get("tipo") == "otro" or x.get("estado") not in ("no_en_odoo", "en_odoo_sin_facturar"):
                        continue
                    o = re.sub(r"\D", "", x.get("ord") or "").lstrip("0")
                    if o and o in vistos:
                        continue
                    vistos.add(o)
                    out.append({"clave": "fx:" + str(x.get("hilo")) + ":" + (x.get("asunto") or "")[:40], "origen": "Correo FACSA", "fecha": x.get("fecha") or "",
                                "cliente": x.get("poblacion") or "FACSA", "que": x.get("que") or "", "ord": x.get("ord") or "", "coste": None,
                                "odoo": x.get("odoo") or "", "situacion": x.get("estado"), "nota": (x.get("nota") or "") + (" · " + x["quien"] if x.get("quien") else ""),
                                "asunto": x.get("asunto") or ""})
        with db() as c:
            m = {r["clave"]: dict(r) for r in c.execute("SELECT * FROM marcas")}
        for r in out:
            mk = m.get(r["clave"]) or {}
            r["marca"], r["mi_nota"] = mk.get("estado") or "", mk.get("nota") or ""
        auto_facturados(out)
        out.sort(key=lambda r: r["fecha"] or "")
        return out

    def auto_facturados(out):
        """Lo que ya se ha facturado en Odoo (por su ORD o por el pedido creado o apuntado en la nota) pasa solo a «Ya facturado»."""
        T = [1, 2, 3, 4, 5]
        vivos = [r for r in out if r["marca"] in ("", "facturar", "duda", "creado")]
        ords, sns = {}, {}
        for r in vivos:
            for o in re.findall(r"\d{6}", r.get("ord") or ""):
                ords.setdefault(o, []).append(r)
            for s in re.findall(r"S\d{5}", (r.get("mi_nota") or "") + " " + (r.get("odoo") or "" if r["situacion"] == "en_odoo_sin_facturar" else "")):
                sns.setdefault(s, []).append(r)
        hechos = {}
        try:
            if ords:
                dom = ["|"] * (len(ords) - 1) + [("ref", "ilike", o) for o in ords]
                for f in odoo.search_read("account.move", [("move_type", "=", "out_invoice"), ("state", "=", "posted")] + dom, ["name", "ref"], T, limit=500):
                    for o, rs in ords.items():
                        if o in (f.get("ref") or ""):
                            for r in rs:
                                hechos[r["clave"]] = f["name"]
            if sns:
                sos = odoo.search_read("sale.order", [("name", "in", list(sns))], ["name", "invoice_ids", "invoice_status"], T)
                inv = {i["id"]: i["name"] for i in odoo.search_read("account.move", [("id", "in", [i for s in sos for i in s["invoice_ids"]]), ("state", "=", "posted")], ["name"], T)} if sos else {}
                for s in sos:
                    nf = [inv[i] for i in s["invoice_ids"] if i in inv]
                    if nf and s["invoice_status"] in ("invoiced", "no", "upselling"):
                        for r in sns.get(s["name"], []):
                            hechos[r["clave"]] = ", ".join(nf)
        except Exception as ex:
            print("[cuadre] auto facturados:", ex, flush=True)
        if not hechos:
            return
        with db() as c:
            for r in vivos:
                if r["clave"] in hechos:
                    r["marca"] = "facturado"
                    r["mi_nota"] = ((r["mi_nota"] + " · ") if r["mi_nota"] else "") + f"facturado en {hechos[r['clave']]}"
                    c.execute("INSERT OR REPLACE INTO marcas VALUES (?,?,?,?,?)", (r["clave"], "facturado", r["mi_nota"], "auto", time.time()))

    @app.get("/api/cuadre")
    async def cuadre_filas(request: Request):
        admin(request)
        return {"filas": filas()}

    @app.post("/api/cuadre/marca")
    async def cuadre_marca(request: Request):
        admin(request)
        b = await request.json()
        with db() as c:
            c.execute("INSERT OR REPLACE INTO marcas VALUES (?,?,?,?,?)", (b.get("clave"), b.get("estado") or "", b.get("nota") or "", str(current_user(request)), time.time()))
        return {"ok": True}

    @app.get("/api/cuadre/correo")
    def cuadre_correo(request: Request, asunto: str, de: str = "facsa.com"):
        """La conversación de una ficha: los correos recibidos y enviados con ese asunto (sin RE:/RV:), en orden."""
        admin(request)
        base = norm(asunto)
        if len(base) < 3:
            return []
        out, vistos = [], set()
        for f, q in (("seguimiento.db", "SELECT id, enviado, de, nombre, para, asunto, ts, substr(texto,1,6000) AS t, adjuntos FROM hist WHERE asunto LIKE ? ORDER BY ts LIMIT 60"),
                     ("correo.db", "SELECT id, 0 AS enviado, de, nombre, '' AS para, asunto, recibido AS ts, substr(texto,1,6000) AS t, adjuntos FROM mensajes WHERE asunto LIKE ? ORDER BY recibido LIMIT 60")):
            p = data_dir / f
            if not p.exists():
                continue
            c = sqlite3.connect(p, timeout=20); c.row_factory = sqlite3.Row
            for r in c.execute(q, (f"%{base[:60]}%",)).fetchall():
                if norm(r["asunto"]) != base:
                    continue
                if not r["enviado"] and de and de not in (r["de"] or "").lower():
                    continue
                k = (r["enviado"], (r["de"] or "").lower(), int((r["ts"] or 0) // 60))
                if k in vistos:
                    continue
                vistos.add(k)
                adj = []
                try:
                    a = json.loads(r["adjuntos"] or "[]")
                    for i, x in enumerate(a if isinstance(a, list) else []):
                        nombre = x.get("nombre") or x.get("name") or x.get("filename") or "" if isinstance(x, dict) else str(x)
                        if nombre:
                            adj.append({"nombre": nombre, "url": f"/api/correo/{r['id']}/adjunto/{i}" if f == "correo.db" else ""})
                except Exception:
                    if r["adjuntos"]:
                        adj = [{"nombre": n.strip(), "url": ""} for n in str(r["adjuntos"]).split(",") if n.strip()]
                t = r["t"] or ""
                t = re.split(r"\n\s*(?:De|From):\s.*\n\s*(?:Enviado|Sent|Fecha|Date)", t)[0]   # sin el hilo citado debajo
                out.append({"enviado": bool(r["enviado"]), "de": r["nombre"] or r["de"], "email": r["de"], "para": r["para"] or "",
                            "fecha": time.strftime("%d/%m/%Y %H:%M", time.localtime(r["ts"] or 0)), "ts": r["ts"] or 0, "asunto": r["asunto"],
                            "texto": re.sub(r"\n{3,}", "\n\n", t).strip()[:4000], "adjuntos": adj})
            c.close()
        out.sort(key=lambda x: x["ts"])
        return out

    @app.get("/api/cuadre/clientes")
    def cuadre_clientes(request: Request, q: str = ""):
        admin(request)
        if len(q.strip()) < 2:
            return []
        ps = odoo.search_read("res.partner", [("name", "ilike", q.strip()), ("active", "=", True)], ["display_name", "city", "commercial_partner_id", "parent_id"], [1, 2, 3, 4, 5], limit=20)
        return [{"id": p["id"], "nombre": p["display_name"], "ciudad": p.get("city") or "", "empresa": p["commercial_partner_id"][1] if p["commercial_partner_id"][0] != p["id"] else ""} for p in ps]

    @app.get("/api/cuadre/articulos")
    def cuadre_articulos(request: Request, q: str = "", partner_id: int = 0):
        """Artículos dados de alta que encajan con lo escrito (nombre o referencia), con su PVP y lo último que le vendimos a ese cliente."""
        admin(request)
        q = q.strip()
        if len(q) < 2:
            return []
        T = [1, 2, 3, 4, 5]
        dom = [("sale_ok", "=", True)]
        for w in q.split()[:4]:
            dom += ["|", ("name", "ilike", w), ("default_code", "ilike", w)]
        ps = []
        cp = 0
        if partner_id:   # primero, lo que ese cliente ya nos ha comprado con ese nombre
            cp = odoo.search_read("res.partner", [("id", "=", partner_id)], ["commercial_partner_id"], T)
            cp = cp[0]["commercial_partner_id"][0] if cp else partner_id
            dl = [("order_id.partner_id.commercial_partner_id", "=", cp), ("state", "=", "sale"), ("product_id", "!=", False)]
            for w in q.split()[:4]:
                dl += ["|", ("product_id.name", "ilike", w), ("product_id.default_code", "ilike", w)]
            vistos = list(dict.fromkeys(l["product_id"][0] for l in odoo.search_read("sale.order.line", dl, ["product_id"], T, limit=300, order="create_date desc")))[:12]
            if vistos:
                ps = odoo.search_read("product.product", [("id", "in", vistos)], ["id", "display_name", "list_price", "default_code"], T)
        ya = {p["id"] for p in ps}
        # después, artículos de imprenta: los que se han vendido alguna vez por INGRAF o con ref IMPT (nada de papelería)
        di = [("company_id", "=", 5), ("product_id", "!=", False)]
        for w in q.split()[:4]:
            di += ["|", ("product_id.name", "ilike", w), ("product_id.default_code", "ilike", w)]
        otros = list(dict.fromkeys(l["product_id"][0] for l in odoo.search_read("sale.order.line", di, ["product_id"], T, limit=400, order="create_date desc")))
        impt = [p["id"] for p in odoo.search_read("product.product", dom + [("default_code", "=ilike", "IMPT%")], ["id"], T, limit=15)]
        nuevos = [i for i in dict.fromkeys(otros + impt) if i not in ya][:15]
        if nuevos:
            ps += odoo.search_read("product.product", [("id", "in", nuevos)], ["id", "display_name", "list_price", "default_code"], T)
        ult = {}
        if ps and partner_id:
            for l in odoo.search_read("sale.order.line", [("product_id", "in", [p["id"] for p in ps]), ("order_id.partner_id.commercial_partner_id", "=", cp),
                                                          ("state", "=", "sale")], ["product_id", "price_unit", "order_id", "create_date"], T, limit=200, order="create_date desc"):
                ult.setdefault(l["product_id"][0], {"precio": l["price_unit"], "pedido": l["order_id"][1], "fecha": (l["create_date"] or "")[:10]})
        out = [{"id": p["id"], "nombre": p["display_name"], "pvp": p["list_price"], "ultimo": ult.get(p["id"])} for p in ps]
        out.sort(key=lambda x: (x["ultimo"] is None, x["nombre"]))
        return out

    @app.post("/api/cuadre/crear")
    async def cuadre_crear(request: Request):
        """Crea en INGRAF el pedido de un trabajo que no estaba en Odoo: {clave, partner_id, shipping_id?, ord?, fecha, lineas:[{nombre,cant,precio}], servir, coste?}.
        Con servir: confirmado y dado por servido con esa fecha, para facturarlo desde Facturación."""
        admin(request)
        u = current_user(request)
        b = await request.json()
        pid = int(b.get("partner_id") or 0)
        lineas = [l for l in (b.get("lineas") or []) if (l.get("nombre") or "").strip() and float(l.get("cant") or 0) > 0]
        if not pid or not lineas:
            raise HTTPException(400, "Falta el cliente o alguna línea con descripción y cantidad")
        fecha = (b.get("fecha") or time.strftime("%Y-%m-%d"))[:10] + " 10:00:00"
        I = [5]
        prod = odoo.search_read("product.product", [("name", "=ilike", "trabajos imprenta"), ("sale_ok", "=", True)], ["id"], [1, 2, 3, 4, 5], limit=1)
        if not prod:
            prod = odoo.search_read("product.product", [("name", "ilike", "trabajos imprenta")], ["id"], [1, 2, 3, 4, 5], limit=1)
        if not prod:
            raise HTTPException(400, "No encuentro el artículo genérico «TRABAJOS IMPRENTA»")
        coste = float(b.get("coste") or 0)
        ol = []
        for i, l in enumerate(lineas):
            cant = float(l["cant"])
            v = {"product_id": int(l.get("product_id") or 0) or prod[0]["id"], "name": l["nombre"].strip(), "product_uom_qty": cant, "price_unit": float(l.get("precio") or 0)}
            if i == 0 and coste:
                v["purchase_price"] = round(coste / cant, 4)
            ol.append([0, 0, v])
        vals = {"company_id": 5, "partner_id": pid, "date_order": fecha, "order_line": ol, "user_id": 6}
        if b.get("shipping_id"):
            vals["partner_shipping_id"] = int(b["shipping_id"])
        if (b.get("ord") or "").strip():
            vals["client_order_ref"] = b["ord"].strip()
        sid = odoo.call("sale.order", "create", I, vals_list=[vals])
        sid = sid[0] if isinstance(sid, list) else sid
        nombre = odoo.search_read("sale.order", [("id", "=", sid)], ["name"], I)[0]["name"]
        aviso = ""
        if b.get("servir"):
            try:
                odoo.call("sale.order", "action_confirm", I, ids=[sid])
                odoo.call("sale.order", "write", I, ids=[sid], vals={"date_order": fecha})
                pks = odoo.search_read("stock.picking", [("sale_id", "=", sid), ("state", "not in", ["done", "cancel"])], ["id"], I)
                if pks:
                    for m in odoo.search_read("stock.move", [("picking_id", "in", [p["id"] for p in pks])], ["id", "product_uom_qty"], I):
                        odoo.call("stock.move", "write", I, ids=[m["id"]], vals={"quantity": m["product_uom_qty"], "picked": True})
                    odoo.call("stock.picking", "button_validate", I, ids=[p["id"] for p in pks], context={"skip_sms": True, "skip_backorder": True})
                    odoo.call("stock.picking", "write", I, ids=[p["id"] for p in pks], vals={"date_done": fecha})
            except Exception as ex:
                aviso = f" (creado, pero no he podido darlo por servido: {str(ex)[:120]})"
        try:
            odoo.call("sale.order", "message_post", I, ids=[sid], body=f"Creado desde «Cuadre imprenta» del panel por {u}: trabajo que no estaba en Odoo ({b.get('origen') or ''}).",
                      message_type="comment", subtype_xmlid="mail.mt_note")
        except Exception:
            pass
        with db() as c:
            r = c.execute("SELECT nota FROM marcas WHERE clave=?", (b.get("clave") or "",)).fetchone()
            nota = ((r["nota"] + " · ") if r and r["nota"] else "") + f"{nombre} creado"
            c.execute("INSERT OR REPLACE INTO marcas VALUES (?,?,?,?,?)", (b.get("clave") or "", "facturar" if not b.get("servir") else "creado", nota, str(u), time.time()))
        return {"ok": True, "pedido": nombre, "id": sid, "aviso": aviso}

    @app.post("/api/repaso/gestprov")
    async def repaso_gp(request: Request):
        admin(request)
        if ESTADO.get("gestprov", {}).get("fase", "").startswith(("repasando", "empezando")):
            return {"ok": True, "ya": True}
        ESTADO["gestprov"] = {"fase": "empezando", "hechos": 0, "total": 0, "inicio": time.strftime("%d/%m %H:%M")}
        threading.Thread(target=trabajo_gp, args=("gestprov",), daemon=True).start()
        return {"ok": True}

    def admin(request):
        u = current_user(request)
        _, dom = scope(u, "all")
        if dom:
            raise HTTPException(403, "Solo administración")

    @app.post("/api/repaso/iniciar")
    async def repaso_iniciar(request: Request):
        admin(request)
        b = await request.json()
        de, nombre, desde = b.get("de") or "", b.get("nombre") or "", b.get("desde") or "2026-01-01"
        if not de or not nombre:
            raise HTTPException(400, "Falta el remitente o el nombre del cliente")
        k = de.lower()
        if ESTADO.get(k, {}).get("fase", "").startswith(("repasando", "leyendo", "empezando")):
            return {"ok": True, "ya": True}
        ESTADO[k] = {"fase": "empezando", "hechos": 0, "total": 0, "inicio": time.strftime("%d/%m %H:%M")}
        threading.Thread(target=trabajo, args=(k, de, nombre, desde), daemon=True).start()
        return {"ok": True}

    @app.get("/api/repaso/estado")
    async def repaso_estado(request: Request, de: str):
        admin(request)
        k = de.lower()
        if k in ESTADO:
            return ESTADO[k]
        f = data_dir / f"repaso_{re.sub(r'[^a-z0-9]', '_', k)}.json"
        return json.loads(f.read_text()) if f.exists() else {"fase": "sin empezar"}
