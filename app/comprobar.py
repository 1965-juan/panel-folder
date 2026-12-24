"""Revisión de stock de artículos en las tiendas.

1. Desde el Panel AC (compras / almacén / administrador) se marcan artículos con la lupa y se lanza «Revisar stock».
2. A las TRES tiendas (T1, T2, Logipaper) les llega a su panel y por Telegram: cuentan lo que tienen de verdad y lo ponen.
   Las tiendas no tocan el stock.
3. Cuando han contado, almacén lo ve en el Panel AC (sistema vs contado en cada tienda), lo cuadra y valida:
   entonces se corrige el stock en Odoo.
4. Queda un registro (qué artículo, cuándo, cuánto había en el sistema y cuánto de verdad, quién validó) y en el
   Panel AC sale «stock revisado el día tal» en ese artículo.
"""
import sqlite3
import threading
import time

from fastapi import HTTPException, Request

from .tienda import TIENDAS

# ubicación de stock de cada tienda en Odoo (las mismas que usa traspasos)
LOC = {"T1": (34, 1), "T2": (40, 1), "T3": (46, 4)}
TIENDAS_REV = ["T1", "T2", "T3"]


def setup(app, *, odoo, current_user, guard, data_dir, es_admin, tienda_de, nombre_usuario):
    lock = threading.Lock()
    db = data_dir / "revision_stock.db"

    def con():
        c = sqlite3.connect(db, timeout=20)
        c.row_factory = sqlite3.Row
        c.execute("""CREATE TABLE IF NOT EXISTS rev (id INTEGER PRIMARY KEY AUTOINCREMENT, product_id INTEGER, nombre TEXT, codigo TEXT,
                     origen TEXT, pedido_por TEXT, cuando REAL, estado TEXT DEFAULT 'contando', validado REAL, validado_por TEXT, nota TEXT)""")
        c.execute("""CREATE TABLE IF NOT EXISTS cont (rev_id INTEGER, tienda TEXT, stock_sis REAL, real REAL, contado REAL, quien TEXT,
                     antes REAL, aplicado REAL, PRIMARY KEY (rev_id, tienda))""")
        return c

    def puede_pedir(u):
        return bool(es_admin(u) or u in ("compras", "almacen", "comercial", "marta"))

    def puede_validar(u):
        return bool(es_admin(u) or u in ("almacen", "comercial", "marta"))

    def abiertas():
        with con() as c:
            return {r["product_id"] for r in c.execute("SELECT product_id FROM rev WHERE estado IN ('contando','por_validar')")}
    app.state.comprobar_abiertas = abiertas

    def mi_tienda(u):
        t = tienda_de(u)
        return "T3" if t == "TL" else t

    def nom(t):
        return TIENDAS.get(t, {}).get("nombre", t)

    def avisar(t, texto):
        f = getattr(app.state, "tr_avisar", None)
        if f:
            try:
                f(t, texto)
            except Exception:
                pass

    def stock_odoo(pid, t):
        loc, emp = LOC[t]
        q = odoo.search_read("stock.quant", [("product_id", "=", pid), ("location_id", "=", loc)], ["quantity"], company_ids=[emp])
        return sum(x["quantity"] for x in q), q

    def con_conteos(rs):
        out = []
        with con() as c:
            for r in rs:
                d = dict(r)
                d["tiendas"] = {x["tienda"]: dict(x) for x in c.execute("SELECT * FROM cont WHERE rev_id=?", (r["id"],)).fetchall()}
                out.append(d)
        return out

    @app.post("/api/comprobar/pedir")
    async def pedir(request: Request):
        """{lineas: [{product_id, nombre, codigo, origen, stock: {loc_id: qty}}]}: revisión en las 3 tiendas de cada artículo."""
        u = current_user(request)
        if not puede_pedir(u):
            raise HTTPException(403, "Solo compras, almacén o administración")
        b = await request.json()
        tiendas = [t for t in (b.get("tiendas") or TIENDAS_REV) if t in TIENDAS_REV] or TIENDAS_REV   # a qué tiendas se pide
        nuevos, ya = [], 0
        with lock, con() as c:
            for l in (b.get("lineas") or [])[:200]:
                pid = int(l.get("product_id") or 0)
                if not pid:
                    continue
                if c.execute("SELECT 1 FROM rev WHERE product_id=? AND estado IN ('contando','por_validar')", (pid,)).fetchone():
                    ya += 1
                    continue
                rid = c.execute("INSERT INTO rev (product_id, nombre, codigo, origen, pedido_por, cuando) VALUES (?,?,?,?,?,?)",
                                (pid, l.get("nombre") or "", l.get("codigo") or "", l.get("origen") or "", u, time.time())).lastrowid
                st = l.get("stock") or {}
                for t in tiendas:
                    c.execute("INSERT INTO cont (rev_id, tienda, stock_sis) VALUES (?,?,?)", (rid, t, float(st.get(str(LOC[t][0])) or 0)))
                nuevos.append(l.get("nombre") or str(pid))
        if nuevos:
            lista = "\n".join("• " + n for n in nuevos[:15]) + ("\n…" if len(nuevos) > 15 else "")
            for t in tiendas:
                avisar(t, f"🔍 Revisión de stock: contad cuántas tenéis de verdad de {len(nuevos)} artículo{'s' if len(nuevos) > 1 else ''} "
                          f"y ponedlo en el panel (Mi tienda → Revisión de stock):\n{lista}")
        return {"ok": True, "pedidas": len(nuevos), "ya_estaban": ya, "tiendas": tiendas}

    @app.get("/api/comprobar/lista")
    def lista(request: Request):
        """Tienda: lo que tiene que contar. Compras / almacén / admin: revisiones abiertas + fecha de la última revisión de cada artículo."""
        u = current_user(request)
        mt = mi_tienda(u)
        with con() as c:
            if mt:
                rs = c.execute("""SELECT r.id, r.product_id, r.nombre, r.codigo, r.cuando, x.stock_sis, x.real, x.contado FROM rev r JOIN cont x ON x.rev_id=r.id
                                  WHERE x.tienda=? AND (r.estado='contando' AND x.real IS NULL OR x.contado > ?) ORDER BY x.real IS NOT NULL, r.id""",
                               (mt, time.time() - 2 * 86400)).fetchall()
                return {"tienda": mt, "contar": [dict(r) for r in rs]}
            if not puede_pedir(u):
                return {"abiertas": [], "revisados": {}}
            abiertas = con_conteos(c.execute("SELECT * FROM rev WHERE estado IN ('contando','por_validar') ORDER BY estado DESC, id").fetchall())
            rev = {r["product_id"]: r["validado"] for r in c.execute(
                "SELECT product_id, MAX(validado) validado FROM rev WHERE estado='validado' AND validado > ? GROUP BY product_id", (time.time() - 60 * 86400,)).fetchall()}
        return {"abiertas": abiertas, "revisados": rev, "puede_validar": puede_validar(u), "nombres": {t: nom(t) for t in TIENDAS_REV}}

    @app.post("/api/comprobar/contar")
    async def contar(request: Request):
        """{id (revisión), real}: la tienda dice cuántas tiene de verdad. No toca el stock: lo valida almacén."""
        u = current_user(request)
        t = mi_tienda(u)
        b = await request.json()
        if not t:
            if not es_admin(u):
                raise HTTPException(403, "Solo las tiendas")
            t = (b.get("tienda") or "").upper()
        try:
            real = max(0.0, float(str(b.get("real")).replace(",", ".")))
        except Exception:
            raise HTTPException(400, "Pon cuántas hay (0 si no hay ninguna)")
        rid = int(b.get("id") or 0)
        with lock, con() as c:
            r = c.execute("SELECT * FROM rev WHERE id=?", (rid,)).fetchone()
            if not r or r["estado"] not in ("contando", "por_validar"):
                raise HTTPException(404, "Esa revisión ya está cerrada")
            c.execute("UPDATE cont SET real=?, contado=?, quien=? WHERE rev_id=? AND tienda=?", (real, time.time(), nombre_usuario(u), rid, t))
            falta = c.execute("SELECT COUNT(*) FROM cont WHERE rev_id=? AND real IS NULL", (rid,)).fetchone()[0]
            if not falta and r["estado"] == "contando":
                c.execute("UPDATE rev SET estado='por_validar' WHERE id=?", (rid,))
        if not falta:
            avisar("AC", f"🔍 Revisión de stock lista para validar: {r['nombre']} (han contado las 3 tiendas). Panel AC → Revisión de stock.")
        return {"ok": True, "faltan": falta}

    @app.post("/api/comprobar/validar")
    async def validar(request: Request):
        """{id, ajustes: {T1: n, ...}}: almacén cuadra (puede cambiar lo contado) y valida: se corrige el stock en Odoo."""
        u = current_user(request)
        if not puede_validar(u):
            raise HTTPException(403, "Lo valida almacén")
        b = await request.json()
        rid = int(b.get("id") or 0)
        with con() as c:
            r = c.execute("SELECT * FROM rev WHERE id=?", (rid,)).fetchone()
            cs = {x["tienda"]: dict(x) for x in c.execute("SELECT * FROM cont WHERE rev_id=?", (rid,)).fetchall()}
        if not r or r["estado"] not in ("contando", "por_validar"):
            raise HTTPException(404, "Esa revisión ya está cerrada")
        aj = b.get("ajustes") or {}

        def run():
            cambios = []
            for t in TIENDAS_REV:
                v = aj.get(t, cs.get(t, {}).get("real"))
                if v in (None, ""):
                    continue   # esa tienda no ha contado: no se toca
                real = max(0.0, float(str(v).replace(",", ".")))
                antes, qs = stock_odoo(r["product_id"], t)
                if abs(antes - real) > 1e-6:
                    loc, emp = LOC[t]
                    if qs:
                        # todo en el primer quant; los demás a 0
                        for i, q in enumerate(qs):
                            odoo.call("stock.quant", "write", [emp], ids=[q["id"]], vals={"inventory_quantity": real if i == 0 else 0})
                        ids = [q["id"] for q in qs]
                    else:
                        n = odoo.call("stock.quant", "create", [emp], vals_list=[{"product_id": r["product_id"], "location_id": loc, "inventory_quantity": real}])
                        ids = [n[0] if isinstance(n, list) else n]
                    odoo.call("stock.quant", "action_apply_inventory", [emp], ids=ids)
                    cambios.append(f"{nom(t)} {antes:g}→{real:g}")
                with lock, con() as c:
                    c.execute("UPDATE cont SET real=?, antes=?, aplicado=? WHERE rev_id=? AND tienda=?", (real, antes, time.time(), rid, t))
            nota = ("Corregido: " + ", ".join(cambios)) if cambios else "Estaba bien en todas"
            with lock, con() as c:
                c.execute("UPDATE rev SET estado='validado', validado=?, validado_por=?, nota=? WHERE id=?", (time.time(), nombre_usuario(u), nota, rid))
            return {"ok": True, "nota": nota}
        return guard(run)

    @app.post("/api/comprobar/anular")
    async def anular(request: Request):
        u = current_user(request)
        if not puede_pedir(u):
            raise HTTPException(403, "Solo compras, almacén o administración")
        b = await request.json()
        with lock, con() as c:
            c.execute("UPDATE rev SET estado='anulado', validado=?, validado_por=? WHERE id=? AND estado IN ('contando','por_validar')",
                      (time.time(), nombre_usuario(u), int(b.get("id") or 0)))
        return {"ok": True}

    @app.get("/api/comprobar/registro")
    def registro(request: Request, q: str = "", dias: int = 90, solo_cambios: int = 0):
        """Registro de revisiones validadas: qué artículo, cuándo, sistema vs real en cada tienda y quién validó."""
        u = current_user(request)
        if not puede_pedir(u):
            raise HTTPException(403, "Solo compras, almacén o administración")
        with con() as c:
            rs = c.execute("SELECT * FROM rev WHERE estado='validado' AND validado > ? AND (nombre LIKE ? OR codigo LIKE ?) ORDER BY validado DESC LIMIT 500",
                           (time.time() - max(1, dias) * 86400, f"%{q}%", f"%{q}%")).fetchall()
        out = con_conteos(rs)
        if solo_cambios:
            out = [x for x in out if (x.get("nota") or "").startswith("Corregido")]
        return {"items": out, "nombres": {t: nom(t) for t in TIENDAS_REV}}
