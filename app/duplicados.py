"""Artículos duplicados: fichas de Odoo que son el mismo artículo (mismo código de barras, mismo nombre o nombre muy
parecido). Se revisan a mano (administrador y almacén) y con «Juntar» la ficha buena se queda con el stock, los códigos de
barras y los proveedores de la otra, que se archiva. «No es duplicado» lo quita de la lista para siempre.
Regla: predomina la ficha con referencia de Folder (7 o 9 cifras); el precio de venta es el suyo y, si está a cero, el de la otra.
"""
import json
import re
import sqlite3
import threading
import time
import unicodedata

from fastapi import Request, HTTPException

T = [1, 2, 3, 4, 5]
HORA_NOCHE = "20:30"   # al cierre de las tiendas: así ningún TPV abierto tiene la ficha cargada
STOP = {"DE", "LA", "EL", "CON", "SIN", "PARA", "Y", "EN", "A", "P", "UD", "UDS", "MM", "CM", "G", "GR", "COLOR", "COLORES",
        "UNID", "UNIDADES", "CAJA", "PACK", "BLISTER", "SURTIDO"}
SYN = {"BOLIG": "BOLIGRAFO", "BOLI": "BOLIGRAFO", "ROTUL": "ROTULADOR", "CARP": "CARPETA", "ROLLER": "BOLIGRAFO", "NEGR": "NEGRO",
       "NEG": "NEGRO", "AZU": "AZUL", "RETR": "RETRACTIL", "RETRACT": "RETRACTIL", "CART": "CARTUCHO", "IJ": "", "COLG": "COLGANTE"}


def _sin_acentos(s):
    return "".join(c for c in unicodedata.normalize("NFD", s or "") if unicodedata.category(c) != "Mn").upper()


def _nombre(s):
    return re.sub(r"[^A-Z0-9]", "", re.sub(r"^\[[^\]]*\]\s*", "", _sin_acentos(s)))


def _tokens(s):
    s = re.sub(r"(\d),(\d)", r"\1.\2", re.sub(r"^\[[^\]]*\]\s*", "", _sin_acentos(s)))
    out = []
    for w in re.split(r"[^A-Z0-9.]+", s):
        w = SYN.get(w.rstrip("."), w.rstrip("."))
        if w and w not in STOP and w not in out:
            out.append(w)
    return out


def es_folder(code):
    return bool(re.fullmatch(r"\d{7}|\d{9}", (code or "").strip()))


def setup(app, *, odoo, current_user, guard, data_dir, es_admin, modulos_de, nombre_usuario):
    cache_f = data_dir / "duplicados.json"
    db = data_dir / "duplicados.db"
    estado = {"calculando": False, "error": ""}
    lock = threading.Lock()

    def con():
        c = sqlite3.connect(db)
        c.row_factory = sqlite3.Row
        c.execute("CREATE TABLE IF NOT EXISTS dec (clave TEXT PRIMARY KEY, estado TEXT, usuario TEXT, cuando REAL, nota TEXT)")
        c.execute("""CREATE TABLE IF NOT EXISTS cola (quita INTEGER PRIMARY KEY, queda INTEGER, nombre TEXT, usuario TEXT, cuando REAL,
                     estado TEXT DEFAULT 'programado', resultado TEXT, hecho REAL)""")
        return c

    def puede(u):
        return es_admin(u) or "articulos" in modulos_de(u)

    def clave(a, b):
        return "-".join(str(x) for x in sorted([int(a), int(b)]))

    # ---------- buscar los pares ----------
    def leer_todo():
        prods, off = [], 0
        while True:
            r = odoo.call("product.product", "search_read", T, domain=[("active", "=", True)],
                          fields=["default_code", "name", "barcode", "qty_available", "list_price", "standard_price"],
                          offset=off, limit=5000, order="id")
            prods += r
            if len(r) < 5000:
                break
            off += 5000
        bcs, off = [], 0
        while True:
            r = odoo.call("product.barcode", "search_read", T, domain=[], fields=["name", "product_id"], offset=off, limit=10000, order="id")
            bcs += r
            if len(r) < 10000:
                break
            off += 10000
        return prods, bcs

    def calcular():
        try:
            prods, bcs = leer_todo()
            by = {p["id"]: p for p in prods}
            extra = {}
            for b in bcs:
                if b.get("product_id") and b["product_id"][0] in by:
                    extra.setdefault(b["product_id"][0], set()).add((b["name"] or "").strip())
            pares = {}

            def add(tipo, a, b, sim=1.0):
                if a == b:
                    return
                k = clave(a, b)
                if k not in pares or ["barras", "nombre", "parecido"].index(tipo) < ["barras", "nombre", "parecido"].index(pares[k]["tipo"]):
                    pares[k] = {"tipo": tipo, "a": min(a, b), "b": max(a, b), "sim": round(sim, 2)}
            # 1) mismo código de barras
            cb = {}
            for p in prods:
                for c in ({(p.get("barcode") or "").strip()} | extra.get(p["id"], set())):
                    if len(c) >= 6:
                        cb.setdefault(c, set()).add(p["id"])
            for ids in cb.values():
                ids = sorted(ids)
                for i in range(len(ids)):
                    for j in range(i + 1, len(ids)):
                        add("barras", ids[i], ids[j])
            # 2) mismo nombre
            nm = {}
            for p in prods:
                k = _nombre(p["name"])
                if len(k) >= 6:
                    nm.setdefault(k, []).append(p["id"])
            for ids in nm.values():
                if 1 < len(ids) <= 12:
                    for i in range(len(ids)):
                        for j in range(i + 1, len(ids)):
                            add("nombre", ids[i], ids[j])
            # 3) muy parecidos (solo artículos con stock)
            S = [p for p in prods if p.get("qty_available")]
            TK = [(p, _tokens(p["name"])) for p in S]
            idx = {}
            for i, (p, t) in enumerate(TK):
                for w in t:
                    if len(w) >= 4 or re.search(r"\d", w):
                        idx.setdefault(w, []).append(i)
            for i, (p, t) in enumerate(TK):
                cand = {}
                for w in t:
                    l = idx.get(w)
                    if not l or len(l) > 60:
                        continue
                    for j in l:
                        if j > i:
                            cand[j] = cand.get(j, 0) + 1
                for j, c in cand.items():
                    if c < 3:
                        continue
                    q, t2 = TK[j]
                    inter = len(set(t) & set(t2))
                    jac = inter / len(set(t) | set(t2))
                    nums = lambda x: ",".join(sorted(w for w in x if re.search(r"\d", w)))
                    if jac >= 0.6 and nums(t) == nums(t2) and p["name"] != q["name"]:
                        add("parecido", p["id"], q["id"], jac)
            out = []
            for v in pares.values():
                A, B = by[v["a"]], by[v["b"]]
                v["fichas"] = [{"id": X["id"], "ref": (X.get("default_code") or "").strip(), "nombre": X["name"], "stock": X.get("qty_available") or 0,
                                "precio": X.get("list_price") or 0, "coste": X.get("standard_price") or 0,
                                "barras": sorted(({(X.get("barcode") or "").strip()} | extra.get(X["id"], set())) - {""})} for X in (A, B)]
                out.append(v)
            cache_f.write_text(json.dumps({"calculado": time.time(), "pares": out}))
            estado["error"] = ""
        except Exception as e:
            estado["error"] = str(e)[:300]
        finally:
            estado["calculando"] = False

    def lanzar():
        with lock:
            if estado["calculando"]:
                return
            estado["calculando"] = True
        threading.Thread(target=calcular, daemon=True).start()

    def sugerida(f):
        a, b = f
        fa, fb = es_folder(a["ref"]), es_folder(b["ref"])
        if fa != fb:
            return a["id"] if fa else b["id"]
        if bool(a["ref"]) != bool(b["ref"]):
            return a["id"] if a["ref"] else b["id"]
        return a["id"] if (a["stock"] or 0) >= (b["stock"] or 0) else b["id"]

    @app.get("/api/duplicados")
    def lista(request: Request):
        u = current_user(request)
        if not puede(u):
            raise HTTPException(403, "No tienes permiso para esto")
        d = json.loads(cache_f.read_text()) if cache_f.exists() else None
        if not d and not estado["calculando"]:
            lanzar()
        with con() as c:
            hechos = {r["clave"]: dict(r) for r in c.execute("SELECT * FROM dec")}
            cola = [dict(r) for r in c.execute("SELECT * FROM cola WHERE estado='programado' OR hecho>? ORDER BY cuando DESC", (time.time() - 3 * 86400,))]
        prog = {x["quita"] for x in cola if x["estado"] == "programado"}
        # fichas que ya se juntaron en otra (archivadas): fuera de todos los pares
        fuera = set(prog)
        for k, h in hechos.items():
            if h["estado"] == "juntado":
                m = re.search(r"queda (\d+)", h.get("nota") or "")
                if m:
                    fuera |= {int(x) for x in k.split("-")} - {int(m.group(1))}
        pares = []
        for p in (d or {}).get("pares", []):
            if clave(p["a"], p["b"]) in hechos or p["a"] in fuera or p["b"] in fuera:
                continue
            p["sugerida"] = sugerida(p["fichas"])
            pares.append(p)
        orden = {"barras": 0, "nombre": 1, "parecido": 2}
        # grupos: todas las fichas que son el mismo artículo juntas en una tarjeta (no un par por cada combinación)
        padre = {}

        def raiz(x):
            while padre.setdefault(x, x) != x:
                padre[x] = padre[padre[x]]
                x = padre[x]
            return x
        for p in pares:
            if p["tipo"] != "parecido":
                padre[raiz(p["a"])] = raiz(p["b"])
        gr = {}
        for p in pares:
            if p["tipo"] == "parecido" and (p["a"] not in padre or p["b"] not in padre or raiz(p["a"]) != raiz(p["b"])):
                key = "p" + clave(p["a"], p["b"])
            elif p["tipo"] == "parecido":
                continue
            else:
                key = raiz(p["a"])
            g = gr.setdefault(key, {"tipo": p["tipo"], "sim": p["sim"], "fichas": {}, "pares": []})
            if orden[p["tipo"]] < orden[g["tipo"]]:
                g["tipo"] = p["tipo"]
            for f in p["fichas"]:
                g["fichas"][f["id"]] = f
            g["pares"].append([p["a"], p["b"]])
        grupos = []
        for g in gr.values():
            fs = sorted(g["fichas"].values(), key=lambda f: (not es_folder(f["ref"]), not f["ref"], -(f["stock"] or 0), f["id"]))
            g["fichas"] = fs
            g["sugerida"] = fs[0]["id"]
            grupos.append(g)
        grupos.sort(key=lambda g: (orden[g["tipo"]], -(1 if all(f["stock"] for f in g["fichas"]) else 0), -(1 if any(f["stock"] for f in g["fichas"]) else 0)))
        pares.sort(key=lambda p: (orden[p["tipo"]], -(1 if all(f["stock"] for f in p["fichas"]) else 0), -(1 if any(f["stock"] for f in p["fichas"]) else 0)))
        n_hechos = sum(1 for h in hechos.values() if h["estado"] == "juntado")
        return {"calculado": (d or {}).get("calculado"), "calculando": estado["calculando"], "error": estado["error"], "pares": pares, "grupos": grupos,
                "juntados": n_hechos, "no_son": sum(1 for h in hechos.values() if h["estado"] == "no_es"), "cola": cola, "hora_noche": HORA_NOCHE}

    @app.post("/api/duplicados/recalcular")
    def recalcular(request: Request):
        u = current_user(request)
        if not puede(u):
            raise HTTPException(403, "No tienes permiso para esto")
        lanzar()
        return {"ok": True}

    @app.post("/api/duplicados/no_es")
    async def no_es(request: Request):
        u = current_user(request)
        if not puede(u):
            raise HTTPException(403, "No tienes permiso para esto")
        b = await request.json()
        ps = b.get("pares") or [[b["a"], b["b"]]]
        with con() as c:
            for a, bb in ps:
                c.execute("INSERT OR REPLACE INTO dec VALUES (?,?,?,?,?)", (clave(a, bb), "no_es", u, time.time(), ""))
        return {"ok": True}

    def juntar_fichas(K, D, u):
        """La ficha D pasa stock, códigos de barras, precio y proveedores a K y se archiva."""
        k, d = odoo.call("product.product", "read", T, ids=[K, D], fields=["name", "default_code", "barcode", "list_price", "product_tmpl_id", "active"])
        if k["id"] != K:
            k, d = d, k
        if not d["active"]:
            raise HTTPException(400, "Esa ficha ya está archivada (recarga la lista)")
        # nada abierto con la ficha que se archiva
        if odoo.call("stock.move", "search_count", T, domain=[("product_id", "=", D), ("state", "not in", ["done", "cancel", "draft"])]):
            raise HTTPException(400, "La ficha que se quita tiene movimientos de stock sin terminar (reposiciones, albaranes…). Termínalos antes.")
        pol = odoo.search_read("purchase.order.line", [("product_id", "=", D), ("order_id.state", "in", ["draft", "sent", "to approve", "purchase"])],
                               ["product_qty", "qty_received", "order_id"], T)
        abiertas = [l["order_id"][1] for l in pol if (l["qty_received"] or 0) < (l["product_qty"] or 0)]
        if abiertas:
            raise HTTPException(400, f"La ficha que se quita está en pedidos de compra abiertos ({', '.join(sorted(set(abiertas))[:4])}). Cámbiala o recíbelos antes.")
        sol = odoo.search_read("sale.order.line", [("product_id", "=", D), ("order_id.state", "in", ["draft", "sent", "sale"])],
                               ["product_uom_qty", "qty_delivered", "order_id"], T)
        abiertas = [l["order_id"][1] for l in sol if (l["qty_delivered"] or 0) < (l["product_uom_qty"] or 0)]
        if abiertas:
            raise HTTPException(400, f"La ficha que se quita está en pedidos de venta sin servir ({', '.join(sorted(set(abiertas))[:4])}).")
        # stock, ubicación por ubicación
        movido = 0
        for q in odoo.search_read("stock.quant", [("product_id", "=", D), ("location_id.usage", "=", "internal"), ("quantity", "!=", 0)],
                                  ["location_id", "quantity", "company_id"], T):
            c = [q["company_id"][0]]
            kq = odoo.search_read("stock.quant", [("product_id", "=", K), ("location_id", "=", q["location_id"][0])], ["quantity"], c, limit=1)
            if kq:
                kid = kq[0]["id"]
                odoo.call("stock.quant", "write", c, ids=[kid], vals={"inventory_quantity": (kq[0]["quantity"] or 0) + q["quantity"]})
            else:
                kid = odoo.call("stock.quant", "create", c, vals_list=[{"product_id": K, "location_id": q["location_id"][0], "inventory_quantity": q["quantity"]}])
                kid = kid[0] if isinstance(kid, list) else kid
            odoo.call("stock.quant", "write", c, ids=[q["id"]], vals={"inventory_quantity": 0})
            odoo.call("stock.quant", "action_apply_inventory", c, ids=[q["id"], kid])
            movido += q["quantity"]
        # códigos de barras
        bd = odoo.search_read("product.barcode", [("product_id", "=", D)], ["name"], T)
        bk = {x["name"] for x in odoo.search_read("product.barcode", [("product_id", "=", K)], ["name"], T)}
        # En este Odoo el «barcode» de la ficha sale de la lista product.barcode:
        # se mueven las líneas (eso ya quita el código de la ficha vieja) y no se escribe barcode=False.
        for x in bd:
            if x["name"] not in bk:
                odoo.call("product.barcode", "write", T, ids=[x["id"]], vals={"product_id": K, "product_tmpl_id": k["product_tmpl_id"][0], "sequence": 10})
        if d.get("barcode") and not bd:
            try:
                odoo.call("product.product", "write", T, ids=[D], vals={"barcode": False})
            except Exception:
                pass
        if not k.get("barcode") and d.get("barcode"):
            try:
                odoo.call("product.product", "write", T, ids=[K], vals={"barcode": d["barcode"]})
            except Exception:
                pass
        # precio: el de la buena; si está a cero, el de la otra
        if not (k.get("list_price") or 0) and (d.get("list_price") or 0):
            odoo.call("product.product", "write", T, ids=[K], vals={"list_price": d["list_price"]})
        # proveedores que la buena no tiene
        tiene = {s["partner_id"][0] for s in odoo.search_read("product.supplierinfo", [("product_tmpl_id", "=", k["product_tmpl_id"][0])], ["partner_id"], T)}
        for s in odoo.search_read("product.supplierinfo", [("product_tmpl_id", "=", d["product_tmpl_id"][0])],
                                  ["partner_id", "price", "product_code", "company_id", "min_qty"], T):
            if s["partner_id"][0] in tiene:
                continue
            try:
                odoo.call("product.supplierinfo", "create", T, vals_list=[{"product_tmpl_id": k["product_tmpl_id"][0], "partner_id": s["partner_id"][0],
                                                                          "price": s["price"], "product_code": s.get("product_code") or False,
                                                                          "company_id": s["company_id"][0] if s.get("company_id") else False,
                                                                          "min_qty": s.get("min_qty") or 0}])
            except Exception:
                pass
        quien = nombre_usuario(u)
        try:
            odoo.call("product.product", "message_post", T, ids=[D], body=f"Ficha duplicada archivada desde el panel por {quien}. Artículo bueno: "
                      f"[{k.get('default_code') or ''}] {k['name']}. Su stock ({movido:g}), códigos de barras y proveedores se han pasado allí.")
        except Exception:
            pass
        odoo.call("product.product", "write", T, ids=[D], vals={"active": False})
        with con() as c:
            c.execute("INSERT OR REPLACE INTO dec VALUES (?,?,?,?,?)", (clave(K, D), "juntado", u, time.time(), f"queda {K}"))
        return {"ok": True, "movido": movido}

    @app.post("/api/duplicados/juntar")
    async def juntar(request: Request):
        """{queda, quita}: la ficha «quita» pasa todo a «queda» y se archiva."""
        u = current_user(request)
        if not puede(u):
            raise HTTPException(403, "No tienes permiso para esto")
        b = await request.json()
        K, D = int(b.get("queda") or 0), int(b.get("quita") or 0)
        if not K or not D or K == D:
            raise HTTPException(400, "Elige qué ficha se queda")

        return guard(lambda: juntar_fichas(K, D, u))

    # ---------- eliminar por la noche (al cierre de las tiendas) ----------
    @app.post("/api/duplicados/eliminar")
    async def eliminar(request: Request):
        """{queda, quita}: programa para esta noche juntar «quita» en «queda» y borrarla de Odoo (si Odoo no deja borrarla porque tiene historial, se queda archivada)."""
        u = current_user(request)
        if not puede(u):
            raise HTTPException(403, "No tienes permiso para esto")
        b = await request.json()
        K, D = int(b.get("queda") or 0), int(b.get("quita") or 0)
        if not K or not D or K == D:
            raise HTTPException(400, "Elige qué ficha se queda")
        with lock, con() as c:
            c.execute("INSERT OR REPLACE INTO cola (quita, queda, nombre, usuario, cuando, estado) VALUES (?,?,?,?,?, 'programado')",
                      (D, K, (b.get("nombre") or "")[:200], u, time.time()))
        return {"ok": True, "hora": HORA_NOCHE}

    @app.post("/api/duplicados/eliminar/cancelar")
    async def eliminar_cancelar(request: Request):
        u = current_user(request)
        if not puede(u):
            raise HTTPException(403, "No tienes permiso para esto")
        b = await request.json()
        with lock, con() as c:
            c.execute("DELETE FROM cola WHERE quita=? AND estado='programado'", (int(b.get("quita") or 0),))
        return {"ok": True}

    def procesar_cola():
        with con() as c:
            pend = [dict(r) for r in c.execute("SELECT * FROM cola WHERE estado='programado'")]
        for x in pend:
            K, D = x["queda"], x["quita"]
            try:
                ex = odoo.call("product.product", "search_read", T, domain=[("id", "=", D), ("active", "in", [True, False])], fields=["active", "product_tmpl_id"])
                if ex and ex[0]["active"]:
                    juntar_fichas(K, D, x["usuario"])
                tmpl = ex[0]["product_tmpl_id"][0] if ex else None
                res = "juntada y archivada"
                if ex:
                    try:   # borrar del todo; Odoo no deja si tiene ventas, compras o movimientos
                        otras = odoo.call("product.product", "search_count", T, domain=[("product_tmpl_id", "=", tmpl), ("id", "!=", D), ("active", "in", [True, False])])
                        if otras:
                            odoo.call("product.product", "unlink", T, ids=[D])
                        else:
                            odoo.call("product.template", "unlink", T, ids=[tmpl])
                        res = "juntada y eliminada de Odoo"
                    except Exception as e:
                        res = "juntada y archivada (Odoo no deja borrarla porque tiene historial de ventas o movimientos)"
                else:
                    res = "ya no existía"
                est = "hecho"
            except HTTPException as e:
                res, est = str(e.detail)[:300], "error"
            except Exception as e:
                res, est = str(e)[:300], "error"
            with lock, con() as c:
                c.execute("UPDATE cola SET estado=?, resultado=?, hecho=? WHERE quita=?", (est, res, time.time(), D))
            print("[duplicados] noche", D, "->", K, res, flush=True)

    def bucle_noche():
        from zoneinfo import ZoneInfo
        import datetime as _dt
        ultimo = None
        while True:
            time.sleep(60)
            try:
                ahora = _dt.datetime.now(ZoneInfo("Europe/Madrid"))
                if ahora.strftime("%H:%M") >= HORA_NOCHE and ultimo != ahora.date():
                    ultimo = ahora.date()
                    procesar_cola()
                    # y se vuelve a buscar cada noche, por si han aparecido duplicados nuevos
                    if not estado["calculando"]:
                        lanzar()
            except Exception as e:
                print("[duplicados] noche", e, flush=True)
    threading.Thread(target=bucle_noche, daemon=True).start()
