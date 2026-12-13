"""Comprobar stock en tiendas.

Desde el Panel AC (compras / almacén / administrador) se marcan líneas y se piden «comprobar stock»: a cada tienda
donde el sistema dice que hay stock de ese artículo le llega la tarea en su panel (Mi tienda) y un aviso por Telegram.
La tienda cuenta lo que tiene de verdad y lo pone: el stock de esa tienda se corrige en Odoo con ese número
y quien lo pidió lo ve contestado en el Panel AC.
"""
import json
import sqlite3
import threading
import time

from fastapi import HTTPException, Request

from .tienda import TIENDAS

# ubicación de stock de cada tienda en Odoo (las mismas que usa traspasos)
LOC = {"T1": (34, 1), "T2": (40, 1), "T3": (46, 4)}
LOC_T = {v[0]: k for k, v in LOC.items()}


def setup(app, *, odoo, current_user, guard, data_dir, es_admin, tienda_de, nombre_usuario):
    lock = threading.Lock()
    db = data_dir / "comprobar.db"

    def con():
        c = sqlite3.connect(db, timeout=20)
        c.row_factory = sqlite3.Row
        c.execute("""CREATE TABLE IF NOT EXISTS comp (id INTEGER PRIMARY KEY AUTOINCREMENT, tienda TEXT, product_id INTEGER, nombre TEXT,
                     codigo TEXT, stock_sis REAL, origen TEXT, clave TEXT, pedido_por TEXT, cuando REAL, estado TEXT DEFAULT 'pendiente',
                     real REAL, antes REAL, respondido REAL, quien TEXT, nota TEXT)""")
        return c

    def puede_pedir(u):
        return bool(es_admin(u) or u in ("compras", "almacen"))

    def mi_tienda(u):
        t = tienda_de(u)
        return "T3" if t == "TL" else t

    def avisar(t, texto):
        f = getattr(app.state, "tr_avisar", None)
        if f:
            try:
                f(t, texto)
            except Exception:
                pass

    @app.post("/api/comprobar/pedir")
    async def pedir(request: Request):
        """{lineas: [{product_id, nombre, codigo, origen, clave, stock: {loc_id: qty}}]}: crea la comprobación en cada tienda con stock."""
        u = current_user(request)
        if not puede_pedir(u):
            raise HTTPException(403, "Solo compras, almacén o administración")
        b = await request.json()
        por_tienda, n = {}, 0
        with lock, con() as c:
            for l in (b.get("lineas") or [])[:200]:
                pid = int(l.get("product_id") or 0)
                if not pid:
                    continue
                for loc, q in (l.get("stock") or {}).items():
                    t = LOC_T.get(int(loc))
                    if not t or float(q or 0) <= 0:
                        continue
                    if c.execute("SELECT 1 FROM comp WHERE tienda=? AND product_id=? AND estado='pendiente'", (t, pid)).fetchone():
                        continue   # ya se le ha pedido y no ha contestado
                    c.execute("INSERT INTO comp (tienda, product_id, nombre, codigo, stock_sis, origen, clave, pedido_por, cuando) VALUES (?,?,?,?,?,?,?,?,?)",
                              (t, pid, l.get("nombre") or "", l.get("codigo") or "", float(q), l.get("origen") or "", l.get("clave") or "", u, time.time()))
                    por_tienda.setdefault(t, []).append(f"• {l.get('nombre') or pid} (el sistema dice {float(q):g})")
                    n += 1
        for t, ls in por_tienda.items():
            avisar(t, f"🔍 Comprobar stock ({len(ls)} artículo{'s' if len(ls) > 1 else ''}): contad lo que tenéis de verdad y ponedlo en el panel (Mi tienda).\n" + "\n".join(ls[:15]))
        return {"ok": True, "pedidas": n, "tiendas": sorted(por_tienda)}

    @app.get("/api/comprobar/lista")
    def lista(request: Request, t: str = ""):
        """Tienda: sus comprobaciones pendientes (y las últimas hechas). Compras / almacén / admin: todas."""
        u = current_user(request)
        mt = mi_tienda(u)
        with con() as c:
            if mt:
                rs = c.execute("SELECT * FROM comp WHERE tienda=? AND (estado='pendiente' OR respondido > ?) ORDER BY estado DESC, id DESC",
                               (mt, time.time() - 3 * 86400)).fetchall()
            elif puede_pedir(u) or es_admin(u):
                rs = c.execute("SELECT * FROM comp WHERE estado='pendiente' OR respondido > ? ORDER BY id DESC LIMIT 300", (time.time() - 7 * 86400,)).fetchall()
            else:
                rs = []
        return {"tienda": mt, "items": [dict(r) for r in rs], "nombres": {k: v["nombre"] for k, v in TIENDAS.items()}}

    @app.post("/api/comprobar/responder")
    async def responder(request: Request):
        """{id, real}: la tienda dice cuántas tiene de verdad; se corrige el stock de esa tienda en Odoo."""
        u = current_user(request)
        b = await request.json()
        with con() as c:
            r = c.execute("SELECT * FROM comp WHERE id=?", (int(b.get("id") or 0),)).fetchone()
        if not r or r["estado"] != "pendiente":
            raise HTTPException(404, "Esa comprobación ya no está pendiente")
        if mi_tienda(u) != r["tienda"] and not es_admin(u):
            raise HTTPException(403, "No es de tu tienda")
        try:
            real = max(0.0, float(str(b.get("real")).replace(",", ".")))
        except Exception:
            raise HTTPException(400, "Pon cuántas hay (0 si no hay ninguna)")

        def run():
            loc, emp = LOC[r["tienda"]]
            q = odoo.search_read("stock.quant", [("product_id", "=", r["product_id"]), ("location_id", "=", loc)], ["quantity"], company_ids=[emp], limit=1)
            antes = q[0]["quantity"] if q else 0
            if abs(antes - real) > 1e-6:
                if q:
                    qid = q[0]["id"]
                    odoo.call("stock.quant", "write", [emp], ids=[qid], vals={"inventory_quantity": real})
                else:
                    qid = odoo.call("stock.quant", "create", [emp], vals_list=[{"product_id": r["product_id"], "location_id": loc, "inventory_quantity": real}])
                    qid = qid[0] if isinstance(qid, list) else qid
                odoo.call("stock.quant", "action_apply_inventory", [emp], ids=[qid])
            nota = (f"stock corregido {antes:g} → {real:g}" if abs(antes - real) > 1e-6 else "estaba bien")
            with lock, con() as c:
                c.execute("UPDATE comp SET estado='hecho', real=?, antes=?, respondido=?, quien=?, nota=? WHERE id=?",
                          (real, antes, time.time(), nombre_usuario(u), nota, r["id"]))
            if abs(antes - real) > 1e-6:
                avisar("AC", f"🔍 {TIENDAS[r['tienda']]['nombre']}: {r['nombre']} — tienen {real:g} (el sistema decía {antes:g}). Stock corregido.")
            return {"ok": True, "antes": antes, "real": real, "nota": nota}
        return guard(run)

    @app.post("/api/comprobar/anular")
    async def anular(request: Request):
        u = current_user(request)
        if not puede_pedir(u):
            raise HTTPException(403, "Solo compras, almacén o administración")
        b = await request.json()
        with lock, con() as c:
            c.execute("UPDATE comp SET estado='anulado', respondido=?, quien=? WHERE id=? AND estado='pendiente'", (time.time(), nombre_usuario(u), int(b.get("id") or 0)))
        return {"ok": True}
