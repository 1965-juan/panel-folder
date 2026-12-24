"""Cierres de caja del día de las tiendas (Almacén, T1, T2, T3): lo mismo que el informe diario que llegaba por correo,
ahora en el panel para Mayte (contabilidad) y Marta (comercial). Solo lectura."""
import datetime as dt
import html
from zoneinfo import ZoneInfo

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse

MAD = ZoneInfo("Europe/Madrid")
UTC = dt.timezone.utc
TPV = [("AC", "Almacén", 1, 1), ("T1", "Tienda 1", 2, 1), ("T2", "Tienda 2", 4, 1), ("T3", "Tienda 3", 5, 4)]   # clave, nombre, pos.config, empresa
EMP = {1: "DISTRIPLUS", 4: "LOGIPAPER"}
DIAS = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]


def setup(app, *, odoo, current_user, guard, es_admin):
    def permiso(request):
        u = current_user(request)
        if not (es_admin(u) or "cierres" in app.state.modulos_de(u)):
            raise HTTPException(403, "No tienes permiso para esto")
        return u

    def utc(s):
        return dt.datetime.fromisoformat(s).replace(tzinfo=UTC) if s else None

    def local(s):
        d = utc(s)
        return d.astimezone(MAD).strftime("%H:%M") if d else ""

    def metodo(pm):
        n = (pm.get("name") or "").lower()
        if pm.get("is_cash_count") or "efectivo" in n or "cash" in n:
            return "efectivo"
        if "tarjeta" in n or "card" in n or "datáfono" in n or "datafono" in n or "bizum" in n:
            return "tarjeta"
        return "albaranes"

    def informe(fecha):
        dia = dt.date.fromisoformat(fecha)
        ini = dt.datetime.combine(dia, dt.time(0, 0), MAD).astimezone(UTC)
        fin = ini + dt.timedelta(days=1)
        f = lambda d: d.strftime("%Y-%m-%d %H:%M:%S")
        ahora = dt.datetime.now(MAD)
        tpvs, inc, obs = [], [], []
        pms = {}
        for k, nombre, cfg, emp in TPV:
            ss = odoo.search_read("pos.session", [("config_id", "=", cfg), ("start_at", ">=", f(ini)), ("start_at", "<", f(fin))],
                                  ["name", "state", "start_at", "stop_at", "cash_register_balance_start", "cash_register_balance_end", "cash_register_balance_end_real",
                                   "cash_register_difference", "order_count"], [emp], order="id")
            if not pms.get(emp):
                pms[emp] = {p["id"]: p for p in odoo.search_read("pos.payment.method", [], ["name", "is_cash_count"], [emp])}
            sesiones = []
            for s in ss:
                pagos = {"efectivo": 0.0, "tarjeta": 0.0, "albaranes": 0.0}
                ped_alb = set()
                for p in odoo.search_read("pos.payment", [("session_id", "=", s["id"])], ["amount", "payment_method_id", "pos_order_id"], [emp], limit=20000):
                    t = metodo(pms[emp].get(p["payment_method_id"][0], {"name": p["payment_method_id"][1]}))
                    pagos[t] += p["amount"]
                    if t == "albaranes" and p.get("pos_order_id"):
                        ped_alb.add(p["pos_order_id"][0])
                movs = []
                try:
                    for m in odoo.search_read("account.bank.statement.line", [("pos_session_id", "=", s["id"])], ["amount", "payment_ref", "date"], [emp], limit=200):
                        ref = m.get("payment_ref") or ""
                        for marca in ("-salida-", "-entrada-", "-out-", "-in-"):   # solo entradas/salidas de efectivo, no el apunte de ventas
                            if marca in ref:
                                movs.append({"importe": round(m["amount"], 2), "motivo": ref.split(marca, 1)[1] or ("Retirada" if m["amount"] < 0 else "Entrada")})
                                break
                except Exception:
                    pass
                abierta = s["state"] != "closed"
                ini_ = round(s.get("cash_register_balance_start") or 0, 2)
                teo = round(s.get("cash_register_balance_end") or 0, 2)
                cont = round(s.get("cash_register_balance_end_real") or 0, 2)
                dif = round(s.get("cash_register_difference") or 0, 2) if not abierta else 0
                # ¿encadena con el cierre anterior?
                prev = odoo.search_read("pos.session", [("config_id", "=", cfg), ("state", "=", "closed"), ("id", "<", s["id"])],
                                        ["name", "cash_register_balance_end_real"], [emp], order="id desc", limit=1)
                if prev and abs((prev[0]["cash_register_balance_end_real"] or 0) - ini_) > 0.009:
                    inc.append(f"{nombre}: abrió con {ini_:.2f} EUR pero el cierre anterior ({prev[0]['name']}) contó {prev[0]['cash_register_balance_end_real']:.2f} EUR")
                if not abierta and abs(dif) > 0.009:
                    inc.append(f"{nombre}: diferencia de efectivo al cerrar de {dif:+.2f} EUR (teórico {teo:.2f}, contado {cont:.2f})")
                if not abierta and teo > 0 and cont > 50 * teo and cont > 500:
                    inc.append(f"{nombre}: el importe contado ({cont:.2f}) es desproporcionado frente al teórico ({teo:.2f}); ¿punto en lugar de coma?")
                if abierta and dia == ahora.date() and ahora.hour >= 21:
                    obs.append(f"{nombre}: la caja sigue abierta pasadas las 21:00")
                if abierta and dia < ahora.date():
                    obs.append(f"{nombre}: la sesión {s['name']} de ese día no se ha cerrado")
                sesiones.append({"sesion": s["name"], "estado": "ABIERTA" if abierta else "CERRADA", "abre": local(s["start_at"]), "cierra": local(s.get("stop_at")) if not abierta else "",
                                 "inicio": ini_, "teorico": teo, "contado": cont if not abierta else None, "diferencia": dif, "pedidos": s.get("order_count") or 0,
                                 "efectivo": round(pagos["efectivo"], 2), "tarjeta": round(pagos["tarjeta"], 2), "albaranes": round(pagos["albaranes"], 2),
                                 "n_albaranes": len(ped_alb), "movimientos": movs})
            tot = {x: round(sum(s[x] for s in sesiones), 2) for x in ("efectivo", "tarjeta", "albaranes")}
            tpvs.append({"clave": k, "nombre": nombre, "empresa": EMP[emp], "sesiones": sesiones, **tot, "total": round(sum(tot.values()), 2),
                         "pedidos": sum(s["pedidos"] for s in sesiones), "n_albaranes": sum(s["n_albaranes"] for s in sesiones),
                         "estado": (sesiones[-1]["estado"] if sesiones else "SIN ABRIR")})
            if not sesiones and dia.weekday() < 5:
                obs.append(f"{nombre}: no abrió caja ese día")
        g = {x: round(sum(t[x] for t in tpvs), 2) for x in ("efectivo", "tarjeta", "albaranes")}
        return {"fecha": fecha, "titulo": f"{DIAS[dia.weekday()]} {dia.strftime('%d/%m/%Y')}", "tpvs": tpvs, "global": {**g, "total": round(sum(g.values()), 2)},
                "incidencias": inc, "observaciones": obs, "generado": ahora.strftime("%d/%m/%Y %H:%M")}

    def fecha_ok(fecha):
        if not fecha:
            return dt.datetime.now(MAD).date().isoformat()
        try:
            return dt.date.fromisoformat(fecha[:10]).isoformat()
        except ValueError:
            raise HTTPException(400, "Fecha no válida")

    @app.get("/api/cierres")
    def cierres(request: Request, fecha: str = ""):
        permiso(request)
        fe = fecha_ok(fecha)
        return guard(lambda: informe(fe))

    @app.get("/api/cierres/imprimir", response_class=HTMLResponse)
    def imprimir(request: Request, fecha: str = ""):
        permiso(request)
        fe = fecha_ok(fecha)
        try:
            d = informe(fe)
        except Exception as ex:
            return HTMLResponse(f"<p>No se ha podido leer Odoo: {html.escape(str(ex)[:300])}</p>", status_code=502)
        e = lambda v: f"{v:,.2f} EUR".replace(",", " ")
        h = html.escape
        cards = ""
        for t in d["tpvs"]:
            ses = " · ".join(f"Sesión {h(s['sesion'])}" for s in t["sesiones"]) or "Sin sesión"
            cards += f"""<div class="card"><div class="bar"><b>{h(t['nombre'])}</b><span><span class="st">{t['estado']}</span> {h(t['empresa'])}</span></div>
              <table><tr><td>Efectivo cobrado</td><td class="r ef">{e(t['efectivo'])}</td></tr><tr><td>Tarjeta cobrada</td><td class="r ta">{e(t['tarjeta'])}</td></tr>
              <tr><td>Albaranes ({t['n_albaranes']} pedidos)</td><td class="r al">{e(t['albaranes'])}</td></tr>
              <tr class="tot"><td>TOTAL {h(t['nombre'].upper())}</td><td class="r">{e(t['total'])}</td></tr></table><div class="pie">Pedidos: {t['pedidos']} · {ses}</div></div>"""
        g = d["global"]
        filas = ""
        for t in d["tpvs"]:
            for s in t["sesiones"]:
                dif = f'<span class="{"rojo" if abs(s["diferencia"]) > 0.009 else ""}">{e(s["diferencia"])}</span>' if s["estado"] == "CERRADA" else "—"
                filas += f"<tr><td>{h(t['nombre'])}</td><td>{h(s['sesion'])}</td><td>{s['abre']}</td><td>{s['cierra'] or 'abierta'}</td><td class='r'>{e(s['inicio'])}</td><td class='r'>{e(s['teorico'])}</td><td class='r'>{e(s['contado']) if s['contado'] is not None else '—'}</td><td class='r'>{dif}</td><td class='r'>{s['pedidos']}</td></tr>"
        movs = "".join(f"<li>{h(t['nombre'])}: {e(m['importe'])} · {h(m['motivo'])}</li>" for t in d["tpvs"] for s in t["sesiones"] for m in s["movimientos"])
        lst = lambda xs, vacio: "".join(f"<li class='rojo'>{h(x)}</li>" for x in xs) if xs else f"<li>{vacio}</li>"
        return HTMLResponse(f"""<!doctype html><html lang="es"><head><meta charset="utf-8"><title>Cierre de caja {h(d['titulo'])}</title><style>
body{{font-family:Arial,Helvetica,sans-serif;color:#222;margin:0;padding:16px}}.w{{max-width:700px;margin:auto}}
.cab{{background:#2C3E50;color:#fff;padding:14px 16px;border-radius:6px}}.cab h1{{margin:0;font-size:20px}}.card{{border:1px solid #D5D8DC;border-radius:6px;margin:12px 0;overflow:hidden;break-inside:avoid}}
.bar{{background:#2874A6;color:#fff;padding:8px 12px;display:flex;justify-content:space-between}}.st{{background:#AED6F1;color:#1A252F;border-radius:4px;padding:1px 6px;font-size:12px}}
table{{width:100%;border-collapse:collapse}}td,th{{padding:6px 10px;border-bottom:1px solid #EEEEEE;font-size:13px;text-align:left}}.r{{text-align:right}}.ef{{color:#1E8449}}.ta{{color:#1A5276}}.al{{color:#A04000}}
.tot td{{font-weight:bold}}.pie{{color:#555;font-size:11px;padding:4px 10px 8px}}.glob{{border:3px solid #1A252F}}.glob .dia td{{background:#1A252F;color:#fff;font-weight:bold}}
h2{{font-size:15px;color:#2C3E50;margin:20px 0 6px}}.rojo{{color:#c0392b;font-weight:bold}}small{{color:#555}}@media print{{.np{{display:none}}}}
</style></head><body><div class="w"><p class="np"><button onclick="print()">🖨 Imprimir / guardar PDF</button></p>
<div class="cab"><h1>INFORME CIERRE DE CAJA</h1>{h(d['titulo'])} <small style="color:#ddd">· horas de Madrid</small></div>{cards}
<div class="card glob"><div class="bar" style="background:#1A252F"><b>RESUMEN GLOBAL</b></div><table><tr><td>Total Efectivo</td><td class="r ef">{e(g['efectivo'])}</td></tr>
<tr><td>Total Tarjeta</td><td class="r ta">{e(g['tarjeta'])}</td></tr><tr><td>Total Albaranes</td><td class="r al">{e(g['albaranes'])}</td></tr><tr class="dia"><td>TOTAL DIA</td><td class="r">{e(g['total'])}</td></tr></table></div>
<h2>CONTROL DE CAJA Y ARQUEO</h2><table><tr><th>TPV</th><th>Sesión</th><th>Abre</th><th>Cierra</th><th class="r">Inicial</th><th class="r">Teórico</th><th class="r">Contado</th><th class="r">Dif.</th><th class="r">Ped.</th></tr>{filas or '<tr><td colspan=9>Sin sesiones ese día</td></tr>'}</table>
<h2>Retiradas y movimientos de efectivo</h2><ul>{movs or '<li>No hay retiradas ni entradas de efectivo ese día.</li>'}</ul>
<h2>Incidencias</h2><ul>{lst(d['incidencias'], 'Ninguna: todas las cajas cuadran.')}</ul><h2>Observaciones</h2><ul>{lst(d['observaciones'], 'Nada que revisar.')}</ul>
<p class="pie">Generado automaticamente - Folder Castellon · {d['generado']}</p></div></body></html>""")
