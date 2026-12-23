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
import re
import sqlite3
import threading
import time

from fastapi import Request, HTTPException
from fastapi.responses import HTMLResponse

from .tienda import TIENDAS, TODAS

DESDE = "2026-12-09 00:00:00"   # lo anterior (los tickets «Albarán» desde marzo) se revisa aparte con contabilidad
EMPRESA = {1: "DISTRIPLUS Soluciones y Servicios S.L.U.", 4: "LOGIPAPER CASTELLON S.L.U", 5: "INGRAF CASTELLON"}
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
        for col in ("factura_id INTEGER", "ajuste_id INTEGER", "conciliado INTEGER DEFAULT 0", "empresa_factura INTEGER"):
            try:
                c.execute("ALTER TABLE alb ADD COLUMN " + col)
            except sqlite3.OperationalError:
                pass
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

    @app.post("/api/albt/recuperar")
    async def recuperar(request: Request):
        """Solo administración: mete en la lista de facturar tickets anteriores al 9/12 que se quedaron sin facturar. {tickets: ["Tienda 1 - 000468", …]}"""
        u = current_user(request)
        if not es_admin(u):
            raise HTTPException(403, "Solo administración")
        b = await request.json()
        nombres = [str(x).strip() for x in (b.get("tickets") or []) if str(x).strip()][:50]
        ids = [int(x) for x in (b.get("ids") or []) if str(x).isdigit()][:500]   # por id de pos.order (los nombres se repiten entre sesiones)
        nota = (b.get("nota") or "Ticket anterior al 9/12 que se quedó sin facturar")[:200]

        def run():
            dom = [("id", "in", ids)] if ids else [("name", "in", nombres)]
            oo = odoo.search_read("pos.order", dom + [("partner_id", "!=", False), ("account_move", "=", False), ("state", "in", ["paid", "done"])],
                                  ["name", "date_order", "amount_total", "partner_id", "config_id", "company_id"], company_ids=TODAS, limit=500)
            hechos = []
            with lock, con() as c:
                ya = {r[0] for r in c.execute("SELECT pos_order_id FROM alb")}
                pg = pagos_de([o["id"] for o in oo])
                for o in oo:
                    if o["id"] in ya:
                        continue
                    t = POS_TIENDA.get(o["config_id"][0])
                    d = pg.get(o["id"], {"cuenta": False, "formas": set()})
                    c.execute("""INSERT INTO alb (numero, tienda, empresa, pos_order_id, ticket, fecha, partner_id, cliente, importe, pagado, forma, origen, creado, creado_por, nota)
                                 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                              (nuevo_numero(c, t), t, o["company_id"][0], o["id"], o["name"], o["date_order"][:16], o["partner_id"][0], o["partner_id"][1],
                               round(o["amount_total"], 2), 0 if d["cuenta"] else 1, "a su cuenta" if d["cuenta"] else ", ".join(sorted(d["formas"])) or "pagado",
                               "recuperado", time.time(), u, nota))
                    hechos.append(o["name"])
            return {"ok": True, "metidos": hechos, "n": len(hechos), "no_encontrados": [n for n in nombres if n not in {o["name"] for o in oo}]}
        return guard(run)

    # ---------- tienda ----------
    @app.get("/api/albt/tickets")
    def tickets(request: Request, t: str = "", q: str = "", dias: int = 3, todos: int = 0):
        """Tickets recientes de la tienda para pasarlos a albarán (sin factura)."""
        u, t = ctx(request, t)
        T = TIENDAS[t]

        def run():
            desde = (dt.datetime.utcnow() - dt.timedelta(days=max(1, min(dias, 31)))).strftime("%Y-%m-%d %H:%M:%S")
            dom = [("config_id", "=", T["pos"]), ("date_order", ">=", desde), ("state", "in", ["paid", "done", "invoiced"])] + ([] if todos else [("account_move", "=", False)])
            qq = (q or "").strip().replace(",", ".")
            if qq:
                try:
                    v = float(qq)
                    dom += [("amount_total", ">=", v - 0.005), ("amount_total", "<=", v + 0.005)]
                except ValueError:
                    dom += [("name", "ilike", qq)]
            oo = odoo.search_read("pos.order", dom, ["name", "date_order", "amount_total", "partner_id", "lines"], company_ids=[T["empresa"]], order="date_order desc", limit=150 if todos else 60)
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
                rs = c.execute("SELECT * FROM alb WHERE tienda=? AND COALESCE(origen,'')<>'recuperado' AND (estado='pendiente' OR fecha>=?) ORDER BY fecha DESC", (t, desde)).fetchall()   # los tickets antiguos recuperados solo los ve administración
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

    # ---------- Cobros libres en tienda: un cliente paga algo que no es un ticket de hoy (albarán o factura de días atrás) ----------
    def cb_con():
        c = con()
        c.execute("CREATE TABLE IF NOT EXISTS cierre_env (factura_id INTEGER PRIMARY KEY, email TEXT, cuando REAL)")
        c.execute("""CREATE TABLE IF NOT EXISTS cobros (id INTEGER PRIMARY KEY AUTOINCREMENT, tienda TEXT, empresa INTEGER, cuando REAL, usuario TEXT,
                     cliente TEXT, importe REAL, forma TEXT, concepto TEXT, sesion TEXT, estado TEXT DEFAULT 'pendiente', aplicado_por TEXT, aplicado REAL, nota TEXT)""")
        return c

    def cb_admin(u):
        return es_admin(u) or u == "contabilidad"

    @app.post("/api/albt/cobro_libre")
    async def cobro_libre(request: Request):
        """{t, cliente, importe, forma, concepto}: la tienda cobra algo y deja escrito de quién es. En efectivo se apunta como
        entrada de efectivo en su caja del TPV (así el dinero del cajón tiene dueño); Mayte lo aplica luego a la factura o albarán."""
        b = await request.json()
        u, t = ctx(request, b.get("t") or "")
        cliente = (b.get("cliente") or "").strip()[:120]
        concepto = (b.get("concepto") or "").strip()[:200]
        forma = "tarjeta" if b.get("forma") == "tarjeta" else "efectivo"
        try:
            imp = round(float(str(b.get("importe") or 0).replace(",", ".")), 2)
        except ValueError:
            imp = 0
        if not cliente or imp <= 0:
            raise HTTPException(400, "Pon el cliente y el importe")
        ses = None
        if forma == "efectivo":
            f = getattr(app.state, "caja_apuntar", None)
            if not f:
                raise HTTPException(500, "No puedo apuntar en la caja ahora mismo")
            ses = guard(lambda: f({"tienda": t, "tipo": "in", "importe": imp, "motivo": f"Cobro {cliente}: {concepto}"[:120]}))
            if not ses:
                raise HTTPException(400, "La caja del TPV está cerrada: ábrela primero y vuelve a darle")
        with lock, cb_con() as c:
            c.execute("INSERT INTO cobros (tienda, empresa, cuando, usuario, cliente, importe, forma, concepto, sesion) VALUES (?,?,?,?,?,?,?,?,?)",
                      (t, TIENDAS[t]["empresa"], time.time(), u, cliente, imp, forma, concepto, ses))
        return {"ok": True, "sesion": ses}

    @app.get("/api/albt/cobros")
    def cobros(request: Request, t: str = ""):
        u, t = ctx(request, t)
        adm = cb_admin(u)
        with cb_con() as c:
            if adm:
                rs = c.execute("SELECT * FROM cobros WHERE estado='pendiente' OR cuando > ? ORDER BY id DESC", (time.time() - 30 * 86400,)).fetchall()
            else:
                rs = c.execute("SELECT * FROM cobros WHERE tienda=? AND cuando > ? ORDER BY id DESC", (t, time.time() - 15 * 86400)).fetchall()
        return {"admin": adm, "cobros": [fila(r) for r in rs]}

    @app.post("/api/albt/cobros/{cid_}/aplicado")
    async def cobro_aplicado(cid_: int, request: Request):
        """Mayte (o administración) lo ha aplicado en contabilidad a su factura o albarán. {nota, deshacer}"""
        u = current_user(request)
        if not cb_admin(u):
            raise HTTPException(403, "Lo marca contabilidad")
        b = await request.json()
        with lock, cb_con() as c:
            if b.get("deshacer"):
                c.execute("UPDATE cobros SET estado='pendiente', aplicado_por=NULL, aplicado=NULL WHERE id=?", (cid_,))
            else:
                c.execute("UPDATE cobros SET estado='aplicado', aplicado_por=?, aplicado=?, nota=? WHERE id=?", (u, time.time(), (b.get("nota") or "")[:200], cid_))
        return {"ok": True}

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

    # ================= facturar albaranes de tienda (y los de pedidos) sin duplicar la venta =================
    # El TPV ya apuntó la venta y el IVA (cierre de caja) y, si fue «a su cuenta», la deuda del cliente en su 430.
    # Al facturar: factura normal al cliente + un asiento que quita del TPV esa misma venta e IVA contra el 430 del cliente.
    #   · a su cuenta -> ese 430 se concilia con la deuda que dejó el TPV (queda debiendo solo la factura)
    #   · pagado      -> ese 430 se concilia con la propia factura (sale cobrada; el dinero ya está en la caja)
    def puede_facturar(u):
        mods = getattr(app.state, "modulos_de", None)
        return bool(es_admin(u) or u == "contabilidad" or (mods and "facturacion" in (mods(u) or [])))

    _cache = {}

    def cuenta_codigo(cid, code):
        k = ("acc", cid, code)
        if k not in _cache:
            a = odoo.search_read("account.account", [("code", "=", code)], ["id"], [cid], limit=1)
            _cache[k] = a[0]["id"] if a else None
        return _cache[k]

    def diario_varios(cid):
        k = ("misc", cid)
        if k not in _cache:
            j = odoo.search_read("account.journal", [("type", "=", "general"), ("company_id", "=", cid)], ["id", "code", "name"], [cid], limit=20)
            j = sorted(j, key=lambda x: (x["code"] != "MISC", "vari" not in x["name"].lower(), x["id"]))
            _cache[k] = j[0]["id"] if j else None
        return _cache[k]

    def cuentas_iva(cid, tax_ids):
        out = {}
        for t in set(tax_ids):
            k = ("tax", cid, t)
            if k not in _cache:
                r = odoo.search_read("account.tax.repartition.line", [("tax_id", "=", t), ("repartition_type", "=", "tax"), ("document_type", "=", "invoice")],
                                     ["account_id"], [cid], limit=1)
                _cache[k] = r[0]["account_id"][0] if r and r[0].get("account_id") else None
            out[t] = _cache[k]
        return out

    def cuenta_ventas(cid, pids):
        out = {}
        falta = [p for p in set(pids) if ("inc", cid, p) not in _cache]
        if falta:
            ps = odoo.search_read("product.product", [("id", "in", falta)], ["property_account_income_id", "categ_id"], [cid])
            cats = {}
            for p in ps:
                if p.get("property_account_income_id"):
                    _cache[("inc", cid, p["id"])] = p["property_account_income_id"][0]
                elif p.get("categ_id"):
                    cats.setdefault(p["categ_id"][0], []).append(p["id"])
                # sin cuenta ni categoría (p. ej. «Material de Papelería»): se queda con la 700000 de abajo
            if cats:
                for cg in odoo.search_read("product.category", [("id", "in", list(cats))], ["property_account_income_categ_id"], [cid]):
                    for pid in cats[cg["id"]]:
                        _cache[("inc", cid, pid)] = (cg.get("property_account_income_categ_id") or [None])[0]
        for p in set(pids):
            out[p] = _cache.get(("inc", cid, p)) or cuenta_codigo(cid, "700000")
        return out

    def partner_com(pid):
        p = odoo.search_read("res.partner", [("id", "=", pid)], ["commercial_partner_id", "name"], TODAS)
        return p[0]["commercial_partner_id"] if p else [pid, ""]

    @app.get("/api/albt/fmes")
    def fmes_lista(request: Request, empresa: int = 0):
        """Clientes con albaranes de tienda pendientes de facturar (agrupados por cliente)."""
        u = current_user(request)
        if not puede_facturar(u):
            raise HTTPException(403, "Solo administración y contabilidad")
        try:
            sincronizar()
        except Exception:
            pass
        with con() as c:
            rs = [fila(r) for r in c.execute("SELECT * FROM alb WHERE estado='pendiente'" + (" AND empresa=?" if empresa else "") + " ORDER BY fecha",
                                             (empresa,) if empresa else ()).fetchall()]

        def run():
            coms = {}
            for pid in {r["partner_id"] for r in rs}:
                coms[pid] = partner_com(pid)
            g = {}
            for r in rs:
                cp = coms[r["partner_id"]]
                k = (cp[0], r["empresa"])
                x = g.setdefault(k, {"partner_id": cp[0], "cliente": cp[1], "empresa": r["empresa"], "empresa_n": EMPRESA.get(r["empresa"], ""),
                                     "n": 0, "total": 0, "a_cuenta": 0, "pagado": 0, "desde": r["fecha"]})
                x["n"] += 1; x["total"] += r["importe"]; x["a_cuenta" if not r["pagado"] else "pagado"] += r["importe"]
            return sorted(g.values(), key=lambda x: x["cliente"])
        return guard(run)

    @app.get("/api/albt/fmes/{pid}")
    def fmes_cliente(request: Request, pid: int, empresa: int = 1, factura_empresa: int = 0):
        """Todo lo pendiente de facturar de un cliente en una empresa: tickets de tienda pasados a albarán y pedidos con albarán sin facturar."""
        u = current_user(request)
        if not puede_facturar(u):
            raise HTTPException(403, "Solo administración y contabilidad")

        def run():
            hijos = {p["id"] for p in odoo.search_read("res.partner", [("id", "child_of", pid)], ["id"], TODAS, limit=500)}
            with con() as c:
                al = [fila(r) for r in c.execute("SELECT * FROM alb WHERE estado='pendiente' AND empresa=? ORDER BY fecha", (empresa,)).fetchall() if r["partner_id"] in hijos]
            fe = factura_empresa or empresa
            sos = odoo.search_read("sale.order", [("partner_id", "child_of", pid), ("company_id", "=", fe), ("invoice_status", "=", "to invoice"), ("state", "=", "sale")],
                                   ["name", "date_order", "amount_total", "client_order_ref", "picking_ids"], [fe], limit=100, order="date_order")
            pks = {}
            allp = [i for s in sos for i in s["picking_ids"]]
            if allp:
                for p in odoo.search_read("stock.picking", [("id", "in", allp), ("state", "=", "done"), ("picking_type_code", "=", "outgoing")], ["name", "date_done"], TODAS):
                    pks[p["id"]] = p
            cli = odoo.search_read("res.partner", [("id", "=", pid)], ["name", "vat", "property_payment_term_id"], TODAS)
            return {"cliente": cli[0]["name"] if cli else "", "nif": (cli[0].get("vat") or "") if cli else "", "empresa": empresa, "empresa_n": EMPRESA.get(empresa, ""),
                    "albaranes_tienda": al,
                    "pedidos": [{"id": s["id"], "ref": s["name"], "fecha": (s["date_order"] or "")[:10], "total": s["amount_total"], "su_ref": s.get("client_order_ref") or "",
                                 "albaranes": [pks[i]["name"] for i in s["picking_ids"] if i in pks]} for s in sos]}
        return guard(run)

    def impuesto_en(tid, cid_de, cid_a):
        """El mismo IVA (mismo %) en la otra empresa."""
        k = ("taxmap", tid, cid_a)
        if k not in _cache:
            t = odoo.search_read("account.tax", [("id", "=", tid)], ["amount", "amount_type", "type_tax_use", "price_include", "name"], [cid_de])
            r = odoo.search_read("account.tax", [("company_id", "=", cid_a), ("type_tax_use", "=", "sale"), ("amount", "=", t[0]["amount"]),
                                                 ("amount_type", "=", t[0]["amount_type"])], ["id", "name"], [cid_a], limit=5) if t else []
            r.sort(key=lambda x: x["name"] != t[0]["name"])   # mismo nombre primero (21% G = bienes, no 21% S)
            _cache[k] = r[0]["id"] if r else None
        if not _cache[k]:
            raise HTTPException(400, "No encuentro el mismo IVA en la empresa que factura")
        return _cache[k]

    def facturar(u, pid, empresa, alb_ids, so_ids, ref="", fecha=None):
        cid = empresa   # empresa que hace la factura
        fecha = fecha or time.strftime("%Y-%m-%d")
        with con() as c:
            als = [fila(r) for r in c.execute(f"SELECT * FROM alb WHERE id IN ({','.join('?' * len(alb_ids))})", alb_ids).fetchall()] if alb_ids else []
        if any(a["estado"] != "pendiente" for a in als):
            raise HTTPException(400, "Alguno de esos albaranes ya no está pendiente")
        tcs = {a["empresa"] for a in als}
        if len(tcs) > 1:
            raise HTTPException(400, "Marca albaranes de tiendas de una misma empresa")
        tc = tcs.pop() if tcs else cid   # empresa de la tienda (donde el TPV apuntó la venta)
        if tc != cid and any(a["pagado"] for a in als):
            raise HTTPException(400, "Los tickets ya cobrados en tienda se facturan desde la empresa de la tienda")
        oids = [a["pos_order_id"] for a in als]
        oo = {o["id"]: o for o in odoo.search_read("pos.order", [("id", "in", oids)], ["name", "account_move", "session_id", "amount_total", "partner_id"], [tc])} if oids else {}
        if any(o.get("account_move") for o in oo.values()):
            raise HTTPException(400, "Algún ticket ya tiene factura en Odoo: revísalo antes")
        if als:
            ya = odoo.search_read("account.move", [("move_type", "=", "out_invoice"), ("state", "!=", "cancel"),
                                                   ("invoice_origin", "in", [a["numero"] for a in als])], ["name"], TODAS, limit=5)
            if ya:
                raise HTTPException(400, "Ya hay factura de ese albarán: " + ", ".join(x["name"] for x in ya) + ". Avisa a Claude para cerrarlo sin duplicar.")
        ls = odoo.search_read("pos.order.line", [("order_id", "in", oids)], ["order_id", "product_id", "full_product_name", "qty", "price_unit", "discount",
                                                                             "tax_ids", "price_subtotal", "price_subtotal_incl"], [tc], limit=5000) if oids else []
        nombres = {a["pos_order_id"]: a["numero"] for a in als}
        # 1) la factura: la de los pedidos (si hay) y se le añaden las líneas de los tickets
        inv = None
        if so_ids:
            ctx_so = {"allowed_company_ids": [cid], "active_model": "sale.order", "active_ids": so_ids}
            w = odoo.call("sale.advance.payment.inv", "create", [cid], vals_list=[{"advance_payment_method": "delivered", "sale_order_ids": [[6, 0, so_ids]]}], context=ctx_so)
            w = w[0] if isinstance(w, list) else w
            odoo.call("sale.advance.payment.inv", "create_invoices", [cid], ids=[w], context=ctx_so)
            sos = odoo.search_read("sale.order", [("id", "in", so_ids)], ["invoice_ids"], [cid])
            cand = sorted({i for s in sos for i in s["invoice_ids"]})
            dr = odoo.search_read("account.move", [("id", "in", cand), ("state", "=", "draft"), ("move_type", "=", "out_invoice")], ["id"], [cid], order="id desc", limit=1) if cand else []
            if not dr:
                raise HTTPException(500, "No se ha creado la factura de los pedidos")
            inv = dr[0]["id"]
        lineas = []
        for o in sorted(oids):
            lineas.append([0, 0, {"display_type": "line_section", "name": f"Albarán {nombres[o]} (ticket {oo[o]['name']})"}])
            for l in [x for x in ls if x["order_id"][0] == o]:
                lineas.append([0, 0, {"product_id": (l.get("product_id") or [False])[0], "name": l.get("full_product_name") or (l.get("product_id") or [0, ""])[1],
                                      "quantity": l["qty"], "price_unit": l["price_unit"], "discount": l.get("discount") or 0,
                                      "tax_ids": [[6, 0, l.get("tax_ids") or [] if tc == cid else [impuesto_en(t, tc, cid) for t in l.get("tax_ids") or []]]]}])
        origen = ", ".join(nombres[o] for o in sorted(oids))
        if inv:
            if lineas:
                odoo.call("account.move", "write", [cid], ids=[inv], vals={"invoice_line_ids": lineas})
            if ref:
                odoo.call("account.move", "write", [cid], ids=[inv], vals={"ref": ref})
        else:
            v = {"move_type": "out_invoice", "partner_id": pid, "company_id": cid, "invoice_date": fecha, "invoice_origin": origen,
                 "invoice_line_ids": lineas}
            if ref:
                v["ref"] = ref
            r = odoo.call("account.move", "create", [cid], vals_list=[v], context={"default_move_type": "out_invoice"})
            inv = r[0] if isinstance(r, list) else r
        if fecha != time.strftime("%Y-%m-%d"):
            odoo.call("account.move", "write", [cid], ids=[inv], vals={"invoice_date": fecha})
        odoo.call("account.move", "action_post", [cid], ids=[inv])
        fac = odoo.search_read("account.move", [("id", "=", inv)], ["name", "amount_total", "line_ids"], [cid])[0]
        from .odoo import pdf_oficial
        pdf_oficial(odoo, inv, cid)
        tc = tc if als else cid
        aj = None
        cf = cid
        cid = tc   # el asiento va en la empresa de la tienda
        if als:
            # 2) asiento que quita del TPV la venta y el IVA de esos tickets
            inc = cuenta_ventas(cid, [l["product_id"][0] for l in ls if l.get("product_id")])
            ivas = cuentas_iva(cid, [t for l in ls for t in (l.get("tax_ids") or [])])
            debe = {}
            for l in ls:
                a = inc.get((l.get("product_id") or [0])[0]) or cuenta_codigo(cid, "700000")
                debe[a] = debe.get(a, 0) + l["price_subtotal"]
                iva = l["price_subtotal_incl"] - l["price_subtotal"]
                if abs(iva) > 0.0001:
                    ta = ivas.get((l.get("tax_ids") or [0])[0]) or cuenta_codigo(cid, "477000")
                    debe[ta] = debe.get(ta, 0) + iva
            cuenta_t = sum(a["importe"] for a in als if not a["pagado"])
            pagado_t = sum(a["importe"] for a in als if a["pagado"])
            total = round(cuenta_t + pagado_t, 2)
            lin = [[0, 0, {"account_id": a, "debit": round(v, 2) if v > 0 else 0, "credit": round(-v, 2) if v < 0 else 0, "name": f"Venta TPV facturada en {fac['name']}"}]
                   for a, v in debe.items() if abs(round(v, 2)) > 0]
            dif = round(total - sum(x[2]["debit"] - x[2]["credit"] for x in lin), 2)
            if dif and lin:   # céntimos de redondeo del TPV
                x = lin[-1][2]
                if x["debit"]:
                    x["debit"] = round(x["debit"] + dif, 2)
                else:
                    x["credit"] = round(x["credit"] - dif, 2)
            r430 = cuenta_codigo(cid, "430000")
            if cuenta_t:
                lin.append([0, 0, {"account_id": r430, "partner_id": pid, "credit": round(cuenta_t, 2), "debit": 0, "name": f"TPV a su cuenta facturado en {fac['name']}"}])
            if pagado_t:
                lin.append([0, 0, {"account_id": r430, "partner_id": pid, "credit": round(pagado_t, 2), "debit": 0, "name": f"Cobrado en tienda · {fac['name']}"}])
            r = odoo.call("account.move", "create", [cid], vals_list=[{"move_type": "entry", "journal_id": diario_varios(cid), "date": fecha,
                                                                       "ref": f"{fac['name']}: anula venta TPV de {origen}", "line_ids": lin}])
            aj = r[0] if isinstance(r, list) else r
            odoo.call("account.move", "action_post", [cid], ids=[aj])
            ajl = odoo.search_read("account.move.line", [("move_id", "=", aj), ("account_id", "=", r430)], ["id", "name", "credit"], [cid])
            fl = odoo.search_read("account.move.line", [("move_id", "=", inv), ("account_id.account_type", "=", "asset_receivable")], ["id"], [cf])
            pag = [x["id"] for x in ajl if x["name"].startswith("Cobrado")]
            if pag and fl and cf == cid:
                odoo.call("account.move.line", "reconcile", [cid], ids=pag + [fl[0]["id"]])
            try:   # que el botón de Nextdoo no deje volver a facturarlos
                odoo.call("pos.order", "write", [cid], ids=oids, vals={"albaran_invoice_state": "invoiced"})
            except Exception:
                pass
        with lock, con() as c:
            for a in als:
                c.execute("UPDATE alb SET estado='facturado', factura=?, factura_id=?, ajuste_id=?, facturado=?, facturado_por=?, conciliado=?, empresa_factura=?, nota=? WHERE id=?",
                          (fac["name"], inv, aj, time.time(), u, 1 if a["pagado"] else 0, cf,
                           (f"Facturado por {EMPRESA.get(cf, cf)}: pendiente del cruce de fin de mes {EMPRESA.get(tc, tc).split()[0]} → {EMPRESA.get(cf, cf).split()[0]}") if cf != tc else None, a["id"]))
        conciliar()
        return {"ok": True, "factura": fac["name"], "factura_id": inv, "total": fac["amount_total"], "albaranes": [a["numero"] for a in als]}

    def conciliar():
        """«A su cuenta»: la deuda que dejó el TPV (430 del cliente en el cierre de caja) se cierra con el asiento de la factura.
        Si la caja aún no se había cerrado al facturar, se hace solo en cuanto se cierra."""
        with con() as c:
            rs = [fila(r) for r in c.execute("SELECT * FROM alb WHERE estado='facturado' AND ajuste_id IS NOT NULL AND conciliado=0").fetchall()]
        for aj in {r["ajuste_id"] for r in rs}:
            grupo = [r for r in rs if r["ajuste_id"] == aj]
            cid = grupo[0]["empresa"]
            try:
                oo = odoo.search_read("pos.order", [("id", "in", [g["pos_order_id"] for g in grupo])], ["session_id", "partner_id"], [cid])
                ses = odoo.search_read("pos.session", [("id", "in", list({o["session_id"][0] for o in oo}))], ["state", "move_id"], [cid])
                if any(s["state"] != "closed" or not s.get("move_id") for s in ses):
                    continue
                r430 = cuenta_codigo(cid, "430000")
                ajl = [x for x in odoo.search_read("account.move.line", [("move_id", "=", aj), ("account_id", "=", r430), ("reconciled", "=", False)],
                                                   ["id", "name"], [cid]) if x["name"].startswith("TPV a su cuenta")]
                partners = list({o["partner_id"][0] for o in oo})
                tl = odoo.search_read("account.move.line", [("move_id", "in", [s["move_id"][0] for s in ses]), ("account_id", "=", r430),
                                                            ("partner_id", "in", partners), ("reconciled", "=", False)], ["id"], [cid])
                if ajl and tl:
                    odoo.call("account.move.line", "reconcile", [cid], ids=[x["id"] for x in ajl] + [x["id"] for x in tl])
                with lock, con() as c:
                    c.execute("UPDATE alb SET conciliado=1 WHERE ajuste_id=?", (aj,))
            except Exception as e:
                print("[albaranes tienda] conciliar", aj, e, flush=True)

    @app.post("/api/albt/fmes/facturar")
    async def fmes_facturar(request: Request):
        """{partner_id, empresa, albaranes: [ids], pedidos: [ids], ref}: una sola factura con todo lo marcado."""
        u = current_user(request)
        if not puede_facturar(u):
            raise HTTPException(403, "Solo administración y contabilidad")
        b = await request.json()
        alb_ids = [int(x) for x in b.get("albaranes") or []]
        so_ids = [int(x) for x in b.get("pedidos") or []]
        if not alb_ids and not so_ids:
            raise HTTPException(400, "Marca algún albarán")
        return guard(lambda: facturar(u, int(b.get("partner_id") or 0), int(b.get("factura_empresa") or b.get("empresa") or 1), alb_ids, so_ids, (b.get("ref") or "").strip()[:60]))

    # ── Cierre de año: tickets antiguos «a su cuenta» que se quedaron sin facturar (recuperados) ──
    NORMAL = ("<p>Estimado cliente:</p><p>Le adjuntamos la factura <b>{fac}</b>, por importe de <b>{imp}</b>, de las compras retiradas en nuestras tiendas "
              "(aparece cada ticket con su número y lo que llevaba).</p><p>Para cualquier duda, conteste a este correo.</p><p>Un saludo,<br>Folder Castellón</p>")
    CARTA = ("<p>Estimado cliente:</p><p>Al hacer el cierre del ejercicio hemos visto que unas compras que retiraron en nuestras tiendas "
             "con ticket, a cuenta, se quedaron sin facturar. Le adjuntamos la factura <b>{fac}</b>, por importe de <b>{imp}</b>, "
             "en la que aparece cada ticket con su número y lo que llevaba.</p>"
             "<p>Si tiene cualquier duda o no reconoce alguno de los tickets, conteste a este correo y lo revisamos.</p>"
             "<p>Disculpe las molestias y muchas gracias.</p><p>Un saludo,<br>Folder Castellón</p>")

    @app.get("/api/albt/cierre")
    def cierre_lista(request: Request):
        u = current_user(request)
        if not puede_facturar(u):
            raise HTTPException(403, "Solo administración y contabilidad")
        with con() as c:
            rs = [fila(r) for r in c.execute("SELECT * FROM alb WHERE origen='recuperado' ORDER BY fecha").fetchall()]

        def run():
            coms, g = {}, {}
            for pid in {r["partner_id"] for r in rs}:
                coms[pid] = partner_com(pid)
            for r in rs:
                cp = coms[r["partner_id"]]
                k = (cp[0], r["empresa"])
                x = g.setdefault(k, {"partner_id": cp[0], "cliente": cp[1], "empresa": r["empresa"], "n": 0, "total": 0, "desde": r["fecha"], "hasta": r["fecha"],
                                     "ids": [], "facturas": {}, "pendientes": 0, "imp_pend": 0, "ya": 0})
                x["n"] += 1; x["total"] = round(x["total"] + r["importe"], 2); x["hasta"] = r["fecha"]
                if r["estado"] == "pendiente":
                    x["ids"].append(r["id"]); x["pendientes"] += 1; x["imp_pend"] = round(x["imp_pend"] + r["importe"], 2)
                    x["min_pend"] = min(x.get("min_pend") or r["fecha"], r["fecha"])
                elif r["estado"] == "facturado" and not r.get("factura_id"):
                    x["ya"] += 1
                elif r["estado"] == "facturado" and r.get("factura_id"):
                    fx = x["facturas"].setdefault(r["factura_id"], {"id": r["factura_id"], "nombre": r["factura"], "empresa": r.get("empresa_factura") or r["empresa"], "desde": r["fecha"]})
                    fx["desde"] = min(fx["desde"], r["fecha"])
            pids = list({x["partner_id"] for x in g.values()})
            ult, mails = {}, {}
            for m in odoo.search_read("account.move", [("commercial_partner_id", "in", pids), ("move_type", "=", "out_invoice"), ("state", "=", "posted"),
                                                       ("company_id", "in", [1, 4, 5])], ["commercial_partner_id", "company_id"], TODAS, order="invoice_date desc, id desc", limit=3000):
                ult.setdefault(m["commercial_partner_id"][0], m["company_id"][0])
            for p in odoo.search_read("res.partner", [("id", "in", pids)], ["email"], TODAS):
                mails[p["id"]] = p.get("email") or ""
            enviadas = {}
            fids = [f for x in g.values() for f in x["facturas"]]
            if fids:
                for m in odoo.search_read("account.move", [("id", "in", fids)], ["amount_total", "state", "payment_state"], TODAS):
                    enviadas[m["id"]] = m
            with cb_con() as c:
                env = {r["factura_id"] for r in c.execute("SELECT factura_id FROM cierre_env").fetchall()}
            out = []
            for x in g.values():
                x["sugerida"] = ult.get(x["partner_id"], x["empresa"])
                x["email"] = mails.get(x["partner_id"], "")
                x["facturas"] = [dict(f, total=(enviadas.get(f["id"]) or {}).get("amount_total"), enviada=f["id"] in env) for f in x["facturas"].values()]
                out.append(x)
            return sorted(out, key=lambda x: x["cliente"])
        return guard(run)

    @app.post("/api/albt/cierre/facturar")
    async def cierre_facturar(request: Request):
        """{partner_id, empresa (la que factura), fecha, ids}: una factura con todos sus tickets recuperados, con la fecha elegida."""
        u = current_user(request)
        if not puede_facturar(u) or not es_admin(u):
            raise HTTPException(403, "Solo administración")
        b = await request.json()
        fecha = (b.get("fecha") or "").strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", fecha):
            raise HTTPException(400, "Fecha no válida")
        ids = [int(x) for x in b.get("ids") or []]
        if not ids:
            raise HTTPException(400, "Sin tickets")
        return guard(lambda: facturar(u, int(b["partner_id"]), int(b.get("empresa") or 1), ids, [], (b.get("ref") or "").strip()[:60], fecha))

    @app.post("/api/albt/cierre/enviar")
    async def cierre_enviar(request: Request):
        """{factura_id, empresa}: manda al cliente la factura con la carta de cierre de año."""
        u = current_user(request)
        if not es_admin(u):
            raise HTTPException(403, "Solo administración")
        b = await request.json()
        mid, cid = int(b["factura_id"]), int(b.get("empresa") or 1)

        def run():
            from email.utils import formataddr
            m = odoo.search_read("account.move", [("id", "=", mid)], ["name", "amount_total", "commercial_partner_id", "invoice_pdf_report_id", "company_id"], TODAS)
            if not m:
                raise HTTPException(404, "Factura no encontrada")
            m = m[0]; cid2 = m["company_id"][0]
            if not m.get("invoice_pdf_report_id"):
                from .odoo import pdf_oficial
                pdf_oficial(odoo, mid, cid2)
                m = odoo.search_read("account.move", [("id", "=", mid)], ["name", "amount_total", "commercial_partner_id", "invoice_pdf_report_id", "company_id"], TODAS)[0]
            para = (b.get("email") or "").strip() or (odoo.search_read("res.partner", [("id", "=", m["commercial_partner_id"][0])], ["email"], TODAS)[0].get("email") or "")
            if "@" not in para:
                raise HTTPException(400, "El cliente no tiene email en Odoo")
            emp = odoo.search_read("res.company", [("id", "=", cid2)], ["email", "name"], [cid2])[0]
            de = formataddr(("Folder Castellón", emp.get("email") or ""))
            imp = f"{m['amount_total']:,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")
            carta = b.get("carta", True)
            vals = {"subject": f"Factura {m['name']} - tickets pendientes de facturar - Folder Castellón" if carta else f"Factura {m['name']} - Folder Castellón", "email_from": de, "reply_to": de, "email_to": para,
                    "body_html": (CARTA if carta else NORMAL).format(fac=m["name"], imp=imp), "model": "account.move", "res_id": mid, "auto_delete": False}
            if m.get("invoice_pdf_report_id"):
                vals["attachment_ids"] = [[6, 0, [m["invoice_pdf_report_id"][0]]]]
            r = odoo.call("mail.mail", "create", [cid2], vals_list=[vals])
            r = r[0] if isinstance(r, list) else r
            odoo.call("mail.mail", "send", [cid2], ids=[r])
            try:
                odoo.call("account.move", "write", [cid2], ids=[mid], vals={"is_move_sent": True})
                odoo.call("account.move", "message_post", [cid2], ids=[mid], body=f"Enviada desde el panel ({'con carta de cierre de año' if carta else 'envío normal'}) a {para} por {u}.",
                          message_type="comment", subtype_xmlid="mail.mt_note")
            except Exception:
                pass
            with lock, cb_con() as c:
                c.execute("INSERT OR REPLACE INTO cierre_env VALUES (?,?,?)", (mid, para, time.time()))
            return {"ok": True, "para": para}
        return guard(run)

    @app.post("/api/albt/factura_ahora")
    async def factura_ahora(request: Request):
        """{id}: la tienda le hace la factura en el momento a un cliente que ya ha pagado."""
        b = await request.json()
        u, t = ctx(request, b.get("t") or "")
        with con() as c:
            r = c.execute("SELECT * FROM alb WHERE id=?", (int(b.get("id") or 0),)).fetchone()
        if not r or (r["tienda"] != t and not es_admin(u)):
            raise HTTPException(404, "No encuentro el albarán")
        if not r["pagado"]:
            raise HTTPException(400, "Este va a su cuenta: se factura a final de mes desde administración")
        return guard(lambda: facturar(u, partner_com(r["partner_id"])[0], r["empresa"], [r["id"]], []))

    @app.get("/api/albt/factura_pdf/{mid}")
    def factura_pdf(request: Request, mid: int):
        u = current_user(request)
        propia = tienda_de(u)
        propia = "T3" if propia == "TL" else propia
        with con() as c:
            r = c.execute("SELECT * FROM alb WHERE factura_id=? LIMIT 1", (mid,)).fetchone()
        if not puede_facturar(u) and not (r and propia == r["tienda"]):
            raise HTTPException(403, "No es de tu tienda")
        from fastapi.responses import Response
        import httpx

        def run():
            from .odoo import pdf_oficial
            mc = odoo.search_read("account.move", [("id", "=", mid)], ["company_id"], TODAS)
            if mc:
                pdf_oficial(odoo, mid, mc[0]["company_id"][0])
            url = odoo.call("account.move", "get_portal_url", TODAS, ids=[mid], report_type="pdf", download=True)
            url = url[0] if isinstance(url, list) else url
            from .odoo import pdf_de
            pdf = pdf_de(httpx.get(odoo.url + url, timeout=60, follow_redirects=True).content)
            if not pdf:
                raise HTTPException(502, "No se pudo sacar el PDF")
            return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="factura_{mid}.pdf"'})
        return guard(run)

    def bucle():
        while True:
            time.sleep(600)
            try:
                sincronizar()
                conciliar()
            except Exception as e:
                print("[albaranes tienda]", e, flush=True)
    threading.Thread(target=bucle, daemon=True).start()
