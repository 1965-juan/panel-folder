"""Cruce de facturas INGRAF ↔ e-Factura del Grupo Gimeno (portal miacceso.e-factura.net de SERES).

El panel entra solo al portal con el usuario y la clave que el administrador guarda en Ajustes (se guardan en el NAS,
nunca se devuelven al navegador), lee el «Listado de facturas enviadas» del último año y lo cruza con las facturas
de INGRAF en Odoo a las empresas del grupo. Resultado: lo que nos debe el grupo y por qué está parado cada euro.

Bloques: no subida · rechazada · pendiente de conformidad · en trámite · conforme para pagar.
Las rechazadas (y los borradores sin ORD) quedan en una bandeja «por subsanar» hasta que el portal las da por buenas.
Se actualiza cada mañana y con el botón «Actualizar desde el portal».
"""
import base64
import datetime as dt
import json
import os
import re
import sqlite3
import threading
import time
from html import escape
from html.parser import HTMLParser
from urllib.parse import urlencode

try:
    from zoneinfo import ZoneInfo
    _MAD = ZoneInfo("Europe/Madrid")
except Exception:   # sin datos de zonas horarias en el servidor: hora de invierno
    _MAD = dt.timezone(dt.timedelta(hours=1))

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse

URL = "https://miacceso.e-factura.net"
ACCESO = "/jsp/GGIMENO/acceso.jsp?psiLang=1&ServerPropertiesFile=gimeno.properties"   # entrada propia del Grupo Gimeno (no la genérica de SERES)
INGRAF = 5
BLOQUES = [("no_subida", "No subidas al portal"), ("rechazada", "Rechazadas"), ("pendiente", "Pendientes de conformidad"),
           ("tramite", "En trámite"), ("conforme", "Conformes para pagar")]
ESTADO_BLOQUE = {"a pagar": "conforme", "contabilizada": "conforme", "pagada": "conforme", "en trámite": "tramite", "digitalizada": "tramite",
                 "pendiente de conformidad": "pendiente", "rechazada": "rechazada"}
ORDEN = {"conforme": 4, "tramite": 3, "pendiente": 2, "otro": 1, "rechazada": 0}
_lock = threading.Lock()


class _Html(HTMLParser):
    """Saca de una página del portal: formularios (campos) y filas de tablas (texto de celdas + onclicks)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.forms, self.cur, self.rows, self.row, self.cell, self.inputs = {}, None, [], None, None, {}

    def handle_starttag(self, tag, a):
        a = dict(a)
        if tag == "form":
            self.cur = a.get("name") or f"f{len(self.forms)}"
            self.forms[self.cur] = {"action": a.get("action") or "", "campos": {}}
        elif tag in ("input", "select", "textarea") and a.get("name"):
            t = (a.get("type") or "").lower()
            if t in ("checkbox", "radio") and "checked" not in a:
                return
            if t in ("submit", "button", "image", "reset"):
                return
            if self.cur:
                self.forms[self.cur]["campos"].setdefault(a["name"], a.get("value") or "")
            self.inputs.setdefault(a["name"], a.get("value") or "")
        if tag == "tr":
            self.row = {"celdas": [], "js": []}
        elif tag in ("td", "th") and self.row is not None:
            self.cell = []
        if self.row is not None:
            for k in ("onclick", "href"):
                if a.get(k) and "(" in a[k]:
                    self.row["js"].append(a[k])

    def handle_endtag(self, tag):
        if tag == "form":
            self.cur = None
        elif tag in ("td", "th") and self.row is not None and self.cell is not None:
            self.row["celdas"].append(re.sub(r"\s+", " ", "".join(self.cell)).strip())
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None

    def handle_data(self, d):
        if self.cell is not None:
            self.cell.append(d)


def _pagina(html):
    p = _Html()
    p.feed(html)
    return p


def _num(s):
    s = (s or "").replace(".", "").replace(",", ".").replace("€", "").strip()
    try:
        return float(s)
    except ValueError:
        return 0.0


def _norm(n):
    return re.sub(r"\s+", "", (n or "")).upper()


class Portal:
    def __init__(self, usuario, clave):
        self.u, self.k = usuario, clave
        self.c = httpx.Client(base_url=URL, follow_redirects=True, timeout=90,
                              headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"})
        self.key = ""
        self.diag = ""
        self.ult_url = ""

    def _post(self, url, datos):
        # como el navegador: formulario en windows-1252 (la codificación del portal) y con la página de origen
        cuerpo = urlencode(datos, encoding="cp1252", errors="xmlcharrefreplace")
        r = self.c.post(url, content=cuerpo, headers={"Content-Type": "application/x-www-form-urlencoded", "Origin": URL,
                                                      "Referer": self.ult_url or URL + ACCESO})
        r.raise_for_status()
        self.ult_url = str(r.url)
        p = _pagina(r.text)
        k = p.inputs.get("RANDOM_KEY")
        if k:
            self.key = k
        if "Acción no permitida" in r.text or "Accion no permitida" in r.text:
            raise RuntimeError("El portal ha respondido «Acción no permitida»")
        return r.text, p

    def entrar(self):
        r = self.c.get(ACCESO)
        self.ult_url = str(r.url)
        f = _pagina(r.text).forms.get("login", {"campos": {}})["campos"]
        if f.get("PUNTO_ACCESO") != "GGIMENO_EF":
            raise RuntimeError("La página de entrada del portal de Gimeno ha cambiado: avisa para revisarlo")
        ua = self.c.headers["User-Agent"]
        dispo = {"codeName": "Mozilla", "name": "Netscape", "version": ua.split("/", 1)[1], "cookiesEnabled": True, "language": "es-ES",
                 "online": True, "platform": "MacIntel", "userAgent": ua}   # lo que rellena el navegador antes de entrar
        f.update({"usuario": self.u, "clave": self.k, "my_lang": f.get("my_lang") or "1", "cifAlta": "", "accessTypeParam": "Estandar",
                  "dispoConectado": base64.b64encode(json.dumps(dispo, separators=(",", ":")).encode()).decode()})
        f.pop("rememberMe", None)
        html, p = self._post("/servlet/SLoginNew", f)
        if "Usuario conectado" not in html:
            aviso = re.sub(r"\s+", " ", " ".join(re.findall(r"alert\(\s*['\"]([^'\"]{5,160})", html)))[:200]
            tit = re.sub(r"\s+", " ", (re.search(r"<title>(.*?)</title>", html, re.S | re.I) or [None, ""])[1]).strip()[:80]
            txt = re.sub(r"\s+", " ", re.sub(r"<script.*?</script>|<style.*?</style>|<[^>]+>", " ", html, flags=re.S | re.I)).strip()
            self.diag = f"url={self.ult_url} · título={tit} · texto={txt[:400]}"
            raise RuntimeError("No he podido entrar al portal" + (f" (el portal dice: {aviso})" if aviso else "") + ": revisa el usuario y la contraseña en Ajustes")
        return p

    def listado(self, desde, hasta):
        """Todas las facturas enviadas con fecha de emisión entre desde y hasta (dd-mm-aaaa)."""
        self._post("/servlet/SUsrEnt", {"pSection": "2", "buscarPor": "S", "pPage": "5", "pMode": "0", "RANDOM_KEY": self.key})
        html, p = self._post("/servlet/SMain", {"RS_FACT_IN_DATE_Begin": desde, "RS_FACT_IN_DATE_End": hasta,
                                                "ParJSP.ViewListFacts$BuscarPor$EnviadasValor": "S", "pSection": "2", "pPage": "5", "pMode": "295",
                                                "buscarPor": "S", "pCampo": "FACTDATE", "pOrden": "desc", "buscarIdFiltro": "0", "RANDOM_KEY": self.key})
        filas, vistos, n = [], set(), 1
        while True:
            for r in p.rows:
                c = r["celdas"]
                if len(c) < 12 or not re.search(r"\d{2}-\d{2}-\d{4}", " ".join(c)):
                    continue
                pid = next((m.group(1) for j in r["js"] for m in [re.search(r"detailFactura\(\s*'(\d+)'", j)] if m), "")
                clave = pid or "|".join(c[3:11])
                if clave in vistos:
                    continue
                vistos.add(clave)
                filas.append({"id": pid, "estado": c[3], "numero": c[4], "receptor": c[6], "nif": c[7], "tipo": c[8], "importe": _num(c[9]),
                              "fecha": c[10], "vence": c[11] if len(c) > 11 else ""})
            n += 1
            if f"irPagina({n})" not in html or n > 120:
                break
            lf = dict(p.forms.get("lfact", {"campos": {}})["campos"])
            lf.update({"pSection": "2", "pPage": "5", "pMode": "0", "paginadorPaginaActual": str(n), "RANDOM_KEY": self.key})
            for k in ("reprocesar", "factnames", "estado"):
                lf.pop(k, None)
            html, p = self._post("/servlet/SUsrEnt", lf)
        return filas

    def motivo(self, pid):
        try:
            r = self.c.post(f"/servlet/SMain?pMode=402&pPage=5&pSection=2&idFact={pid}")
            j = r.json()
            return re.sub(r"^\d+=", "", j.get("resultInfo") or "").strip() if j.get("callResponseReceived") == "OK" else ""
        except Exception:
            return ""

    def salir(self):
        try:
            self.c.post("/servlet/SMain", data={"pPage": "2", "pMode": "20", "pSection": "-1", "RANDOM_KEY": self.key})
        except Exception:
            pass
        self.c.close()


def setup(app, data_dir, odoo, current_user, guard, es_admin, gimeno_ids, modulos_de, plantilla_msg, nombre_usuario):
    cfg_f = os.path.join(data_dir, "cruce_gimeno.json")
    res_f = os.path.join(data_dir, "cruce_gimeno_ultimo.json")
    db_f = os.path.join(data_dir, "cruce_gimeno.db")
    EST = {"corriendo": False, "error": "", "fase": "", "inicio": 0}

    def con():
        c = sqlite3.connect(db_f, timeout=20)
        c.row_factory = sqlite3.Row
        c.executescript("""
        CREATE TABLE IF NOT EXISTS cruces (fecha TEXT PRIMARY KEY, total REAL, n INTEGER, parado REAL, bloques TEXT);
        CREATE TABLE IF NOT EXISTS rech (numero TEXT PRIMARY KEY, move_id INTEGER, cliente TEXT, importe REAL, motivo TEXT, portal_id TEXT,
            primera TEXT, ultima TEXT, gestion TEXT, nota TEXT, usuario TEXT, cuando TEXT, resuelta TEXT);
        CREATE TABLE IF NOT EXISTS rech_log (numero TEXT, fecha TEXT, tipo TEXT, quien TEXT, para TEXT, asunto TEXT, texto TEXT, correo_id TEXT);
        """)
        try:
            c.execute("ALTER TABLE rech ADD COLUMN visto TEXT")   # cuándo se miró la última respuesta del cliente
        except sqlite3.OperationalError:
            pass
        if not c.execute("SELECT 1 FROM cruces").fetchone():   # el último cruce que se hizo a mano
            c.execute("INSERT INTO cruces VALUES ('2026-10-16 00:00', 20231.76, 40, 8436.68, '{}')")
        return c

    with con() as _c:   # quitar la prueba de envío del 08/12 (no fue al cliente)
        if _c.execute("DELETE FROM rech_log WHERE numero='S1/2026/00148' AND asunto LIKE 'PRUEBA Factura%'").rowcount:
            _c.execute("UPDATE rech SET gestion='pendiente' WHERE numero='S1/2026/00148'")

    def cfg():
        try:
            return json.load(open(cfg_f))
        except Exception:
            return {}

    def puede(u):
        return es_admin(u) or "facturacion" in (modulos_de(u) or [])

    def odoo_facturas(desde):
        gim = sorted(gimeno_ids([INGRAF]))
        if not gim:
            raise RuntimeError("No encuentro en Odoo los clientes del Grupo Gimeno")
        campos = ["name", "invoice_date", "invoice_date_due", "partner_id", "amount_total_signed", "amount_residual_signed", "ref", "payment_state", "move_type", "state"]
        base = [("company_id", "=", INGRAF), ("move_type", "in", ["out_invoice", "out_refund"]), ("partner_id.commercial_partner_id", "in", gim)]
        fac = odoo.search_read("account.move", base + [("state", "=", "posted"), "|", ("invoice_date", ">=", desde), ("amount_residual", "!=", 0)], campos, [INGRAF], limit=3000)
        borr = odoo.search_read("account.move", base + [("state", "=", "draft")], campos, [INGRAF], limit=500)
        return fac, borr

    def cruzar(fac, portal):
        por_num = {}
        for r in portal:
            por_num.setdefault(_norm(r["numero"]), []).append(r)
        bloques = {k: [] for k, _ in BLOQUES}
        cobradas, usados = 0, set()
        for f in fac:
            filas = por_num.get(_norm(f["name"]), [])
            usados.add(_norm(f["name"]))
            pend = f["amount_residual_signed"] or 0
            if abs(pend) < 0.005:
                cobradas += 1
                continue
            if not filas:
                b, est, fila = "no_subida", "", None
            else:
                fila = max(filas, key=lambda r: ORDEN.get(ESTADO_BLOQUE.get(r["estado"].lower(), "otro"), 1))
                est = fila["estado"]
                b = ESTADO_BLOQUE.get(est.lower(), "tramite")
            bloques[b].append({"move_id": f["id"], "numero": f["name"], "cliente": f["partner_id"][1] if f["partner_id"] else "", "fecha": f["invoice_date"],
                               "vence": f["invoice_date_due"], "total": f["amount_total_signed"], "pendiente": pend, "ord": f.get("ref") or "",
                               "estado_portal": est, "portal_id": fila["id"] if fila else "", "abono": f["move_type"] == "out_refund"})
        solo_portal = [r for r in portal if _norm(r["numero"]) not in usados]
        return bloques, cobradas, solo_portal

    def proceso():
        if EST["corriendo"]:
            return
        EST.update({"corriendo": True, "error": "", "fase": "Entrando al portal", "inicio": time.time()})
        po = None
        try:
            c = cfg()
            if not c.get("usuario") or not c.get("clave"):
                raise RuntimeError("Falta poner el usuario y la contraseña del portal en Ajustes")
            hoy = dt.date.today()
            desde = hoy - dt.timedelta(days=364)
            po = Portal(c["usuario"], c["clave"])
            po.entrar()
            EST["fase"] = "Leyendo el listado de facturas enviadas"
            portal = po.listado(desde.strftime("%d-%m-%Y"), hoy.strftime("%d-%m-%Y"))
            EST["fase"] = "Leyendo Odoo"
            fac, borr = odoo_facturas(desde.isoformat())
            EST["fase"] = "Cruzando"
            bloques, cobradas, solo_portal = cruzar(fac, portal)
            for x in bloques["rechazada"]:
                x["motivo"] = po.motivo(x["portal_id"]) if x["portal_id"] else ""
            tot = {k: round(sum(x["pendiente"] for x in v), 2) for k, v in bloques.items()}
            total = round(sum(tot.values()), 2)
            parado = round(tot["no_subida"] + tot["rechazada"] + tot["pendiente"], 2)
            n = sum(len(v) for v in bloques.values())
            ahora = time.strftime("%Y-%m-%d %H:%M")
            res = {"fecha": ahora, "desde": desde.isoformat(), "bloques": bloques, "totales": tot, "total": total, "parado": parado, "n": n,
                   "cobradas": cobradas, "solo_portal": solo_portal, "n_portal": len(portal)}
            json.dump(res, open(res_f, "w"), ensure_ascii=False)
            with _lock, con() as db:
                db.execute("INSERT OR REPLACE INTO cruces VALUES (?,?,?,?,?)", (ahora, total, n, parado, json.dumps(tot)))
                actuales = {x["numero"] for x in bloques["rechazada"]}
                for x in bloques["rechazada"]:
                    ya = db.execute("SELECT gestion FROM rech WHERE numero=?", (x["numero"],)).fetchone()
                    if ya:
                        db.execute("UPDATE rech SET motivo=COALESCE(NULLIF(?, ''), motivo), importe=?, ultima=?, portal_id=?, "
                                   "gestion=CASE WHEN gestion='resuelta' THEN 'pendiente' ELSE gestion END, resuelta=NULL WHERE numero=?",
                                   (x["motivo"], x["pendiente"], ahora, x["portal_id"], x["numero"]))
                    else:
                        db.execute("INSERT INTO rech VALUES (?,?,?,?,?,?,?,?, 'pendiente', '', '', '', NULL)",
                                   (x["numero"], x["move_id"], x["cliente"], x["pendiente"], x["motivo"], x["portal_id"], ahora, ahora))
                for r in db.execute("SELECT numero FROM rech WHERE gestion != 'resuelta'").fetchall():
                    if r["numero"] not in actuales:
                        db.execute("UPDATE rech SET gestion='resuelta', resuelta=? WHERE numero=?", (ahora, r["numero"]))
            EST["fase"] = "Hecho"
        except Exception as e:
            EST["error"] = str(e)[:300]
            EST["fase"] = "Error"
            EST["diag"] = (po.diag if po else "")[:600]
        finally:
            if po:
                po.salir()
            EST["corriendo"] = False

    def bucle():
        time.sleep(120)
        while True:
            try:
                ult = (json.load(open(res_f)).get("fecha") or "") if os.path.exists(res_f) else ""
                ahora = dt.datetime.now()
                if cfg().get("usuario") and ahora.hour >= 7 and ult[:10] != ahora.strftime("%Y-%m-%d"):
                    proceso()
            except Exception:
                pass
            time.sleep(1800)
    threading.Thread(target=bucle, daemon=True).start()

    def sin_ord():
        try:
            _, borr = odoo_facturas(dt.date.today().isoformat())
        except Exception:
            return []
        return [{"move_id": b["id"], "cliente": b["partner_id"][1] if b["partner_id"] else "", "total": b["amount_total_signed"], "ref": b.get("ref") or ""}
                for b in borr if not (b.get("ref") or "").strip() or re.fullmatch(r"S\d{4,}", (b.get("ref") or "").strip(), re.I)]

    def entregas(mids):
        """move_id → punto de entrega en corto («FACSA VALL DUXO · Vall d'Uixó»): el de la factura o, si no tiene, el del pedido."""
        out = {}
        if not mids:
            return out
        try:
            mv = odoo.search_read("account.move", [("id", "in", list(mids))], ["partner_id", "partner_shipping_id", "invoice_origin"], [INGRAF])
            falta = {}
            for m in mv:
                sh, pa = m.get("partner_shipping_id"), m.get("partner_id")
                if sh and pa and sh[0] != pa[0]:
                    out[m["id"]] = sh[0]
                elif m.get("invoice_origin"):
                    falta.setdefault(m["invoice_origin"].split(",")[0].strip(), []).append(m["id"])
            if falta:
                for s in odoo.search_read("sale.order", [("name", "in", list(falta))], ["name", "partner_id", "partner_shipping_id"], [INGRAF]):
                    if s.get("partner_shipping_id") and s["partner_shipping_id"][0] != s["partner_id"][0]:
                        for mid in falta.get(s["name"], []):
                            out[mid] = s["partner_shipping_id"][0]
            ps = {p["id"]: p for p in odoo.search_read("res.partner", [("id", "in", list(set(out.values())))], ["name", "city"], [INGRAF])}
            for mid, pid in list(out.items()):
                p = ps.get(pid) or {}
                nom, ci = (p.get("name") or "").strip(), (p.get("city") or "").strip()
                out[mid] = nom + (f" · {ci}" if ci and ci.lower()[:5] not in nom.lower() else "")
        except Exception as ex:
            print("[cruce] entregas:", ex, flush=True)
        return out

    @app.get("/api/cruce")
    def api_cruce(request: Request):
        u = current_user(request)
        if not puede(u):
            raise HTTPException(403, "No tienes permiso para esto")

        def run():
            res = json.load(open(res_f)) if os.path.exists(res_f) else None
            with _lock, con() as db:
                hist = [dict(r) for r in db.execute("SELECT fecha, total, n, parado FROM cruces ORDER BY fecha DESC LIMIT 30")]
                rech = [dict(r) for r in db.execute("SELECT * FROM rech WHERE gestion != 'resuelta' OR resuelta >= ? ORDER BY primera",
                                                     ((dt.date.today() - dt.timedelta(days=30)).isoformat(),))]
                for x in rech:
                    x["log"] = [dict(r) for r in db.execute("SELECT fecha, tipo, quien, para, asunto, texto, correo_id FROM rech_log WHERE numero=? AND tipo != 'reenvio' ORDER BY fecha",
                                                             (x["numero"],))]
            # líneas de la factura y ORD, para no tener que abrirla
            abiertas = [x for x in rech if x["gestion"] != "resuelta" and x.get("move_id")]
            if abiertas:
                try:
                    mids = [x["move_id"] for x in abiertas]
                    cab = {m["id"]: m for m in odoo.search_read("account.move", [("id", "in", mids)], ["ref", "invoice_date", "amount_untaxed", "amount_total", "invoice_origin"], [INGRAF])}
                    lin = {}
                    for l in odoo.search_read("account.move.line", [("move_id", "in", mids), ("display_type", "=", "product")],
                                              ["move_id", "name", "quantity", "price_unit", "discount", "price_subtotal"], [INGRAF], limit=1000, order="sequence, id"):
                        lin.setdefault(l["move_id"][0], []).append({"nombre": l["name"], "cant": l["quantity"], "precio": l["price_unit"], "dto": l["discount"], "subtotal": l["price_subtotal"]})
                    for x in abiertas:
                        c = cab.get(x["move_id"], {})
                        x.update({"ord": c.get("ref") or "", "fecha_fac": c.get("invoice_date") or "", "base": c.get("amount_untaxed"), "total_fac": c.get("amount_total"),
                                  "pedido": c.get("invoice_origin") or "", "lineas": lin.get(x["move_id"], [])})
                except Exception:
                    pass
            with _lock, con() as db:
                reenvios = {}
                for r in db.execute("SELECT numero, fecha, quien, para FROM rech_log WHERE tipo='reenvio' ORDER BY fecha"):
                    reenvios[r["numero"]] = {"fecha": r["fecha"], "quien": r["quien"], "para": r["para"], "desde": "panel"}
            if res:   # último envío de cada factura parada: lo enviado desde Odoo (mensajes al cliente) o reenviado desde el panel
                parados = [x for k in ("no_subida", "rechazada") for x in res["bloques"][k]]
                ids = [x["move_id"] for x in parados]
                ult = {}
                try:
                    for m in odoo.search_read("mail.message", [("model", "=", "account.move"), ("res_id", "in", ids), ("message_type", "in", ["email", "comment", "email_outgoing"]),
                                                              ("subtype_id.internal", "=", False)], ["res_id", "date"], [INGRAF], limit=2000):
                        loc = dt.datetime.fromisoformat(m["date"]).replace(tzinfo=dt.timezone.utc).astimezone(_MAD).strftime("%Y-%m-%d %H:%M")   # Odoo guarda en UTC
                        if loc > ult.get(m["res_id"], ""):
                            ult[m["res_id"]] = loc
                except Exception:
                    pass
                for x in parados:
                    p = reenvios.get(x["numero"])
                    o = ult.get(x["move_id"], "")
                    x["ultimo_envio"] = p if p and p["fecha"] >= o else ({"fecha": o, "desde": "odoo"} if o else None)
            # punto de entrega de cada factura (FACSA Nules, Vall d'Uixó…), para saber de quién es sin abrirla
            so_ = sin_ord()
            todas = [x for x in rech if x.get("move_id")] + [b for b in so_]
            if res:
                todas += [x for k in res.get("bloques", {}) for x in res["bloques"][k] if isinstance(x, dict) and x.get("move_id")]
            ent = entregas({x["move_id"] for x in todas})
            for x in todas:
                x["entrega"] = ent.get(x["move_id"], "")
            c = cfg()
            return {"resultado": res, "historial": hist, "rechazadas": rech, "sin_ord": so_, "estado": EST,
                    "configurado": bool(c.get("usuario") and c.get("clave")), "usuario_portal": c.get("usuario", ""), "admin": es_admin(u)}
        return guard(run)

    @app.post("/api/cruce/actualizar")
    def api_actualizar(request: Request):
        u = current_user(request)
        if not puede(u):
            raise HTTPException(403, "No tienes permiso para esto")
        if not EST["corriendo"]:
            threading.Thread(target=proceso, daemon=True).start()
            time.sleep(0.3)
        return {"ok": True, "estado": EST}

    @app.post("/api/cruce/config")
    async def api_config(request: Request):
        """Usuario y contraseña del portal (solo administrador). La contraseña no se devuelve nunca."""
        u = current_user(request)
        if not es_admin(u):
            raise HTTPException(403, "Solo el administrador")
        b = await request.json()
        c = cfg()
        if b.get("usuario"):
            c["usuario"] = b["usuario"].strip()
        if b.get("clave"):
            c["clave"] = b["clave"]
        with open(cfg_f, "w") as f:
            json.dump(c, f)
        try:
            os.chmod(cfg_f, 0o600)
        except Exception:
            pass
        return {"ok": True, "configurado": bool(c.get("usuario") and c.get("clave"))}

    @app.post("/api/cruce/rech/{numero:path}")
    async def api_rech(request: Request, numero: str):
        """Marca cómo va una rechazada: pendiente / corregida / reenviada, con nota."""
        if numero.endswith("/escribir"):   # el nº lleva barras (S1/2026/00148): esta ruta se come la de enviar el correo
            return await api_rech_escribir(request, numero[: -len("/escribir")])
        u = current_user(request)
        if not puede(u):
            raise HTTPException(403, "No tienes permiso para esto")
        b = await request.json()
        g = b.get("gestion")
        if g not in ("pendiente", "corregida", "reenviada"):
            raise HTTPException(400, "Estado no válido")
        with _lock, con() as db:
            if not db.execute("SELECT 1 FROM rech WHERE numero=?", (numero,)).fetchone():
                raise HTTPException(404, "No está en la lista de rechazadas")
            db.execute("UPDATE rech SET gestion=?, nota=?, usuario=?, cuando=? WHERE numero=?",
                       (g, (b.get("nota") or "")[:500], u, time.strftime("%Y-%m-%d %H:%M"), numero))
        return {"ok": True}

    # ---------- ver la factura y escribir al cliente para subsanar ----------
    def etiqueta(numero):
        return f"[Subsanación {numero}]"

    @app.get("/api/cruce/factura/{move_id}/pdf")
    def api_factura_pdf(request: Request, move_id: int):
        """PDF de la factura (el último PDF que tiene adjunto en Odoo), para verla dentro del panel."""
        u = current_user(request)
        if not puede(u):
            raise HTTPException(403, "No tienes permiso para esto")
        from fastapi.responses import Response

        def run():
            a = odoo.search_read("ir.attachment", [("res_model", "=", "account.move"), ("res_id", "=", move_id), ("mimetype", "=", "application/pdf")],
                                 ["name", "datas"], [INGRAF], limit=1, order="id desc")
            if not a or not a[0].get("datas"):   # sin PDF guardado en Odoo: el panel abre el informe de Odoo en otra pestaña
                raise HTTPException(404, "sin_pdf")
            return Response(base64.b64decode(a[0]["datas"]), media_type="application/pdf",
                            headers={"Content-Disposition": f'inline; filename="{(a[0]["name"] or "factura.pdf").replace(chr(34), "")}"'})
        return guard(run)

    @app.get("/api/cruce/rech/{numero:path}/correo")
    def api_rech_correo(request: Request, numero: str):
        """Borrador del email al cliente: el contacto de la factura (si no tiene email, el de la empresa), asunto con la etiqueta y texto propuesto."""
        u = current_user(request)
        if not puede(u):
            raise HTTPException(403, "No tienes permiso para esto")

        def run():
            with _lock, con() as db:
                x = db.execute("SELECT * FROM rech WHERE numero=?", (numero,)).fetchone()
            if not x:
                raise HTTPException(404, "No está en la lista de rechazadas")
            mv = odoo.search_read("account.move", [("id", "=", x["move_id"])], ["partner_id", "partner_shipping_id", "ref", "invoice_date", "amount_total"], [INGRAF])
            para, contacto, contactos = "", x["cliente"], []
            plataforma = lambda e: "nealis.com" in (e or "").lower() and "factura" in (e or "").lower()   # buzón de facturas del grupo, no es una persona
            if mv and mv[0]["partner_id"]:
                # el contacto es la dirección de entrega de la factura (la delegación: FACSA Nules, Vall d'Uixó…)
                pid = (mv[0].get("partner_shipping_id") or mv[0]["partner_id"])[0]
                p = odoo.search_read("res.partner", [("id", "=", pid)], ["email", "commercial_partner_id", "display_name"], [INGRAF])[0]
                contacto = p["display_name"]
                cp = p["commercial_partner_id"][0]
                todos = odoo.search_read("res.partner", ["|", ("id", "=", cp), ("parent_id", "=", cp), ("email", "!=", False)], ["display_name", "email"], [INGRAF], limit=60)
                contactos = [{"nombre": t["display_name"], "email": t["email"]} for t in todos if not plataforma(t["email"])]
                if p.get("email") and not plataforma(p["email"]):
                    para = p["email"]
                else:   # si el motivo nombra al comprador (p. ej. «ACLÁRENLO CON EL COMPRADOR (ERODRIGUE…»), su contacto
                    pista = (x["motivo"] or "").lower()
                    para = next((t["email"] for t in contactos if len(t["email"].split("@")[0]) >= 5 and t["email"].split("@")[0].lower()[:8] in pista), "")
            # quien pidió (el punto de entrega o la persona que mandó el pedido por correo): de primeras
            try:
                from .quienpide import emails_pedido
                org = odoo.search_read("account.move", [("id", "=", x["move_id"])], ["invoice_origin"], [INGRAF])[0].get("invoice_origin") or ""
                sids = [s["id"] for s in odoo.search_read("sale.order", [("name", "in", [n.strip() for n in org.split(",") if n.strip()])], ["id"], [INGRAF])] if org else []
                doms = sorted({t["email"].split("@")[-1].strip().lower() for t in contactos if "@" in (t["email"] or "")})
                qp = emails_pedido(__import__("pathlib").Path(data_dir), odoo, sids[:5], doms) if sids else []
                if qp:
                    ya = {q["email"] for q in qp}
                    contactos = [{"nombre": f"👤 {q['nombre']} ({q['cargo']})", "email": q["email"]} for q in qp] + [t for t in contactos if (t["email"] or "").lower() not in ya]
                    if not para:
                        para = qp[0]["email"]
            except Exception as ex:
                print("[cruce] quien pide:", ex, flush=True)
            ref = (mv[0].get("ref") or "") if mv else ""
            eur = f"{x['importe']:,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")
            texto = (f"Hola,\n\nEl Grupo Gimeno nos ha rechazado en su plataforma la factura {numero}"
                     f"{' (pedido ' + ref + ')' if ref else ''} de {eur}, con este motivo:\n\n«{x['motivo'] or 'sin motivo indicado'}»\n\n"
                     f"Necesitamos saber qué ha pasado con {'esa ORD' if ref else 'ese pedido'} y cómo debemos proceder.\n\n"
                     "Os adjuntamos la factura rechazada. Muchas gracias.\n\nUn saludo,")
            return {"para": para, "contacto": contacto, "contactos": contactos, "asunto": f"Factura {numero} rechazada por el Grupo Gimeno {etiqueta(numero)}", "texto": texto}
        return guard(run)

    @app.post("/api/cruce/rech/{numero:path}/escribir")
    async def api_rech_escribir(request: Request, numero: str):
        """Envía el email al cliente con la factura adjunta y lo deja anotado (en el panel y en la factura de Odoo)."""
        u = current_user(request)
        if not puede(u):
            raise HTTPException(403, "No tienes permiso para esto")
        b = await request.json()

        def run():
            with _lock, con() as db:
                x = db.execute("SELECT * FROM rech WHERE numero=?", (numero,)).fetchone()
            if not x:
                raise HTTPException(404, "No está en la lista de rechazadas")
            para = ",".join(e.strip() for e in re.split(r"[;,\s]+", b.get("para") or "") if e.strip())
            if not para or not all(re.fullmatch(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}", e) for e in para.split(",")):
                raise HTTPException(400, "Pon un email válido")
            texto = (b.get("texto") or "").strip()
            if len(texto) < 10:
                raise HTTPException(400, "Escribe el mensaje")
            asunto = (b.get("asunto") or "").strip() or f"Factura {numero}"
            if etiqueta(numero) not in asunto:   # la etiqueta es la que permite reconocer la respuesta
                asunto += " " + etiqueta(numero)
            cuerpo = "".join(f"<p>{escape(p).replace(chr(10), '<br>')}</p>" for p in texto.split("\n\n"))
            html = f"""<div style="font-family:Arial,Helvetica,sans-serif;color:#1f1b2e;font-size:15px;line-height:1.5;max-width:640px">{cuerpo}
<p><b>INGRAF Castellón · Folder Castellón</b><br><span style="color:#6b6778;font-size:13px">info@foldercastellon.es · Tel. 964 27 04 31 · www.foldercastellon.com</span></p></div>"""
            ev = {"email_to": para, "subject": asunto, "body_html": html, "email_from": "Folder Castellón <info@foldercastellon.es>",
                  "reply_to": "info@foldercastellon.es", "recipient_ids": [(6, 0, [])]}
            odoo.call("mail.template", "send_mail", [INGRAF], ids=[plantilla_msg("factura", INGRAF)], res_id=x["move_id"], force_send=True, email_values=ev)
            quien = nombre_usuario(u)
            try:
                odoo.call("account.move", "message_post", [INGRAF], ids=[x["move_id"]], message_type="comment", subtype_xmlid="mail.mt_note",
                          body=f"Rechazada por el Grupo Gimeno. Email al cliente ({escape(para)}) desde el panel por {escape(quien)} para subsanarla.")
            except Exception:
                pass
            ahora = time.strftime("%Y-%m-%d %H:%M")
            with _lock, con() as db:
                db.execute("INSERT INTO rech_log VALUES (?,?,?,?,?,?,?,?)", (numero, ahora, "enviado", quien, para, asunto, texto, ""))
                db.execute("UPDATE rech SET gestion='escrito', usuario=?, cuando=? WHERE numero=? AND gestion != 'resuelta'", (quien, ahora, numero))
            return {"ok": True, "para": para}
        return guard(run)

    @app.post("/api/cruce/reenviar/{move_id}")
    def api_reenviar(request: Request, move_id: int):
        """Vuelve a enviar la factura (con su PDF) al correo de facturas del cliente y apunta la fecha del reenvío."""
        u = current_user(request)
        if not puede(u):
            raise HTTPException(403, "No tienes permiso para esto")

        def run():
            mv = odoo.search_read("account.move", [("id", "=", move_id), ("company_id", "=", INGRAF), ("state", "=", "posted")],
                                  ["name", "partner_id", "ref", "amount_total"], [INGRAF])
            if not mv:
                raise HTTPException(404, "Factura no encontrada")
            mv = mv[0]
            if mv["partner_id"][0] not in gimeno_ids([INGRAF]) and \
                    odoo.search_read("res.partner", [("id", "=", mv["partner_id"][0])], ["commercial_partner_id"], [INGRAF])[0]["commercial_partner_id"][0] not in gimeno_ids([INGRAF]):
                raise HTTPException(400, "Esta factura no es de un cliente del Grupo Gimeno")
            ref = (mv.get("ref") or "").strip()
            if not ref or re.fullmatch(r"S\d{4,}", ref, re.I):
                raise HTTPException(400, "La factura no lleva la ORD del cliente: el grupo la rechazaría. Ponla en Odoo (Referencia del cliente) antes de reenviarla.")
            cp = odoo.search_read("res.partner", [("id", "=", mv["partner_id"][0])], ["commercial_partner_id", "email"], [INGRAF])[0]
            para = cp.get("email") or ""
            if not para:
                c2 = odoo.search_read("res.partner", [("id", "=", cp["commercial_partner_id"][0])], ["email"], [INGRAF])
                para = (c2[0].get("email") or "") if c2 else ""
            if not para:
                raise HTTPException(400, "El cliente no tiene email de facturas en su ficha de Odoo")
            html = (f"<p>Adjuntamos la factura <b>{escape(mv['name'])}</b> correspondiente al pedido <b>{escape(ref)}</b>.</p>"
                    "<p>Un saludo,<br><b>INGRAF Castellón</b></p>")
            ev = {"email_to": para, "subject": f"INGRAF CASTELLON - Factura {mv['name']} - Pedido {ref}", "body_html": html,
                  "email_from": "Folder Castellón <info@foldercastellon.es>", "reply_to": "info@foldercastellon.es", "recipient_ids": [(6, 0, [])]}
            odoo.call("mail.template", "send_mail", [INGRAF], ids=[plantilla_msg("factura", INGRAF)], res_id=move_id, force_send=True, email_values=ev)
            quien = nombre_usuario(u)
            try:
                odoo.call("account.move", "message_post", [INGRAF], ids=[move_id], message_type="comment", subtype_xmlid="mail.mt_note",
                          body=f"Factura reenviada a la plataforma del Grupo Gimeno ({escape(para)}) desde el panel por {escape(quien)}.")
            except Exception:
                pass
            ahora = time.strftime("%Y-%m-%d %H:%M")
            with _lock, con() as db:
                db.execute("INSERT INTO rech_log VALUES (?,?,?,?,?,?,?,?)", (mv["name"], ahora, "reenvio", quien, para, ev["subject"], "", ""))
            return {"ok": True, "para": para, "fecha": ahora}
        return guard(run)

    @app.get("/api/cruce/avisos")
    def api_avisos(request: Request):
        """Respuestas de clientes a subsanaciones que aún no se han mirado (para el aviso del panel). Ligero: no toca Odoo ni el portal."""
        u = current_user(request)
        if not puede(u):
            return {"respuestas": [], "abiertas": 0}
        with _lock, con() as db:
            rs = [dict(r) for r in db.execute("""SELECT r.numero, r.cliente, l.quien, l.fecha FROM rech r JOIN rech_log l ON l.numero=r.numero AND l.tipo='respuesta'
                                                 WHERE r.gestion='contestada' AND COALESCE(r.visto, '') < l.fecha ORDER BY l.fecha DESC""")]
            n = db.execute("SELECT COUNT(*) FROM rech WHERE gestion != 'resuelta'").fetchone()[0]
        vistos, out = set(), []
        for r in rs:
            if r["numero"] not in vistos:
                vistos.add(r["numero"])
                out.append(r)
        return {"respuestas": out, "abiertas": n}

    @app.post("/api/cruce/visto/{numero:path}")
    def api_visto(request: Request, numero: str):
        u = current_user(request)
        if not puede(u):
            raise HTTPException(403, "No tienes permiso para esto")
        with _lock, con() as db:
            db.execute("UPDATE rech SET visto=? WHERE numero=?", (time.strftime("%Y-%m-%d %H:%M"), numero))
        return {"ok": True}

    def respuesta(numero, de, nombre, asunto, texto, correo_id):
        """La llama Correo cuando entra un email con la etiqueta [Subsanación …]: lo apunta en la rechazada."""
        dom = (de or "").lower().rsplit("@", 1)[-1].strip("> ")
        if dom in ("foldercastellon.es", "foldercs.es", "foldercastellon.com", "industriagrafica.es", "regalosfolder.es",
                   "distripluslevante.es", "fermacastellon.es"):   # copias o pruebas nuestras: no es el cliente contestando
            return True
        with _lock, con() as db:
            if not db.execute("SELECT 1 FROM rech WHERE numero=?", (numero,)).fetchone():
                return False
            db.execute("INSERT INTO rech_log VALUES (?,?,?,?,?,?,?,?)",
                       (numero, time.strftime("%Y-%m-%d %H:%M"), "respuesta", nombre or de, de, asunto, (texto or "")[:6000], correo_id))
            db.execute("UPDATE rech SET gestion='contestada' WHERE numero=? AND gestion != 'resuelta'", (numero,))
        return True

    app.state.cruce_respuesta = respuesta
    app.state.cruce_etiqueta = re.compile(r"\[Subsanaci[oó]n\s+([A-Z0-9]+/\d{4}/\d+)\]", re.I)

    @app.get("/cruce/informe", response_class=HTMLResponse)
    def informe(request: Request, tipo: str = "resumen"):
        """Informe para imprimir o guardar en PDF: resumen, no_subidas o prevision."""
        u = current_user(request)
        if not puede(u):
            raise HTTPException(403, "No tienes permiso para esto")
        if not os.path.exists(res_f):
            raise HTTPException(404, "Aún no se ha hecho ningún cruce")
        r = json.load(open(res_f))
        eur = lambda v: f"{v:,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")
        fd = lambda s: "/".join(reversed((s or "")[:10].split("-"))) if s else ""
        tabla = lambda filas, cols: ("<table><tr>" + "".join(f"<th>{escape(c)}</th>" for c in cols) + "</tr>" +
                                     "".join("<tr>" + "".join(f"<td>{x}</td>" for x in f) + "</tr>" for f in filas) + "</table>")
        h = ""
        if tipo == "no_subidas":
            t = "Facturas que no han subido al portal"
            h = tabla([[escape(x["numero"]), escape(x["cliente"]), fd(x["fecha"]), escape(x["ord"] or "—"), eur(x["pendiente"])] for x in r["bloques"]["no_subida"]],
                      ["Factura", "Cliente", "Fecha", "ORD", "Pendiente"]) + f"<p class=t>Total: {eur(r['totales']['no_subida'])}</p>"
        elif tipo == "prevision":
            t = "Previsión de cobro por vencimientos (conformes y en trámite)"
            xs = sorted(r["bloques"]["conforme"] + r["bloques"]["tramite"], key=lambda x: x["vence"] or "9999")
            meses = {}
            for x in xs:
                meses[(x["vence"] or "sin fecha")[:7]] = meses.get((x["vence"] or "sin fecha")[:7], 0) + x["pendiente"]
            h = tabla([[k, eur(v)] for k, v in meses.items()], ["Mes de vencimiento", "Importe"]) + "<h3>Detalle</h3>" + \
                tabla([[escape(x["numero"]), escape(x["cliente"]), fd(x["vence"]), escape(x["estado_portal"]), eur(x["pendiente"])] for x in xs],
                      ["Factura", "Cliente", "Vence", "Estado portal", "Pendiente"])
        else:
            t = "Resumen de deuda del Grupo Gimeno"
            h = tabla([[escape(n), str(len(r["bloques"][k])), eur(r["totales"][k])] for k, n in BLOQUES] + [["<b>Total</b>", f"<b>{r['n']}</b>", f"<b>{eur(r['total'])}</b>"]],
                      ["Situación", "Facturas", "Importe"]) + f"<p class=t>Parado por gestión (no subidas + rechazadas + pendientes de conformidad): <b>{eur(r['parado'])}</b></p>"
            for k, n in BLOQUES:
                if r["bloques"][k]:
                    h += f"<h3>{escape(n)}</h3>" + tabla([[escape(x["numero"]), escape(x["cliente"]), fd(x["fecha"]), fd(x["vence"]), escape(x.get("motivo") or x["estado_portal"] or ""), eur(x["pendiente"])]
                                                         for x in r["bloques"][k]], ["Factura", "Cliente", "Fecha", "Vence", "Estado / motivo", "Pendiente"])
        return f"""<!doctype html><html lang=es><head><meta charset=utf-8><title>{escape(t)}</title><style>
body{{font-family:Arial,sans-serif;color:#1f1b2e;margin:28px;font-size:12px}}h1{{color:#3A1F73;font-size:20px;margin:0}}h3{{color:#3A1F73;margin:18px 0 6px}}
.sub{{color:#666;margin:4px 0 16px}}table{{border-collapse:collapse;width:100%}}th{{background:#3A1F73;color:#fff;text-align:left;padding:5px}}
td{{border-bottom:1px solid #ddd;padding:4px 5px}}td:last-child,th:last-child{{text-align:right}}.t{{font-size:14px;margin-top:10px}}
@media print{{.np{{display:none}}}}</style></head><body><button class=np onclick="print()" style="float:right;padding:8px 14px">🖨 Imprimir / Guardar PDF</button>
<h1>{escape(t)}</h1><div class=sub>INGRAF CASTELLÓN · cruce del {escape(r['fecha'])} con el portal e-Factura del Grupo Gimeno</div>{h}
<script>setTimeout(()=>print(),400)</script></body></html>"""
