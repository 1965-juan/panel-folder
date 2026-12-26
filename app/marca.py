"""Marca de los correos a clientes: los de INGRAF (imprenta) salen con el logo de Factoría Creativa y los datos de INGRAF,
para que el cliente sepa a quién hacer la ORD. El contacto (info@, teléfonos, web) y los colores son los de siempre.
Los albaranes impresos no cambian."""

INGRAF = 5
INGRAF_LOGO = "https://nextdoo-sh-foldercastellon.odoo.com/logo.png?company=5"
INGRAF_NOMBRE = "INGRAF Castellón · Factoría Creativa"
INGRAF_DATOS = "INGRAF CASTELLON S.L.U · CIF B24986556 · C/ Travesera Almasora, 1B · 12005 Castellón"
FOLDER_LOGO = "https://www.foldercastellon.com/web/image/website/1/logo"
BUZON = "info@" + "foldercastellon.es"


def remitente(c):
    return ("INGRAF Castellón" if c == INGRAF else "Folder Castellón") + f" <{BUZON}>"


def asunto(texto, c):
    return texto.replace("Folder Castellón", "INGRAF Castellón") if c == INGRAF and texto else texto


def marca_ingraf(html, c):
    """Si el documento es de INGRAF, cambia el logo y el nombre de Folder por los de INGRAF y añade sus datos fiscales."""
    if c != INGRAF or not html:
        return html
    h = html.replace(FOLDER_LOGO, INGRAF_LOGO).replace('alt="Folder Castellón"', 'alt="Factoría Creativa · INGRAF"')
    h = h.replace('<b style="font-size:19px">Folder Castellón</b>',
                  f'<img src="{INGRAF_LOGO}" alt="Factoría Creativa" style="height:38px;background:#fff;border-radius:6px;padding:3px;vertical-align:middle;margin-right:8px">'
                  f'<b style="font-size:17px;vertical-align:middle">{INGRAF_NOMBRE}</b>')
    h = h.replace("Folder Castellón", INGRAF_NOMBRE)
    pie = (f'<div style="font-family:Arial,Helvetica,sans-serif;max-width:600px;margin:8px auto 0;font-size:12px;color:#6b6778;text-align:center">'
           f'{INGRAF_DATOS}</div>')
    return h + pie
