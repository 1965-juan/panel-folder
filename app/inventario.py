"""Inventarios: recuentos con la PDA (lector en modo teclado + Enter) o con el ordenador, en almacén y tiendas.
El recuento se guarda en el panel; el administrador ve las diferencias con Odoo y lo aplica (ajuste de inventario en Odoo).
Recuentos parciales: solo se ajustan los artículos contados; lo no contado se queda como está.
"""
import csv
import re
import datetime as dt
import io
import json
import sqlite3
import threading
import time

from fastapi import Request, HTTPException
from fastapi.responses import Response

TODAS = [1, 2, 3, 4, 5]
# código -> ubicación de stock en Odoo
UBIC = {
    "AC": {"nombre": "Almacén", "empresa": 1, "loc": 8},
    "T1": {"nombre": "Tienda 1", "empresa": 1, "loc": 34},
    "T2": {"nombre": "Tienda 2", "empresa": 1, "loc": 40},
    "VP": {"nombre": "Logipaper (Tienda Logipaper / VP)", "empresa": 4, "loc": 46},
    # almacén provisional (Distriplus) para material que entra sin saber aún a qué tienda va: no es de ninguna tienda ni del almacén central
    "LOTE": {"nombre": "Lote provisional (sin repartir)", "empresa": 4, "loc": None},   # lo pagó Logipaper: VP/Lote provisional
}
# usuario del panel -> ubicaciones que puede contar (el resto de usuarios con el módulo: todas)
POR_USUARIO = {"almacen": ["AC", "LOTE"], "tienda1": ["T1"], "tienda2": ["T2"], "tiendalogipaper": ["VP", "LOTE"]}
LOTE_BARCODE = "LOTE-PROVISIONAL-LOGI"


def setup(app, *, odoo, current_user, guard, es_admin, data_dir, nombre_usuario):
    lock = threading.Lock()
    db = data_dir / "inventario.db"

    def con():
        c = sqlite3.connect(db, timeout=20)
        c.row_factory = sqlite3.Row
        c.executescript("""
        CREATE TABLE IF NOT EXISTS recuentos (id INTEGER PRIMARY KEY AUTOINCREMENT, ubic TEXT, nombre TEXT, estado TEXT, usuario TEXT, cuando REAL,
            cerrado_por TEXT, cerrado REAL, aplicado_por TEXT, aplicado REAL, resultado TEXT);
        CREATE TABLE IF NOT EXISTS lineas (id INTEGER PRIMARY KEY AUTOINCREMENT, rid INTEGER, product_id INTEGER, codigo TEXT, nombre TEXT, ref TEXT,
            cant REAL, usuario TEXT, cuando REAL);
        CREATE INDEX IF NOT EXISTS ix_lin ON lineas (rid, product_id);
        CREATE TABLE IF NOT EXISTS inventarios (id INTEGER PRIMARY KEY AUTOINCREMENT, ubic TEXT, nombre TEXT, estado TEXT, usuario TEXT, cuando REAL,
            aplicado_por TEXT, aplicado REAL, resultado TEXT);
        """)
        try:
            c.execute("ALTER TABLE recuentos ADD COLUMN inv_id INTEGER")
        except sqlite3.OperationalError:
            pass
        return c

    # ---------- caché de códigos de barras (para que cada lectura sea instantánea) ----------
    cache = {"t": 0, "cod": {}, "ref": {}, "cargando": False}

    clock = threading.Lock()   # solo para la carga de la caché (no bloquea las lecturas ni la base de datos)

    def _cargar():
        cod, ref, por_id = {}, {}, {}
        ps = odoo.search_read("product.product", [("active", "=", True), "|", ("barcode", "!=", False), ("default_code", "!=", False)],
                              ["barcode", "default_code", "display_name"], TODAS, limit=200000)
        for p in ps:
            d = {"id": p["id"], "nombre": p["display_name"], "ref": p.get("default_code") or "", "ud": 1}
            por_id[p["id"]] = d
            if p.get("barcode"):
                cod[p["barcode"].strip()] = d
            if p.get("default_code"):
                ref[p["default_code"].strip().upper()] = d
        try:   # cajas / paquetes con su propio código (suman las unidades de la caja)
            for k in odoo.search_read("product.packaging", [("barcode", "!=", False)], ["barcode", "product_id", "qty"], TODAS, limit=50000):
                if k.get("product_id") and k["barcode"].strip() not in cod:
                    base = por_id.get(k["product_id"][0]) or {"id": k["product_id"][0], "nombre": k["product_id"][1], "ref": ""}
                    cod[k["barcode"].strip()] = {**base, "ud": k.get("qty") or 1, "caja": True}
        except Exception:
            pass
        cache.update(t=time.time(), cod=cod, ref=ref)

    def _en_fondo():
        if not clock.acquire(blocking=False):
            return
        try:
            _cargar()
        except Exception:
            pass
        finally:
            clock.release()

    def cargar_cache(forzar=False):
        """La lista de códigos se carga UNA vez de Odoo y se refresca cada hora por detrás; cada lectura de la pistola se busca aquí, sin preguntar a Odoo."""
        if cache["cod"] and not forzar:
            if time.time() - cache["t"] > 3600:
                threading.Thread(target=_en_fondo, daemon=True).start()
            return
        with clock:
            if cache["cod"] and not forzar:
                return
            _cargar()

    def cache_poner(pid, codigo=None):
        """Tras dar de alta o poner un código: se añade ese artículo a la caché sin recargar todo."""
        try:
            p = odoo.search_read("product.product", [("id", "=", pid)], ["barcode", "default_code", "display_name"], TODAS, limit=1)[0]
            d = {"id": p["id"], "nombre": p["display_name"], "ref": p.get("default_code") or "", "ud": 1}
            for c_ in {(p.get("barcode") or "").strip(), (codigo or "").strip()} - {""}:
                cache["cod"][c_] = d
            if p.get("default_code"):
                cache["ref"][p["default_code"].strip().upper()] = d
        except Exception:
            pass

    def lote_loc():
        """La ubicación del lote provisional en Odoo: VP/Lote provisional (Logipaper, al lado de VP/Stock, fuera de él). Se crea la primera vez."""
        if UBIC["LOTE"]["loc"]:
            return UBIC["LOTE"]["loc"]
        x = odoo.search_read("stock.location", [("barcode", "=", LOTE_BARCODE)], ["id"], [4], limit=1)
        if not x:
            padre = odoo.search_read("stock.location", [("id", "=", UBIC["VP"]["loc"])], ["location_id"], [4], limit=1)[0]["location_id"][0]
            nid = odoo.call("stock.location", "create", [4], vals_list=[{"name": "Lote provisional", "location_id": padre, "usage": "internal",
                                                                          "company_id": 4, "barcode": LOTE_BARCODE}])
            x = [{"id": nid[0] if isinstance(nid, list) else nid}]
        UBIC["LOTE"]["loc"] = x[0]["id"]
        return UBIC["LOTE"]["loc"]

    def U_(k):
        if k == "LOTE":
            lote_loc()
        return UBIC[k]

    etq = {"t": 0, "m": {}}

    def etiquetas(k):
        """Códigos de barras de la etiqueta de cada ubicación (los de Odoo, aunque los renombréis: AC-STOCK, T1-STOCK…)."""
        if time.time() - etq["t"] > 900:
            try:
                ls = odoo.search_read("stock.location", [("id", "in", [v["loc"] for v in UBIC.values() if v["loc"]])], ["barcode"], TODAS)
                etq["m"] = {x["id"]: (x.get("barcode") or "").upper() for x in ls}
                etq["t"] = time.time()
            except Exception:
                pass
        base = {"AC": {"WHSTOCK", "AC-STOCK", "ACSTOCK"}, "T1": {"T1STOCK", "T1-STOCK"}, "T2": {"T2STOCK", "T2-STOCK"}, "VP": {"LOGIPSTOCK", "VP-STOCK", "VPSTOCK"},
                "LOTE": {LOTE_BARCODE, "LOTE-PROVISIONAL"}}[k]
        b = etq["m"].get(UBIC[k]["loc"])
        return base | ({b} if b else set())

    def buscar_codigo(c):
        c = (c or "").strip()
        cargar_cache()
        if c in cache["cod"]:
            return cache["cod"][c]
        if c.upper() in cache["ref"]:
            return cache["ref"][c.upper()]
        if c.isdigit() and len(c) in (12, 13):   # UPC-A leído como EAN-13 o al revés
            for v in (c.lstrip("0"), "0" + c):
                if v in cache["cod"]:
                    return cache["cod"][v]
        return None

    # ---------- permisos ----------
    def puede(u):
        if es_admin(u):
            return list(UBIC)
        return POR_USUARIO.get(u, list(UBIC))

    def recuento(rid, u):
        with con() as c:
            r = c.execute("SELECT * FROM recuentos WHERE id=?", (rid,)).fetchone()
        if not r or r["ubic"] not in puede(u):
            raise HTTPException(404, "No encuentro ese recuento")
        return dict(r)

    def abierto(r):
        if r["estado"] != "abierto":
            raise HTTPException(400, "Este recuento ya está cerrado")

    def lineas(rid):
        with con() as c:
            return [dict(x) for x in c.execute("SELECT * FROM lineas WHERE rid=? ORDER BY cuando DESC", (rid,)).fetchall()]

    # ---------- API ----------
    @app.get("/api/inv/inicio")
    def inicio(request: Request):
        u = current_user(request)
        us = puede(u)
        if not cache["cod"]:
            threading.Thread(target=_en_fondo, daemon=True).start()   # precarga para que la primera lectura vaya rápida
        with con() as c:
            rs = [dict(x) for x in c.execute(f"""SELECT r.*, COUNT(l.id) refs, COALESCE(SUM(l.cant),0) uds FROM recuentos r LEFT JOIN lineas l ON l.rid=r.id
                  WHERE r.ubic IN ({','.join('?' * len(us))}) AND (r.estado!='aplicado' OR r.aplicado > ?) GROUP BY r.id ORDER BY r.id DESC""",
                                              (*us, time.time() - 30 * 86400)).fetchall()]
            invs = [dict(x) for x in c.execute(f"""SELECT i.id, i.ubic, i.nombre, i.estado, i.usuario, i.cuando, i.aplicado,
                  (SELECT COUNT(*) FROM recuentos r WHERE r.inv_id=i.id) zonas,
                  (SELECT COUNT(*) FROM recuentos r WHERE r.inv_id=i.id AND r.estado='abierto') abiertas
                  FROM inventarios i WHERE i.ubic IN ({','.join('?' * len(us))}) AND (i.estado='abierto' OR i.aplicado > ?) ORDER BY i.id DESC""",
                                                (*us, time.time() - 30 * 86400)).fetchall()]
        for r in rs:
            r.pop("resultado", None)
            r["ubic_nombre"] = UBIC[r["ubic"]]["nombre"]
        for i in invs:
            i["ubic_nombre"] = UBIC[i["ubic"]]["nombre"]
        return {"ubicaciones": [{"codigo": k, "nombre": UBIC[k]["nombre"]} for k in us], "recuentos": rs, "inventarios": invs, "admin": es_admin(u),
                "usuario": nombre_usuario(u)}

    @app.get("/api/inv/coste_contado")
    def coste_contado(request: Request, ubic: str = "LOTE"):
        """Solo administrador: lo que se lleva contado en los recuentos de una ubicación (por defecto el lote provisional)
        valorado a coste y a PVP de Odoo, en total y por recuento. Solo lee el precio de los artículos contados."""
        u = current_user(request)
        if not es_admin(u):
            raise HTTPException(403, "Solo el administrador ve el coste")
        if ubic not in UBIC:
            raise HTTPException(400, "Ubicación desconocida")
        with con() as c:
            ls = [dict(x) for x in c.execute("""SELECT r.id rid, l.product_id, l.codigo, SUM(l.cant) cant FROM lineas l JOIN recuentos r ON r.id=l.rid
                  WHERE r.ubic=? AND (r.estado!='aplicado' OR r.aplicado > ?) GROUP BY r.id, COALESCE(l.product_id, 'c'||l.codigo)""",
                                             (ubic, time.time() - 30 * 86400)).fetchall()]

        def run():
            pids = list({l["product_id"] for l in ls if l["product_id"]})
            pr = {}
            for i in range(0, len(pids), 4000):
                for p in odoo.search_read("product.product", [("id", "in", pids[i:i + 4000]), ("active", "in", [True, False])],
                                          ["standard_price", "list_price"], [UBIC[ubic]["empresa"]], limit=4000):
                    pr[p["id"]] = p
            por, tot = {}, {"coste": 0.0, "pvp": 0.0, "uds": 0.0, "articulos": set(), "sin_identificar": set(), "sin_coste": set()}
            for l in ls:
                p = pr.get(l["product_id"]) or {}
                co, pv = (p.get("standard_price") or 0) * l["cant"], (p.get("list_price") or 0) * l["cant"]
                r = por.setdefault(l["rid"], {"coste": 0.0, "pvp": 0.0})
                r["coste"] += co
                r["pvp"] += pv
                tot["coste"] += co
                tot["pvp"] += pv
                tot["uds"] += l["cant"] or 0
                if l["product_id"]:
                    tot["articulos"].add(l["product_id"])
                    if not p.get("standard_price"):
                        tot["sin_coste"].add(l["product_id"])
                else:
                    tot["sin_identificar"].add(l["codigo"])
            return {"ubic_nombre": UBIC[ubic]["nombre"], "coste": round(tot["coste"], 2), "pvp": round(tot["pvp"], 2), "uds": round(tot["uds"], 2),
                    "articulos": len(tot["articulos"]), "sin_identificar": len(tot["sin_identificar"]), "sin_coste": len(tot["sin_coste"]),
                    "recuentos": {str(k): {"coste": round(v["coste"], 2), "pvp": round(v["pvp"], 2)} for k, v in por.items()}}
        return guard(run)

    def inv_abierto(ub):
        with con() as c:
            x = c.execute("SELECT * FROM inventarios WHERE ubic=? AND estado='abierto' ORDER BY id DESC LIMIT 1", (ub,)).fetchone()
        return dict(x) if x else None

    @app.post("/api/inv/nuevo")
    async def nuevo(request: Request):
        u = current_user(request)
        b = await request.json()
        ub = (b.get("ubic") or "").upper()
        if ub not in puede(u):
            raise HTTPException(400, "No puedes contar en esa ubicación")
        nom = (b.get("nombre") or "").strip()[:80] or f"Recuento {dt.date.today().strftime('%d/%m/%Y')}"
        inv = inv_abierto(ub)   # si hay un inventario general abierto en esa ubicación, la zona va dentro
        if not inv and not es_admin(u) and ub != "LOTE":   # las tiendas solo cuentan cuando el administrador abre el inventario (el lote, siempre)
            raise HTTPException(400, f"No hay ningún inventario abierto en {UBIC[ub]['nombre']}. Lo abre el administrador los días de recuento.")
        with lock, con() as c:
            rid = c.execute("INSERT INTO recuentos (ubic, nombre, estado, usuario, cuando, inv_id) VALUES (?,?,?,?,?,?)",
                            (ub, nom, "abierto", u, time.time(), inv["id"] if inv else None)).lastrowid
        return {"id": rid, "inv_id": inv["id"] if inv else None}

    @app.get("/api/inv/r/{rid}")
    def ver(rid: int, request: Request):
        u = current_user(request)
        r = recuento(rid, u)
        r.pop("resultado", None)
        r["ubic_nombre"] = UBIC[r["ubic"]]["nombre"]
        return {"recuento": r, "lineas": lineas(rid)}

    @app.post("/api/inv/r/{rid}/leer")
    async def leer(rid: int, request: Request):
        """{codigo, cant}: suma `cant` (por defecto 1) al artículo de ese código. Si el código es de una caja, suma las unidades de la caja."""
        u = current_user(request)
        r = recuento(rid, u)
        abierto(r)
        b = await request.json()
        cod = (b.get("codigo") or "").strip()
        if not cod:
            raise HTTPException(400, "Código vacío")
        try:
            cant = float(b.get("cant") if b.get("cant") not in (None, "") else 1)
        except ValueError:
            raise HTTPException(400, "Cantidad no válida")
        # ¿es la etiqueta de una ubicación?
        for k, v in UBIC.items():
            if cod.upper() in etiquetas(k):
                ok = k == r["ubic"]
                return {"ubicacion": True, "ok": ok, "nombre": v["nombre"],
                        "msg": f"Ubicación correcta: {v['nombre']}" if ok else f"¡Ojo! Esa etiqueta es de {v['nombre']} y este recuento es de {UBIC[r['ubic']]['nombre']}"}
        p = guard(lambda: buscar_codigo(cod))
        uds = cant * (p["ud"] if p else 1)
        with lock, con() as c:
            if p:
                x = c.execute("SELECT id, cant FROM lineas WHERE rid=? AND product_id=?", (rid, p["id"])).fetchone()
            else:
                x = c.execute("SELECT id, cant FROM lineas WHERE rid=? AND product_id IS NULL AND codigo=?", (rid, cod)).fetchone()
            if x:
                total = x["cant"] + uds
                c.execute("UPDATE lineas SET cant=?, usuario=?, cuando=? WHERE id=?", (total, u, time.time(), x["id"]))
                lid = x["id"]
            else:
                total = uds
                lid = c.execute("INSERT INTO lineas (rid, product_id, codigo, nombre, ref, cant, usuario, cuando) VALUES (?,?,?,?,?,?,?,?)",
                                (rid, p["id"] if p else None, cod, p["nombre"] if p else "", p["ref"] if p else "", uds, u, time.time())).lastrowid
        return {"ok": bool(p), "id": lid, "codigo": cod, "nombre": p["nombre"] if p else "", "ref": p["ref"] if p else "", "sumado": uds,
                "total": total, "caja": bool(p and p.get("caja"))}

    @app.post("/api/inv/r/{rid}/linea")
    async def linea(rid: int, request: Request):
        """{id, cant} cambia la cantidad (0 = quitar) · {id, product_id} asigna un artículo a un código no encontrado."""
        u = current_user(request)
        r = recuento(rid, u)
        abierto(r)
        b = await request.json()
        lid = int(b.get("id") or 0)
        with lock, con() as c:
            x = c.execute("SELECT * FROM lineas WHERE id=? AND rid=?", (lid, rid)).fetchone()
            if not x:
                raise HTTPException(404, "No encuentro esa línea")
            if "descripcion" in b and not x["product_id"]:   # código que no conocemos: qué es (para darlo de alta luego)
                c.execute("UPDATE lineas SET nombre=? WHERE id=?", ((b.get("descripcion") or "").strip()[:200], lid))
                return {"ok": True}
            if b.get("product_id"):
                pid = int(b["product_id"])
                pr = guard(lambda: odoo.search_read("product.product", [("id", "=", pid)], ["display_name", "default_code"], TODAS))
                if not pr:
                    raise HTTPException(404, "No encuentro el artículo")
                y = c.execute("SELECT id, cant FROM lineas WHERE rid=? AND product_id=? AND id!=?", (rid, pid, lid)).fetchone()
                if y:   # ya estaba contado: se juntan
                    c.execute("UPDATE lineas SET cant=? WHERE id=?", (y["cant"] + x["cant"], y["id"]))
                    c.execute("DELETE FROM lineas WHERE id=?", (lid,))
                else:
                    c.execute("UPDATE lineas SET product_id=?, nombre=?, ref=? WHERE id=?", (pid, pr[0]["display_name"], pr[0].get("default_code") or "", lid))
            else:
                q = float(b.get("cant") or 0)
                if q <= 0:
                    c.execute("DELETE FROM lineas WHERE id=?", (lid,))
                else:
                    c.execute("UPDATE lineas SET cant=?, usuario=?, cuando=? WHERE id=?", (q, u, time.time(), lid))
        return {"ok": True}

    @app.get("/api/inv/buscar")
    def buscar(request: Request, q: str = ""):
        current_user(request)
        q = q.strip()
        if len(q) < 2:
            return []

        def run():
            dom = [("active", "=", True)]
            for w in q.split():
                dom += ["|", "|", ("name", "ilike", w), ("default_code", "ilike", w), ("barcode", "ilike", w)]
            ps = odoo.search_read("product.product", dom, ["display_name", "default_code", "barcode"], TODAS, limit=30, order="default_code")
            return [{"id": p["id"], "nombre": p["display_name"], "ref": p.get("default_code") or "", "ean": p.get("barcode") or ""} for p in ps]
        return guard(run)

    @app.post("/api/inv/r/{rid}/manual")
    async def manual(rid: int, request: Request):
        """{product_id, cant}: añade un artículo buscado por nombre (los que no tienen código de barras)."""
        u = current_user(request)
        r = recuento(rid, u)
        abierto(r)
        b = await request.json()
        pid = int(b.get("product_id") or 0)
        cant = float(b.get("cant") or 0)
        if cant < 0:   # 0 vale: «lo he buscado y no hay» (p. ej. los que están en negativo)
            raise HTTPException(400, "Pon una cantidad")
        pr = guard(lambda: odoo.search_read("product.product", [("id", "=", pid)], ["display_name", "default_code", "barcode"], TODAS))
        if not pr:
            raise HTTPException(404, "No encuentro el artículo")
        with lock, con() as c:
            x = c.execute("SELECT id, cant FROM lineas WHERE rid=? AND product_id=?", (rid, pid)).fetchone()
            if x:
                c.execute("UPDATE lineas SET cant=?, usuario=?, cuando=? WHERE id=?", (x["cant"] + cant, u, time.time(), x["id"]))
            else:
                c.execute("INSERT INTO lineas (rid, product_id, codigo, nombre, ref, cant, usuario, cuando) VALUES (?,?,?,?,?,?,?,?)",
                          (rid, pid, pr[0].get("barcode") or "", pr[0]["display_name"], pr[0].get("default_code") or "", cant, u, time.time()))
        return {"ok": True}

    @app.post("/api/inv/r/{rid}/estado")
    async def estado(rid: int, request: Request):
        """{accion: cerrar|reabrir|borrar}. Cerrar = terminado de contar, pasa a revisión del administrador."""
        u = current_user(request)
        r = recuento(rid, u)
        a = (await request.json()).get("accion")
        with lock, con() as c:
            if a == "cerrar":
                abierto(r)
                c.execute("UPDATE recuentos SET estado='cerrado', cerrado_por=?, cerrado=? WHERE id=?", (u, time.time(), rid))
            elif a == "reabrir":
                if r["estado"] == "aplicado":
                    raise HTTPException(400, "Ya está aplicado en Odoo")
                c.execute("UPDATE recuentos SET estado='abierto' WHERE id=?", (rid,))
            elif a == "borrar":
                if r["estado"] == "aplicado":
                    raise HTTPException(400, "Ya está aplicado en Odoo")
                if not es_admin(u) and r["usuario"] != u:
                    raise HTTPException(403, "Solo lo puede borrar quien lo empezó o el administrador")
                c.execute("DELETE FROM lineas WHERE rid=?", (rid,))
                c.execute("DELETE FROM recuentos WHERE id=?", (rid,))
            else:
                raise HTTPException(400, "Acción no válida")
        return {"ok": True}

    def teorico(U, pids):
        q = odoo.search_read("stock.quant", [("product_id", "in", pids), ("location_id", "child_of", U["loc"])],
                             ["product_id", "location_id", "quantity", "inventory_quantity_set", "lot_id"], [U["empresa"]] + [x for x in TODAS if x != U["empresa"]],
                             limit=50000) if pids else []
        out = {}
        for x in q:
            out.setdefault(x["product_id"][0], []).append(x)
        return out

    @app.get("/api/inv/r/{rid}/diferencias")
    def diferencias(rid: int, request: Request):
        u = current_user(request)
        r = recuento(rid, u)
        U = guard(lambda: U_(r["ubic"]))
        ls = lineas(rid)

        def run():
            pids = list({l["product_id"] for l in ls if l["product_id"]})
            st = teorico(U, pids)
            prs = odoo.search_read("product.product", [("id", "in", pids)], ["standard_price", "lst_price"], [U["empresa"]]) if pids else []
            cost = {p["id"]: p.get("standard_price") or 0 for p in prs}
            pvp = {p["id"]: p.get("lst_price") or 0 for p in prs}
            out, sin = [], []
            for l in sorted(ls, key=lambda x: (x["nombre"] or x["codigo"]).lower()):
                if not l["product_id"]:
                    sin.append(l)
                    continue
                t = round(sum(x["quantity"] for x in st.get(l["product_id"], [])), 3)
                d = round(l["cant"] if r["ubic"] == "LOTE" else l["cant"] - t, 3)   # en el lote se suma a lo ya contado
                cu = cost.get(l["product_id"], 0)
                out.append({**l, "teorico": t, "dif": d, "coste": cu, "valor": round(d * cu, 2), "pvp": pvp.get(l["product_id"], 0),
                            "valor_contado": round(l["cant"] * cu, 2)})
            res = json.loads(r["resultado"]) if r.get("resultado") else None
            return {"recuento": {k: v for k, v in r.items() if k != "resultado"}, "ubic_nombre": U["nombre"], "lineas": out, "sin_articulo": sin,
                    "resumen": {"refs": len(out), "con_dif": sum(1 for x in out if abs(x["dif"]) > 0.0001), "valor": round(sum(x["valor"] for x in out), 2),
                                "valor_contado": round(sum(x["valor_contado"] for x in out), 2), "sin_coste": sum(1 for x in out if not x["coste"]),
                                "pvp_contado": round(sum(x["cant"] * x["pvp"] for x in out), 2)},
                    "resultado": res, "admin": es_admin(u)}
        return guard(run)

    @app.post("/api/inv/r/{rid}/aplicar")
    async def aplicar(rid: int, request: Request):
        """Solo administrador: ajusta en Odoo el stock de los artículos contados (lo no contado no se toca)."""
        u = current_user(request)
        if not es_admin(u):
            raise HTTPException(403, "Solo el administrador aplica los recuentos en Odoo")
        r = recuento(rid, u)
        if r["estado"] == "aplicado":
            raise HTTPException(400, "Este recuento ya está aplicado")
        if r.get("inv_id"):
            raise HTTPException(400, "Esta zona es parte de un inventario general: se aplica todo junto desde el inventario")
        U = guard(lambda: U_(r["ubic"]))
        E = U["empresa"]
        ls = [l for l in lineas(rid) if l["product_id"]]
        if not ls:
            raise HTTPException(400, "No hay artículos contados")

        def run():
            st = teorico(U, [l["product_id"] for l in ls])
            ctx = {"inventory_mode": True, "inventory_name": f"Recuento panel #{rid} {r['nombre']}"[:120]}
            qids, cambios, errores = [], [], []
            # en el Lote provisional el stock solo viene de lo que se cuenta: cada recuento SUMA a lo que ya había
            # (así se pueden añadir cosas que salen después sin pisar lo contado antes)
            suma = r["ubic"] == "LOTE"
            for l in ls:
                qs = st.get(l["product_id"], [])
                t = sum(x["quantity"] for x in qs)
                cant = (t + l["cant"]) if suma else l["cant"]
                if abs(cant - t) < 0.0001:
                    continue
                try:
                    principal = [x for x in qs if x["location_id"][0] == U["loc"] and not x.get("lot_id")]
                    otros = sum(x["quantity"] for x in qs if not principal or x["id"] != principal[0]["id"])
                    objetivo = cant - otros
                    if principal:
                        odoo.call("stock.quant", "write", [E], ids=[principal[0]["id"]], vals={"inventory_quantity": objetivo}, context=dict(ctx))
                        qid = principal[0]["id"]
                    else:
                        qid = odoo.call("stock.quant", "create", [E], vals_list=[{"product_id": l["product_id"], "location_id": U["loc"],
                                                                                  "inventory_quantity": objetivo}], context=dict(ctx))
                        qid = qid[0] if isinstance(qid, list) else qid
                    qids.append(qid)
                    cambios.append({"producto": l["nombre"], "antes": t, "ahora": cant})
                except Exception as e:
                    errores.append({"producto": l["nombre"], "error": str(e)[:200]})
            if qids:
                for i in range(0, len(qids), 100):
                    odoo.call("stock.quant", "action_apply_inventory", [E], ids=qids[i:i + 100], context=dict(ctx))
            res = {"ajustados": len(cambios), "sin_cambio": len(ls) - len(cambios) - len(errores), "errores": errores, "cambios": cambios}
            with lock, con() as c:
                c.execute("UPDATE recuentos SET estado=?, aplicado_por=?, aplicado=?, resultado=? WHERE id=?",
                          ("aplicado" if not errores else "cerrado", u, time.time(), json.dumps(res, ensure_ascii=False), rid))
            return res
        return guard(run)

    # ---------- inventario general por zonas: se cuenta poco a poco mientras se vende y se aplica todo junto ----------
    POS = {"AC": 1, "T1": 2, "T2": 4, "VP": 5}   # TPV de cada ubicación

    def utc(t):
        return dt.datetime.utcfromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S")

    def inventario(iid, u):
        with con() as c:
            i = c.execute("SELECT * FROM inventarios WHERE id=?", (iid,)).fetchone()
        if not i or i["ubic"] not in puede(u):
            raise HTTPException(404, "No encuentro ese inventario")
        return dict(i)

    @app.post("/api/inv/inventario/nuevo")
    async def inv_nuevo(request: Request):
        u = current_user(request)
        if not es_admin(u):
            raise HTTPException(403, "El inventario lo abre el administrador")
        b = await request.json()
        ub = (b.get("ubic") or "").upper()
        if ub not in puede(u):
            raise HTTPException(400, "No puedes contar en esa ubicación")
        if inv_abierto(ub):
            raise HTTPException(400, f"Ya hay un inventario general abierto en {UBIC[ub]['nombre']}")
        nom = (b.get("nombre") or "").strip()[:80] or f"Inventario {UBIC[ub]['nombre']} {dt.date.today().strftime('%m/%Y')}"
        with lock, con() as c:
            iid = c.execute("INSERT INTO inventarios (ubic, nombre, estado, usuario, cuando) VALUES (?,?,?,?,?)", (ub, nom, "abierto", u, time.time())).lastrowid
        return {"id": iid}

    def calc_inventario(i):
        """Suma todas las zonas y resta lo que ha salido (ventas del TPV, albaranes, traspasos) desde que se contó cada artículo."""
        U = guard(lambda: U_(i["ubic"]))
        with con() as c:
            zonas = [dict(x) for x in c.execute("SELECT * FROM recuentos WHERE inv_id=? ORDER BY id", (i["id"],)).fetchall()]
            ls = [dict(x) for x in c.execute("""SELECT l.*, r.nombre zona, r.cuando zona_t FROM lineas l JOIN recuentos r ON r.id=l.rid
                                                WHERE r.inv_id=?""", (i["id"],)).fetchall()]
        arts, sin = {}, []
        for l in ls:
            if not l["product_id"]:
                sin.append(l)
                continue
            a = arts.setdefault(l["product_id"], {"product_id": l["product_id"], "nombre": l["nombre"], "ref": l["ref"], "zonas": [], "contado": 0, "t": l["zona_t"]})
            a["zonas"].append({"zona": l["zona"], "cant": l["cant"]})
            a["contado"] += l["cant"]
            a["t"] = min(a["t"], l["zona_t"])
        pids = list(arts)
        salidas = {p: 0.0 for p in pids}
        if pids:
            tmin = utc(min(a["t"] for a in arts.values()))
            # 1) ventas del TPV por fecha de venta (los albaranes del TPV llevan la fecha del cierre de caja: esos se saltan abajo)
            pos = odoo.search_read("pos.order.line", [("product_id", "in", pids), ("order_id.config_id", "=", POS[i["ubic"]]),
                                                      ("order_id.date_order", ">", tmin), ("order_id.state", "not in", ["draft", "cancel"])],
                                   ["product_id", "qty", "order_id", "create_date"], [U["empresa"]], limit=100000) if POS.get(i["ubic"]) else []
            fechas = {}
            if pos:
                oids = list({x["order_id"][0] for x in pos})
                fechas = {o["id"]: o["date_order"] for o in odoo.search_read("pos.order", [("id", "in", oids)], ["date_order"], [U["empresa"]], limit=100000)}
            for x in pos:
                p = x["product_id"][0]
                if fechas.get(x["order_id"][0], "") > utc(arts[p]["t"]):
                    salidas[p] += x["qty"]
            # 2) el resto de movimientos hechos (albaranes a clientes, traspasos, recepciones) desde que se contó
            locs = {l["id"] for l in odoo.search_read("stock.location", [("id", "child_of", U["loc"])], ["id"], TODAS, limit=5000)}
            mls = odoo.search_read("stock.move.line", [("product_id", "in", pids), ("state", "=", "done"), ("date", ">", tmin),
                                                       "|", ("location_id", "child_of", U["loc"]), ("location_dest_id", "child_of", U["loc"])],
                                   ["product_id", "quantity", "location_id", "location_dest_id", "date", "picking_id"], [U["empresa"]], limit=100000)
            pk = list({m["picking_id"][0] for m in mls if m.get("picking_id")})
            del_tpv = {p["id"] for p in odoo.search_read("stock.picking", [("id", "in", pk), ("pos_session_id", "!=", False)], ["id"], [U["empresa"]], limit=100000)} if pk else set()
            for m in mls:
                if m.get("picking_id") and m["picking_id"][0] in del_tpv:
                    continue
                p = m["product_id"][0]
                if m["date"] <= utc(arts[p]["t"]):
                    continue
                sale, entra = m["location_id"][0] in locs, m["location_dest_id"][0] in locs
                if sale and not entra:
                    salidas[p] += m["quantity"]
                elif entra and not sale:
                    salidas[p] -= m["quantity"]
        st = teorico(U, pids)
        out = []
        for p, a in arts.items():
            t = round(sum(x["quantity"] for x in st.get(p, [])), 3)
            final = round(a["contado"] - salidas[p], 3)
            out.append({**a, "salido": round(salidas[p], 3), "final": final, "teorico": t, "dif": round(final - t, 3)})
        out.sort(key=lambda x: (x["nombre"] or "").lower())
        # artículos en negativo en esa ubicación (vendidos sin stock): hay que buscarlos
        neg = odoo.search_read("stock.quant", [("location_id", "child_of", U["loc"]), ("quantity", "<", 0)], ["product_id", "quantity"], [U["empresa"]], limit=5000)
        negs = {}
        for q in neg:
            negs.setdefault(q["product_id"][0], {"product_id": q["product_id"][0], "nombre": q["product_id"][1], "cant": 0})["cant"] += q["quantity"]
        negativos = sorted(({**v, "contado": v["product_id"] in arts} for v in negs.values()), key=lambda x: x["nombre"].lower())
        return {"zonas": zonas, "lineas": out, "sin_articulo": sin, "negativos": negativos}

    @app.get("/api/inv/inventario/{iid}")
    def inv_ver(iid: int, request: Request):
        u = current_user(request)
        i = inventario(iid, u)

        def run():
            d = calc_inventario(i)
            for z in d["zonas"]:
                z.pop("resultado", None)
            ls = d["lineas"]
            return {"inventario": {k: v for k, v in i.items() if k != "resultado"}, "ubic_nombre": UBIC[i["ubic"]]["nombre"], **d,
                    "resultado": json.loads(i["resultado"]) if i.get("resultado") else None, "admin": es_admin(u),
                    "resumen": {"refs": len(ls), "con_dif": sum(1 for x in ls if abs(x["dif"]) > 0.0001),
                                "abiertas": sum(1 for z in d["zonas"] if z["estado"] == "abierto")}}
        return guard(run)

    @app.get("/api/inv/inventario/{iid}/valoracion")
    def inv_valoracion(iid: int, request: Request, formato: str = "", ligero: int = 0):
        """Para hacer una oferta por un lote antes de comprarlo: lo contado con nuestro coste y PVP, lo que tenemos ya en stock
        y lo que hemos vendido de cada artículo en el último año (para ver si nos sirve). No toca nada en Odoo."""
        u = current_user(request)
        i = inventario(iid, u)

        def run():
            with con() as c:
                ls = [dict(x) for x in c.execute("""SELECT l.product_id, l.codigo, l.nombre, l.ref, SUM(l.cant) cant FROM lineas l JOIN recuentos r ON r.id=l.rid
                                                    WHERE r.inv_id=? GROUP BY COALESCE(l.product_id, 'c'||l.codigo)""", (iid,)).fetchall()]
            pids = [l["product_id"] for l in ls if l["product_id"]]
            pr, stock, vend = {}, {}, {}
            if pids:
                pr = {p["id"]: p for p in odoo.search_read("product.product", [("id", "in", pids), ("active", "in", [True, False])],
                                                           ["standard_price", "list_price", "default_code"], TODAS, limit=20000)}
            if pids and not ligero:   # ligero: solo el coste de lo contado (para ir viéndolo mientras se cuenta), sin stock ni ventas
                for q in odoo.search_read("stock.quant", [("product_id", "in", pids), ("location_id.usage", "=", "internal")], ["product_id", "quantity", "location_id"], TODAS, limit=50000):
                    if q["location_id"][0] != UBIC["LOTE"].get("loc"):
                        stock[q["product_id"][0]] = stock.get(q["product_id"][0], 0) + q["quantity"]
                desde = (dt.date.today() - dt.timedelta(days=365)).isoformat()
                for x in odoo.search_read("sale.order.line", [("product_id", "in", pids), ("state", "=", "sale"), ("order_id.date_order", ">=", desde)],
                                          ["product_id", "qty_delivered"], TODAS, limit=100000):
                    vend[x["product_id"][0]] = vend.get(x["product_id"][0], 0) + (x.get("qty_delivered") or 0)
                for x in odoo.search_read("pos.order.line", [("product_id", "in", pids), ("order_id.date_order", ">=", desde), ("order_id.state", "not in", ["draft", "cancel"])],
                                          ["product_id", "qty"], TODAS, limit=200000):
                    vend[x["product_id"][0]] = vend.get(x["product_id"][0], 0) + (x.get("qty") or 0)
            out = []
            for l in ls:
                p = pr.get(l["product_id"], {})
                coste, pvp = p.get("standard_price") or 0, p.get("list_price") or 0
                out.append({"codigo": l["codigo"], "ref": l["ref"] or p.get("default_code") or "", "articulo": l["nombre"] or "(sin identificar)",
                            "conocido": bool(l["product_id"]), "cant": l["cant"], "coste": round(coste, 4), "pvp": round(pvp, 4),
                            "valor_coste": round(coste * l["cant"], 2), "valor_pvp": round(pvp * l["cant"], 2),
                            "stock_nuestro": round(stock.get(l["product_id"], 0), 2), "vendido_12m": round(vend.get(l["product_id"], 0), 2)})
            out.sort(key=lambda x: (not x["conocido"], -x["valor_coste"]))
            tot = {"lineas": len(out), "unidades": round(sum(x["cant"] for x in out), 2), "valor_coste": round(sum(x["valor_coste"] for x in out), 2),
                   "valor_pvp": round(sum(x["valor_pvp"] for x in out), 2), "sin_identificar": sum(1 for x in out if not x["conocido"]),
                   "sin_ventas": sum(1 for x in out if x["conocido"] and x["vendido_12m"] <= 0),
                   "sin_coste": sum(1 for x in out if x["conocido"] and not x["coste"])}
            return out, tot
        out, tot = guard(run)
        if formato != "csv":
            return {"lineas": out, "totales": tot, "nombre": i["nombre"]}
        f = io.StringIO()
        w = csv.writer(f, delimiter=";")
        n = lambda v: str(v).replace(".", ",")
        w.writerow(["Código", "Referencia", "Artículo", "Unidades", "Coste ud", "Valor a coste", "PVP ud", "Valor a PVP", "Stock que ya tenemos",
                    "Vendido últimos 12 meses", "¿Me sirve?", "Precio oferta ud"])
        for x in out:
            w.writerow([x["codigo"], x["ref"], x["articulo"], n(x["cant"]), n(x["coste"]), n(x["valor_coste"]), n(x["pvp"]), n(x["valor_pvp"]),
                        n(x["stock_nuestro"]), n(x["vendido_12m"]), "", ""])
        w.writerow([])
        w.writerow(["", "", "TOTAL", n(tot["unidades"]), "", n(tot["valor_coste"]), "", n(tot["valor_pvp"])])
        return Response("﻿" + f.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="valoracion_lote_{iid}.csv"'})

    @app.post("/api/inv/inventario/{iid}/aplicar")
    async def inv_aplicar(iid: int, request: Request):
        """Solo administrador: deja en Odoo el stock de cada artículo contado = suma de zonas − lo salido desde que se contó."""
        u = current_user(request)
        if not es_admin(u):
            raise HTTPException(403, "Solo el administrador aplica el inventario en Odoo")
        i = inventario(iid, u)
        if i["estado"] != "abierto":
            raise HTTPException(400, "Este inventario ya está aplicado")
        U = guard(lambda: U_(i["ubic"]))
        E = U["empresa"]

        def run():
            ses = odoo.search_read("pos.session", [("config_id", "=", POS[i["ubic"]]), ("state", "!=", "closed")], ["name"], [E], limit=1) if POS.get(i["ubic"]) else []
            if ses:
                raise HTTPException(400, f"La caja de {U['nombre']} está abierta ({ses[0]['name']}): aplícalo con la caja cerrada, si no se descontarían dos veces las ventas de hoy")
            d = calc_inventario(i)
            if any(z["estado"] == "abierto" for z in d["zonas"]):
                raise HTTPException(400, "Hay zonas sin terminar de contar")
            st = teorico(U, [l["product_id"] for l in d["lineas"]])
            ctx = {"inventory_mode": True, "inventory_name": f"Inventario panel #{iid} {i['nombre']}"[:120]}
            qids, cambios, errores = [], [], []
            for l in d["lineas"]:
                if abs(l["dif"]) < 0.0001:
                    continue
                qs = st.get(l["product_id"], [])
                try:
                    principal = [x for x in qs if x["location_id"][0] == U["loc"] and not x.get("lot_id")]
                    otros = sum(x["quantity"] for x in qs if not principal or x["id"] != principal[0]["id"])
                    objetivo = l["final"] - otros
                    if principal:
                        odoo.call("stock.quant", "write", [E], ids=[principal[0]["id"]], vals={"inventory_quantity": objetivo}, context=dict(ctx))
                        qid = principal[0]["id"]
                    else:
                        qid = odoo.call("stock.quant", "create", [E], vals_list=[{"product_id": l["product_id"], "location_id": U["loc"],
                                                                                  "inventory_quantity": objetivo}], context=dict(ctx))
                        qid = qid[0] if isinstance(qid, list) else qid
                    qids.append(qid)
                    cambios.append({"producto": l["nombre"], "antes": l["teorico"], "ahora": l["final"]})
                except Exception as e:
                    errores.append({"producto": l["nombre"], "error": str(e)[:200]})
            for k in range(0, len(qids), 100):
                odoo.call("stock.quant", "action_apply_inventory", [E], ids=qids[k:k + 100], context=dict(ctx))
            res = {"ajustados": len(cambios), "sin_cambio": len(d["lineas"]) - len(cambios) - len(errores), "errores": errores, "cambios": cambios}
            # lo ajustado ya está en Odoo: se da por aplicado siempre (si no, al volver a aplicarlo se contaría dos veces);
            # las líneas con error se arreglan a mano y quedan anotadas en el resultado
            with lock, con() as c:
                c.execute("UPDATE inventarios SET estado='aplicado', aplicado_por=?, aplicado=?, resultado=? WHERE id=?", (u, time.time(), json.dumps(res, ensure_ascii=False), iid))
                c.execute("UPDATE recuentos SET estado='aplicado', aplicado_por=?, aplicado=? WHERE inv_id=?", (u, time.time(), iid))
            return res
        return guard(run)

    @app.post("/api/inv/inventario/{iid}/dar_aplicado")
    async def inv_dar_aplicado(iid: int, request: Request):
        """Solo admin: marca como aplicado un inventario que ya se volcó en Odoo (sin volver a tocar el stock)."""
        u = current_user(request)
        if not es_admin(u):
            raise HTTPException(403, "Solo el administrador")
        with lock, con() as c:
            c.execute("UPDATE inventarios SET estado='aplicado', aplicado_por=?, aplicado=? WHERE id=? AND estado='abierto'", (u, time.time(), iid))
            c.execute("UPDATE recuentos SET estado='aplicado', aplicado_por=?, aplicado=? WHERE inv_id=?", (u, time.time(), iid))
        return {"ok": True}

    @app.post("/api/inv/linea/{lid}/crear_articulo")
    async def crear_articulo(lid: int, request: Request):
        """Solo admin: da de alta en Odoo un código que no conocíamos (sin stock, sin publicar en la web) y lo asigna a la línea.
        {nombre, pvp, coste}"""
        u = current_user(request)
        if not es_admin(u):
            raise HTTPException(403, "Solo el administrador da de alta artículos")
        b = await request.json()
        nom = (b.get("nombre") or "").strip()
        if len(nom) < 3:
            raise HTTPException(400, "Pon el nombre del artículo")
        with con() as c:
            x = c.execute("SELECT * FROM lineas WHERE id=?", (lid,)).fetchone()
        if not x or x["product_id"]:
            raise HTTPException(400, "Esa línea ya tiene artículo")

        def run():
            vals = {"name": nom.upper(), "list_price": float(b.get("pvp") or 0), "standard_price": float(b.get("coste") or 0),
                    "is_storable": True, "sale_ok": True, "purchase_ok": True, "is_published": False}
            cod = (x["codigo"] or "").strip()
            if cod and not odoo.search_read("product.product", [("barcode", "=", cod)], ["id"], TODAS, limit=1):
                vals["barcode"] = cod
            tid = odoo.call("product.template", "create", [1], vals_list=[vals])
            tid = tid[0] if isinstance(tid, list) else tid
            pp = odoo.search_read("product.product", [("product_tmpl_id", "=", tid)], ["id", "display_name", "default_code"], [1], limit=1)[0]
            with lock, con() as c:
                c.execute("UPDATE lineas SET product_id=?, nombre=?, ref=? WHERE id=?", (pp["id"], pp["display_name"], pp.get("default_code") or "", lid))
            cache_poner(pp["id"], x["codigo"])
            sumado = sumar_si_aplicado(x, pp["id"])
            return {"ok": True, "product_id": pp["id"], "nombre": pp["display_name"], "sumado_stock": sumado}
        return guard(run)

    def sumar_si_aplicado(x, pid):
        """Si el recuento de esa línea ya se aplicó en Odoo (el código se quedó pendiente), al identificarlo se suma su cantidad al stock de esa ubicación."""
        with con() as c:
            r = c.execute("SELECT * FROM recuentos WHERE id=?", (x["rid"],)).fetchone()
        if not r or r["estado"] != "aplicado" or not x["cant"]:
            return 0
        U = U_(r["ubic"])
        E = U["empresa"]
        ctx = {"inventory_mode": True, "inventory_name": f"Recuento panel #{r['id']}: código {x['codigo']} identificado"[:120]}
        q = odoo.search_read("stock.quant", [("product_id", "=", pid), ("location_id", "=", U["loc"]), ("lot_id", "=", False)], ["id", "quantity"], [E], limit=1)
        if q:
            odoo.call("stock.quant", "write", [E], ids=[q[0]["id"]], vals={"inventory_quantity": q[0]["quantity"] + x["cant"]}, context=dict(ctx))
            qid = q[0]["id"]
        else:
            qid = odoo.call("stock.quant", "create", [E], vals_list=[{"product_id": pid, "location_id": U["loc"], "inventory_quantity": x["cant"]}], context=dict(ctx))
            qid = qid[0] if isinstance(qid, list) else qid
        odoo.call("stock.quant", "action_apply_inventory", [E], ids=[qid], context=dict(ctx))
        return x["cant"]

    @app.post("/api/inv/linea/{lid}/asignar")
    async def asignar(lid: int, request: Request):
        """Solo admin: une un código pendiente a un artículo que ya existe (aunque el recuento ya esté aplicado). {product_id, poner_ean}"""
        u = current_user(request)
        if not es_admin(u):
            raise HTTPException(403, "Solo el administrador")
        b = await request.json()
        pid = int(b.get("product_id") or 0)
        with con() as c:
            x = c.execute("SELECT * FROM lineas WHERE id=?", (lid,)).fetchone()
        if not x or x["product_id"]:
            raise HTTPException(400, "Esa línea ya tiene artículo")
        x = dict(x)

        def run():
            pr = odoo.search_read("product.product", [("id", "=", pid)], ["display_name", "default_code", "barcode"], TODAS, limit=1)
            if not pr:
                raise HTTPException(404, "No encuentro el artículo")
            if b.get("poner_ean") and not pr[0].get("barcode") and (x["codigo"] or "").strip() \
                    and not odoo.search_read("product.product", [("barcode", "=", x["codigo"].strip())], ["id"], TODAS, limit=1):
                odoo.call("product.product", "write", TODAS, ids=[pid], vals={"barcode": x["codigo"].strip()})
                cache_poner(pid, x["codigo"])
            with lock, con() as c:
                c.execute("UPDATE lineas SET product_id=?, nombre=?, ref=? WHERE id=?", (pid, pr[0]["display_name"], pr[0].get("default_code") or "", lid))
            return {"ok": True, "sumado_stock": sumar_si_aplicado(x, pid)}
        return guard(run)

    def pendientes():
        with con() as c:
            return [dict(x) for x in c.execute("""SELECT l.id, l.codigo, l.nombre descripcion, l.cant, l.usuario, l.cuando, r.id rid, r.nombre zona, r.ubic, r.estado,
                                                  i.nombre inventario FROM lineas l JOIN recuentos r ON r.id=l.rid LEFT JOIN inventarios i ON i.id=r.inv_id
                                                  WHERE l.product_id IS NULL ORDER BY l.cuando DESC""").fetchall()]

    @app.get("/api/inv/pendientes")
    def ver_pendientes(request: Request, formato: str = ""):
        """Códigos contados que no tenemos en Odoo: para buscarlos luego (proveedor, fabricante) y darlos de alta o unirlos a otro artículo."""
        u = current_user(request)
        us = puede(u)
        ps = [p for p in pendientes() if p["ubic"] in us]
        for p in ps:
            p["ubic_nombre"] = UBIC[p["ubic"]]["nombre"]
        if formato != "csv":
            return {"pendientes": ps, "admin": es_admin(u)}
        f = io.StringIO()
        w = csv.writer(f, delimiter=";")
        w.writerow(["Código de barras", "Qué es (descripción)", "Unidades", "Dónde", "Zona", "Inventario", "Contado por", "Fecha",
                    "Proveedor / fabricante", "Nombre correcto", "PVP", "Coste", "Unir a la referencia"])
        for p in ps:
            w.writerow([p["codigo"], p["descripcion"], str(p["cant"]).replace(".", ","), p["ubic_nombre"], p["zona"], p["inventario"] or "",
                        p["usuario"], dt.datetime.fromtimestamp(p["cuando"]).strftime("%d/%m/%Y"), "", "", "", "", ""])
        return Response("﻿" + f.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="codigos_por_identificar.csv"'})

    @app.post("/api/inv/negativos_a_cero")
    async def negativos_a_cero(request: Request):
        """Solo admin: pone a 0 el stock negativo de las ubicaciones indicadas. Los artículos archivados se dejan
        (suelen ser duplicados que hay que juntar con el bueno). {ubics: ["T1",…], nombre}"""
        u = current_user(request)
        if not es_admin(u):
            raise HTTPException(403, "Solo el administrador")
        b = await request.json()
        ubics = [k for k in (b.get("ubics") or []) if k in UBIC and k != "LOTE"]
        nombre = (b.get("nombre") or f"Regularización negativos {dt.date.today().strftime('%d/%m/%Y')}")[:120]

        def run():
            out = {}
            for k in ubics:
                U = U_(k)
                E = U["empresa"]
                qs = odoo.search_read("stock.quant", [("location_id", "child_of", U["loc"]), ("quantity", "<", 0)], ["product_id", "quantity"], [E], limit=10000)
                act = {p["id"] for p in odoo.search_read("product.product", [("id", "in", list({q["product_id"][0] for q in qs})), ("active", "=", True)], ["id"], TODAS, limit=10000)} if qs else set()
                hechos, archivados = [], []
                ctx = {"inventory_mode": True, "inventory_name": nombre}
                for q in qs:
                    if q["product_id"][0] not in act:
                        archivados.append({"producto": q["product_id"][1], "cant": q["quantity"]})
                        continue
                    odoo.call("stock.quant", "write", [E], ids=[q["id"]], vals={"inventory_quantity": 0}, context=dict(ctx))
                    hechos.append(q["id"])
                for i in range(0, len(hechos), 100):
                    odoo.call("stock.quant", "action_apply_inventory", [E], ids=hechos[i:i + 100], context=dict(ctx))
                out[k] = {"a_cero": len(hechos), "archivados": archivados}
            return out
        return guard(run)

    # ---------- lote provisional: lo que hay sin repartir y repartirlo a almacén / tiendas ----------
    DESTINOS = ["AC", "T1", "T2", "VP"]   # VP = Tienda Logipaper (traspaso dentro de Logipaper); AC/T1/T2 = venta Logipaper → Distriplus a coste + 5 %

    @app.get("/api/inv/lote")
    def lote_ver(request: Request):
        u = current_user(request)
        if "LOTE" not in puede(u):
            raise HTTPException(403, "No puedes ver el lote")

        def run():
            L = lote_loc()
            qs = odoo.search_read("stock.quant", [("location_id", "child_of", L), ("quantity", ">", 0)], ["product_id", "quantity"], [4], limit=20000)
            arts = {}
            for q in qs:
                a = arts.setdefault(q["product_id"][0], {"product_id": q["product_id"][0], "nombre": q["product_id"][1], "lote": 0})
                a["lote"] += q["quantity"]
            pids = list(arts)
            if pids:
                for k in DESTINOS:
                    for q in odoo.search_read("stock.quant", [("product_id", "in", pids), ("location_id", "child_of", UBIC[k]["loc"])], ["product_id", "quantity"], [UBIC[k]["empresa"]], limit=50000):
                        arts[q["product_id"][0]][k] = arts[q["product_id"][0]].get(k, 0) + q["quantity"]
                for p in odoo.search_read("product.product", [("id", "in", pids)], ["default_code", "list_price", "standard_price"], [1], limit=20000):  # coste de Distriplus (el de la última compra)
                    arts[p["id"]].update(ref=p.get("default_code") or "", pvp=p.get("list_price") or 0, coste=p.get("standard_price") or 0)
            return {"destinos": [{"codigo": k, "nombre": UBIC[k]["nombre"]} for k in DESTINOS], "admin": es_admin(u),
                    "lineas": sorted(arts.values(), key=lambda a: a["nombre"].lower())}
        return guard(run)

    @app.post("/api/inv/lote/repartir")
    async def lote_repartir(request: Request):
        """Solo admin: {reparto: [{product_id, AC: n, T1: n, T2: n, VP: n}]}. El lote es de Logipaper (lo pagó ella):
        - a Tienda Logipaper (VP): traspaso interno de Logipaper, del lote a VP/Stock;
        - a Almacén / T1 / T2: venta de Logipaper a Distriplus a coste + 5 % (sale del lote), Odoo crea la compra espejo de Distriplus,
          se recibe en el almacén central y lo de T1/T2 sigue con un traspaso de Distriplus a cada tienda. Todo validado."""
        import time as _t
        u = current_user(request)
        if not es_admin(u):
            raise HTTPException(403, "Solo el administrador reparte el lote")
        b = await request.json()
        LOGI, DIS = 4, 1

        def validar(pk, emp, origen=None):
            if origen:
                odoo.call("stock.picking", "write", [emp], ids=[pk], vals={"location_id": origen})
                for m in odoo.search_read("stock.move", [("picking_id", "=", pk)], ["id"], [emp], limit=5000):
                    odoo.call("stock.move", "write", [emp], ids=[m["id"]], vals={"location_id": origen})
            odoo.call("stock.picking", "action_assign", [emp], ids=[pk])
            for m in odoo.search_read("stock.move", [("picking_id", "=", pk)], ["id", "product_uom_qty"], [emp], limit=5000):
                odoo.call("stock.move", "write", [emp], ids=[m["id"]], vals={"quantity": m["product_uom_qty"], "picked": True})
            odoo.call("stock.picking", "button_validate", [emp], ids=[pk], context={"skip_backorder": True, "skip_sms": True})
            return odoo.search_read("stock.picking", [("id", "=", pk)], ["name", "state"], [emp], limit=1)[0]

        def traspaso(emp, origen, dest, ls, ref):
            tipo = odoo.search_read("stock.picking.type", [("code", "=", "internal"), ("company_id", "=", emp)], ["id"], [emp], limit=1)
            if not tipo:
                raise HTTPException(500, "No encuentro el tipo de traspaso interno")
            pk = odoo.call("stock.picking", "create", [emp], vals_list=[{
                "picking_type_id": tipo[0]["id"], "location_id": origen, "location_dest_id": dest, "origin": ref,
                "move_ids": [(0, 0, {"product_id": p, "product_uom_qty": q, "location_id": origen, "location_dest_id": dest}) for p, q in ls]}])
            pk = pk[0] if isinstance(pk, list) else pk
            odoo.call("stock.picking", "action_confirm", [emp], ids=[pk])
            return validar(pk, emp)

        def run():
            L = lote_loc()
            hay = {}
            for q in odoo.search_read("stock.quant", [("location_id", "child_of", L), ("quantity", ">", 0)], ["product_id", "quantity"], [LOGI], limit=20000):
                hay[q["product_id"][0]] = hay.get(q["product_id"][0], 0) + q["quantity"]
            por_dest = {k: [] for k in DESTINOS}
            for r in b.get("reparto") or []:
                pid = int(r.get("product_id") or 0)
                tot = sum(float(r.get(k) or 0) for k in DESTINOS)
                if tot <= 0:
                    continue
                if tot > hay.get(pid, 0) + 0.0001:
                    raise HTTPException(400, f"Del artículo {pid} repartes {tot} y en el lote hay {hay.get(pid, 0)}")
                for k in DESTINOS:
                    q = float(r.get(k) or 0)
                    if q > 0:
                        por_dest[k].append((pid, q))
            hechos = []
            if por_dest["VP"]:
                nm = traspaso(LOGI, L, UBIC["VP"]["loc"], por_dest["VP"], "Reparto lote provisional")
                hechos.append({"destino": UBIC["VP"]["nombre"], "albaran": nm["name"], "estado": nm["state"], "articulos": len(por_dest["VP"])})
            dis = {}
            for k in ("AC", "T1", "T2"):
                for p, q in por_dest[k]:
                    dis[p] = dis.get(p, 0) + q
            if dis:
                coste = {p["id"]: p.get("standard_price") or 0 for p in odoo.search_read("product.product", [("id", "in", list(dis))], ["standard_price"], [DIS], limit=5000)}
                dis_partner = odoo.search_read("res.company", [("id", "=", DIS)], ["partner_id"], TODAS)[0]["partner_id"][0]
                so = odoo.call("sale.order", "create", [LOGI], vals_list=[{"partner_id": dis_partner, "company_id": LOGI, "client_order_ref": "Reparto lote provisional",
                                                                           "order_line": [[0, 0, {"product_id": p, "product_uom_qty": q, "price_unit": round(coste.get(p, 0) * 1.05, 4)}] for p, q in dis.items()]}])
                so = so[0] if isinstance(so, list) else so
                odoo.call("sale.order", "action_confirm", [LOGI], ids=[so])
                nso = odoo.search_read("sale.order", [("id", "=", so)], ["name", "picking_ids", "amount_untaxed"], [LOGI], limit=1)[0]
                for pk in nso["picking_ids"]:
                    validar(pk, LOGI, origen=L)
                po = []
                for _ in range(8):   # la compra espejo de Distriplus la crea Odoo al confirmar la venta
                    po = odoo.search_read("purchase.order", [("origin", "=", nso["name"]), ("company_id", "=", DIS)], ["name", "picking_ids"], [DIS], limit=1)
                    if po:
                        break
                    _t.sleep(1)
                if po:
                    for pk in po[0]["picking_ids"]:
                        validar(pk, DIS)
                hechos.append({"destino": "Venta Logipaper → Distriplus (coste + 5 %)", "albaran": nso["name"] + (f" · compra {po[0]['name']}" if po else " · ⚠️ falta la compra espejo"),
                               "estado": "done" if po else "revisar", "articulos": len(dis), "importe": nso["amount_untaxed"]})
                if por_dest["AC"]:
                    hechos.append({"destino": UBIC["AC"]["nombre"], "albaran": "(entra con la compra)", "estado": "done", "articulos": len(por_dest["AC"])})
                for k in ("T1", "T2"):
                    if por_dest[k] and po:
                        nm = traspaso(DIS, UBIC["AC"]["loc"], UBIC[k]["loc"], por_dest[k], f"Reparto lote provisional ({nso['name']})")
                        hechos.append({"destino": UBIC[k]["nombre"], "albaran": nm["name"], "estado": nm["state"], "articulos": len(por_dest[k])})
            return {"ok": True, "traspasos": hechos}
        return guard(run)

    # ---------- artículos nuevos sin código de barras: se les pone escaneándolos con la PDA ----------
    @app.get("/api/inv/sin_ean")
    def sin_ean(request: Request, dias: int = 30):
        current_user(request)
        desde = (dt.datetime.utcnow() - dt.timedelta(days=max(1, min(dias, 365)))).strftime("%Y-%m-%d %H:%M:%S")

        def run():
            dom = [("create_date", ">=", desde), ("barcode", "=", False), ("sale_ok", "=", True), ("type", "=", "consu")]
            ps = odoo.search_read("product.product", dom, ["display_name", "default_code", "seller_ids", "create_date"], TODAS, limit=500, order="create_date desc")
            sis = {}
            ids = [i for p in ps for i in p.get("seller_ids") or []]
            if ids:
                for x in odoo.search_read("product.supplierinfo", [("id", "in", ids)], ["partner_id", "product_code"], TODAS, limit=2000):
                    sis[x["id"]] = x
            out = []
            for p in ps:
                s0 = next((sis[i] for i in p.get("seller_ids") or [] if i in sis), None)
                out.append({"id": p["id"], "nombre": p["display_name"], "ref": p.get("default_code") or "",
                            "proveedor": s0["partner_id"][1] if s0 and s0.get("partner_id") else "", "cod_prov": (s0 or {}).get("product_code") or "",
                            "fecha": (p.get("create_date") or "")[:10]})
            return out
        return guard(run)

    @app.post("/api/inv/poner_ean")
    async def poner_ean(request: Request):
        u = current_user(request)
        if not (es_admin(u) or u in ("almacen", "compras")):   # las tiendas no tocan las fichas de artículos
            raise HTTPException(403, "Las tiendas no pueden cambiar artículos. Avisad a almacén o a administración.")
        b = await request.json()
        pid = int(b.get("product_id") or 0)
        ean = re.sub(r"\s", "", str(b.get("ean") or ""))
        if not pid or len(ean) < 6:
            raise HTTPException(400, "Escanea el código de barras del artículo")

        def run():
            otro = odoo.search_read("product.product", [("barcode", "=", ean), ("id", "!=", pid)], ["display_name"], TODAS, limit=1)
            if otro:
                raise HTTPException(400, f"Ese código ya lo tiene {otro[0]['display_name']}: ¿es el mismo artículo duplicado? Avisad a Juan")
            p = odoo.search_read("product.product", [("id", "=", pid)], ["display_name", "barcode"], TODAS)
            if not p:
                raise HTTPException(404, "No encuentro el artículo")
            if p[0].get("barcode"):
                raise HTTPException(400, f"{p[0]['display_name']} ya tiene código: {p[0]['barcode']}")
            odoo.call("product.product", "write", [1], ids=[pid], vals={"barcode": ean})
            cache_poner(pid, ean)
            return {"ok": True, "nombre": p[0]["display_name"], "ean": ean}
        return guard(run)

    @app.get("/api/inv/r/{rid}/excel")
    def excel(rid: int, request: Request):
        u = current_user(request)
        r = recuento(rid, u)
        f = io.StringIO()
        w = csv.writer(f, delimiter=";")
        w.writerow(["Código de barras", "Referencia", "Artículo", "Ubicación", "Cantidad", "Contado por"])
        for l in sorted(lineas(rid), key=lambda x: (x["nombre"] or x["codigo"]).lower()):
            w.writerow([l["codigo"], l["ref"], l["nombre"] or "(no encontrado)", UBIC[r["ubic"]]["nombre"], str(l["cant"]).replace(".", ","), l["usuario"]])
        return Response("﻿" + f.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="recuento_{rid}_{r["ubic"]}.csv"'})

    # ---------- Ajustes de stock: las tiendas mandan a almacén los artículos que no cuadran y almacén los verifica y regulariza ----------
    AJ_TIENDAS = {"tienda1": "T1", "tienda2": "T2"}

    def aj_con():
        c = con()
        c.execute("""CREATE TABLE IF NOT EXISTS ajustes (id INTEGER PRIMARY KEY AUTOINCREMENT, ubic TEXT, usuario TEXT, cuando REAL, nota TEXT,
                     estado TEXT DEFAULT 'enviado', lineas TEXT, revisado_por TEXT, revisado REAL, resultado TEXT, motivo TEXT)""")
        return c

    def aj_valida(u):
        return es_admin(u) or u == "almacen"

    @app.get("/api/inv/ajustes")
    def aj_lista(request: Request):
        u = current_user(request)
        mia = AJ_TIENDAS.get(u)
        if not mia and not aj_valida(u):
            raise HTTPException(403, "No tienes permiso para esto")
        with aj_con() as c:
            q = "SELECT * FROM ajustes WHERE (estado='enviado' OR cuando > ?)" + (" AND ubic=?" if mia else "") + " ORDER BY id DESC"
            rs = [dict(x) for x in c.execute(q, (time.time() - 30 * 86400,) + ((mia,) if mia else ())).fetchall()]
        for r in rs:
            r["lineas"] = json.loads(r["lineas"] or "[]")
            r["resultado"] = json.loads(r["resultado"]) if r.get("resultado") else None
            r["ubic_nombre"] = UBIC[r["ubic"]]["nombre"]
        return {"ajustes": rs, "valida": aj_valida(u), "tienda": mia, "tiendas": [{"codigo": k, "nombre": UBIC[k]["nombre"]} for k in ("T1", "T2")]}

    @app.get("/api/inv/ajustes/stock")
    def aj_stock(request: Request, ubic: str, ids: str):
        """Stock en Odoo de unos artículos en una tienda (para que almacén compare con lo que dice la tienda)."""
        u = current_user(request)
        if not aj_valida(u) and AJ_TIENDAS.get(u) != ubic:
            raise HTTPException(403, "No tienes permiso para esto")
        pids = [int(x) for x in ids.split(",") if x.strip().isdigit()][:200]
        U = UBIC.get(ubic)
        if not U or ubic not in ("T1", "T2"):
            raise HTTPException(400, "Tienda no válida")
        return guard(lambda: {str(k): round(sum(x["quantity"] for x in v), 3) for k, v in teorico(U, pids).items()})

    @app.post("/api/inv/ajustes")
    async def aj_nuevo(request: Request):
        """La tienda manda la lista: [{product_id, nombre, ref, cant}] con lo que hay de verdad en la tienda, y una nota."""
        u = current_user(request)
        ubic = AJ_TIENDAS.get(u)
        b = await request.json()
        if not ubic:
            if not aj_valida(u):
                raise HTTPException(403, "Solo las tiendas mandan ajustes")
            ubic = b.get("ubic") if b.get("ubic") in ("T1", "T2") else None
            if not ubic:
                raise HTTPException(400, "Elige la tienda")
        ls = []
        for x in b.get("lineas") or []:
            try:
                ls.append({"product_id": int(x["product_id"]), "nombre": str(x.get("nombre") or "")[:200], "ref": str(x.get("ref") or "")[:40],
                           "cant": float(x.get("cant") if x.get("cant") not in (None, "") else -1)})
            except (KeyError, ValueError, TypeError):
                continue
        ls = [l for l in ls if l["cant"] >= 0]
        if not ls:
            raise HTTPException(400, "Añade al menos un artículo con la cantidad que tienes")
        with lock, aj_con() as c:
            aid = c.execute("INSERT INTO ajustes (ubic, usuario, cuando, nota, lineas) VALUES (?,?,?,?,?)",
                            (ubic, u, time.time(), (b.get("nota") or "")[:500], json.dumps(ls, ensure_ascii=False))).lastrowid
        f = getattr(app.state, "aviso_tienda", None)
        if f:
            try:
                f("AC", f"📦 Ajuste de stock de {UBIC[ubic]['nombre']}: {len(ls)} artículo(s) para revisar y regularizar.\nPanel → Inventarios → Ajustes")
            except Exception:
                pass
        return {"ok": True, "id": aid}

    @app.post("/api/inv/ajustes/{aid}/aplicar")
    async def aj_aplicar(aid: int, request: Request):
        """Almacén (o administración) revisa y regulariza: {lineas: [{product_id, cant}]} con la cantidad final verificada."""
        u = current_user(request)
        if not aj_valida(u):
            raise HTTPException(403, "Lo regulariza almacén")
        b = await request.json()
        with aj_con() as c:
            r = c.execute("SELECT * FROM ajustes WHERE id=?", (aid,)).fetchone()
        if not r or r["estado"] != "enviado":
            raise HTTPException(400, "Ese ajuste ya no está pendiente")
        r = dict(r)
        orig = {l["product_id"]: l for l in json.loads(r["lineas"] or "[]")}
        fin = {}
        for x in b.get("lineas") or []:
            try:
                fin[int(x["product_id"])] = float(x["cant"])
            except (KeyError, ValueError, TypeError):
                pass
        ls = [{"product_id": p, "nombre": orig.get(p, {}).get("nombre", ""), "cant": q} for p, q in fin.items() if q >= 0]
        if not ls:
            raise HTTPException(400, "No hay nada que regularizar")
        U = UBIC[r["ubic"]]
        E = U["empresa"]

        def run():
            st = teorico(U, [l["product_id"] for l in ls])
            ctx = {"inventory_mode": True, "inventory_name": f"Ajuste {U['nombre']} #{aid} (panel)"[:120]}
            qids, cambios, errores = [], [], []
            for l in ls:
                qs = st.get(l["product_id"], [])
                t = sum(x["quantity"] for x in qs)
                if abs(l["cant"] - t) < 0.0001:
                    cambios.append({"producto": l["nombre"], "antes": t, "ahora": l["cant"], "sin_cambio": True})
                    continue
                try:
                    principal = [x for x in qs if x["location_id"][0] == U["loc"] and not x.get("lot_id")]
                    otros = sum(x["quantity"] for x in qs if not principal or x["id"] != principal[0]["id"])
                    objetivo = l["cant"] - otros
                    if principal:
                        odoo.call("stock.quant", "write", [E], ids=[principal[0]["id"]], vals={"inventory_quantity": objetivo}, context=dict(ctx))
                        qid = principal[0]["id"]
                    else:
                        qid = odoo.call("stock.quant", "create", [E], vals_list=[{"product_id": l["product_id"], "location_id": U["loc"],
                                                                                  "inventory_quantity": objetivo}], context=dict(ctx))
                        qid = qid[0] if isinstance(qid, list) else qid
                    qids.append(qid)
                    cambios.append({"producto": l["nombre"], "antes": t, "ahora": l["cant"]})
                except Exception as e:
                    errores.append({"producto": l["nombre"], "error": str(e)[:200]})
            for i in range(0, len(qids), 100):
                odoo.call("stock.quant", "action_apply_inventory", [E], ids=qids[i:i + 100], context=dict(ctx))
            res = {"ajustados": len([x for x in cambios if not x.get("sin_cambio")]), "cambios": cambios, "errores": errores}
            with lock, aj_con() as c:
                c.execute("UPDATE ajustes SET estado=?, revisado_por=?, revisado=?, resultado=?, lineas=? WHERE id=?",
                          ("aplicado" if not errores else "con_errores", u, time.time(), json.dumps(res, ensure_ascii=False),
                           json.dumps([dict(orig.get(l["product_id"], {}), final=l["cant"]) for l in ls], ensure_ascii=False), aid))
            f = getattr(app.state, "aviso_tienda", None)
            if f:
                try:
                    f(r["ubic"], f"✅ Almacén ha regularizado tu ajuste de stock #{aid} ({res['ajustados']} artículo(s) cambiados).")
                except Exception:
                    pass
            return res
        return guard(run)

    @app.post("/api/inv/ajustes/{aid}/rechazar")
    async def aj_rechazar(aid: int, request: Request):
        u = current_user(request)
        if not aj_valida(u):
            raise HTTPException(403, "Lo revisa almacén")
        b = await request.json()
        with lock, aj_con() as c:
            r = c.execute("SELECT * FROM ajustes WHERE id=?", (aid,)).fetchone()
            if not r or r["estado"] != "enviado":
                raise HTTPException(400, "Ese ajuste ya no está pendiente")
            c.execute("UPDATE ajustes SET estado='rechazado', revisado_por=?, revisado=?, motivo=? WHERE id=?", (u, time.time(), (b.get("motivo") or "")[:300], aid))
        f = getattr(app.state, "aviso_tienda", None)
        if f:
            try:
                f(r["ubic"], f"↩️ Almacén no ha aplicado tu ajuste de stock #{aid}: {(b.get('motivo') or 'sin motivo')[:200]}")
            except Exception:
                pass
        return {"ok": True}
