"""Control de envíos DHL: lo que cobran las tiendas (TPV) frente a lo que factura Folder Papelerías y la comisión que devuelve.

Folder factura los envíos de un mes en la factura del mes siguiente (≈ día 15) y la comisión unos 3 meses después,
así que todo se casa por el MES DEL SERVICIO que pone la línea («ENVIOS REALIZADOS POR DHL EN NOVIEMBRE 2026»,
«COMISIONES … EN EL MES DE SEPTIEMBRE 2026»), no por la fecha de la factura.
Las facturas nuevas de Folder que entran por correo se leen solas (solo sus líneas de DHL); las antiguas se cargaron una vez.
"""
import base64
import json
import os
import re
import sqlite3
import threading
import time

import httpx
from fastapi import HTTPException, Request

PRODUCTOS_DHL = [150945, 150946]          # ENVIOS DHL MES SIN IVA / CON IVA (servicio)
TODAS = [1, 2, 4, 5]
MESES = ["ENERO", "FEBRERO", "MARZO", "ABRIL", "MAYO", "JUNIO", "JULIO", "AGOSTO", "SEPTIEMBRE", "OCTUBRE", "NOVIEMBRE", "DICIEMBRE"]


def setup(app, *, odoo, data_dir, current_user, es_admin):
    lock = threading.Lock()
    dbf = os.path.join(str(data_dir), "dhl.db")

    def con():
        c = sqlite3.connect(dbf, timeout=15)
        c.row_factory = sqlite3.Row
        c.execute("""CREATE TABLE IF NOT EXISTS lineas (clave TEXT PRIMARY KEY, factura TEXT, fecha_factura TEXT, cliente TEXT,
                     albaran TEXT, concepto TEXT, iva INTEGER, mes TEXT, punto TEXT, importe REAL, origen TEXT, cuando REAL)""")
        c.execute("CREATE TABLE IF NOT EXISTS leidas (factura TEXT PRIMARY KEY, cuando REAL, n INTEGER, nota TEXT)")
        return c

    def admin(request):
        u = current_user(request)
        if not es_admin(u):
            raise HTTPException(403, "Solo administración")
        return u

    def guardar(lineas, origen):
        n = 0
        with lock, con() as c:
            for x in lineas:
                if x.get("concepto") not in ("envio", "comision") or not re.match(r"^\d{4}-\d\d$", x.get("mes") or ""):
                    continue
                imp = round(float(x.get("importe") or 0), 2)
                if x["concepto"] == "comision":
                    imp = -abs(imp)
                clave = "|".join(str(v) for v in (x.get("albaran") or x.get("factura"), x["concepto"], x.get("iva"), x["mes"], (x.get("punto") or "").upper(), imp))
                c.execute("INSERT OR REPLACE INTO lineas VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                          (clave, x.get("factura") or "", x.get("fecha_factura") or "", x.get("cliente") or "", x.get("albaran") or "",
                           x["concepto"], int(x.get("iva") or 0), x["mes"], (x.get("punto") or "").strip(), imp, origen, time.time()))
                n += 1
            for f in {x.get("factura") for x in lineas if x.get("factura")}:
                c.execute("INSERT OR REPLACE INTO leidas VALUES (?,?,?,?)", (f, time.time(), sum(1 for x in lineas if x.get("factura") == f), origen))
        return n

    @app.post("/api/dhl/importar")
    async def importar(request: Request):
        admin(request)
        b = await request.json()
        return {"ok": True, "guardadas": guardar(b.get("lineas") or [], b.get("origen") or "importado"),
                "leidas": b.get("leidas") or []}

    @app.post("/api/dhl/leidas")
    async def marcar_leidas(request: Request):
        """Facturas de Folder revisadas que no traen DHL (para saber que no falta nada)."""
        admin(request)
        b = await request.json()
        with lock, con() as c:
            for f in b.get("facturas") or []:
                c.execute("INSERT OR IGNORE INTO leidas VALUES (?,?,0,?)", (f, time.time(), "sin DHL"))
        return {"ok": True}

    # ---------- lo cobrado en las tiendas ----------
    cache = {"t": 0, "d": None}

    def cobrado():
        if cache["d"] is not None and time.time() - cache["t"] < 600:
            return cache["d"]
        L = odoo.search_read("pos.order.line", [("product_id", "in", PRODUCTOS_DHL), ("order_id.state", "in", ["paid", "done", "invoiced"])],
                             ["order_id", "price_subtotal", "qty"], company_ids=TODAS)
        ords = {}
        ids = list({l["order_id"][0] for l in L})
        for i in range(0, len(ids), 500):
            for o in odoo.search_read("pos.order", [("id", "in", ids[i:i + 500])], ["config_id", "date_order"], company_ids=TODAS):
                ords[o["id"]] = o
        res = {}
        for l in L:
            o = ords.get(l["order_id"][0])
            if not o:
                continue
            mes = (o["date_order"] or "")[:7]
            sitio = (o["config_id"] or [0, "?"])[1]
            r = res.setdefault(mes, {"total": 0.0, "n": 0, "sitios": {}})
            r["total"] += l["price_subtotal"]
            r["n"] += 1
            r["sitios"][sitio] = r["sitios"].get(sitio, 0) + l["price_subtotal"]
        # facturas de venta con DHL que no vienen de un ticket (las de TPV ya están contadas arriba)
        for l in odoo.search_read("account.move.line", [("product_id", "in", PRODUCTOS_DHL), ("parent_state", "=", "posted"),
                                                        ("move_id.move_type", "in", ["out_invoice", "out_refund"]), ("move_id.pos_order_ids", "=", False)],
                                  ["date", "price_subtotal", "move_id"], company_ids=TODAS):
            if re.search(r"Tienda|Almac", (l["move_id"] or [0, ""])[1]):
                continue
            mes = (l["date"] or "")[:7]
            r = res.setdefault(mes, {"total": 0.0, "n": 0, "sitios": {}})
            r["total"] += l["price_subtotal"]
            r["n"] += 1
            r["sitios"]["Facturas"] = r["sitios"].get("Facturas", 0) + l["price_subtotal"]
        cache.update(t=time.time(), d=res)
        return res

    @app.get("/api/dhl/resumen")
    def resumen(request: Request, anio: str = ""):
        admin(request)
        anio = anio or time.strftime("%Y")
        try:
            cob = cobrado()
        except Exception as e:
            raise HTTPException(502, f"No he podido leer las ventas de Odoo: {str(e)[:150]}")
        with con() as c:
            lin = [dict(r) for r in c.execute("SELECT * FROM lineas ORDER BY mes, factura")]
            leidas = [dict(r) for r in c.execute("SELECT * FROM leidas ORDER BY factura")]
        hoy = time.strftime("%Y-%m")
        meses = sorted({m for m in list(cob) + [x["mes"] for x in lin] if m.startswith(anio)} |
                       {f"{anio}-{i:02d}" for i in range(1, 13) if f"{anio}-{i:02d}" <= hoy})
        filas = []
        for m in meses:
            env = [x for x in lin if x["mes"] == m and x["concepto"] == "envio"]
            com = [x for x in lin if x["mes"] == m and x["concepto"] == "comision"]
            cb = cob.get(m, {"total": 0, "n": 0, "sitios": {}})
            e, k = round(sum(x["importe"] for x in env), 2), round(sum(x["importe"] for x in com), 2)
            puntos = {}
            for x in env + com:
                p = puntos.setdefault(x["punto"] or "(sin punto)", {"envio": 0.0, "comision": 0.0})
                p[x["concepto"]] += x["importe"]
            # Folder factura los envíos el mes siguiente y la comisión ~3 meses después: se avisa solo cuando ya debería estar
            y, mm = int(m[:4]), int(m[5:])
            def mas(n):
                t = y * 12 + mm - 1 + n
                return f"{t // 12}-{t % 12 + 1:02d}"
            filas.append({"mes": m, "cobrado": round(cb["total"], 2), "tickets": cb["n"], "sitios": {k2: round(v, 2) for k2, v in cb["sitios"].items()},
                          "envios": e, "comision": k, "beneficio": round(cb["total"] - e - k, 2) if env else None,
                          "facturas": sorted({x["factura"] for x in env + com}),
                          "puntos": {k2: {kk: round(vv, 2) for kk, vv in v.items()} for k2, v in puntos.items()},
                          "falta_envios": not env and cb["total"] > 0 and mas(1) < hoy,
                          "falta_comision": not com and bool(env) and mas(3) < hoy,
                          "pendiente_envios": not env and mas(1) >= hoy})
        return {"anio": anio, "filas": filas, "leidas": leidas, "lineas": [x for x in lin if x["mes"].startswith(anio)]}

    # ---------- lectura automática de las facturas nuevas de Folder ----------
    def clave_claude():
        cf = os.path.join(str(data_dir), "claude_clave.txt")
        k = re.findall(r"sk-ant-[A-Za-z0-9_\-]+", open(cf, errors="ignore").read()) if os.path.exists(cf) else []
        return k[0] if k else ""

    def leer_dhl(nombre, datos):
        num = re.search(r"([ACPZ])\s*-\s*(\d{6})", nombre or "")
        fac = f"{num.group(1)}-{num.group(2)}" if num else (nombre or "")
        with con() as c:
            if c.execute("SELECT 1 FROM leidas WHERE factura=?", (fac,)).fetchone():
                return
        k = clave_claude()
        if not k:
            return
        pide = ("Es una factura de Folder Papelerías a un franquiciado. Busca SOLO las líneas de envíos DHL (códigos FDHLC/IVA, FDHLS/IVA, "
                "«ENVIOS REALIZADOS POR DHL EN <MES> <AÑO>») y de comisiones de DHL (código FCOMISIONES, «COMISIONES DE LOS ENVIOS REALIZADOS POR DHL "
                "EXPRESS EN EL MES DE <MES> <AÑO>»). Devuelve SOLO un JSON: {\"factura\": \"A-059403\", \"fecha_factura\": \"DD/MM/AAAA\", \"cliente\": \"\", "
                "\"lineas\": [{\"albaran\": \"A - 698956\", \"concepto\": \"envio|comision\", \"iva\": 21, \"mes\": \"AAAA-MM\", \"punto\": \"\", \"importe\": 0}]}. "
                "\"mes\" es el mes DEL SERVICIO que dice la descripción, no la fecha de la factura. \"punto\" es la tienda que indica (la línea FVARIOS que va "
                "justo antes del envío, p. ej. «CASTELLON 2» o «F.CATOLICO»; en las comisiones la línea que va justo debajo). \"importe\" sin IVA, las comisiones "
                "en negativo. Si no hay ninguna línea de DHL, \"lineas\": []. No inventes nada.")
        try:
            r = httpx.post(os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com") + "/v1/messages", timeout=300, headers={
                "x-api-key": k, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                json={"model": os.environ.get("PANEL_MODEL", "claude-sonnet-5-5"), "max_tokens": 4000, "messages": [{"role": "user", "content": [
                    {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": base64.b64encode(datos).decode()}},
                    {"type": "text", "text": pide}]}]})
            txt = "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text")
            m = re.search(r"\{[\s\S]*\}", txt)
            d = json.loads(m.group(0)) if m else None
        except Exception as e:
            print("[dhl] no se pudo leer", nombre, e, flush=True)
            return
        if not d:
            return
        L = d.get("lineas") or []
        for x in L:
            x.setdefault("factura", d.get("factura") or fac)
            x.setdefault("fecha_factura", d.get("fecha_factura") or "")
            x.setdefault("cliente", d.get("cliente") or "")
        if L:
            guardar(L, "correo")
        else:
            with lock, con() as c:
                c.execute("INSERT OR REPLACE INTO leidas VALUES (?,?,0,?)", (d.get("factura") or fac, time.time(), "correo: sin DHL"))

    # se engancha a la entrada de documentos de Compras: solo facturas de Folder Papelerías («FACTURAS DE VENTA X - 0NNNNN.PDF»)
    orig = getattr(app.state, "compras_alta", None)
    if orig:
        def alta_con_dhl(nombre, datos, tipo, *a, **kw):
            r = orig(nombre, datos, tipo, *a, **kw)
            try:
                if tipo == "factura" and re.search(r"FACTURAS?\s+DE\s+VENTA\s+[AC]\s*-\s*\d{6}", nombre or "", re.I):
                    threading.Thread(target=leer_dhl, args=(nombre, datos), daemon=True).start()
            except Exception:
                pass
            return r
        app.state.compras_alta = alta_con_dhl
