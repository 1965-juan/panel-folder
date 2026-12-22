"""Cliente mínimo para la API JSON-2 de Odoo 19 (y datos de demostración)."""
import os
import re
import datetime as dt
import threading
import time
from collections import Counter, deque
import httpx
import contextvars

# usuario del panel que está haciendo la petición (lo pone un middleware): se apunta en Odoo al validar documentos
USUARIO = contextvars.ContextVar("panel_usuario", default=None)
TRAZAR = {"button_validate": "Albarán validado", "action_confirm": "Confirmado", "validate_panel_selection": "Validado (Panel AC)"}


class OdooError(Exception):
    pass


class Odoo:
    def __init__(self):
        self.url = os.environ.get("ODOO_URL", "").rstrip("/")
        self.db = os.environ.get("ODOO_DB", "")
        self.key = os.environ.get("ODOO_KEY", "")
        key_file = os.environ.get("ODOO_KEY_FILE")
        if not self.key and key_file and os.path.exists(key_file):
            import re
            m = re.findall(r"[0-9a-f]{40}", open(key_file, errors="ignore").read())
            self.key = m[0] if m else ""
        self.client = httpx.Client(timeout=40)
        # freno: si Odoo contesta 429 (demasiadas peticiones), el panel deja de llamar un rato para no empeorar el bloqueo
        self.pausa_hasta = 0
        self.ultimo_429 = 0
        self.n429 = 0
        self._lk = threading.Lock()
        self._ultima = 0.0
        self.MIN_ENTRE = float(os.environ.get("ODOO_MIN_ENTRE", "0.12"))   # como mucho ~8 peticiones por segundo
        self.hist = deque(maxlen=5000)   # (hora, "modelo.método") de las últimas peticiones

    def _antes(self, que):
        ahora = time.time()
        if ahora < self.pausa_hasta:
            raise OdooError(f"Odoo nos ha frenado por demasiadas peticiones (429). El panel no le pregunta nada hasta las "
                            f"{dt.datetime.fromtimestamp(self.pausa_hasta).strftime('%H:%M')}.")
        with self._lk:   # reparte las peticiones en el tiempo para no hacer ráfagas
            espera = self._ultima + self.MIN_ENTRE - time.time()
            if espera > 0:
                time.sleep(espera)
            self._ultima = time.time()
        self.hist.append((self._ultima, que))

    def _freno(self, r):
        if r.status_code == 429:
            self.n429 += 1
            self.ultimo_429 = time.time()
            self.pausa_hasta = time.time() + min(300 * self.n429, 1800)   # 5 min, 10, 15… hasta 30
            return True
        if r.status_code == 200:
            self.n429 = 0
        return False

    def estado(self):
        ahora = time.time()
        ult = [q for t, q in self.hist if ahora - t < 600]
        return {"pausado": ahora < self.pausa_hasta, "pausa_hasta": self.pausa_hasta, "ultimo_429": self.ultimo_429,
                "peticiones_1min": sum(1 for t, _ in self.hist if ahora - t < 60), "peticiones_10min": len(ult),
                "top_10min": Counter(ult).most_common(15)}

    def _servicios_entregados(self, so_ids, company_ids):
        """Antes de facturar: los servicios del pedido (instalación, configuración, licencias, conceptos de presupuesto…)
        se dan por entregados, para que entren en la factura junto con el material."""
        try:
            so_ids = [int(x) for x in so_ids or [] if x]
            if not so_ids:
                return
            ls = self.search_read("sale.order.line", [("order_id", "in", so_ids), ("qty_delivered_method", "=", "manual"),
                                                      ("display_type", "=", False), ("state", "=", "sale")],
                                  ["product_uom_qty", "qty_delivered"], company_ids)
            for l in ls:
                if (l.get("qty_delivered") or 0) < (l.get("product_uom_qty") or 0):
                    self.call("sale.order.line", "write", company_ids, ids=[l["id"]], vals={"qty_delivered": l["product_uom_qty"]})
        except Exception as e:
            print("[odoo] servicios entregados:", e, flush=True)

    GRUPO_GIMENO = ("nealis", "fobesa", "facsa", "fomento", "genera", "obremo", "inturex", "intelier", "aguas de benic", "gimeno")

    def _sin_ord_gimeno(self, move_ids, company_ids):
        """Las facturas a empresas del Grupo Gimeno sin ORD las rechazan todas: no se validan desde el panel."""
        try:
            ms = self.search_read("account.move", [("id", "in", [int(x) for x in move_ids or []]), ("move_type", "=", "out_invoice")],
                                  ["name", "ref", "partner_id", "commercial_partner_id"], company_ids)
        except Exception:
            return
        malas = []
        for m in ms:
            if re.search(r"ORD\s*\d{5,}|\b64\d{8}\b", m.get("ref") or "", re.I):
                continue
            cp = (m.get("commercial_partner_id") or m.get("partner_id") or [0, ""])
            p = self.search_read("res.partner", [("id", "=", cp[0])], ["name", "email", "category_id"], company_ids)
            if not p:
                continue
            nom = f"{p[0].get('name') or ''} {p[0].get('email') or ''}".lower()
            etiq = []
            if p[0].get("category_id"):
                etiq = [c["name"].lower() for c in self.search_read("res.partner.category", [("id", "in", p[0]["category_id"])], ["name"], company_ids)]
            if any(g in nom for g in self.GRUPO_GIMENO) or any("gimeno" in e for e in etiq):
                malas.append(f"{m.get('name') or 'borrador'} ({cp[1]})")
        if malas:
            raise OdooError("Falta la ORD en la referencia de la factura: " + ", ".join(malas)
                            + ". Las empresas del Grupo Gimeno / Nealis rechazan las facturas sin ORD. Pon la ORD y vuelve a validarla.")

    def call(self, model, method, company_ids=None, **params):
        if model == "account.move" and method == "action_post":
            self._sin_ord_gimeno(params.get("ids"), company_ids)
        if model == "sale.advance.payment.inv" and method == "create":
            v = (params.get("vals_list") or [{}])[0]
            ids = [i for c in (v.get("sale_order_ids") or []) if isinstance(c, (list, tuple)) and c and c[0] == 6 for i in c[2]]
            ids = ids or (params.get("context") or {}).get("active_ids") or []
            self._servicios_entregados(ids, company_ids)
        elif model == "sale.order" and method in ("_create_invoices", "action_create_invoice"):
            self._servicios_entregados(params.get("ids"), company_ids)
        self._antes(f"{model}.{method}")
        if company_ids:
            ctx = params.setdefault("context", {})
            ctx["allowed_company_ids"] = company_ids
        params.setdefault("context", {}).setdefault("lang", "es_ES")
        r = self.client.post(
            f"{self.url}/json/2/{model}/{method}",
            json=params,
            headers={
                "Authorization": f"bearer {self.key}",
                "X-Odoo-Database": self.db,
                "User-Agent": "PanelFolder/0.1",
            },
        )
        self._freno(r)
        if r.status_code != 200:
            try:
                msg = r.json().get("message") or r.text
            except Exception:
                msg = r.text
            raise OdooError(f"{model}.{method}: {r.status_code} {msg[:300]}")
        res = r.json()
        if method in TRAZAR:
            self._trazar(model, method, params.get("ids"), company_ids)
        if method in ("action_confirm", "button_validate", "validate_panel_selection"):
            self._comentarios_al_albaran(model, params.get("ids"), company_ids, res)
        return res

    def _comentarios_al_albaran(self, model, ids, company_ids=None, res=None):
        """Lo escrito en la línea del pedido (p. ej. la relación de médicos de un sello) sale también en el albarán:
        Odoo solo pone el nombre del artículo en el movimiento, así que se copia la descripción completa de la línea."""
        try:
            dom = None
            if model == "sale.order" and ids:
                dom = [("sale_line_id.order_id", "in", [int(i) for i in (ids if isinstance(ids, list) else [ids])])]
            elif model == "stock.picking" and ids:
                dom = [("picking_id", "in", [int(i) for i in (ids if isinstance(ids, list) else [ids])])]
            elif isinstance(res, dict) and res.get("picking_names"):
                dom = [("picking_id.name", "in", res["picking_names"])]
            if not dom:
                return
            mv = self.search_read("stock.move", dom + [("sale_line_id", "!=", False)], ["description_picking", "sale_line_id", "product_id"],
                                  company_ids=company_ids, limit=500)
            if not mv:
                return
            sl = {l["id"]: (l.get("name") or "") for l in self.search_read("sale.order.line", [("id", "in", list({m["sale_line_id"][0] for m in mv}))],
                                                                             ["name"], company_ids=company_ids)}
            for m in mv:
                txt = sl.get(m["sale_line_id"][0], "").strip()
                prod = (m.get("product_id") or [0, ""])[1] or ""
                if txt and txt != prod and "\n" in txt and (m.get("description_picking") or "").strip() != txt:
                    self.call("stock.move", "write", company_ids, ids=[m["id"]], vals={"description_picking": txt})
        except Exception as e:
            print("[albarán] comentarios de línea:", e, flush=True)

    def _trazar(self, model, method, ids, company_ids=None):
        """Deja escrito en el historial del documento en Odoo qué usuario del panel lo ha hecho."""
        u = USUARIO.get()
        if not u or not ids or model not in ("stock.picking", "sale.order", "purchase.order"):
            return
        ids = ids if isinstance(ids, list) else [ids]
        try:
            self.call(model, "message_post", company_ids, ids=[int(i) for i in ids if isinstance(i, int)][:50],
                      body=f"{TRAZAR[method]} desde el panel por: {u}", message_type="comment", subtype_xmlid="mail.mt_note")
        except Exception:
            pass

    def call_kw(self, model, method, args=None, kwargs=None, company_ids=None):
        """Llamada con argumentos por posición (para métodos propios de módulos, como los del Panel AC de Nextdoo)."""
        kwargs = dict(kwargs or {})
        ctx = kwargs.setdefault("context", {})
        ctx.setdefault("lang", "es_ES")
        if company_ids:
            ctx["allowed_company_ids"] = company_ids
        self._antes(f"{model}.{method}")
        r = self.client.post(f"{self.url}/jsonrpc", json={
            "jsonrpc": "2.0", "method": "call", "id": 1,
            "params": {"service": "object", "method": "execute_kw",
                       "args": [self.db, self.uid(), self.key, model, method, args or [], kwargs]}})
        if self._freno(r):
            raise OdooError(f"{model}.{method}: 429 demasiadas peticiones")
        j = r.json()
        if j.get("error"):
            d = j["error"].get("data") or {}
            raise OdooError(f"{model}.{method}: {d.get('message') or j['error'].get('message')}"[:400])
        if method in TRAZAR and args:
            self._trazar(model, method, args[0], company_ids)
        return j.get("result")

    def uid(self):
        if not getattr(self, "_uid", None):
            self._uid = int(os.environ.get("ODOO_UID", "0")) or None
            if not self._uid:
                try:
                    k = self.search_read("res.users.apikeys", [], ["user_id"], limit=1)
                    self._uid = k[0]["user_id"][0]
                except Exception:
                    self._uid = 6  # Dep. Ventas (Juan)
        return self._uid

    def search_read(self, model, domain, fields, company_ids=None, limit=None, order=None):
        p = {"domain": domain, "fields": fields}
        if limit:
            p["limit"] = limit
        if order:
            p["order"] = order
        return self.call(model, "search_read", company_ids, **p)


class DemoOdoo:
    """Datos inventados para probar el panel sin conexión a Odoo."""

    def __init__(self):
        locs = {"8": 6, "52": 0, "46": 3, "34": 2, "40": 0}
        L = lambda lid, pid, name, q, st, badge="Stock", vs="green": {
            "line_id": lid, "move_id": lid, "product_id": pid, "product_name": name, "product_code": name[1:8],
            "product_barcode": "", "qty_ordered": q, "qty_delivered": 0, "qty_pending": q, "stock_by_loc": dict(st),
            "visual_state": vs, "badge_label": badge, "badge_class": "", "prov_requested": badge == "Ped. prov.",
            "qty_on_order": 2 if badge == "Ped. prov." else 0, "pending_print_docs": False}
        self.ac = {
            "locations": [{"id": 8, "name": "Almacén Central", "code": "AC", "is_central": True, "read_only": False},
                          {"id": 52, "name": "IMPRENTA", "code": "IMPT", "is_central": False, "read_only": False},
                          {"id": 46, "name": "LOGIPAPER", "code": "VP", "is_central": False, "read_only": True},
                          {"id": 34, "name": "Tienda 1", "code": "T1", "is_central": False, "read_only": False},
                          {"id": 40, "name": "Tienda 2", "code": "T2", "is_central": False, "read_only": False}],
            "orders": [
                {"order_id": 4805, "order_name": "S02799", "partner_id": 1, "partner_name": "Servicios Ortopédicos Talón S.L.",
                 "has_payment_term": False, "date": "04 nov", "delivery_type": "entrega", "delivery_label": "Entrega a domicilio",
                 "payment_term_name": "", "albaran_authorized": False,
                 "lines": [L(10642, 100658, "[2010104] ETIQUETAS FOLDER ILC 70X30 100 HOJAS", 1, {k: 0 for k in locs}, "Ped. prov.", "purple")]},
                {"order_id": 4806, "order_name": "S02800", "partner_id": 2, "partner_name": "Gestoría Martí",
                 "has_payment_term": True, "date": "04 nov", "delivery_type": "recoge", "delivery_label": "Recoge en tienda",
                 "payment_term_name": "30 días", "albaran_authorized": True,
                 "lines": [L(10650, 11, "[115460101] Bolígrafo BIC Cristal azul", 20, {"8": 50, "52": 0, "46": 0, "34": 4, "40": 0}),
                           L(10651, 12, "[20829] Gorra Karola", 5, {"8": 2, "52": 0, "46": 0, "34": 0, "40": 0}, "Falta stock", "orange")]},
                {"order_id": 4807, "order_name": "S02801", "partner_id": 3, "partner_name": "Colegio La Salle",
                 "has_payment_term": True, "date": "03 nov", "delivery_type": "entrega", "delivery_label": "Entrega a domicilio",
                 "payment_term_name": "Contado", "albaran_authorized": True,
                 "lines": [L(10660, 11, "[115460101] Bolígrafo BIC Cristal azul", 100, {"8": 150, "52": 0, "46": 0, "34": 0, "40": 0})]},
            ],
            "reposicion": [{"picking_id": 29773, "picking_name": "AC/AC/00828", "store_name": "Tienda 1", "date": "04 nov",
                            "lines": [L(90001, 11, "[115460101] Bolígrafo BIC Cristal azul", 12, {"8": 150, "52": 0, "46": 0, "34": 4, "40": 0}),
                                      L(90002, 13, "[3301] Archivador AZ folio", 6, {"8": 0, "52": 0, "46": 0, "34": 0, "40": 3}, "Sin stock", "red")]}],
        }

    def call(self, model, method, company_ids=None, **params):
        if model in ("stock.move", "stock.picking", "account.move", "ir.attachment") and method in ("write", "action_post"):
            return True
        if method == "button_validate":
            return {"res_model": "stock.backorder.confirmation", "context": {}}
        if model == "stock.backorder.confirmation":
            return [1] if method == "create" else True
        if model == "ir.attachment" and method == "create":
            return [1]
        if method == "create":
            return self.call_kw(model, "create", [params.get("vals_list", [{}])[0]])
        if model == "sale.order.line" and method in ("unlink", "write"):
            for o in self.ac["orders"]:
                o["lines"] = [l for l in o["lines"] if l["line_id"] not in params.get("ids", [])]
        return True

    def call_kw(self, model, method, args=None, kwargs=None, company_ids=None):
        args = args or []
        if method == "get_panel_data":
            import copy
            return copy.deepcopy(self.ac)
        allines = [(o, l) for o in self.ac["orders"] for l in o["lines"]] + [(p, l) for p in self.ac["reposicion"] for l in p["lines"]]
        if method in ("update_order_line_qty", "update_reposicion_qty"):
            for _, l in allines:
                if l["line_id"] == args[0]:
                    l["qty_ordered"] = l["qty_pending"] = args[1]
            return True
        if method == "cancel_reposicion_move":
            for p in self.ac["reposicion"]:
                p["lines"] = [l for l in p["lines"] if l["move_id"] != args[0]]
            return True
        if method in ("validate_panel_selection", "validate_reposicion_selection"):
            key = "order_line_id" if method == "validate_panel_selection" else "move_id"
            for sel in args[0]:
                for o, l in allines:
                    if l["line_id"] == sel[key]:
                        q = sum(sel["transfers"].values())
                        l["qty_delivered"] += q
                        l["qty_pending"] = max(0, l["qty_ordered"] - l["qty_delivered"])
            for coll in ("orders", "reposicion"):
                for o in self.ac[coll]:
                    o["lines"] = [l for l in o["lines"] if l["qty_pending"] > 0]
                self.ac[coll] = [o for o in self.ac[coll] if o["lines"]]
            return {"picking_names": ["AC/OUT/00999"], "documents": [{"id": 1, "report_name": "stock.report_deliveryslip", "type": "albaran", "name": "AC/OUT/00999"}]}
        if method == "get_purchase_status":
            return {"po_lines": [{"po_id": 126, "po_name": "P00127", "partner_id": 7007, "partner_name": "FOLDER PAPELERIAS S.A.", "state": "draft",
                                  "state_label": "Borrador", "qty_ordered": 2, "qty_received": 0, "qty_pending": 2, "date_planned": "04 nov"}],
                    "total_on_order": 2, "demand_orders": 1, "demand_repos": 0, "demand_total": 1}
        if method == "get_supplier_info":
            return [{"partner_id": 7007, "partner_name": "FOLDER PAPELERIAS S.A.", "price": 4.71, "min_qty": 0, "currency_symbol": "€"},
                    {"partner_id": 7029, "partner_name": "APLI PAPER S.A.", "price": 4.71, "min_qty": 0, "currency_symbol": "€"}]
        if method == "ac_create_purchase_order":
            return {"po_name": "P00127", "is_new": False, "merged": True}
        if method == "create" and model == "sale.order.line":
            v = args[0]
            for o in self.ac["orders"]:
                if o["order_id"] == v["order_id"]:
                    o["lines"].append({"line_id": 20000 + len(o["lines"]), "product_id": v["product_id"], "product_name": "Artículo añadido",
                                       "product_code": "", "product_barcode": "", "qty_ordered": v["product_uom_qty"], "qty_delivered": 0,
                                       "qty_pending": v["product_uom_qty"], "stock_by_loc": {"8": 10}, "visual_state": "green",
                                       "badge_label": "Stock", "badge_class": "", "prov_requested": False, "qty_on_order": 0, "pending_print_docs": False})
            return 1
        return True

    companies = [
        {"id": 1, "name": "DISTRIPLUS Soluciones y Servicios S.L.U."},
        {"id": 2, "name": "LOGIPAPER CASTELLON S.L.U"},
        {"id": 3, "name": "INGRAF CASTELLON S.L.U"},
        {"id": 4, "name": "FERMASA 2025 S.L.U."},
    ]

    def search_read(self, model, domain, fields, company_ids=None, limit=None, order=None):
        rows = self._sr(model, domain, fields, company_ids, limit, order)
        hoy = dt.date.today().isoformat()
        for r in rows:   # rellena los campos que falten en los datos de ejemplo
            for f in fields or []:
                if f in r:
                    continue
                if f.endswith("_ids"):
                    r[f] = []
                elif f.endswith("_id"):
                    r[f] = False if f in ("backorder_id", "website_id", "lot_id", "purchase_line_id", "parent_id", "pos_order_id", "payment_term_id") else [r.get("id", 1), r.get("name") or r.get("display_name") or ""]
                elif "date" in f or f.startswith("fecha"):
                    r[f] = hoy + " 10:00:00"
                elif f in ("name", "display_name", "complete_name"):
                    r[f] = r.get("name") or r.get("display_name") or f"Registro {r.get('id', '')}"
                elif any(k in f for k in ("qty", "quantity", "amount", "price", "total", "residual")):
                    r[f] = 0
                else:
                    r[f] = False
        return rows

    def _sr(self, model, domain, fields, company_ids=None, limit=None, order=None):
        today = dt.date.today()
        d = lambda n: (today + dt.timedelta(days=n)).isoformat()
        clientes = ["Ayuntamiento de Borriol", "Colegio La Salle", "Gestoría Martí", "Facsa", "Clínica Dental Sol"]
        if model == "res.company":
            return self.companies
        if model == "stock.quant":
            pids = next((x[2] for x in domain if isinstance(x, (list, tuple)) and x[0] == "product_id"), [])
            loc = next((x[2] for x in domain if isinstance(x, (list, tuple)) and x[0] == "location_id"), 8)
            return [{"id": 700 + i, "product_id": [pid, "x"], "location_id": [loc, "Stock"], "quantity": [12, 3, 7][i % 3], "reserved_quantity": 0,
                     "inventory_quantity_set": False, "lot_id": False} for i, pid in enumerate(pids if isinstance(pids, list) else [pids])]
        if model == "res.partner":
            return [{"id": i + 1, "name": c, "display_name": c} for i, c in enumerate(clientes)]
        if model == "sale.order":
            rows = []
            for i in range(14):
                st = ["draft", "sent", "sale", "sale", "sale"][i % 5]
                rows.append({
                    "id": 100 + i, "name": f"S0{2780 + i}",
                    "partner_id": [i % 5 + 1, clientes[i % 5]],
                    "date_order": d(-i * 3) + " 10:00:00",
                    "validity_date": d(20 - i * 4),
                    "amount_total": round(80 + i * 37.5, 2), "state": st,
                    "delivery_status": ["pending", "partial", "full", "full", "pending"][i % 5] if st == "sale" else False,
                    "invoice_status": ["no", "to invoice", "to invoice", "invoiced", "no"][i % 5] if st == "sale" else "no",
                    "company_id": [1 + i % 3, self.companies[i % 3]["name"]],
                    "user_id": [2, "Dep. Ventas"], "client_order_ref": "", "website_id": [1, "Web"] if i % 4 == 1 else False,
                    "order_line": [1],
                })
            return rows
        if model == "account.move" and not any(isinstance(x, (list, tuple)) and (x[0] == "partner_id" or (x[0] == "state" and x[2] == "draft")) for x in domain):
            return [{
                "id": 500 + i, "name": f"FV/2026/0{900 + i}",
                "partner_id": [i % 5 + 1, clientes[i % 5]],
                "invoice_date": d(-i * 5), "invoice_date_due": d(30 - i * 5),
                "amount_total": round(120 + i * 44.1, 2), "amount_residual": round(120 + i * 44.1, 2),
                "payment_state": "not_paid", "state": "posted",
                "company_id": [1 + i % 3, self.companies[i % 3]["name"]],
                "invoice_origin": f"S0{2782 + i}",
            } for i in range(6)]
        if model == "sale.order.line":
            return [{"id": 1, "order_id": [101, "S02781"], "product_id": [1, "[115460101] Bolígrafo BIC Cristal azul"], "name": "Bolígrafo BIC Cristal azul",
                     "product_uom_qty": 50, "qty_delivered": 0, "qty_invoiced": 0, "price_unit": 0.32, "price_subtotal": 16.0}]
        if model == "crm.lead":
            return [{"id": 1, "contact_name": "Pilar Forés", "email_from": "pilar@example.com", "phone": "600000000",
                     "description": "lf_service : Regalos de empresa lf_message : Necesito 50 agendas con logo", "create_date": d(-3) + " 10:00:00",
                     "stage_id": [1, "New"], "user_id": False},
                    {"id": 2, "contact_name": "RichardDiers", "email_from": "x@spam.com", "description": "lf_message : earn $50,000 https://telegra.ph",
                     "create_date": d(-1) + " 10:00:00", "stage_id": [1, "New"], "user_id": False}]
        if model == "stock.picking":
            return [{"id": 29897, "name": "AC/IN/00133", "partner_id": [7007, "FOLDER PAPELERIAS S.A."], "origin": "P00127", "scheduled_date": d(-4) + " 10:00:00",
                     "backorder_id": [29896, "AC/IN/00132"], "company_id": [1, "DISTRIPLUS"], "purchase_id": [126, "P00127"], "move_ids": [1, 2],
                     "location_id": [1, "x"], "location_dest_id": [8, "AC/Stock"], "state": "assigned"},
                    {"id": 29900, "name": "AC/IN/00134", "partner_id": [7277, "DISTRISANTIAGO PAPELERIA S.L."], "origin": "P00135", "scheduled_date": d(1) + " 10:00:00",
                     "backorder_id": False, "company_id": [1, "DISTRIPLUS"], "purchase_id": [134, "P00135"], "move_ids": [3], "state": "assigned"}]
        if model == "stock.move":
            return [{"id": 1, "picking_id": [29897, "AC/IN/00133"], "product_id": [11, "[115460101] Bolígrafo BIC Cristal azul"], "product_uom_qty": 50, "quantity": 0, "purchase_line_id": False},
                    {"id": 2, "picking_id": [29897, "AC/IN/00133"], "product_id": [88167, "[1622452] BOLSA BURBUJA SAM Nº 14"], "product_uom_qty": 200, "quantity": 0, "purchase_line_id": False},
                    {"id": 3, "picking_id": [29900, "AC/IN/00134"], "product_id": [12, "[20829] Gorra Karola"], "product_uom_qty": 20, "quantity": 0, "purchase_line_id": False}]
        if model == "account.move" and any(x[0] == "state" and x[2] == "draft" for x in domain if isinstance(x, (list, tuple))):
            return [{"id": 9001, "partner_id": [7007, "FOLDER PAPELERIAS S.A."], "ref": "FV-26/11873", "invoice_date": d(-1), "invoice_date_due": d(59),
                     "amount_untaxed": 256.09, "amount_total": 309.87, "company_id": [1, "DISTRIPLUS"], "invoice_origin": "P00127", "extract_state": "done",
                     "create_date": d(0) + " 09:00:00", "move_type": "in_invoice", "invoice_line_ids": [71, 72]},
                    {"id": 9002, "partner_id": False, "ref": "", "invoice_date": False, "invoice_date_due": False, "amount_untaxed": 0, "amount_total": 0,
                     "company_id": [1, "DISTRIPLUS"], "invoice_origin": False, "extract_state": "waiting_extraction", "create_date": d(0) + " 09:05:00",
                     "move_type": "in_invoice", "invoice_line_ids": []},
                    {"id": 9003, "partner_id": [7500, "INMOBILIARIA LOCALES CS S.L."], "ref": "A-112", "invoice_date": d(-2), "invoice_date_due": d(5),
                     "amount_untaxed": 900, "amount_total": 1089, "company_id": [1, "DISTRIPLUS"], "invoice_origin": False, "extract_state": "done",
                     "create_date": d(0) + " 09:10:00", "move_type": "in_invoice", "invoice_line_ids": [73]}]
        if model == "account.move" and any(isinstance(x, (list, tuple)) and x[0] == "partner_id" for x in domain):
            return [{"id": 9003, "partner_id": [7500, "INMOBILIARIA LOCALES CS S.L."], "ref": "A-112", "invoice_date": d(-2), "amount_total": 1089,
                     "company_id": [1, "DISTRIPLUS"], "state": "draft"}]
        if model == "account.move.line":
            return [{"id": 71, "move_id": [9001, "x"], "product_id": [82715, "[1250101] ADHESIVO EN BARRA 10 GR. FOLDER"], "name": "", "quantity": 24, "price_unit": 0.25, "price_subtotal": 6, "purchase_line_id": [1281, "x"]},
                    {"id": 72, "move_id": [9001, "x"], "product_id": [114904, "[114860787] MARCADOR STABILO BOSS PASTEL (LILA)"], "name": "", "quantity": 12, "price_unit": 0.72, "price_subtotal": 8.64, "purchase_line_id": [1304, "x"]},
                    {"id": 73, "move_id": [9003, "x"], "product_id": False, "name": "Alquiler local Tienda 1 noviembre", "quantity": 1, "price_unit": 900, "price_subtotal": 900, "purchase_line_id": False}]
        if model == "purchase.order.line":
            return [{"id": 1281, "order_id": [126, "P00127"], "product_qty": 24, "qty_received": 24, "qty_invoiced": 0, "price_unit": 0.25},
                    {"id": 1304, "order_id": [126, "P00127"], "product_qty": 10, "qty_received": 10, "qty_invoiced": 0, "price_unit": 0.69}]
        if model in ("ir.attachment", "account.journal"):
            return [{"id": 1, "res_id": 9001}]
        if model == "res.partner" and fields and "vat" in fields:
            return [{"id": 7500, "display_name": "INMOBILIARIA LOCALES CS S.L.", "vat": "B12000000"}, {"id": 7007, "display_name": "FOLDER PAPELERIAS S.A.", "vat": "A84036391"}]
        if model == "sale.order" and domain and domain[0][0] == "id":
            return [{"id": 4806, "client_order_ref": "Recoge Marta Gil · 600123123", "note": ""}]
        if model == "product.product":
            return [{"id": 11, "default_code": "115460101", "name": "Bolígrafo BIC Cristal azul", "lst_price": 0.45, "product_tmpl_id": [21, "x"]},
                    {"id": 12, "default_code": "20829", "name": "Gorra Karola", "lst_price": 2.9, "product_tmpl_id": [22, "x"]}]
        if model == "product.pricelist.item":
            return [{"product_tmpl_id": [21, "x"], "product_id": False, "min_quantity": 50, "fixed_price": 0.32},
                    {"product_tmpl_id": [21, "x"], "product_id": False, "min_quantity": 500, "fixed_price": 0.27}]
        if model == "mail.message":
            return [{"id": 1, "date": d(-2) + " 09:12:00", "author_id": [2, "Dep. Ventas"], "body": "<p>Presupuesto creado</p>",
                     "subtype_id": [1, "Nota"], "tracking_value_ids": []}]
        return []


def pdf_de(contenido):
    """Odoo da la factura como PDF o como ZIP (PDF + XML de factura electrónica): devuelve el PDF."""
    if contenido.startswith(b"%PDF"):
        return contenido
    if contenido[:2] == b"PK":
        import io
        import zipfile
        with zipfile.ZipFile(io.BytesIO(contenido)) as z:
            for n in z.namelist():
                if n.lower().endswith(".pdf"):
                    return z.read(n)
    return None


def pdf_oficial(odoo, mid, cid):
    """Genera el PDF oficial de una factura publicada (como «Enviar» en Odoo, pero sin mandar email).
    Sin él, la descarga sale como «Factura proforma»."""
    try:
        m = odoo.search_read("account.move", [("id", "=", mid)], ["invoice_pdf_report_id", "state", "is_move_sent"], [cid])
        if not m or m[0]["state"] != "posted" or m[0].get("invoice_pdf_report_id"):
            return
        ctx = {"allowed_company_ids": [cid], "active_model": "account.move", "active_ids": [mid], "active_id": mid}
        w = odoo.call("account.move.send.wizard", "create", [cid], vals_list=[{"move_id": mid}], context=ctx)
        w = w[0] if isinstance(w, list) else w
        odoo.call("account.move.send.wizard", "write", [cid], ids=[w], context=ctx,
                  vals={"sending_methods": [], "sending_method_checkboxes": {"email": {"label": "by Email", "checked": False}}})
        d = odoo.search_read("account.move.send.wizard", [("id", "=", w)], ["sending_methods"], [cid])
        if d and d[0].get("sending_methods"):
            return   # por seguridad: nunca enviar email desde aquí
        odoo.call("account.move.send.wizard", "action_send_and_print", [cid], ids=[w], context=ctx)
        if not m[0].get("is_move_sent"):   # generar el PDF no es enviarla: sigue saliendo «sin enviar» en el panel
            odoo.call("account.move", "write", [cid], ids=[mid], vals={"is_move_sent": False})
    except Exception as e:
        print("[odoo] pdf oficial", mid, e, flush=True)
