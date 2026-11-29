"""Contador del consumo de la API de Claude por apartado del panel y por día.

Engancha httpx.Client.send: cada respuesta de /v1/messages apunta sus tokens (entrada, salida, caché) en una
base SQLite, con el módulo del panel que hizo la llamada (asistente, correo, seguimiento, whatsapp…).
GET /api/admin/uso_ia?dias=14 (solo administrador) devuelve el resumen con un coste aproximado.
"""
import os
import sqlite3
import sys
import threading
import time

import httpx
from fastapi import HTTPException, Request

# precios aproximados en $ por millón de tokens (entrada, salida); orientativos
PRECIOS = {"haiku": (1.0, 5.0), "sonnet": (3.0, 15.0), "opus": (5.0, 25.0)}
_lock = threading.Lock()
_db = os.path.join(os.environ.get("PANEL_DATA", "/data"), "uso_ia.db")


def _con():
    c = sqlite3.connect(_db, timeout=20)
    c.execute("""CREATE TABLE IF NOT EXISTS uso (dia TEXT, modulo TEXT, modelo TEXT, llamadas INTEGER, ent INTEGER, sal INTEGER,
                 cache_l INTEGER, cache_e INTEGER, PRIMARY KEY (dia, modulo, modelo))""")
    return c


def _modulo():
    f = sys._getframe(2)
    while f:
        n = os.path.basename(f.f_code.co_filename)
        if n.endswith(".py") and "/app/" in f.f_code.co_filename.replace("\\", "/") and n not in ("uso_ia.py",):
            return n[:-3]
        f = f.f_back
    return "otro"


def _apunta(modulo, modelo, u):
    dia = time.strftime("%Y-%m-%d")
    with _lock, _con() as c:
        c.execute("""INSERT INTO uso VALUES (?,?,?,1,?,?,?,?) ON CONFLICT(dia, modulo, modelo) DO UPDATE SET llamadas=llamadas+1,
                     ent=ent+excluded.ent, sal=sal+excluded.sal, cache_l=cache_l+excluded.cache_l, cache_e=cache_e+excluded.cache_e""",
                  (dia, modulo, modelo, u.get("input_tokens") or 0, u.get("output_tokens") or 0,
                   u.get("cache_read_input_tokens") or 0, u.get("cache_creation_input_tokens") or 0))


_orig = httpx.Client.send


def _send(self, request, *a, **k):
    r = _orig(self, request, *a, **k)
    try:
        if request.url.path.endswith("/v1/messages") and r.status_code == 200:
            j = r.json()
            _apunta(_modulo(), j.get("model") or "", j.get("usage") or {})
    except Exception:
        pass
    return r


def instalar():
    if getattr(httpx.Client.send, "_uso_ia", False):
        return
    _send._uso_ia = True
    httpx.Client.send = _send


def setup(app, current_user, es_admin):
    instalar()

    @app.get("/api/admin/uso_ia")
    def api_uso(request: Request, dias: int = 14):
        u = current_user(request)
        if not es_admin(u):
            raise HTTPException(403, "Solo administrador")
        desde = time.strftime("%Y-%m-%d", time.localtime(time.time() - dias * 86400))
        with _lock, _con() as c:
            filas = c.execute("SELECT dia, modulo, modelo, llamadas, ent, sal, cache_l, cache_e FROM uso WHERE dia >= ? ORDER BY dia, modulo", (desde,)).fetchall()

        def coste(modelo, ent, sal, cl, ce):
            pe, ps = next((v for k, v in PRECIOS.items() if k in (modelo or "")), PRECIOS["sonnet"])
            return (ent * pe + sal * ps + cl * pe * 0.1 + ce * pe * 1.25) / 1e6
        por_mod, por_dia, total = {}, {}, 0.0
        for dia, mod, modelo, n, ent, sal, cl, ce in filas:
            x = coste(modelo, ent, sal, cl, ce)
            total += x
            m = por_mod.setdefault(mod, {"llamadas": 0, "tokens_entrada": 0, "tokens_salida": 0, "coste_usd": 0.0, "modelos": set()})
            m["llamadas"] += n; m["tokens_entrada"] += ent + cl + ce; m["tokens_salida"] += sal; m["coste_usd"] += x; m["modelos"].add(modelo)
            por_dia[dia] = por_dia.get(dia, 0.0) + x
        for m in por_mod.values():
            m["coste_usd"] = round(m["coste_usd"], 2); m["modelos"] = sorted(m["modelos"])
        return {"desde": desde, "total_usd_aprox": round(total, 2), "por_apartado": dict(sorted(por_mod.items(), key=lambda kv: -kv[1]["coste_usd"])),
                "por_dia": {k: round(v, 2) for k, v in sorted(por_dia.items())}, "nota": "coste aproximado con precios orientativos"}
