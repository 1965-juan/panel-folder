"""Quién pidió un pedido: el email de la persona o del punto de entrega que lo mandó, para ponerlo de primeras al escribir
(pedir la ORD, reclamar, enviar la factura). Busca en los correos recibidos (histórico y bandeja del panel):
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


def _sin_acentos(s):
    return "".join(c for c in unicodedata.normalize("NFD", s or "") if unicodedata.category(c) != "Mn").lower()


def _filas(data_dir, palabras, dominio=None, desde=0, limite=400):
    """Correos recibidos cuyo asunto o texto contiene TODAS las palabras (y, si se da, del dominio)."""
    out = []
    for f, q in (("seguimiento.db", "SELECT de, nombre, asunto, ts, substr(texto,1,4000) AS t FROM hist WHERE enviado=0"),
                 ("correo.db", "SELECT de, nombre, asunto, recibido AS ts, substr(texto,1,4000) AS t FROM mensajes WHERE 1=1")):
        p = data_dir / f
        if not p.exists():
            continue
        args = []
        for w in palabras:
            q += " AND (asunto LIKE ? OR texto LIKE ?)"
            args += [f"%{w}%"] * 2
        if dominio:
            q += " AND de LIKE ?"; args.append(f"%@{dominio}%")
        if desde:
            q += (" AND ts>=?" if f.startswith("seg") else " AND recibido>=?"); args.append(desde)
        try:
            c = sqlite3.connect(p, timeout=20); c.row_factory = sqlite3.Row
            out += [dict(r) for r in c.execute(q + " ORDER BY 4 DESC LIMIT ?", args + [limite]).fetchall()]
            c.close()
        except Exception:
            pass
    return out


def _vale(e):
    e = (e or "").lower()
    return "@" in e and not any(x in e for x in PROPIOS) and not any(x in e for x in GENERICOS)


def emails_pedido(data_dir, odoo, so_ids, dominios=()):
    """→ [{email, nombre, cargo, del_pedido: True}] de quien pidió, lo más probable primero."""
    T = [1, 2, 3, 4, 5]
    if not so_ids:
        return []
    sos = odoo.search_read("sale.order", [("id", "in", list(so_ids))], ["name", "client_order_ref", "partner_id", "partner_shipping_id", "date_order"], T)
    puntos = {}   # email → [nombre, cargo, peso]

    def suma(e, nombre, cargo, peso):
        e = e.strip().lower()
        if not _vale(e):
            return
        x = puntos.setdefault(e, [nombre, cargo, 0])
        x[2] += peso
        if peso >= x[2] - peso:
            x[0], x[1] = nombre or x[0], cargo or x[1]

    for s in sos:
        sh = s.get("partner_shipping_id")
        # 1) el punto de entrega con su email
        if sh and sh[0] != s["partner_id"][0]:
            for p in odoo.search_read("res.partner", [("id", "=", sh[0])], ["name", "email"], T):
                for e in re.split(r"[,;\s]+", p.get("email") or ""):
                    suma(e, p["name"], "punto de entrega", 50)
        # 2) correos que citan la ORD o el nº de pedido
        refs = [s["name"]]
        m = re.search(r"\d{5,}", s.get("client_order_ref") or "")
        if m and not re.fullmatch(r"S\d+", s.get("client_order_ref") or ""):
            refs.append(m.group(0))
        for r in refs:
            for f in _filas(data_dir, [r], limite=40):
                suma(f["de"], f.get("nombre") or "", f"pidió {s['name']}" + (f" ({r})" if r != s["name"] else ""), 30)
        # 3) correos del dominio del cliente que nombran la población de entrega
        if sh and dominios:
            nom = _sin_acentos(re.sub(r"^.*?,\s*", "", sh[1] or ""))
            pals = [w for w in re.findall(r"[a-zñ]{4,}", nom) if w not in {"facsa", "fobesa", "genera", "sociedad", "fomento", "aguas", "castellonense"}]
            if pals:
                d = time.mktime(time.strptime((s.get("date_order") or "2026-01-01")[:10], "%Y-%m-%d")) - 120 * 86400
                for dom in dominios:
                    for f in _filas(data_dir, [], dominio=dom, desde=d, limite=600):
                        txt = _sin_acentos(f"{f.get('asunto') or ''} {f.get('nombre') or ''} {(f.get('t') or '')[:1500]}")
                        if all(w in txt for w in pals):
                            suma(f["de"], f.get("nombre") or "", f"escribe por {' '.join(pals).upper()}", 5)
    return [{"email": e, "nombre": v[0] or e, "cargo": v[1], "del_pedido": True}
            for e, v in sorted(puntos.items(), key=lambda kv: -kv[1][2])[:4]]
