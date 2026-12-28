"""
Integración con Oferta Radar (tu página) -- salida ADICIONAL después de que
una oferta se aprueba (o se publica automática por venir completa).

No reemplaza ni modifica Telegram ni Facebook: se llama DESPUÉS de esos dos,
y si falla, no los afecta -- solo se registra el error en el log.

Requiere en GitHub Secrets:
  OFERTA_RADAR_API_KEY
  OFERTA_RADAR_URL   (URL base de tu página, ej. https://ofertaradar.com)

Si cualquiera de las dos falta, este módulo simplemente no envía nada
(no rompe el resto del flujo).
"""

import re
import json
import html
import time
import requests
from pathlib import Path
from urllib.parse import urlsplit

from config import OFERTA_RADAR_API_KEY, OFERTA_RADAR_URL
from badges import detectar_envio

TIMEOUT_SEGUNDOS = 20
COLA_FILE = Path(__file__).parent / "data" / "oferta_radar_pendientes.json"
MAX_INTENTOS = 5  # después de esto, se deja de reintentar (probablemente el dato está mal, no es un problema pasajero)
COLA_MAX_ITEMS = 50  # tope de la cola de reintentos: si Oferta Radar cae varios días, no crece sin límite
COLA_MAX_DIAS = 7  # a los N días una oferta ya no vale la pena reintentar

# Mismo formato que arma reescribir_texto() en revisar_canales.py -- si ese
# formato cambia algún día, estos patrones hay que actualizarlos junto con él.
# Acepta el formato nuevo ("📦 <b>Título</b>" / "⭐️ 4.6 (191)") y el viejo
# ("📦 <b>Producto:</b> Título" / "⭐️ Calificación: 4.6 (191)") para los
# mensajes que ya estaban guardados en pendientes.
_RE_PRODUCTO = re.compile(r"📦\s*<b>(?:Producto:</b>\s*)?(.+?)(?:</b>)?\s*$", re.MULTILINE)
_RE_CALIFICACION = re.compile(r"⭐️?\s*(?:Calificación:\s*)?([\d.,]+)\s*\(([\d.,]+)\)")
_RE_PRECIO = re.compile(r"💸\s*Precio:\s*([^\n🔻(]+)")
_RE_CUPON_LINEA = re.compile(
    r"^(?:🏷️?\s*(?:Cupón|Código de cupón):|🎟️?\s*En la página:)[^\n]*",
    re.MULTILINE | re.IGNORECASE,
)
_RE_CODIGOS_EN_LINEA = re.compile(r"<code>(.+?)</code>")
_RE_LINK = re.compile(r"⚡\s*Ver oferta:\s*(\S+)")
_RE_HASHTAGS = re.compile(r"#ad\s+(.+)")
_RE_ASIN_EN_LINK = re.compile(r"/dp/([A-Za-z0-9]{10})", re.IGNORECASE)
_RE_MCO_CATALOGO = re.compile(r"/p/(MCO\d{6,})", re.IGNORECASE)
_RE_MCO_ITEM = re.compile(r"/(MCO-?\d{6,})(?:[/?#-]|$)", re.IGNORECASE)
_RE_MCO_QUERY = re.compile(
    r"(?:[?&](?:item_id|itemId)=|pdp_filters=item_id(?:%3A|:))(MCO-?\d{6,})",
    re.IGNORECASE,
)
# Id de producto de Éxito: va al final del slug (/agil-max-hyundai-3242622/p)
# o como /p/3242622. Solo el path: el query es de campaña.
_RE_EXITO_ID = re.compile(r"(?:-|/p/)(\d{4,})/p?/?$", re.IGNORECASE)


def _detectar_tienda(link):
    """Devuelve 'amazon', 'mercadolibre' o 'exito' según el host del enlace."""
    if not link:
        return "amazon"
    try:
        host = urlsplit(link).netloc.lower()
    except Exception:
        return "amazon"
    if (
        host == "mercadolibre.com.co"
        or host.endswith(".mercadolibre.com.co")
        or host in {"meli.la", "mercadol.ink"}
    ):
        return "mercadolibre"
    if host == "exito.com" or host.endswith(".exito.com"):
        return "exito"
    return "amazon"


def _extraer_mco(link):
    """MCO… de catálogo (/p/MCO…), publicación (/MCO-…) o query item_id."""
    if not link:
        return None
    for patron in (_RE_MCO_CATALOGO, _RE_MCO_ITEM, _RE_MCO_QUERY):
        m = patron.search(link)
        if m:
            return m.group(1).replace("-", "").upper()
    return None


def _parsear_precio(precio_texto):
    """
    Convierte '$159.895 COP' o '$45.99 USD' (el formato que arma
    extraer_precio) a (numero, moneda). Si no se detecta moneda explícita
    en el texto, se asume COP (mercado principal de este proyecto) -- se
    documenta la asunción en vez de dejarlo en blanco, ya que la API
    necesita un valor numérico de todas formas.
    """
    if not precio_texto:
        return None, None

    texto = precio_texto.strip()
    match_moneda = re.search(r"\b(COP|USD|MXN|JPY|PEN|ARS|CLP)\b", texto)
    moneda = match_moneda.group(1) if match_moneda else "COP"

    solo_numero = re.sub(r"[^\d.,]", "", texto)
    if not solo_numero:
        return None, moneda

    # ¿El último grupo tras un separador tiene 1-2 dígitos? -> es decimal
    # (centavos), no separador de miles (ej. "45.99" USD).
    partes = re.split(r"[.,]", solo_numero)
    if len(partes) > 1 and len(partes[-1]) in (1, 2):
        entero = "".join(partes[:-1])
        numero = float(f"{entero}.{partes[-1]}")
    else:
        numero = int("".join(partes))

    return numero, moneda


def _truncar_titulo(titulo, limite=160):
    """Corta en el límite de la API sin dejar palabras a medias (antes
    era un [:limite-3] que podía cortar en medio de una palabra)."""
    if len(titulo) <= limite:
        return titulo
    corte = titulo[:limite - 3].rstrip()
    con_espacio = corte.rsplit(" ", 1)[0].rstrip()
    # si el título es una sola palabra enorme, no hay espacio donde cortar
    return (con_espacio or corte) + "..."


def _extraer_datos_de_texto(texto_nuevo):
    """Lee de vuelta los campos estructurados del mensaje final ya
    aprobado (el mismo que se publicó en Telegram/Facebook) -- así se
    respeta cualquier corrección manual que se le haya hecho antes de
    aprobar, sin tener que rehacer la extracción por separado."""
    datos = {
        "product": None, "rating": None, "reviews": None,
        "price": None, "currency": None, "coupon": None,
        "affiliateUrl": None, "amazonUrl": None, "externalId": None,
        "category": None, "shipping": None, "isPrime": False,
        "tienda": "amazon", "marketplaceId": None,
    }

    m = _RE_PRODUCTO.search(texto_nuevo)
    if m:
        titulo_completo = html.unescape(m.group(1)).strip()
        # Oferta Radar tiene un límite de 160 caracteres para el título --
        # si se pasa, la API respondía con error 500 y la oferta se perdía.
        datos["product"] = _truncar_titulo(titulo_completo)

    m = _RE_CALIFICACION.search(texto_nuevo)
    if m:
        try:
            datos["rating"] = float(m.group(1).replace(",", "."))
            datos["reviews"] = int(re.sub(r"[.,]", "", m.group(2)))
        except ValueError:
            pass  # no se pudo interpretar -- se deja en None, no se inventa

    m = _RE_PRECIO.search(texto_nuevo)
    if m:
        datos["price"], datos["currency"] = _parsear_precio(html.unescape(m.group(1)))

    # Cupones: acepta el formato viejo ("🏷️ Cupón: ...") y el nuevo con dos
    # líneas ("🏷️ Código de cupón: ..." + "🎟️ En la página: ..."). En el JSON
    # de Oferta Radar sigue llegando el texto completo, sin etiquetas <code>.
    cupon_partes, cupon_pagina = [], []
    for m_cupon in _RE_CUPON_LINEA.finditer(texto_nuevo):
        linea_cupon = m_cupon.group(0)
        if re.match(r"^🎟️?\s*En la página:", linea_cupon, re.IGNORECASE):
            limpia = html.unescape(re.sub(r"<[^>]+>", "", linea_cupon))
            m_pct = re.search(r"(\d{1,2})\s*%", limpia)
            if m_pct:
                cupon_pagina.append(f"Seleccionable {m_pct.group(1)}%")
            continue
        resto = re.sub(
            r"^🏷️?\s*(?:Cupón|Código de cupón):\s*",
            "",
            linea_cupon,
            flags=re.IGNORECASE,
        )
        resto = html.unescape(re.sub(r"</?code>", "", resto)).strip()
        if resto and "no necesita" not in resto.lower():
            cupon_partes.append(resto)
    if cupon_pagina or cupon_partes:
        datos["coupon"] = " + ".join(cupon_pagina + cupon_partes)[:80]
    # si no hay cupón, coupon se queda en None (-> null en el JSON)

    m = _RE_LINK.search(texto_nuevo)
    if m:
        link = html.unescape(m.group(1)).strip()
        datos["affiliateUrl"] = link
        datos["tienda"] = _detectar_tienda(link)
        if datos["tienda"] == "mercadolibre":
            mco = _extraer_mco(link)
            if mco:
                datos["externalId"] = mco
                datos["marketplaceId"] = mco
            # MercadoLibre no tiene ASIN ni URL de Amazon.
            datos["amazonUrl"] = None
        elif datos["tienda"] == "exito":
            # Éxito tampoco usa ASIN: la deduplicación la hace el sitio con
            # el id del producto que va al final del slug (/...-3242622/p).
            datos["amazonUrl"] = None
            m_exito = _RE_EXITO_ID.search(urlsplit(link).path)
            if m_exito:
                datos["externalId"] = f"EXITO:{m_exito.group(1)}"
        else:
            m_asin = _RE_ASIN_EN_LINK.search(link)
            if m_asin:
                asin = m_asin.group(1).upper()
                datos["externalId"] = asin
                netloc = re.match(r"https?://([^/]+)", link)
                if netloc:
                    datos["amazonUrl"] = f"https://{netloc.group(1)}/dp/{asin}"

    m = _RE_HASHTAGS.search(texto_nuevo)
    if m:
        primer_tag = m.group(1).strip().split()[0]
        datos["category"] = primer_tag.lstrip("#")[:50]

    # Insignia de envío: detectar_envio() viene de badges.py, la misma
    # fuente que escribe la insignia en el mensaje -- si no hay ninguna,
    # queda en None (no se inventa envío).
    datos["shipping"] = detectar_envio(texto_nuevo)
    if datos["tienda"] in ("mercadolibre", "exito"):
        # Ni MercadoLibre ni Éxito tienen Prime: se descarta en vez de
        # etiquetarlo como si fuera Amazon.
        if datos["shipping"] == "prime":
            datos["shipping"] = None
        datos["isPrime"] = False
    else:
        datos["isPrime"] = datos["shipping"] == "prime"

    return datos


def _cargar_cola():
    if COLA_FILE.exists():
        try:
            return json.loads(COLA_FILE.read_text())
        except Exception:
            return []
    return []


def _recortar_cola(cola):
    """Descarta lo que ya no conviene reintentar: lo que pasó de
    COLA_MAX_DIAS y, si aún queda demasiado, lo más viejo -- así una
    caída larga de Oferta Radar no hace crecer la cola sin límite
    (cada corrida reintentaría todas, una por una)."""
    ahora = time.time()
    vigentes = []
    descartadas = 0
    for item in cola:
        if ahora - item.get("guardado", ahora) > COLA_MAX_DIAS * 86400:
            descartadas += 1
        else:
            vigentes.append(item)
    if len(vigentes) > COLA_MAX_ITEMS:
        vigentes.sort(key=lambda i: i.get("guardado", 0), reverse=True)  # más nuevas primero
        descartadas += len(vigentes) - COLA_MAX_ITEMS
        vigentes = vigentes[:COLA_MAX_ITEMS]
    if descartadas:
        print(f"[Oferta Radar] Cola recortada: {descartadas} oferta(s) descartadas (viejas o cola llena)")
    return vigentes


def _guardar_cola(cola):
    COLA_FILE.parent.mkdir(parents=True, exist_ok=True)
    COLA_FILE.write_text(json.dumps(_recortar_cola(cola), indent=2, ensure_ascii=False))


def _enviar_payload(payload):
    """Hace el POST real y decide qué significa la respuesta. Devuelve
    la URL de la oferta si se creó con éxito, True si ya quedó resuelto
    de otra forma (duplicado, o éxito sin URL en la respuesta), o False
    si hay que reintentar más adelante."""
    try:
        resp = requests.post(
            f"{OFERTA_RADAR_URL.rstrip('/')}/api/offers/import",
            headers={
                "Authorization": f"Bearer {OFERTA_RADAR_API_KEY}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=TIMEOUT_SEGUNDOS,
        )
    except Exception as e:
        # Nunca se imprime la API key -- solo el tipo de problema de red.
        print(f"Oferta Radar: error al importar (sin conexión/timeout, se reintentará: {e})")
        return False

    if resp.status_code == 409:
        print("Oferta Radar: DUPLICATE")
        return True

    if not resp.ok:
        # Se registra el código y la respuesta, pero la API key nunca viaja
        # en la respuesta del servidor, así que no hay riesgo de imprimirla.
        print(f"Oferta Radar: error al importar (HTTP {resp.status_code}, se reintentará): {resp.text[:300]}")
        return False

    try:
        cuerpo = resp.json()
    except ValueError:
        cuerpo = {}

    if cuerpo.get("duplicate"):
        print("Oferta Radar: DUPLICATE")
        return True

    print("Oferta Radar: OK")
    if cuerpo.get("id"):
        print(f"Oferta Radar ID: {cuerpo['id']}")
    if cuerpo.get("url"):
        print(f"Oferta Radar URL: {cuerpo['url']}")
        return cuerpo["url"]
    return True


def reintentar_pendientes():
    """Reintenta las ofertas que fallaron al importar en corridas
    anteriores (ej. el error 500 por título muy largo, o Oferta Radar
    caído un rato) -- se llama UNA vez al principio de cada corrida,
    antes de procesar ofertas nuevas."""
    if not OFERTA_RADAR_API_KEY or not OFERTA_RADAR_URL:
        return
    cola = _cargar_cola()
    if not cola:
        return
    recortada = _recortar_cola(cola)
    if len(recortada) != len(cola):
        _guardar_cola(recortada)  # limpia el archivo aunque hoy no se reintente nada
    cola = recortada
    if not cola:
        return

    print(f"[Oferta Radar] Reintentando {len(cola)} oferta(s) pendiente(s) de corridas anteriores...")
    quedan = []
    for item in cola:
        if _enviar_payload(item["payload"]):
            continue  # resuelto (OK o duplicado) -- se saca de la cola
        item["intentos"] = item.get("intentos", 1) + 1
        if item["intentos"] < MAX_INTENTOS:
            quedan.append(item)
        else:
            print(f"[Oferta Radar] Se descarta tras {MAX_INTENTOS} intentos fallidos: {item['payload'].get('product')}")
    _guardar_cola(quedan)


def enviar_a_oferta_radar(texto_nuevo, url_imagen, precio_original=None):
    """
    Envía la oferta a Oferta Radar. Devuelve la URL de la oferta creada
    (ej. "https://oferta-radar.com/oferta/xxx") si se pudo crear, o None
    si falló o no está configurado -- quien llama decide el plan B.

    precio_original (opcional): precio de lista ("tachado") ya convertido a
    COP. Solo se manda si es MAYOR que el precio actual -- si el canal no lo
    traía, se omite el campo en vez de inventarlo.
    """
    if not OFERTA_RADAR_API_KEY or not OFERTA_RADAR_URL:
        return None  # integración no configurada todavía -- no hace nada

    if not url_imagen:
        # No se descarga ni se genera otra imagen -- si la oferta se
        # aprobó con una foto subida a mano (sin URL pública), simplemente
        # no se manda a Oferta Radar esta vez.
        print("[Oferta Radar] SKIP: la oferta no tiene una URL de imagen pública")
        return None

    datos = _extraer_datos_de_texto(texto_nuevo)
    if not datos["product"] or not datos["price"]:
        print("[Oferta Radar] SKIP: no se pudieron leer los datos mínimos del mensaje aprobado")
        return None

    # MercadoLibre Colombia publica en COP. Si el mensaje trae otra moneda,
    # es de otro mercado y el sitio lo rechazaría: mejor no encolarlo.
    if datos["tienda"] == "mercadolibre" and datos["currency"] != "COP":
        print("[Oferta Radar] SKIP: MercadoLibre solo se publica en COP")
        return None

    payload = {
        "externalId": datos["externalId"],
        "product": datos["product"],
        "rating": datos["rating"],
        "reviews": datos["reviews"],
        "price": datos["price"],
        "currency": datos["currency"] or "COP",
        "affiliateUrl": datos["affiliateUrl"],
        "amazonUrl": datos["amazonUrl"],
        "imageUrl": url_imagen,
        "category": datos["category"] or "Ofertas",
        "coupon": datos["coupon"],
        "shipping": datos["shipping"],
        "isPrime": datos["isPrime"],
        "tienda": datos["tienda"],
        "source": "github",
        "approved": True,
    }
    if datos["marketplaceId"]:
        payload["marketplaceId"] = datos["marketplaceId"]
    # Precio de referencia tachado: solo si el canal lo trajo y es mayor que
    # el precio de hoy. Si no, el campo se omite (no se manda null) para no
    # ensuciar el payload con un dato que no existe.
    if precio_original and datos["price"] and precio_original > datos["price"]:
        payload["priceOriginal"] = int(precio_original)

    resultado = _enviar_payload(payload)
    if not resultado:
        cola = _cargar_cola()
        cola.append({"payload": payload, "intentos": 1, "guardado": time.time()})
        _guardar_cola(cola)
        print("[Oferta Radar] Se guardó para reintentar en la próxima corrida")
        return None

    return resultado if isinstance(resultado, str) else None
