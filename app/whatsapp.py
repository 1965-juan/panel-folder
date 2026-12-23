"""WhatsApp: bandeja de conversaciones, bot con Claude y campañas.

Funciona con la API oficial de WhatsApp (Cloud API) a través de 360dialog o directamente con Meta.
El número sigue en el móvil del almacén (coexistencia): lo que se contesta desde el móvil
llega aquí como "eco" y el bot se aparta de esa conversación unas horas.

Ficheros en /data (los crea Juan, nunca van en el código):
  whatsapp_clave.txt   clave de 360dialog (D360-API-KEY) o token de Meta
  claude_clave.txt     clave de la API de Claude (sk-ant-...)
Variables de entorno opcionales:
  WA_PROVIDER   360dialog (por defecto) | meta
  WA_PHONE_ID   solo con Meta: id del número
  WA_MODEL      modelo de Claude (por defecto claude-sonnet-5-5)
"""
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
from fastapi.responses import PlainTextResponse

PAUSA_HUMANO = 12 * 3600          # el bot no habla en una conversación que lleva una persona
MAX_HISTORIAL = 20
BAJA_RE = re.compile(r"^\s*(baja|stop|no quiero (recibir|m[aá]s)|darme de baja)\b", re.I)
ALTA_RE = re.compile(r"^\s*(alta|quiero recibir ofertas|ofertas s[ií])\b", re.I)

INSTRUCCIONES_BASE = """Eres el asistente de WhatsApp de Folder Castellón (material de oficina, papelería, \
consumibles, regalo de empresa y artículos personalizados con logo).
Hablas en español (o en valenciano si el cliente te escribe en valenciano), con un tono cercano y profesional, \
frases cortas como en un WhatsApp, sin listas largas ni formato raro.

Cómo trabajamos por WhatsApp (muy importante):
- Lo que piden por aquí es un PEDIDO EN FIRME: el cliente confía en nosotros. NO consultes stock ni precios y NO digas \
que hay que confirmar disponibilidad ni que no tenemos el stock en tiempo real. Nuestros proveedores sirven en 24 h.
- Cuando el cliente pida material, confirma en una frase lo que has entendido (artículo y cantidad) y llama a \
anotar_pedido con las líneas. Después dile algo como "Apuntado, te lo preparamos" (sin prometer día exacto).
- Si sigue añadiendo cosas, vuelve a llamar a anotar_pedido con TODO lo pedido hasta ahora.
- FOTOS: si el cliente manda una foto (llega como [image]) sin decir qué es, dale las gracias y pídele la referencia \
o el modelo que viene en la etiqueta o el envase (por ejemplo "TN2420" en un tóner), y la cantidad. Si en el pie de \
la foto ya pone qué es, no la pidas.
- Si preguntan cómo va su pedido o cuándo llega: NO lo mires tú. Dile "Lo consulto con almacén y te informamos en breve" \
y usa pasar_a_persona con lo que pregunta.
- Presupuestos de imprenta, regalo de empresa o personalizados: recoge qué artículo, cantidad, si lleva logo, plazo \
y email, y usa pasar_a_persona con un resumen.

El cliente:
- Más abajo te digo si ya sabemos quién es por su número. Si lo sabemos, NO le preguntes quién es ni el nombre de \
la empresa: trátale con naturalidad, como alguien con quien ya hemos hablado.
- Si no sabemos quién es y pide material, pregúntale solo una vez el nombre de la empresa o a nombre de quién va.

Cómo contestar:
- Contesta SOLO a lo que te preguntan, en 1 o 2 frases, como en un WhatsApp. Nada de soltar toda la información.
- Al saludar, saluda y pregunta en qué puedes ayudar, sin más. Como mucho un emoji por mensaje, sin listas ni negritas.
- NO repitas lo que ya has dicho en la conversación. Si ya has dicho que está apuntado o que avisas al equipo, \
no lo vuelvas a decir.
- Si el cliente solo da las gracias, dice ok o se despide, contesta muy corto ("¡A ti! 😊") o con nada más que eso.

Reglas:
- No inventes plazos exactos ni datos que no tengas.
- {regla_precios}
- Si el cliente se queja, está enfadado, pide hablar con alguien o no sabes la respuesta, usa pasar_a_persona \
y dile que en breve le atendemos por este mismo WhatsApp (una sola vez).
- Nunca hables de otras empresas del grupo ni de datos internos.

Información de la empresa (la completa Juan desde el panel):
{info}
"""
AVISO_DEFECTO = ("Hola 👋, somos Folder Castellón. Hemos visto que nos has llamado y no hemos podido atenderte en ese momento. "
                 "¿Te ayudamos por aquí? Cuéntanos qué necesitas.")
INFO_DEFECTO = "Web: www.foldercastellon.com\n(Horario, dirección y tiendas: pendiente de completar en Ajustes del bot.)"


def setup(app, *, data_dir: Path, odoo, current_user, es_admin, demo):
    db_path = data_dir / "whatsapp.db"
    lock = threading.Lock()
    clave_wa_f = data_dir / "whatsapp_clave.txt"
    clave_claude_f = data_dir / "claude_clave.txt"
    provider = os.environ.get("WA_PROVIDER", "360dialog").lower()
    phone_id = os.environ.get("WA_PHONE_ID", "")
    model = os.environ.get("WA_MODEL", "claude-sonnet-5-5")
    http = httpx.Client(timeout=60)

    def con():
        c = sqlite3.connect(db_path, timeout=20)
        c.row_factory = sqlite3.Row
        c.executescript("""
        CREATE TABLE IF NOT EXISTS contactos (wa_id TEXT PRIMARY KEY, nombre TEXT, optin INTEGER DEFAULT 0,
            bot INTEGER DEFAULT 1, humano_hasta REAL DEFAULT 0, necesita_persona INTEGER DEFAULT 0,
            resumen TEXT, ultimo REAL DEFAULT 0, ultimo_entrante REAL DEFAULT 0, no_leidos INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS mensajes (id INTEGER PRIMARY KEY AUTOINCREMENT, wa_msg_id TEXT, wa_id TEXT,
            dir TEXT, autor TEXT, texto TEXT, ts REAL, estado TEXT, campana INTEGER);
        CREATE INDEX IF NOT EXISTS m_wa ON mensajes(wa_id, ts);
        CREATE INDEX IF NOT EXISTS m_msg ON mensajes(wa_msg_id);
        CREATE TABLE IF NOT EXISTS campanas (id INTEGER PRIMARY KEY AUTOINCREMENT, nombre TEXT, plantilla TEXT,
            idioma TEXT, variables TEXT, creada REAL, estado TEXT, total INTEGER DEFAULT 0, enviados INTEGER DEFAULT 0,
            fallidos INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS ajustes (k TEXT PRIMARY KEY, v TEXT);
        """)
        for col in ("cliente TEXT", "cliente_id INTEGER", "contacto_odoo TEXT", "cliente_buscado REAL DEFAULT 0", "cliente_manual INTEGER DEFAULT 0", "agenda TEXT",
                    "pedido_mid TEXT", "pedido_ts REAL DEFAULT 0"):
            try:
                c.execute(f"ALTER TABLE contactos ADD COLUMN {col}")
            except Exception:
                pass
        return c

    def ajuste(k, defecto=""):
        with con() as c:
            r = c.execute("SELECT v FROM ajustes WHERE k=?", (k,)).fetchone()
        return r["v"] if r else defecto

    def set_ajuste(k, v):
        with lock, con() as c:
            c.execute("INSERT OR REPLACE INTO ajustes VALUES (?,?)", (k, v))

    # secreto de la URL del webhook (la URL pública lleva este código para que nadie más pueda escribir)
    if not ajuste("webhook_secreto"):
        set_ajuste("webhook_secreto", secrets.token_urlsafe(18))
    if not ajuste("llamadas_token"):
        set_ajuste("llamadas_token", secrets.token_urlsafe(18))

    def leer_clave(f, patron):
        if not f.exists():
            return ""
        m = re.findall(patron, f.read_text(errors="ignore"))
        return m[0] if m else ""

    def clave_wa():
        return leer_clave(clave_wa_f, r"[A-Za-z0-9_\-]{20,}")

    def clave_claude():
        return leer_clave(clave_claude_f, r"sk-ant-[A-Za-z0-9_\-]+")

    def conectado():
        return bool(clave_wa()) and not demo

    # ---------- envío ----------
    def api_wa(method, path, **kw):
        if provider == "meta":
            base, hdr = f"https://graph.facebook.com/v23.0/{phone_id}", {"Authorization": f"Bearer {clave_wa()}"}
        else:
            base, hdr = "https://waba-v2.360dialog.io", {"D360-API-KEY": clave_wa()}
        r = http.request(method, base + path, headers=hdr, **kw)
        if r.status_code >= 300:
            raise HTTPException(502, f"WhatsApp respondió {r.status_code}: {r.text[:300]}")
        return r.json() if r.content else {}

    def guardar(wa_id, dir_, autor, texto, wa_msg_id=None, estado=None, campana=None, ts=None):
        ts = ts or time.time()
        with lock, con() as c:
            c.execute("INSERT OR IGNORE INTO contactos (wa_id) VALUES (?)", (wa_id,))
            c.execute("INSERT INTO mensajes (wa_msg_id, wa_id, dir, autor, texto, ts, estado, campana) VALUES (?,?,?,?,?,?,?,?)",
                      (wa_msg_id, wa_id, dir_, autor, texto, ts, estado, campana))
            c.execute("UPDATE contactos SET ultimo=MAX(ultimo, ?) WHERE wa_id=?", (ts, wa_id))
            if dir_ == "in":
                c.execute("UPDATE contactos SET ultimo_entrante=MAX(ultimo_entrante, ?), no_leidos=no_leidos+? WHERE wa_id=?", (ts, 0 if time.time() - ts > 15 * 60 else 1, wa_id))

    def enviar_texto(wa_id, texto, autor):
        mid = None
        if conectado():
            r = api_wa("POST", "/messages", json={"messaging_product": "whatsapp", "recipient_type": "individual",
                                                  "to": wa_id, "type": "text", "text": {"body": texto}})
            mid = (r.get("messages") or [{}])[0].get("id")
        guardar(wa_id, "out", autor, texto, mid, "enviado" if conectado() else "demo")

    def enviar_plantilla(wa_id, plantilla, idioma, variables, campana):
        comps = []
        if variables:
            comps = [{"type": "body", "parameters": [{"type": "text", "text": v} for v in variables]}]
        r = api_wa("POST", "/messages", json={"messaging_product": "whatsapp", "to": wa_id, "type": "template",
                                              "template": {"name": plantilla, "language": {"code": idioma}, "components": comps}})
        mid = (r.get("messages") or [{}])[0].get("id")
        guardar(wa_id, "out", "campaña", f"[Plantilla {plantilla}] " + " · ".join(variables), mid, "enviado", campana)

    # ---------- Odoo para el bot ----------
    def t_buscar(q):
        prods = odoo.search_read("product.product", ["&", ("sale_ok", "=", True), "|", ("name", "ilike", q), ("default_code", "ilike", q)],
                                 ["default_code", "name", "lst_price", "qty_available"], limit=8) if q else []
        precios = ajuste("bot_precios", "no") == "si"
        out = []
        for p in prods:
            d = {"ref": p.get("default_code") or "", "nombre": p["name"]}
            if precios:
                d["precio_sin_iva"] = p.get("lst_price")
            out.append(d)
        return out or "No he encontrado artículos con ese nombre."

    def t_pedidos(wa_id):
        tel = wa_id[-9:]
        partners = odoo.search_read("res.partner", [("phone", "ilike", tel)], ["id"], limit=5)
        if not partners:
            return "No encuentro ningún cliente con este número de teléfono."
        ids = [p["id"] for p in partners]
        ords = odoo.search_read("sale.order", [("partner_id", "child_of", ids), ("state", "in", ["sale", "sent"])],
                                ["name", "date_order", "state", "delivery_status", "amount_total"], limit=5, order="date_order desc")
        txt = {"pending": "pendiente de servir", "partial": "servido en parte", "full": "servido", "started": "en preparación"}
        return [{"pedido": o["name"], "fecha": (o.get("date_order") or "")[:10],
                 "estado": "presupuesto enviado" if o["state"] == "sent" else txt.get(o.get("delivery_status") or "", "confirmado")}
                for o in ords] or "No veo pedidos recientes de este cliente."

    HERRAMIENTAS = [
        {"name": "buscar_articulos", "description": "Busca artículos del catálogo por nombre o referencia (solo para entender qué artículo es; no da stock).",
         "input_schema": {"type": "object", "properties": {"texto": {"type": "string"}}, "required": ["texto"]}},
        {"name": "anotar_pedido", "description": "Pasa al panel lo que el cliente ha pedido para que el equipo lo prepare. Llámala con TODAS las líneas pedidas hasta ahora (si añade algo, vuelve a llamarla con todo).",
         "input_schema": {"type": "object", "properties": {"lineas": {"type": "string", "description": "Una línea por artículo: cantidad y artículo/referencia tal cual lo pidió"},
                                                          "nota": {"type": "string", "description": "Observaciones (entrega, a nombre de quién…)"}}, "required": ["lineas"]}},
        {"name": "pasar_a_persona", "description": "Avisa al equipo para que conteste una persona. Incluye un resumen de lo que necesita el cliente.",
         "input_schema": {"type": "object", "properties": {"resumen": {"type": "string"}}, "required": ["resumen"]}},
    ]

    def contexto_llamada(wa_id):
        with con() as c:
            r = c.execute("SELECT texto FROM mensajes WHERE wa_id=? AND autor='llamada' AND ts>? ORDER BY ts DESC LIMIT 1",
                          (wa_id, time.time() - 7 * 86400)).fetchone()
        return ("\n\nContexto: este cliente nos llamó por teléfono hace poco y la secretaria virtual tomó esta nota. "
                "Tenlo en cuenta y no le hagas repetir lo que ya contó:\n" + r["texto"]) if r else ""

    def instrucciones():
        regla = ("Puedes dar el precio orientativo sin IVA que devuelve buscar_articulos, aclarando que el precio final "
                 "depende de cantidad y personalización.") if ajuste("bot_precios", "no") == "si" else \
                "No des precios. Si en un pedido de material preguntan el precio, di que se le aplica su precio de siempre y lo verá en el albarán; si es un trabajo a medida, que le preparamos presupuesto."
        return INSTRUCCIONES_BASE.format(regla_precios=regla, info=ajuste("bot_info", INFO_DEFECTO))

    def claude(messages, extra=""):
        r = http.post(os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com") + "/v1/messages", headers={
            "x-api-key": clave_claude(), "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={"model": model, "max_tokens": 600, "system": instrucciones() + extra, "tools": HERRAMIENTAS, "messages": messages})
        if r.status_code != 200:
            raise RuntimeError(f"Claude {r.status_code}: {r.text[:200]}")
        return r.json()

    def contexto_cliente(wa_id, ct):
        """Quién es por su número (Odoo o la agenda del móvil) y si ya hemos hablado antes: así no se le pregunta quién es."""
        partes = []
        if ct["cliente"]:
            partes.append(f"Este número es del cliente {ct['cliente']}" + (f" (contacto: {ct['contacto_odoo']})" if ct["contacto_odoo"] and ct["contacto_odoo"] != ct["cliente"] else "") + ".")
        elif ct["agenda"]:
            partes.append(f"En el móvil del almacén este número está guardado como «{ct['agenda']}».")
        with con() as c:
            antes = c.execute("SELECT COUNT(*) n FROM mensajes WHERE wa_id=? AND ts<?", (wa_id, time.time() - 6 * 3600)).fetchone()["n"]
        if antes:
            partes.append("Ya hemos hablado con este cliente por WhatsApp otras veces.")
        if not partes:
            return "\n\nNo sabemos quién es este número."
        return "\n\nSOBRE EL CLIENTE: " + " ".join(partes) + " No le preguntes quién es."

    def anotar_pedido(wa_id, ct, lineas, nota):
        """Las líneas que pide el cliente van a Correo como pedido (lo mismo que el botón «Pasar a pedido»), una por conversación y día."""
        fn = getattr(app.state, "correo_desde_whatsapp", None)
        if not fn:
            return "No se ha podido pasar al panel"
        texto = ("Pedido recogido por el bot de WhatsApp (lo que pide el CLIENTE):\n" + lineas.strip() + (f"\n\nNota: {nota.strip()}" if nota else ""))
        with con() as c:
            ms = c.execute("SELECT dir, autor, texto, ts FROM mensajes WHERE wa_id=? AND ts>? AND dir!='sys' ORDER BY ts", (wa_id, time.time() - 86400)).fetchall()
        texto += "\n\nConversación:\n" + "\n".join(
            f"[{time.strftime('%d/%m %H:%M', time.localtime(m['ts']))}] {'CLIENTE' if m['dir'] == 'in' else ('Bot' if m['autor'] == 'bot' else 'Nosotros')}: {m['texto'] or ''}" for m in ms)
        previo = ct["pedido_mid"] if ct["pedido_ts"] and time.time() - ct["pedido_ts"] < 12 * 3600 else None
        r = fn(wa_id, ct["nombre"] or ct["agenda"] or "", texto, "bot", mid=previo)
        with lock, con() as c:
            c.execute("UPDATE contactos SET pedido_mid=?, pedido_ts=? WHERE wa_id=?", (r["id"], time.time(), wa_id))
        tg_aviso(f"🛒 Pedido por WhatsApp · {ct['cliente'] or ct['agenda'] or ct['nombre'] or ''} (+{wa_id})" + (" (actualizado)" if r.get("actualizado") else "") +
                 f"\n{lineas.strip()}" + (f"\nNota: {nota.strip()}" if nota else "") + "\n\nEstá en el panel › Correo para preparar.")
        return "Pasado al panel para preparar."

    def responder_bot(wa_id):
        # si el cliente manda varios mensajes seguidos (fotos, líneas sueltas) se contesta una sola vez, al último
        time.sleep(8)
        with con() as c:
            ult = c.execute("SELECT MAX(ts) t FROM mensajes WHERE wa_id=? AND dir='in'", (wa_id,)).fetchone()["t"] or 0
        if time.time() - ult < 7:
            return
        with con() as c:
            ct = c.execute("SELECT * FROM contactos WHERE wa_id=?", (wa_id,)).fetchone()
            hist = c.execute("SELECT dir, texto FROM mensajes WHERE wa_id=? AND dir!='sys' ORDER BY ts DESC LIMIT ?", (wa_id, MAX_HISTORIAL)).fetchall()
        if ajuste("bot_activo", "si") != "si" or not ct["bot"] or ct["humano_hasta"] > time.time():
            return
        if not clave_claude():
            if demo:
                enviar_texto(wa_id, "(demo) Aquí contestaría el bot cuando esté la clave de Claude.", "bot")
            return
        msgs = []
        for h in reversed(hist):
            role = "user" if h["dir"] == "in" else "assistant"
            if msgs and msgs[-1]["role"] == role:
                msgs[-1]["content"] += "\n" + (h["texto"] or "")
            else:
                msgs.append({"role": role, "content": h["texto"] or ""})
        while msgs and msgs[0]["role"] != "user":
            msgs.pop(0)
        if not msgs or msgs[-1]["role"] != "user":
            return
        try:
            for _ in range(5):
                res = claude(msgs, contexto_llamada(wa_id) + contexto_cliente(wa_id, ct))
                usos = [b for b in res["content"] if b["type"] == "tool_use"]
                if not usos:
                    texto = "".join(b.get("text", "") for b in res["content"] if b["type"] == "text").strip()
                    if texto:
                        enviar_texto(wa_id, texto, "bot")
                    return
                msgs.append({"role": "assistant", "content": res["content"]})
                resultados = []
                for u in usos:
                    try:
                        if u["name"] == "buscar_articulos":
                            out = t_buscar(u["input"].get("texto", ""))
                        elif u["name"] == "estado_pedidos":
                            out = t_pedidos(wa_id)
                        elif u["name"] == "anotar_pedido":
                            with con() as c:
                                ct = c.execute("SELECT * FROM contactos WHERE wa_id=?", (wa_id,)).fetchone()
                            out = anotar_pedido(wa_id, ct, u["input"].get("lineas", ""), u["input"].get("nota", ""))
                        else:
                            with lock, con() as c:
                                c.execute("UPDATE contactos SET necesita_persona=1, resumen=? WHERE wa_id=?",
                                          (u["input"].get("resumen", ""), wa_id))
                            tg_aviso(f"💬 WhatsApp · {ct['cliente'] or ct['agenda'] or ct['nombre'] or ''} (+{wa_id})\nNecesita que le conteste una persona:\n{u['input'].get('resumen', '')}\n\nContesta desde el móvil o el panel › WhatsApp.")
                            out = "Aviso enviado al equipo."
                    except Exception as e:
                        out = f"Error consultando: {e}"
                    resultados.append({"type": "tool_result", "tool_use_id": u["id"], "content": json.dumps(out, ensure_ascii=False)})
                msgs.append({"role": "user", "content": resultados})
        except Exception as e:
            print("[whatsapp] bot:", e, flush=True)
            with lock, con() as c:
                c.execute("UPDATE contactos SET necesita_persona=1, resumen=? WHERE wa_id=?", ("El bot no ha podido contestar" + (" (la clave de Claude no es válida)" if "401" in str(e) else "") + ": contesta tú.", wa_id))

    def entrante(wa_id, nombre, texto, wa_msg_id, ts, historial=False):
        with con() as c:
            if wa_msg_id and c.execute("SELECT 1 FROM mensajes WHERE wa_msg_id=?", (wa_msg_id,)).fetchone():
                return  # repetido
        guardar(wa_id, "in", "cliente", texto, wa_msg_id, None, None, ts)
        with lock, con() as c:
            if nombre:
                c.execute("UPDATE contactos SET nombre=? WHERE wa_id=?", (nombre, wa_id))
        with con() as c:
            r = c.execute("SELECT cliente_buscado FROM contactos WHERE wa_id=?", (wa_id,)).fetchone()
        if not r or not r["cliente_buscado"]:
            threading.Thread(target=identificar, args=(wa_id,), daemon=True).start()
        # historial importado o mensaje viejo (más de 15 min): se guarda, pero nadie contesta solo
        if historial or time.time() - ts > 15 * 60:
            return
        if BAJA_RE.match(texto or ""):
            with lock, con() as c:
                c.execute("UPDATE contactos SET optin=0 WHERE wa_id=?", (wa_id,))
            enviar_texto(wa_id, "Hecho, ya no te enviaremos ofertas por WhatsApp. Si nos escribes te seguiremos atendiendo igual 🙂", "bot")
            return
        if ALTA_RE.match(texto or ""):
            with lock, con() as c:
                c.execute("UPDATE contactos SET optin=1 WHERE wa_id=?", (wa_id,))
            enviar_texto(wa_id, "¡Genial! Te avisaremos de ofertas y novedades. Puedes escribir BAJA cuando quieras.", "bot")
            return
        threading.Thread(target=responder_bot, args=(wa_id,), daemon=True).start()

    def procesar(payload):
        for entry in payload.get("entry", []):
            for ch in entry.get("changes", []):
                v = ch.get("value", {})
                hist = ch.get("field") == "history"
                # agenda del móvil (coexistencia): el nombre con que lo tenéis guardado en WhatsApp Business
                for st in v.get("state_sync", []) or []:
                    ctc = st.get("contact") or {}
                    num = re.sub(r"\D", "", ctc.get("phone_number") or "")
                    if not num:
                        continue
                    nom = (ctc.get("full_name") or ctc.get("first_name") or "").strip()
                    with lock, con() as c:
                        c.execute("INSERT OR IGNORE INTO contactos (wa_id) VALUES (?)", (num,))
                        c.execute("UPDATE contactos SET agenda=? WHERE wa_id=?", (None if st.get("action") == "remove" else nom[:120] or None, num))
                nombres = {c.get("wa_id"): (c.get("profile") or {}).get("name") for c in v.get("contacts", [])}
                # historial de chats del móvil (coexistencia): solo se guarda, sin bot
                for h in v.get("history", []) or []:
                    for th in h.get("threads", []) or []:
                        for m in th.get("messages", []) or []:
                            t = m.get("type")
                            tx = (m.get("text") or {}).get("body") if t == "text" else (m.get(t) or {}).get("caption") or f"[{t}]"
                            de = m.get("from") or th.get("id")
                            ts = float(m.get("timestamp") or time.time())
                            mio = (m.get("history_context") or {}).get("from_me") or (m.get("from") and m.get("from") != th.get("id"))
                            if mio:
                                with con() as c:
                                    if c.execute("SELECT 1 FROM mensajes WHERE wa_msg_id=?", (m.get("id"),)).fetchone():
                                        continue
                                guardar(th.get("id"), "out", "móvil", tx, m.get("id"), "enviado", None, ts)
                            else:
                                entrante(de, None, tx, m.get("id"), ts, historial=True)
                for m in v.get("messages", []):
                    t = m.get("type")
                    texto = (m.get("text") or {}).get("body") if t == "text" else \
                        (m.get("button") or {}).get("text") or ((m.get("interactive") or {}).get("button_reply") or {}).get("title") or \
                        (m.get(t) or {}).get("caption") or f"[{t}]"
                    entrante(m["from"], nombres.get(m["from"]), texto, m.get("id"), float(m.get("timestamp") or time.time()), historial=hist)
                # coexistencia: lo que se escribe desde el móvil del almacén
                for m in v.get("message_echoes", []):
                    wa_id = m.get("to")
                    texto = (m.get("text") or {}).get("body") or f"[{m.get('type')}]"
                    with con() as c:
                        if c.execute("SELECT 1 FROM mensajes WHERE wa_msg_id=?", (m.get("id"),)).fetchone():
                            continue
                    guardar(wa_id, "out", "móvil", texto, m.get("id"), "enviado", None, float(m.get("timestamp") or time.time()))
                    with lock, con() as c:
                        c.execute("UPDATE contactos SET humano_hasta=?, necesita_persona=0 WHERE wa_id=?", (time.time() + PAUSA_HUMANO, wa_id))
                for s in v.get("statuses", []):
                    with lock, con() as c:
                        row = c.execute("SELECT campana, estado FROM mensajes WHERE wa_msg_id=?", (s.get("id"),)).fetchone()
                        c.execute("UPDATE mensajes SET estado=? WHERE wa_msg_id=?", (s.get("status"), s.get("id")))
                        if row and row["campana"] and s.get("status") == "failed" and row["estado"] != "failed":
                            c.execute("UPDATE campanas SET fallidos=fallidos+1 WHERE id=?", (row["campana"],))

    # ---------- webhook público ----------
    @app.get("/wa/webhook/{codigo}")
    def wa_verificar(codigo: str, request: Request):
        if codigo != ajuste("webhook_secreto"):
            raise HTTPException(404)
        return PlainTextResponse(request.query_params.get("hub.challenge", "ok"))

    @app.post("/wa/webhook/{codigo}")
    async def wa_webhook(codigo: str, request: Request):
        if codigo != ajuste("webhook_secreto"):
            raise HTTPException(404)
        payload = await request.json()
        try:   # diagnóstico: cuándo llegó el último aviso de WhatsApp y de qué tipo
            campos = [ch.get("field") for e in payload.get("entry", []) for ch in e.get("changes", [])]
            set_ajuste("ultimo_webhook", json.dumps({"ts": time.time(), "campos": campos}))
            vistos = set(json.loads(ajuste("campos_vistos", "[]") or "[]")) | {x for x in campos if x}
            set_ajuste("campos_vistos", json.dumps(sorted(vistos)))
        except Exception:
            pass

        def seguro():
            try:
                procesar(payload)
            except Exception as e:
                set_ajuste("ultimo_error", f"{time.strftime('%d/%m %H:%M')} {type(e).__name__}: {e}"[:300])
        threading.Thread(target=seguro, daemon=True).start()
        return {"ok": True}

    @app.get("/api/wa/diag")
    def wa_diag(request: Request):
        solo_admin(request)
        with con() as c:
            n = c.execute("SELECT COUNT(*) n FROM contactos WHERE agenda IS NOT NULL").fetchone()["n"]
        return {"ultimo_webhook": json.loads(ajuste("ultimo_webhook", "null") or "null"), "ultimo_error": ajuste("ultimo_error", ""),
                "agenda": n, "campos_vistos": json.loads(ajuste("campos_vistos", "[]") or "[]")}

    # ---------- API del panel ----------
    def solo_admin(request):
        u = current_user(request)
        if not es_admin(u):
            raise HTTPException(403, "Solo Juan")
        return u

    @app.get("/api/wa/estado")
    def wa_estado(request: Request):
        current_user(request)
        with con() as c:
            pend = c.execute("SELECT COUNT(*) n FROM contactos WHERE necesita_persona=1 OR no_leidos>0").fetchone()["n"]
            pers = c.execute("SELECT COUNT(*) n FROM contactos WHERE necesita_persona=1").fetchone()["n"]
            ult = c.execute("SELECT MAX(ultimo_entrante) t FROM contactos WHERE necesita_persona=1 OR no_leidos>0").fetchone()["t"] or 0
        return {"conectado": conectado(), "demo": demo, "claude": bool(clave_claude()), "proveedor": provider,
                "pendientes": pend, "persona": pers, "ultimo": ult, "bot_activo": ajuste("bot_activo", "si") == "si",
                "aviso_texto": ajuste("aviso_texto", AVISO_DEFECTO)}

    # ---------- de qué cliente de Odoo es cada número ----------
    def identificar(wa_id):
        fn = getattr(app.state, "contacto_whatsapp", None)
        if not fn:
            return
        try:
            r = fn(wa_id)
        except Exception:
            return
        with lock, con() as c:
            c.execute("UPDATE contactos SET cliente=?, cliente_id=?, contacto_odoo=?, cliente_buscado=? WHERE wa_id=? AND COALESCE(cliente_manual,0)=0",
                      (r.get("cliente") or None, r.get("cliente_id"), r.get("contacto") or None, time.time(), wa_id))

    def identificar_pendientes(ids):
        for w in ids:
            identificar(w)

    @app.get("/api/wa/conversaciones")
    def wa_convs(request: Request, q: str = ""):
        current_user(request)
        with con() as c:
            falta = [r["wa_id"] for r in c.execute(
                "SELECT wa_id FROM contactos WHERE ultimo>0 AND COALESCE(cliente_manual,0)=0 AND COALESCE(cliente_buscado,0) < ? ORDER BY ultimo DESC LIMIT 40",
                (time.time() - 6 * 3600,)).fetchall()]
        if falta:
            threading.Thread(target=identificar_pendientes, args=(falta,), daemon=True).start()
        with con() as c:
            rows = c.execute("""SELECT ct.*, (SELECT texto FROM mensajes m WHERE m.wa_id=ct.wa_id ORDER BY ts DESC LIMIT 1) ultimo_texto
                                FROM contactos ct WHERE ct.ultimo>0 AND (?='' OR ct.wa_id LIKE ? OR ct.nombre LIKE ? OR ct.cliente LIKE ? OR ct.agenda LIKE ?)
                                ORDER BY ct.necesita_persona DESC, ct.ultimo DESC LIMIT 200""", (q, f"%{q}%", f"%{q}%", f"%{q}%", f"%{q}%")).fetchall()
        ahora = time.time()
        return [dict(r, humano=r["humano_hasta"] > ahora, ventana=ahora - r["ultimo_entrante"] < 24 * 3600) for r in rows]

    @app.get("/api/wa/conversaciones/{wa_id}")
    def wa_conv(wa_id: str, request: Request):
        current_user(request)
        with lock, con() as c:
            c.execute("UPDATE contactos SET no_leidos=0 WHERE wa_id=?", (wa_id,))
        with con() as c:
            ct = c.execute("SELECT * FROM contactos WHERE wa_id=?", (wa_id,)).fetchone()
            ms = c.execute("SELECT * FROM mensajes WHERE wa_id=? ORDER BY ts", (wa_id,)).fetchall()
        if not ct:
            raise HTTPException(404)
        ahora = time.time()
        ped = None
        fn = getattr(app.state, "correo_estado", None)
        if ct["pedido_mid"] and fn:
            try:
                ped = fn(ct["pedido_mid"])
            except Exception:
                ped = None
        return {"contacto": dict(ct, humano=ct["humano_hasta"] > ahora, ventana=ahora - ct["ultimo_entrante"] < 24 * 3600),
                "mensajes": [dict(m) for m in ms], "pedido_panel": ped}

    @app.post("/api/wa/conversaciones/{wa_id}/enviar")
    async def wa_enviar(wa_id: str, request: Request):
        u = current_user(request)
        body = await request.json()
        texto = (body.get("texto") or "").strip()
        if not texto:
            raise HTTPException(400, "Mensaje vacío")
        with con() as c:
            ct = c.execute("SELECT ultimo_entrante FROM contactos WHERE wa_id=?", (wa_id,)).fetchone()
        if conectado() and (not ct or time.time() - ct["ultimo_entrante"] > 24 * 3600):
            raise HTTPException(400, "Han pasado más de 24 h desde su último mensaje: WhatsApp solo deja escribirle con una plantilla aprobada.")
        enviar_texto(wa_id, texto, u)
        with lock, con() as c:
            c.execute("UPDATE contactos SET humano_hasta=?, necesita_persona=0 WHERE wa_id=?", (time.time() + PAUSA_HUMANO, wa_id))
        return {"ok": True}

    @app.post("/api/wa/conversaciones/{wa_id}/ajustes")
    async def wa_conv_ajustes(wa_id: str, request: Request):
        current_user(request)
        b = await request.json()
        with lock, con() as c:
            if "bot" in b:
                c.execute("UPDATE contactos SET bot=?, humano_hasta=0 WHERE wa_id=?", (1 if b["bot"] else 0, wa_id))
            if "optin" in b:
                c.execute("UPDATE contactos SET optin=? WHERE wa_id=?", (1 if b["optin"] else 0, wa_id))
            if "atendido" in b:
                c.execute("UPDATE contactos SET necesita_persona=0 WHERE wa_id=?", (wa_id,))
        return {"ok": True}

    @app.delete("/api/wa/conversaciones/{wa_id}")
    def wa_borrar_conv(wa_id: str, request: Request):
        """Quita del panel una conversación que no sirve (no toca el WhatsApp del móvil).
        Si ese número vuelve a escribir, aparece de nuevo."""
        current_user(request)
        with lock, con() as c:
            n = c.execute("DELETE FROM mensajes WHERE wa_id=?", (wa_id,)).rowcount
            c.execute("UPDATE contactos SET ultimo=0, no_leidos=0, necesita_persona=0, resumen=NULL WHERE wa_id=?", (wa_id,))
        return {"ok": True, "mensajes": n}

    @app.post("/api/wa/conversaciones/{wa_id}/cliente")
    async def wa_set_cliente(wa_id: str, request: Request):
        """{cliente_id, nombre, guardar}: asignar a mano el cliente; con guardar=true el móvil se apunta en Odoo
        (en la ficha si no tiene teléfono, o como contacto nuevo de esa empresa) para que la próxima vez salga solo."""
        current_user(request)
        b = await request.json()
        cid = int(b.get("cliente_id") or 0)
        if not cid:
            with lock, con() as c:
                c.execute("UPDATE contactos SET cliente=NULL, cliente_id=NULL, contacto_odoo=NULL, cliente_manual=0, cliente_buscado=0 WHERE wa_id=?", (wa_id,))
            return {"ok": True}
        tel = "+" + re.sub(r"\D", "", wa_id)
        nota = ""
        if b.get("guardar"):
            with con() as c:
                ct = c.execute("SELECT nombre FROM contactos WHERE wa_id=?", (wa_id,)).fetchone()
            p = odoo.search_read("res.partner", [("id", "=", cid)], ["phone", "company_id"], company_ids=[1, 2, 3, 4, 5])
            if p and not (p[0].get("phone") or "").strip():
                odoo.call("res.partner", "write", [1, 2, 3, 4, 5], ids=[cid], vals={"phone": tel})
                nota = "Móvil guardado en la ficha del cliente"
            else:
                nombre = (b.get("contacto") or (ct["nombre"] if ct else "") or "").strip() or f"WhatsApp {tel}"
                odoo.call("res.partner", "create", [1, 2, 3, 4, 5], vals_list=[{"parent_id": cid, "type": "contact", "name": nombre, "phone": tel}])
                nota = f"Creado el contacto «{nombre}» con este móvil en la ficha del cliente"
        with lock, con() as c:
            c.execute("UPDATE contactos SET cliente=?, cliente_id=?, contacto_odoo=NULL, cliente_manual=1, cliente_buscado=? WHERE wa_id=?",
                      ((b.get("nombre") or "")[:120], cid, time.time(), wa_id))
        return {"ok": True, "nota": nota}

    @app.post("/api/wa/conversaciones/{wa_id}/a_pedido")
    async def wa_a_pedido(wa_id: str, request: Request):
        """Lo que ha escrito el cliente (últimos 3 días) pasa a Correo como pedido para 'Preparar pedido'."""
        u = current_user(request)
        fn = getattr(app.state, "correo_desde_whatsapp", None)
        if not fn:
            raise HTTPException(400, "El módulo de Correo no está disponible")
        with con() as c:
            ct = c.execute("SELECT nombre FROM contactos WHERE wa_id=?", (wa_id,)).fetchone()
            ms = c.execute("SELECT dir, autor, texto, ts FROM mensajes WHERE wa_id=? AND ts>? ORDER BY ts", (wa_id, time.time() - 3 * 86400)).fetchall()
        if not ms:
            raise HTTPException(400, "No hay mensajes recientes en esta conversación")
        lineas = []
        for m in ms:
            if m["dir"] == "sys":
                continue
            quien = "CLIENTE" if m["dir"] == "in" else ("Bot" if m["autor"] == "bot" else "Nosotros")
            lineas.append(f"[{time.strftime('%d/%m %H:%M', time.localtime(m['ts']))}] {quien}: {m['texto'] or ''}")
        with con() as c:
            pc = c.execute("SELECT pedido_mid, pedido_ts FROM contactos WHERE wa_id=?", (wa_id,)).fetchone()
        previo = pc["pedido_mid"] if pc and pc["pedido_mid"] and time.time() - (pc["pedido_ts"] or 0) < 3 * 86400 else None
        r = fn(wa_id, ct["nombre"] if ct else "", "Conversación de WhatsApp (lo que pide el CLIENTE):\n\n" + "\n".join(lineas), u, mid=previo)
        with lock, con() as c:
            c.execute("UPDATE contactos SET pedido_mid=?, pedido_ts=? WHERE wa_id=?", (r["id"], time.time(), wa_id))
        return r

    @app.post("/api/wa/simular")
    async def wa_simular(request: Request):
        """Solo en demo o sin conexión: mete un mensaje como si lo enviara un cliente, para probar el bot."""
        solo_admin(request)
        if conectado():
            raise HTTPException(400, "Con WhatsApp conectado no se simula")
        b = await request.json()
        entrante(b.get("wa_id") or "34600000000", b.get("nombre") or "Cliente de prueba", b.get("texto") or "Hola", None, time.time())
        time.sleep(0.2)
        return {"ok": True}

    @app.get("/api/wa/ajustes")
    def wa_ajustes(request: Request):
        solo_admin(request)
        host = request.headers.get("x-forwarded-host") or request.url.netloc
        return {"bot_activo": ajuste("bot_activo", "si"), "bot_precios": ajuste("bot_precios", "no"),
                "bot_info": ajuste("bot_info", INFO_DEFECTO), "modelo": model,
                "webhook_ruta": f"/wa/webhook/{ajuste('webhook_secreto')}", "host": host,
                "llamadas_token": ajuste("llamadas_token"), "llamadas_auto": ajuste("llamadas_auto", "si"),
                "llamadas_plantilla": ajuste("llamadas_plantilla", "llamada_recibida"),
                "aviso_texto": ajuste("aviso_texto", AVISO_DEFECTO)}

    @app.put("/api/wa/ajustes")
    async def wa_ajustes_put(request: Request):
        solo_admin(request)
        b = await request.json()
        for k in ("bot_activo", "bot_precios", "bot_info", "llamadas_auto", "llamadas_plantilla", "aviso_texto"):
            if k in b:
                set_ajuste(k, str(b[k]))
        return {"ok": True}

    # ---------- avisos por Telegram (Juan y almacén) ----------
    tg_file = data_dir / "telegram_bot.txt"

    def tg_token():
        return leer_clave(tg_file, r"\d{6,}:[A-Za-z0-9_\-]{30,}")

    def tg_chats():
        try:
            return json.loads(ajuste("tg_chats", "[]")) or []
        except Exception:
            return []

    def tg_aviso(texto):
        """Manda el aviso a todos los chats elegidos (en segundo plano; si falla, no para nada)."""
        tok, chats = tg_token(), tg_chats()
        if not tok or not chats:
            return

        def run():
            for ch in chats:
                try:
                    http.post(f"https://api.telegram.org/bot{tok}/sendMessage", json={"chat_id": ch["id"], "text": texto[:3900], "disable_web_page_preview": True}, timeout=20)
                except Exception as e:
                    print("[telegram]", e, flush=True)
        threading.Thread(target=run, daemon=True).start()

    app.state.tg_aviso = tg_aviso

    def tg_enviar(chat_id, texto):
        """Aviso a un chat concreto de Telegram (tienda / almacén). Devuelve True si Telegram lo acepta."""
        tok = tg_token()
        if not tok or not chat_id:
            return False
        try:
            r = http.post(f"https://api.telegram.org/bot{tok}/sendMessage", json={"chat_id": chat_id, "text": texto[:3900], "disable_web_page_preview": True}, timeout=20)
            return bool(r.json().get("ok"))
        except Exception as e:
            print("[telegram]", e, flush=True)
            return False

    app.state.tg_enviar = tg_enviar

    def wa_aviso(tel, texto, plantilla=None):
        """Aviso interno por WhatsApp (tiendas / almacén). Si esa persona ha escrito al bot en las últimas 23 h va como texto;
        si no, WhatsApp obliga a usar una plantilla aprobada (ajuste «aviso_interno_plantilla», con una variable {{1}} = el texto).
        Devuelve True si se ha podido enviar. En segundo plano no: lo llama quien ya va en segundo plano."""
        d = re.sub(r"\D", "", tel or "")
        if len(d) == 9:
            d = "34" + d
        if len(d) < 11 or not conectado():
            return False
        try:
            with con() as c:
                r = c.execute("SELECT ultimo_entrante FROM contactos WHERE wa_id=?", (d,)).fetchone()
            reciente = bool(r and r[0] and time.time() - r[0] < 23 * 3600)
            if reciente:
                enviar_texto(d, texto[:3900], "panel")
                return True
            pl = plantilla or ajuste("aviso_interno_plantilla", "")
            if pl:
                enviar_plantilla(d, pl, "es", [re.sub(r"\s+", " ", texto)[:900]], None)
                return True
        except Exception as e:
            print("[wa aviso]", e, flush=True)
        return False

    app.state.wa_aviso = wa_aviso

    def wa_enviar(wa_id, texto, plantilla, variables, usuario):
        """Escribir a un cliente desde el número del panel: texto normal si nos ha escrito en las últimas 24 h; si no, la plantilla aprobada."""
        if not conectado():
            raise HTTPException(503, "El WhatsApp del panel no está conectado")
        with con() as c:
            r = c.execute("SELECT ultimo_entrante FROM contactos WHERE wa_id=?", (wa_id,)).fetchone()
        if r and r["ultimo_entrante"] and time.time() - r["ultimo_entrante"] < 23.5 * 3600:
            enviar_texto(wa_id, texto, usuario)
            return {"como": "texto"}
        try:
            enviar_plantilla(wa_id, plantilla, "es", variables, None)
        except Exception as e:
            raise HTTPException(400, f"WhatsApp no ha dejado enviar la plantilla «{plantilla}» (¿está creada y aprobada en Meta?): {str(e)[:300]}")
        return {"como": "plantilla"}
    app.state.wa_enviar = wa_enviar

    @app.get("/api/wa/telegram")
    def wa_tg(request: Request):
        solo_admin(request)
        bot = None
        if tg_token():
            try:
                r = http.get(f"https://api.telegram.org/bot{tg_token()}/getMe", timeout=10)
                bot = r.json().get("result", {}).get("username")
            except Exception:
                pass
        return {"token": bool(tg_token()), "chats": tg_chats(), "bot": bot}

    @app.post("/api/wa/telegram/token")
    async def wa_tg_token(request: Request):
        """Juan pega el token del bot de Telegram (el mismo que usa n8n). Se guarda en el NAS y no se devuelve nunca."""
        solo_admin(request)
        t = ((await request.json()).get("token") or "").strip()
        if not re.fullmatch(r"\d{6,}:[A-Za-z0-9_\-]{30,}", t):
            raise HTTPException(400, "Eso no parece un token de bot de Telegram (número:letras)")
        r = http.get(f"https://api.telegram.org/bot{t}/getMe", timeout=20)
        if r.status_code != 200 or not r.json().get("ok"):
            raise HTTPException(400, "Telegram no acepta ese token")
        tg_file.write_text(t)
        return {"ok": True, "bot": r.json()["result"].get("username")}

    @app.get("/api/wa/telegram/buscar")
    def wa_tg_buscar(request: Request):
        """Chats que han escrito al bot (hay que mandarle cualquier mensaje antes) para elegir a quién avisar."""
        solo_admin(request)
        tok = tg_token()
        if not tok:
            raise HTTPException(400, "Falta el token del bot")
        r = http.get(f"https://api.telegram.org/bot{tok}/getUpdates", params={"limit": 100}, timeout=20).json()
        if not r.get("ok"):
            raise HTTPException(400, "Telegram: " + str(r.get("description") or "error") + ("  (si n8n usa este bot con un webhook, usa el botón con el id a mano)" if "webhook" in str(r.get("description") or "") else ""))
        out, vistos = [], set()
        for u in r.get("result", []):
            ch = (u.get("message") or u.get("my_chat_member") or u.get("channel_post") or {}).get("chat") or {}
            if ch.get("id") and ch["id"] not in vistos:
                vistos.add(ch["id"])
                out.append({"id": ch["id"], "nombre": " ".join(x for x in (ch.get("first_name"), ch.get("last_name"), ch.get("title")) if x) or str(ch["id"])})
        return out

    @app.put("/api/wa/telegram/chats")
    async def wa_tg_chats(request: Request):
        solo_admin(request)
        chats = [{"id": int(c["id"]), "nombre": str(c.get("nombre") or "")[:60]} for c in ((await request.json()).get("chats") or []) if str(c.get("id", "")).lstrip("-").isdigit()]
        set_ajuste("tg_chats", json.dumps(chats, ensure_ascii=False))
        return {"ok": True, "chats": chats}

    @app.post("/api/wa/telegram/prueba")
    def wa_tg_prueba(request: Request):
        solo_admin(request)
        if not tg_token() or not tg_chats():
            raise HTTPException(400, "Falta el token o elegir a quién avisar")
        tg_aviso("✅ Prueba del Panel Folder: así llegarán los avisos de WhatsApp.")
        return {"ok": True}

    @app.post("/api/wa/clave")
    async def wa_clave(request: Request):
        """Juan pega la API key de 360dialog desde Ajustes del bot; se guarda en el fichero de datos (no se devuelve nunca)."""
        solo_admin(request)
        b = await request.json()
        k = (b.get("clave") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_\-]{20,}", k):
            raise HTTPException(400, "Esa clave no tiene buena pinta: copia la API key entera, sin espacios")
        clave_wa_f.write_text(k + "\n")
        try:
            os.chmod(clave_wa_f, 0o600)
        except Exception:
            pass
        ok = True
        try:
            api_wa("GET", "/v1/configs/webhook")
        except Exception:
            ok = False
        return {"ok": True, "ok_api": ok}

    @app.post("/api/wa/registrar-webhook")
    async def wa_registrar(request: Request):
        """Con 360dialog: le dice a WhatsApp a qué dirección pública tiene que mandar los mensajes."""
        solo_admin(request)
        b = await request.json()
        base = (b.get("url_publica") or "").rstrip("/")
        if not base.startswith("https://"):
            raise HTTPException(400, "La dirección pública tiene que empezar por https://")
        if provider != "360dialog":
            raise HTTPException(400, "Con Meta directo el webhook se pone en el panel de Meta")
        url = f"{base}/wa/webhook/{ajuste('webhook_secreto')}"
        api_wa("POST", "/v1/configs/webhook", json={"url": url})
        set_ajuste("webhook_url", url)
        return {"ok": True}

    # ---------- llamadas de la secretaria IA (las manda n8n) ----------
    def parse_llamada(texto):
        tel = re.search(r"Tel[eé]fono[^:+\d]*:?\s*(\+?[\d\s]{9,16})", texto or "")
        res = re.search(r"Resumen:\s*(.+?)(?:\n\s*\n|Tel[eé]fono de origen|$)", texto or "", re.S)
        return (tel.group(1) if tel else ""), (res.group(1).strip() if res else (texto or "").strip()[:1000])

    @app.post("/api/wa/llamada")
    async def wa_llamada(request: Request):
        if request.headers.get("x-panel-token") != ajuste("llamadas_token"):
            raise HTTPException(403, "Token incorrecto")
        b = await request.json()
        tel, resumen = parse_llamada(b.get("texto") or "")
        tel = re.sub(r"\D", "", b.get("telefono") or tel)
        resumen = b.get("resumen") or resumen
        if len(tel) == 9:
            tel = "34" + tel
        if len(tel) < 11:
            return {"ok": False, "motivo": "Sin teléfono (número oculto)"}
        # si llama un fijo, el WhatsApp va al móvil del cliente que haya en Odoo (si lo hay); si no, no se puede escribir por WhatsApp
        info = {}
        try:
            info = app.state.contacto_whatsapp(tel)
        except Exception as e:
            print("[whatsapp] contacto de la llamada:", e, flush=True)
        wa = info.get("whatsapp") or (tel if re.fullmatch(r"34[67]\d{8}", tel) else "")
        if not wa:
            return {"ok": True, "telefono": tel, "whatsapp_enviado": False, "es_fijo": True, **info,
                    "motivo": "Es un fijo y el cliente no tiene móvil en Odoo: hay que llamarle o escribirle un email"}
        tel = wa
        guardar(tel, "sys", "llamada", resumen)
        with lock, con() as c:
            c.execute("UPDATE contactos SET necesita_persona=1, resumen=? WHERE wa_id=?", ("📞 Ha llamado: " + resumen[:250], tel))
            reciente = c.execute("SELECT 1 FROM mensajes WHERE wa_id=? AND dir='out' AND ts>?", (tel, time.time() - 12 * 3600)).fetchone()
        enviado = False
        if conectado() and ajuste("llamadas_auto", "si") == "si" and not reciente:
            try:
                enviar_plantilla(tel, ajuste("llamadas_plantilla", "llamada_recibida"), "es", [], None)
                enviado = True
            except Exception as e:
                print("[whatsapp] aviso de llamada:", e, flush=True)
        return {"ok": True, "telefono": tel, "whatsapp_enviado": enviado, **{k: v for k, v in info.items() if k != "telefono"}}

    # ---------- campañas ----------
    @app.get("/api/wa/plantillas")
    def wa_plantillas(request: Request):
        solo_admin(request)
        if not conectado():
            return [{"name": "oferta_navidad", "language": "es", "status": "APPROVED", "category": "MARKETING",
                     "texto": "Hola {{1}}, esta Navidad tenemos {{2}}. ¿Te preparamos presupuesto? Responde BAJA para no recibir más."}]
        path = "/v1/configs/templates" if provider == "360dialog" else "/message_templates"
        d = api_wa("GET", path)
        out = []
        for t in d.get("waba_templates") or d.get("data") or []:
            body = next((c.get("text") for c in t.get("components", []) if c.get("type") == "BODY"), "")
            out.append({"name": t["name"], "language": t.get("language"), "status": t.get("status"),
                        "category": t.get("category"), "texto": body})
        return out

    PLANTILLAS_PANEL = [
        {"name": "llamada_recibida", "category": "UTILITY", "language": "es",
         "texto": "Hemos recibido una llamada al teléfono de Folder. Para darle mejor atención le podemos atender a través de este WhatsApp "
                  "o, si lo prefiere, por correo electrónico en pedidos@foldercastellon.es", "ejemplo": []},
        {"name": "llamada_acuse", "category": "UTILITY", "language": "es",
         "texto": "Hola, somos Folder Castellón. Hemos recibido correctamente su {{1}} por teléfono. {{2}} "
                  "Si necesita algo más, puede escribirnos por aquí o a pedidos@foldercastellon.es",
         "ejemplo": ["pedido", "Lo estamos preparando y le avisaremos cuando esté listo."]},
    ]

    @app.post("/api/wa/plantillas/alta")
    def wa_plantillas_alta(request: Request):
        """Manda a Meta para aprobación las plantillas que usa el panel (las que aún no existan)."""
        solo_admin(request)
        if not conectado():
            raise HTTPException(503, "El WhatsApp del panel no está conectado")
        ya = {t["name"] for t in wa_plantillas(request)}
        out = []
        for t in PLANTILLAS_PANEL:
            if t["name"] in ya:
                out.append({"name": t["name"], "resultado": "ya existía"})
                continue
            body = {"type": "BODY", "text": t["texto"]}
            if t["ejemplo"]:
                body["example"] = {"body_text": [t["ejemplo"]]}
            datos = {"name": t["name"], "category": t["category"], "language": t["language"], "components": [body]}
            try:
                if provider == "meta":
                    waba = os.environ.get("WA_WABA_ID", "")
                    if not waba:
                        raise HTTPException(400, "Falta WA_WABA_ID para dar de alta plantillas")
                    r = http.post(f"https://graph.facebook.com/v23.0/{waba}/message_templates", headers={"Authorization": f"Bearer {clave_wa()}"}, json=datos)
                    if r.status_code >= 300:
                        raise HTTPException(502, r.text[:300])
                    r = r.json()
                else:
                    r = api_wa("POST", "/v1/configs/templates", json=datos)
                out.append({"name": t["name"], "resultado": r.get("status") or "enviada", "id": r.get("id")})
            except HTTPException as e:
                out.append({"name": t["name"], "error": e.detail})
        return out

    @app.get("/api/wa/destinatarios")
    def wa_destinatarios(request: Request):
        solo_admin(request)
        with con() as c:
            rows = c.execute("SELECT wa_id, nombre FROM contactos WHERE optin=1 ORDER BY nombre").fetchall()
        return [dict(r) for r in rows]

    @app.post("/api/wa/contactos/importar")
    async def wa_importar(request: Request):
        """Alta de contactos que han dado su permiso (pega una lista: teléfono;nombre por línea)."""
        solo_admin(request)
        b = await request.json()
        if not b.get("consentimiento"):
            raise HTTPException(400, "Hay que confirmar que estos contactos han aceptado recibir ofertas por WhatsApp")
        n = 0
        with lock, con() as c:
            for linea in (b.get("lista") or "").splitlines():
                partes = re.split(r"[;,\t]", linea, maxsplit=1)
                tel = re.sub(r"\D", "", partes[0])
                if len(tel) == 9:
                    tel = "34" + tel
                if len(tel) < 11:
                    continue
                nombre = partes[1].strip() if len(partes) > 1 else None
                c.execute("INSERT OR IGNORE INTO contactos (wa_id, nombre) VALUES (?,?)", (tel, nombre))
                c.execute("UPDATE contactos SET optin=1, nombre=COALESCE(nombre, ?) WHERE wa_id=?", (nombre, tel))
                n += 1
        return {"ok": True, "importados": n}

    @app.get("/api/wa/campanas")
    def wa_campanas(request: Request):
        solo_admin(request)
        with con() as c:
            rows = c.execute("SELECT * FROM campanas ORDER BY creada DESC LIMIT 50").fetchall()
        return [dict(r) for r in rows]

    def lanzar(cid, plantilla, idioma, variables, destinos):
        enviados = fallidos = 0
        for d in destinos:
            vs = [v.replace("{nombre}", (d["nombre"] or "").split(" ")[0] or "") for v in variables]
            try:
                if conectado():
                    enviar_plantilla(d["wa_id"], plantilla, idioma, vs, cid)
                else:
                    guardar(d["wa_id"], "out", "campaña", f"[Plantilla {plantilla}] " + " · ".join(vs), None, "demo", cid)
                enviados += 1
            except Exception as e:
                print("[whatsapp] campaña:", e, flush=True)
                fallidos += 1
            with lock, con() as c:
                c.execute("UPDATE campanas SET enviados=?, fallidos=? WHERE id=?", (enviados, fallidos, cid))
            time.sleep(1.2)  # sin prisas: WhatsApp penaliza los envíos en ráfaga
        with lock, con() as c:
            c.execute("UPDATE campanas SET estado='terminada' WHERE id=?", (cid,))

    @app.post("/api/wa/campanas")
    async def wa_campana_nueva(request: Request):
        solo_admin(request)
        b = await request.json()
        plantilla, idioma = b.get("plantilla"), b.get("idioma") or "es"
        variables = b.get("variables") or []
        sel = set(b.get("destinatarios") or [])
        with con() as c:
            destinos = [dict(r) for r in c.execute("SELECT wa_id, nombre FROM contactos WHERE optin=1").fetchall()
                        if not sel or r["wa_id"] in sel]
        if not plantilla or not destinos:
            raise HTTPException(400, "Falta plantilla o no hay destinatarios con permiso")
        with lock, con() as c:
            cid = c.execute("INSERT INTO campanas (nombre, plantilla, idioma, variables, creada, estado, total) VALUES (?,?,?,?,?,?,?)",
                            (b.get("nombre") or plantilla, plantilla, idioma, json.dumps(variables), time.time(), "enviando", len(destinos))).lastrowid
        threading.Thread(target=lanzar, args=(cid, plantilla, idioma, variables, destinos), daemon=True).start()
        return {"ok": True, "id": cid, "total": len(destinos)}
