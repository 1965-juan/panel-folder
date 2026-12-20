"""Tareas de contabilidad para Juan: Mayte deja tareas, consultas y recordatorios (con fecha si hace falta)
y Juan las contesta desde el panel. Contestar puede dejarla acabada; si Mayte vuelve a escribir, se reabre.
A Juan le llega aviso por Telegram de cada tarea nueva y de cada mensaje de Mayte; en el resumen de las 8:15
salen las tareas abiertas y los recordatorios que vencen hoy o mañana."""
import json
import sqlite3
import threading
import time
import datetime as dt

from fastapi import HTTPException, Request

TIPOS = {"tarea": "📌 Tarea", "consulta": "❓ Consulta", "recordatorio": "⏰ Recordatorio"}


def setup(app, *, data_dir, current_user, es_admin, nombre_usuario):
    db = data_dir / "tareas.db"
    lock = threading.Lock()

    def con():
        c = sqlite3.connect(db, timeout=20)
        c.row_factory = sqlite3.Row
        c.execute("""CREATE TABLE IF NOT EXISTS tareas (id INTEGER PRIMARY KEY AUTOINCREMENT, creada REAL, autor TEXT, tipo TEXT,
                     texto TEXT, fecha TEXT, estado TEXT DEFAULT 'abierta', hecha REAL, msgs TEXT DEFAULT '[]',
                     visto_juan REAL DEFAULT 0, visto_autor REAL DEFAULT 0, cambio REAL, quien TEXT)""")
        return c

    def puede(u):
        if not (es_admin(u) or "tareas" in app.state.modulos_de(u)):
            raise HTTPException(403, "No tienes permiso para esto")
        return u

    def fila(r):
        d = dict(r)
        d["msgs"] = json.loads(d["msgs"] or "[]")
        return d

    def aviso(t):
        f = getattr(app.state, "tg_aviso", None)
        if f:
            try:
                f(t)
            except Exception:
                pass

    @app.get("/api/tareas")
    def lista(request: Request):
        u = puede(current_user(request))
        adm = es_admin(u)
        with con() as c:
            q = "SELECT * FROM tareas WHERE (estado='abierta' OR hecha > ?)" + ("" if adm else " AND autor=?")
            args = (time.time() - 45 * 86400,) + (() if adm else (u,))
            rs = [fila(r) for r in c.execute(q + " ORDER BY id DESC", args)]
        for t in rs:
            t["nuevo"] = (t["cambio"] or 0) > (t["visto_juan"] if adm else t["visto_autor"]) and (t["quien"] or t["autor"]) != u
        return {"tareas": rs, "hoy": dt.date.today().isoformat(), "admin": adm, "tipos": TIPOS}

    @app.get("/api/tareas/contador")
    def contador(request: Request):
        u = current_user(request)
        if not (es_admin(u) or "tareas" in app.state.modulos_de(u)):
            return {"n": 0}
        d = lista(request)
        return {"n": sum(1 for t in d["tareas"] if t["nuevo"] or (d["admin"] and t["estado"] == "abierta" and t["fecha"] and t["fecha"] <= d["hoy"]))}

    @app.post("/api/tareas")
    async def nueva(request: Request):
        u = puede(current_user(request))
        b = await request.json()
        texto = (b.get("texto") or "").strip()
        if not texto:
            raise HTTPException(400, "Escribe qué necesitas")
        tipo = b.get("tipo") if b.get("tipo") in TIPOS else "tarea"
        fecha = (b.get("fecha") or "")[:10] or None
        ahora = time.time()
        with lock, con() as c:
            cur = c.execute("INSERT INTO tareas (creada, autor, tipo, texto, fecha, cambio, visto_autor, quien) VALUES (?,?,?,?,?,?,?,?)",
                            (ahora, u, tipo, texto[:4000], fecha, ahora, ahora, u))
            tid = cur.lastrowid
        if not es_admin(u):
            aviso(f"{TIPOS[tipo]} de {nombre_usuario(u).capitalize()}" + (f" · para el {fecha[8:10]}/{fecha[5:7]}" if fecha else "")
                  + f"\n\n{texto[:1500]}\n\nContéstala en el panel → Tareas")
        return {"ok": True, "id": tid}

    @app.post("/api/tareas/{tid}/responder")
    async def responder(tid: int, request: Request):
        """{texto, cerrar}: añade el mensaje; con cerrar=true (o cerrar sin texto) la deja acabada. Si escribe quien la pidió, se reabre."""
        u = puede(current_user(request))
        b = await request.json()
        texto = (b.get("texto") or "").strip()
        ahora = time.time()
        with lock, con() as c:
            r = c.execute("SELECT * FROM tareas WHERE id=?", (tid,)).fetchone()
            if not r or (not es_admin(u) and r["autor"] != u):
                raise HTTPException(404, "Esa tarea no existe")
            t = fila(r)
            if texto:
                t["msgs"].append({"de": u, "texto": texto[:4000], "t": ahora})
            estado, hecha = t["estado"], t["hecha"]
            if b.get("cerrar"):
                estado, hecha = "hecha", ahora
            elif b.get("reabrir") or (texto and not es_admin(u)):
                estado, hecha = "abierta", None
            if not texto and estado == t["estado"]:
                raise HTTPException(400, "Escribe la respuesta")
            campo = "visto_juan" if es_admin(u) else "visto_autor"
            c.execute(f"UPDATE tareas SET msgs=?, estado=?, hecha=?, cambio=?, {campo}=?, quien=? WHERE id=?",
                      (json.dumps(t["msgs"], ensure_ascii=False), estado, hecha, ahora, ahora, u, tid))
        if not es_admin(u) and texto:
            aviso(f"💬 {nombre_usuario(u).capitalize()} sobre «{t['texto'][:60]}»:\n\n{texto[:1500]}")
        return {"ok": True, "estado": estado}

    @app.post("/api/tareas/visto")
    async def visto(request: Request):
        u = puede(current_user(request))
        campo = "visto_juan" if es_admin(u) else "visto_autor"
        with lock, con() as c:
            c.execute(f"UPDATE tareas SET {campo}=?" + ("" if es_admin(u) else " WHERE autor=?"), (time.time(),) + (() if es_admin(u) else (u,)))
        return {"ok": True}

    def para_resumen():
        """Líneas para el resumen de las 8:15 de Juan."""
        hoy = dt.date.today()
        man = (hoy + dt.timedelta(days=1)).isoformat()
        with con() as c:
            rs = [fila(r) for r in c.execute("SELECT * FROM tareas WHERE estado='abierta' ORDER BY COALESCE(fecha,'9999'), id")]
        if not rs:
            return []
        out = [f"\n📝 Tareas de contabilidad abiertas: {len(rs)}"]
        for t in rs[:12]:
            f = t["fecha"] or ""
            marca = " ⚠️ VENCIDA" if f and f < hoy.isoformat() else " · HOY" if f == hoy.isoformat() else " · mañana" if f == man else (f" · {f[8:10]}/{f[5:7]}" if f else "")
            out.append(f"    – {TIPOS.get(t['tipo'], '')[:2]} {t['texto'][:70]}{marca}")
        return out

    app.state.tareas_resumen = para_resumen
