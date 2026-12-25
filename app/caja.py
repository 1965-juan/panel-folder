"""Cajas de tiendas: retiradas (e ingresos) de efectivo que hace el administrador desde el panel.

- Juan apunta cuánto se lleva de cada tienda. Si la caja de esa tienda está abierta se apunta al momento en su sesión del TPV
  (igual que el botón «Entrada/Salida de efectivo» del TPV: pasa de la caja de la tienda a la caja general).
- Si la caja ya está cerrada (lo normal: lo retira por la noche), queda pendiente y se apunta solo en cuanto la tienda abra la caja
  al día siguiente. Las chicas no tienen que hacer nada: el cierre les sale cuadrado con lo que queda.
"""
import json
import sqlite3
import threading
import time

from fastapi import HTTPException, Request

from .tienda import TIENDAS

CAJAS = ["T1", "T2", "T3", "AC"]


def setup(app, *, odoo, current_user, guard, data_dir, es_admin):
    lock = threading.Lock()
    db = data_dir / "caja.db"

    def con():
        c = sqlite3.connect(db, timeout=20)
        c.row_factory = sqlite3.Row
        c.execute("""CREATE TABLE IF NOT EXISTS mov (id INTEGER PRIMARY KEY AUTOINCREMENT, tienda TEXT, tipo TEXT, importe REAL, motivo TEXT,
                     cuando REAL, usuario TEXT, estado TEXT DEFAULT 'pendiente', sesion TEXT, aplicado REAL, error TEXT)""")
        return c

    def admin(request):
        u = current_user(request)
        if not es_admin(u):
            raise HTTPException(403, "Solo el administrador")
        return u

    def sesion_abierta(t):
        cfg = TIENDAS[t]
        s = odoo.search_read("pos.session", [("config_id", "=", cfg["pos"]), ("state", "=", "opened")], ["id", "name"], [cfg["empresa"]], limit=1)
        return s[0] if s else None

    def apuntar(m):
        """Apunta un movimiento en la sesión abierta de su tienda. Devuelve el nombre de la sesión o None si está cerrada."""
        t = m["tienda"]
        s = sesion_abierta(t)
        if not s:
            return None
        cid = TIENDAS[t]["empresa"]
        imp = round(float(m["importe"]), 2)
        extras = {"formattedAmount": f"{imp:.2f} €".replace(".", ","), "translatedType": "salida" if m["tipo"] == "out" else "entrada"}
        args = dict(_type=m["tipo"], amount=imp, reason=m["motivo"] or ("Retirada de efectivo" if m["tipo"] == "out" else "Ingreso de efectivo"), extras=extras)
        try:
            odoo.call("pos.session", "try_cash_in_out", [cid], ids=[s["id"]], partner_id=False, **args)
        except Exception as e:
            if "partner_id" not in str(e):
                raise
            odoo.call("pos.session", "try_cash_in_out", [cid], ids=[s["id"]], **args)
        return s["name"]

    app.state.caja_apuntar = apuntar   # otros módulos (cobros libres en tienda) apuntan entradas de efectivo

    def aplicar_pendientes():
        with con() as c:
            ps = [dict(r) for r in c.execute("SELECT * FROM mov WHERE estado='pendiente' ORDER BY id").fetchall()]
        for m in ps:
            try:
                ses = apuntar(m)
            except Exception as e:
                with lock, con() as c:
                    c.execute("UPDATE mov SET error=? WHERE id=?", (str(e)[:300], m["id"]))
                continue
            if ses:
                with lock, con() as c:
                    c.execute("UPDATE mov SET estado='apuntado', sesion=?, aplicado=?, error=NULL WHERE id=? AND estado='pendiente'", (ses, time.time(), m["id"]))

    def bucle():
        while True:
            time.sleep(120)
            try:
                aplicar_pendientes()
            except Exception as e:
                print("[caja]", e, flush=True)

    threading.Thread(target=bucle, daemon=True).start()

    @app.get("/api/caja")
    def caja_estado(request: Request):
        u = current_user(request)   # verlo: administrador y quien tenga el dashboard (contabilidad); retirar/anular solo el administrador
        if not es_admin(u) and not ({"dashboard", "comercial"} & set(app.state.modulos_de(u))):
            raise HTTPException(403, "Solo el administrador")

        def run():
            with con() as c:
                movs = [dict(r) for r in c.execute("SELECT * FROM mov ORDER BY id DESC LIMIT 60").fetchall()]
            out = []
            for t in CAJAS:
                cfg = TIENDAS[t]
                ss = odoo.search_read("pos.session", [("config_id", "=", cfg["pos"]), ("state", "in", ["opened", "closing_control", "closed"])],
                                      ["name", "state", "start_at", "stop_at", "cash_register_balance_start", "cash_register_balance_end", "cash_register_balance_end_real"],
                                      [cfg["empresa"]], limit=1, order="id desc")
                s = ss[0] if ss else {}
                abierta = s.get("state") in ("opened", "closing_control")
                efectivo = s.get("cash_register_balance_end") if abierta else s.get("cash_register_balance_end_real")
                pend = sum((m["importe"] if m["tipo"] == "in" else -m["importe"]) for m in movs if m["tienda"] == t and m["estado"] == "pendiente")
                lineas = odoo.search_read("account.bank.statement.line", [("journal_id.name", "=", cfg["caja"]), ("amount", "<", 0)],
                                          ["date", "payment_ref", "amount", "create_uid"], [cfg["empresa"]], limit=6, order="id desc")
                out.append({"tienda": t, "nombre": cfg["nombre"], "abierta": abierta, "sesion": s.get("name") or "",
                            "desde": (s.get("start_at") or "") if abierta else (s.get("stop_at") or ""),
                            "efectivo": round(efectivo or 0, 2), "pendiente": round(pend, 2),
                            "inicio": round(s.get("cash_register_balance_start") or 0, 2) if abierta else None, "queda": round((efectivo or 0) + pend, 2),
                            "salidas": [{"fecha": x["date"], "ref": x["payment_ref"], "importe": x["amount"], "quien": (x.get("create_uid") or [0, ""])[1]} for x in lineas
                                        if "-out-" in (x.get("payment_ref") or "")]})
            return {"cajas": out, "movs": movs, "admin": bool(es_admin(u))}
        return guard(run)

    @app.post("/api/caja/mover")
    async def caja_mover(request: Request):
        """{tienda, importe, tipo: out|in, motivo}"""
        u = admin(request)
        b = await request.json()
        t = (b.get("tienda") or "").upper()
        tipo = "in" if b.get("tipo") == "in" else "out"
        try:
            imp = round(float(str(b.get("importe")).replace(",", ".")), 2)
        except Exception:
            raise HTTPException(400, "Importe no válido")
        if t not in CAJAS or imp <= 0 or imp > 20000:
            raise HTTPException(400, "Tienda o importe no válido")
        motivo = (b.get("motivo") or "").strip()[:80] or ("Retirada de efectivo" if tipo == "out" else "Ingreso de efectivo")
        with lock, con() as c:
            mid = c.execute("INSERT INTO mov (tienda, tipo, importe, motivo, cuando, usuario) VALUES (?,?,?,?,?,?)", (t, tipo, imp, motivo, time.time(), u)).lastrowid
        m = {"id": mid, "tienda": t, "tipo": tipo, "importe": imp, "motivo": motivo}
        try:
            ses = apuntar(m)
        except Exception as e:
            with lock, con() as c:
                c.execute("UPDATE mov SET error=? WHERE id=?", (str(e)[:300], mid))
            return {"ok": True, "estado": "pendiente", "error": str(e)[:200]}
        if ses:
            with lock, con() as c:
                c.execute("UPDATE mov SET estado='apuntado', sesion=?, aplicado=? WHERE id=?", (ses, time.time(), mid))
            return {"ok": True, "estado": "apuntado", "sesion": ses}
        return {"ok": True, "estado": "pendiente"}

    @app.post("/api/caja/anular")
    async def caja_anular(request: Request):
        admin(request)
        b = await request.json()
        with lock, con() as c:
            n = c.execute("UPDATE mov SET estado='anulado' WHERE id=? AND estado='pendiente'", (int(b.get("id") or 0),)).rowcount
        if not n:
            raise HTTPException(400, "Solo se puede quitar si aún no se ha apuntado en la caja")
        return {"ok": True}
