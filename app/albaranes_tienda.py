"""Albaranes de tienda: un ticket del TPV que se queda a nombre de un cliente para facturarle después.

Cómo entra un albarán:
  · En el TPV, antes de cobrar, se elige el cliente y NO se marca «Factura»:
      - si paga (efectivo / tarjeta) -> albarán PAGADO
      - si se cobra con «Albarán» (a su cuenta) -> albarán A CUENTA (solo clientes con crédito)
    El panel los recoge solo.
  · Con el ticket ya hecho, desde el panel (Mi tienda -> «Pasar ticket a albarán»): se busca el ticket y se elige el cliente.
Cuándo y desde qué empresa se factura lo decide administración (lista «pendientes de facturar»).
"""
import datetime as dt
import html
import sqlite3
import threading
import time

from fastapi import Request, HTTPException
from fastapi.responses import HTMLResponse

from .tienda import TIENDAS, TODAS

DESDE = "2026-12-09 00:00:00"   # lo anterior (los tickets «Albarán» desde marzo) se revisa aparte con contabilidad
EMPRESA = {1: "DISTRIPLUS Soluciones y Servicios S.L.U.", 4: "LOGIPAPER CASTELLON S.L.U"}
POS_TIENDA = {v["pos"]: k for k, v in TIENDAS.items()}


def setup(app, *, odoo, current_user, guard, data_dir, es_admin, tienda_de, nombre_usuario=None):
    lock = threading.Lock()
    db = data_dir / "albaranes_tienda.db"

    def con():
        c = sqlite3.connect(db, timeout=20)
        c.row_factory = sqlite3.Row
        c.execute("""CREATE TABLE IF NOT EXISTS alb (id INTEGER PRIMARY KEY AUTOINCREMENT, numero TEXT, tienda TEXT, empresa INTEGER,
                     pos_order_id INTEGER UNIQUE, ticket TEXT, fecha TEXT, partner_id INTEGER, cliente TEXT, importe REAL,
                     pagado INTEGER, forma TEXT, estado TEXT DEFAULT 'pendiente', factura TEXT, origen TEXT, creado REAL, creado_por TEXT,
                     facturado REAL, facturado_por TEXT, nota TEXT)""")
        return c

    def ctx(request, t=""):
        u = current_user(request)
        propia = tienda_de(u) or ("AC" if u == "almacen" else None)
        propia = "T3" if propia == "TL" else propia
        if propia:
            return u, propia
        if es_admin(u) or u in ("contabilidad",):
            t = (t or "T1").upper()
            if t not in TIENDAS:
                raise HTTPException(400, "Tienda no válida")
            return u, t
        raise HTTPException(403, "No tienes tienda asignada")

    def nuevo_numero(c, t):
        y = time.strftime("%y")
        n = c.execute("SELECT COUNT(*) FROM alb WHERE tienda=? AND numero LIKE ?", (t, f"ALB{t}-{y}%")).fetchone()[0] + 1
        return f"ALB{t}-{y}{n:04d}"

    def pagos_de(oids):
        if not oids:
            return {}
        pp = odoo.search_read("pos.payment", [("pos_order_id", "in", oids)], ["pos_order_id", "payment_method_id", "amount"], company_ids=TODAS, limit=20000)
        mids = list({p["payment_method_id"][0] for p in pp})
        tipo = {m["id"]: m for m in odoo.search_read("pos.payment.method", [("id", "in", mids)], ["name", "type"], company_ids=TODAS)} if mids else {}
        out = {}
        for p in pp:
            m = tipo.get(p["payment_method_id"][0]) or {}
            d = out.setdefault(p["pos_order_id"][0], {"cuenta": False, "formas": set()})
            if m.get("type") == "pay_later":
                d["cuenta"] = True
            elif abs(p["amount"]) > 0.001:
                d["formas"].add(m.get("name") or "")
        return out

    def credito(pid):
        p = odoo.search_read("res.partner", [("id", "=", pid)], ["property_payment_term_id", "commercial_partner_id"], company_ids=TODAS)
        if not p:
            return False
        n = ((p[0].get("property_payment_term_id") or [0, ""])[1] or "").lower()
        return bool(n) and "contado" not in n and "inmediato" not in n

    def sincronizar():
        """Tickets hechos en el TPV con cliente y sin factura desde DESDE -> albaranes (los recoge solos)."""
        try:
            oo = odoo.search_read("pos.order", [("date_order", ">=", DESDE), ("partner_id", "!=", False), ("account_move", "=", False),
                                                ("state", "in", ["paid", "done"]), ("config_id", "in", list(POS_TIENDA))],
                                  ["name", "date_order", "amount_total", "partner_id", "config_id", "company_id"], company_ids=TODAS, limit=2000)
        except Exception as e:
            print("[albaranes tienda]", e, flush=True)
            return
        with lock, con() as c:
            ya = {r[0] for r in c.execute("SELECT pos_order_id FROM alb")}
            nuevos = [o for o in oo if o["id"] not in ya and abs(o["amount_total"]) > 0.001]
            pg = pagos_de([o["id"] for o in nuevos])
            for o in nuevos:
                t = POS_TIENDA.get(o["config_id"][0])
                d = pg.get(o["id"], {"cuenta": False, "formas": set()})
                c.execute("""INSERT INTO alb (numero, tienda, empresa, pos_order_id, ticket, fecha, partner_id, cliente, importe, pagado, forma, origen, creado, creado_por)
                             VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                          (nuevo_numero(c, t), t, o["company_id"][0], o["id"], o["name"], o["date_order"][:16], o["partner_id"][0], o["partner_id"][1],
                           round(o["amount_total"], 2), 0 if d["cuenta"] else 1, "a su cuenta" if d["cuenta"] else ", ".join(sorted(d["formas"])) or "pagado",
                           "tpv", time.time(), "TPV"))

    def fila(r):
        return {k: r[k] for k in r.keys()}

    # ---------- tienda ----------
    @app.get("/api/albt/tickets")
    def tickets(request: Request, t: str = "", q: str = "", dias: int = 3):
        """Tickets recientes de la tienda para pasarlos a albarán (sin factura)."""
        u, t = ctx(request, t)
        T = TIENDAS[t]

        def run():
            desde = (dt.datetime.utcnow() - dt.timedelta(days=max(1, min(dias, 31)))).strftime("%Y-%m-%d %H:%M:%S")
            dom = [("config_id", "=", T["pos"]), ("date_order", ">=", desde), ("state", "in", ["paid", "done"]), ("account_move", "=", False)]
            qq = (q or "").strip().replace(",", ".")
            if qq:
                try:
                    v = float(qq)
                    dom += [("amount_total", ">=", v - 0.005), ("amount_total", "<=", v + 0.005)]
                except ValueError:
                    dom += [("name", "ilike", qq)]
            oo = odoo.search_read("pos.order", dom, ["name", "date_order", "amount_total", "partner_id", "lines"], company_ids=[T["empresa"]], order="date_order desc", limit=60)
            with con() as c:
                ya = {r["pos_order_id"]: r["numero"] for r in c.execute("SELECT pos_order_id, numero FROM alb WHERE tienda=?", (t,))}
            pg = pagos_de([o["id"] for o in oo])
            return [{"id": o["id"], "ticket": o["name"], "fecha": o["date_order"][:16], "importe": round(o["amount_total"], 2), "lineas": len(o["lines"]),
                     "cliente": (o.get("partner_id") or [0, ""])[1], "albaran": ya.get(o["id"], ""),
                     "cuenta": pg.get(o["id"], {}).get("cuenta", False), "formas": ", ".join(sorted(pg.get(o["id"], {}).get("formas", set())))}
                    for o in oo if abs(o["amount_total"]) > 0.001]
        return guard(run)

    @app.get("/api/albt/clientes")
    def clientes(request: Request, q: str = ""):
        ctx(request, "")
        q = q.strip()
        if len(q) < 2:
            return []

        def run():
            ps = odoo.search_read("res.partner", [("active", "=", True), "|", "|", ("name", "ilike", q), ("vat", "ilike", q), ("ref", "ilike", q)],
                                  ["name", "vat", "property_payment_term_id", "parent_id", "is_company"], company_ids=TODAS, limit=25, order="is_company desc, name")
            out = []
            for p in ps:
                n = ((p.get("property_payment_term_id") or [0, ""])[1] or "")
                out.append({"id": p["id"], "nombre": p["name"], "nif": p.get("vat") or "", "plazo": n or "Contado",
                            "credito": bool(n) and "contado" not in n.lower() and "inmediato" not in n.lower()})
            return out
        return guard(run)

    @app.post("/api/albt/crear")
    async def crear(request: Request):
        """{t, pos_order_id, partner_id}: pasa un ticket ya hecho a albarán a nombre del cliente."""
        b = await request.json()
        u, t = ctx(request, b.get("t") or "")
        T = TIENDAS[t]
        oid, pid = int(b.get("pos_order_id") or 0), int(b.get("partner_id") or 0)
        if not oid or not pid:
            raise HTTPException(400, "Elige el ticket y el cliente")

        def run():
            o = odoo.search_read("pos.order", [("id", "=", oid), ("config_id", "=", T["pos"])], ["name", "date_order", "amount_total", "account_move", "state"],
                                 company_ids=[T["empresa"]])
            if not o:
                raise HTTPException(404, "Ese ticket no es de esta tienda")
            o = o[0]
            if o.get("account_move"):
                raise HTTPException(400, "Ese ticket ya está facturado: no se puede pasar a albarán")
            p = odoo.search_read("res.partner", [("id", "=", pid)], ["name"], company_ids=TODAS)
            if not p:
                raise HTTPException(404, "No encuentro el cliente")
            d = pagos_de([oid]).get(oid, {"cuenta": False, "formas": set()})
            if d["cuenta"] and not credito(pid):
                raise HTTPException(400, f"{p[0]['name']} no tiene crédito en su ficha: no se le puede dejar a su cuenta. Que pague y se le hace el albarán como pagado.")
            try:   # el cliente también queda puesto en el ticket de Odoo
                odoo.call("pos.order", "write", [T["empresa"]], ids=[oid], vals={"partner_id": pid})
            except Exception as e:
                print("[albaranes tienda] no puedo poner el cliente en el ticket:", e, flush=True)
            with lock, con() as c:
                r = c.execute("SELECT * FROM alb WHERE pos_order_id=?", (oid,)).fetchone()
                if r and r["estado"] == "facturado":
                    raise HTTPException(400, f"Ese ticket ya es el albarán {r['numero']} y está facturado")
                if r:
                    c.execute("UPDATE alb SET partner_id=?, cliente=?, origen='panel', creado_por=? WHERE id=?", (pid, p[0]["name"], u, r["id"]))
                    aid, num = r["id"], r["numero"]
                else:
                    num = nuevo_numero(c, t)
                    cur = c.execute("""INSERT INTO alb (numero, tienda, empresa, pos_order_id, ticket, fecha, partner_id, cliente, importe, pagado, forma, origen, creado, creado_por)
                                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                                    (num, t, T["empresa"], oid, o["name"], o["date_order"][:16], pid, p[0]["name"], round(o["amount_total"], 2),
                                     0 if d["cuenta"] else 1, "a su cuenta" if d["cuenta"] else ", ".join(sorted(d["formas"])) or "pagado", "panel", time.time(), u))
                    aid = cur.lastrowid
            return {"ok": True, "id": aid, "numero": num, "cliente": p[0]["name"], "pagado": not d["cuenta"]}
        return guard(run)

    @app.get("/api/albt/lista")
    def lista(request: Request, t: str = "", todas: int = 0):
        """Albaranes de la tienda (últimos 30 días). Administración con todas=1: todos los pendientes de facturar."""
        u, t = ctx(request, t)
        try:
            sincronizar()
        except Exception as e:
            print("[albaranes tienda]", e, flush=True)
        with con() as c:
            if todas and (es_admin(u) or u == "contabilidad"):
                rs = c.execute("SELECT * FROM alb WHERE estado='pendiente' ORDER BY cliente, fecha").fetchall()
            else:
                desde = (dt.date.today() - dt.timedelta(days=30)).isoformat()
                rs = c.execute("SELECT * FROM alb WHERE tienda=? AND (estado='pendiente' OR fecha>=?) ORDER BY fecha DESC", (t, desde)).fetchall()
        return {"admin": bool(es_admin(u) or u == "contabilidad"), "albaranes": [fila(r) for r in rs]}

    @app.post("/api/albt/facturado")
    async def facturado(request: Request):
        """{ids, factura}: administración marca albaranes como facturados (o los devuelve a pendiente con factura vacía)."""
        u = current_user(request)
        if not (es_admin(u) or u == "contabilidad"):
            raise HTTPException(403, "Solo administración")
        b = await request.json()
        ids = [int(x) for x in b.get("ids") or []]
        f = (b.get("factura") or "").strip()
        with lock, con() as c:
            for i in ids:
                if f:
                    c.execute("UPDATE alb SET estado='facturado', factura=?, facturado=?, facturado_por=? WHERE id=?", (f, time.time(), u, i))
                else:
                    c.execute("UPDATE alb SET estado='pendiente', factura=NULL, facturado=NULL, facturado_por=NULL WHERE id=?", (i,))
        return {"ok": True, "n": len(ids)}

    @app.post("/api/albt/anular")
    async def anular(request: Request):
        """{id}: se quita el albarán (el ticket vuelve a ser un ticket normal). La tienda solo los suyos y sin facturar."""
        b = await request.json()
        u, t = ctx(request, b.get("t") or "")
        with lock, con() as c:
            r = c.execute("SELECT * FROM alb WHERE id=?", (int(b.get("id") or 0),)).fetchone()
            if not r or (r["tienda"] != t and not es_admin(u)):
                raise HTTPException(404, "No encuentro el albarán")
            if r["estado"] == "facturado":
                raise HTTPException(400, "Ya está facturado")
            c.execute("UPDATE alb SET estado='anulado', nota=? WHERE id=?", (f"anulado por {u}", r["id"]))
        return {"ok": True}

    @app.get("/api/albt/imprimir/{aid}", response_class=HTMLResponse)
    def imprimir(request: Request, aid: int):
        u = current_user(request)
        with con() as c:
            r = c.execute("SELECT * FROM alb WHERE id=?", (aid,)).fetchone()
        if not r:
            raise HTTPException(404, "No encuentro el albarán")
        propia = tienda_de(u)
        propia = "T3" if propia == "TL" else propia
        if propia and propia != r["tienda"]:
            raise HTTPException(403, "No es de tu tienda")

        def run():
            ls = odoo.search_read("pos.order.line", [("order_id", "=", r["pos_order_id"])], ["full_product_name", "product_id", "qty", "price_unit", "discount", "price_subtotal_incl"],
                                  company_ids=[r["empresa"]])
            pids = [l["product_id"][0] for l in ls if l.get("product_id")]
            refs = {p["id"]: p.get("default_code") or "" for p in odoo.search_read("product.product", [("id", "in", pids)], ["default_code"], company_ids=TODAS)} if pids else {}
            cli = odoo.search_read("res.partner", [("id", "=", r["partner_id"])], ["name", "vat", "street", "zip", "city"], company_ids=TODAS)
            cli = cli[0] if cli else {"name": r["cliente"]}
            e = html.escape
            filas = "".join(f"<tr><td>{e(refs.get((l.get('product_id') or [0])[0], ''))}</td><td>{e(l.get('full_product_name') or (l.get('product_id') or [0, ''])[1])}</td>"
                            f"<td class=n>{l['qty']:g}</td><td class=n>{l['price_unit']:.2f}</td><td class=n>{(l.get('discount') or 0):g}%</td><td class=n>{l['price_subtotal_incl']:.2f}</td></tr>"
                            for l in ls)
            dire = " · ".join(x for x in [cli.get("street") or "", " ".join(x for x in [cli.get("zip") or "", cli.get("city") or ""] if x)] if x)
            est = "PAGADO" if r["pagado"] else "PENDIENTE DE PAGO (a su cuenta)"
            return HTMLResponse(f"""<!doctype html><html><head><meta charset="utf-8"><title>{e(r['numero'])}</title><style>
body{{font-family:Arial,sans-serif;font-size:13px;margin:24px;color:#111}} h1{{font-size:20px;margin:0}} table{{width:100%;border-collapse:collapse;margin-top:14px}}
th,td{{border-bottom:1px solid #ccc;padding:5px;text-align:left}} .n{{text-align:right}} .cab{{display:flex;justify-content:space-between;gap:20px}}
.box{{border:1px solid #999;padding:8px 10px;border-radius:4px;min-width:260px}} .tot{{font-size:16px;font-weight:bold;text-align:right;margin-top:10px}}
.est{{display:inline-block;margin-top:6px;padding:3px 8px;border:2px solid #111;font-weight:bold}} .f{{margin-top:40px;display:flex;justify-content:space-between}}
@media print{{button{{display:none}}}}</style></head><body>
<button onclick="print()" style="float:right;padding:8px 14px">🖨 Imprimir</button>
<div class="cab"><div><h1>ALBARÁN {e(r['numero'])}</h1><div>{e(EMPRESA.get(r['empresa'], ''))} · Folder Castellón · {e(TIENDAS[r['tienda']]['nombre'])}</div>
<div>Fecha: {e(r['fecha'][:10])} · Ticket {e(r['ticket'])}</div><div class="est">{est}</div></div>
<div class="box"><b>{e(cli.get('name') or '')}</b><br>{('NIF ' + e(cli['vat'])) if cli.get('vat') else ''}<br>{e(dire)}</div></div>
<table><thead><tr><th>Ref.</th><th>Artículo</th><th class=n>Cant.</th><th class=n>Precio</th><th class=n>Dto.</th><th class=n>Importe</th></tr></thead><tbody>{filas}</tbody></table>
<div class="tot">Total (IVA incluido): {r['importe']:.2f} €</div>
<p style="font-size:11px;color:#555">Este albarán se incluirá en la factura del cliente. No es una factura.</p>
<div class="f"><div>Entregado por: ____________________</div><div>Recibí (firma cliente): ____________________</div></div>
<script>setTimeout(()=>print(),400)</script></body></html>""")
        return guard(run)

    def bucle():
        while True:
            time.sleep(600)
            try:
                sincronizar()
            except Exception as e:
                print("[albaranes tienda]", e, flush=True)
    threading.Thread(target=bucle, daemon=True).start()
