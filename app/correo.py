"""Correo integrado: n8n (que ya lee las cuentas del NAS) manda cada email al panel; Claude lo clasifica.
- Facturas / albaranes de proveedor en PDF -> entran solos en la Bandeja de Compras.
- Pedidos de cliente -> "Preparar pedido": identifica al cliente, interpreta lo que pide con su histórico
  ("el tóner de siempre") y propone opciones por línea; se crea el pedido en borrador en DISTRIPLUS.
Las claves de correo siguen solo en n8n; el panel no las ve.
"""
import asyncio
import base64
import calendar
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path

import httpx
from fastapi import Request, HTTPException
from fastapi.responses import Response

DISTRI = 1
GENERICOS = {"gmail.com", "hotmail.com", "hotmail.es", "outlook.com", "outlook.es", "yahoo.es", "yahoo.com", "icloud.com", "live.com", "msn.com", "telefonica.net", "gva.es"}
CLASES = ["pedido", "presupuesto", "copia_factura", "factura_proveedor", "vencimiento_proveedor", "albaran_proveedor", "consulta", "reclamacion", "publicidad", "otro"]
DATOS_PROV = ('"proveedor": "nombre del proveedor", "empresa_destino": "nuestra empresa a la que va (DISTRIPLUS, LOGIPAPER, INGRAF, FERMASA…)", '
              '"tipo": "factura|recibo|listado", "vencimiento": "AAAA-MM-DD en que se cobra o vence", "importe_total": número, "forma_pago": "recibo domiciliado, transferencia…", '
              '"documentos": [{"numero": "nº de factura", "fecha": "AAAA-MM-DD", "importe": número}]')
# «subsanacion» no la decide Claude: la pone el panel cuando el asunto lleva la etiqueta [Subsanación S1/2026/…] del Cruce de facturas
# «llamada»: resúmenes de la secretaria IA; el cliente se busca por el teléfono que llama


def setup(app, *, data_dir: Path, odoo, current_user, scope, guard):
    db = data_dir / "correo.db"
    carpeta = data_dir / "correo"
    carpeta.mkdir(parents=True, exist_ok=True)
    lock = threading.Lock()
    http = httpx.Client(timeout=180)
    modelo = os.environ.get("PANEL_MODEL", "claude-sonnet-5-5")
    # clasificar un correo es fácil: modelo barato (leer el PDF de una factura sigue con el bueno)
    modelo_clasificar = os.environ.get("PANEL_MODEL_CORREO", "claude-haiku-5-5")

    def con():
        c = sqlite3.connect(db, timeout=20)
        c.row_factory = sqlite3.Row
        c.executescript("""
        CREATE TABLE IF NOT EXISTS mensajes (id TEXT PRIMARY KEY, msgid TEXT, cuenta TEXT, de TEXT, nombre TEXT, asunto TEXT, fecha TEXT, texto TEXT,
          adjuntos TEXT, clase TEXT, urgencia TEXT, resumen TEXT, que_hacer TEXT, estado TEXT, datos TEXT, partner_id INTEGER, pedido TEXT, recibido REAL, usuario TEXT);
        CREATE INDEX IF NOT EXISTS ix_msgid ON mensajes(msgid);
        """)
        try:
            c.execute("ALTER TABLE mensajes ADD COLUMN recordar TEXT")
        except sqlite3.OperationalError:
            pass
        return c

    def clave():
        f = data_dir / "claude_clave.txt"
        k = re.findall(r"sk-ant-[A-Za-z0-9_\-]+", f.read_text(errors="ignore")) if f.exists() else []
        if not k:
            raise HTTPException(400, "Falta la clave de Claude en el NAS")
        return k[0]

    def token_ok(request):
        t = request.headers.get("x-panel-token") or ""
        try:
            w = sqlite3.connect(data_dir / "whatsapp.db")
            r = w.execute("SELECT v FROM ajustes WHERE k='llamadas_token'").fetchone()
            w.close()
            return bool(t and r and secrets.compare_digest(t, r[0]))
        except Exception:
            return False

    def claude(system, msgs, tools=None, max_tokens=3000, model=None):
        body = {"model": model or modelo, "max_tokens": max_tokens, "system": system, "messages": msgs}
        if tools:
            body["tools"] = tools
        r = http.post(os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com") + "/v1/messages",
                      headers={"x-api-key": clave(), "anthropic-version": "2023-06-01", "content-type": "application/json"}, json=body)
        if r.status_code != 200:
            raise RuntimeError(f"Claude respondió {r.status_code}: {r.text[:200]}")
        return r.json()

    def json_de(texto):
        m = re.search(r"\{[\s\S]*\}", texto or "")
        return json.loads(m.group(0)) if m else {}

    # ---------- clasificar ----------
    def clasificar(mid):
        with con() as c:
            m = c.execute("SELECT * FROM mensajes WHERE id=?", (mid,)).fetchone()
        if not m:
            return
        adj = json.loads(m["adjuntos"] or "[]")
        try:
            res = claude("Clasificas correos que llegan a Folder Castellón (papelería, material de oficina, imprenta). Responde SOLO un JSON.",
                         [{"role": "user", "content": f"De: {m['nombre']} <{m['de']}>\nCuenta: {m['cuenta']}\nAsunto: {m['asunto']}\nAdjuntos: {', '.join(a['nombre'] for a in adj) or 'ninguno'}\n\n"
                           f"{(m['texto'] or '')[:6000]}\n\n"
                           '---\nDevuelve {"clase": "' + "|".join(CLASES) + '", "urgencia": "alta|media|baja", "resumen": "qué pasa en una frase", '
                           '"que_hacer": "qué hay que hacer en una frase", "plazo": "si da una fecha o urgencia, cuál", '
                           '"datos": {' + DATOS_PROV + '} (solo si es factura_proveedor o vencimiento_proveedor; si no, null), '
                           '"peticion": {"numeros": ["nº de factura que pide, tal cual"], "meses": ["AAAA-MM de las facturas que pide"], "pedidos": ["nº de pedido, albarán u ORD que cita"], '
                           '"importes": [número], "ultima": true si pide «la última factura»} (solo si es copia_factura; si no, null)}. '
                           "pedido = un cliente nos pide material; presupuesto = nos pide precio; "
                           "copia_factura = un cliente nos pide copia, duplicado o reenvío de una o varias facturas NUESTRAS (no es un proveedor mandándonos la suya); factura_proveedor / albaran_proveedor = un proveedor nos manda su factura o albarán (albaran_proveedor también si nos manda la CONFIRMACIÓN de un pedido que le hemos hecho, con sus artículos y precios); "
                           "vencimiento_proveedor = un proveedor nos avisa de un recibo emitido o nos manda un listado de vencimientos o facturas pendientes de pago."}],
                         max_tokens=1200, model=modelo_clasificar)
            d = json_de("".join(b.get("text", "") for b in res.get("content", []) if b.get("type") == "text"))
            # factura de proveedor que solo viene en el PDF: se leen los datos del PDF (solo en este caso, para no gastar)
            if d.get("clase") in ("factura_proveedor", "vencimiento_proveedor") and not ((d.get("datos") or {}).get("documentos")):
                pdf = next((a for a in adj if a["nombre"].lower().endswith(".pdf") and a.get("bytes", 0) < 4_000_000), None)
                if pdf:
                    try:
                        r2 = claude("Lees facturas de proveedor. Responde SOLO un JSON.",
                                    [{"role": "user", "content": [{"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                                                                      "data": base64.b64encode((carpeta / pdf["fichero"]).read_bytes()).decode()}},
                                                                  {"type": "text", "text": f"Correo de {m['nombre']}: {m['asunto']}\nDevuelve {{{DATOS_PROV}}}"}]}], max_tokens=800)
                        d["datos"] = json_de("".join(b.get("text", "") for b in r2.get("content", []) if b.get("type") == "text"))
                    except Exception:
                        pass
        except Exception as e:
            d = {"clase": "otro", "urgencia": "media", "resumen": f"No se pudo clasificar: {e}"[:200], "que_hacer": ""}
        clase = d.get("clase") if d.get("clase") in CLASES else "otro"
        nota = d.get("que_hacer") or ""
        # facturas y avisos de recibo de proveedor: se apuntan en Vencimientos y se comprueba que estén en Odoo
        if clase in ("factura_proveedor", "vencimiento_proveedor") and isinstance(d.get("datos"), dict) and getattr(app.state, "venc_aviso", None):
            try:
                r = app.state.venc_aviso(mid, d["datos"], m["asunto"] or "", m["texto"] or "")
                if r:
                    nota = r
            except Exception as e:
                nota = (nota + f" · No se pudo apuntar en Vencimientos: {e}")[:380]
        # FACTURAS de proveedor en PDF -> Compras: se leen y quedan en borrador en Odoo, y salen en el Cuadre por proveedor.
        # (los albaranes se siguen pasando a mano; y nunca lo que enviamos nosotros mismos)
        pasados = 0
        if clase in ("factura_proveedor", "albaran_proveedor") and getattr(app.state, "compras_alta", None):   # también las reenviadas por nosotros: Compras descarta las que son nuestras de venta
            pdfs = [a for a in adj if a["nombre"].lower().endswith(".pdf")]
            # lo que no es el documento: packing list / orden de carga (Atramentum manda factura + CSV + packing list)
            pdfs = [a for a in pdfs if not re.search(r"packing|orden.?de.?carga|hoja.?de.?carga|picking", a["nombre"], re.I)]
            if clase == "factura_proveedor" and any(re.search(r"factura|invoice", a["nombre"], re.I) for a in pdfs):
                pdfs = [a for a in pdfs if re.search(r"factura|invoice", a["nombre"], re.I)]   # si hay una que se llama «factura», solo esa
            for a in pdfs:
                if a.get("doc_id"):
                    continue
                try:
                    a["doc_id"] = app.state.compras_alta(a["nombre"], (carpeta / a["fichero"]).read_bytes(),
                                                         "factura" if clase == "factura_proveedor" else "albaran", DISTRI, "correo")
                    pasados += 1
                except Exception:
                    pass
            if pasados:
                nota = (f"Factura pasada a Compras: sale en el Cuadre por proveedor ({pasados} PDF)" if clase == "factura_proveedor"
                        else f"Albarán pasado a Compras: queda pendiente de que almacén cuente la mercancía ({pasados} PDF)")
        with lock, con() as c:
            c.execute("UPDATE mensajes SET clase=?, urgencia=?, resumen=?, que_hacer=?, adjuntos=?, estado=? WHERE id=?",
                      (clase, d.get("urgencia") or "media", (d.get("resumen") or "")[:400], (nota + (f" · Plazo: {d['plazo']}" if d.get("plazo") else ""))[:400],
                       json.dumps(adj, ensure_ascii=False), "hecho" if clase == "publicidad" or pasados else "nuevo", mid))
            if clase == "copia_factura":
                c.execute("UPDATE mensajes SET datos=? WHERE id=?", (json.dumps({"peticion": d.get("peticion") or {}}, ensure_ascii=False), mid))

    @app.post("/api/correo/entrada")
    async def entrada(request: Request):
        """Lo llama n8n por cada correo nuevo (cabecera X-Panel-Token). Acepta JSON o multipart con adjuntos."""
        if not token_ok(request):
            current_user(request)
        ct = request.headers.get("content-type", "")
        adjuntos = []
        if "multipart" in ct:
            form = await request.form()
            campos = {k: v for k, v in form.items() if isinstance(v, str)}
            for k, v in form.multi_items():
                if hasattr(v, "read"):
                    adjuntos.append((v.filename or k, v.content_type or "", await v.read()))
        else:
            campos = await request.json()
            for a in campos.get("adjuntos") or []:
                try:
                    adjuntos.append((a.get("nombre") or "adjunto", a.get("mime") or "", base64.b64decode(a.get("base64") or a.get("data") or "")))
                except Exception:
                    pass
        return guardar(campos, adjuntos)

    def guardar(campos, adjuntos):
        msgid = (campos.get("message_id") or campos.get("messageId") or "").strip()
        if msgid:
            with con() as c:
                if c.execute("SELECT 1 FROM mensajes WHERE msgid=?", (msgid,)).fetchone():
                    return {"ok": True, "repetido": True}
        de = campos.get("de") or campos.get("from") or ""
        mm = re.search(r"[\w.+\-]+@[\w\-]+\.[\w.\-]+", de)
        email = mm.group(0).lower() if mm else de
        nombre = re.sub(r"<.*?>", "", de).replace('"', "").strip() or email
        texto = campos.get("texto") or campos.get("text") or ""
        if not texto and campos.get("html"):
            texto = re.sub(r"\n\s*\n+", "\n", re.sub(r"<[^>]+>", " ", re.sub(r"<(script|style)[\s\S]*?</\1>", " ", campos["html"])))
        mid = secrets.token_hex(8)
        adj = []
        for n, mime, datos in adjuntos:
            if not datos or len(datos) > 25_000_000:
                continue
            f = f"{mid}_{len(adj)}" + (Path(n).suffix[:8] or "")
            (carpeta / f).write_bytes(datos)
            adj.append({"nombre": n, "mime": mime, "fichero": f, "bytes": len(datos)})
        with lock, con() as c:
            c.execute("INSERT INTO mensajes (id, msgid, cuenta, de, nombre, asunto, fecha, texto, adjuntos, estado, recibido) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (mid, msgid, campos.get("cuenta") or campos.get("to") or "", email, nombre, campos.get("asunto") or campos.get("subject") or "",
                       campos.get("fecha") or campos.get("date") or "", texto[:60000], json.dumps(adj, ensure_ascii=False), "clasificando", time.time()))
        asunto = campos.get("asunto") or campos.get("subject") or ""
        if propio(email) and RX_NUESTRAS.search(re.sub(r"^\s*((re|rv|fw|fwd)\s*:\s*)+", "", asunto, flags=re.I)):
            with lock, con() as c:
                c.execute("UPDATE mensajes SET clase='otro', urgencia='baja', resumen=?, que_hacer='', estado='hecho' WHERE id=?",
                          ("Copia de nuestra respuesta automática al cliente", mid))
            return {"ok": True, "id": mid, "copia_nuestra": True}
        # resumen de llamada de la secretaria IA: se busca el cliente por el teléfono que llama (sin Claude si se encuentra)
        if re.search(r"secretaria\s*ia", nombre, re.I) or (re.search(r"resumen llamada", asunto, re.I) and "Teléfono de origen" in texto):
            threading.Thread(target=procesar_llamada, args=(mid,), daemon=True).start()
            return {"ok": True, "id": mid, "llamada": True}
        # respuesta de un cliente a una subsanación de factura rechazada (Cruce de facturas): se enlaza y no hace falta Claude
        et = getattr(app.state, "cruce_etiqueta", None)
        m = et.search(asunto) if et else None
        if m:
            num = m.group(1).upper()
            try:
                enlazado = app.state.cruce_respuesta(num, email, nombre, asunto, texto, mid)
            except Exception:
                enlazado = False
            with lock, con() as c:
                c.execute("UPDATE mensajes SET clase='subsanacion', urgencia='alta', resumen=?, que_hacer=?, estado='nuevo' WHERE id=?",
                          (f"Respuesta a la subsanación de la factura {num} rechazada por el Grupo Gimeno",
                           "Revisarla en Cruce de facturas › Por subsanar" if enlazado else "Buscar la factura en Cruce de facturas", mid))
            return {"ok": True, "id": mid, "subsanacion": num}
        # boletines y publicidad: se apartan sin gastar en Claude
        if es_boletin(email, asunto, texto, adj):
            with lock, con() as c:
                c.execute("UPDATE mensajes SET clase='publicidad', urgencia='baja', resumen=?, que_hacer='', estado='hecho' WHERE id=?",
                          ("Boletín o publicidad (apartado sin pasar por Claude)", mid))
            return {"ok": True, "id": mid, "publicidad": True}
        threading.Thread(target=clasificar_y_responder, args=(mid,), daemon=True).start()
        return {"ok": True, "id": mid}

    BAJA = re.compile(r"darse de baja|darte de baja|date de baja|cancelar (la |tu )?suscripci|anular (la )?suscripci|unsubscribe|"
                      r"no deseas recibir|no quieres recibir|ver (este correo |el correo |este email )?en (el|tu) navegador|view (it )?in (your )?browser|"
                      r"gestionar (tus )?preferencias|newsletter", re.I)
    NEGOCIO = re.compile(r"pedido|presupuesto|factura|albar[aá]n|vencimiento|recibo|reclamaci|pago|oferta para usted personalizada", re.I)

    def es_boletin(email, asunto, texto, adj):
        """Correo masivo: trae enlace de baja/«ver en el navegador», no trae PDF y el asunto no habla de pedidos ni facturas.
        También si ese remitente ya nos ha mandado 3 publicidades y nada útil."""
        if any((a.get("nombre") or "").lower().endswith(".pdf") for a in adj) or NEGOCIO.search(asunto or ""):
            return False
        if BAJA.search((texto or "")[-6000:]) or BAJA.search((texto or "")[:1500]):
            return True
        try:
            with con() as c:
                r = c.execute("SELECT SUM(clase='publicidad'), SUM(clase NOT IN ('publicidad','otro') AND clase IS NOT NULL) FROM mensajes WHERE de=?", (email,)).fetchone()
            return bool(r and (r[0] or 0) >= 3 and not (r[1] or 0))
        except Exception:
            return False

    # ---------- lectura directa de las cuentas (IMAP), sin n8n ----------
    cuentas_f = data_dir / "correo_cuentas.txt"
    if not cuentas_f.exists():
        cuentas_f.write_text(
            "# Cuentas de correo que lee el Panel Folder (una por línea). Formato:\n"
            "# correo;contraseña;servidor IMAP\n"
            "# Ejemplos de servidor: imap.ionos.es (IONOS) · imap.nominalia.com (Nominalia)\n"
            "# Quita la # del principio de cada línea que rellenes. El panel no marca los correos como leídos.\n"
            "#info@foldercastellon.es;CONTRASEÑA;imap.ionos.es\n", encoding="utf-8")
    ESTADO_IMAP = {}

    def leer_cuentas():
        out = []
        for l in cuentas_f.read_text(encoding="utf-8", errors="ignore").splitlines():
            l = l.strip()
            if not l or l.startswith("#"):
                continue
            p = [x.strip() for x in l.split(";")]
            if len(p) >= 3:
                out.append({"usuario": p[0], "clave": p[1], "servidor": p[2], "puerto": int(p[3]) if len(p) > 3 and p[3].isdigit() else 993})
        return out

    def dec(v):
        from email.header import decode_header, make_header
        try:
            return str(make_header(decode_header(v or "")))
        except Exception:
            return v or ""

    def revisar_cuenta(cta):
        import imaplib
        import email
        from email.utils import parsedate_to_datetime
        with con() as c:
            c.execute("CREATE TABLE IF NOT EXISTS imap_estado (cuenta TEXT PRIMARY KEY, uidvalidity TEXT, ultimo INTEGER)")
            st = c.execute("SELECT * FROM imap_estado WHERE cuenta=?", (cta["usuario"],)).fetchone()
        M = imaplib.IMAP4_SSL(cta["servidor"], cta["puerto"], timeout=60)
        try:
            M.login(cta["usuario"], cta["clave"])
            typ, d = M.select("INBOX", readonly=True)
            uv = ""
            try:
                uv = M.response("UIDVALIDITY")[1][0].decode()
            except Exception:
                pass
            if st and st["uidvalidity"] == uv:
                typ, d = M.uid("search", None, f"UID {int(st['ultimo']) + 1}:*")
            else:  # primera vez: solo los dos últimos días
                desde = time.strftime("%d-%b-%Y", time.gmtime(time.time() - 2 * 86400))
                typ, d = M.uid("search", None, f"SINCE {desde}")
            uids = [int(x) for x in (d[0] or b"").split()]
            if st and st["uidvalidity"] == uv:
                uids = [u for u in uids if u > int(st["ultimo"])]
            nuevos = 0
            for uid in sorted(uids)[:200]:
                typ, data = M.uid("fetch", str(uid), "(BODY.PEEK[])")
                raw = next((x[1] for x in data if isinstance(x, tuple)), None)
                if not raw:
                    continue
                msg = email.message_from_bytes(raw)
                texto, html, adj = "", "", []
                for part in msg.walk():
                    if part.is_multipart():
                        continue
                    fn = part.get_filename()
                    ct = part.get_content_type()
                    payload = part.get_payload(decode=True) or b""
                    if fn or part.get_content_disposition() == "attachment":
                        adj.append((dec(fn) or "adjunto", ct, payload))
                    elif ct == "text/plain" and not texto:
                        texto = payload.decode(part.get_content_charset() or "utf-8", "replace")
                    elif ct == "text/html" and not html:
                        html = payload.decode(part.get_content_charset() or "utf-8", "replace")
                try:
                    fecha = parsedate_to_datetime(msg.get("Date")).strftime("%d/%m/%Y %H:%M")
                except Exception:
                    fecha = msg.get("Date") or ""
                r = guardar({"de": dec(msg.get("From")), "cuenta": cta["usuario"], "asunto": dec(msg.get("Subject")), "fecha": fecha,
                             "texto": texto, "html": html, "message_id": (msg.get("Message-ID") or "").strip()}, adj)
                nuevos += 0 if r.get("repetido") else 1
                with lock, con() as c:
                    c.execute("INSERT OR REPLACE INTO imap_estado VALUES (?,?,?)", (cta["usuario"], uv, uid))
            if not uids:
                with lock, con() as c:
                    if not st or st["uidvalidity"] != uv:
                        typ, d = M.uid("search", None, "ALL")
                        todos = [int(x) for x in (d[0] or b"").split()]
                        c.execute("INSERT OR REPLACE INTO imap_estado VALUES (?,?,?)", (cta["usuario"], uv, max(todos) if todos else 0))
            return nuevos
        finally:
            try:
                M.logout()
            except Exception:
                pass

    def bucle_imap():
        while True:
            try:
                for cta in leer_cuentas():
                    try:
                        n = revisar_cuenta(cta)
                        ESTADO_IMAP[cta["usuario"]] = {"ok": True, "ultima": time.time(), "nuevos": n}
                    except Exception as e:
                        ESTADO_IMAP[cta["usuario"]] = {"ok": False, "ultima": time.time(), "error": str(e)[:200]}
            except Exception:
                pass
            time.sleep(120)
    threading.Thread(target=bucle_imap, daemon=True).start()

    @app.post("/api/correo/{mid}/releer")
    def releer(request: Request, mid: str):
        """Vuelve a leer un correo con Claude (p. ej. un aviso de recibo que llegó antes de apuntarse solos en Vencimientos)."""
        current_user(request)
        with con() as c:
            if not c.execute("SELECT 1 FROM mensajes WHERE id=?", (mid,)).fetchone():
                raise HTTPException(404, "Correo no encontrado")
        with con() as c:
            m0 = c.execute("SELECT nombre, asunto, texto FROM mensajes WHERE id=?", (mid,)).fetchone()
        if re.search(r"secretaria\s*ia", m0["nombre"] or "", re.I) or "Teléfono de origen" in (m0["texto"] or ""):
            procesar_llamada(mid)
        else:
            clasificar(mid)
        with con() as c:
            r = c.execute("SELECT clase, resumen, que_hacer FROM mensajes WHERE id=?", (mid,)).fetchone()
        return {"ok": True, "clase": r["clase"], "resumen": r["resumen"], "que_hacer": r["que_hacer"]}

    @app.get("/api/correo/cuentas")
    def cuentas(request: Request):
        current_user(request)
        cs = leer_cuentas()
        return [{"cuenta": c["usuario"], "servidor": c["servidor"], **ESTADO_IMAP.get(c["usuario"], {"ok": None})} for c in cs]

    @app.get("/api/correo")
    def lista(request: Request, estado: str = "pendientes", buscar: str = ""):
        current_user(request)
        q = "SELECT id, msgid, cuenta, de, nombre, asunto, fecha, clase, urgencia, resumen, que_hacer, estado, pedido, recibido, adjuntos, recordar FROM mensajes"
        if buscar.strip():   # búsqueda en todo el correo guardado, sin mirar el estado
            t = f"%{buscar.strip()}%"
            with con() as c:
                rs = [dict(r) for r in c.execute(q + " WHERE de LIKE ? OR nombre LIKE ? OR asunto LIKE ? OR resumen LIKE ? ORDER BY recibido DESC LIMIT 60",
                                                     (t, t, t, t)).fetchall()]
            for r in rs:
                r["adjuntos"] = [{"nombre": a["nombre"], "i": i, "doc": bool(a.get("doc_id"))} for i, a in enumerate(json.loads(r["adjuntos"] or "[]"))]
            return con_respuesta(rs)
        hoy = time.strftime("%Y-%m-%d")
        args = []
        utiles = "('pedido','presupuesto','copia_factura','factura_proveedor','albaran_proveedor')"   # el resto (llamadas IA, cierres, avisos, publicidad…) no sale aquí
        if estado == "pendientes":   # por hacer + los recordatorios que ya tocan
            q += f" WHERE (estado='clasificando' OR (estado='nuevo' AND clase IN {utiles}) OR (estado='recordar' AND recordar<=?))"; args = [hoy]
        elif estado == "recordar":
            q += " WHERE estado='recordar'"
        elif estado == "otros":
            q += f" WHERE estado='nuevo' AND (clase IS NULL OR clase NOT IN {utiles})"
        else:
            q += " WHERE estado NOT IN ('nuevo','clasificando','recordar')"
        with con() as c:
            rs = [dict(r) for r in c.execute(q + " ORDER BY recibido DESC LIMIT 300", args).fetchall()]
        # lo ya archivado en «Correo sin atender» no vuelve a salir aquí: se da por hecho
        if estado in ("pendientes", "recordar", "otros") and getattr(app.state, "seg_cerrados", None):
            try:
                cerr = app.state.seg_cerrados([r["msgid"] for r in rs])
            except Exception:
                cerr = set()
            if cerr:
                ids = [r["id"] for r in rs if r["msgid"] in cerr]
                with lock, con() as c:
                    c.executemany("UPDATE mensajes SET estado='hecho', usuario='sin_atender' WHERE id=?", [(i,) for i in ids])
                rs = [r for r in rs if r["msgid"] not in cerr]
        # facturas y albaranes de proveedor cuyo PDF ya está en Compras: se siguen allí (⚖️ Cuadre), aquí ya no hacen falta
        if estado == "pendientes":
            ids = []
            for r in rs:
                if r["clase"] in ("factura_proveedor", "albaran_proveedor"):
                    pdfs = [a for a in json.loads(r["adjuntos"] or "[]") if (a.get("nombre") or "").lower().endswith(".pdf")]
                    if pdfs and all(a.get("doc_id") for a in pdfs):
                        ids.append(r["id"])
            if ids:
                with lock, con() as c:
                    c.executemany("UPDATE mensajes SET estado='hecho', usuario='compras' WHERE id=?", [(i,) for i in ids])
                rs = [r for r in rs if r["id"] not in ids]
        orden = {"alta": 0, "media": 1, "baja": 2}
        for r in rs:
            r["adjuntos"] = [{"nombre": a["nombre"], "i": i, "doc": bool(a.get("doc_id"))} for i, a in enumerate(json.loads(r["adjuntos"] or "[]"))]
        if estado == "pendientes":
            rs.sort(key=lambda r: (orden.get(r["urgencia"], 1), -r["recibido"]))
        return con_respuesta(rs)

    @app.get("/api/correo/{mid}")
    def ver(mid: str, request: Request):
        current_user(request)
        with con() as c:
            r = c.execute("SELECT * FROM mensajes WHERE id=?", (mid,)).fetchone()
        if not r:
            raise HTTPException(404)
        d = dict(r)
        d["adjuntos"] = [{"nombre": a["nombre"], "i": i, "doc": bool(a.get("doc_id"))} for i, a in enumerate(json.loads(d["adjuntos"] or "[]"))]
        d["datos"] = json.loads(d["datos"]) if d.get("datos") else None
        return con_respuesta([d])[0]

    @app.get("/api/correo/{mid}/adjunto/{i}")
    def adjunto(mid: str, i: int, request: Request):
        current_user(request)
        with con() as c:
            r = c.execute("SELECT adjuntos FROM mensajes WHERE id=?", (mid,)).fetchone()
        a = json.loads(r["adjuntos"])[i] if r else None
        if not a:
            raise HTTPException(404)
        return Response((carpeta / a["fichero"]).read_bytes(), media_type=a.get("mime") or "application/octet-stream",
                        headers={"Content-Disposition": f'inline; filename="{a["nombre"]}"'})

    @app.post("/api/correo/{mid}/reenviar")
    async def reenviar(mid: str, request: Request):
        """{para, nota}: reenvía un correo de pedidos@ (con sus adjuntos) desde info@ — p. ej. a almacén — y lo deja como hecho."""
        import html as _h
        u = current_user(request)
        b = await request.json()
        para = (b.get("para") or "").strip()
        if not re.fullmatch(r"[\w.+\-]+@[\w\-]+\.[\w.\-]+", para):
            raise HTTPException(400, "Revisa el correo del destinatario")
        with con() as c:
            m = c.execute("SELECT * FROM mensajes WHERE id=?", (mid,)).fetchone()
        if not m:
            raise HTTPException(404)
        att = []
        for a in json.loads(m["adjuntos"] or "[]"):
            try:
                datos = (carpeta / a["fichero"]).read_bytes()
                r = odoo.call("ir.attachment", "create", [DISTRI], vals_list=[{"name": a["nombre"], "datas": base64.b64encode(datos).decode(),
                                                                             "mimetype": a.get("mime") or "application/octet-stream"}])
                att.append(r[0] if isinstance(r, list) else r)
            except Exception:
                pass
        nota = (b.get("nota") or "").strip()
        cuerpo = ((f"<p>{_h.escape(nota).replace(chr(10), '<br>')}</p>" if nota else "") +
                  f"<p style='color:#666'>---------- Mensaje reenviado ----------<br>De: {_h.escape(m['nombre'] or '')} &lt;{_h.escape(m['de'] or '')}&gt;<br>"
                  f"Fecha: {_h.escape(m['fecha'] or '')}<br>Asunto: {_h.escape(m['asunto'] or '')}<br>Para: {_h.escape(m['cuenta'] or '')}</p>"
                  f"<div>{_h.escape(m['texto'] or '').replace(chr(10), '<br>')}</div>")
        vals = {"subject": "Fwd: " + re.sub(r"^\s*(fwd?|rv)\s*:\s*", "", m["asunto"] or "", flags=re.I), "email_from": "Folder Castellón <info@foldercastellon.es>",
                "reply_to": "info@foldercastellon.es", "email_to": para, "body_html": cuerpo, "auto_delete": False, "attachment_ids": [[6, 0, att]]}
        r = odoo.call("mail.mail", "create", [DISTRI], vals_list=[vals])
        r = r[0] if isinstance(r, list) else r
        odoo.call("mail.mail", "send", [DISTRI], ids=[r])
        with lock, con() as c:
            c.execute("UPDATE mensajes SET estado='hecho', usuario=? WHERE id=?", (u, mid))
        return {"ok": True, "adjuntos": len(att)}

    @app.post("/api/correo/{mid}/a_almacen")
    async def a_almacen(mid: str, request: Request):
        """Pasa este correo a la bandeja de almacén del panel (sin email) y lo deja como hecho aquí."""
        u = current_user(request)
        b = await request.json()
        with con() as c:
            m = c.execute("SELECT msgid FROM mensajes WHERE id=?", (mid,)).fetchone()
        if not m or not m["msgid"]:
            raise HTTPException(404)
        f = getattr(app.state, "seg_a_almacen_msgid", None)
        if not f:
            raise HTTPException(503, "Correo sin atender no está en marcha")
        f(m["msgid"], (b.get("nota") or "").strip()[:1000], u)
        with lock, con() as c:
            c.execute("UPDATE mensajes SET estado='hecho', usuario=? WHERE id=?", (u, mid))
        return {"ok": True}

    @app.post("/api/correo/{mid}/estado")
    async def estado(mid: str, request: Request):
        u = current_user(request)
        b = await request.json()
        e = b.get("estado")
        if e not in ("nuevo", "hecho", "descartado", "recordar"):
            raise HTTPException(400)
        rec = (b.get("recordar") or "")[:10] if e == "recordar" else None
        if e == "recordar" and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", rec or ""):
            raise HTTPException(400, "Fecha no válida")
        ids = b.get("ids") or [mid]
        with lock, con() as c:
            for i in ids:
                c.execute("UPDATE mensajes SET estado=?, usuario=?, recordar=? WHERE id=?", (e, u, rec, i))
            mids = [r["msgid"] for r in c.execute(f"SELECT msgid FROM mensajes WHERE id IN ({','.join('?' * len(ids))})", ids).fetchall()] if ids else []
        if getattr(app.state, "seg_marcar", None):   # mismo estado en «Correo sin atender»
            try:
                app.state.seg_marcar(mids, "hecho" if e == "hecho" else e, rec, u)
            except Exception:
                pass
        return {"ok": True, "n": len(ids)}

    # ---------- respuesta automática de «hemos recibido su correo» (pedidos y presupuestos de clientes) ----------
    LOGO = "https://www.foldercastellon.com/web/image/website/1/logo"
    AUTO_TXT = {
        "pedido": ("Hemos recibido su pedido · Folder Castellón", "PEDIDO RECIBIDO", "#2b8a3e", "Hemos recibido su pedido",
                   ["Estimado/a cliente:", "Le confirmamos que su correo con el pedido <b>ha llegado correctamente</b>. Ya lo estamos revisando para pasarlo a preparación.",
                    "Si tenemos alguna duda sobre algún artículo o cantidad, nos pondremos en contacto con usted. En cuanto el pedido esté en marcha le enviaremos la confirmación con el detalle de los artículos."]),
        "presupuesto": ("Hemos recibido su solicitud de presupuesto · Folder Castellón", "SOLICITUD DE PRESUPUESTO", "#F39200", "Hemos recibido su solicitud de presupuesto",
                        ["Estimado/a cliente:", "Le confirmamos que su solicitud <b>ha llegado correctamente</b>. La hemos pasado al departamento que corresponde y <b>en breve le responderemos</b> con nuestra propuesta.",
                         "Si necesitamos algún dato más (medidas, cantidades, colores, plazos…), nos pondremos en contacto con usted."]),
    }

    def asunto_base(a):
        a = re.sub(r"^\s*((re|rv|fw|fwd|reenv[ií]o|respuesta)\s*:\s*)+", "", a or "", flags=re.I)
        return re.sub(r"\s+", " ", a).strip().lower()[:150]

    def html_auto(clase, asunto, fecha):
        t = AUTO_TXT[clase]
        ps = "".join(f'<p style="margin:0 0 14px">{p}</p>' for p in t[4])
        import html as _h
        return f"""<div style="background:#f3f1f4;padding:24px 12px;font-family:Arial,Helvetica,sans-serif">
 <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:600px;margin:0 auto;background:#ffffff;border-radius:10px;overflow:hidden;border:1px solid #e6e6e6">
  <tr><td style="padding:22px 28px 14px;border-bottom:4px solid #F39200"><img src="{LOGO}" alt="Folder Castellón" style="height:60px"></td></tr>
  <tr><td style="padding:26px 28px 8px;color:#333333;font-size:15px;line-height:1.55">
    <div style="display:inline-block;background:{t[2]};color:#fff;font-size:12px;font-weight:bold;letter-spacing:.5px;padding:4px 10px;border-radius:12px;margin-bottom:14px">{t[1]}</div>
    <h1 style="font-size:21px;color:#5B2D82;margin:0 0 16px">{t[3]}</h1>
    {ps}
    <div style="background:#f3f1f4;border-left:4px solid #5B2D82;border-radius:6px;padding:10px 14px;margin:6px 0 18px;font-size:13px;color:#666666">
      <b style="color:#333">Su correo:</b> «{_h.escape(asunto or "(sin asunto)")}»<br>Recibido el {fecha}</div>
    <p style="margin:0 0 4px">Gracias por confiar en nosotros.</p>
    <p style="margin:0 0 22px"><b style="color:#5B2D82">Folder Castellón</b></p>
  </td></tr>
  <tr><td style="background:#5B2D82;color:#ffffff;padding:16px 28px;font-size:12.5px;line-height:1.6">
    <b>Folder Castellón</b> · Mucho más que papelería<br>
    &#9742; 964 27 04 31 &nbsp;·&nbsp; WhatsApp 673 10 96 93 &nbsp;·&nbsp; info@foldercastellon.es &nbsp;·&nbsp; <span style="color:#F39200">www.foldercastellon.com</span></td></tr>
  <tr><td style="padding:10px 28px;font-size:11px;color:#888888;text-align:center">Este es un aviso automático de recepción. Puede responder a este correo si necesita añadir o cambiar algo.</td></tr>
 </table></div>"""

    def copia_para(m):
        """Copia de nuestras respuestas automáticas al buzón que recibió el correo: así se ve en el hilo, en el correo de Juan."""
        c = (m["cuenta"] or "").strip().lower()
        return c if re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", c) and propio(c) else "info@foldercastellon.es"

    def con_respuesta(rs):
        """Marca en cada correo si ya se le ha contestado solo (acuse, copia de factura, aviso de sin facturar)."""
        ids = [r["id"] for r in rs]
        if not ids:
            return rs
        try:
            with con() as c:
                c.execute("CREATE TABLE IF NOT EXISTS auto_resp (clave TEXT PRIMARY KEY, mid TEXT, para TEXT, clase TEXT, cuando REAL, estado TEXT)")
                ar = {}
                for i in range(0, len(ids), 400):
                    part = ids[i:i + 400]
                    for a in c.execute(f"SELECT mid, clase, cuando, estado FROM auto_resp WHERE mid IN ({','.join('?' * len(part))})", part).fetchall():
                        ar[a["mid"]] = a
        except Exception:
            return rs
        for r in rs:
            a = ar.get(r["id"])
            if not a or not a["estado"] or a["estado"].startswith(("error", "enviando")):
                continue
            h = time.strftime("%d/%m %H:%M", time.localtime(a["cuando"]))
            e = a["estado"]
            r["respondido"] = (f"Se le enviaron solas las facturas ({e[9:]}) el {h}" if e.startswith("enviado:") else
                               f"Se le avisó de que está sin facturar ({e[14:]}) el {h}" if e.startswith("sin facturar") else
                               f"Se le contestó solo que hemos recibido su consulta, el {h}" if e == "acuse" else
                               f"Se le contestó solo que hemos recibido su {'pedido' if a['clase'] == 'pedido' else 'solicitud de presupuesto' if a['clase'] == 'presupuesto' else 'correo'}, el {h}")
        return rs

    # nuestras propias respuestas automáticas (la copia que nos llega): no son correos para atender
    RX_NUESTRAS = re.compile(r"^(hemos recibido su |copia de su factura|copia de sus facturas|su pedido está pendiente de facturar|su pedido .* está en preparación)", re.I)

    def auto_respuesta(mid):
        with con() as c:
            c.execute("CREATE TABLE IF NOT EXISTS auto_resp (clave TEXT PRIMARY KEY, mid TEXT, para TEXT, clase TEXT, cuando REAL, estado TEXT)")
            m = c.execute("SELECT * FROM mensajes WHERE id=?", (mid,)).fetchone()
        if not m or m["clase"] not in AUTO_TXT or m["estado"] == "hecho" or (m["pedido"] or ""):
            return
        de = (m["de"] or "").strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", de) or propio(de) or re.search(r"no-?reply|noreply|mailer-daemon|postmaster|notific", de):
            return
        if "@" not in (m["cuenta"] or "@"):   # WhatsApp, llamadas…: solo correos
            return
        if re.match(r"^\s*(re|rv)\s*:", m["asunto"] or "", re.I):   # respuesta dentro de una conversación ya abierta
            return
        clave = de + "|" + asunto_base(m["asunto"])
        with lock, con() as c:
            if c.execute("SELECT 1 FROM auto_resp WHERE clave=? AND cuando > ?", (clave, time.time() - 30 * 86400)).fetchone():
                return
            c.execute("INSERT OR REPLACE INTO auto_resp VALUES (?,?,?,?,?,?)", (clave, mid, de, m["clase"], time.time(), "enviando"))
        try:
            fecha = time.strftime("%d/%m/%Y a las %H:%M", time.localtime(m["recibido"] or time.time()))
            asunto = AUTO_TXT[m["clase"]][0]
            vals = {"subject": asunto, "email_from": "Folder Castellón <info@foldercastellon.es>", "reply_to": "info@foldercastellon.es",
                    "email_to": de, "body_html": html_auto(m["clase"], m["asunto"], fecha), "auto_delete": False, "email_cc": copia_para(m)}
            if m["msgid"]:
                vals["headers"] = repr({"In-Reply-To": m["msgid"], "References": m["msgid"], "Auto-Submitted": "auto-replied"})
            r = odoo.call("mail.mail", "create", [DISTRI], vals_list=[vals])
            r = r[0] if isinstance(r, list) else r
            odoo.call("mail.mail", "send", [DISTRI], ids=[r])
            est = "enviado"
        except Exception as e:
            est = f"error: {e}"[:200]
            print("[correo] respuesta automática", mid, e, flush=True)
        with lock, con() as c:
            c.execute("UPDATE auto_resp SET estado=? WHERE clave=?", (est, clave))

    @app.post("/api/correo/auto_prueba")
    async def auto_prueba(request: Request):
        """{clase, para}: manda una respuesta automática de prueba a una dirección nuestra."""
        current_user(request)
        b = await request.json()
        para = (b.get("para") or "info@foldercastellon.es").strip().lower()
        if not propio(para):
            raise HTTPException(400, "Las pruebas solo a direcciones nuestras")
        cl = b.get("clase") if b.get("clase") in AUTO_TXT else "pedido"

        def run():
            vals = {"subject": "[PRUEBA] " + AUTO_TXT[cl][0], "email_from": "Folder Castellón <info@foldercastellon.es>", "reply_to": "info@foldercastellon.es",
                    "email_to": para, "body_html": html_auto(cl, "Pedido material oficina diciembre", time.strftime("%d/%m/%Y a las %H:%M")), "auto_delete": False,
                    "headers": repr({"Auto-Submitted": "auto-replied"})}
            r = odoo.call("mail.mail", "create", [DISTRI], vals_list=[vals])
            r = r[0] if isinstance(r, list) else r
            odoo.call("mail.mail", "send", [DISTRI], ids=[r])
            return {"ok": True, "para": para}
        return guard(run)

    def clasificar_y_responder(mid):
        clasificar(mid)
        try:
            with con() as c:
                r = c.execute("SELECT clase FROM mensajes WHERE id=?", (mid,)).fetchone()
            if r and r["clase"] == "copia_factura":
                copia_auto(mid)
            else:
                auto_respuesta(mid)
        except Exception as e:
            print("[correo] auto_respuesta", e, flush=True)

    # ---------- copias de factura que piden los clientes ----------
    EMP = [1, 2, 4, 5]
    VIP = "https://vip.foldercastellon.com"
    web = httpx.Client(timeout=60, follow_redirects=True)
    RX_MAIL = re.compile(r"[\w.+\-]+@[\w\-]+\.[\w.\-]+")

    def eur(x):
        return f"{x:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") + " €"

    def con_cif(coms):
        coms = set(coms)
        if not coms:
            return coms
        for c in odoo.search_read("res.partner", [("id", "in", list(coms))], ["vat"], EMP):
            v = re.sub(r"^ES", "", (c.get("vat") or "").upper().replace(" ", ""))
            if v:
                for o in odoo.search_read("res.partner", ["|", ("vat", "=ilike", v), ("vat", "=ilike", "ES" + v)], ["commercial_partner_id"], EMP, limit=20):
                    coms.add(o["commercial_partner_id"][0])
        return coms

    def clientes_del_email(email):
        """Fichas de cliente que tienen ESE email (la empresa o uno de sus contactos), más sus otras fichas con el mismo CIF."""
        email = (email or "").lower().strip()
        if not email:
            return set()
        ps = odoo.search_read("res.partner", [("email", "ilike", email)], ["commercial_partner_id", "email"], EMP, limit=30)
        coms = {p["commercial_partner_id"][0] for p in ps if email in [e.lower() for e in RX_MAIL.findall(p.get("email") or "")]}
        return con_cif(coms)

    def facturas_de(coms, dias=730):
        if not coms:
            return []
        desde = time.strftime("%Y-%m-%d", time.localtime(time.time() - dias * 86400))
        return odoo.search_read("account.move", [("partner_id", "child_of", list(coms)), ("move_type", "in", ["out_invoice", "out_refund"]),
                                                 ("state", "=", "posted"), ("invoice_date", ">=", desde)],
                                ["name", "invoice_date", "amount_total", "move_type", "invoice_origin", "ref", "company_id", "partner_id", "payment_state"],
                                EMP, limit=400, order="invoice_date desc, id desc")

    def ultimo_num(t):
        g = re.findall(r"\d+", t or "")
        return g[-1].lstrip("0") if g else ""

    def casan(fs, pet):
        """Las facturas que encajan con lo que pide (número, mes, pedido, importe o «la última»)."""
        pet = pet or {}
        out = []
        for f in fs:
            ok = False
            for n in pet.get("numeros") or []:
                n = str(n)
                un = ultimo_num(n)
                if un and un == ultimo_num(f["name"]) and all(a in f["name"] for a in re.findall(r"20\d\d", n)):
                    ok = True
            for p in pet.get("pedidos") or []:
                p = str(p).strip().lower()
                if len(p) >= 4 and (p in (f.get("invoice_origin") or "").lower() or p in (f.get("ref") or "").lower()):
                    ok = True
            for mth in pet.get("meses") or []:
                if re.fullmatch(r"\d{4}-\d{2}", str(mth)) and (f.get("invoice_date") or "").startswith(str(mth)):
                    ok = True
            for x in pet.get("importes") or []:
                try:
                    if abs(abs(f["amount_total"]) - abs(float(x))) < 0.02:
                        ok = True
                except Exception:
                    pass
            if ok:
                out.append(f)
        # pedidos (S01234) y albaranes (AC/OUT/01602…): su factura por el enlace del pedido, aunque la factura no lleve «origen»
        refs = [str(x).strip() for x in (pet.get("pedidos") or []) + (pet.get("albaranes") or []) if str(x).strip()]
        if refs and fs:
            try:
                ids = set()
                sos = odoo.search_read("sale.order", [("name", "in", [r.upper() for r in refs])], ["invoice_ids"], EMP, limit=20)
                pks = odoo.search_read("stock.picking", [("name", "in", [r.upper() for r in refs])], ["sale_id"], EMP, limit=20)
                sids = [p["sale_id"][0] for p in pks if p.get("sale_id")]
                if sids:
                    sos += odoo.search_read("sale.order", [("id", "in", sids)], ["invoice_ids"], EMP, limit=20)
                for so in sos:
                    ids.update(so["invoice_ids"])
                ya = {f["id"] for f in out}
                out += [f for f in fs if f["id"] in ids and f["id"] not in ya]   # solo facturas de ESE cliente (fs ya es del remitente)
            except Exception as e:
                print("[correo] copia por pedido/albarán", e, flush=True)
        if not out and pet.get("ultima") and fs:
            out = [fs[0]]
        return out

    def tiene_vip(email):
        try:
            return bool(odoo.search_read("res.users", [("login", "=ilike", (email or "").strip())], ["id"], EMP, limit=1))
        except Exception:
            return False

    def caja_vip(con_acceso):
        if con_acceso:
            t = ("Recuerde que en su <b>Zona VIP</b> puede consultar cuando quiera el estado de sus pedidos y albaranes y <b>descargarse sus facturas</b>. "
                 "Entre con su email y la contraseña de nuestra web, o pida que le enviemos un código de acceso a su correo.")
        else:
            t = ("Hemos creado en nuestra web una <b>Zona VIP para clientes</b>, donde puede ver la situación de sus pedidos y <b>descargarse sus facturas</b> cuando lo necesite. "
                 "Si quiere acceso, <b>responda a este correo indicándolo</b> y se lo activamos.")
        return (f'<div style="background:#fff7ec;border:1px solid #F39200;border-radius:8px;padding:14px 16px;margin:4px 0 20px">'
                f'<div style="font-weight:bold;color:#5B2D82;font-size:15px;margin-bottom:6px">&#11088; Zona VIP de Folder Castellón</div>'
                f'<div style="font-size:13.5px;color:#444">{t}</div>'
                f'<a href="{VIP}" style="display:inline-block;margin-top:10px;background:#5B2D82;color:#fff;text-decoration:none;font-weight:bold;font-size:13px;padding:8px 16px;border-radius:6px">Entrar en la Zona VIP</a></div>')

    def marco(badge, color, titulo, cuerpo, pie):
        return f"""<div style="background:#f3f1f4;padding:24px 12px;font-family:Arial,Helvetica,sans-serif">
 <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:600px;margin:0 auto;background:#ffffff;border-radius:10px;overflow:hidden;border:1px solid #e6e6e6">
  <tr><td style="padding:22px 28px 14px;border-bottom:4px solid #F39200"><img src="{LOGO}" alt="Folder Castellón" style="height:60px"></td></tr>
  <tr><td style="padding:26px 28px 8px;color:#333333;font-size:15px;line-height:1.55">
    <div style="display:inline-block;background:{color};color:#fff;font-size:12px;font-weight:bold;letter-spacing:.5px;padding:4px 10px;border-radius:12px;margin-bottom:14px">{badge}</div>
    <h1 style="font-size:21px;color:#5B2D82;margin:0 0 16px">{titulo}</h1>
    {cuerpo}
    <p style="margin:0 0 4px">Gracias por confiar en nosotros.</p>
    <p style="margin:0 0 22px"><b style="color:#5B2D82">Folder Castellón</b></p>
  </td></tr>
  <tr><td style="background:#5B2D82;color:#ffffff;padding:16px 28px;font-size:12.5px;line-height:1.6">
    <b>Folder Castellón</b> · Mucho más que papelería<br>
    &#9742; 964 27 04 31 &nbsp;·&nbsp; WhatsApp 673 10 96 93 &nbsp;·&nbsp; info@foldercastellon.es &nbsp;·&nbsp; <span style="color:#F39200">www.foldercastellon.com</span></td></tr>
  <tr><td style="padding:10px 28px;font-size:11px;color:#888888;text-align:center">{pie}</td></tr>
 </table></div>"""

    def html_copia(fs, con_acceso):
        import html as _h
        filas = "".join(f'<tr><td style="padding:7px 10px;border-bottom:1px solid #eee"><b>{_h.escape(f["name"])}</b></td>'
                        f'<td style="padding:7px 10px;border-bottom:1px solid #eee">{(f.get("invoice_date") or "")[8:10]}/{(f.get("invoice_date") or "")[5:7]}/{(f.get("invoice_date") or "")[:4]}</td>'
                        f'<td style="padding:7px 10px;border-bottom:1px solid #eee;text-align:right">{eur(f["amount_total"] * (-1 if f["move_type"] == "out_refund" else 1))}</td></tr>' for f in fs)
        una = len(fs) == 1
        cuerpo = (f'<p style="margin:0 0 14px">Estimado/a cliente:</p>'
                  f'<p style="margin:0 0 14px">Como nos ha solicitado, le adjuntamos {"la copia de su factura" if una else "las copias de sus facturas"} en PDF:</p>'
                  f'<table role="presentation" cellpadding="0" cellspacing="0" style="width:100%;border-collapse:collapse;font-size:14px;margin:0 0 18px">'
                  f'<tr style="background:#f3f1f4;color:#5B2D82"><th style="padding:7px 10px;text-align:left">Factura</th><th style="padding:7px 10px;text-align:left">Fecha</th><th style="padding:7px 10px;text-align:right">Importe</th></tr>{filas}</table>'
                  f'<p style="margin:0 0 14px">Si necesita alguna otra factura o tiene cualquier duda, puede responder a este mismo correo.</p>' + caja_vip(con_acceso))
        return marco("COPIA DE FACTURA" if una else "COPIA DE FACTURAS", "#5B2D82", "Aquí tiene " + ("su factura" if una else "sus facturas"), cuerpo,
                     "Las facturas van adjuntas en PDF a este correo.")

    def html_acuse(asunto, fecha, con_acceso):
        import html as _h
        cuerpo = ('<p style="margin:0 0 14px">Estimado/a cliente:</p>'
                  '<p style="margin:0 0 14px">Hemos recibido <b>correctamente</b> su consulta sobre facturas. La estamos revisando y <b>en breve le enviaremos</b> la documentación que nos pide.</p>'
                  f'<div style="background:#f3f1f4;border-left:4px solid #5B2D82;border-radius:6px;padding:10px 14px;margin:6px 0 18px;font-size:13px;color:#666666">'
                  f'<b style="color:#333">Su correo:</b> «{_h.escape(asunto or "(sin asunto)")}»<br>Recibido el {fecha}</div>' + caja_vip(con_acceso))
        return marco("CONSULTA RECIBIDA", "#F39200", "Hemos recibido su consulta", cuerpo,
                     "Este es un aviso automático de recepción. Puede responder a este correo si necesita añadir algo.")

    def pdf_factura(fid, cid):
        from .odoo import pdf_oficial
        pdf_oficial(odoo, fid, cid)   # si no, sale «Factura proforma»
        url = odoo.call("account.move", "get_portal_url", EMP, ids=[fid], report_type="pdf", download=True)
        if isinstance(url, list):
            url = url[0]
        r = web.get(odoo.url + url)
        from .odoo import pdf_de
        pdf = pdf_de(r.content) if r.status_code == 200 else None
        if not pdf:
            raise RuntimeError("no se pudo sacar el PDF")
        return pdf

    def pedidos_sin_facturar(pet, coms):
        """Pedidos/albaranes que cita el cliente, de ESE cliente, servidos o no, que aún no tienen factura."""
        refs = [str(x).strip().upper() for x in (pet.get("pedidos") or []) + (pet.get("albaranes") or []) if str(x).strip()]
        if not refs:
            return []
        sos = odoo.search_read("sale.order", [("name", "in", refs)], ["id"], EMP, limit=20)
        pks = odoo.search_read("stock.picking", [("name", "in", refs)], ["sale_id"], EMP, limit=20)
        sids = list({x["id"] for x in sos} | {p["sale_id"][0] for p in pks if p.get("sale_id")})
        if not sids:
            return []
        out = []
        for so in odoo.search_read("sale.order", [("id", "in", sids), ("state", "=", "sale")],
                                   ["name", "partner_id", "invoice_ids", "invoice_status", "picking_ids", "company_id", "amount_total"], EMP):
            cp = odoo.search_read("res.partner", [("id", "=", so["partner_id"][0])], ["commercial_partner_id"], EMP)[0]["commercial_partner_id"][0]
            if cp not in coms:
                continue   # no es de quien escribe
            vivas = odoo.search_read("account.move", [("id", "in", so["invoice_ids"]), ("state", "=", "posted"), ("move_type", "=", "out_invoice")], ["id"], EMP) if so["invoice_ids"] else []
            if vivas:
                continue
            albs = odoo.search_read("stock.picking", [("id", "in", so["picking_ids"]), ("state", "=", "done")], ["name"], EMP) if so["picking_ids"] else []
            out.append({"id": so["id"], "pedido": so["name"], "albaranes": ", ".join(a["name"] for a in albs), "cliente": so["partner_id"][1],
                        "empresa": so["company_id"][0], "total": so["amount_total"]})
        return out

    def html_sin_facturar(xs, con_acceso):
        import html as _h
        filas = "".join(f'<tr><td style="padding:7px 10px;border-bottom:1px solid #eee"><b>{_h.escape(x["pedido"])}</b></td>'
                        f'<td style="padding:7px 10px;border-bottom:1px solid #eee">{_h.escape(x["albaranes"] or "—")}</td></tr>' for x in xs)
        una = len(xs) == 1
        cuerpo = ('<p style="margin:0 0 14px">Estimado/a cliente:</p>'
                  f'<p style="margin:0 0 14px">Hemos recibido su petición. {"El pedido que nos indica todavía <b>no está facturado</b>" if una else "Los pedidos que nos indica todavía <b>no están facturados</b>"}:</p>'
                  f'<table role="presentation" cellpadding="0" cellspacing="0" style="width:100%;border-collapse:collapse;font-size:14px;margin:0 0 18px">'
                  f'<tr style="background:#f3f1f4;color:#5B2D82"><th style="padding:7px 10px;text-align:left">Pedido</th><th style="padding:7px 10px;text-align:left">Albarán</th></tr>{filas}</table>'
                  '<p style="margin:0 0 14px">Hemos pasado nota a nuestro <b>departamento contable</b> y le enviaremos la factura <b>a la mayor brevedad</b>.</p>' + caja_vip(con_acceso))
        return marco("PENDIENTE DE FACTURAR", "#F39200", "Su factura está en camino", cuerpo,
                     "Aviso automático. Puede responder a este correo si necesita añadir algo.")

    def enviar_copia(fs, para, msgid=None, quien="automático", cc=""):
        """Manda las facturas en PDF (desde info@) y lo deja anotado en cada factura."""
        att = []
        for f in fs:
            cid = f["company_id"][0]
            pdf = pdf_factura(f["id"], cid)
            a = odoo.call("ir.attachment", "create", [cid], vals_list=[{"name": re.sub(r"[^\w\-]", "_", f["name"]) + ".pdf", "datas": base64.b64encode(pdf).decode(),
                                                                      "mimetype": "application/pdf", "res_model": "account.move", "res_id": f["id"]}])
            att.append(a[0] if isinstance(a, list) else a)
        vals = {"subject": ("Copia de su factura " + fs[0]["name"] if len(fs) == 1 else f"Copia de sus facturas ({len(fs)})") + " · Folder Castellón",
                "email_from": "Folder Castellón <info@foldercastellon.es>", "reply_to": "info@foldercastellon.es", "email_to": para,
                "body_html": html_copia(fs, tiene_vip(para)), "auto_delete": False, "attachment_ids": [[6, 0, att]]}
        if cc:
            vals["email_cc"] = cc
        if msgid:
            vals["headers"] = repr({"In-Reply-To": msgid, "References": msgid})
        cs = [DISTRI] + sorted({f["company_id"][0] for f in fs} - {DISTRI})   # los PDF están en la empresa de cada factura
        r = odoo.call("mail.mail", "create", cs, vals_list=[vals])
        r = r[0] if isinstance(r, list) else r
        odoo.call("mail.mail", "send", cs, ids=[r])
        for f in fs:
            try:
                odoo.call("account.move", "message_post", [f["company_id"][0]], ids=[f["id"]],
                          body=f"Copia de la factura enviada por correo a {para} desde el panel ({quien}).", message_type="comment", subtype_xmlid="mail.mt_note")
            except Exception:
                pass

    def copia_auto(mid):
        with con() as c:
            c.execute("CREATE TABLE IF NOT EXISTS auto_resp (clave TEXT PRIMARY KEY, mid TEXT, para TEXT, clase TEXT, cuando REAL, estado TEXT)")
            m = c.execute("SELECT * FROM mensajes WHERE id=?", (mid,)).fetchone()
        if not m or m["estado"] == "hecho":
            return
        de = (m["de"] or "").strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", de) or propio(de) or re.search(r"no-?reply|noreply|mailer-daemon|postmaster|notific", de):
            return
        if "@" not in (m["cuenta"] or "@"):
            return
        clave = "copia|" + mid
        with lock, con() as c:
            if c.execute("SELECT 1 FROM auto_resp WHERE clave=?", (clave,)).fetchone():
                return
            if c.execute("SELECT COUNT(*) FROM auto_resp WHERE para=? AND clase='copia_factura' AND cuando > ?", (de, time.time() - 86400)).fetchone()[0] >= 5:
                return   # freno: no más de 5 respuestas al día al mismo remitente
            c.execute("INSERT INTO auto_resp VALUES (?,?,?,?,?,?)", (clave, mid, de, "copia_factura", time.time(), "enviando"))
        datos = json.loads(m["datos"] or "{}")
        pet = dict(datos.get("peticion") or {})
        texto = " ".join([m["asunto"] or "", m["resumen"] or ""])
        pet["albaranes"] = list({*(pet.get("albaranes") or []), *re.findall(r"\b[A-Z]{2,5}/OUT/\d{3,6}\b", texto.upper())})
        pet["pedidos"] = list({*(pet.get("pedidos") or []), *re.findall(r"\bS\d{5}\b", texto.upper())})
        fs, coms = [], set()
        try:
            coms = clientes_del_email(de)
            fs = casan(facturas_de(coms), pet) if coms else []
        except Exception as e:
            print("[correo] copia buscar", mid, e, flush=True)
        sin_fac = []
        if not fs:
            try:
                sin_fac = pedidos_sin_facturar(pet, coms) if coms else []
            except Exception as e:
                print("[correo] copia sin facturar", mid, e, flush=True)
        try:
            if sin_fac:
                # lo que pide aún no está facturado: se le dice al cliente y se pasa nota a contabilidad
                vals = {"subject": "Su pedido está pendiente de facturar · Folder Castellón", "email_from": "Folder Castellón <info@foldercastellon.es>",
                        "reply_to": "info@foldercastellon.es", "email_to": de, "body_html": html_sin_facturar(sin_fac, tiene_vip(de)), "auto_delete": False, "email_cc": copia_para(m)}
                if m["msgid"]:
                    vals["headers"] = repr({"In-Reply-To": m["msgid"], "References": m["msgid"], "Auto-Submitted": "auto-replied"})
                r = odoo.call("mail.mail", "create", [DISTRI], vals_list=[vals])
                odoo.call("mail.mail", "send", [DISTRI], ids=[r[0] if isinstance(r, list) else r])
                refs = ", ".join(x["pedido"] + (f" ({x['albaranes']})" if x["albaranes"] else "") for x in sin_fac)
                nota_int = (f'<p>El cliente <b>{sin_fac[0]["cliente"]}</b> ({de}) pide la factura de <b>{refs}</b>, que todavía <b>no está facturado</b>.</p>'
                            f'<p>Ya se le ha contestado que le enviaremos la factura a la mayor brevedad. Cuando esté hecha, enviádsela a {de}.</p>'
                            f'<p>Asunto de su correo: «{m["asunto"] or ""}»</p><p>— Aviso automático del panel</p>')
                r = odoo.call("mail.mail", "create", [DISTRI], vals_list=[{"subject": f"Facturar y enviar: {refs} · lo pide el cliente",
                                                                          "email_from": "Folder Castellón <info@foldercastellon.es>", "email_to": "contabilidad@foldercastellon.es",
                                                                          "body_html": nota_int, "auto_delete": False}])
                odoo.call("mail.mail", "send", [DISTRI], ids=[r[0] if isinstance(r, list) else r])
                for x in sin_fac:
                    try:
                        odoo.call("sale.order", "message_post", [x["empresa"]], ids=[x["id"]], body=f"El cliente pide la factura ({de}). Pendiente de facturar y enviársela.",
                                  message_type="comment", subtype_xmlid="mail.mt_note")
                    except Exception:
                        pass
                est, estado = "sin facturar: " + refs, "nuevo"
                nota = f"Sin facturar todavía ({refs}). Al cliente se le ha dicho que se la enviaremos y se ha avisado a contabilidad. Cuando esté facturado: «📄 Enviar facturas»"
            elif fs and len(fs) <= 10:
                enviar_copia(fs, de, m["msgid"], cc=copia_para(m))
                est, estado = "enviado: " + ", ".join(f["name"] for f in fs), "hecho"
                nota = "Enviadas solas: " + ", ".join(f["name"] for f in fs)
                datos["enviadas"] = [f["name"] for f in fs]
            else:
                fecha = time.strftime("%d/%m/%Y a las %H:%M", time.localtime(m["recibido"] or time.time()))
                vals = {"subject": "Hemos recibido su consulta sobre facturas · Folder Castellón", "email_from": "Folder Castellón <info@foldercastellon.es>",
                        "reply_to": "info@foldercastellon.es", "email_to": de, "body_html": html_acuse(m["asunto"], fecha, tiene_vip(de)), "auto_delete": False, "email_cc": copia_para(m)}
                if m["msgid"]:
                    vals["headers"] = repr({"In-Reply-To": m["msgid"], "References": m["msgid"], "Auto-Submitted": "auto-replied"})
                r = odoo.call("mail.mail", "create", [DISTRI], vals_list=[vals])
                odoo.call("mail.mail", "send", [DISTRI], ids=[r[0] if isinstance(r, list) else r])
                est, estado = "acuse", "nuevo"
                nota = ("Se le ha mandado el acuse. " + ("Hay más de 10 facturas que encajan: elige cuáles" if fs else "No se encontró sola la factura (o el email no es del cliente)")
                        + ": pulsa «📄 Enviar facturas» y marca las que pide")
            datos["auto"] = est
            with lock, con() as c:
                c.execute("UPDATE mensajes SET estado=?, usuario=?, que_hacer=?, datos=? WHERE id=?",
                          (estado, "automático" if estado == "hecho" else m["usuario"], nota[:400], json.dumps(datos, ensure_ascii=False), mid))
        except Exception as e:
            est = f"error: {e}"[:200]
            print("[correo] copia", mid, e, flush=True)
        with lock, con() as c:
            c.execute("UPDATE auto_resp SET estado=? WHERE clave=?", (est, clave))

    def puede_facturas(u):
        es_admin = getattr(app.state, "es_admin", None)
        mods = getattr(app.state, "modulos_de", None)
        return bool((es_admin and es_admin(u)) or u == "contabilidad" or (mods and "facturacion" in (mods(u) or [])))

    @app.get("/api/correo/{mid}/copia")
    def copia_ver(mid: str, request: Request, partner_id: int = 0, q: str = ""):
        """Facturas del cliente que escribe, para marcar y enviar (o de otro cliente que se busque)."""
        u = current_user(request)
        if not puede_facturas(u):
            raise HTTPException(403, "Las facturas de clientes solo las ven administración y contabilidad")
        with con() as c:
            m = c.execute("SELECT de, datos FROM mensajes WHERE id=?", (mid,)).fetchone()
        if not m:
            raise HTTPException(404)

        def run():
            de = (m["de"] or "").lower()
            pet = (json.loads(m["datos"] or "{}")).get("peticion") or {}
            otros = []
            if q.strip():
                otros = [{"id": p["id"], "nombre": p["display_name"]} for p in odoo.search_read("res.partner", [("is_company", "=", True), "|", ("name", "ilike", q.strip()), ("vat", "ilike", q.strip())],
                                                                                              ["display_name"], EMP, limit=15)]
            verif = clientes_del_email(de)
            coms = con_cif({partner_id}) if partner_id else verif
            if not coms and not partner_id:   # no tiene ese email: se sugiere por el dominio (a revisar)
                coms = con_cif({x["id"] for x in buscar_cliente(de, EMP)})
            nombres = {p["id"]: p["display_name"] for p in odoo.search_read("res.partner", [("id", "in", list(coms))], ["display_name"], EMP)} if coms else {}
            fs = facturas_de(coms)
            sug = {f["id"] for f in casan(fs, pet)}
            return {"para": de, "peticion": pet, "verificado": bool(coms) and coms <= verif, "clientes": [{"id": k, "nombre": v} for k, v in nombres.items()], "otros": otros,
                    "vip": tiene_vip(de),
                    "facturas": [{"id": f["id"], "num": f["name"], "fecha": f.get("invoice_date") or "", "empresa": f["company_id"][1], "cliente": f["partner_id"][1],
                                  "total": f["amount_total"] * (-1 if f["move_type"] == "out_refund" else 1), "origen": f.get("invoice_origin") or f.get("ref") or "",
                                  "pagada": f.get("payment_state") in ("paid", "in_payment", "reversed"), "sugerida": f["id"] in sug} for f in fs]}
        return guard(run)

    @app.post("/api/correo/{mid}/copia_enviar")
    async def copia_enviar(mid: str, request: Request):
        """{ids, para}: envía esas facturas en PDF y el correo queda hecho."""
        u = current_user(request)
        if not puede_facturas(u):
            raise HTTPException(403, "Las facturas de clientes solo las ven administración y contabilidad")
        b = await request.json()
        ids = [int(i) for i in (b.get("ids") or [])][:20]
        para = ", ".join(e.lower() for e in RX_MAIL.findall(b.get("para") or ""))
        if not ids or not para:
            raise HTTPException(400, "Marca alguna factura y pon el email")
        with con() as c:
            m = c.execute("SELECT msgid, datos FROM mensajes WHERE id=?", (mid,)).fetchone()
        if not m:
            raise HTTPException(404)

        def run():
            fs = odoo.search_read("account.move", [("id", "in", ids), ("move_type", "in", ["out_invoice", "out_refund"]), ("state", "=", "posted")],
                                  ["name", "invoice_date", "amount_total", "move_type", "company_id"], EMP)
            if not fs:
                raise HTTPException(400, "No encuentro esas facturas")
            enviar_copia(fs, para, m["msgid"], u)
            datos = json.loads(m["datos"] or "{}")
            datos["enviadas"] = (datos.get("enviadas") or []) + [f["name"] for f in fs]
            with lock, con() as c:
                c.execute("UPDATE mensajes SET estado='hecho', usuario=?, que_hacer=?, datos=? WHERE id=?",
                          (u, ("Enviadas por " + u + ": " + ", ".join(f["name"] for f in fs))[:400], json.dumps(datos, ensure_ascii=False), mid))
            return {"ok": True, "enviadas": [f["name"] for f in fs], "para": para}
        return guard(run)

    @app.post("/api/correo/copia_prueba")
    async def copia_prueba(request: Request):
        """{tipo: A|B, para, factura_id?}: prueba a una dirección nuestra."""
        u = current_user(request)
        b = await request.json()
        para = (b.get("para") or "info@foldercastellon.es").strip().lower()
        if not propio(para) or not puede_facturas(u):
            raise HTTPException(400, "Las pruebas solo a direcciones nuestras")

        def run():
            if b.get("tipo") == "B":
                vals = {"subject": "[PRUEBA] Hemos recibido su consulta sobre facturas · Folder Castellón", "email_from": "Folder Castellón <info@foldercastellon.es>",
                        "reply_to": "info@foldercastellon.es", "email_to": para, "body_html": html_acuse("Copia factura noviembre", time.strftime("%d/%m/%Y a las %H:%M"), False),
                        "auto_delete": False}
                r = odoo.call("mail.mail", "create", [DISTRI], vals_list=[vals])
                odoo.call("mail.mail", "send", [DISTRI], ids=[r[0] if isinstance(r, list) else r])
                return {"ok": True}
            dom = [("id", "=", int(b["factura_id"]))] if b.get("factura_id") else [("move_type", "=", "out_invoice"), ("state", "=", "posted"), ("company_id", "=", 1)]
            fs = odoo.search_read("account.move", dom, ["name", "invoice_date", "amount_total", "move_type", "company_id"], EMP, limit=1, order="id desc")
            enviar_copia(fs, para, None, "prueba " + u)
            return {"ok": True, "factura": fs[0]["name"]}
        return guard(run)

    PROPIOS = ("foldercastellon.es", "foldercastellon.com", "foldercs.es", "distripluslevante.es", "logipaper", "ingraf")

    def propio(de):
        return any(p in (de or "").lower() for p in PROPIOS)

    def facturas_sin_pasar():
        with con() as c:
            rs = c.execute("SELECT id, de, adjuntos FROM mensajes WHERE clase='factura_proveedor' AND estado != 'descartado'").fetchall()
        out = []
        for r in rs:
            adj = json.loads(r["adjuntos"] or "[]")
            if any((a.get("nombre") or "").lower().endswith(".pdf") and not a.get("doc_id") for a in adj):
                out.append(r["id"])
        return out

    @app.get("/api/correo_facturas/pendientes")
    def facturas_sin_pasar_n(request: Request):
        current_user(request)
        return {"n": len(facturas_sin_pasar())}

    @app.post("/api/correo_facturas/pasar")
    def facturas_a_compras(request: Request):
        """Todas las facturas de proveedor que han llegado por correo y aún no están en Compras: se pasan (se leen de 3 en 3 en segundo plano)."""
        u = current_user(request)
        alta = getattr(app.state, "compras_alta", None)
        if not alta:
            raise HTTPException(400, "El módulo de Compras no está disponible")
        n, err = 0, []
        for mid in facturas_sin_pasar():
            with con() as c:
                r = c.execute("SELECT adjuntos FROM mensajes WHERE id=?", (mid,)).fetchone()
            adj = json.loads(r["adjuntos"] or "[]")
            for a in adj:
                if (a.get("nombre") or "").lower().endswith(".pdf") and not a.get("doc_id"):
                    try:
                        a["doc_id"] = alta(a["nombre"], (carpeta / a["fichero"]).read_bytes(), "factura", DISTRI, u)
                        n += 1
                    except Exception as e:
                        err.append(f"{a['nombre']}: {e}"[:120])
            with lock, con() as c:
                c.execute("UPDATE mensajes SET adjuntos=?, estado='hecho', usuario=?, que_hacer=? WHERE id=?",
                          (json.dumps(adj, ensure_ascii=False), u, "Factura pasada a Compras (Cuadre por proveedor)", mid))
        return {"ok": True, "pdfs": n, "errores": err}

    @app.post("/api/correo/{mid}/a_compras")
    async def a_compras(mid: str, request: Request):
        """Los PDF del correo (factura o albarán de proveedor) pasan a la Bandeja de Compras y el correo queda hecho."""
        u = current_user(request)
        alta = getattr(app.state, "compras_alta", None)
        if not alta:
            raise HTTPException(400, "El módulo de Compras no está disponible")
        with con() as c:
            r = c.execute("SELECT clase, adjuntos FROM mensajes WHERE id=?", (mid,)).fetchone()
        if not r:
            raise HTTPException(404)
        adj = json.loads(r["adjuntos"] or "[]")
        tipo = "albaran" if r["clase"] == "albaran_proveedor" else "factura"
        pasados, ya = [], 0
        for a in adj:
            if not (a.get("nombre") or "").lower().endswith(".pdf"):
                continue
            if a.get("doc_id"):
                ya += 1
                continue
            a["doc_id"] = alta(a["nombre"], (carpeta / a["fichero"]).read_bytes(), tipo, DISTRI, u)
            pasados.append(a["nombre"])
        if not pasados and not ya:
            raise HTTPException(400, "Este correo no trae ningún PDF")
        with lock, con() as c:
            c.execute("UPDATE mensajes SET adjuntos=?, estado='hecho', usuario=? WHERE id=?", (json.dumps(adj, ensure_ascii=False), u, mid))
        return {"ok": True, "pasados": pasados, "ya": ya, "tipo": tipo}

    @app.post("/api/correo/{mid}/clase")
    async def cambiar_clase(mid: str, request: Request):
        """{clase}: corregir a mano lo que ha puesto la IA (pedido, presupuesto, factura de proveedor…)."""
        current_user(request)
        b = await request.json()
        cl = b.get("clase")
        if cl not in ("pedido", "presupuesto", "copia_factura", "factura_proveedor", "albaran_proveedor", "consulta", "reclamacion", "publicidad", "otro"):
            raise HTTPException(400, "Tipo no válido")
        with lock, con() as c:
            c.execute("UPDATE mensajes SET clase=? WHERE id=?", (cl, mid))
        return {"ok": True}

    # ---------- llamadas (secretaria IA): de qué cliente es ----------
    def _digitos(t):
        d = re.sub(r"\D", "", t or "")
        return d[-9:] if len(d) >= 9 else ""

    def cliente_por_telefono(tel):
        """Clientes (empresa) cuyo teléfono, o el de alguno de sus contactos, acaba en esos 9 dígitos."""
        n = _digitos(tel)
        if not n:
            return []
        T = [1, 2, 3, 4, 5]
        ps = []
        try:
            ps = odoo.search_read("res.partner", [("phone_sanitized", "ilike", n)], ["display_name", "commercial_partner_id", "phone"], company_ids=T, limit=10)
        except Exception:
            pass
        if not ps:   # sin campo normalizado: probar las formas habituales de escribirlo
            formas = {n, f"{n[:3]} {n[3:5]} {n[5:7]} {n[7:]}", f"{n[:3]} {n[3:6]} {n[6:]}", f"{n[:2]} {n[2:5]} {n[5:7]} {n[7:]}"}
            dom = ["|"] * (len(formas) - 1) + [("phone", "ilike", f) for f in formas]
            ps = odoo.search_read("res.partner", dom, ["display_name", "commercial_partner_id", "phone"], company_ids=T, limit=10)
        ps = [p for p in ps if _digitos(p.get("phone")) == n]
        out, vistos = [], set()
        for p in ps:
            cp = p["commercial_partner_id"]
            if cp[0] not in vistos:
                vistos.add(cp[0])
                out.append({"id": cp[0], "nombre": cp[1], "contacto": p["display_name"], "por": "teléfono"})
        return out

    def es_movil(tel):
        d = re.sub(r"\D", "", tel or "")
        d = d[2:] if d.startswith("34") and len(d) == 11 else d
        return len(d) == 9 and d[0] in "67"

    def contacto_whatsapp(tel):
        """Para devolver una llamada: el cliente (por el teléfono), y a qué número escribir por WhatsApp.
        Si llama un fijo, el primer móvil de la empresa o de sus contactos; si no hay, se queda en llamar o email."""
        n = _digitos(tel)
        clientes = cliente_por_telefono(tel) if n else []
        out = {"telefono": ("+34" + n) if n else "", "es_movil": es_movil(n), "cliente": clientes[0]["nombre"] if clientes else "", "cliente_id": clientes[0]["id"] if clientes else None,
               "contacto": clientes[0]["contacto"] if clientes else "", "whatsapp": ("34" + n) if es_movil(n) else "", "whatsapp_de": "el mismo número" if es_movil(n) else "", "email": ""}
        if clientes:
            cid = clientes[0]["id"]
            ps = odoo.search_read("res.partner", ["|", ("id", "=", cid), ("parent_id", "=", cid)], ["display_name", "phone", "email"], company_ids=[1, 2, 3, 4, 5], limit=40)
            out["email"] = next((p["email"] for p in ps if p["id"] == cid and p.get("email")), "") or next((p["email"] for p in ps if p.get("email")), "")
            if not out["whatsapp"]:
                mv = next((p for p in ps if es_movil(p.get("phone"))), None)
                if mv:
                    out["whatsapp"] = "34" + _digitos(mv["phone"])
                    out["whatsapp_de"] = mv["display_name"]
        quien = out["cliente"] or "número desconocido"
        lineas = [f"📞 Llamada de {quien}" + (f" ({out['contacto']})" if out["contacto"] and out["contacto"] != out["cliente"] else "")]
        if out["whatsapp"]:
            lineas.append(f"💬 WhatsApp{'' if out['es_movil'] else ' (móvil de ' + out['whatsapp_de'] + ')'}: https://wa.me/{out['whatsapp']}")
        if not out["es_movil"] and out["telefono"]:
            lineas.append(f"☎️ Es un fijo: llamar al {out['telefono']}" + ("" if out["whatsapp"] else " (no tiene móvil en Odoo)"))
        if out["email"] and not out["whatsapp"]:
            lineas.append(f"✉️ Email: {out['email']}")
        out["mensaje"] = "\n".join(lineas)
        return out

    app.state.contacto_whatsapp = contacto_whatsapp
    app.state.cliente_por_telefono = cliente_por_telefono

    def desde_whatsapp(wa_id, nombre, texto, usuario, mid=None):
        """Una conversación de WhatsApp pasa a Correo como pedido, con el cliente sacado del teléfono,
        para usar el mismo 'Preparar pedido' (cliente + histórico + líneas).
        Con mid (el bot ya lo pasó hace poco y aún no se ha preparado): se actualiza ese mismo, no se crea otro."""
        if mid:
            with lock, con() as c:
                r = c.execute("UPDATE mensajes SET texto=?, recibido=? WHERE id=? AND estado='nuevo'", (texto[:60000], time.time(), mid))
                if r.rowcount:
                    fila = c.execute("SELECT nombre, partner_id FROM mensajes WHERE id=?", (mid,)).fetchone()
                    return {"id": mid, "cliente": fila["nombre"], "encontrado": bool(fila["partner_id"]), "actualizado": True}
        clientes = []
        try:
            clientes = cliente_por_telefono(wa_id)
        except Exception:
            pass
        mid = secrets.token_hex(8)
        tel = "+" + re.sub(r"\D", "", wa_id)
        quien = clientes[0]["nombre"] if clientes else (nombre or tel)
        datos = {"whatsapp": {"telefono": tel, "clientes": clientes, "nombre": nombre or ""}}
        with lock, con() as c:
            c.execute("INSERT INTO mensajes (id, msgid, cuenta, de, nombre, asunto, fecha, texto, adjuntos, clase, urgencia, resumen, que_hacer, estado, datos, partner_id, recibido, usuario) "
                      "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (mid, "", "WhatsApp", tel, quien, f"Pedido por WhatsApp de {quien}", time.strftime("%d/%m/%Y %H:%M"), texto[:60000], "[]",
                       "pedido", "media", f"Pedido por WhatsApp ({tel})", "Preparar el pedido", "nuevo", json.dumps(datos, ensure_ascii=False),
                       clientes[0]["id"] if clientes else None, time.time(), usuario))
        return {"id": mid, "cliente": quien, "encontrado": bool(clientes)}

    app.state.correo_desde_whatsapp = desde_whatsapp

    def estado_mensaje(mid):
        """Para WhatsApp: en qué punto está en el panel lo que pidió el cliente."""
        with con() as c:
            r = c.execute("SELECT id, estado, pedido, que_hacer, recibido FROM mensajes WHERE id=?", (mid,)).fetchone()
        if not r:
            return None
        return {"id": r["id"], "estado": r["estado"], "pedido": r["pedido"] or "", "nota": r["que_hacer"] or "",
                "cuando": time.strftime("%d/%m %H:%M", time.localtime(r["recibido"] or 0))}

    app.state.correo_estado = estado_mensaje
    app.state.claude = claude
    app.state.json_de = json_de

    @app.get("/api/llamadas/contacto")
    def api_contacto_llamada(request: Request, tel: str = ""):
        """Lo usa n8n (cabecera X-Panel-Token) o el panel: con quién hablamos y por dónde le contestamos."""
        if not token_ok(request):
            current_user(request)
        return contacto_whatsapp(tel)

    def cliente_por_nombre(nombre):
        if not nombre or len(nombre.strip()) < 3:
            return []
        ps = odoo.search_read("res.partner", [("name", "ilike", nombre.strip()), ("customer_rank", ">", 0)], ["display_name", "commercial_partner_id"], company_ids=[1, 2, 3, 4, 5], limit=5)
        out, vistos = [], set()
        for p in ps:
            cp = p["commercial_partner_id"]
            if cp[0] not in vistos:
                vistos.add(cp[0])
                out.append({"id": cp[0], "nombre": cp[1], "contacto": p["display_name"], "por": "nombre"})
        return out

    def procesar_llamada(mid):
        with con() as c:
            m = c.execute("SELECT * FROM mensajes WHERE id=?", (mid,)).fetchone()
        if not m:
            return
        texto = m["texto"] or ""
        mt = re.search(r"Tel[eé]fono de origen[^:]*:\s*([+\d][\d\s]{7,})", texto)
        tel = (mt.group(1).strip() if mt else "")
        resumen = re.sub(r"\s+", " ", (re.search(r"Resumen:\s*(.+?)(?:Tel[eé]fono de origen|$)", texto, re.S) or [None, texto])[1]).strip()
        clientes = cliente_por_telefono(tel) if tel else []
        extra = {}
        if not clientes:   # el número no está en Odoo: que Claude saque el nombre / empresa / teléfono que dicte
            try:
                res = claude("Lees resúmenes de llamadas a una papelería. Responde SOLO un JSON.",
                             [{"role": "user", "content": f"{resumen[:3000]}\n\n---\nDevuelve {{\"nombre\": \"persona que llama si lo dice\", \"empresa\": \"empresa si la dice\", "
                                                          "\"telefono\": \"teléfono que pide que le llamen, en cifras (convierte los números dictados en palabras), o vacío\", "
                                                          "\"motivo\": \"qué quiere en una frase\", \"spam\": true si es una grabación publicitaria o automática}"}], max_tokens=300)
                extra = json_de("".join(b.get("text", "") for b in res.get("content", []) if b.get("type") == "text"))
            except Exception:
                extra = {}
            for q in (extra.get("empresa"), extra.get("nombre")):
                clientes = clientes or cliente_por_nombre(q)
            if not clientes and extra.get("telefono"):
                clientes = cliente_por_telefono(extra["telefono"])
        quien = clientes[0]["nombre"] if clientes else (extra.get("empresa") or extra.get("nombre") or "número desconocido")
        tel_txt = re.sub(r"\s+", "", tel)
        r = f"📞 Llamada de {quien}" + (f" ({tel_txt})" if tel_txt else "") + (f": {extra['motivo']}" if extra.get("motivo") else f": {resumen[:220]}")
        if not clientes:
            r += " · No es un cliente de Odoo" + (f"; pide que le llamen al {extra['telefono']}" if extra.get("telefono") else "")
        wa = {}
        try:
            wa = contacto_whatsapp(tel) if tel else {}
        except Exception:
            pass
        datos = {"llamada": {"telefono": tel_txt, "clientes": clientes, "nombre": extra.get("nombre") or "", "empresa": extra.get("empresa") or "",
                             "telefono_dictado": extra.get("telefono") or "", "resumen": resumen, "es_movil": es_movil(tel),
                             "whatsapp": wa.get("whatsapp") or "", "whatsapp_de": wa.get("whatsapp_de") or "", "email": wa.get("email") or ""}}
        with lock, con() as c:
            c.execute("UPDATE mensajes SET clase='llamada', urgencia=?, resumen=?, que_hacer=?, datos=?, partner_id=?, estado=? WHERE id=?",
                      ("baja" if extra.get("spam") else "media", r[:400], ("Devolver la llamada" if not extra.get("spam") else "Parece una grabación publicitaria")[:400],
                       json.dumps(datos, ensure_ascii=False), clientes[0]["id"] if clientes else None, "hecho" if extra.get("spam") else "nuevo", mid))

    # ---------- preparar pedido ----------
    def buscar_cliente(email, cids):
        ps = odoo.search_read("res.partner", [("email", "=ilike", email)], ["display_name", "commercial_partner_id", "email"], company_ids=cids, limit=5)
        if not ps and "@" in email and email.split("@")[1] not in GENERICOS:
            ps = odoo.search_read("res.partner", [("email", "ilike", "@" + email.split("@")[1])], ["display_name", "commercial_partner_id", "email"], company_ids=cids, limit=8)
        vistos, out = set(), []
        for p in ps:
            cp = p["commercial_partner_id"]
            if cp[0] not in vistos:
                vistos.add(cp[0]); out.append({"id": cp[0], "nombre": cp[1], "contacto_id": p["id"], "contacto": p["display_name"]})
        return out

    def historial(pid, cids):
        ls = odoo.search_read("sale.order.line", [("order_id.partner_id", "child_of", pid), ("order_id.state", "in", ["sale", "done"]), ("display_type", "=", False)],
                              ["product_id", "product_uom_qty", "price_unit", "discount", "order_id", "create_date"], company_ids=cids, limit=3000, order="id desc")
        g = {}
        for l in ls:
            if not l.get("product_id"):
                continue
            e = g.setdefault(l["product_id"][0], {"product_id": l["product_id"][0], "articulo": l["product_id"][1], "veces": 0, "cantidad": 0,
                                                  "ultimo_precio": round(l["price_unit"] * (1 - (l.get("discount") or 0) / 100), 4),
                                                  "ultima_fecha": (l.get("create_date") or "")[:10], "cant_habitual": l["product_uom_qty"]})
            e["veces"] += 1
            e["cantidad"] += l["product_uom_qty"]
        return sorted(g.values(), key=lambda e: (-e["veces"], e["articulo"]))

    def stock_ac(pids, cids):
        if not pids:
            return {}
        qs = odoo.search_read("stock.quant", [("product_id", "in", pids), ("location_id.usage", "=", "internal"), ("location_id.complete_name", "ilike", "AC/")],
                              ["product_id", "quantity", "reserved_quantity"], company_ids=cids, limit=2000)
        out = {}
        for q in qs:
            out[q["product_id"][0]] = out.get(q["product_id"][0], 0) + q["quantity"] - q["reserved_quantity"]
        return out

    HERR = [{"name": "buscar_articulos", "description": "Busca en el catálogo por nombre, referencia o EAN (también por palabras sueltas: 'toner hp 305 negro').",
             "input_schema": {"type": "object", "properties": {"texto": {"type": "string"}}, "required": ["texto"]}}]

    def buscar_articulos(t, cids):
        t = t.strip()
        ps = odoo.search_read("product.product", ["|", "|", ("name", "ilike", t), ("default_code", "ilike", t), ("barcode", "=", t), ("sale_ok", "=", True)],
                              ["display_name", "lst_price"], company_ids=cids, limit=12)
        if not ps:
            pal = [w for w in re.split(r"\s+", t) if len(w) > 1]
            if len(pal) > 1:
                ps = odoo.search_read("product.product", [("name", "ilike", w) for w in pal] + [("sale_ok", "=", True)], ["display_name", "lst_price"], company_ids=cids, limit=12)
        return [{"product_id": p["id"], "articulo": p["display_name"], "pvp": p["lst_price"]} for p in ps]

    @app.post("/api/correo/{mid}/preparar")
    async def preparar(mid: str, request: Request):
        u = current_user(request)
        cids, _ = scope(u, "all")
        b = await request.json()
        with con() as c:
            m = c.execute("SELECT * FROM mensajes WHERE id=?", (mid,)).fetchone()
        if not m:
            raise HTTPException(404)

        def run():
            clientes = buscar_cliente(m["de"], cids)
            try:   # llamada: el cliente que se encontró por el teléfono va primero
                dd = json.loads(m["datos"] or "{}") or {}
                ll = dd.get("llamada") or dd.get("whatsapp") or {}
                clientes = [x for x in ll.get("clientes") or []] + [x for x in clientes if x["id"] not in {y["id"] for y in ll.get("clientes") or []}]
            except Exception:
                pass
            pid = int(b.get("partner_id") or 0) or (clientes[0]["id"] if clientes else 0)
            if not pid:
                return {"clientes": [], "lineas": [], "aviso": "No encuentro el cliente por su email: búscalo y elígelo."}
            nombre_cli = next((x["nombre"] for x in clientes if x["id"] == pid), None) or odoo.search_read("res.partner", [("id", "=", pid)], ["display_name"], company_ids=cids)[0]["display_name"]
            hist = historial(pid, cids)
            sistema = ("Eres quien prepara los pedidos de Folder Castellón (papelería, material de oficina, tóner). Te paso el correo de un cliente y lo que ese cliente "
                       "nos ha comprado antes. Interpreta qué pide, línea a línea. Muchas veces dicen cosas como 'el tóner de siempre' o 'lo mismo que la otra vez': "
                       "usa el histórico para deducirlo. Para cada línea da 1-4 opciones de artículos de Odoo (product_id reales: del histórico o buscados con "
                       "buscar_articulos), la más probable primero, con el motivo ('lo compra siempre', 'lo pidió en marzo', 'mismo modelo en otro color', 'parecido'). "
                       "Si no dice cantidad, usa la que suele pedir. No inventes product_id. Responde al final SOLO un JSON: "
                       '{"lineas": [{"pide": "texto del cliente", "cantidad": 1, "opciones": [{"product_id": 0, "articulo": "", "motivo": ""}], "duda": "si hay que confirmar algo"}], '
                       '"nota_cliente": "instrucciones de entrega, plazo, etc.", "pregunta_al_cliente": "si falta información, qué preguntarle"}')
            msgs = [{"role": "user", "content": f"Cliente: {nombre_cli}\nAsunto: {m['asunto']}\nCorreo:\n{(m['texto'] or '')[:8000]}\n\n"
                     f"Histórico de compras (más pedido primero): {json.dumps(hist[:120], ensure_ascii=False)}"}]
            texto = ""
            for _ in range(8):
                res = claude(sistema, msgs, HERR, 4000)
                bl = res.get("content", [])
                texto = "".join(x.get("text", "") for x in bl if x.get("type") == "text") or texto
                usos = [x for x in bl if x.get("type") == "tool_use"]
                msgs.append({"role": "assistant", "content": bl})
                if not usos:
                    break
                msgs.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": t["id"],
                                                          "content": json.dumps(buscar_articulos(t["input"].get("texto", ""), cids), ensure_ascii=False)} for t in usos]})
            d = json_de(texto)
            hmap = {h["product_id"]: h for h in hist}
            pids = list({o["product_id"] for l in d.get("lineas") or [] for o in l.get("opciones") or [] if o.get("product_id")})
            validos = {p["id"]: p for p in odoo.search_read("product.product", [("id", "in", pids)], ["display_name", "lst_price"], company_ids=cids)} if pids else {}
            st = stock_ac(list(validos), cids)
            for l in d.get("lineas") or []:
                ops = []
                for o in l.get("opciones") or []:
                    p = validos.get(o.get("product_id"))
                    if not p:
                        continue
                    h = hmap.get(p["id"])
                    ops.append({"product_id": p["id"], "articulo": p["display_name"], "motivo": o.get("motivo") or "", "pvp": p["lst_price"],
                                "ultimo_precio": h["ultimo_precio"] if h else None, "ultima_fecha": h["ultima_fecha"] if h else None,
                                "veces": h["veces"] if h else 0, "stock_ac": round(st.get(p["id"], 0), 2)})
                l["opciones"] = ops
                l["elegido"] = ops[0]["product_id"] if ops else None
            d.update(clientes=clientes, partner_id=pid, cliente=nombre_cli, historial=hist[:40])
            with lock, con() as c:
                c.execute("UPDATE mensajes SET datos=?, partner_id=? WHERE id=?", (json.dumps(d, ensure_ascii=False), pid, mid))
            return d
        return await asyncio.to_thread(lambda: guard(run))

    @app.get("/api/correo/clientes/buscar")
    def clientes_buscar(request: Request, q: str = ""):
        u = current_user(request)
        cids, _ = scope(u, "all")
        return guard(lambda: [{"id": p["id"], "nombre": p["display_name"]} for p in odoo.search_read(
            "res.partner", ["|", ("name", "ilike", q), ("vat", "ilike", q), ("parent_id", "=", False)], ["display_name"], company_ids=cids, limit=15)])

    @app.get("/api/correo/articulos/buscar")
    def articulos_buscar(request: Request, q: str = ""):
        u = current_user(request)
        cids, _ = scope(u, "all")
        return guard(lambda: buscar_articulos(q, cids))

    @app.post("/api/correo/articulos/crear")
    async def articulos_crear(request: Request):
        """Artículo nuevo rápido (lo que pide el cliente y no tenemos dado de alta). {nombre, ref?, pvp?, coste?}
        Se crea compartido entre empresas y sin publicar en la web; el resto de datos se completan luego en Odoo."""
        u = current_user(request)
        b = await request.json()
        nom = re.sub(r"\s+", " ", (b.get("nombre") or "")).strip()
        if len(nom) < 3:
            raise HTTPException(400, "Pon el nombre del artículo")
        ref = (b.get("ref") or "").strip()[:40]

        def num(v):
            try:
                return max(0.0, float(str(v or 0).replace(",", ".")))
            except ValueError:
                raise HTTPException(400, "Precio no válido")

        def run():
            vals = {"name": nom.upper()[:120], "list_price": num(b.get("pvp")), "standard_price": num(b.get("coste")),
                    "is_storable": True, "sale_ok": True, "purchase_ok": True, "is_published": False}
            if ref:
                if odoo.search_read("product.product", [("default_code", "=", ref)], ["id"], [1, 2, 3, 4, 5], limit=1):
                    raise HTTPException(400, f"Ya hay un artículo con la referencia {ref}: búscalo con «buscar otro artículo»")
                vals["default_code"] = ref
            tm = odoo.call("product.template", "create", [DISTRI], vals_list=[vals])
            tm = tm[0] if isinstance(tm, list) else tm
            try:
                odoo.call("product.template", "message_post", [DISTRI], ids=[tm],
                          body=f"Artículo creado desde el panel (correo de cliente) por {u}. Falta completar la ficha: proveedor, EAN, categoría…",
                          message_type="comment", subtype_xmlid="mail.mt_note")
            except Exception:
                pass
            pp = odoo.search_read("product.product", [("product_tmpl_id", "=", tm)], ["id", "display_name", "lst_price"], [DISTRI], limit=1)[0]
            return {"product_id": pp["id"], "articulo": pp["display_name"], "pvp": pp.get("lst_price") or vals["list_price"], "tmpl_id": tm}
        return guard(run)

    @app.post("/api/correo/{mid}/pedido")
    async def crear_pedido(mid: str, request: Request):
        """Crea el pedido de venta en borrador en DISTRIPLUS (sale del almacén central) con las líneas elegidas."""
        u = current_user(request)
        cids, _ = scope(u, "all")
        b = await request.json()
        lineas = [l for l in b.get("lineas") or [] if l.get("product_id") and float(l.get("cantidad") or 0) > 0]
        if not b.get("partner_id") or not lineas:
            raise HTTPException(400, "Falta el cliente o las líneas")
        with con() as c:
            m = c.execute("SELECT asunto, de, fecha, texto FROM mensajes WHERE id=?", (mid,)).fetchone()

        def run():
            vals = {"partner_id": int(b["partner_id"]), "company_id": DISTRI, "client_order_ref": (m["asunto"] or "")[:60],
                    "note": (b.get("nota") or "") + f"\nPedido por correo de {m['de']} ({m['fecha']})",
                    "order_line": [[0, 0, {"product_id": int(l["product_id"]), "product_uom_qty": float(l["cantidad"])}] for l in lineas]}
            so = odoo.call("sale.order", "create", [DISTRI] + [x for x in cids if x != DISTRI], vals_list=[vals])
            so = so[0] if isinstance(so, list) else so
            try:
                odoo.call("sale.order", "message_post", [DISTRI], ids=[so], body=f"Correo del cliente ({m['de']}):<br><pre>{(m['texto'] or '')[:4000]}</pre>")
            except Exception:
                pass
            n = odoo.search_read("sale.order", [("id", "=", so)], ["name", "amount_untaxed"], company_ids=[DISTRI])[0]
            with lock, con() as c:
                c.execute("UPDATE mensajes SET pedido=?, estado='hecho', usuario=? WHERE id=?", (n["name"], u, mid))
            return {"pedido": n["name"], "id": so, "base": n["amount_untaxed"]}
        return guard(run)

    # ---------- correos que ya se han metido en Odoo a mano (presupuesto o pedido) ----------
    _cli_cache = {}   # email -> clientes (6 h): era lo que hacía tardar la lista
    _ya_cache = {}

    def ya_en_odoo(cids):
        k = tuple(cids or [])
        hit = _ya_cache.get(k)
        if hit and time.time() - hit[0] < 120:
            return hit[1]
        r = _ya_en_odoo(cids)
        _ya_cache[k] = (time.time(), r)
        return r

    def _ya_en_odoo(cids):
        """Correos por hacer (pedido, presupuesto, consulta, llamada) del mismo cliente que un presupuesto/pedido
        creado en Odoo después de que llegara el correo (hasta 10 días). Devuelve las sugerencias para descartarlos."""
        with con() as c:
            ms = [dict(r) for r in c.execute(
                "SELECT id, de, nombre, asunto, recibido, clase, partner_id, texto FROM mensajes WHERE estado='nuevo' "
                "AND clase IN ('pedido','presupuesto','consulta','llamada') ORDER BY recibido").fetchall()]
        if not ms:
            return []
        try:
            propias_ya = {c["partner_id"][0] for c in odoo.search_read("res.company", [], ["partner_id"], company_ids=[1, 2, 3, 4, 5])}
        except Exception:
            propias_ya = {1, 11149}
        cli = {}   # email -> ids de cliente
        for m in ms:
            ids = [m["partner_id"]] if m.get("partner_id") else []
            if not ids and m["clase"] != "llamada" and "@" in (m["de"] or ""):
                k = m["de"].lower()
                if k not in cli:
                    ck = (k, tuple(cids or []))
                    hit = _cli_cache.get(ck)
                    if hit and time.time() - hit[0] < 6 * 3600:
                        cli[k] = hit[1]
                    else:
                        try:
                            cli[k] = [x["id"] for x in buscar_cliente(k, cids)][:3]
                            _cli_cache[ck] = (time.time(), cli[k])
                        except Exception:
                            cli[k] = []
                ids = cli[k]
            m["clientes"] = [i for i in ids if i not in propias_ya]   # correos de nuestras empresas (Logipaper…): no se cruzan con sus pedidos
        todos = sorted({i for m in ms for i in m["clientes"]})
        if not todos:
            return []
        desde = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(min(m["recibido"] for m in ms) - 7200))
        sos = odoo.search_read("sale.order", [("partner_id", "child_of", todos), ("create_date", ">=", desde), ("state", "!=", "cancel")],
                               ["name", "partner_id", "state", "create_date", "amount_untaxed", "client_order_ref", "create_uid", "company_id"],
                               company_ids=cids, limit=500, order="create_date asc")
        if not sos:
            return []
        # a qué cliente (empresa) pertenece cada pedido
        pids = list({s["partner_id"][0] for s in sos})
        com = {p["id"]: p["commercial_partner_id"][0] for p in odoo.search_read("res.partner", [("id", "in", pids)], ["commercial_partner_id"], company_ids=cids, limit=len(pids))}
        out = []
        for m in ms:
            if not m["clientes"]:
                continue
            t0 = m["recibido"] - 7200
            t1 = m["recibido"] + 10 * 86400
            cand = []
            for s in sos:
                if com.get(s["partner_id"][0], s["partner_id"][0]) not in m["clientes"]:
                    continue
                ts = calendar.timegm(time.strptime(s["create_date"][:19], "%Y-%m-%d %H:%M:%S"))
                if not (t0 <= ts <= t1):
                    continue
                ref = (s.get("client_order_ref") or "").strip().lower()
                fuerte = bool(ref and len(ref) > 3 and (ref in (m["asunto"] or "").lower() or ref in (m["texto"] or "")[:8000].lower()))
                cand.append((0 if fuerte else 1, ts - m["recibido"], s, fuerte))
            if not cand:
                continue
            cand.sort(key=lambda x: (x[0], abs(x[1])))
            _, dt, s, fuerte = cand[0]
            out.append({"id": m["id"], "asunto": m["asunto"], "de": m["nombre"] or m["de"], "clase": m["clase"],
                        "recibido": time.strftime("%d/%m %H:%M", time.localtime(m["recibido"])),
                        "pedido": s["name"], "pedido_id": s["id"], "tipo": "pedido" if s["state"] in ("sale", "done") else "presupuesto",
                        "cliente": s["partner_id"][1], "fecha": s["create_date"][:16], "base": s["amount_untaxed"],
                        "quien": (s.get("create_uid") or [0, ""])[1], "seguro": fuerte or (dt <= 3 * 86400 and m["clase"] in ("pedido", "presupuesto")), "otros": len(cand) - 1})
        return out

    def cerrar_ya_en_odoo():
        """Cada 30 min: los correos de pedido/presupuesto que ya tienen su presupuesto o pedido en Odoo (cruce seguro) pasan a hechos solos."""
        time.sleep(120)
        while True:
            try:
                its = [x for x in ya_en_odoo([1, 4, 5]) if x.get("seguro")]
                if its:
                    with lock, con() as c:
                        for it in its:
                            c.execute("UPDATE mensajes SET estado='hecho', pedido=?, usuario='auto', que_hacer=? WHERE id=? AND estado='nuevo'",
                                      (it["pedido"], f"Ya estaba en Odoo: {it['pedido']} (cerrado solo)", it["id"]))
            except Exception as e:
                print("ya_en_odoo auto:", e)
            time.sleep(1800)

    threading.Thread(target=cerrar_ya_en_odoo, daemon=True).start()

    @app.get("/api/correo_ya_en_odoo")
    def ya_en_odoo_lista(request: Request):
        u = current_user(request)
        cids, _ = scope(u, "all")
        return guard(lambda: ya_en_odoo(cids))

    @app.post("/api/correo_ya_en_odoo/descartar")
    async def ya_en_odoo_descartar(request: Request):
        """{items: [{id, pedido}]}: esos correos pasan a hechos con el presupuesto/pedido apuntado."""
        u = current_user(request)
        b = await request.json()
        n = 0
        with lock, con() as c:
            for it in b.get("items") or []:
                ped = str(it.get("pedido") or "")[:40]
                r = c.execute("UPDATE mensajes SET estado='hecho', pedido=?, usuario=?, que_hacer=? WHERE id=? AND estado='nuevo'",
                              (ped, u, f"Ya estaba en Odoo: {ped}", str(it.get("id") or "")))
                n += r.rowcount
        _ya_cache.clear()
        return {"ok": True, "n": n}
