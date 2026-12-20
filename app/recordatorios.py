"""Resumen diario por Telegram de lo que se puede quedar sin hacer o sin facturar.

Sale cada mañana (lunes a sábado, 8:15) a los mismos Telegram que los avisos de WhatsApp:
- correos de clientes (pedido, presupuesto, consulta, reclamación) que llevan más de 24 h sin atender, de TODAS las cuentas que lee el panel;
- WhatsApp esperando respuesta;
- pedidos servidos sin facturar (albaranes sin factura);
- facturas confirmadas que no se han enviado al cliente.
"""
import sqlite3
import threading
import time

from fastapi import HTTPException, Request

EMPRESAS = {1: "Distriplus", 4: "Logipaper", 5: "Ingraf"}
CLASES = ("pedido", "presupuesto")


def setup(app, *, data_dir, odoo, current_user, es_admin):

    def correos():
        f = data_dir / "correo.db"
        if not f.exists():
            return []
        c = sqlite3.connect(f, timeout=20)
        c.row_factory = sqlite3.Row
        rs = c.execute(f"SELECT clase, nombre, de, asunto, recibido, cuenta FROM mensajes WHERE estado='nuevo' AND clase IN ({','.join('?' * len(CLASES))}) "
                       "AND recibido < ? ORDER BY recibido", (*CLASES, time.time() - 86400)).fetchall()
        c.close()
        return [dict(r) for r in rs]

    def whatsapps():
        f = data_dir / "whatsapp.db"
        if not f.exists():
            return []
        c = sqlite3.connect(f, timeout=20)
        c.row_factory = sqlite3.Row
        rs = c.execute("SELECT nombre, agenda, cliente, wa_id, necesita_persona, resumen FROM contactos WHERE necesita_persona=1 OR no_leidos>0").fetchall()
        c.close()
        return [dict(r) for r in rs]

    def sin_facturar():
        so = odoo.search_read("sale.order", [("state", "=", "sale"), ("invoice_status", "=", "to invoice")],
                              ["name", "partner_id", "amount_untaxed", "company_id", "date_order"], list(EMPRESAS), limit=300, order="date_order")
        # como en el panel: si todos sus albaranes ya están marcados como facturados (p. ej. facturados desde otra empresa), no cuenta
        try:
            pk = odoo.search_read("stock.picking", [("sale_id", "in", [x["id"] for x in so]), ("state", "=", "done")], ["sale_id", "invoice_state"], list(EMPRESAS), limit=2000)
            por = {}
            for p in pk:
                por.setdefault(p["sale_id"][0], []).append(p.get("invoice_state"))
            so = [x for x in so if not (por.get(x["id"]) and all(v == "invoiced" for v in por[x["id"]]))]
        except Exception:
            pass
        return so

    def sin_enviar():
        desde = time.strftime("%Y-%m-%d", time.localtime(time.time() - 45 * 86400))
        return odoo.search_read("account.move", [("move_type", "=", "out_invoice"), ("state", "=", "posted"), ("is_move_sent", "=", False),
                                                 ("invoice_date", ">=", desde)], ["name", "partner_id", "amount_total", "company_id"], list(EMPRESAS), limit=200)

    def texto():
        eur = lambda x: f"{x:,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")
        hoy = time.strftime("%d/%m")
        partes = [f"☀️ Buenos días · resumen del {hoy}"]
        try:
            partes += (getattr(app.state, "tareas_resumen", None) or (lambda: []))()
        except Exception:
            pass
        cs = correos()
        if cs:
            por = {}
            for m in cs:
                por.setdefault(m["clase"], []).append(m)
            partes.append(f"\n📧 Pedidos y presupuestos por correo sin atender (+24 h): {len(cs)}")
            for k in CLASES:
                if por.get(k):
                    partes.append(f"  · {k}: {len(por[k])}")
            for m in cs[:6]:
                dias = int((time.time() - (m["recibido"] or 0)) // 86400)
                partes.append(f"    – {(m['nombre'] or m['de'] or '')[:28]}: {(m['asunto'] or '')[:45]} ({dias} d)")
        ws = whatsapps()
        if ws:
            partes.append(f"\n💬 WhatsApp esperando: {len(ws)}")
            for w in ws[:5]:
                partes.append(f"    – {(w['cliente'] or w['agenda'] or w['nombre'] or w['wa_id'])[:30]}" + (" · quiere hablar con alguien" if w["necesita_persona"] else ""))
        try:
            sf = sin_facturar()
        except Exception as e:
            sf = []
            partes.append(f"\n(No he podido leer Odoo: {str(e)[:80]})")
        if sf:
            tot = sum(x["amount_untaxed"] or 0 for x in sf)
            partes.append(f"\n🧾 Servido sin facturar: {len(sf)} pedidos · {eur(tot)} sin IVA")
            for emp in EMPRESAS:
                xs = [x for x in sf if x["company_id"][0] == emp]
                if xs:
                    partes.append(f"  · {EMPRESAS[emp]}: {len(xs)} · {eur(sum(x['amount_untaxed'] or 0 for x in xs))}")
            for x in sf[:6]:
                partes.append(f"    – {x['name']} {x['partner_id'][1][:28]} · {eur(x['amount_untaxed'] or 0)} ({x['date_order'][:10]})")
        try:
            se = sin_enviar()
        except Exception:
            se = []
        if se:
            partes.append(f"\n📨 Facturas sin enviar al cliente: {len(se)}")
            for x in se[:6]:
                partes.append(f"    – {x['name']} {x['partner_id'][1][:28]} · {eur(x['amount_total'] or 0)}")
        if len(partes) == 1:
            partes.append("\n✅ Todo al día: nada pendiente.")
        partes.append("\nTodo está en el panel.")
        return "\n".join(partes)

    def bucle():
        hecho = None
        while True:
            try:
                t = time.localtime()
                if t.tm_wday < 6 and (t.tm_hour, t.tm_min) >= (8, 15) and t.tm_hour < 12 and hecho != time.strftime("%Y-%m-%d"):
                    fn = getattr(app.state, "tg_aviso", None)
                    if fn:
                        fn(texto())
                    hecho = time.strftime("%Y-%m-%d")
            except Exception as e:
                print("[recordatorios]", e, flush=True)
            time.sleep(120)

    threading.Thread(target=bucle, daemon=True).start()

    @app.get("/api/recordatorio")
    def ver(request: Request):
        """Ver ahora el resumen (sin mandarlo)."""
        if not es_admin(current_user(request)):
            raise HTTPException(403, "Solo administración")
        return {"texto": texto()}

    @app.post("/api/recordatorio/enviar")
    def enviar(request: Request):
        if not es_admin(current_user(request)):
            raise HTTPException(403, "Solo administración")
        fn = getattr(app.state, "tg_aviso", None)
        if not fn:
            raise HTTPException(400, "Telegram no está configurado")
        fn(texto())
        return {"ok": True}
