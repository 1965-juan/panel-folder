"""Tareas de contabilidad para Juan: Mayte deja tareas, consultas y recordatorios (con fecha si hace falta)
y Juan las contesta desde el panel. Contestar puede dejarla acabada; si Mayte vuelve a escribir, se reabre.
A Juan le llega aviso por Telegram de cada tarea nueva y de cada mensaje de Mayte; en el resumen de las 8:15
salen las tareas abiertas y los recordatorios que vencen hoy o mañana."""
import base64
import json
import re
import secrets
import sqlite3
import threading
import time
import datetime as dt

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse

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
        for col in ("adj TEXT DEFAULT '[]'", "para TEXT", "ref TEXT"):
            try:
                c.execute(f"ALTER TABLE tareas ADD COLUMN {col}")
            except sqlite3.OperationalError:
                pass
        return c

    carpeta = data_dir / "tareas_adjuntos"
    carpeta.mkdir(exist_ok=True)

    def guardar_adjuntos(archivos):
        """[{nombre, datos(base64)}] → [{id, nombre, tam}] (máx. 25 MB en total)."""
        out, total = [], 0
        for a in (archivos or [])[:10]:
            try:
                datos = base64.b64decode((a.get("datos") or "").split(",")[-1])
            except Exception:
                raise HTTPException(400, "Un adjunto no se ha podido leer")
            total += len(datos)
            if total > 25 * 1024 * 1024:
                raise HTTPException(400, "Los adjuntos pasan de 25 MB")
            nom = re.sub(r"[^\w.\- ()áéíóúñÁÉÍÓÚÑ]", "_", (a.get("nombre") or "adjunto"))[-120:] or "adjunto"
            fid = secrets.token_hex(8)
            (carpeta / f"{fid}__{nom}").write_bytes(datos)
            out.append({"id": fid, "nombre": nom, "tam": len(datos)})
        return out

    def puede(u):
        if not (es_admin(u) or "tareas" in app.state.modulos_de(u)):
            raise HTTPException(403, "No tienes permiso para esto")
        return u

    def fila(r):
        d = dict(r)
        d["msgs"] = json.loads(d["msgs"] or "[]")
        d["adj"] = json.loads(d.get("adj") or "[]")
        return d

    DESTINOS = (("tienda1", "Tienda 1"), ("tienda2", "Tienda 2"), ("tiendalogipaper", "Tienda 3 (Logipaper)"), ("almacen", "Almacén"),
                ("comercial", "Marta (comercial)"), ("contabilidad", "Mayte"))
    TG_TIENDA = {"tienda1": "T1", "tienda2": "T2", "tiendalogipaper": "T3", "almacen": "AC"}

    def aviso_destino(para, texto):
        """Las tareas que manda Juan a una tienda o al almacén les llegan también por Telegram (su grupo de avisos)."""
        f = getattr(app.state, "tr_avisar", None)
        if f and para in TG_TIENDA:
            try:
                f(TG_TIENDA[para], texto)
            except Exception:
                pass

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
            q = "SELECT * FROM tareas WHERE (estado='abierta' OR hecha > ?)" + ("" if adm else " AND (autor=? OR para=?)")
            args = (time.time() - 45 * 86400,) + (() if adm else (u, u))
            rs = [fila(r) for r in c.execute(q + " ORDER BY id DESC", args)]
        for t in rs:
            t["nuevo"] = (t["cambio"] or 0) > (t["visto_juan"] if adm else t["visto_autor"]) and (t["quien"] or t["autor"]) != u
        return {"tareas": rs, "hoy": dt.date.today().isoformat(), "admin": adm, "tipos": TIPOS, "yo": u,
                "destinos": [{"u": x, "nombre": n} for x, n in DESTINOS] if adm else []}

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
        adj = guardar_adjuntos(b.get("adjuntos"))
        if not texto and adj:
            texto = "(ver adjunto)"
        if not texto:
            raise HTTPException(400, "Escribe qué necesitas")
        tipo = b.get("tipo") if b.get("tipo") in TIPOS else "tarea"
        fecha = (b.get("fecha") or "")[:10] or None
        para = (b.get("para") or "").strip() if es_admin(u) else None   # Juan manda tareas a almacén, comercial o contabilidad
        ahora = time.time()
        with lock, con() as c:
            cur = c.execute("INSERT INTO tareas (creada, autor, tipo, texto, fecha, cambio, visto_autor, quien, adj, para, visto_juan, ref) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                            (ahora, u, tipo, texto[:4000], fecha, ahora, 0 if para else ahora, u, json.dumps(adj, ensure_ascii=False), para or None, ahora,
                             (b.get("ref") or "")[:80] or None))
            tid = cur.lastrowid
        if para:
            aviso_destino(para, f"📝 Tarea de Juan:\n\n{texto[:1500]}\n\nContéstala en el panel (arriba, en «Tareas de Juan»).")
        if not es_admin(u):
            aviso(f"{TIPOS[tipo]} de {nombre_usuario(u).capitalize()}" + (f" · para el {fecha[8:10]}/{fecha[5:7]}" if fecha else "")
                  + f"\n\n{texto[:1500]}" + (f"\n\n📎 {len(adj)} adjunto(s): " + ", ".join(a["nombre"] for a in adj) if adj else "")
                  + "\n\nContéstala en el panel → Tareas")
        return {"ok": True, "id": tid}

    @app.get("/api/tareas/refs")
    def por_refs(request: Request, refs: str):
        """Tareas ya pedidas sobre algo (p. ej. cli:123 = un cliente en Facturar albaranes), para marcarlo y no volver a pedirlo."""
        u = puede(current_user(request))
        rs_ = [x for x in (refs or "").split(",") if x][:500]
        if not rs_:
            return {}
        nombres = dict(DESTINOS)
        with con() as c:
            q = f"SELECT * FROM tareas WHERE ref IN ({','.join('?' * len(rs_))}) AND (estado='abierta' OR hecha > ?)" + ("" if es_admin(u) else " AND (autor=? OR para=?)")
            filas = [fila(r) for r in c.execute(q + " ORDER BY id DESC", rs_ + [time.time() - 30 * 86400] + ([] if es_admin(u) else [u, u]))]
        out = {}
        for t in filas:
            out.setdefault(t["ref"], []).append({"id": t["id"], "para": nombres.get(t["para"], t["para"] or ""), "texto": t["texto"], "estado": t["estado"],
                                                 "creada": t["creada"], "msgs": [{"de": nombres.get(m["de"], "Juan" if m["de"] == "administrador" else m["de"]), "texto": m["texto"]} for m in t["msgs"]]})
        return out

    @app.post("/api/tareas/{tid}/responder")
    async def responder(tid: int, request: Request):
        """{texto, cerrar}: añade el mensaje; con cerrar=true (o cerrar sin texto) la deja acabada. Si escribe quien la pidió, se reabre."""
        u = puede(current_user(request))
        b = await request.json()
        texto = (b.get("texto") or "").strip()
        adj = guardar_adjuntos(b.get("adjuntos"))
        if adj and not texto:
            texto = "📎"
        ahora = time.time()
        with lock, con() as c:
            r = c.execute("SELECT * FROM tareas WHERE id=?", (tid,)).fetchone()
            if not r or (not es_admin(u) and r["autor"] != u and r["para"] != u):
                raise HTTPException(404, "Esa tarea no existe")
            t = fila(r)
            if texto:
                t["msgs"].append({"de": u, "texto": texto[:4000], "t": ahora, **({"adj": adj} if adj else {})})
            estado, hecha = t["estado"], t["hecha"]
            if b.get("cerrar"):
                estado, hecha = "hecha", ahora
            elif b.get("reabrir") or (texto and not es_admin(u) and r["para"] != u):
                estado, hecha = "abierta", None
            if not texto and estado == t["estado"]:
                raise HTTPException(400, "Escribe la respuesta")
            campo = "visto_juan" if es_admin(u) else "visto_autor"
            c.execute(f"UPDATE tareas SET msgs=?, estado=?, hecha=?, cambio=?, {campo}=?, quien=? WHERE id=?",
                      (json.dumps(t["msgs"], ensure_ascii=False), estado, hecha, ahora, ahora, u, tid))
        if not es_admin(u) and texto:
            aviso(f"💬 {nombre_usuario(u).capitalize()} sobre «{t['texto'][:60]}»:\n\n{texto[:1500]}"
                  + (f"\n\n📎 {len(adj)} adjunto(s): " + ", ".join(a["nombre"] for a in adj) if adj else ""))
        return {"ok": True, "estado": estado}

    @app.get("/api/tareas/adjunto/{fid}")
    def adjunto(fid: str, request: Request):
        u = puede(current_user(request))
        if not re.fullmatch(r"[0-9a-f]{16}", fid):
            raise HTTPException(404, "No existe")
        with con() as c:
            rs = [fila(r) for r in c.execute("SELECT * FROM tareas WHERE adj LIKE ? OR msgs LIKE ?", (f"%{fid}%", f"%{fid}%"))]
        if not rs or (not es_admin(u) and rs[0]["autor"] != u and rs[0].get("para") != u):
            raise HTTPException(404, "No existe")
        f = next(carpeta.glob(f"{fid}__*"), None)
        if not f:
            raise HTTPException(404, "El archivo ya no está")
        return FileResponse(f, filename=f.name.split("__", 1)[1], content_disposition_type="inline")

    @app.post("/api/tareas/visto")
    async def visto(request: Request):
        u = puede(current_user(request))
        campo = "visto_juan" if es_admin(u) else "visto_autor"
        with lock, con() as c:
            c.execute(f"UPDATE tareas SET {campo}=?" + ("" if es_admin(u) else " WHERE autor=? OR para=?"), (time.time(),) + (() if es_admin(u) else (u, u)))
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
