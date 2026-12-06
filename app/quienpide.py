"""Quién pidió un pedido: el email de la persona o del punto de entrega que lo mandó, para ponerlo de primeras al escribir
(pedir la ORD, reclamar, enviar la factura). Busca en los correos recibidos (histórico y bandeja del panel) de las fechas del pedido:
  1. el email del punto de entrega del pedido, si tiene;
  2. correos que citan su ORD o el nº de pedido (S0xxxx);
  3. correos del mismo dominio del cliente que nombran la población de entrega.
"""
import re
import sqlite3
import time
import unicodedata

PROPIOS = ("foldercastellon", "distripluslevante", "ingraf", "logipaper", "fermasa")
GENERICOS = ("pdf-facturas", "noreply", "no-reply", "facturas@", "factura@", "notificaciones", "mailer-daemon")
_CACHE = {}


def _sin_acentos(s):
    return "".join(c for c in unicodedata.normalize("NFD", s or "") if unicodedata.category(c) != "Mn").lower()


def _vale(e):
    e = (e or "").lower()
    return "@" in e and not any(x in e for x in PROPIOS) and not any(x in e for x in GENERICOS)


def _correos(data_dir, desde, hasta, refs, dominios):
    """Correos recibidos entre dos fechas que citan alguna ref o vienen de alguno de los dominios (una consulta por base)."""
    conds, args = [], []
    for r in refs:
        conds.append("asunto LIKE ? OR texto LIKE ?"); args += [f"%{r}%"] * 2
    for d in dominios:
        conds.append("de LIKE ?"); args.append(f"%@{d}%")
    if not conds:
        return []
    filtro = " OR ".join(f"({c})" for c in conds)
    out = []
    for f, q in (("seguimiento.db", f"SELECT de, nombre, asunto, substr(texto,1,1500) AS t FROM hist WHERE enviado=0 AND ts BETWEEN ? AND ? AND ({filtro}) LIMIT 800"),
                 ("correo.db", f"SELECT de, nombre, asunto, substr(texto,1,1500) AS t FROM mensajes WHERE recibido BETWEEN ? AND ? AND ({filtro}) LIMIT 800")):
        p = data_dir / f
        if not p.exists():
            continue
        try:
            c = sqlite3.connect(p, timeout=20); c.row_factory = sqlite3.Row
            out += [dict(r) for r in c.execute(q, [desde, hasta] + args).fetchall()]
            c.close()
        except Exception as ex:
            print("[quienpide]", f, ex, flush=True)
    return out


def emails_pedido(data_dir, odoo, so_ids, dominios=()):
    """→ [{email, nombre, cargo, del_pedido: True}] de quien pidió, lo más probable primero."""
    T = [1, 2, 3, 4, 5]
    so_ids = sorted(set(so_ids or []))
    if not so_ids:
        return []
    k = (tuple(so_ids), tuple(sorted(dominios)))
    if k in _CACHE and time.time() - _CACHE[k][0] < 900:
        return _CACHE[k][1]
    sos = odoo.search_read("sale.order", [("id", "in", so_ids)], ["name", "client_order_ref", "partner_id", "partner_shipping_id", "date_order"], T)
    puntos = {}   # email → [nombre, cargo, peso]

    def suma(e, nombre, cargo, peso):
        e = (e or "").strip().lower()
        if not _vale(e):
            return
        x = puntos.setdefault(e, [nombre, cargo, 0])
        if peso > x[2]:
            x[0], x[1] = nombre or x[0], cargo or x[1]
        x[2] += peso

    for s in sos:
        sh = s.get("partner_shipping_id")
        # 1) el punto de entrega con su email
        if sh and sh[0] != s["partner_id"][0]:
            for p in odoo.search_read("res.partner", [("id", "=", sh[0])], ["name", "email"], T):
                for e in re.split(r"[,;\s]+", p.get("email") or ""):
                    suma(e, p["name"], "punto de entrega", 50)
        refs = [s["name"]]
        cr = (s.get("client_order_ref") or "").strip()
        m = re.search(r"\d{6,}", cr)
        if m and not re.fullmatch(r"S\d+", cr):
            refs.append(m.group(0))
        f0 = time.mktime(time.strptime((s.get("date_order") or "2026-01-01")[:10], "%Y-%m-%d"))
        filas = _correos(data_dir, f0 - 120 * 86400, f0 + 60 * 86400, refs, dominios if sh else ())
        nom = _sin_acentos(re.sub(r"^.*?,\s*", "", (sh or [0, ""])[1] or ""))
        pals = [w for w in re.findall(r"[a-zñ]{4,}", nom) if w not in {"facsa", "fobesa", "genera", "sociedad", "fomento", "aguas", "castellonense", "medioambiente"}]
        for f in filas:
            txt = f"{f.get('asunto') or ''} {f.get('t') or ''}"
            # 2) cita la ORD o el nº de pedido
            r = next((r for r in refs if r in txt), None)
            if r:
                suma(f["de"], f.get("nombre") or "", f"pidió {s['name']}" + (f" ({r})" if r != s["name"] else ""), 30)
            # 3) del dominio del cliente y nombra la población de entrega
            elif pals and all(w in _sin_acentos(f"{txt} {f.get('nombre') or ''}") for w in pals):
                suma(f["de"], f.get("nombre") or "", f"escribe por {' '.join(pals).upper()}", 5)
    res = [{"email": e, "nombre": v[0] or e, "cargo": v[1], "del_pedido": True, "peso": v[2]}
           for e, v in sorted(puntos.items(), key=lambda kv: -kv[1][2])[:4]]
    _CACHE[k] = (time.time(), res)
    return res
