"""Seguimiento del trabajo que entra por correo.
Lee las cuentas de correo_cuentas.txt (entrada y enviados) desde la fecha que se diga, clasifica con Claude lo que
escriben los clientes (pedido, petición de precio, aceptación…) y lo cruza con Odoo:
  A · Piden precio y no hay presupuesto      C · Piden material y no hay pedido
  B · Presupuesto enviado sin respuesta      D · Pedido sin servir      E · Servido sin facturar
Cada cosa se puede marcar como hecha, descartar o dejar con un recordatorio para un día.
Los PDF de los correos no se guardan aquí (eso lo hace el módulo Correo con los correos nuevos).
"""
import datetime as dt
import email
import imaplib
import json
import os
import re
import sqlite3
import threading
import time
from email.header import decode_header, make_header
from email.utils import getaddresses, parsedate_to_datetime
from pathlib import Path

import httpx
from fastapi import HTTPException, Request

EMPRESAS = [1, 4, 5]
PROPIOS = {"foldercastellon.es", "foldercs.es", "regalosfolder.es", "distripluslevante.es"}
GENERICOS = {"gmail.com", "hotmail.com", "hotmail.es", "outlook.com", "outlook.es", "yahoo.es", "yahoo.com", "icloud.com", "live.com", "msn.com",
             "telefonica.net", "gva.es", "folder.es", "me.com", "ymail.com", "terra.es", "ono.com", "googlemail.com", "dipcas.es"}
CLASES = ["pedido", "presupuesto", "acepta", "reclamacion", "proveedor", "admin", "otro"]
PIDE = {"pedido", "presupuesto", "acepta"}
TIPOS = {"A": "Piden precio y no hay presupuesto", "C": "Piden material y no hay pedido"}
CORTE = re.compile(r"^\s*(>|-{2,}\s*(mensaje original|original message|forwarded message|mensaje reenviado)|(de|from|enviado el|sent)\s*:.*|el .{5,80} escribi[oó]:|on .{5,80} wrote:)",
                   re.I | re.M)


def dec(v):
    try:
        return str(make_header(decode_header(v or "")))
    except Exception:
        return v or ""


def norm_asunto(s):
    s = (s or "").strip()
    while True:
        n = re.sub(r"^\s*(re|rv|fw|fwd|reenv|enc|aw|tr)\s*[:：]\s*|^\s*\[[^\]]{0,30}\]\s*", "", s, flags=re.I)
        if n == s:
            break
        s = n
    return re.sub(r"\s+", " ", s).strip().lower()


def es_respuesta(s):
    return bool(re.match(r"^\s*(re|rv|fw|fwd|aw|enc)\s*[:：]", s or "", re.I))


def dominio(e):
    return (e or "").split("@")[-1].lower()


def setup(app, *, data_dir: Path, odoo, current_user, scope, guard, es_admin):
    db = data_dir / "seguimiento.db"
    cuentas_f = data_dir / "correo_cuentas.txt"
    lock = threading.Lock()
    http = httpx.Client(timeout=180)
    modelo = os.environ.get("PANEL_MODEL_RAPIDO", "claude-haiku-5-5")
    EST = {"leyendo": False, "fase": "", "cuentas": {}, "clasificados": 0, "por_clasificar": 0, "error": "", "inicio": 0, "fin": 0}
    CACHE = {"t": 0, "datos": None, "calculando": False, "error": ""}
    cache_f = data_dir / "seguimiento_cache.json"
    try:   # al reiniciar el panel se enseña lo último calculado mientras se vuelve a cruzar con Odoo
        CACHE["datos"] = json.loads(cache_f.read_text(encoding="utf-8"))
        CACHE["t"] = CACHE["datos"].get("calculado") or 0
    except Exception:
        pass

    def con():
        c = sqlite3.connect(db, timeout=30)
        c.row_factory = sqlite3.Row
        c.executescript("""
        CREATE TABLE IF NOT EXISTS hist (id TEXT PRIMARY KEY, cuenta TEXT, carpeta TEXT, enviado INTEGER, msgid TEXT, inreply TEXT, refs TEXT,
          de TEXT, nombre TEXT, para TEXT, asunto TEXT, ts REAL, texto TEXT, adjuntos TEXT, lista INTEGER, clase TEXT, cli TEXT, ref TEXT, que TEXT);
        CREATE INDEX IF NOT EXISTS ix_h_ts ON hist(ts);
        CREATE INDEX IF NOT EXISTS ix_h_cl ON hist(clase);
        CREATE TABLE IF NOT EXISTS carpetas (cuenta TEXT, carpeta TEXT, uidvalidity TEXT, ultimo INTEGER, PRIMARY KEY(cuenta, carpeta));
        CREATE TABLE IF NOT EXISTS marcas (clave TEXT PRIMARY KEY, estado TEXT, recordar TEXT, nota TEXT, usuario TEXT, cuando REAL);
        CREATE TABLE IF NOT EXISTS ajustes (k TEXT PRIMARY KEY, v TEXT);
        CREATE TABLE IF NOT EXISTS llamadas (mid TEXT PRIMARY KEY, datos TEXT, ts REAL);
        CREATE TABLE IF NOT EXISTS asignados (clave TEXT PRIMARY KEY, item TEXT, nota TEXT, usuario TEXT, cuando REAL, estado TEXT, hecho_por TEXT, hecho_cuando REAL);
        """)
        for col in ("msgs TEXT", "reclamado REAL", "nuevo_juan INTEGER DEFAULT 0", "nuevo_alm INTEGER DEFAULT 0"):
            try:
                c.execute(f"ALTER TABLE asignados ADD COLUMN {col}")
            except sqlite3.OperationalError:
                pass
        return c

    con().close()
    # intentos de clasificación de cada correo: si Claude falla o se lo salta 2 veces, no se vuelve a mandar (gastaba créditos cada 15 min)
    try:
        with con() as _c:
            _c.execute("ALTER TABLE hist ADD COLUMN intentos INTEGER DEFAULT 0")
    except Exception:
        pass

    def ajuste(k, v=None):
        with lock, con() as c:
            if v is None:
                r = c.execute("SELECT v FROM ajustes WHERE k=?", (k,)).fetchone()
                return r["v"] if r else None
            c.execute("INSERT OR REPLACE INTO ajustes VALUES (?,?)", (k, v))

    def leer_cuentas():
        out = []
        if not cuentas_f.exists():
            return out
        for l in cuentas_f.read_text(encoding="utf-8", errors="ignore").splitlines():
            l = l.strip()
            if not l or l.startswith("#"):
                continue
            p = [x.strip() for x in l.split(";")]
            if len(p) >= 3:
                out.append({"usuario": p[0], "clave": p[1], "servidor": p[2], "puerto": int(p[3]) if len(p) > 3 and p[3].isdigit() else 993})
        return out

    def clave_claude():
        f = data_dir / "claude_clave.txt"
        k = re.findall(r"sk-ant-[A-Za-z0-9_\-]+", f.read_text(errors="ignore")) if f.exists() else []
        if not k:
            raise RuntimeError("Falta la clave de Claude en el NAS")
        return k[0]

    # ---------------- lectura IMAP ----------------
    def carpetas_de(M):
        typ, lst = M.list()
        entrada, enviados = "INBOX", None
        for raw in lst or []:
            s = raw.decode(errors="ignore") if isinstance(raw, bytes) else str(raw)
            m = re.match(r'\((?P<f>[^)]*)\)\s+(?:"[^"]*"|NIL)\s+(?P<n>.+)$', s)
            if not m:
                continue
            n = m.group("n").strip()
            nombre = n.strip('"')
            if "\\Sent" in m.group("f") or (enviados is None and re.search(r"(^|[./])(sent|enviados|sent items|sent messages|elementos enviados)$", nombre, re.I)):
                enviados = nombre
        return [(entrada, 0)] + ([(enviados, 1)] if enviados else [])

    def texto_de(msg):
        texto, html, adj = "", "", []
        for part in msg.walk():
            if part.is_multipart():
                continue
            fn = part.get_filename()
            ct = part.get_content_type()
            if fn or part.get_content_disposition() == "attachment":
                adj.append(dec(fn) or "adjunto")
                continue
            try:
                payload = part.get_payload(decode=True) or b""
                t = payload.decode(part.get_content_charset() or "utf-8", "replace")
            except Exception:
                t = ""
            if ct == "text/plain" and not texto:
                texto = t
            elif ct == "text/html" and not html:
                html = t
        if not texto and html:
            texto = re.sub(r"<(script|style)[\s\S]*?</\1>", " ", html, flags=re.I)
            texto = re.sub(r"<br\s*/?>|</p>|</div>|</tr>", "\n", texto, flags=re.I)
            texto = re.sub(r"<[^>]+>", " ", texto)
            texto = re.sub(r"&nbsp;", " ", texto)
            texto = re.sub(r"&[a-z]+;", " ", texto)
        texto = re.sub(r"[ \t]+", " ", texto)
        texto = re.sub(r"\n\s*\n+", "\n", texto).strip()
        return texto, adj

    def leer_carpeta(M, cta, carpeta, enviado, desde):
        typ, d = M.select(f'"{carpeta}"' if " " in carpeta and not carpeta.startswith('"') else carpeta, readonly=True)
        if typ != "OK":
            return 0
        uv = ""
        try:
            uv = M.response("UIDVALIDITY")[1][0].decode()
        except Exception:
            pass
        with con() as c:
            st = c.execute("SELECT * FROM carpetas WHERE cuenta=? AND carpeta=?", (cta["usuario"], carpeta)).fetchone()
        if st and st["uidvalidity"] == uv and st["ultimo"]:
            typ, d = M.uid("search", None, f"UID {int(st['ultimo']) + 1}:*")
            uids = [int(x) for x in (d[0] or b"").split() if int(x) > int(st["ultimo"])]
        else:
            typ, d = M.uid("search", None, "SINCE " + desde.strftime("%d-%b-%Y"))
            uids = [int(x) for x in (d[0] or b"").split()]
        uids.sort()
        clave = f"{cta['usuario']} · {'enviados' if enviado else 'entrada'}"
        EST["cuentas"][clave] = {"total": len(uids), "leidos": 0}
        n = 0
        for i in range(0, len(uids), 40):
            trozo = uids[i:i + 40]
            typ, data = M.uid("fetch", ",".join(map(str, trozo)), "(UID BODYSTRUCTURE BODY.PEEK[HEADER] BODY.PEEK[TEXT]<0.12000>)")
            lista_m, cur = [], None
            for x in data or []:
                pre = (x[0] if isinstance(x, tuple) else x) or b""
                pre = pre.decode(errors="ignore") if isinstance(pre, bytes) else str(pre)
                if isinstance(x, tuple) and re.match(r"^\d+ \(", pre):
                    cur = {"uid": None}
                    lista_m.append(cur)
                if cur is None:
                    continue
                cur["pre"] = cur.get("pre", "") + " " + pre   # aquí viene el BODYSTRUCTURE (nombres de todos los adjuntos)
                mu = re.search(r"UID (\d+)", pre)
                if mu:
                    cur["uid"] = int(mu.group(1))
                if isinstance(x, tuple):
                    cur["h" if "HEADER" in pre else "t"] = x[1]
            filas = []
            for p in lista_m:
                uid = p.get("uid")
                if not uid:
                    continue
                try:
                    msg = email.message_from_bytes((p.get("h") or b"") + (p.get("t") or b""))
                    texto, adj = texto_de(msg)
                    # el texto se lee recortado: los adjuntos que van detrás (p. ej. el PDF del pedido) se sacan del BODYSTRUCTURE
                    nb = [dec(n) for n in re.findall(r'"(?:FILENAME|NAME)" "([^"]+)"', p.get("pre") or "", re.I)]
                    nb = list(dict.fromkeys(nb))
                    if len(nb) > len(adj):
                        adj = nb
                    try:
                        ts = parsedate_to_datetime(msg.get("Date")).timestamp()
                    except Exception:
                        ts = time.time()
                    de = getaddresses([dec(msg.get("From"))])
                    nombre, mail = (de[0] if de else ("", ""))
                    para = ", ".join(a for _, a in getaddresses([dec(msg.get("To")), dec(msg.get("Cc"))]) if a)
                    mc = CORTE.search(texto or "")
                    if mc and mc.start() > 0:
                        nuevo = texto[:mc.start()].strip() + "\n\n[mensaje citado]\n" + texto[mc.start():]
                    else:
                        nuevo = texto
                    lista = 1 if (msg.get("List-Unsubscribe") or msg.get("List-Id") or (msg.get("Precedence") or "").lower() in ("bulk", "list")
                                  or (msg.get("Auto-Submitted") or "no").lower() != "no") else 0
                    refs = " ".join(re.findall(r"<[^>]+>", msg.get("References") or ""))
                    filas.append((f"{cta['usuario']}|{carpeta}|{uv}|{uid}", cta["usuario"], carpeta, enviado, (msg.get("Message-ID") or "").strip(),
                                  (msg.get("In-Reply-To") or "").strip()[:300], refs[:2000], (mail or "").lower(), nombre or mail, para[:600],
                                  dec(msg.get("Subject"))[:300], ts, (nuevo or "")[:4000], json.dumps(adj, ensure_ascii=False), lista))
                except Exception:
                    continue
            with lock, con() as c:
                c.executemany("INSERT OR IGNORE INTO hist (id,cuenta,carpeta,enviado,msgid,inreply,refs,de,nombre,para,asunto,ts,texto,adjuntos,lista) "
                              "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", filas)
                c.execute("INSERT OR REPLACE INTO carpetas VALUES (?,?,?,?)", (cta["usuario"], carpeta, uv, max(trozo)))
            n += len(filas)
            EST["cuentas"][clave]["leidos"] = min(len(uids), i + len(trozo))
        return n

    def leer_todo(desde):
        cuentas = leer_cuentas()
        if not cuentas:
            raise RuntimeError("No hay cuentas en correo_cuentas.txt (carpeta de datos del panel en el NAS)")
        for cta in cuentas:
            EST["fase"] = f"Leyendo {cta['usuario']}"
            try:
                M = imaplib.IMAP4_SSL(cta["servidor"], cta["puerto"], timeout=90)
                try:
                    M.login(cta["usuario"], cta["clave"])
                    for carpeta, env in carpetas_de(M):
                        leer_carpeta(M, cta, carpeta, env, desde)
                finally:
                    try:
                        M.logout()
                    except Exception:
                        pass
            except Exception as e:
                EST["cuentas"][cta["usuario"]] = {"error": str(e)[:200]}

    # ---------------- clasificar ----------------
    def propias():
        return {c["usuario"].lower() for c in leer_cuentas()}

    def candidatos(c):
        mias = propias()
        c.execute("UPDATE hist SET clase='otro', que='no se pudo clasificar' WHERE clase IS NULL AND COALESCE(intentos,0) >= 2")
        filas = c.execute("SELECT id, de, nombre, asunto, ts, texto, adjuntos FROM hist WHERE clase IS NULL AND enviado=0 AND lista=0 ORDER BY ts").fetchall()
        fuera, buenos = [], []
        for f in filas:
            d = f["de"] or ""
            if d in mias or re.match(r"(no-?reply|noreply|mailer-daemon|postmaster|notificaciones?|notifications?|newsletter|info@mail)", d) or "@" not in d:
                fuera.append(f["id"])
            else:
                buenos.append(f)
        if fuera:
            c.executemany("UPDATE hist SET clase='otro', que='automático' WHERE id=?", [(x,) for x in fuera])
        return buenos

    INSTR = ('{"r":[{"i":0,"c":"' + "|".join(CLASES) + '","cli":"empresa o persona cliente si se ve","ref":"nº de pedido del cliente (ORD…, nº pedido) o nuestro nº (S0…, N31/…) si aparece",'
             '"que":"qué quiere el cliente en concreto: artículos, cantidades, plazo (25 palabras como máximo)"}]}.\n'
             "LEE EL TEXTO ENTERO: el asunto muchas veces no dice nada («Hola», «Consulta», el nombre de la empresa o vacío); lo que cuenta es lo que pide en el cuerpo o en el PDF adjunto. "
             "pedido = un cliente nos pide material o un trabajo (aunque no use la palabra pedido: «necesitamos», «mandadnos», «nos hace falta», una lista de artículos, un PDF de pedido); "
             "presupuesto = un cliente nos pide precio, oferta, cuánto costaría o disponibilidad; acepta = un cliente acepta un presupuesto, da el visto bueno a una prueba o dice «adelante»; "
             "reclamacion = queja o error de un cliente; proveedor = un proveedor nos escribe (facturas, tarifas, ofertas, envíos); admin = bancos, recibos, gestoría, administración; otro = lo demás. "
             "Clasifica por lo que escribe el remitente antes de [mensaje citado]; si es un reenvío interno (de otra tienda Folder, de pedidos@ o un Fwd:) clasifícalo por lo que pide el cliente del correo reenviado.")

    def llama(content, max_tokens):
        body = {"model": modelo, "max_tokens": max_tokens,
                "system": "Clasificas correos que recibe Folder Castellón (papelería, material de oficina, imprenta y regalo publicitario; empresas Distriplus, Logipaper, Ingraf). "
                          "Responde SOLO un JSON.",
                "messages": [{"role": "user", "content": content}]}
        r = http.post(os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com") + "/v1/messages",
                      headers={"x-api-key": clave_claude(), "anthropic-version": "2023-06-01", "content-type": "application/json"}, json=body)
        if r.status_code != 200:
            raise RuntimeError(f"Claude respondió {r.status_code}: {r.text[:200]}")
        t = "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text")
        m = re.search(r"\{[\s\S]*\}", t)
        return json.loads(m.group(0)).get("r", []) if m else []

    def cabecera(i, f):
        adj = ", ".join(json.loads(f["adjuntos"] or "[]"))[:200]
        return (f"[{i}] De: {f['nombre']} <{f['de']}> · {dt.datetime.fromtimestamp(f['ts']).strftime('%d/%m/%Y')}\nAsunto: {f['asunto'] or '(sin asunto)'}\n"
                + (f"Adjuntos: {adj}\n" if adj else ""))

    def fila_res(x, f):
        cl = x.get("c") if x.get("c") in CLASES else "otro"
        return (cl, (x.get("cli") or "")[:120], (x.get("ref") or "")[:80], (x.get("que") or "")[:300], f["id"])

    def clasificar_pdf(f, pdf):
        import base64
        res = llama([{"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": base64.b64encode(pdf).decode()}},
                     {"type": "text", "text": cabecera(0, f) + (f["texto"] or "")[:2500] + "\n\n---\nEl PDF de arriba va adjunto a este correo. Devuelve " + INSTR}], 800)
        return [fila_res(x, f) for x in res[:1]]

    def pdfs_de(filas):
        """Vuelve a abrir los correos (solo los que traen PDF y casi nada de texto) y saca el primer PDF de cada uno."""
        out, ctas = {}, {c["usuario"]: c for c in leer_cuentas()}
        grupos = {}
        for f in filas:
            try:
                cta, carpeta, uv, uid = f["id"].rsplit("|", 3)
            except ValueError:
                continue
            grupos.setdefault((cta, carpeta, uv), []).append((int(uid), f))
        for (cta, carpeta, uv), l in grupos.items():
            if cta not in ctas:
                continue
            c = ctas[cta]
            try:
                M = imaplib.IMAP4_SSL(c["servidor"], c["puerto"], timeout=90)
                M.login(c["usuario"], c["clave"])
                typ, _ = M.select(f'"{carpeta}"' if " " in carpeta else carpeta, readonly=True)
                try:
                    uv_ahora = M.response("UIDVALIDITY")[1][0].decode()
                except Exception:
                    uv_ahora = ""
                if typ != "OK" or uv_ahora != uv:
                    M.logout()
                    continue
                for uid, f in l:
                    try:
                        typ, d = M.uid("fetch", str(uid), "(RFC822.SIZE)")
                        cab = b" ".join((x[0] if isinstance(x, tuple) else x) for x in (d or []) if x)
                        mt = re.search(rb"RFC822\.SIZE (\d+)", cab)
                        if not mt or int(mt.group(1)) > 15_000_000:
                            continue
                        typ, d = M.uid("fetch", str(uid), "(BODY.PEEK[])")
                        raw = next((x[1] for x in d if isinstance(x, tuple)), None)
                        if not raw:
                            continue
                        for part in email.message_from_bytes(raw).walk():
                            fn = (dec(part.get_filename()) or "").lower()
                            if part.get_content_type() == "application/pdf" or fn.endswith(".pdf"):
                                datos = part.get_payload(decode=True) or b""
                                if 0 < len(datos) <= 8_000_000:
                                    out[f["id"]] = datos
                                    break
                    except Exception:
                        continue
                M.logout()
            except Exception:
                continue
        return out

    def clasificar_lote(lote):
        partes = [cabecera(i, f) + (f["texto"] or "")[:2000] for i, f in enumerate(lote)]
        res = llama("\n\n".join(partes) + "\n\n---\nPara cada correo devuelve " + INSTR, 5000)
        out = []
        for x in res:
            try:
                f = lote[int(x.get("i"))]
            except Exception:
                continue
            out.append(fila_res(x, f))
        return out

    def clasificar_todo():
        with lock, con() as c:
            lista = candidatos(c)
            c.executemany("UPDATE hist SET intentos=COALESCE(intentos,0)+1 WHERE id=?", [(f["id"],) for f in lista])
        EST["por_clasificar"] = len(lista)
        EST["clasificados"] = 0
        fallos = 0
        # los que traen un PDF y casi no escriben nada: se lee el PDF (el pedido suele venir ahí)
        con_pdf = [f for f in lista if any(a.lower().endswith(".pdf") for a in json.loads(f["adjuntos"] or "[]"))
                   and len((f["texto"] or "").split("[mensaje citado]")[0].strip()) < 400]
        if con_pdf:
            EST["fase"] = f"Leyendo los PDF adjuntos ({len(con_pdf)})"
            hechos = set()
            for i in range(0, len(con_pdf), 25):
                trozo = con_pdf[i:i + 25]
                pdfs = pdfs_de(trozo)
                for f in trozo:
                    if f["id"] not in pdfs:
                        continue
                    try:
                        res = clasificar_pdf(f, pdfs[f["id"]])
                    except Exception as e:
                        EST["error"] = str(e)[:200]
                        continue
                    if res:
                        with lock, con() as c:
                            c.executemany("UPDATE hist SET clase=?, cli=?, ref=?, que=? WHERE id=?", res)
                        hechos.add(f["id"])
                EST["clasificados"] = len(hechos)
            lista = [f for f in lista if f["id"] not in hechos]
        EST["fase"] = "Clasificando con Claude"
        from concurrent.futures import ThreadPoolExecutor
        lotes = [lista[i:i + 12] for i in range(0, len(lista), 12)]
        malos = [0]

        def uno(lote):
            for intento in range(3):
                try:
                    res = clasificar_lote(lote)
                    with lock, con() as c:
                        c.executemany("UPDATE hist SET clase=?, cli=?, ref=?, que=? WHERE id=?", res)
                    EST["clasificados"] += len(lote)
                    return
                except Exception as e:
                    EST["error"] = str(e)[:200]
                    if "credit balance" in str(e):
                        malos[0] = 99
                        return
                    time.sleep(8 * (intento + 1))
            malos[0] += 1

        # de 4 en 4 a la vez, y cada 40 lotes se recalcula la lista para que vayan saliendo
        for i in range(0, len(lotes), 40):
            with ThreadPoolExecutor(max_workers=2) as ex:   # de 2 en 2 para no saturar el servidor
                list(ex.map(uno, lotes[i:i + 40]))
            if malos[0] > 20:
                raise RuntimeError(EST["error"] or "Demasiados fallos al clasificar")
            if i and i % 200 == 0:   # la lista se recalcula cada 200 lotes, no cada 40
                try:
                    calcular()
                except Exception:
                    pass

    def proceso(desde):
        if EST["leyendo"]:
            return
        EST.update({"leyendo": True, "error": "", "inicio": time.time(), "fin": 0})
        try:
            leer_todo(desde)
            clasificar_todo()
            EST["fase"] = "Cruzando con Odoo"
            calcular()
            EST["fase"] = "Hecho"
        except Exception as e:
            EST["error"] = str(e)[:300]
            EST["fase"] = "Error"
        finally:
            EST["leyendo"] = False
            EST["fin"] = time.time()

    def bucle():
        time.sleep(90)
        while True:
            try:
                d = ajuste("desde")
                if d and leer_cuentas() and not EST["leyendo"]:
                    proceso(dt.date.fromisoformat(ventana()) - dt.timedelta(days=2))   # solo lo reciente; lo viejo ya está leído
                elif not CACHE["datos"] or time.time() - CACHE["t"] > 1800:
                    calcular()
            except Exception:
                pass
            time.sleep(900)
    threading.Thread(target=bucle, daemon=True).start()

    # ---------------- hilos ----------------
    def hilos(filas):
        padre = {}

        def raiz(x):
            while padre.get(x, x) != x:
                padre[x] = padre.get(padre[x], padre[x])
                x = padre[x]
            return x

        def une(a, b):
            ra, rb = raiz(a), raiz(b)
            if ra != rb:
                padre[rb] = ra
        mias = propias()
        por_msgid = {}
        # cada aviso de la secretaria IA (llamadas) es un hilo suyo, aunque lleguen todos con el mismo asunto y cabeceras encadenadas
        secre = {f["id"] for f in filas if "secretariaia" in f"{f['nombre'] or ''} {f['de'] or ''}".lower()}
        for f in filas:
            k = f["id"]
            padre.setdefault(k, k)
            if f["msgid"]:
                if f["msgid"] in por_msgid:
                    if k not in secre and por_msgid[f["msgid"]] not in secre:
                        une(por_msgid[f["msgid"]], k)
                else:
                    por_msgid[f["msgid"]] = k
        for f in filas:
            if f["id"] in secre:
                continue
            refs = re.findall(r"<[^>]+>", (f["inreply"] or "") + " " + (f["refs"] or ""))
            if any(por_msgid.get(r) in secre for r in refs):   # respuesta a una llamada: solo con la que contesta
                refs = re.findall(r"<[^>]+>", f["inreply"] or "")[:1] or refs[-1:]
            for r in refs:
                if r in por_msgid:
                    une(por_msgid[r], f["id"])
        # respuestas sin cabeceras: mismo asunto y mismo interlocutor en 30 días
        ultimo = {}
        for f in sorted(filas, key=lambda x: x["ts"]):
            if f["id"] in secre:
                continue
            na = norm_asunto(f["asunto"])
            otros = [a for a in ([f["de"]] if not f["enviado"] else [a.strip().lower() for a in (f["para"] or "").split(",")]) if a and a not in mias]
            for o in otros:
                k = (na, o)
                if len(na) >= 4 and k in ultimo and es_respuesta(f["asunto"]) and f["ts"] - ultimo[k][1] < 30 * 86400:
                    une(ultimo[k][0], f["id"])
                ultimo[k] = (f["id"], f["ts"])
        return {f["id"]: raiz(f["id"]) for f in filas}

    # ---------------- cruce con Odoo ----------------
    def calcular():
        if CACHE["calculando"]:
            return
        CACHE["calculando"] = True
        try:
            CACHE["datos"] = _calcular()
            CACHE["t"] = time.time()
            CACHE["error"] = ""
            try:
                tmp = cache_f.with_suffix(".tmp")
                tmp.write_text(json.dumps(CACHE["datos"], ensure_ascii=False, default=str), encoding="utf-8")
                tmp.replace(cache_f)
            except Exception as e:
                print("[seguimiento] no se pudo guardar la caché", e, flush=True)
        except Exception as e:
            CACHE["error"] = str(e)[:300]
        finally:
            CACHE["calculando"] = False

    def ventana():
        """Desde cuándo se mira: la última semana (o lo que se pida con «buscar más atrás»), nunca antes de la fecha de inicio."""
        base = ajuste("desde") or "2026-01-01"
        dias = int(CACHE.get("dias") or 7)
        d = (dt.date.today() - dt.timedelta(days=dias)).isoformat()
        return max(base, d)

    def _calcular():
        desde = ventana()
        t0 = dt.datetime.fromisoformat(desde).timestamp()
        mias = propias()
        with con() as c:
            filas = c.execute("SELECT id,cuenta,enviado,msgid,inreply,refs,de,nombre,para,asunto,ts,clase,cli,ref,que,texto,adjuntos FROM hist WHERE ts>=?",
                              (t0 - 20 * 86400,)).fetchall()
            marcas = {r["clave"]: dict(r) for r in c.execute("SELECT * FROM marcas")}
        H = hilos(filas) if filas else {}
        grupos = {}
        for f in filas:
            grupos.setdefault(H[f["id"]], []).append(f)
        # pedidos de venta de Odoo
        sos = odoo.search_read("sale.order", [("date_order", ">=", (dt.date.fromisoformat(desde) - dt.timedelta(days=20)).isoformat()),
                                              ("company_id", "in", EMPRESAS)],
                               ["name", "partner_id", "state", "date_order", "delivery_status", "invoice_status", "amount_untaxed", "amount_total",
                                "company_id", "client_order_ref", "effective_date", "write_date"], EMPRESAS)
        pids = sorted({s["partner_id"][0] for s in sos if s.get("partner_id")})
        com = {}
        for i in range(0, len(pids), 500):
            for p in odoo.search_read("res.partner", [("id", "in", pids[i:i + 500]), ("active", "in", [True, False])], ["commercial_partner_id"], EMPRESAS):
                com[p["id"]] = p["commercial_partner_id"][0] if p.get("commercial_partner_id") else p["id"]
        por_com = {}
        for s in sos:
            s["com"] = com.get(s["partner_id"][0]) if s.get("partner_id") else None
            s["ts"] = dt.datetime.fromisoformat(s["date_order"].replace(" ", "T")).timestamp() if s.get("date_order") else 0
            por_com.setdefault(s["com"], []).append(s)
        # clientes por email
        correos = set()
        for g in grupos.values():
            for f in g:
                if not f["enviado"] and f["de"] and f["de"] not in mias:
                    correos.add(f["de"])
                for e in re.findall(r"[\w.+\-]+@[\w\-]+\.[\w.\-]+", f["texto"] or "")[:6]:
                    if dominio(e) not in PROPIOS:
                        correos.add(e.lower())
        por_mail, por_dom, com_nombre, contacto = {}, {}, {}, {}
        doms = sorted({dominio(e) for e in correos if dominio(e) not in GENERICOS and dominio(e) not in PROPIOS})
        lista = sorted(correos)
        dominio_q = []
        for i in range(0, len(lista), 200):
            dominio_q = ["|"] * (len(lista[i:i + 200]) - 1) + [("email", "=ilike", e) for e in lista[i:i + 200]]
            for p in odoo.search_read("res.partner", dominio_q, ["email", "commercial_partner_id", "name"], EMPRESAS):
                for e in re.findall(r"[\w.+\-]+@[\w\-]+\.[\w.\-]+", (p.get("email") or "").lower()):
                    por_mail.setdefault(e, set()).add(p["commercial_partner_id"][0])
                    com_nombre[p["commercial_partner_id"][0]] = p["commercial_partner_id"][1]
                    if e not in contacto:
                        contacto[e] = p["id"]
        for i in range(0, len(doms), 100):
            q = ["|"] * (len(doms[i:i + 100]) - 1) + [("email", "=ilike", f"%@{d}") for d in doms[i:i + 100]]
            if not doms[i:i + 100]:
                continue
            for p in odoo.search_read("res.partner", q, ["email", "commercial_partner_id"], EMPRESAS):
                for e in re.findall(r"[\w.+\-]+@[\w\-]+\.[\w.\-]+", (p.get("email") or "").lower()):
                    por_dom.setdefault(dominio(e), set()).add(p["commercial_partner_id"][0])
        nombres = {}
        for s in sos:
            if s.get("partner_id"):
                nombres.setdefault(s["com"], s["partner_id"][1])
        por_ref = {}
        for s in sos:
            for r in re.findall(r"[A-Z]{0,4}\d{5,}", (s.get("client_order_ref") or "").upper()):
                por_ref.setdefault(r, []).append(s)
            por_ref.setdefault(s["name"].upper(), []).append(s)

        ahora = time.time()
        items, usados = [], set()
        mapa = {}          # Message-ID de cada correo -> clave de su hilo (para cruzar con la pantalla «Correo»)

        def so_info(s):
            return {"id": s["id"], "ref": s["name"], "estado": s["state"], "entrega": s.get("delivery_status") or "", "factura": s.get("invoice_status") or "",
                    "total": s.get("amount_total") or 0, "base": s.get("amount_untaxed") or 0, "cid": s["company_id"][0],
                    "empresa": {1: "DISTRIPLUS", 4: "LOGIPAPER", 5: "INGRAF"}.get(s["company_id"][0], ""), "fecha": (s.get("date_order") or "")[:10],
                    "cliente": s["partner_id"][1] if s.get("partner_id") else "", "su_ref": s.get("client_order_ref") or ""}

        def tipo_so(s, ult):
            if s["state"] in ("draft", "sent"):
                return "B" if ahora - max(ult, s["ts"]) > 7 * 86400 else None
            if s["state"] == "sale":
                if s.get("delivery_status") in ("pending", "partial", "started") or not s.get("delivery_status"):
                    return "D" if s.get("delivery_status") else ("E" if s.get("invoice_status") == "to invoice" else None)
                if s.get("invoice_status") == "to invoice":
                    return "E"
            return None

        for hk, g in grupos.items():
            g.sort(key=lambda f: f["ts"])
            # las llamadas de la secretaria IA entran todas (aunque la IA no las clasifique como pedido o petición de precio)
            pide = [f for f in g if not f["enviado"] and (f["clase"] in PIDE or es_llamada(f)) and f["ts"] >= t0]
            if not pide:
                continue
            p0 = pide[0]
            ext = [f for f in g if not f["enviado"] and f["de"] not in mias]
            mails = {f["de"] for f in ext}
            for f in g:
                for e in re.findall(r"[\w.+\-]+@[\w\-]+\.[\w.\-]+", f["texto"] or "")[:6]:
                    if dominio(e) not in PROPIOS:
                        mails.add(e.lower())
            coms = set()
            for e in mails:
                coms |= por_mail.get(e, set())
            if not coms:
                for e in mails:
                    coms |= por_dom.get(dominio(e), set())
            # pedido de Odoo que corresponde
            cand = []
            refs = set()
            for f in g:
                for r in re.findall(r"[A-Z]{0,4}\d{5,}|S\d{5}|N3\d/\d+", ((f["ref"] or "") + " " + (f["asunto"] or "")).upper()):
                    refs.add(r)
            for r in refs:
                cand += [s for s in por_ref.get(r, []) if s["id"] not in usados]
            if not cand:
                for cm in coms:
                    cand += [s for s in por_com.get(cm, []) if p0["ts"] - 86400 <= s["ts"] <= p0["ts"] + 20 * 86400 and s["id"] not in usados]
            cand.sort(key=lambda s: (abs(s["ts"] - p0["ts"]), s["ts"]))
            if cand:
                usados.add(cand[0]["id"])
                continue          # ya tiene presupuesto o pedido en Odoo: se sigue desde Ventas
            for f in g:
                if f["msgid"]:
                    mapa[f["msgid"]] = f"h:{p0['id']}"
            ult = g[-1]
            ext_ts = max((f["ts"] for f in g if not f["enviado"] and f["de"] not in mias), default=p0["ts"])
            nuestro = [f for f in g if f["enviado"] or f["de"] in mias]
            contestado = bool(nuestro) and nuestro[-1]["ts"] > ext_ts
            cliente = None
            for e in [p0["de"]] + sorted(mails):
                if e in por_mail and len(por_mail[e]) == 1:
                    cm = next(iter(por_mail[e]))
                    cliente = {"id": cm, "nombre": com_nombre.get(cm) or nombres.get(cm) or "", "contacto": contacto.get(e)}
                    break
            if not cliente and len(coms) == 1:
                cm = next(iter(coms))
                cliente = {"id": cm, "nombre": com_nombre.get(cm) or nombres.get(cm) or "", "contacto": None}
            items.append({"tipo": "C" if any(f["clase"] in ("pedido", "acepta") for f in pide) else "A", "clave": f"h:{p0['id']}", "mid": p0["id"],
                          "ultimo_id": ult["id"], "fecha": dt.datetime.fromtimestamp(p0["ts"]).strftime("%Y-%m-%d"), "asunto": p0["asunto"],
                          "que": p0["que"] or "", "de": p0["de"], "nombre": p0["nombre"], "cuenta": p0["cuenta"], "clase": p0["clase"], "n": len(g),
                          "contestado": contestado, "ext_ts": ext_ts, "ultimo": dt.datetime.fromtimestamp(ult["ts"]).strftime("%Y-%m-%d"),
                          "cli": p0["cli"] or "", "ficha": cliente, "cliente": (cliente or {}).get("nombre") or p0["cli"] or p0["nombre"] or p0["de"],
                          "dias": int((ahora - p0["ts"]) // 86400), "ref": p0["ref"] or "",
                          "pdfs": [{"mid": f["id"], "nombre": a} for f in g if not f["enviado"] for a in json.loads(f["adjuntos"] or "[]") if a.lower().endswith(".pdf")][:6]})
        return {"items": items, "calculado": ahora, "desde": desde, "correos": len(filas), "mapa": mapa}

    def con_marcas(items):
        with con() as c:
            marcas = {r["clave"]: dict(r) for r in c.execute("SELECT * FROM marcas")}
        hoy = dt.date.today().isoformat()
        vivos, avisos, archivados = [], [], []
        for it in items:
            m = marcas.get(it["clave"])
            if m:
                it = {**it, "marca": m}
                if m["estado"] in ("hecho", "descartado", "archivado"):
                    if it.get("ext_ts", 0) > (m.get("cuando") or 0) + 60:
                        it["reabierto"] = True       # el cliente ha vuelto a escribir después de archivarlo
                        it["marca"] = None
                    else:
                        archivados.append(it)
                        continue
                if m["estado"] == "recordar" and m.get("recordar"):
                    if m["recordar"] > hoy:
                        it["dormido"] = True
                    else:
                        avisos.append(it)
            vivos.append(it)
        return vivos, avisos, archivados

    # ---------------- API ----------------
    def solo_admin(request):
        u = current_user(request)
        if not es_admin(u):
            raise HTTPException(403, "Solo el administrador")
        return u

    # ---- bandeja de ALMACÉN: lo que entra en almacen@ + lo que Juan le pasa desde su panel (sin pasar por el email) ----
    ALM = "almacen@foldercastellon.es"
    USU_ALM = {"almacen"}

    def es_alm(u):
        return u in USU_ALM

    def asignados(estado=None):
        with con() as c:
            q = "SELECT * FROM asignados" + (" WHERE estado=?" if estado else "") + " ORDER BY cuando DESC"
            return [dict(r) for r in c.execute(q, (estado,) if estado else ())]

    def puede_ver(request, mid):
        """Admin: todo. Almacén: correos de almacen@ y los hilos que se le han pasado."""
        u = current_user(request)
        if es_admin(u):
            return u
        if not es_alm(u):
            raise HTTPException(403, "No tienes acceso a este correo")
        filas = hilo_de(mid) or []
        if any(f["cuenta"] == ALM for f in filas):
            return u
        ids = {f["id"] for f in filas} | {mid}
        for a in asignados():
            it = json.loads(a["item"] or "{}")
            if it.get("mid") in ids or it.get("ultimo_id") in ids:
                return u
        raise HTTPException(403, "Este correo no está en la bandeja de almacén")

    CUENTA = {"t": 0, "n": {"n": 0, "sin": 0}}

    @app.get("/api/seg")
    def seg(request: Request, recalcular: int = 0, dias: int = 0):
        solo_admin(request)
        if dias and dias != int(CACHE.get("dias") or 7):   # «buscar más atrás»: 7, 30 o desde el inicio
            CACHE["dias"] = max(1, min(dias, 400))
            recalcular = 1
        if recalcular or not CACHE["datos"]:
            if not CACHE["calculando"]:
                threading.Thread(target=calcular, daemon=True).start()
                time.sleep(0.3)
        d = CACHE["datos"] or {"items": [], "calculado": 0, "desde": ajuste("desde") or "", "correos": 0}
        vivos, avisos, archivados = con_marcas(con_llamadas([it for it in d["items"] if it.get("cuenta") != ALM]))
        # contar todo el histórico de correo tarda (tabla grande en el NAS): se guarda 10 minutos
        if time.time() - CUENTA["t"] > 600:
            with con() as c:
                r = c.execute("SELECT COUNT(*) n, SUM(clase IS NULL AND enviado=0 AND lista=0) sin FROM hist").fetchone()
            CUENTA.update(t=time.time(), n=dict(r))
        n = CUENTA["n"]
        return {"items": vivos, "avisos": avisos, "archivados": archivados[-300:], "calculado": d["calculado"], "calculando": CACHE["calculando"], "error": CACHE["error"],
                "desde": ventana(), "dias": int(CACHE.get("dias") or 7), "correos": n["n"] or 0, "sin_clasificar": n["sin"] or 0, "cuentas": [c["usuario"] for c in leer_cuentas()],
                "lectura": {k: EST[k] for k in ("leyendo", "fase", "cuentas", "clasificados", "por_clasificar", "error", "inicio", "fin")}, "tipos": TIPOS}

    @app.get("/api/seg/aviso")
    def seg_aviso(request: Request):
        u = current_user(request)
        if not es_admin(u) or not CACHE["datos"]:
            return {"n": 0}
        vivos, avisos, _ = con_marcas([it for it in CACHE["datos"]["items"] if it.get("cuenta") != ALM])
        nuevos = sum(1 for it in vivos if not it.get("marca") and not it.get("contestado"))
        return {"n": len(avisos) + nuevos, "avisos": len(avisos), "nuevos": nuevos}

    @app.post("/api/seg/leer")
    async def seg_leer(request: Request):
        solo_admin(request)
        b = await request.json() if request.headers.get("content-length") not in (None, "0") else {}
        desde = (b.get("desde") or ajuste("desde") or "2026-01-01")[:10]
        dt.date.fromisoformat(desde)
        if not leer_cuentas():
            raise HTTPException(400, "Primero hay que poner las cuentas en correo_cuentas.txt (carpeta de datos del panel en el NAS): correo;contraseña;servidor IMAP")
        ajuste("desde", desde)
        if not EST["leyendo"]:
            threading.Thread(target=proceso, args=(dt.date.fromisoformat(desde),), daemon=True).start()
        return {"ok": True, "desde": desde}

    @app.post("/api/seg/marca")
    async def seg_marca(request: Request):
        u = solo_admin(request)
        b = await request.json()
        claves = b.get("claves") or [b.get("clave")]
        est = b.get("estado")
        if est not in ("hecho", "descartado", "archivado", "recordar", "abierto"):
            raise HTTPException(400, "Estado no válido")
        with lock, con() as c:
            for k in claves:
                if not k:
                    continue
                if est == "abierto":
                    c.execute("DELETE FROM marcas WHERE clave=?", (k,))
                else:
                    c.execute("INSERT OR REPLACE INTO marcas VALUES (?,?,?,?,?,?)", (k, est, (b.get("recordar") or "")[:10], (b.get("nota") or "")[:500], u, time.time()))
        return {"ok": True, "n": len(claves)}

    # --- enlace con la pantalla «Correo» (Por hacer): un solo estado para el mismo correo ---
    def seg_cerrados(msgids):
        """De estos Message-ID, los que pertenecen a un hilo ya archivado/hecho aquí (y el cliente no ha vuelto a escribir)."""
        d = CACHE["datos"] or {}
        mapa = d.get("mapa") or {}
        claves = {m: mapa[m] for m in msgids if m and m in mapa}
        if not claves:
            return set()
        ext = {it["clave"]: it.get("ext_ts", 0) for it in d.get("items") or []}
        with con() as c:
            marcas = {r["clave"]: dict(r) for r in c.execute("SELECT * FROM marcas")}
        out = set()
        for m, k in claves.items():
            mk = marcas.get(k)
            if mk and mk["estado"] in ("hecho", "descartado", "archivado") and ext.get(k, 0) <= (mk.get("cuando") or 0) + 60:
                out.add(m)
        return out

    def seg_marcar(msgids, estado, recordar, u):
        """Lo marcado en «Correo» se marca también en su hilo de «Correo sin atender»."""
        mapa = (CACHE["datos"] or {}).get("mapa") or {}
        claves = {mapa[m] for m in msgids if m and m in mapa}
        if not claves:
            return 0
        with lock, con() as c:
            for k in claves:
                if estado == "nuevo":
                    c.execute("DELETE FROM marcas WHERE clave=?", (k,))
                else:
                    c.execute("INSERT OR REPLACE INTO marcas VALUES (?,?,?,?,?,?)", (k, estado, (recordar or "")[:10], "desde Correo", u, time.time()))
        return len(claves)
    app.state.seg_cerrados = seg_cerrados
    app.state.seg_marcar = seg_marcar

    def hilo_de(mid):
        with con() as c:
            filas = c.execute("SELECT id,cuenta,carpeta,enviado,msgid,inreply,refs,de,nombre,para,asunto,ts,clase,que,texto,adjuntos FROM hist WHERE ts>=?",
                              (dt.datetime.fromisoformat(ajuste("desde") or "2026-01-01").timestamp() - 20 * 86400,)).fetchall()
        H = hilos(filas)
        hk = H.get(mid)
        return sorted([f for f in filas if hk and H.get(f["id"]) == hk], key=lambda f: f["ts"])

    @app.get("/api/seg/hilo")
    def seg_hilo(mid: str, request: Request):
        puede_ver(request, mid)
        vistos, out = set(), []
        for f in hilo_de(mid):
            if f["msgid"] and f["msgid"] in vistos:
                continue          # el mismo correo leído en dos carpetas
            vistos.add(f["msgid"])
            t = f["texto"] or ""
            nuevo, _, citado = t.partition("[mensaje citado]")
            out.append({"id": f["id"], "enviado": bool(f["enviado"]), "de": f["de"], "nombre": f["nombre"], "para": f["para"], "asunto": f["asunto"],
                        "fecha": dt.datetime.fromtimestamp(f["ts"]).strftime("%d/%m/%Y %H:%M"), "clase": f["clase"], "que": f["que"],
                        "texto": nuevo.strip(), "citado": citado.strip()[:3000], "adjuntos": json.loads(f["adjuntos"] or "[]"), "cuenta": f["cuenta"]})
        return out

    def abrir_imap(cuenta):
        c = next((x for x in leer_cuentas() if x["usuario"] == cuenta), None)
        if not c:
            raise HTTPException(400, f"La cuenta {cuenta} ya no está en el panel")
        M = imaplib.IMAP4_SSL(c["servidor"], c["puerto"], timeout=60)
        M.login(c["usuario"], c["clave"])
        return M, c

    DONDE = {}   # correos que se han movido de carpeta: dónde se han encontrado

    def mensaje_entero(mid):
        cta, carpeta, uv, uid = mid.rsplit("|", 3)
        M, _ = abrir_imap(cta)
        try:
            M.select(f'"{carpeta}"' if " " in carpeta else carpeta, readonly=True)
            typ, d = M.uid("fetch", uid, "(BODY.PEEK[])")
            raw = next((x[1] for x in d or [] if isinstance(x, tuple)), None)
            if not raw:
                # lo han movido de carpeta (archivado, otra carpeta en el móvil…): se busca por su Message-ID en todas las carpetas
                try:
                    with con() as c:
                        r = c.execute("SELECT msgid FROM hist WHERE id=?", (mid,)).fetchone()
                    msgid = (r["msgid"] if r else "") or ""
                except Exception:
                    msgid = ""
                if msgid:
                    typ, cs = M.list()
                    nombres = []
                    for l in cs or []:
                        m_ = re.search(rb'"?([^"]*)"?\s*$', l or b"")
                        if m_ and b"\\Noselect" not in (l or b""):
                            nombres.append(m_.group(1).decode(errors="replace").strip())
                    for n in [carpeta] + [x for x in nombres if x != carpeta]:
                        try:
                            if M.select(f'"{n}"', readonly=True)[0] != "OK":
                                continue
                            typ, ids = M.uid("search", None, "HEADER", "Message-ID", msgid.strip("<>"))
                            u2 = (ids[0].split() if ids and ids[0] else [])
                            if u2:
                                typ, d = M.uid("fetch", u2[-1], "(BODY.PEEK[])")
                                raw = next((x[1] for x in d or [] if isinstance(x, tuple)), None)
                                if raw:
                                    DONDE[mid] = n
                                    break
                        except Exception:
                            continue
        finally:
            try:
                M.logout()
            except Exception:
                pass
        if not raw:
            raise HTTPException(404, "No encuentro ese correo en el servidor (¿lo han movido o borrado?)")
        return email.message_from_bytes(raw)

    @app.get("/api/seg/estructura")
    def seg_estructura(mid: str, request: Request):
        """Admin: las partes del correo (para ver adjuntos que no salen) y en qué carpeta está ahora."""
        solo_admin(request)
        msg = mensaje_entero(mid)
        partes = []
        for part in msg.walk():
            partes.append({"tipo": part.get_content_type(), "nombre": dec(part.get_filename()) or "", "disp": part.get_content_disposition() or "",
                           "multi": part.is_multipart(), "bytes": 0 if part.is_multipart() else len(part.get_payload(decode=True) or b"")})
        adj = [dec(pt.get_filename()) or "adjunto" for pt in msg.walk() if not pt.is_multipart() and (pt.get_filename() or pt.get_content_disposition() == "attachment")]
        try:   # de paso se corrige la lista de adjuntos guardada (se leyó recortada)
            with lock, con() as c:
                c.execute("UPDATE hist SET adjuntos=? WHERE id=?", (json.dumps(adj, ensure_ascii=False), mid))
        except Exception:
            pass
        return {"carpeta": DONDE.get(mid) or mid.rsplit("|", 3)[1], "partes": partes, "adjuntos": adj}

    @app.get("/api/seg/adjunto")
    def seg_adjunto(mid: str, i: int, request: Request):
        puede_ver(request, mid)
        from fastapi.responses import Response as _R
        from urllib.parse import quote
        msg = mensaje_entero(mid)
        n = 0
        for part in msg.walk():
            if part.is_multipart():
                continue
            fn = part.get_filename()
            if fn or part.get_content_disposition() == "attachment":
                if n == i:
                    nombre = dec(fn) or "adjunto"
                    return _R(part.get_payload(decode=True) or b"", media_type=part.get_content_type() or "application/octet-stream",
                              headers={"Content-Disposition": f"inline; filename*=UTF-8''{quote(nombre)}"})
                n += 1
        raise HTTPException(404, "No está ese adjunto")

    @app.post("/api/seg/reenviar")
    async def seg_reenviar(request: Request):
        """{mid, clave?, para, nota}: reenvía el correo (con sus adjuntos) — p. ej. a almacén — desde info@ y lo deja como hecho."""
        u = solo_admin(request)
        from email.message import EmailMessage
        from email.utils import formatdate, make_msgid, formataddr
        b = await request.json()
        para = (b.get("para") or "").strip()
        if not re.fullmatch(r"[\w.+\-]+@[\w\-]+\.[\w.\-]+", para):
            raise HTTPException(400, "Revisa el correo del destinatario")
        with con() as c:
            o = c.execute("SELECT * FROM hist WHERE id=?", (b.get("mid") or "",)).fetchone()
        if not o:
            raise HTTPException(404, "No encuentro el correo original")
        cuentas = leer_cuentas()
        cta = next((x for x in cuentas if x["usuario"].lower() == "info@foldercastellon.es"), None) or next((x for x in cuentas if x["usuario"] == o["cuenta"]), None)
        if not cta:
            raise HTTPException(400, "No hay cuenta para enviar")
        orig = mensaje_entero(o["id"])
        msg = EmailMessage()
        msg["From"] = formataddr(("Folder Castellón", cta["usuario"]))
        msg["To"] = para
        msg["Subject"] = "Fwd: " + re.sub(r"^\s*(fwd?|rv)\s*:\s*", "", o["asunto"] or "", flags=re.I)
        msg["Date"] = formatdate(localtime=True)
        msg["Message-ID"] = make_msgid(domain=dominio(cta["usuario"]))
        cuando = dt.datetime.fromtimestamp(o["ts"]).strftime("%d/%m/%Y %H:%M")
        cuerpo = (o["texto"] or "").replace("[mensaje citado]", "").strip()
        msg.set_content(((b.get("nota") or "").strip() + "\n\n" if (b.get("nota") or "").strip() else "") +
                        f"---------- Mensaje reenviado ----------\nDe: {o['nombre'] or ''} <{o['de']}>\nFecha: {cuando}\nAsunto: {o['asunto'] or ''}\nPara: {o['cuenta']}\n\n{cuerpo}\n")
        adj = []
        for part in orig.walk():
            if part.is_multipart():
                continue
            fn = part.get_filename()
            if fn or part.get_content_disposition() == "attachment":
                datos = part.get_payload(decode=True) or b""
                if datos:
                    tipo = (part.get_content_type() or "application/octet-stream").split("/", 1)
                    msg.add_attachment(datos, maintype=tipo[0], subtype=tipo[1] if len(tipo) > 1 else "octet-stream", filename=dec(fn) or "adjunto")
                    adj.append(dec(fn) or "adjunto")
        enviar_smtp(cta, msg)
        try:
            M, _ = abrir_imap(cta["usuario"])
            env = next((cp for cp, e in carpetas_de(M) if e), None)
            if env:
                M.append(f'"{env}"' if " " in env else env, "(\\Seen)", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
            M.logout()
        except Exception:
            pass
        if b.get("clave"):
            with lock, con() as c:
                c.execute("INSERT OR REPLACE INTO marcas VALUES (?,?,?,?,?,?)", (b["clave"], "hecho", "", f"Reenviado a {para}", u, time.time()))
        return {"ok": True, "adjuntos": adj}

    @app.post("/api/seg/a_almacen")
    async def seg_a_almacen(request: Request):
        """{clave, nota}: Juan pasa un correo ya leído a la bandeja de almacén (sin email). Sale de su lista como hecho."""
        u = solo_admin(request)
        b = await request.json()
        k = b.get("clave") or ""
        it = next((x for x in (CACHE["datos"] or {}).get("items") or [] if x["clave"] == k), None)
        if not it:
            raise HTTPException(404, "No encuentro ese correo; recarga la lista")
        nota = (b.get("nota") or "").strip()[:1000]
        with lock, con() as c:
            c.execute("INSERT OR REPLACE INTO asignados (clave,item,nota,usuario,cuando,estado,hecho_por,hecho_cuando,msgs,reclamado,nuevo_juan,nuevo_alm) VALUES (?,?,?,?,?,?,?,?,'[]',NULL,0,1)", (k, json.dumps(it, ensure_ascii=False, default=str), nota, u, time.time(), "pendiente", None, None))
            c.execute("INSERT OR REPLACE INTO marcas VALUES (?,?,?,?,?,?)", (k, "hecho", "", "Pasado a almacén" + (": " + nota if nota else ""), u, time.time()))
        try:
            av = getattr(app.state, "tr_avisar", None)
            if av:
                av("AC", f"📧 Nuevo correo para preparar: {it.get('cliente') or it.get('de')} — {it.get('asunto') or ''}" + (f"\n{nota}" if nota else "") + "\nLo tienes en el panel → Correos sin atender")
        except Exception:
            pass
        return {"ok": True}

    def a_almacen_msgid(msgid, nota, u):
        """Para «Correo» (pedidos@): pasa a almacén el hilo de ese Message-ID."""
        with con() as c:
            f = c.execute("SELECT * FROM hist WHERE msgid=? ORDER BY ts DESC LIMIT 1", (msgid,)).fetchone()
        if not f:
            raise HTTPException(404, "Ese correo aún no está leído en «Correo sin atender»; prueba dentro de unos minutos")
        mapa = (CACHE["datos"] or {}).get("mapa") or {}
        k = mapa.get(msgid) or f"h:{f['id']}"
        it = next((x for x in (CACHE["datos"] or {}).get("items") or [] if x["clave"] == k), None) or {
            "tipo": "C", "clave": k, "mid": f["id"], "ultimo_id": f["id"], "fecha": dt.datetime.fromtimestamp(f["ts"]).strftime("%Y-%m-%d"),
            "asunto": f["asunto"], "que": f["que"] or "", "de": f["de"], "nombre": f["nombre"], "cuenta": f["cuenta"], "n": 1, "contestado": False,
            "cliente": f["cli"] or f["nombre"] or f["de"], "dias": int((time.time() - f["ts"]) // 86400), "ref": f["ref"] or "", "ficha": None}
        with lock, con() as c:
            c.execute("INSERT OR REPLACE INTO asignados (clave,item,nota,usuario,cuando,estado,hecho_por,hecho_cuando,msgs,reclamado,nuevo_juan,nuevo_alm) VALUES (?,?,?,?,?,?,?,?,'[]',NULL,0,1)", (k, json.dumps(it, ensure_ascii=False, default=str), nota, u, time.time(), "pendiente", None, None))
            c.execute("INSERT OR REPLACE INTO marcas VALUES (?,?,?,?,?,?)", (k, "hecho", "", "Pasado a almacén" + (": " + nota if nota else ""), u, time.time()))
        try:
            av = getattr(app.state, "tr_avisar", None)
            if av:
                av("AC", f"📧 Nuevo correo para preparar: {it.get('cliente') or it.get('de')} — {it.get('asunto') or ''}" + (f"\n{nota}" if nota else "") + "\nLo tienes en el panel → Correos sin atender")
        except Exception:
            pass
        return k
    app.state.seg_a_almacen_msgid = a_almacen_msgid

    # ---------- llamadas de la secretaria IA (entran en info@ como «Resumen llamada») ----------
    def es_llamada(it):
        g = (lambda k: it[k]) if not isinstance(it, dict) else it.get   # vale para dict y para filas de sqlite
        return "secretariaia" in f"{g('nombre') or ''} {g('de') or ''}".lower()

    def info_llamada(mid):
        with con() as c:
            r = c.execute("SELECT datos FROM llamadas WHERE mid=?", (mid,)).fetchone()
            if r and (json.loads(r["datos"]).get("v") == 4 or json.loads(r["datos"]).get("a_mano")):
                return json.loads(r["datos"])
            f = c.execute("SELECT texto, cli FROM hist WHERE id=?", (mid,)).fetchone()
            if f and "Resumen" not in (f["texto"] or ""):   # en el hilo hay respuestas: el aviso es el correo de la secretaria
                g = [x for x in hilo_de(mid) if "Resumen" in (x["texto"] or "") and "secretariaia" in f"{x['nombre'] or ''} {x['de'] or ''}".lower()]
                if g:
                    f = c.execute("SELECT texto, cli FROM hist WHERE id=?", (g[-1]["id"],)).fetchone()
        texto = (f["texto"] if f else "") or ""
        texto = texto.partition("[mensaje citado]")[0]
        mt = re.search(r"Tel[eé]fono[^:+\d]*:?\s*(\+?[\d\s]{9,16})", texto)
        mr = re.search(r"Resumen:\s*(.+?)(?:\n\s*\n|Tel[eé]fono de origen|$)", texto, re.S)
        tel = re.sub(r"\D", "", mt.group(1)) if mt else ""
        d = {"telefono": ("+" + tel if len(tel) > 9 else ("+34" + tel if tel else "")), "resumen": (mr.group(1).strip() if mr else texto.strip())[:1500],
             "v": 4, "oculto": not tel, "cliente": "", "cliente_id": None, "whatsapp": "", "email": "", "es_movil": False}
        if tel:
            try:
                info = app.state.contacto_whatsapp(tel)
                d.update({k: info.get(k) for k in ("cliente", "cliente_id", "contacto", "whatsapp", "whatsapp_de", "email", "es_movil")})
            except Exception as e:
                print("[seguimiento] cliente de la llamada:", e, flush=True)
                return d          # sin guardar: se reintenta la próxima vez
        # no lo tenemos por el teléfono: probar por el nombre que dijo en la llamada
        nom = ((f["cli"] if f else "") or "").strip()
        if not d.get("cliente_id") and len(nom) > 3:
            try:
                ps = odoo.search_read("res.partner", [("name", "ilike", nom), ("parent_id", "=", False)], ["name", "email"], company_ids=[1, 2, 4, 5], limit=3)
                pal = [w for w in re.findall(r"\w{3,}", nom) if w.lower() not in ("del", "las", "los", "s.l", "sl", "sa")]
                while not ps and len(pal) >= 2:   # «Farmacia Marisa Monfort d'Aleixandre» → «Farmacia Marisa Monfort» → «Farmacia Marisa»
                    pal = pal[:-1]
                    ps = odoo.search_read("res.partner", [("parent_id", "=", False)] + [("name", "ilike", w) for w in pal], ["name", "email"], company_ids=[1, 2, 4, 5], limit=3)
                if len(ps) != 1:
                    ps = _parecido_nombre(nom)
                if len(ps) == 1:
                    d.update(cliente=ps[0]["name"], cliente_id=ps[0]["id"], por_nombre=True, email=d.get("email") or ps[0].get("email") or "")
            except Exception as e:
                print("[seguimiento] cliente por nombre:", e, flush=True)
        with lock, con() as c:
            c.execute("INSERT OR REPLACE INTO llamadas VALUES (?,?,?)", (mid, json.dumps(d, ensure_ascii=False), time.time()))
        return d

    def _sin_tildes(x):
        import unicodedata
        return "".join(ch for ch in unicodedata.normalize("NFD", (x or "").lower()) if unicodedata.category(ch) != "Mn")

    GENERICAS = {"farmacia", "colegio", "cliente", "empresa", "tienda", "despacho", "asesoria", "gestoria", "clinica", "hotel", "restaurante",
                 "ingenieria", "papeleria", "academia", "centro", "grupo", "sociedad", "asociacion", "ayuntamiento", "del", "las", "los"}

    def _parecido_nombre(nom):
        """«Farmacia Marisa Monfort d'Aleixandre» → MARISA MONFORT ALEXANDRE; «Axix Ingeniería» → Axis Ingenieria S.C.
        Busca por cada palabra y se queda con el cliente que más palabras comparte (admitiendo una letra cambiada)."""
        import difflib
        pals = [w for w in re.findall(r"\w{3,}", _sin_tildes(nom)) if w not in ("s.l", "sl", "sa", "slu")]
        if not pals:
            return []
        cand = {}
        for w in pals:
            for q in {w, w[:4]} if len(w) >= 5 and w not in GENERICAS else {w}:
                for p in odoo.search_read("res.partner", [("parent_id", "=", False), ("name", "ilike", q)], ["name", "email"], company_ids=[1, 2, 4, 5], limit=40):
                    cand[p["id"]] = p
        def nota(p):
            pn = re.findall(r"\w{3,}", _sin_tildes(p["name"]))
            pt = 0.0
            for w in pals:
                r = max((difflib.SequenceMatcher(None, w, x).ratio() for x in pn), default=0)
                if r >= 0.74:
                    pt += 0.5 if w in GENERICAS else 1
            return pt
        orden = sorted(((nota(p), p) for p in cand.values()), key=lambda t: -t[0])
        if not orden or orden[0][0] < 1.5:
            return []
        if len(orden) > 1 and orden[1][0] >= orden[0][0]:
            return []      # empate: que lo diga una persona
        return [orden[0][1]]

    def con_llamadas(items):
        """Añade a cada llamada el teléfono, el resumen y el cliente de Odoo (se guarda; solo se busca una vez)."""
        for it in items:
            if not es_llamada(it) or it.get("llamada"):
                continue
            try:
                d = info_llamada(it.get("ultimo_id") or it["mid"])
            except Exception as e:
                print("[seguimiento] llamada:", e, flush=True)
                continue
            it["llamada"] = d
            it["cliente"] = d.get("cliente") or (d.get("telefono") or "número oculto")
            if d.get("resumen"):
                it["que"] = d["resumen"][:300]
            if d.get("cliente_id"):
                it["ficha"] = {"id": d["cliente_id"], "nombre": d["cliente"]}
        return items
    app.state.seg_con_llamadas = con_llamadas

    def copia_enviados(asunto, para, html, adjuntos=(), cuenta="info@foldercastellon.es"):
        """Correos que salen por Odoo: deja una copia en Enviados de la cuenta (para verlos en Spark). Si falla, no pasa nada."""
        from email.message import EmailMessage
        from email.utils import formatdate, make_msgid
        try:
            msg = EmailMessage()
            msg["From"] = f"Folder Castellón <{cuenta}>"
            msg["To"] = para
            msg["Subject"] = asunto
            msg["Date"] = formatdate(localtime=True)
            msg["Message-ID"] = make_msgid(domain=cuenta.split("@")[1])
            msg.set_content(re.sub(r"<[^>]+>", "", html.replace("<br>", "\n").replace("</p>", "\n\n")).strip())
            msg.add_alternative(html, subtype="html")
            for nom, datos in adjuntos:
                msg.add_attachment(datos, maintype="application", subtype="octet-stream", filename=nom)
            M, _ = abrir_imap(cuenta)
            env = next((cp for cp, e in carpetas_de(M) if e), None)
            if env:
                M.append(f'"{env}"' if " " in env else env, "(\\Seen)", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
            M.logout()
            return bool(env)
        except Exception as e:
            print("[seguimiento] copia en Enviados:", e, flush=True)
            return False
    app.state.seg_copia_enviados = copia_enviados

    TXT_ACUSE = {
        "pedido": ("pedido", "Lo estamos preparando y le avisaremos cuando esté listo."),
        "presupuesto": ("solicitud de presupuesto", "En breve le enviaremos el presupuesto."),
    }

    @app.post("/api/seg/llamada/cliente")
    async def seg_llamada_cliente(request: Request):
        """{clave, partner_id}: «esta llamada es de este cliente». Se guarda y el teléfono queda en su ficha (como contacto) para reconocerlo la próxima vez."""
        u = solo_admin(request)
        b = await request.json()
        it = next((x for x in (CACHE["datos"] or {}).get("items") or [] if x["clave"] == b.get("clave")), None)
        if not it:
            raise HTTPException(404, "No encuentro esa llamada; recarga la lista")
        con_llamadas([it])
        mid = it.get("ultimo_id") or it["mid"]
        d = dict(it.get("llamada") or {})
        pid = int(b.get("partner_id") or 0)
        p = odoo.search_read("res.partner", [("id", "=", pid)], ["commercial_partner_id", "email"], company_ids=[1, 2, 3, 4, 5])
        if not p:
            raise HTTPException(404, "Cliente no encontrado")
        cp = p[0]["commercial_partner_id"]
        tel = re.sub(r"\D", "", d.get("telefono") or "")
        n = tel[2:] if tel.startswith("34") and len(tel) == 11 else tel
        guardado = ""
        if n and not any(c["id"] == cp[0] for c in (app.state.cliente_por_telefono(n) if getattr(app.state, "cliente_por_telefono", None) else [])):
            bonito = f"+34 {n[:3]} {n[3:5]} {n[5:7]} {n[7:]}" if len(n) == 9 else "+" + tel
            odoo.call("res.partner", "create", [1], vals_list=[{"parent_id": cp[0], "type": "contact", "name": f"Teléfono {'móvil' if n[:1] in '67' else 'fijo'} (llamada)", "phone": bonito}])
            guardado = bonito
        try:
            info = app.state.contacto_whatsapp(n) if n else {}
        except Exception:
            info = {}
        d.update({k: info.get(k) for k in ("contacto", "whatsapp", "whatsapp_de", "email", "es_movil") if info.get(k) is not None})
        d.update(cliente=cp[1], cliente_id=cp[0], por_nombre=False, a_mano=True, email=d.get("email") or p[0].get("email") or "")
        with lock, con() as c:
            c.execute("INSERT OR REPLACE INTO llamadas VALUES (?,?,?)", (mid, json.dumps(d, ensure_ascii=False), time.time()))
        it["llamada"] = d
        return {"ok": True, "llamada": d, "guardado": guardado}

    @app.post("/api/seg/llamada/whatsapp")
    async def seg_llamada_wa(request: Request):
        """{clave, tipo: llamada|pedido|presupuesto}: WhatsApp al cliente desde el número del panel (plantilla aprobada; si nos ha escrito en las últimas 24 h, texto normal)."""
        u = solo_admin(request)
        b = await request.json()
        it = next((x for x in (CACHE["datos"] or {}).get("items") or [] if x["clave"] == b.get("clave")), None)
        if not it:
            raise HTTPException(404, "No encuentro esa llamada; recarga la lista")
        con_llamadas([it])
        d = it.get("llamada") or {}
        wa = re.sub(r"\D", "", b.get("whatsapp") or d.get("whatsapp") or "")
        if not wa:
            raise HTTPException(400, "No hay móvil para WhatsApp: es un fijo y el cliente no tiene móvil en Odoo. Llámale o escríbele un email.")
        tipo = b.get("tipo") or "llamada"
        w = getattr(app.state, "wa_enviar", None)
        if not w:
            raise HTTPException(503, "El WhatsApp del panel no está en marcha")
        if tipo == "llamada":
            texto = ("Hemos recibido una llamada al teléfono de Folder. Para darle mejor atención le podemos atender a través de este WhatsApp "
                     "o, si lo prefiere, por correo electrónico en pedidos@foldercastellon.es")
            r = w(wa, texto, "llamada_recibida", [], u)
        else:
            q, sig = TXT_ACUSE.get(tipo) or TXT_ACUSE["pedido"]
            texto = f"Hola, somos Folder Castellón. Hemos recibido correctamente su {q} por teléfono. {sig} Si necesita algo más, puede escribirnos por aquí o a pedidos@foldercastellon.es"
            r = w(wa, texto, "llamada_acuse", [q, sig], u)
        nota = {"llamada": "💬 WhatsApp enviado: hemos recibido su llamada", "pedido": "💬 WhatsApp: pedido recibido", "presupuesto": "💬 WhatsApp: presupuesto recibido"}.get(tipo, "")
        with lock, con() as c:
            c.execute("INSERT OR REPLACE INTO marcas VALUES (?,?,?,?,?,?)", (it["clave"], "hecho", "", nota + (" (sigue en WhatsApp)" if tipo == "llamada" else ""), u, time.time()))
        return {"ok": True, **r}

    @app.get("/api/seg/almacen")
    def seg_almacen(request: Request):
        u = current_user(request)
        if not (es_admin(u) or es_alm(u)):
            raise HTTPException(403, "Solo almacén")
        d = CACHE["datos"] or {"items": []}
        if not CACHE["datos"] and not CACHE["calculando"]:
            threading.Thread(target=calcular, daemon=True).start()
        propios = [dict(x, origen="almacen") for x in d["items"] if x.get("cuenta") == ALM]
        vivos, avisos, archivados = con_marcas(propios)
        out = []
        for a in asignados():
            it = json.loads(a["item"] or "{}")
            it.update(origen="juan", nota_juan=a["nota"], pasado=a["cuando"], pasado_por=a["usuario"], msgs=json.loads(a["msgs"] or "[]"),
                      reclamado=a["reclamado"], nuevo_juan=bool(a["nuevo_juan"]), nuevo_alm=bool(a["nuevo_alm"]), estado_alm=a["estado"],
                      hecho_por=a["hecho_por"], hecho_cuando=a["hecho_cuando"])
            if a["estado"] == "pendiente":
                out.append(it)
            else:
                it["marca"] = {"estado": a["estado"], "usuario": a["hecho_por"], "cuando": a["hecho_cuando"]}
                archivados.append(it)
        items = sorted(out, key=lambda x: -(x.get("pasado") or 0)) + [x for x in vivos if not x.get("dormido")]
        return {"items": items, "avisos": avisos, "archivados": archivados[-100:], "calculado": d.get("calculado"),
                "cuenta_puesta": any(x["usuario"] == ALM for x in leer_cuentas())}

    @app.get("/api/seg/almacen/aviso")
    def seg_almacen_aviso(request: Request):
        u = current_user(request)
        if not (es_admin(u) or es_alm(u)):
            return {"n": 0}
        if es_admin(u) and not es_alm(u):   # Juan: solo lo que almacén le ha contestado o ha terminado y aún no ha visto
            return {"n": sum(1 for a in asignados() if a["nuevo_juan"])}
        d = CACHE["datos"] or {"items": []}
        vivos, avisos, _ = con_marcas([x for x in d["items"] if x.get("cuenta") == ALM])
        n = sum(1 for a in asignados() if a["estado"] == "pendiente" or a["nuevo_alm"]) + sum(1 for x in vivos if not x.get("marca") and not x.get("contestado")) + len(avisos)
        return {"n": n}

    @app.post("/api/seg/almacen/mensaje")
    async def seg_almacen_mensaje(request: Request):
        """{clave, texto, reclamar?}: notas entre Juan y almacén sobre un correo pasado a almacén. Juan puede reclamar (vuelve a pendiente y avisa)."""
        u = current_user(request)
        if not (es_admin(u) or es_alm(u)):
            raise HTTPException(403, "Solo almacén")
        b = await request.json()
        k, txt = b.get("clave") or "", (b.get("texto") or "").strip()[:2000]
        rec = bool(b.get("reclamar")) and es_admin(u)
        if not txt and not rec:
            raise HTTPException(400, "Escribe el mensaje")
        de_juan = es_admin(u) and not es_alm(u)
        with lock, con() as c:
            a = c.execute("SELECT * FROM asignados WHERE clave=?", (k,)).fetchone()
            if not a:
                raise HTTPException(404, "Ese correo no está en almacén")
            ms = json.loads(a["msgs"] or "[]")
            ms.append({"de": "juan" if de_juan else "almacen", "usuario": u, "texto": txt or "¿Cómo va esto? Sigue sin resolver.", "cuando": time.time(), "reclamo": rec})
            if de_juan:
                c.execute("UPDATE asignados SET msgs=?, nuevo_alm=1, reclamado=COALESCE(?, reclamado), estado=CASE WHEN ? THEN 'pendiente' ELSE estado END WHERE clave=?",
                          (json.dumps(ms, ensure_ascii=False), time.time() if rec else None, 1 if rec else 0, k))
            else:
                c.execute("UPDATE asignados SET msgs=?, nuevo_juan=1, nuevo_alm=0 WHERE clave=?", (json.dumps(ms, ensure_ascii=False), k))
        if de_juan:
            try:
                it = json.loads(a["item"] or "{}")
                av = getattr(app.state, "tr_avisar", None)
                if av:
                    av("AC", f"{'🔔 Juan reclama' if rec else '💬 Juan te escribe'}: {it.get('cliente') or it.get('de')} — {it.get('asunto') or ''}\n{ms[-1]['texto']}\nMíralo en el panel → Correos sin atender")
            except Exception:
                pass
        return {"ok": True}

    @app.post("/api/seg/almacen/devolver")
    async def seg_almacen_devolver(request: Request):
        """{clave}: Juan lo pasó a almacén por error: se le quita a almacén y vuelve a «Correo sin atender» de Juan."""
        u = solo_admin(request)
        b = await request.json()
        k = b.get("clave") or ""
        with lock, con() as c:
            if not c.execute("SELECT 1 FROM asignados WHERE clave=?", (k,)).fetchone():
                raise HTTPException(404, "Ese correo no está en almacén")
            c.execute("DELETE FROM asignados WHERE clave=?", (k,))
            c.execute("DELETE FROM marcas WHERE clave=?", (k,))
        return {"ok": True}

    @app.post("/api/seg/almacen/visto")
    async def seg_almacen_visto(request: Request):
        """Quien abre la bandeja ha visto las respuestas nuevas."""
        u = current_user(request)
        b = await request.json()
        col = "nuevo_juan" if es_admin(u) and not es_alm(u) else "nuevo_alm"
        with lock, con() as c:
            for k in b.get("claves") or []:
                c.execute(f"UPDATE asignados SET {col}=0 WHERE clave=?", (k,))
        return {"ok": True}

    @app.post("/api/seg/almacen/marca")
    async def seg_almacen_marca(request: Request):
        """{claves, estado}: almacén marca como hecho / mañana / vuelve a abrir."""
        u = current_user(request)
        if not (es_admin(u) or es_alm(u)):
            raise HTTPException(403, "Solo almacén")
        b = await request.json()
        est = b.get("estado")
        if est not in ("hecho", "archivado", "recordar", "abierto"):
            raise HTTPException(400, "Estado no válido")
        asig = {a["clave"] for a in asignados()}
        with lock, con() as c:
            for k in b.get("claves") or []:
                if k in asig:
                    if est == "abierto":
                        c.execute("UPDATE asignados SET estado='pendiente', hecho_por=NULL, hecho_cuando=NULL WHERE clave=?", (k,))
                    elif est in ("hecho", "archivado"):
                        c.execute("UPDATE asignados SET estado=?, hecho_por=?, hecho_cuando=?, nuevo_juan=?, nuevo_alm=0 WHERE clave=?", (est, u, time.time(), 0, k))
                elif est == "abierto":
                    c.execute("DELETE FROM marcas WHERE clave=?", (k,))
                else:
                    c.execute("INSERT OR REPLACE INTO marcas VALUES (?,?,?,?,?,?)", (k, est, (b.get("recordar") or "")[:10], "almacén", u, time.time()))
        return {"ok": True}

    @app.post("/api/seg/a_compras")
    async def seg_a_compras(request: Request):
        """{clave, mid, nombre?}: los PDF del correo pasan a la bandeja de Compras como factura (se leen y se crea el borrador) y el correo queda hecho."""
        u = solo_admin(request)
        b = await request.json()
        alta = getattr(app.state, "compras_alta", None)
        if not alta:
            raise HTTPException(400, "El módulo de Compras no está disponible")
        mids = b.get("mids") or [b.get("mid")]
        hechos = []
        for mid in [m for m in mids if m]:
            msg = mensaje_entero(mid)
            for part in msg.walk():
                if part.is_multipart():
                    continue
                fn = dec(part.get_filename()) or ""
                if part.get_content_type() == "application/pdf" or fn.lower().endswith(".pdf"):
                    if b.get("nombre") and fn != b["nombre"]:
                        continue
                    if not b.get("nombre") and re.search(r"packing|orden.?de.?carga|hoja.?de.?carga|picking", fn, re.I):
                        continue   # el packing list no es la factura (Mucho Cartucho/Atramentum manda los dos)
                    datos = part.get_payload(decode=True) or b""
                    if datos.startswith(b"%PDF"):
                        alta(fn or "factura.pdf", datos, "factura", 1, u)
                        hechos.append(fn or "factura.pdf")
        if not hechos:
            raise HTTPException(400, "El correo no trae ningún PDF")
        if b.get("clave"):
            with lock, con() as c:
                c.execute("INSERT OR REPLACE INTO marcas VALUES (?,?,?,?,?,?)", (b["clave"], "hecho", "", "Factura pasada a Compras: " + ", ".join(hechos)[:400], u, time.time()))
        return {"ok": True, "pdfs": hechos}

    def smtp_de(c):
        k = ajuste("smtp:" + c["usuario"])
        if k:
            h, p = k.rsplit(":", 1)
            return [(h, int(p))]
        dom, imap_h = dominio(c["usuario"]), c["servidor"]
        if "ionos" in imap_h:
            hs = ["smtp.ionos.es"]
        elif "securemail.pro" in imap_h:
            hs = ["smtp.securemail.pro"]
        else:
            hs = [f"smtp.{dom}", f"mail.{dom}", imap_h]
        return [(h, p) for h in hs for p in (465, 587)]

    def enviar_smtp(c, msg):
        import smtplib
        import ssl
        err = []
        for h, p in smtp_de(c):
            try:
                if p == 465:
                    S = smtplib.SMTP_SSL(h, p, timeout=40, context=ssl.create_default_context())
                else:
                    S = smtplib.SMTP(h, p, timeout=40)
                    S.starttls(context=ssl.create_default_context())
                S.login(c["usuario"], c["clave"])
                S.send_message(msg)
                S.quit()
                ajuste("smtp:" + c["usuario"], f"{h}:{p}")
                return h
            except Exception as e:
                err.append(f"{h}:{p} {str(e)[:60]}")
        raise HTTPException(400, "No se ha podido enviar: " + " · ".join(err))

    @app.post("/api/seg/llamada/email")
    async def seg_llamada_email(request: Request):
        """{clave, tipo}: cuando no hay móvil para WhatsApp (llama un fijo), el mismo aviso por correo desde info@ al email del cliente."""
        from email.message import EmailMessage
        from email.utils import formatdate, make_msgid, formataddr
        u = solo_admin(request)
        b = await request.json()
        it = next((x for x in (CACHE["datos"] or {}).get("items") or [] if x["clave"] == b.get("clave")), None)
        if not it:
            raise HTTPException(404, "No encuentro esa llamada; recarga la lista")
        con_llamadas([it])
        d = it.get("llamada") or {}
        para = (b.get("email") or d.get("email") or "").strip()
        if not re.fullmatch(r"[\w.+\-]+@[\w\-]+\.[\w.\-]+", para):
            raise HTTPException(400, "El cliente no tiene email en Odoo")
        tipo = b.get("tipo") or "llamada"
        if tipo == "llamada":
            asunto = "Hemos recibido su llamada - Folder Castellón"
            texto = ("Buenos días,\n\nHemos recibido una llamada suya al teléfono de Folder Castellón. "
                     "¿En qué le podemos atender? Puede contestarnos a este correo o escribirnos a pedidos@foldercastellon.es y le atendemos enseguida.\n\n"
                     "Un saludo,\nFolder Castellón")
        else:
            q, sig = TXT_ACUSE.get(tipo) or TXT_ACUSE["pedido"]
            asunto = f"Hemos recibido su {q} - Folder Castellón"
            texto = f"Buenos días,\n\nHemos recibido correctamente su {q} por teléfono. {sig}\n\nSi necesita algo más, puede contestarnos a este correo o escribirnos a pedidos@foldercastellon.es.\n\nUn saludo,\nFolder Castellón"
        cta = next((x for x in leer_cuentas() if x["usuario"] == "info@foldercastellon.es"), None)
        if not cta:
            raise HTTPException(400, "La cuenta info@ no está en el panel")
        msg = EmailMessage()
        msg["From"] = formataddr(("Folder Castellón", cta["usuario"]))
        msg["To"] = para
        msg["Subject"] = asunto
        msg["Date"] = formatdate(localtime=True)
        msg["Message-ID"] = make_msgid(domain=dominio(cta["usuario"]))
        msg.set_content(texto)
        enviar_smtp(cta, msg)
        try:
            M, _ = abrir_imap(cta["usuario"])
            env = next((cp for cp, e in carpetas_de(M) if e), None)
            if env:
                M.append(f'"{env}"' if " " in env else env, "(\\Seen)", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
            M.logout()
        except Exception:
            pass
        nota = {"llamada": "✉️ Email enviado: hemos recibido su llamada", "pedido": "✉️ Email: pedido recibido", "presupuesto": "✉️ Email: presupuesto recibido"}.get(tipo, "")
        with lock, con() as c:
            c.execute("INSERT OR REPLACE INTO marcas VALUES (?,?,?,?,?,?)", (it["clave"], "hecho", "", nota + f" ({para})", u, time.time()))
        return {"ok": True, "para": para}

    @app.post("/api/seg/responder")
    async def seg_responder(request: Request):
        """Responde desde la misma cuenta en la que entró el correo, en el mismo hilo, y deja copia en Enviados (se ve en Spark)."""
        from email.message import EmailMessage
        from email.utils import formatdate, make_msgid, formataddr
        form = await request.form()
        mid = form.get("mid") or ""
        quien = puede_ver(request, mid)
        para = (form.get("para") or "").strip()
        if not para or not re.fullmatch(r"\s*[\w.+\-]+@[\w\-]+\.[\w.\-]+(\s*,\s*[\w.+\-]+@[\w\-]+\.[\w.\-]+)*\s*", para):
            raise HTTPException(400, "Revisa el correo del destinatario")
        cc = (form.get("cc") or "").strip()
        with con() as c:
            o = c.execute("SELECT * FROM hist WHERE id=?", (mid,)).fetchone()
        if not o:
            raise HTTPException(404, "No encuentro el correo original")
        cuenta = form.get("cuenta") or o["cuenta"]
        if not es_admin(quien):   # almacén contesta desde almacen@ (o desde info@ si aún no está puesta)
            cuenta = ALM if any(x["usuario"] == ALM for x in leer_cuentas()) else "info@foldercastellon.es"
        cta = next((x for x in leer_cuentas() if x["usuario"] == cuenta), None)
        if not cta:
            raise HTTPException(400, "Esa cuenta ya no está en el panel")
        msg = EmailMessage()
        msg["From"] = formataddr((form.get("nombre_de") or "Folder Castellón", cta["usuario"]))
        msg["To"] = para
        if cc:
            msg["Cc"] = cc
        msg["Subject"] = (form.get("asunto") or "").strip() or ("Re: " + (o["asunto"] or ""))
        msg["Date"] = formatdate(localtime=True)
        msg["Message-ID"] = make_msgid(domain=dominio(cta["usuario"]))
        if o["msgid"]:
            msg["In-Reply-To"] = o["msgid"]
            msg["References"] = ((o["refs"] or "") + " " + o["msgid"]).strip()[-900:]
        texto = (form.get("texto") or "").rstrip()
        citado = (o["texto"] or "").split("[mensaje citado]")[0].strip()
        cuando = dt.datetime.fromtimestamp(o["ts"]).strftime("%d/%m/%Y %H:%M")
        msg.set_content(texto + f"\n\n\nEl {cuando}, {o['nombre'] or o['de']} <{o['de']}> escribió:\n" + "\n".join("> " + l for l in citado.splitlines()))
        adj = []
        for f in form.getlist("adjuntos"):
            if hasattr(f, "read"):
                datos = await f.read()
                if datos:
                    tipo = (f.content_type or "application/octet-stream").split("/", 1)
                    msg.add_attachment(datos, maintype=tipo[0], subtype=tipo[1] if len(tipo) > 1 else "octet-stream", filename=f.filename)
                    adj.append(f.filename)
        servidor = enviar_smtp(cta, msg)
        # copia en Enviados de esa cuenta
        guardado = False
        try:
            M, _ = abrir_imap(cta["usuario"])
            env = next((cp for cp, e in carpetas_de(M) if e), None)
            if env:
                M.append(f'"{env}"' if " " in env else env, "(\\Seen)", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
                guardado = True
            M.logout()
        except Exception:
            pass
        with lock, con() as c:
            c.execute("INSERT OR IGNORE INTO hist (id,cuenta,carpeta,enviado,msgid,inreply,refs,de,nombre,para,asunto,ts,texto,adjuntos,lista,clase) "
                      "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (f"panel|{msg['Message-ID']}", cta["usuario"], "Enviados (panel)", 1, msg["Message-ID"], o["msgid"] or "", msg.get("References", ""),
                       cta["usuario"], "Nosotros", para, msg["Subject"], time.time(), texto[:4000], json.dumps(adj, ensure_ascii=False), 0, "otro"))
        threading.Thread(target=calcular, daemon=True).start()
        return {"ok": True, "servidor": servidor, "enviados": guardado, "adjuntos": adj}

    # ---------------- cuentas de correo desde el panel (sin tocar el NAS) ----------------
    def mx_de(dom):
        try:
            r = httpx.get("https://dns.google/resolve", params={"name": dom, "type": "MX"}, timeout=10).json()
            return " ".join(a.get("data", "") for a in r.get("Answer", [])).lower()
        except Exception:
            return ""

    def servidores_para(correo):
        dom = dominio(correo)
        mx = mx_de(dom)
        if "ionos" in mx or "1and1" in mx or "kundenserver" in mx:
            return ["imap.ionos.es"], "IONOS"
        if "securemail.pro" in mx or "nominalia" in mx:
            return ["imap.securemail.pro", "pop.securemail.pro"], "Nominalia"
        if "google" in mx:
            return ["imap.gmail.com"], "Google"
        if "outlook" in mx or "office365" in mx:
            return ["outlook.office365.com"], "Microsoft"
        return [f"imap.{dom}", f"mail.{dom}"], mx.split()[-1].rstrip(".") if mx else "desconocido"

    def probar(correo, clave, servidor):
        M = imaplib.IMAP4_SSL(servidor, 993, timeout=25)
        try:
            M.login(correo, clave)
            typ, d = M.select("INBOX", readonly=True)
            return int((d or [b"0"])[0] or 0)
        finally:
            try:
                M.logout()
            except Exception:
                pass

    def escribir_cuenta(correo, clave, servidor, quitar=False):
        lineas = cuentas_f.read_text(encoding="utf-8", errors="ignore").splitlines() if cuentas_f.exists() else [
            "# Cuentas de correo que lee el Panel Folder (una por línea). Formato:", "# correo;contraseña;servidor IMAP"]
        lineas = [l for l in lineas if not (l.strip() and not l.strip().startswith("#") and l.split(";")[0].strip().lower() == correo)]
        if not quitar:
            lineas.append(f"{correo};{clave};{servidor}")
        cuentas_f.write_text("\n".join(lineas) + "\n", encoding="utf-8")
        try:
            os.chmod(cuentas_f, 0o600)
        except Exception:
            pass

    @app.get("/api/seg/cuentas")
    def seg_cuentas(request: Request):
        solo_admin(request)
        return [{"correo": c["usuario"], "servidor": c["servidor"]} for c in leer_cuentas()]

    @app.post("/api/seg/cuentas")
    async def seg_cuenta_nueva(request: Request):
        """Juan escribe la contraseña en el panel; se prueba contra el servidor y se guarda en correo_cuentas.txt del NAS. Nunca se devuelve."""
        solo_admin(request)
        b = await request.json()
        correo = (b.get("correo") or "").strip().lower()
        clave = b.get("clave") or ""
        if not re.fullmatch(r"[\w.+\-]+@[\w\-]+\.[\w.\-]+", correo) or not clave or ";" in clave or "\n" in clave:
            raise HTTPException(400, "Revisa el correo y la contraseña (la contraseña no puede llevar punto y coma)")
        lista = [b["servidor"].strip()] if (b.get("servidor") or "").strip() else servidores_para(correo)[0]
        proveedor = "" if (b.get("servidor") or "").strip() else servidores_para(correo)[1]
        errores = []
        for srv in lista:
            try:
                n = probar(correo, clave, srv)
            except imaplib.IMAP4.error as e:
                errores.append(f"{srv}: la contraseña no entra ({str(e)[:80]})")
                continue
            except Exception as e:
                errores.append(f"{srv}: no responde ({str(e)[:60]})")
                continue
            escribir_cuenta(correo, clave, srv)
            return {"ok": True, "correo": correo, "servidor": srv, "proveedor": proveedor, "bandeja": n}
        raise HTTPException(400, f"No se ha podido entrar ({proveedor or 'servidor indicado'}). " + " · ".join(errores))

    @app.post("/api/seg/cuentas/quitar")
    async def seg_cuenta_quitar(request: Request):
        solo_admin(request)
        b = await request.json()
        correo = (b.get("correo") or "").strip().lower()
        escribir_cuenta(correo, "", "", quitar=True)
        return {"ok": True}
