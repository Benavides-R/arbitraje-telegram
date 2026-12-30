"""
Revisa los canales de ofertas configurados (mensajes nuevos desde la última
ejecución). Por cada oferta detectada:
  1. Resuelve el link final (directo o en cascada)
  2. Genera el link con tu afiliado (si tienes uno activo en esa tienda)
  3. Reescribe el texto con IA (Groq gratis, o Anthropic si prefieres)
  4. Si MODO_REVISION está activo: te la manda a aprobar antes de publicar
     Si no: publica directo en tu canal (VIP primero, gratis con retraso) y Facebook

También revisa, al inicio de cada ejecución, si aprobaste o descartaste
ofertas pendientes de revisiones anteriores.

Pensado para correr por CRON cada 15-20 min (GitHub Actions, gratis).

Variables de entorno necesarias:
- TELEGRAM_API_ID, TELEGRAM_API_HASH   (de my.telegram.org)
- TELEGRAM_SESSION                     (generado con generar_sesion.py)
- TELEGRAM_BOT_TOKEN                   (el mismo bot de BotFather)
- GROQ_API_KEY  (o ANTHROPIC_API_KEY como alternativa)
"""

import os
import re
import json
import time
import math
import html
import unicodedata
from datetime import datetime, timezone, timedelta
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
import requests
from pathlib import Path
from telethon.sync import TelegramClient
from telethon.sessions import StringSession

from config import (
    CANALES_ORIGEN, CANAL_DESTINO_GRATIS, CANAL_DESTINO_VIP, TIENDAS,
    MODO_REVISION, AUTO_PUBLICAR_SI_COMPLETA, TIENDAS_SIEMPRE_MANUAL,
    TIENDAS_IGNORADAS,
    PALABRAS_AUTO_PERMITIDAS, PALABRAS_NO_AUTO, PALABRAS_TECNOLOGIA, ACTIVAR_BUSCADOR_ALIEXPRESS, USAR_BRIDGE_OFERTA_RADAR,
    USAR_LISTA_BLANCA,
    CUOTA_POR_CANAL, HORAS_BLOQUEO_DUPLICADO,
    MODELO_GROQ, MAX_OFERTAS_POR_CORRIDA,
    MAX_ANTIGUEDAD_OFERTA_HORAS,
)
from procesar_oferta import (
    resolver_link_final, extraer_imagen_producto, preparar_imagen_con_logo,
    datos_producto_exito, HEADERS, _es_imagen_valida, tienda_de_url,
)
from publicar_facebook import publicar_facebook
from digest_whatsapp import registrar_para_digest, enviar_digest_si_toca
from oferta_radar import enviar_a_oferta_radar, reintentar_pendientes
from badges import (
    BADGE_ENVIO_CASILLERO, BADGE_ENVIO_PRIME, BADGE_ENVIO_ELEGIBLE,
    BADGE_ENVIO_GRATIS, BADGE_RELAMPAGO, BADGE_PRIME_EXCLUSIVA,
)
from supabase_storage import subir_a_supabase
from aprobaciones import enviar_para_revision, revisar_actividad_admin, limpiar_pendientes_viejos
from cupones_bloqueados import cupon_bloqueado
from alertas import registrar_fallo, avisar_si_hubo_fallos, avisar_corrida_caida, enviar_alerta
from estadisticas import verificar_y_enviar_reporte, registrar_auto_publicacion, registrar_descarte
from aliexpress_afiliado import generar_link_afiliado_aliexpress
from aliexpress_ofertas import obtener_ofertas_calientes, construir_texto

API_ID = os.environ["TELEGRAM_API_ID"]
API_HASH = os.environ["TELEGRAM_API_HASH"]
SESSION = os.environ["TELEGRAM_SESSION"]
BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
GROQ_API_KEY = os.environ.get("GROQ_API_KEY")
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY")

RETRASO_GRATIS_SEGUNDOS = 15 * 60  # ventaja del canal VIP sobre el gratis
ESTADO_FILE = Path(__file__).parent / "data" / "ultimo_id.json"

# Imagen manual: la extensión de Chrome agrega al mensaje una línea
# "imagen: <url>". Si esa imagen se puede descargar, se usa tal cual y NO se
# abre la página de Amazon (desde GitHub Actions casi siempre da captcha).
# Si falta o no descarga, todo sigue exactamente como antes.
_RE_IMAGEN_MANUAL = re.compile(r"(?im)^\s*(?:imagen|image|foto)\s*:\s*(https?://\S+)")


def _imagen_descargable(url):
    try:
        r = requests.get(url, headers=HEADERS, timeout=15, stream=True)
        ok = r.status_code == 200 and r.headers.get("Content-Type", "").startswith("image/")
        r.close()
        return ok
    except Exception:
        return False


def cargar_estado():
    if ESTADO_FILE.exists():
        return json.loads(ESTADO_FILE.read_text())
    return {}


def guardar_estado(estado):
    ESTADO_FILE.parent.mkdir(parents=True, exist_ok=True)
    ESTADO_FILE.write_text(json.dumps(estado, indent=2, ensure_ascii=False))


def _marcar_asin_publicado(asin):
    """Registra el ASIN como USADO (publicado de verdad: auto-publicación o
    ✅ del admin), para el bloqueo de duplicados de HORAS_BLOQUEO_DUPLICADO.
    Mandar una oferta a revisión NO marca nada: si no se publica, el mismo
    producto puede volver a aparecer cuando quiera."""
    if not asin:
        return
    estado_dup = cargar_estado()
    ultimos = estado_dup.get("ultimos_publicados_asin", {})
    ultimos[asin] = time.time()
    corte = time.time() - HORAS_BLOQUEO_DUPLICADO * 3600 * 2
    estado_dup["ultimos_publicados_asin"] = {a: t for a, t in ultimos.items() if t > corte}
    guardar_estado(estado_dup)


def _asin_ya_publicado(asin):
    """True si el ASIN se publicó hace menos de HORAS_BLOQUEO_DUPLICADO.
    Se usa antes de publicar una oferta aprobada a mano, para no duplicar
    el mismo producto si te llegaron dos copias a la cola."""
    if not asin:
        return False
    visto_en = cargar_estado().get("ultimos_publicados_asin", {}).get(asin)
    return bool(visto_en) and (time.time() - visto_en) < HORAS_BLOQUEO_DUPLICADO * 3600


_AMAZON_DOMINIOS_US = {"amazon.com", "www.amazon.com", "smile.amazon.com"}


def _es_amazon_us(netloc):
    return (netloc or "").lower() in _AMAZON_DOMINIOS_US


# Amazon Japón: por decisión del dueño NO se pasa a amazon.com (hoy no le
# interesa JP). El link se deja en su propia tienda y la oferta se manda al
# interno para revisión manual. Se mira por SUFIJO del host para cubrir
# www.amazon.co.jp y cualquier subdominio.
def _es_amazon_jp(netloc):
    host = (netloc or "").lower().split(":")[0]
    return host.endswith("amazon.co.jp")


def _asin_existe_en_amazon_com(asin):
    """Verifica si un ASIN existe de verdad en la tienda de EE.UU.

    Devuelve True (existe), False (no existe) o None (no se pudo
    confirmar: captcha, timeout, o Amazon redirigió a otra tienda).
    El link de origen puede venir de amazon.ca/.co.jp/.co.uk solo porque
    el servidor de GitHub está en otra ubicación; esto lo confirma contra
    amazon.com antes de decidir, sin forzar ni descartar a ciegas."""
    try:
        resp = requests.get(f"https://www.amazon.com/dp/{asin}", headers=HEADERS,
                            timeout=15, allow_redirects=True)
    except Exception as e:
        print(f"[WARN] No se pudo verificar el ASIN {asin} en amazon.com: {e}")
        return None

    if resp.status_code == 404:
        return False
    if resp.status_code != 200:
        print(f"[WARN] amazon.com respondió {resp.status_code} al verificar {asin}")
        return None

    # Si Amazon redirigió a otra tienda (ca, co.jp, co.uk...), no se puede
    # confirmar que el producto exista en la de EE.UU.
    host_final = urlsplit(resp.url).netloc.lower()
    if host_final not in _AMAZON_DOMINIOS_US:
        print(f"[WARN] amazon.com redirigió a {host_final} al verificar {asin}; "
              f"no se puede confirmar")
        return None

    texto = resp.text.lower()
    if ("captcha" in texto or "introduce los caracteres" in texto
            or "enter the characters you see below" in texto
            or "api-services-support@amazon.com" in texto):
        print(f"[WARN] amazon.com pidió captcha al verificar {asin}; no se puede confirmar")
        return None
    if ("documento no encontrado" in texto or "page not found" in texto
            or "no encontramos la página" in texto):
        return False
    return True


_ASIN_EN_RUTA_RE = re.compile(r"/(?:dp|gp/product)/([A-Z0-9]{10})(?![A-Z0-9])", re.IGNORECASE)
_ASIN_SUELTO_RE = re.compile(r"^[A-Z0-9]{10}$", re.IGNORECASE)


def _asin_en_url(link):
    """Saca el ASIN de un link de Amazon, venga como /dp/ASIN, /gp/product/ASIN,
    como segmento suelto (link.amazon/ASIN) o en el query (?asin=ASIN).
    Devuelve None si no hay ninguno reconocible."""
    partes = urlsplit(link or "")
    match = _ASIN_EN_RUTA_RE.search(partes.path)
    if match:
        return match.group(1).upper()

    for segmento in partes.path.split("/"):
        # Se exige al menos un dígito para no confundir una palabra de 10
        # letras con un ASIN.
        if _ASIN_SUELTO_RE.match(segmento) and any(c.isdigit() for c in segmento):
            return segmento.upper()

    query = dict(parse_qsl(partes.query))
    for clave in ("asin", "ASIN", "asinId"):
        valor = query.get(clave)
        if valor and _ASIN_SUELTO_RE.match(valor):
            return valor.upper()
    return None


def _limpiar_link_amazon_corto(link):
    """Normaliza un link del acortador de Amazon a https://www.amazon.com/dp/ASIN.

    El ASIN casi siempre viene dentro de la ruta (link.amazon/B08y6Y6VP), así
    que se reconstruye sin abrir nada. Solo si no viene se resuelve el redirect
    una vez. Al quedar como link normal de amazon.com, todo lo que ya funciona
    (afiliado, imagen, duplicados, precio en USD -> COP) sigue igual.
    """
    asin = _asin_en_url(link)
    host_destino = "www.amazon.com"
    if not asin:
        try:
            resp = requests.get(link, headers=HEADERS, timeout=15, allow_redirects=True)
        except Exception as e:
            print(f"[WARN] No se pudo resolver el link corto de Amazon {link}: {e}")
            return None
        asin = _asin_en_url(resp.url)
        if not asin:
            print(f"[SKIP] Link corto de Amazon sin ASIN reconocible: {link} -> {resp.url}")
            return None
        print(f"[INFO] Link corto resuelto: {link} -> {resp.url}")
        # Si el redirect terminó en Amazon JP, se respeta esa tienda (no se
        # reescribe a amazon.com); la oferta irá a revisión manual.
        host_resuelto = urlsplit(resp.url).netloc
        if _es_amazon_jp(host_resuelto):
            host_destino = host_resuelto

    link_limpio = f"https://{host_destino}/dp/{asin}"

    # Mismo criterio que el link largo: si venía un vendedor específico (smid),
    # se conserva para no cambiar el "buy box" y que el envío siga disponible.
    smid = dict(parse_qsl(urlsplit(link).query)).get("smid")
    if smid:
        link_limpio = _agregar_parametro_url(link_limpio, "smid", smid)

    print(f"[INFO] {asin}: link corto de Amazon normalizado a {link_limpio}")
    return link_limpio


# ElPromoHunter usa su propio acortador desde el 23-dic-2026
# (elph.site/<codigo> -> www.elpromohunter.com/oferta/<id>). La página de la
# oferta trae el link real de Amazon en el botón principal
# ("Ver oferta en Amazon ->", class="btn-primary", href="https://link.amazon/<codigo>").
# El resto de links link.amazon de la página (recomendaciones y el JSON de
# ofertas sugeridas) son otros productos: si cambia el HTML del botón, se
# busca el ancla cuyo TEXTO dice "Ver oferta en Amazon" y, como último
# respaldo, el JSON del deal principal ("enlace_afiliado"/"enlace").
_ELPH_BOTON_PRINCIPAL_RE = re.compile(
    r'class="[^"]*\bbtn-primary\b[^"]*"[^>]*href="([^"]+)"', re.IGNORECASE
)
_ELPH_BOTON_PRINCIPAL_INV_RE = re.compile(
    r'href="([^"]+)"[^>]*class="[^"]*\bbtn-primary\b[^"]*"', re.IGNORECASE
)
_ELPH_ANCHOR_RE = re.compile(
    r'<a\b[^>]*\bhref="([^"]+)"[^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL
)
_ELPH_JSON_ENLACE_AFILIADO_RE = re.compile(
    r'\\?"enlace_afiliado\\?"\s*:\s*\\?"(https?://link\.amazon/[A-Za-z0-9]+)',
    re.IGNORECASE,
)
_ELPH_JSON_ENLACE_RE = re.compile(
    r'\\?"enlace\\?"\s*:\s*\\?"(https?://(?:www\.)?amazon\.[^"\\]+)',
    re.IGNORECASE,
)


def _es_link_de_amazon(href):
    host = urlsplit(href).netloc.lower().split(":")[0]
    return _es_acortador_amazon(href) or "amazon." in host


def _href_principal_elph(pagina):
    """Saca el href del link real de Amazon de la página de ElPromoHunter.
    Devuelve None si no encuentra un href que sea de Amazon."""
    match = (_ELPH_BOTON_PRINCIPAL_RE.search(pagina)
             or _ELPH_BOTON_PRINCIPAL_INV_RE.search(pagina))
    if match:
        href = html.unescape(match.group(1))
        if _es_link_de_amazon(href):
            return href
    for m in _ELPH_ANCHOR_RE.finditer(pagina):
        href = html.unescape(m.group(1))
        if not _es_link_de_amazon(href):
            continue
        texto = html.unescape(re.sub(r"<[^>]+>|<!--.*?-->", " ", m.group(2), flags=re.DOTALL))
        if "ver oferta en amazon" in " ".join(texto.lower().split()):
            return href
    for patron in (_ELPH_JSON_ENLACE_AFILIADO_RE, _ELPH_JSON_ENLACE_RE):
        match = patron.search(pagina)
        if match:
            href = html.unescape(match.group(1).replace("\\/", "/"))
            if _es_link_de_amazon(href):
                return href
    return None


def _limpiar_link_elph(link):
    """Resuelve un link de ElPromoHunter (elph.site/<codigo>) al link real de
    Amazon.

    Se abre la página de la oferta y se toma el href del botón principal
    ("Ver oferta en Amazon ->"), que es el producto compartido. Ese href es
    "link.amazon/<codigo>" (código de 9 caracteres, NO un ASIN: el ASIN real
    llega tras seguir su redirect, p.ej. link.amazon/B0cKKN7Wr -> .../dp/B0BTZB7F88).
    Se normaliza con el mismo camino de los acortadores de Amazon
    (_limpiar_link_amazon_corto), así que el resto del flujo (afiliado,
    ASIN, imagen, duplicados, precio) sigue igual.
    Devuelve None si la página no responde o no trae un link de Amazon válido.
    """
    try:
        resp = requests.get(link, headers=HEADERS, timeout=20, allow_redirects=True)
    except Exception as e:
        print(f"[WARN] No se pudo resolver el link de ElPromoHunter {link}: {e}")
        return None
    if resp.status_code != 200:
        print(f"[WARN] ElPromoHunter respondió {resp.status_code} al resolver {link}")
        return None
    href = _href_principal_elph(resp.text or "")
    if not href:
        print(f"[SKIP] ElPromoHunter sin link de Amazon reconocible: {link} -> {resp.url}")
        return None
    limpio = _limpiar_link_amazon_corto(href)
    if limpio:
        print(f"[INFO] ElPromoHunter resuelto: {link} -> {limpio}")
    return limpio


def limpiar_link_tienda(link, dominio, texto=None):
    """
    Quita todo el 'ruido' de tracking que traía el link original (del canal
    de origen) y deja solo lo esencial: dominio + identificador de producto.
    Devuelve None si el link no es un producto válido (ej. página de error).

    texto (opcional): mensaje original del canal. Solo se usa en MercadoLibre
    cuando el link cae en un perfil social, para confirmar que el producto
    extraído de la página coincide con el título de la oferta.
    """
    if dominio == "amazon.":
        if "/errors/" in link or "/error/" in link:
            return None  # el canal original ya traía un link roto

        # Acortador de Amazon (link.amazon/ASIN, amzn.to/...): se normaliza
        # al link largo de amazon.com. Antes se descartaba aquí.
        if _es_acortador_amazon(link):
            return _limpiar_link_amazon_corto(link)

        # ElPromoHunter (elph.site/<codigo>): se abre la página de la oferta
        # y se saca el link real de Amazon de su botón principal.
        if _es_acortador_elph(link):
            return _limpiar_link_elph(link)

        match = re.search(r"/(?:dp|gp/product)/([A-Z0-9]{10})", link, re.IGNORECASE)
        if not match:
            return None  # no se encontró un código de producto (ASIN) válido

        asin = match.group(1).upper()
        netloc = urlsplit(link).netloc

        if not _es_amazon_us(netloc):
            if _es_amazon_jp(netloc):
                # Amazon Japón: NO se pasa a amazon.com (decisión del dueño:
                # hoy no le interesa JP). Se conserva el link en su tienda y
                # la oferta se manda al interno para revisión manual -- ver
                # "revision_manual" en preparar_oferta/finalizar_oferta.
                print(f"[INFO] {asin}: link de Amazon JP ({netloc}), se deja tal cual "
                      f"y la oferta va a revisión manual")
            else:
                # Vino de otra tienda de Amazon (ca, co.uk...). Muchas
                # veces es solo el redirect por la IP del servidor de GitHub,
                # no porque el producto no exista en EE.UU. Se verifica el
                # ASIN en amazon.com antes de decidir.
                existe = _asin_existe_en_amazon_com(asin)
                if existe:
                    print(f"[INFO] {asin}: venía de {netloc}, existe en amazon.com -- se usa amazon.com")
                    netloc = "www.amazon.com"
                elif existe is False:
                    print(f"[SKIP] {asin}: no existe en amazon.com (venía de {netloc}), se descarta")
                    return None
                else:
                    print(f"[SKIP] {asin}: no se pudo verificar en amazon.com (venía de {netloc}), "
                          f"se descarta para no publicar un link roto")
                    return None

        link_limpio = f"https://{netloc}/dp/{asin}"

        # Si el link original ya apunta a un vendedor específico (parámetro
        # "smid"), lo conservamos. Sin esto, al dejar solo el ASIN Amazon
        # arma el link con el "buy box" por defecto, que puede ser un
        # vendedor distinto -- y ahí es cuando sale "este producto no se
        # puede enviar a tu dirección" aunque el vendedor original sí envíe.
        query_original = dict(parse_qsl(urlsplit(link).query))
        smid = query_original.get("smid")
        if smid:
            link_limpio = _agregar_parametro_url(link_limpio, "smid", smid)

        return link_limpio

    if dominio == "mercadolibre.com":
        return _limpiar_link_meli(link, texto=texto)

    if dominio == "exito.com":
        return _limpiar_link_exito(link)

    # Otras tiendas: por ahora se dejan tal cual (se puede limpiar cada una
    # cuando conectemos su afiliado específico).
    return link


def _limpiar_link_exito(link):
    """Deja solo https://www.exito.com/<slug>-<id>/p, sin query.

    El link de afiliado de Éxito lo genera el panel de Clickam para CADA
    producto y no se puede armar a mano, así que aquí solo se limpia el link
    del producto: el dueño lo reemplaza desde el interno con el suyo.
    Devuelve None si lo que llegó no es una ficha (home, búsqueda, roto)."""
    partes = urlsplit(link)
    ruta = partes.path.rstrip("/")
    if not re.search(r"/p$", ruta):
        return None
    if not re.search(r"-\d{4,}/p$", ruta):
        return None  # sin ID de producto no hay ficha que publicar
    return f"https://www.exito.com{ruta}"


def _id_producto_exito(link):
    """ID del producto de Éxito (el número antes de /p), para el
    anti-duplicado. Se devuelve con prefijo para no chocar con ASIN/MCO."""
    m = re.search(r"-(\d{4,})/p$", urlsplit(link).path.rstrip("/"))
    return f"EXITO:{m.group(1)}" if m else None


def _titulo_desde_slug(link):
    """Título legible sacado del link ("colchon-spring-doble-...-3225456"),
    para cuando el mensaje del canal no trae un título usable. Éxito se lee a
    mano, así que esto es solo un respaldo; el dueño puede corregirlo con
    "titulo: ..." desde el interno."""
    partes = urlsplit(link)
    host = partes.netloc.lower()
    es_meli = host.endswith("mercadolibre.com.co")
    # Solo se saca título del link en tiendas donde el slug ES el nombre del
    # producto. En un acortador (meli.la/2kbVbnb), en un perfil social o en una
    # ruta de Amazon (/dp/B0...) no hay nombre usable: mejor sin título que con
    # una palabra inventada.
    if not (host.endswith("exito.com") or es_meli):
        return None
    ruta = partes.path.strip("/")
    if not ruta:
        return None
    primer = ruta.split("/")[0]
    # MercadoLibre: el nombre va en el slug del link. Formatos:
    #   .../cargador-portatil-1hora-.../p/MCO65038543
    #   .../MCO-123456789-cargador-portatil-_JM
    # Así que se quita el código del producto y el sufijo "_JM".
    if es_meli:
        primer = re.sub(r"^[A-Z]{3}-?\d{4,}-?", "", primer)
        primer = re.sub(r"-_\w+$", "", primer)
    slug = re.sub(r"-\d{4,}$", "", primer)
    palabras = [p for p in slug.split("-") if p and not p.isdigit()]
    if not palabras:
        return None
    # En MercadoLibre, menos de 3 palabras = no es un slug de producto.
    if es_meli and len(palabras) < 3:
        return None
    titulo = " ".join(palabras)[:120]
    return titulo[:1].upper() + titulo[1:]


# Acortadores propios de Amazon (EE.UU.). Muchos canales no pegan el link
# largo sino "link.amazon/ASIN": trae el ASIN dentro de la ruta, así que se
# puede reconstruir el link bueno sin abrir nada. Se miran por HOST (no por
# substring) para no confundirlos con links de salida de otra tienda.
_ACORTADORES_AMAZON = {"link.amazon", "amzn.to", "a.co"}


def _es_acortador_amazon(link):
    host = urlsplit(link).netloc.lower().split(":")[0]
    return host in _ACORTADORES_AMAZON


# Acortador propio de ElPromoHunter: elph.site/<codigo> (y la página
# www.elpromohunter.com/oferta/<id>). No trae el ASIN en la URL: se abre la
# página de la oferta para sacar el link real de Amazon (_limpiar_link_elph).
_ACORTADORES_ELPH = {"elph.site", "elpromohunter.com"}


def _es_acortador_elph(link):
    host = urlsplit(link).netloc.lower().split(":")[0]
    if host.startswith("www."):
        host = host[4:]
    return host in _ACORTADORES_ELPH


def detectar_dominio_tienda(link):
    # Antes que nada: si es un acortador de Amazon, es Amazon. Sin esto el
    # link no calzaba con la clave "amazon." (el punto va ANTES de "amazon"
    # en "link.amazon") y la oferta se descartaba como link inválido.
    if _es_acortador_amazon(link):
        return "amazon."
    # ElPromoHunter: sus ofertas de Amazon salen con elph.site/<codigo>, que
    # redirige a la página de la oferta; el link real de Amazon se saca de
    # ahí al limpiar (.limpiar_link_tienda -> _limpiar_link_elph).
    if _es_acortador_elph(link):
        return "amazon."
    # Igual con los acortadores de MercadoLibre (meli.la/2kbVbnb): la URL no
    # contiene "mercadolibre", pero el redirect lleva a un producto.
    if _es_acortador_meli(link):
        return "mercadolibre.com"
    for dominio in TIENDAS:
        if dominio in link:
            return dominio
    return None


# Acortadores de MercadoLibre: no traen el ID del producto en la URL, así que
# hay que seguir el redirect una vez (meli.la/2kbVbnb -> mercadolibre.com.co/...).
_ACORTADORES_MELI = {"meli.la", "mercadol.ink"}

# ID de producto de MercadoLibre tal como aparece en la URL. El prefijo son
# 3 letras del sitio (MCO Colombia, MLC Chile, MLB Brasil...) y a veces 4 en
# los IDs de catálogo (MLCU/MLAU):
#   /p/MCO123456789         (catálogo)
#   /MCO-1234567890-titulo  (publicación clásica)
#   /up/MLCU123456789
_MELI_ID_RE = re.compile(r"(M[A-Z]{2,3}U?)[-\s]?(\d{6,})", re.IGNORECASE)


def _es_acortador_meli(link):
    host = urlsplit(link).netloc.lower().split(":")[0]
    return host in _ACORTADORES_MELI


def _id_producto_meli(link):
    """ID estable del producto para el bloqueo de duplicados (MercadoLibre no
    tiene ASIN). Va con prefijo MELI: para no chocar con un ASIN de 10
    caracteres en ultimos_publicados_asin."""
    m = _MELI_ID_RE.search(urlsplit(link).path)
    if not m:
        return None
    return f"MELI:{m.group(1).upper()}{m.group(2)}"


def _resolver_acortador_meli(link):
    """meli.la/xxxx no dice cuál es el producto: se sigue el redirect y se
    devuelve la URL final. Devuelve None si no termina en MercadoLibre."""
    try:
        resp = requests.get(link, headers=HEADERS, timeout=20, allow_redirects=True)
    except Exception as e:
        print(f"[WARN] No se pudo resolver el link corto de MercadoLibre {link}: {e}")
        return None
    final = resp.url or ""
    return final if "mercadolibre." in urlsplit(final).netloc.lower() else None


# Imagen del producto compartido, leída de la misma página social que se
# usa para sacar el link real. Evita depender de la ficha de MercadoLibre,
# que desde IPs de servidor suele responder con captcha/verificación.
_IMAGEN_SOCIAL_MELI = {}


# Palabras que aparecen en el título de casi cualquier oferta (colores,
# categorías, atributos genéricos) y no sirven para confirmar que el producto
# del perfil social es el mismo. Evitan que "color negro" o "smart" hagan
# pasar un producto equivocado como si coincidiera.
_PALABRAS_PRODUCTO_SOCIAL_IGNORADAS = frozenset({
    "para", "con", "los", "las", "del", "una", "uno", "unos", "unas", "por",
    "que", "como", "desde", "hasta", "sin", "entre", "sobre", "este", "esta",
    "estos", "estas", "mas", "muy", "solo", "tambien", "segun", "todo", "toda",
    "producto", "oferta", "precio", "original", "originales", "calificacion",
    "cupon", "envio", "gratis", "mercado", "libre", "amazon", "tienda", "marca",
    "nuevo", "nueva", "nuevos", "nuevas", "calidad", "alta", "mejor",
    "color", "colores", "negro", "negra", "negros", "negras", "blanco",
    "blanca", "blancos", "blancas", "gris", "grises", "azul", "azules",
    "rojo", "roja", "rojos", "rojas", "verde", "verdes", "amarillo",
    "naranja", "rosa", "dorado", "plateado", "hombre", "mujer", "nino",
    "nina", "ninos", "ninas", "unisex", "talla", "tallas", "medida",
    "medidas", "pulgada", "pulgadas", "pack", "kit", "set", "juego",
    "juegos", "pieza", "piezas", "unidad", "unidades", "par", "pares",
    # Categorías genéricas (el modelo/marca sí distingue; la categoría no).
    "audifono", "audifonos", "auricular", "auriculares", "parlante",
    "parlantes", "altavoz", "altavoces", "bocina", "bocinas", "soundbar",
    "reloj", "relojes", "smartwatch", "pulsera", "pulseras", "celular",
    "celulares", "telefono", "telefonos", "smartphone", "tablet", "tablets",
    "computador", "computadora", "computadores", "portatil", "portatiles",
    "laptop", "laptops", "monitor", "monitores", "televisor", "televisores",
    "camara", "camaras", "webcam", "consola", "consolas", "videojuego",
    "videojuegos", "control", "mando", "gamepad", "teclado", "teclados",
    "mouse", "raton", "cargador", "cargadores", "cable", "cables", "bateria",
    "baterias", "power", "bank", "mochila", "bolso", "bolsos", "maleta",
    "maletas", "zapato", "zapatos", "tenis", "zapatilla", "zapatillas",
    "sandalia", "sandalias", "camisa", "camisas", "camiseta", "camisetas",
    "blusa", "blusas", "pantalon", "pantalones", "jean", "jeans", "chaqueta",
    "chaquetas", "abrigo", "vestido", "vestidos", "faja", "fajas", "ropa",
    "silla", "sillas", "escritorio", "mesa", "mesas", "cama", "camas",
    "colchon", "colchones", "almohada", "almohadas", "sabana", "sabanas",
    "cobija", "cobijas", "manta", "mantas", "cortina", "cortinas", "cocina",
    "licuadora", "cafetera", "freidora", "olla", "ollas", "aspiradora",
    "ventilador", "ventiladores", "nevera", "microondas", "estufa", "lavadora",
    "organizador", "juguete", "juguetes", "peluche", "maquillaje", "perfume",
    "crema", "secador", "cepillo", "proteina", "suplemento", "vitamina",
    "gimnasio", "deporte", "herramienta", "herramientas", "taladro",
    # Atributos / marketing genéricos.
    "smart", "inteligente", "inteligentes", "inalambrico", "inalambrica",
    "inalambricos", "inalambricas", "bluetooth", "wifi", "usb", "hdmi",
    "led", "lcd", "oled", "qled", "uhd", "fhd", "ips", "full", "gamer",
    "gaming", "premium", "plus", "pro", "max", "mini", "ultra", "active",
    "recargable", "resistente", "impermeable", "funciones", "seguimiento",
    "actividad", "salud", "deportivo", "deportiva", "deportivos",
    "deportivas", "casual", "casuales", "elegante", "elegantes", "moderno",
    "moderna", "comodo", "comoda", "comodos", "comodas", "ergonomico",
    "ergonomica",
})

# Mínimo de palabras distintivas que deben coincidir con el slug del producto.
# Sin esto, una sola palabra genérica compartida ("smart", "inalambrico"...)
# podría hacer pasar otro producto como si fuera el de la oferta.
_MIN_COINCIDENCIAS_PRODUCTO_SOCIAL = 2


def _titulo_pista_social(texto):
    """Título estimado del mensaje (sin IA) para validar el producto que
    devuelve el perfil social de MercadoLibre."""
    if not texto:
        return None
    try:
        titulo = _titulo_del_canal(texto)
        if not titulo or _es_titulo_basura(titulo):
            titulo = _titulo_de_respaldo(texto)
    except Exception:
        titulo = None
    return titulo


def _palabras_distintivas_social(titulo):
    normalizado = _sin_tildes((titulo or "").lower())
    return {
        p for p in re.findall(r"[a-z0-9]+", normalizado)
        if (len(p) >= 3 or (len(p) == 2 and p.isdigit()))
        and p not in _PALABRAS_PRODUCTO_SOCIAL_IGNORADAS
    }


def _puntaje_producto_social(titulo, url):
    """Cuenta cuántas palabras distintivas del título aparecen en el slug
    del producto. 0 = el producto de la URL no coincide con la oferta."""
    if not titulo or not url:
        return 0
    palabras_titulo = _palabras_distintivas_social(titulo)
    if not palabras_titulo:
        return 0
    try:
        ruta = _sin_tildes(urlsplit(url).path.lower())
    except Exception:
        ruta = _sin_tildes((url or "").lower())
    palabras_url = {
        p for p in re.findall(r"[a-z0-9]+", ruta)
        if len(p) >= 3 or (len(p) == 2 and p.isdigit())
    }
    puntaje = 0
    for palabra in palabras_titulo:
        if palabra in palabras_url:
            puntaje += 1
        elif len(palabra) >= 5 and any(
            len(candidata) >= 5 and (palabra in candidata or candidata in palabra)
            for candidata in palabras_url
        ):
            puntaje += 1
    return puntaje


def _candidatos_sociales_meli(data):
    """URLs de producto que trae la página del perfil social, en el orden en
    que aparecen. El primer polycard es el compartido cuando MercadoLibre
    respeta el parámetro 'ref'; los demás suelen ser recomendaciones."""
    candidatos = []

    def _agregar(url, params=""):
        if not url or "mercadolibre." not in url:
            return
        completo = f"{url}{params or ''}"
        if not completo.startswith("http"):
            completo = "https://" + completo
        if completo not in candidatos:
            candidatos.append(completo)

    def _recorrer(obj):
        if isinstance(obj, dict):
            polycards = obj.get("polycards")
            if isinstance(polycards, list):
                for card in polycards:
                    if not isinstance(card, dict):
                        continue
                    metadata = card.get("metadata") or {}
                    _agregar(metadata.get("url"), metadata.get("url_params"))
            for valor in obj.values():
                _recorrer(valor)
        elif isinstance(obj, list):
            for valor in obj:
                _recorrer(valor)

    _recorrer(data)
    return candidatos


def _producto_desde_social_meli(link, texto=None):
    """Los links meli.la de ElPromoHunter caen en /social/<perfil>?ref=...
    Esa página es el perfil del afiliado; cuando MercadoLibre respeta el
    'ref', el primer polycard es el producto compartido. Desde IPs de
    servidor a veces devuelve una vitrina genérica (p. ej. /lists) con
    productos que NO son el de la oferta, así que con `texto` se valida que
    el producto elegido coincida con el título del mensaje; si ninguno
    coincide se devuelve (None, None) para no publicar otro producto.

    Devuelve (URL real, imagen) o (None, None) si no hay un producto
    reconocible/coincidente."""
    try:
        resp = requests.get(link, headers=HEADERS, timeout=20, allow_redirects=True)
    except Exception as e:
        print(f"[WARN] No se pudo abrir el perfil social de MercadoLibre {link}: {e}")
        return None, None

    if "mercadolibre." not in urlsplit(resp.url).netloc.lower():
        return None, None

    # La imagen que MercadoLibre pone en og:image es la del producto
    # compartido (la misma que muestra la ficha). Se guarda como respaldo
    # por si la ficha del producto no deja extraerla.
    match_img = re.search(
        r'<meta[^>]+property="og:image"[^>]+content="([^"]+)"',
        resp.text, re.IGNORECASE,
    )
    imagen = match_img.group(1) if match_img else None

    match = re.search(
        r'<script id="__NORDIC_RENDERING_CTX__"[^>]*>(.*?)</script>',
        resp.text, re.DOTALL,
    )
    if not match:
        return None, None

    cuerpo = match.group(1)
    # El script arranca con "_n.ctx.r=" y puede traer más JS después del
    # JSON; raw_decode se queda solo con el objeto JSON.
    inicio = cuerpo.find("{")
    if inicio < 0:
        return None, None
    try:
        data, _ = json.JSONDecoder().raw_decode(cuerpo[inicio:])
    except (ValueError, TypeError):
        return None, None

    candidatos = _candidatos_sociales_meli(data)
    if not candidatos:
        return None, None

    # Sin texto (p. ej. un link secundario) se mantiene el comportamiento
    # anterior: el primer polycard de la página.
    if not texto:
        return candidatos[0], imagen

    titulo = _titulo_pista_social(texto)
    if not titulo:
        print("[SKIP] MercadoLibre: perfil social sin título de oferta para "
              "validar que el producto sea el mismo")
        return None, None

    palabras = _palabras_distintivas_social(titulo)
    if len(palabras) < _MIN_COINCIDENCIAS_PRODUCTO_SOCIAL:
        print(f"[SKIP] MercadoLibre: el título de la oferta ('{titulo}') no "
              "tiene suficientes palabras distintivas para confirmar el "
              "producto del perfil social")
        return None, None

    mejor = None
    mejor_puntaje = 0
    for candidato in candidatos:
        puntaje = _puntaje_producto_social(titulo, candidato)
        if puntaje > mejor_puntaje:
            mejor, mejor_puntaje = candidato, puntaje
    if not mejor or mejor_puntaje < _MIN_COINCIDENCIAS_PRODUCTO_SOCIAL:
        print(f"[SKIP] MercadoLibre: el perfil social no trae el producto de "
              f"la oferta ('{titulo}'), se descarta para no publicar otro producto")
        return None, None

    # og:image solo es confiable si el producto elegido es el primero de la
    # página (el compartido con 'ref'); si se encontró más abajo, se omite
    # para no poner la foto de otro producto.
    imagen_valida = imagen if mejor == candidatos[0] else None
    return mejor, imagen_valida


def _desenvolver_verificacion_meli(link, intentos=3):
    """MercadoLibre a veces responde con su pantalla de "verifica tu cuenta"
    y mete el link real dentro del parámetro 'go':
        /gz/account-verification?go=https%%3A%%2F%%2F...%%2Fup%%2FMCOU123...
    (pasa mucho desde IPs de servidor, como la de GitHub). Se saca el link
    real de ahí para quedarse con el producto."""
    for _ in range(intentos):
        partes = urlsplit(link)
        if "account-verification" not in partes.path:
            break
        destino = dict(parse_qsl(partes.query)).get("go")
        if not destino or "mercadolibre." not in urlsplit(destino).netloc.lower():
            break
        link = destino
    return link


_PERFILES_MELI_AVISADOS = set()


def _avisar_perfil_meli(link, link_original=None):
    """Un link de perfil/vitrina no dice CUÁL producto es, así que la oferta
    no se puede publicar con ese link. Se avisa al admin UNA vez por link
    original en la corrida (varios meli.la distintos pueden caer en el mismo
    perfil social, y cada oferta perdida necesita su propio aviso), para que
    mande el link del producto y no se pierda la oferta."""
    partes = urlsplit(link_original or link)
    clave = f"{partes.netloc.lower()}{partes.path}".rstrip("/")
    if clave in _PERFILES_MELI_AVISADOS:
        return
    _PERFILES_MELI_AVISADOS.add(clave)
    texto_link = f"Link: {link_original or link}"
    if link_original and link_original != link:
        texto_link += f"\nAbrió en: {link}"
    enviar_alerta(
        "⚠️ Oferta de MercadoLibre descartada: el link abre un perfil/vitrina "
        "y no se pudo confirmar el producto compartido (o la página devolvió "
        "otro producto que no coincide con la oferta).\n\n"
        f"{texto_link}\n\n"
        "Mándame el link del producto (abre el producto, Compartir, Copiar link) "
        "y la publico con tu afiliado."
    )


def _limpiar_link_meli(link, texto=None):
    """Deja solo dominio + ruta del producto, sin ningún parámetro de tracking
    (matt_tool, matt_word, ref, forceInApp...). Devuelve None si no es una
    página de producto -- ej. el perfil social /social/mmXXXX, que es una
    lista y no se puede publicar como una oferta."""
    link_original = link
    if _es_acortador_meli(link):
        link = _resolver_acortador_meli(link)
        if not link:
            return None
    link = _desenvolver_verificacion_meli(link)

    partes = urlsplit(link)
    host = partes.netloc.lower()
    if "mercadolibre." not in host:
        return None
    if not host.endswith("mercadolibre.com.co"):
        # Solo Colombia: el programa de afiliados es de la cuenta .com.co y
        # un link de Argentina/México traería el precio en otra moneda y sin
        # comisión para ti.
        print(f"[SKIP] MercadoLibre de otro país ({host}): solo se publica Colombia")
        return None
    imagen_social = None
    if "/social/" in partes.path:
        # ElPromoHunter comparte con meli.la y el redirect cae en su perfil
        # social. El primer producto del perfil es el que se compartió; se
        # saca de la página y se sigue con ese link real.
        producto, imagen_social = _producto_desde_social_meli(link, texto=texto)
        if not producto:
            print("[SKIP] MercadoLibre: el link es un perfil social y no se "
                  "pudo extraer el producto compartido")
            original = link_original if link_original != link else None
            _avisar_perfil_meli(link, link_original=original)
            return None
        print(f"[INFO] MercadoLibre: producto extraído del perfil social: {producto}")
        link = _desenvolver_verificacion_meli(producto)
        partes = urlsplit(link)
    if not _MELI_ID_RE.search(partes.path):
        return None  # sin ID no hay deduplicación ni link propio confiable
    # pdp_filters=item_id:MCO... NO es un parámetro de afiliado: es la oferta
    # exacta (vendedor) que el link estaba mostrando. Se conserva para que el
    # comprador caiga en el mismo producto y no en otro vendedor más caro.
    filtro = dict(parse_qsl(partes.query)).get("pdp_filters")
    query = urlencode({"pdp_filters": filtro}) if filtro else ""
    limpio = urlunsplit((partes.scheme or "https", partes.netloc, partes.path, query, ""))
    if imagen_social:
        _IMAGEN_SOCIAL_MELI[limpio] = imagen_social
    return limpio


def _link_de_tienda_pausada(link):
    """True si el link, tal como viene en el mensaje, es de una tienda pausada.
    Mira solo el host (no el path) para no confundirse con links de salida."""
    host = urlsplit(link).netloc.lower()
    return any(d in host for d in TIENDAS_IGNORADAS)


def extraer_links(texto):
    return re.findall(r"https?://\S+", texto)


def _agregar_parametro_url(url, clave, valor):
    partes = urlsplit(url)
    query = dict(parse_qsl(partes.query))
    query[clave] = valor
    return urlunsplit((partes.scheme, partes.netloc, partes.path, urlencode(query), partes.fragment))


def _sin_tildes(texto):
    """Quita tildes para comparar sin importar cómo esté escrita la palabra
    (cámara/camara, pantalón/pantalon, etc.) -- ya no hace falta listar
    ambas variantes a mano."""
    return "".join(c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn")


def generar_link_afiliado(link, dominio):
    info = TIENDAS.get(dominio, {})
    if not info.get("afiliado_activo"):
        return link  # sin afiliado activo todavía: se publica tal cual, sin comisión

    if dominio == "amazon.":
        if not info.get("id_afiliado"):
            return link
        return _agregar_parametro_url(link, "tag", info["id_afiliado"])

    if dominio == "aliexpress.com":
        link_generado, exito = generar_link_afiliado_aliexpress(link)
        if not exito:
            enviar_alerta(f"⚠️ AliExpress: no se pudo generar TU link de afiliado para {link} "
                           f"-- oferta descartada para no publicar la comisión de otra persona.")
        return link_generado

    if dominio == "mercadolibre.com":
        # MercadoLibre Afiliados: tu ID va en "matt_tool" y tu campaña en
        # "matt_word". Los del link ajeno se descartaron al limpiar el link,
        # así que aquí solo quedan los tuyos.
        if not info.get("id_afiliado"):
            return link
        link = _agregar_parametro_url(link, info.get("parametro", "matt_tool"),
                                      info["id_afiliado"])
        if info.get("palabra"):
            link = _agregar_parametro_url(link, "matt_word", info["palabra"])
        return link

    # TODO: otras tiendas (Temu, Shein, etc.) tienen su propio formato de
    # link de afiliado -- lo conectamos cuando actives cada una.
    return link


def _link_cupon_con_tag(enlace):
    """Pone el tag de afiliado del dueño a un link de ACTIVACIÓN de cupón.

    Es un link distinto al del producto (el que hay que abrir para que el
    cupón aplique), así que se le pone el mismo tag para que la compra siga
    quedando a nombre del dueño. Si la tienda no está en TIENDAS, se publica
    tal cual: el link del cupón sirve igual aunque no dé comisión.
    """
    dominio = detectar_dominio_tienda(enlace)
    if not dominio or dominio in TIENDAS_IGNORADAS:
        return enlace
    # AliExpress se salta a propósito: su link de afiliado se genera con su
    # API (no con un parámetro) y aquí no vale la pena una llamada extra por
    # un link de cupón; se publica tal cual.
    if dominio == "aliexpress.com":
        return enlace
    try:
        return generar_link_afiliado(enlace, dominio) or enlace
    except Exception as e:
        print(f"[WARN] cupón: no se pudo poner el tag a {enlace}: {e}")
        return enlace


# Si Groq responde 429 (rate limit) se apaga POR EL RESTO de la corrida:
# esperar y reintentar solo enfría la cola sin cambiar el resultado, porque
# el límite casi siempre es diario/minuto y nos deja igual de bloqueados.
_GROQ_BLOQUEADO = False


def _llamar_groq(prompt):
    global _GROQ_BLOQUEADO
    if _GROQ_BLOQUEADO:
        return None  # ya nos tumbaron una vez: sin llamada, sin espera, sin reintentos
    try:
        response = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
            json={
                "model": MODELO_GROQ,
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": 300,
            },
            timeout=12,
        )
        if response.status_code == 429:
            _GROQ_BLOQUEADO = True
            print("[INFO] Groq devolvió 429 (rate limit) -- se desactiva Groq "
                  "por el resto de esta corrida y seguimos con respaldo local")
            registrar_fallo("Groq")
            return None
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"].strip()
    except Exception as e:
        print(f"[WARN] Groq falló: {e}")
        registrar_fallo("Groq")
        return None


def _llamar_anthropic(prompt):
    try:
        response = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": ANTHROPIC_API_KEY,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": "claude-sonnet-4-6",
                "max_tokens": 300,
                "messages": [{"role": "user", "content": prompt}],
            },
            timeout=12,
        )
        response.raise_for_status()
        return response.json()["content"][0]["text"].strip()
    except Exception as e:
        print(f"[WARN] Anthropic falló: {e}")
        return None


_RE_ETIQUETA_CUPON = re.compile(
    r"(?:c[oó]digo|cup[oó]n|code)[ \t]*:?[ \t]+", re.IGNORECASE
)
_RE_CODIGO_VALIDO = re.compile(r"^[A-Za-z0-9-]{3,20}$")
_RE_CUPON_SELECCIONABLE = re.compile(r"^seleccionable\s+\d{1,2}\s*%$", re.IGNORECASE)
# Un porcentaje suelto ("Cupón 20%") es información útil aunque no sea un
# código que se copie: se publica tal cual ("20%"). Antes se descartaba y la
# línea quedaba como "¡No necesita!", que no era cierto.
_RE_PORCENTAJE = re.compile(r"^(\d{1,2})\s*%$")
# URLs y dominios que vienen en la MISMA línea de la etiqueta (caso real,
# 2026-12-15: "Cupón 20% https://www.mercadolibre.com.co/ofertas"). Sin
# quitarlos, al partir el valor por "/" quedaban "wwwmercadolibrecomco" y
# "ofertas", y los dos pasaban la validación como códigos de cupón.
_RE_URL_EN_VALOR = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_RE_DOMINIO_EN_VALOR = re.compile(
    r"(?<![\w@.-])(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}(?:/[^\s]*)?"
)
# "BANCOLBLACK $20 Descuento", "PWWZ7UC4 67%", "ABC123 dcto 10%"
_RE_CODIGO_CON_DESCRIPCION = re.compile(
    r"^([A-Z0-9][A-Z0-9-]{2,19})\s+(?:\$?\d|descuento\b|dcto\b|off\b|%|descuentos?\b)",
    re.IGNORECASE,
)
# "CUPON HORALOCA - OFERTON" (Republicadescuentos, 16-dic-2026): el código
# viene seguido de una descripción separada por guion. Se toma solo el
# primer token si está en mayúsculas/números (pinta de código), para no
# confundir frases como "Cupón válido - hasta agotar".
_RE_CODIGO_CON_SEPARADOR = re.compile(
    r"^([A-Z0-9][A-Z0-9-]{2,19})\s+[-\u2013\u2014]\s+\S"
)
# Códigos de banco que el dueño usa seguido con tarjetas Bancolombia
# (martes y Black Friday). Se reconocen aunque vengan sin la etiqueta.
_CODIGOS_BANCO = ("BANCOLBLACK", "BANCOLMARTES")
# "mínimo $150.000", "minimo de compra: 150.000", "mín. $80.000". Solo se
# muestra cuando el canal lo ESCRIBE: aquí no se calcula ni se supone nada.
# El monto exige separadores de miles o 4+ dígitos, para no confundir
# "mínimo 2 unidades" con un monto.
_RE_MINIMO_CUPON = re.compile(
    r"\bm[ií]n(?:imo)?\.?\s*(?:de\s+(?:compra|consumo)\s*)?[:=]?\s*"
    r"(?:(?P<moneda>\$|cop)\s*)?"
    r"(?P<monto>\d{1,3}(?:[.,]\d{3})+|\d{4,})",
    re.IGNORECASE,
)
# Para saber si una LÍNEA habla de cupón (sirve para rescatar el link de
# activación). Más flojo que _RE_ETIQUETA_CUPON: no exige espacio detrás,
# porque "Cupón:https://..." también cuenta.
_RE_LINEA_HABLA_CUPON = re.compile(
    r"(?:c[oó]digo|cup[oó]n|\bcode\b)", re.IGNORECASE
)


def extraer_cupon(texto_original):
    """
    Busca TODOS los cupones/códigos de descuento del mensaje original y
    devuelve una lista (sin repetidos, máx. 4). Soporta:
      - Líneas separadas: "CUPÓN: 4S5E3EJP" y "CÓDIGO: BANCOLMARTES"
      - Varios en la misma línea separados por + , / o " y ":
        "Cupón: Seleccionable 29% + BANCOLMARTES + TSOJTTYU"
      - Código con la descripción pegada detrás (DescuentosTech):
        "Código: BANCOLBLACK $20 Descuento" -> BANCOLBLACK
      - Dos etiquetas en la misma línea (Clubgratis):
        "Clip cupón ➕ CODE: EPB2TXWK" -> EPB2TXWK (no se come la una a la otra)
      - El código de banco suelto o en un hashtag, sin etiqueta:
        "#bancolblack" -> BANCOLBLACK
      - Código seguido de descripción con guion:
        "CUPON HORALOCA - OFERTON" -> HORALOCA
      - Un porcentaje sin código: "Cupón 20%" -> "20%"
    Cada parte se valida: un código real es un token sin espacios
    (letras/números/guiones) y también se aceptan el cupón seleccionable con
    porcentaje ("Seleccionable 29%") y un porcentaje suelto ("20%").
    Las URLs/dominios que vengan en la misma línea se quitan ANTES de partir
    el valor, para que sus pedazos no se confundan con códigos. Frases
    descriptivas sin porcentaje (ej. "cupón seleccionable en la página") y los
    "no necesita" se descartan. Si no hay ninguno válido, devuelve una lista
    vacía.
    """
    negativos = {"no necesita", "ninguno", "no aplica", "sin cupon", "no requiere", "no aplica ninguno"}
    codigos = []
    vistos = set()

    def agregar(candidato):
        """Guarda el código; devuelve True si ya se llegó al máximo."""
        if not candidato:
            return False
        clave = candidato.upper()
        if clave in vistos:
            return False
        vistos.add(clave)
        codigos.append(candidato)
        return len(codigos) >= 4

    # Posiciones de cada etiqueta ("Cupón:", "Código:", "CODE:"). Así, cuando
    # hay dos en la misma línea, el valor de una termina donde empieza la otra
    # (antes "Clip cupón ➕ CODE: EPB2TXWK" se comía el código y no salía nada).
    etiquetas = list(_RE_ETIQUETA_CUPON.finditer(texto_original))
    for i, etiqueta in enumerate(etiquetas):
        fin_linea = texto_original.find("\n", etiqueta.end())
        if fin_linea == -1:
            fin_linea = len(texto_original)
        fin = fin_linea
        if i + 1 < len(etiquetas):
            fin = min(fin, etiquetas[i + 1].start())
        valor = texto_original[etiqueta.end():fin]
        # Quita URLs/dominios antes de partir por separadores: sus pedazos
        # ("wwwmercadolibrecomco", "ofertas") no son códigos de cupón.
        valor = _RE_URL_EN_VALOR.sub(" ", valor)
        valor = _RE_DOMINIO_EN_VALOR.sub(" ", valor)
        # "Cupón: JBL10 · mínimo $150.000": el mínimo de compra NO es el
        # código. Sin quitarlo, el valor entero dejaba de parecer un código
        # y el cupón se perdía (el mínimo ya se muestra aparte).
        valor = _RE_MINIMO_CUPON.sub(" ", valor)

        # El "·" también separa: "Cupón: VASOS · mínimo 2 unidades" (el
        # mínimo en unidades no es un monto y no lo cubre _RE_MINIMO_CUPON,
        # pero tampoco es el código).
        for parte in re.split(r"\s*(?:\+|,|/|\u00b7|\by\b)\s*", valor):
            candidato = re.sub(r"[^\w\s%-]", "", parte).strip()  # quita emojis/puntuación

            if not candidato or candidato.lower() in negativos:
                continue

            if _RE_CODIGO_VALIDO.match(candidato):
                if agregar(candidato):
                    return codigos
                continue

            if _RE_CUPON_SELECCIONABLE.match(candidato):
                candidato = "Seleccionable " + re.sub(r"\D", "", candidato) + "%"
                if agregar(candidato):
                    return codigos
                continue

            # "Cupón 20%" (sin código): el porcentaje sí se publica.
            m_porcentaje = _RE_PORCENTAJE.match(candidato)
            if m_porcentaje:
                if agregar(m_porcentaje.group(1) + "%"):
                    return codigos
                continue

            # "BANCOLBLACK $20 Descuento": el primer token es el código y lo
            # que sigue es solo la descripción del descuento.
            m = _RE_CODIGO_CON_DESCRIPCION.match(candidato)
            if m and agregar(m.group(1)):
                return codigos

            # "CUPON HORALOCA - OFERTON": igual, pero la descripción va
            # separada por guion (sin importar cuántos espacios haya).
            m = _RE_CODIGO_CON_SEPARADOR.match(candidato)
            if m and agregar(m.group(1)):
                return codigos

        if len(codigos) >= 4:
            return codigos

    # Códigos de banco: si el canal los menciona en cualquier parte (a veces
    # solo en un hashtag del final), se agregan igual. Son los que el dueño
    # usa seguido con las tarjetas Bancolombia.
    for codigo in _CODIGOS_BANCO:
        if re.search(rf"\b{codigo}\b", texto_original, re.IGNORECASE):
            if agregar(codigo):
                break

    return codigos


# Un mensaje puede traer 2 o 3 productos, cada uno con su cupón. El link del
# cupón solo sirve si es el de ESTA oferta: uno que esté lejos del link
# publicado es casi seguro de otro producto (y activarlo no descuenta nada).
_CERCA_CUPON_LINEAS = 6


def _clave_producto_link(link):
    """Identifica el PRODUCTO de un link: ASIN de Amazon, ID de MercadoLibre o
    de Éxito. Devuelve None cuando el link no apunta a un producto concreto
    (una página de cupones, un acortador sin resolver, etc.)."""
    if not link:
        return None
    dominio = detectar_dominio_tienda(link)
    if dominio == "amazon.":
        m = re.search(r"/dp/([A-Z0-9]{10})", link, re.IGNORECASE)
        return f"ASIN:{m.group(1).upper()}" if m else None
    if dominio == "mercadolibre.com":
        return _id_producto_meli(link)
    if dominio == "exito.com":
        return _id_producto_exito(link)
    return None


def _clave_link(link):
    """Host + ruta, sin query ni barra final: distingue dos páginas distintas
    del mismo dominio aunque una traiga parámetros de tracking."""
    partes = urlsplit((link or "").strip())
    return (partes.netloc + partes.path.rstrip("/")).lower()


def _normalizar_url_candidata(bruto):
    """Limpia la puntuación que suele quedar pegada al link en el texto."""
    enlace = bruto.strip().strip(".,;:)]}\"'")
    if enlace.lower().startswith("www."):
        enlace = "https://" + enlace
    if not enlace.lower().startswith(("http://", "https://")):
        return None
    return enlace


def _linea_del_producto(lineas, link_principal):
    """En qué línea del mensaje está el link de la oferta publicada.

    Se busca primero el mismo PRODUCTO (mismo ASIN/ID), que es lo confiable.
    Si el canal usó un acortador (meli.la/xxxx, amzn.to/xxxx) el id no
    aparece en el texto, así que se toma como respaldo la primera línea con
    un link que NO hable de cupón: ahí es donde los canales ponen
    "Compra aquí" / "Ver oferta".
    """
    clave_producto = _clave_producto_link(link_principal)
    clave_link = _clave_link(link_principal) if link_principal else None
    primera_tienda = None

    for idx, linea in enumerate(lineas):
        if _RE_LINEA_HABLA_CUPON.search(linea):
            continue  # una línea de cupón nunca es la del producto
        for bruto in _RE_URL_EN_VALOR.findall(linea):
            enlace = _normalizar_url_candidata(bruto)
            if not enlace:
                continue
            if clave_producto and _clave_producto_link(enlace) == clave_producto:
                return idx
            if clave_link and _clave_link(enlace) == clave_link:
                return idx
            if primera_tienda is None:
                primera_tienda = idx

    return primera_tienda


def _formatear_monto(monto):
    """Deja el monto como se escribe en Colombia: 150.000.

    Es solo formato, no cambia la cifra: "150000" y "150.000" terminan
    iguales, para no publicar un número que se lea raro.
    """
    digitos = re.sub(r"\D", "", monto or "")
    if not digitos:
        return (monto or "").strip()
    return f"{int(digitos):,}".replace(",", ".")


def extraer_minimo_cupon(texto_original):
    """El mínimo de compra del cupón, SOLO si el canal lo escribe.

    Muchos cupones de MercadoLibre exigen un monto mínimo ("mínimo
    $150.000"). Ese dato lo dice el propio canal en la línea del cupón; si
    no está escrito, se devuelve None y no se muestra nada -- nunca se
    deduce del porcentaje ni se inventa un monto.
    """
    for linea in (texto_original or "").splitlines():
        if not _RE_LINEA_HABLA_CUPON.search(linea):
            continue
        m = _RE_MINIMO_CUPON.search(linea)
        if not m:
            continue
        monto = _formatear_monto(m.group("monto"))
        moneda = (m.group("moneda") or "").strip().lower()
        if moneda == "cop":
            return f"mínimo COP {monto}"
        # Con "$" o sin símbolo, es un monto en pesos: se muestra igual.
        return f"mínimo ${monto}"
    return None


def extraer_link_cupon(texto_original, link_principal=None):
    """El link que el canal trae APARTE del producto para conseguir el cupón.

    Caso real (2026-12-15, canales de MercadoLibre): el mensaje no trae un
    código sino "Activar cupón: https://www.mercadolibre.com.co/ofertas?...".
    Ahí el cupón no se copia: se activa entrando a ese link. Antes ese link
    se tiraba a la basura (extraer_cupon quita las URLs del valor) y la
    oferta salía SIN línea de cupón, como si no hubiera ninguno.

    Devuelve una lista con UN solo link (o vacía). Nunca devuelve el link del
    producto (ese va en su propia línea "⚡ Ver oferta:"), nunca un link de
    OTRO producto del mismo mensaje, y nunca uno que esté demasiado lejos de
    la oferta publicada: el cupón tiene que ser el de esta oferta o no sirve.
    """
    lineas = texto_original.splitlines()
    clave_producto = _clave_producto_link(link_principal)
    clave_link = _clave_link(link_principal) if link_principal else None
    linea_producto = _linea_del_producto(lineas, link_principal)

    candidatos = []  # (distancia en líneas, enlace)
    vistos = set()

    for idx, linea in enumerate(lineas):
        # Solo líneas que realmente hablan de cupón/código: un link suelto en
        # otra parte del mensaje no es un cupón.
        if not _RE_LINEA_HABLA_CUPON.search(linea):
            continue
        for bruto in _RE_URL_EN_VALOR.findall(linea):
            enlace = _normalizar_url_candidata(bruto)
            if not enlace:
                continue
            clave = _clave_link(enlace)
            if clave in vistos:
                continue
            vistos.add(clave)
            # El link del producto no es un cupón (se compara por producto,
            # no por texto: al llegar aquí ya lleva el tag de afiliado).
            if clave_link and clave == clave_link:
                continue
            if clave_producto and _clave_producto_link(enlace) == clave_producto:
                continue
            # Cupón de otro producto del mismo mensaje: se descarta.
            enlace_producto = _clave_producto_link(enlace)
            if enlace_producto and clave_producto and enlace_producto != clave_producto:
                print(f"[INFO] cupón: se ignora un link de otro producto ({enlace})")
                continue
            distancia = abs(idx - linea_producto) if linea_producto is not None else 0
            candidatos.append((distancia, enlace))

    if not candidatos:
        return []

    candidatos.sort(key=lambda par: par[0])
    distancia, elegido = candidatos[0]
    if linea_producto is not None and distancia > _CERCA_CUPON_LINEAS:
        print(f"[INFO] cupón: el link está a {distancia} líneas de la oferta, "
              "se descarta (parece de otro producto)")
        return []
    return [elegido]


def _precio_exacto(link):
    """True si el precio del link es el que se cobra tal cual, sin colchón de
    cambio: MercadoLibre y Éxito son tiendas colombianas con precio en pesos
    (no hay conversión de por medio)."""
    netloc = urlsplit(link).netloc.lower()
    return "mercadolibre." in netloc or "exito.com" in netloc


# Montos que NO son el precio del producto: descuento del cupón ("$30.000
# OFF"), mínimo de compra ("mín. $150.000"), tope ("tope $30.000") o
# "en compras desde $150.000". Antes se tomaba el primero que apareciera y
# una oferta MELI salió publicada con "$30.000" (el descuento) en vez del
# precio real (caso Republicadescuentos, 2026-12-02).
# El "de" opcional cubre "DESCUENTO DE $10.000" (aviso CASITA, 2026-12-10).
_RE_PRECIO_NO_PRODUCTO_ANTES = re.compile(
    r"(?:cup[oó]n|c[oó]digo|m[ií]n(?:imo)?\.?|tope|desde|ahorr[ao]s?|"
    r"descuento|dcto)\s*(?:de\s+)?:?\s*$",
    re.IGNORECASE,
)
# La moneda puede ir entre el monto y la condición: "Obtén $10 USD de
# descuento" (aviso CASITA, 2026-12-10). Sin esto, el monto del cupón se
# tomaba como precio del producto.
_RE_PRECIO_NO_PRODUCTO_DESPUES = re.compile(
    r"^\s*(?:(?:USD|COP|EUR|MXN|GBP|CAD|BRL|PEN)\s*)?"
    r"(?:off\b|de\s+descuento|en\s+compras|de\s+compra|"
    r"m[ií]n\b|tope\b|sobre\s+el\s+total)",
    re.IGNORECASE,
)

# Republicadescuentos publica el precio por unidad sin "$":
#   "81.918 X 1 UNIDAD" / "133.800 X 2 UNIDADES"
# Es el precio real que se cobra en MercadoLibre, no un descuento.
# Solo la línea de UNA unidad: "143.800 X 2 UNIDADES" es el total del combo,
# no el precio que se muestra en la publicación.
_RE_PRECIO_POR_UNIDAD = re.compile(
    r"^\s*(\d{1,3}(?:[.,]\d{3})+)\s*(?:[xX]\s*)?(?:1|una?)\s*unidad(?:es)?\s*$",
    re.MULTILINE | re.IGNORECASE,
)

# La línea COMPLETA es una condición de la promo, no un precio: "Reciba un
# descuento de ... (COP $30.000) sobre una compra mínima...". Sin esto, el
# monto del descuento se publica como precio (caso Davivienda, 2026-12-09).
_RE_PRECIO_NO_PRODUCTO_LINEA = re.compile(
    r"^\W*(?:reciba|obt[eé]n(?:ga)?|descuento|dcto|ahorra|compra\s+m[ií]nima|"
    r"monto\s+m[ií]nimo|valor\s+m[ií]nimo|tope|cup[oó]n|c[oó]digo|"
    r"la\s+oferta\s+ser[aá]\s+v[aá]lida|el\s+pago\s+deber[aá])",
    re.IGNORECASE,
)

# Precio suelto sin "$" en su propia línea ("120.800"), formato de
# Republicadescuentos. Es el último recurso y solo en tiendas COP.
_RE_PRECIO_SUELTO = re.compile(
    r"^\s*(\d{1,3}(?:[.,]\d{3})+)\s*$", re.MULTILINE
)

# Precio TOTAL escrito por el canal. ElPromoHunter (Amazon) manda, además del
# precio base, una de estas líneas con el monto que la persona paga de verdad:
#   "🧾 Precio con IVA: $40.507 COP"
#   "✈️ Total + importación: $1.373.692 COP"
#   "🚚 Total + envío: $531.841 COP"
# Se prefiere ese monto sobre el precio base y se agrega una nota debajo de
# la línea de precio (NOTAS_PRECIO_INCLUIDO) para que quede claro que ya trae
# IVA / importación / envío. Nunca se SUMA nada: el total ya viene del canal.
# OJO con el monto: \d+ (no \d{1,3}) para leer completos los precios enteros
# de 4+ cifras escritos SIN separador de miles, y se acepta el espacio como
# separador (Clubgratis escribe "💰1123 IVA Incluido" y "💰 117 915"). Con
# \d{1,3} se tomaba solo "112" y la RTX 5070 de US$1123 salió publicada en
# ~$397.000 COP (30-dic-2026); "117 915" salía como "$117 COP".
_RE_PRECIO_CON_IVA = re.compile(
    r"(?:precio\s+con\s+iva|precio\s+con\s+impuestos|total\s+con\s+iva|"
    r"total\s+con\s+impuestos|(?:iva|impuestos)\s+incluid[oa]s?\s*:)\s*:?\s*"
    r"([\$💰]\s?\d+(?:[., ]\d{3})*(?:[.,]\d{1,2})?)",
    re.IGNORECASE,
)
_RE_PRECIO_TOTAL = re.compile(
    r"(?:total\s*\+?\s*(?:env[ií]o|importaci[oó]n)|env[ií]o\s+incluido|"
    r"total\s+con\s+env[ií]o)\s*:?\s*"
    r"([\$💰]\s?\d+(?:[., ]\d{3})*(?:[.,]\d{1,2})?)",
    re.IGNORECASE,
)

# Nota que se publica en su propia línea justo debajo de "💸 Precio: ...".
# "Este precio ya incluye ..." responde directo a la duda de si se paga algo
# extra al recibir. Se usa la MISMA palabra que escribió el canal ("IVA" o
# "impuestos") en vez de cambiarla, para no afirmar un impuesto distinto del
# que el canal mencionó.
NOTAS_PRECIO_INCLUIDO = {
    "iva": "🧾 Este precio ya incluye IVA",
    "impuestos": "🧾 Este precio ya incluye impuestos",
    "importacion": "✈️ Este precio ya incluye importación",
    "envio": "🚚 Este precio ya incluye envío",
}


def _match_precio_total(texto_original):
    """Busca el precio TOTAL que escribe el canal. Devuelve (match, tipo) con
    tipo "iva" | "impuestos" | "importacion" | "envio", o (None, None) si no
    hay. "Precio con IVA/impuestos" va primero: es el precio final con
    impuestos. "iva" vs "impuestos" se decide por lo que escribió el canal."""
    if not texto_original:
        return None, None
    m = _RE_PRECIO_CON_IVA.search(texto_original)
    if m:
        etiqueta = _sin_tildes(m.group(0).lower())
        if "impuesto" in etiqueta:
            return m, "impuestos"
        return m, "iva"
    m = _RE_PRECIO_TOTAL.search(texto_original)
    if not m:
        return None, None
    etiqueta = _sin_tildes(m.group(0).lower())
    if "importaci" in etiqueta:
        return m, "importacion"
    if "envio" in etiqueta:
        return m, "envio"
    return m, None


def nota_precio_incluido(texto_original):
    """Línea que explica que el precio mostrado ya incluye IVA, importación o
    envío (según lo que el canal haya escrito). None si no aplica."""
    _, tipo = _match_precio_total(texto_original)
    return NOTAS_PRECIO_INCLUIDO.get(tipo)


def nota_impuestos_por_envio(texto_original):
    """Línea aparte para "IMPUESTOS INCLUIDOS" cuando el original lo menciona
    junto al envío (p.ej. "Envío GRATIS e IMPUESTOS INCLUIDOS") pero NO trae
    un "Precio con IVA/impuestos" ni "Total + importación". Usa la misma nota
    que saldría bajo el precio, con la palabra que escribió el canal (IVA,
    impuestos o importación), o None si no menciona ninguna."""
    norm = _sin_tildes((texto_original or "").lower())
    if re.search(r"\biva\b", norm):
        return NOTAS_PRECIO_INCLUIDO["iva"]
    if re.search(r"\bimportaci[oó]n\b", norm):
        return NOTAS_PRECIO_INCLUIDO["importacion"]
    if re.search(r"\bimpuestos?\b", norm):
        return NOTAS_PRECIO_INCLUIDO["impuestos"]
    return None


def extraer_precio(texto_original, link, sin_colchon=False):
    """
    Busca el primer valor de precio ($XX.XX o similar) en el mensaje original.
    Prioridad para la moneda:
      1. Si el propio mensaje ya trae la moneda escrita junto al precio
         (ej. "$70.249 COP"), se respeta esa -- el canal origen ya la
         convirtió y sabe mejor que nosotros qué moneda es.
      2. Si no la trae, se adivina por el dominio de la tienda (con la
         salvedad de que amazon.com siempre es USD salvo que el texto diga
         lo contrario, como en el caso de arriba).

    sin_colchon=True: se muestra el precio EXACTO de la publicación, sin el
    +3.7% ni el redondeo hacia arriba. Se usa en MercadoLibre (pedido del
    dueño): ahí el precio se cobra tal cual, no hay conversión de por medio.
    """
    # Canales como Reviu marcan el precio con "✅" en vez de "$"
    # ("Por sólo ✅283.900 pesos"). Se cambia SOLO el símbolo (misma
    # longitud, para que los índices que se usan más abajo sigan sirviendo).
    texto_original = texto_original.replace("✅", "$")

    # Si el canal escribe el precio TOTAL con impuestos / importación / envío
    # ("🧾 Precio con IVA: $40.507 COP", "✈️ Total + importación: $879.066 COP",
    # "🚚 Total + envío: $1.331.267 COP"), se prefiere ese sobre el precio
    # base -- si no, se le mostraría a la gente un precio que no es el que van
    # a pagar. OJO: nunca se SUMA nada aquí, el total ya viene del canal
    # (sumar de nuevo sería doble conteo).
    match_envio, _tipo_precio_total = _match_precio_total(texto_original)
    match = match_envio
    if not match:
        # Precio por unidad sin "$" (solo tiendas COP como MELI): se usa
        # antes de buscar montos con símbolo, porque esos suelen ser el
        # cupón o el mínimo de compra, no el precio del producto.
        m_unidad = _RE_PRECIO_POR_UNIDAD.search(texto_original)
        if m_unidad and _precio_exacto(link):
            return _convertir_a_cop("$" + m_unidad.group(1), "COP", sin_colchon=True)
        # Primer monto con símbolo que NO sea cupón/mínimo/tope/descuento.
        # \d+ (no \d{1,3}) para no cortar precios enteros de 4+ cifras sin
        # separador de miles: "💰1123" (Clubgratis) se leía como "💰112".
        # El espacio también cuenta como separador de miles ("💰 117 915").
        for candidato in re.finditer(
            r"[\$💰]\s?\d+(?:[., ]\d{3})*(?:[.,]\d{1,2})?", texto_original
        ):
            # Si la línea entera es una condición de la promo ("Reciba un
            # descuento ... (COP $30.000) sobre una compra mínima..."), el
            # monto no es el precio del producto.
            ini = texto_original.rfind("\n", 0, candidato.start()) + 1
            fin = texto_original.find("\n", candidato.end())
            linea = texto_original[ini:fin if fin != -1 else len(texto_original)]
            if _RE_PRECIO_NO_PRODUCTO_LINEA.search(linea):
                continue
            antes = texto_original[max(0, candidato.start() - 40):candidato.start()]
            despues = texto_original[candidato.end():candidato.end() + 40]
            if _RE_PRECIO_NO_PRODUCTO_ANTES.search(antes):
                continue
            if _RE_PRECIO_NO_PRODUCTO_DESPUES.match(despues):
                continue
            match = candidato
            break
        # Último recurso: precio suelto sin "$" en su propia línea
        # ("120.800"). Solo tiendas COP.
        if not match:
            m_suelto = _RE_PRECIO_SUELTO.search(texto_original)
            if m_suelto and _precio_exacto(link):
                return _convertir_a_cop("$" + m_suelto.group(1), "COP", sin_colchon=True)
    if not match:
        return None

    # Cuando matcheó "Total + envío", el precio real está en el grupo 1
    # (el match completo incluye la etiqueta "Total + envío:", que no es
    # parte del precio); si no, el match ya ES el precio.
    texto_precio = match.group(1) if match_envio else match.group(0)
    fin_precio = match.end(1) if match_envio else match.end()

    # Se normaliza siempre a "$" para mostrar consistente, sin importar si
    # el canal usó "$" o "💰" (ej. Clubgratis) -- el resto del sistema
    # (badge de imagen, Oferta Radar) espera el símbolo "$".
    precio = "$" + re.sub(r"^[\$💰]\s?", "", texto_precio).strip()

    # ¿El texto ya trae la moneda pegada justo después del precio?
    resto = texto_original[fin_precio:fin_precio + 6]
    moneda_explicita = re.match(r"\s*(COP|USD|MXN|JPY|PEN|ARS|CLP|CAD|GBP)\b", resto)

    def convertir(valor, moneda):
        return _convertir_a_cop(valor, moneda, sin_colchon=sin_colchon)

    if moneda_explicita:
        return convertir(precio, moneda_explicita.group(1))

    if sin_colchon:
        # MercadoLibre Colombia siempre cobra en COP: si el texto no dijo la
        # moneda, se muestra en COP igual (y sin colchón), en vez de dejarla
        # sin etiqueta.
        return convertir(precio, "COP")

    # Formato COP sin la palabra "COP": punto de miles y NUNCA decimales
    # ("$ 42.988" = 42.988 pesos colombianos). Esto gana sobre la moneda
    # del dominio: ofertU manda a amazon.com pero sus precios ya están en
    # COP, y adivinarlos como USD los multiplicaría por ~4.000.
    if re.match(r"^\$\d{1,3}(?:\.\d{3})+$", precio):
        return convertir(precio, "COP")

    netloc = urlsplit(link).netloc

    if netloc.endswith("amazon.com"):
        return convertir(precio, "USD")
    if netloc.endswith("amazon.com.mx"):
        return convertir(precio, "MXN")
    if netloc.endswith("amazon.co.jp"):
        return convertir(precio, "JPY")
    if netloc.endswith("amazon.ca"):
        return convertir(precio, "CAD")
    if netloc.endswith("amazon.co.uk"):
        return convertir(precio, "GBP")
    # Otros dominios (o cuando el canal ya vende en pesos colombianos):
    # se deja el símbolo tal cual, sin adivinar la moneda.
    return precio


_RE_PRECIO_ORIGINAL = re.compile(
    # "💸 Precio: $46.624 COP (original $130.909 COP)" (ElPromoHunter)
    # "Antes: $129.900" / "Precio de lista: $129.900" / "~~$129.900~~"
    r"(?:\(\s*original|(?:precio\s+de\s+lista|precio\s+normal|precio\s+anterior|"
    r"antes(?:\s+costaba)?)\s*:?|~~)\s*[\$💰]?\s?"
    r"(\d+(?:[., ]\d{3})*(?:[.,]\d{1,2})?)",
    re.IGNORECASE,
)


_RE_PORCENTAJE_DESCUENTO = re.compile(r"(\d{1,2})\s*%\s*(?:off|de\s+descuento)", re.IGNORECASE)


def _precio_original_desde_porcentaje(texto_original, link):
    """Cuando el canal no escribe el precio tachado pero sí el porcentaje
    ("¡67% Off!"), se reconstruye: original = precio / (1 - %/100). Es
    aproximado (Amazon redondea el %), así que solo se usa con 20% o más,
    donde el error es de 1-2%, y nunca si queda por debajo del precio."""
    m = _RE_PORCENTAJE_DESCUENTO.search(texto_original)
    if not m:
        return None
    porcentaje = int(m.group(1))
    if porcentaje < 20 or porcentaje >= 100:
        return None

    precio_texto = extraer_precio(texto_original, link)
    if not precio_texto or "COP" not in precio_texto:
        return None
    precio_cop = int(re.sub(r"[^\d]", "", precio_texto.split(" COP")[0]))
    if not precio_cop:
        return None

    original = math.ceil((precio_cop / (1 - porcentaje / 100)) / 100) * 100
    return int(original) if original > precio_cop else None


def extraer_precio_original(texto_original, link, solo_escrito=False):
    """Precio de lista ("tachado") de la oferta, convertido a COP.
    Primero busca el valor escrito por el canal; si no está, lo reconstruye
    desde el "% Off" (solo 20% o más). Devuelve un entero o None -- nunca
    inventa un tachado que no se pueda sustentar.

    solo_escrito=True: no reconstruye nada desde el "% Off". Se usa para
    MOSTRAR el "antes" en el mensaje (pedido del dueño): ahí solo va el
    precio anterior que la fuente trae escrito de verdad."""
    if not texto_original:
        return None
    # El segundo argumento puede venir como link suelto o como el mensaje
    # completo ya reescrito; en ese caso se saca el link de adentro.
    link = (link or "").strip()
    if not re.fullmatch(r"https?://\S+", link):
        m_link = re.search(r"https?://\S+", link)
        link = m_link.group(0) if m_link else ""
    texto = texto_original.replace("✅", "$")
    m = _RE_PRECIO_ORIGINAL.search(texto)
    if not m:
        if solo_escrito:
            return None
        return _precio_original_desde_porcentaje(texto, link)

    valor = "$" + re.sub(r"^[\$💰]\s?", "", m.group(1)).strip()
    resto = texto[m.end():m.end() + 6]
    moneda = re.match(r"\s*(COP|USD|MXN|JPY|PEN|ARS|CLP|CAD|GBP)\b", resto)
    # MercadoLibre y Éxito no convierten moneda: el precio tachado también
    # debe mostrarse exacto, sin el colchón del 3.7% que se usa en Amazon.
    es_cop_exacto = _precio_exacto(link)

    if moneda:
        texto_cop = _convertir_a_cop(valor, moneda.group(1), sin_colchon=es_cop_exacto)
    elif re.match(r"^\$\d{1,3}(?:\.\d{3})+$", valor):
        # Formato COP sin la palabra "COP" ("$130.909" = 130.909 pesos)
        texto_cop = _convertir_a_cop(valor, "COP", sin_colchon=es_cop_exacto)
    elif urlsplit(link).netloc.endswith("amazon.com"):
        texto_cop = _convertir_a_cop(valor, "USD")
    else:
        texto_cop = _convertir_a_cop(valor, "COP", sin_colchon=es_cop_exacto)

    if "COP" not in texto_cop:
        return None  # no se pudo convertir: mejor no mandar precio que mandarlo mal
    try:
        return int(re.sub(r"[^\d]", "", texto_cop.split(" COP")[0]))
    except ValueError:
        return None


def _precio_mostrado_a_entero(precio_texto):
    """'~$79.100 COP' -> 79100. None si no hay cifras."""
    if not precio_texto:
        return None
    base = precio_texto.split(" COP")[0]
    digitos = re.sub(r"[^\d]", "", base)
    if not digitos:
        return None
    try:
        return int(digitos)
    except ValueError:
        return None


def _precio_anterior_para_mostrar(texto_original, link, precio_mostrado):
    """Texto del precio "antes" para pegar en la línea de precio:
    "$79.100 COP (antes $198.999 COP)".

    Reglas (pedido del dueño):
      - Solo Amazon: es el único caso donde el dato viene escrito y el motor
        de cupones no puede saber nada mejor.
      - SOLO si el "antes" viene ESCRITO en el texto del canal (nada de
        reconstruirlo desde el "% Off": ese número es aproximado).
      - Solo si es más caro que el precio mostrado (si no, no es descuento).
    Devuelve None cuando no hay nada confiable que mostrar."""
    anterior = extraer_precio_original(texto_original or "", link, solo_escrito=True)
    if not anterior:
        return None
    actual = _precio_mostrado_a_entero(precio_mostrado)
    if not actual or anterior <= actual:
        return None
    return f"(antes ${anterior:,} COP)".replace(",", ".")


_TASA_CACHE = {}  # {"USD": (valor, timestamp), "MXN": (...), ...}
MARGEN_SEGURIDAD_CAMBIO = 1.037  # +3.7% de colchón: Amazon/tu banco suelen
# cobrar un poco más que la tasa de mercado al convertir -- mejor mostrar
# un poco más caro que sorprender con un cobro mayor al mostrado.


def _obtener_tasa_a_cop(moneda):
    """Tasa de cambio a COP, se guarda en memoria y se reusa por 24h para
    no pedirla de nuevo en cada oferta."""
    cache = _TASA_CACHE.get(moneda)
    if cache and (time.time() - cache[1]) < 24 * 3600:
        return cache[0]
    try:
        resp = requests.get(f"https://open.er-api.com/v6/latest/{moneda}", timeout=10).json()
        tasa = resp["rates"]["COP"]
        _TASA_CACHE[moneda] = (tasa, time.time())
        return tasa
    except Exception as e:
        print(f"[WARN] No se pudo obtener la tasa de cambio {moneda}/COP: {e}")
        return None


def _convertir_a_cop(precio_texto, moneda, sin_colchon=False):
    """Convierte cualquier precio a COP -- nunca se muestra USD/MXN/JPY en
    ningún lado. Aplica un colchón de seguridad y redondea hacia ARRIBA,
    a la centena, para no mostrar menos de lo que realmente se cobra.

    sin_colchon=True (MercadoLibre y Éxito): el precio se muestra EXACTO, tal
    como aparece en la publicación -- sin +3.7%, sin redondeo y sin el "~" de
    aproximado. Ahí no hay conversión de moneda, es el precio que se cobra."""
    if moneda == "COP":
        # Ya viene en COP, pero igual se le aplica el mismo colchón del
        # 3.7% y el redondeo hacia arriba (Amazon/el banco igual cobran
        # de más al procesar el pago, sea cual sea la moneda de origen).
        # El "." o "," en precios COP casi siempre es separador de miles
        # (ej. "$159.895"), no decimal -- solo se trata como decimal si el
        # último grupo tiene 1-2 dígitos (ej. "$70.24").
        partes = re.split(r"[.,]", re.sub(r"[^\d.,]", "", precio_texto))
        try:
            if len(partes) > 1 and len(partes[-1]) in (1, 2):
                numero = float(f"{''.join(partes[:-1])}.{partes[-1]}")
            else:
                numero = float("".join(partes))
        except (ValueError, TypeError):
            return f"{precio_texto} COP"
        if sin_colchon:
            return "$" + f"{numero:,.0f}".replace(",", ".") + " COP"
        cop = numero * MARGEN_SEGURIDAD_CAMBIO
        cop_redondeado = math.ceil(cop / 100) * 100
        formateado = f"{cop_redondeado:,}".replace(",", ".")
        return f"~${formateado} COP"

    tasa = _obtener_tasa_a_cop(moneda)
    if not tasa:
        return f"{precio_texto} {moneda}"  # no se pudo convertir -- mejor esto que mostrar mal

    try:
        numero = float(re.sub(r"[^\d.]", "", precio_texto))
        cop = numero * tasa * MARGEN_SEGURIDAD_CAMBIO
        cop_redondeado = math.ceil(cop / 100) * 100
        formateado = f"{cop_redondeado:,}".replace(",", ".")
        return f"~${formateado} COP"
    except (ValueError, TypeError):
        return f"{precio_texto} {moneda}"


def extraer_badges(texto_original):
    """
    Detecta el estado de envío y otras etiquetas mencionadas en el texto
    ORIGINAL del canal (no se verifica con Amazon en vivo, solo se refleja
    lo que el canal ya escribió).

    El envío es UNA sola etiqueta -- son situaciones que se excluyen entre
    sí (no puede requerir casillero Y tener envío gratis directo a la vez).
    Aparte, "Oferta Relámpago" sí puede sumarse junto con cualquier tipo de
    envío, porque son cosas independientes.

    Las insignias de envío ya no dicen "e IMPUESTOS INCLUIDOS": si el
    original menciona impuestos/IVA/importación junto al envío, esa nota va
    en su propia línea debajo del precio (ver nota_impuestos_por_envio en
    reescribir_texto).
    """
    badges = []
    texto_normalizado = _sin_tildes(texto_original.lower())
    # "¡Oferta Prime!", "¡Oferta exclusiva para Prime!", "solo para Prime":
    # el canal está diciendo que el PRECIO es de Prime. Es un dato distinto
    # del envío (ver BADGE_PRIME_EXCLUSIVA en badges.py).
    oferta_prime = bool(re.search(
        r"(?:oferta|exclusiv[ao]s?|solo)\s+(?:para\s+)?(?:miembros\s+)?prime\b",
        texto_normalizado,
    ))

    if re.search(r"\bcasillero(s)?\b", texto_normalizado):
        badges.append(BADGE_ENVIO_CASILLERO)
    elif re.search(r"envio\s+(?:gratis\s+)?(?:con\s+)?prime\b", texto_normalizado):
        # ofertU escribe "🚚 ¡Envío Prime!" sin la palabra "gratis" -- es el
        # mismo envío gratis por Prime, así que se etiqueta igual (y con eso
        # también se anexa la línea de la prueba gratis de Prime).
        badges.append(BADGE_ENVIO_PRIME)
    elif re.search(r"envio\s*gratis|free\s*shipping|envio\s*gratuito", texto_normalizado):
        # "con Prime" solo si Prime aparece pegado a la mención de envío
        # gratis -- si "Prime" aparece en otra parte del texto por otro
        # motivo, no lo contamos como envío gratis POR Prime. También cuenta
        # cuando el canal encabeza con "¡Oferta Prime!" y luego dice "envío
        # gratis" (el saludo queda lejos y antes no se reconocía).
        con_prime = oferta_prime or re.search(
            r"envio\s*gratis.{0,15}prime|prime.{0,15}envio\s*gratis", texto_normalizado
        )
        elegible = re.search(
            r"elegible|puede\s*calificar|al\s*superar|minimo\s*de\s*compra|pedidos?\s*superiores?",
            texto_normalizado,
        )
        if con_prime:
            badges.append(BADGE_ENVIO_PRIME)
        elif elegible:
            badges.append(BADGE_ENVIO_ELEGIBLE)
        else:
            badges.append(BADGE_ENVIO_GRATIS)

    # Oferta de Prime SIN ninguna mención de envío: no se puede afirmar
    # "envío gratis" (sería inventar), pero sí avisar que el precio es solo
    # para miembros Prime.
    if oferta_prime and BADGE_ENVIO_PRIME not in badges and BADGE_ENVIO_CASILLERO not in badges:
        badges.append(BADGE_PRIME_EXCLUSIVA)

    if re.search(r"oferta\s*rel[aá]mpago|lightning\s*deal", texto_normalizado):
        badges.append(BADGE_RELAMPAGO)

    return badges


def menciona_prime(texto_original):
    """True si el canal menciona 'Prime' en cualquier parte del texto --
    se usa aparte para decidir si se anexa el link de prueba gratis de
    Prime, sin importar si el envío gratis quedó etiquetado como 'con
    Prime' o si Prime se mencionó por otro motivo."""
    return bool(re.search(r"\bprime\b", _sin_tildes(texto_original.lower())))


def requiere_casillero(texto_original):
    """True si el canal menciona 'casillero' -- el producto no envía
    directo a Colombia y necesita un servicio de casillero (reenvío desde
    EE.UU.). Estas ofertas siempre van a revisión manual, nunca auto."""
    return bool(re.search(r"\bcasillero(s)?\b", _sin_tildes(texto_original.lower())))

    porcentaje = round((1 - ahora / antes) * 100)
    if porcentaje <= 0:
        return None
    return f"{porcentaje}%"


def extraer_calificacion(texto_original):
    """Busca un patrón tipo '4.5 (3.962)' -- calificación + número de reseñas."""
    match = re.search(r"(\d(?:[.,]\d)?)\s*\(([\d.,]+)\)", texto_original)
    if match:
        return f"{match.group(1)} ({match.group(2)})"
    return None


def _extraer_titulo(texto_original):
    """Saca el nombre del producto SIN IA siempre que se pueda: los canales
    ya lo traen ordenado, así que la línea del producto (o la que sigue al
    precio) se usa directo. La IA queda SOLO de respaldo cuando el mensaje
    no trae ninguna de esas dos señales -- eso elimina casi todas las
    llamadas, la espera entre llamadas y los 429 de Groq."""
    canal = _titulo_del_canal(texto_original)
    if canal:
        return canal

    prompt = (
        "Extrae ÚNICAMENTE el nombre real del producto de este mensaje de "
        "oferta de Telegram, en español, máximo 14 palabras. "
        "IMPORTANTE - orden: la PRIMERA PALABRA debe ser el TIPO de "
        "producto (ej. Reloj, Cámara, Tablet, Audífonos), NUNCA la marca "
        "ni la palabra \"Producto\". Ejemplo correcto: \"Reloj inteligente "
        "HUAKUA con llamada Bluetooth\". Ejemplo incorrecto: \"HUAKUA Reloj "
        "inteligente...\" o \"Producto Reloj...\". Después del tipo, agrega "
        "marca, modelo y la característica principal si el mensaje la "
        "menciona (capacidad, tamaño, color).\n"
        "NUNCA incluyas: el nombre de la tienda (Amazon, Temu, etc.), "
        "textos promocionales o de badge (\"Oferta Relámpago\", \"Envío "
        "GRATIS\", \"Elegible para...\", porcentajes de descuento, precios), "
        "ni comillas. Si el mensaje no tiene un nombre de producto real "
        "identificable, responde exactamente: NINGUNO\n"
        "Responde ÚNICAMENTE con el nombre del producto (o NINGUNO), sin "
        "texto adicional.\n\n"
        f"Mensaje original:\n{texto_original}"
    )
    resultado = None
    if GROQ_API_KEY and not _GROQ_BLOQUEADO:
        resultado = _llamar_groq(prompt)
        if not _GROQ_BLOQUEADO:
            time.sleep(0.8)  # respiro entre llamadas para no pegarle al límite por minuto
    if not resultado and ANTHROPIC_API_KEY:
        resultado = _llamar_anthropic(prompt)
    if resultado:
        resultado = resultado.strip().strip('"').strip("'").split("\n")[0]
        if resultado.strip().upper() == "NINGUNO":
            resultado = None
    if resultado:
        # La tienda nunca debe ir en el nombre del producto -- se quita si
        # la IA la agregó pegada al inicio o al final (con o sin espacio).
        resultado = re.sub(r"^\s*amazon\.?\s*", "", resultado, flags=re.IGNORECASE)
        resultado = re.sub(r"\s*amazon\.?\s*$", "", resultado, flags=re.IGNORECASE).strip()
        # Quita "Producto" pegado al inicio, por si la IA lo agregó igual.
        resultado = re.sub(r"^\s*producto\s*:?\s*", "", resultado, flags=re.IGNORECASE).strip()
    if resultado and _es_titulo_basura(resultado):
        # La IA devolvió una etiqueta/badge de la oferta ("Oferta
        # Relámpago", "60% Off... Elegible para ENVÍO GRATIS"...) en vez
        # del nombre real del producto -- se descarta y se cae al
        # respaldo sin IA, que sí sabe saltarse esas mismas líneas.
        resultado = None
    if not resultado:
        # Las dos IAs fallaron (o devolvieron basura) -- en vez de
        # descartar la oferta por completo, se arma un título básico del
        # texto original sin IA, para no perder ofertas por un problema
        # técnico puntual cuando el mensaje sí traía buena información.
        resultado = _titulo_de_respaldo(texto_original)
    return resultado


# Etiquetas/badges/texto promocional típico de estos canales que NO es el
# nombre del producto -- se busca como fragmento en cualquier parte del
# texto (no solo si es la cadena completa), porque suelen venir mezclados
# con precios y porcentajes ("60% Off 11.98 Elegible para ENVÍO GRATIS").
_RE_TITULO_BASURA = re.compile(
    r"oferta\s*rel[aá]mpago|oferta\s*imperdible|env[ií]o\s*gratis|"
    r"env[ií]o\s+incluido|env[ií]o\s+de\s+\d|impuestos\s+incluidos|"
    r"requiere\s+prime|regalad|m[aá]s\s*vendido|oferta\s*flash|"
    r"precio\s*m[ií]nimo\s*hist[oó]rico|"
    r"elegible\s*para|\d+\s*%\s*off|off\s*\d|^\s*\d+\s*%|"
    # Anuncios de cupones (no son un producto): "HOLAVECI: $30.000 OFF en
    # compras desde $150.000", "compra mínima", "exclusivo para cuentas
    # nuevas/suscriptores". Caso real 2026-12-02: ese texto terminó como
    # título de un cargador Xiaomi.
    r"\b\d{1,3}(?:[.,]\d{3})*\s*(?:%|por\s*ciento)?\s*off\b|"
    r"off\s+en\s+compras|en\s+compras\s+desde|compra\s+m[ií]nima|"
    r"exclusiv[ao]\s+para\s+(?:cuentas|suscriptores|casillero)|"
    # Líneas de descuento/cupón del canal (NO son el producto). Caso real
    # 2026-12-04: "📦 Producto: - Descuento máximo 20.000" (un cargador de
    # MercadoLibre) se publicó con ese texto como nombre del producto.
    r"\bdescuentos?\b|\bdcto\b|\bahorras?\b|\brebajas?\b|"
    # Instrucción de cupón con monto en dólares ("aplicar cupón 70 dólares"):
    # no es un producto. Caso real 2026-12-08 (B0H1DQ3QH5): ese texto salió
    # publicado como "📦 Producto: aplicar cupón 70 dólares".
    r"aplic(?:a|ar|as|ando)\s+(?:el\s+|la\s+|tu\s+|este\s+|esta\s+)?cup[oó]n|"
    # Condiciones legales de la promoción (no son el producto). Caso real
    # 2026-12-09: "La oferta será válida desde las 00:00 horas del trece (13)
    # de octubre... hasta el 31 de diciembre..." salió como título de un
    # estante de MercadoLibre.
    r"la\s+oferta\s+ser[aá]\s+v[aá]lida|v[aá]lid[ao]\s+(?:desde|hasta)\b|"
    r"horas\s+del\b|el\s+pago\s+deber[aá]|reciba\s+un\s+descuento|"
    r"t[eé]rminos\s+y\s+condiciones|promoci[oó]n\s+v[aá]lida|"
    r"aplica\s+(?:desde|hasta)\b|vigencia\s+de\s+la\s+oferta|"
    r"nuevos\s+cupones|cupones?\s+(?:de\s+)?mercado\s*libre|"
    r"llegaron\s+nuevos\s+descuentos|aprovecha(?:r)?\s+(?:antes|estos|para)\b|"
    r"corre\s+a\s+probarlos|comparte\s+esta\s+publicaci[oó]n|"
    # Plantilla del precio ("✳Por solo✳ USD$28.80"): si la línea NO empieza
    # con '#' (el guard de abajo solo cubre ese caso), el texto de ANTES del
    # precio se colaba como nombre del producto. Caso real 2026-12-05:
    # "📦 Producto: Figuras Por solo USD" y "📦 Producto: Juguete Por solo
    # USD" -- el nombre real venía en la línea de abajo.
    r"por\s+s[oó]lo\b|"
    # Un monto suelto en dólares tampoco es un producto ("70 dólares",
    # "$70 dólares"): suele ser el resto de la instrucción de cupón. Se exige
    # que TODA la cadena sea el monto, para no tumbar títulos como
    # "Billete de 2 dólares".
    r"^\W*(?:US\$|\$|USD)?\s*\d[\d.,]*\s*(?:USD|d[oó]lares?)\W*$",
    re.IGNORECASE,
)


# Resto de plantilla de precio con la moneda suelta al final ("Figuras
# USD", "Calzado COP"): nunca es el nombre de un producto, siempre es lo
# que quedó de la línea de "Por solo USD$28.80" al cortar en el precio.
_RE_TITULO_MONEDA_FINAL = re.compile(
    r"\b(?:USD|EUR|COP|MXN|GBP|CAD|BRL|PEN)\s*$", re.IGNORECASE
)


# Saludos con los que a veces ABRE el mensaje del canal. Caso real
# (2026-11-18): ReviuDescuentos puso "🔥Buenos días para todos🔥" entre la
# línea del precio y el nombre del producto, y ese saludo terminó publicado
# como título ("📦 Producto: Buenos días para todos"). Se detecta anclado al
# inicio para no tumbar títulos reales que solo mencionen la palabra.
_RE_SALUDO = re.compile(
    r"^\W*(?:"
    r"buen[oa]s?\s+(?:d[ií]as?|tardes|noches)\b"
    r"|hola\b\s*(?:[,!¡.]|a\s+todos|amig|gente|familia)"
    r"|saludos\b"
    r"|feliz(?:es)?\s+(?:d[ií]a|tarde|noche|semana|fiestas)\b"
    r"|bendiciones\b"
    r"|buen\s+fin\s+de\s+semana\b"
    r")",
    re.IGNORECASE,
)


# Titulares de aviso/cupón que NO son el nombre de un producto. Caso real
# 2026-12-10 (B0GWHMLV1W): "Mañana 10 de Diciembre vuelve CASITA" se publicó
# como producto y con el precio del cupón. La fecha al principio es a
# propósito: así no tumba títulos como "Vuelve a casa" ni "Regresa el set
# de sábanas", que sí podrían ser el nombre de un producto.
_RE_TITULO_ANUNCIO = re.compile(
    r"^\W*(?:hoy|mañana)\b[^\n]{0,50}\b(?:vuelve|regresa|se\s+viene)\b"
    r"|^\W*(?:este|esta|el|la)\s+(?:pr[oó]ximo\s+)?\d{1,2}\s+de\s+\w+"
    r"[^\n]{0,40}\b(?:vuelve|regresa|se\s+viene)\b"
    r"|\b(?:muy\s+pronto|pr[oó]ximamente|no\s+te\s+lo\s+pierdas|"
    r"[uú]ltimas\s+horas)\b",
    re.IGNORECASE | re.MULTILINE,
)


def _es_titulo_basura(texto):
    limpio = texto.strip()
    return (
        bool(_RE_TITULO_BASURA.search(limpio))
        or bool(_RE_SALUDO.match(limpio))
        or bool(_RE_TITULO_MONEDA_FINAL.search(limpio))
        or bool(_RE_TITULO_ANUNCIO.search(limpio))
    )


# Señales de un aviso de cupón/promo (no de un producto). Se usa para
# descartarlo y contarlo; no bloquea productos que traen su propio cupón
# ("Cupón: NATILLA").
_RE_AVISO_CUPON = re.compile(
    r"c[oó]digo\s+promocional|"
    r"descuento\s+de\s+\$?\s*\d+(?:[.,]\d+)?\s*(?:USD|d[oó]lares)|"
    r"\$\s*\d+(?:[.,]\d+)?\s*(?:USD|d[oó]lares)\s+de\s+descuento|"
    r"rediman\s+su\s+cup[oó]n|"
    r"cupones?\s+(?:de\s+)?mercado\s*libre|"
    r"en\s+compras\s+desde\s+\$?\s*\d+\s*(?:USD|d[oó]lares)",
    re.IGNORECASE,
)


def _es_aviso(texto):
    """True si el mensaje es un aviso de cupón/promo, no una oferta de
    producto. En `preparar_oferta` se usa para descartarlo y contarlo; no
    bloquea productos que traen su propio cupón ("Cupón: NATILLA")."""
    return bool(_RE_AVISO_CUPON.search(texto) or _RE_TITULO_ANUNCIO.search(texto))


# Líneas que son campos o llamados del canal (cupón, precio, "ir a", link
# de compra, avisos...), NUNCA el nombre del producto. Se comprueban sobre
# la línea EN BRUTO (con sus emojis), porque al quitar los emojis frases
# como "⚠️ La oferta puede expirar..." quedarían sin su marca visible.
_RE_LINEA_ETIQUETA = re.compile(
    r"^(?:\W)*"
    r"(?:cup[oó]n|c[oó]digo|code|calificaci[oó]n|precio|aportes|ir\s+a|"
    r"compra(?:r)?(?:\s+aqu[ií])?|ver\s+oferta|enlace|"
    # Instrucción de pago del aviso ("💳 Paga con tus tarjetas de crédito:"):
    # es un campo del anuncio, nunca el nombre de un producto. Caso real
    # 2026-12-10 (aviso CASITA).
    r"paga(?:r)?\s+con\b|"
    # Instrucciones de cupón de Clubgratis: "Agrega 3 al carrito",
    # "Agregas 2 unidades", "Agregar algún Producto para completar los 60
    # dólares". No son el nombre del producto; el nombre viene en la línea
    # siguiente. Antes se publicaba "Producto: Agrega dos al carrito".
    r"agreg(?:a|as|ar)\b|"
    # Aviso de casillero (ofertU: "🚚 ¡Oferta exclusiva para casillero!🇺🇸"):
    # es una condición de envío, nunca el nombre del producto.
    r"(?:oferta\s+)?exclusiv[ao]\s+para\s+casillero\b|"
    # Misma familia, con el verbo "aplicar": "aplicar cupón 70 dólares" /
    # "Aplicar el cupón antes de pagar". Caso real 2026-12-08 (B0H1DQ3QH5).
    # Y con "activar", que es como lo escribe ReviuDescuentos:
    # "Activar cupón (mínimo de compra: 150000): <link>". Sin esto, esa línea
    # (la más larga del mensaje) se publicaba como nombre del producto.
    r"aplic(?:a|as|ar|ando)\b|activ(?:a|as|ar|ando)\b|"
    r"m[ií]nim[oa]\b|pille\s+este\s+combo|"
    # Línea de descuento/cupón del canal ("- Descuento máximo 20.000",
    # "Dcto. 20%", "Ahorra hasta 30.000"): es texto promocional, nunca el
    # nombre del producto (caso real 2026-12-04, cargador de MercadoLibre).
    r"descuentos?\b|dcto\b|ahorras?\b|rebajas?\b|"
    # Precio con cupón pegado (Clubgratis: "40.27 con bancolblack"): es la
    # línea del precio, no el nombre del producto.
    r"\d+(?:[.,]\d+)?\s+(?:con|por)\s+\w+|"
    r"la\s+oferta\s+puede|oferta\s+puede\s+expirar|unete|únete|"
    # Condiciones legales (vigencia, medio de pago, descuento): no son el
    # producto. Caso real 2026-12-09 (estante MCO26446015).
    r"la\s+oferta\s+ser[aá]\s+v[aá]lida|v[aá]lid[ao]\s+(?:desde|hasta)\b|"
    r"el\s+pago\s+deber[aá]|reciba\s+un\s+descuento|"
    r"t[eé]rminos\s+y\s+condiciones|"
    # Líneas de envío (ofertU: "🚚 ¡Envío Prime!", "🚚 ¡Elegible para envío
    # gratis!") -- son estado del envío, nunca el nombre del producto.
    r"env[ií]o\s+(?:prime|gratis|gratuito|incluido)|elegible\s+para|"
    # "Por sólo $14.99" (ReviuDescuentos): la frase es la entrada al precio,
    # no el nombre del producto.
    r"por\s+s[oó]lo)\b",
    re.IGNORECASE,
)


def _es_linea_etiqueta(texto):
    return bool(_RE_LINEA_ETIQUETA.match(texto.strip()))


def _limpiar_candidata(texto_bruto):
    """Normaliza una línea candidata a título. Devuelve None si no sirve
    (etiqueta/campo del canal, código de cupón suelto, muy corta o texto
    promocional)."""
    if _es_linea_etiqueta(texto_bruto):
        return None
    limpia = html.unescape(re.sub(r"https?://\S+", "", texto_bruto)).strip()
    limpia = re.sub(r"[^\w\sÁÉÍÓÚáéíóúÑñ.,%()'\u2019+/–—-]", "", limpia).strip()
    limpia = re.sub(r"\s+", " ", limpia)
    # ofertU pega el aviso al final del nombre en la MISMA línea:
    # "Juego de funda de edredón Queen ... azul cielo - ¡Oferta Relámpago!".
    # Se quita el aviso para quedarse con el producto (antes la línea entera
    # se descartaba por "basura" y la oferta se caía por "sin título").
    limpia = re.sub(
        r"\s*[-–—|]\s*¡?\s*oferta\s*rel[aá]mpago\s*!?\s*$", "", limpia, flags=re.IGNORECASE
    ).strip()
    # La revisión de basura va ANTES de quitar el "Oferta"/"Producto" del
    # principio: "🔥¡Oferta Imperdible!🔥📦AMAZON" quedaba como
    # "ImperdibleAMAZON" y ya no coincidía con "oferta imperdible".
    if len(limpia) < 8 or _es_titulo_basura(limpia):
        return None
    limpia = re.sub(r"^\s*(?:producto|oferta)\s*:?\s*", "", limpia, flags=re.IGNORECASE).strip()
    if len(limpia) < 8 or _es_titulo_basura(limpia):
        return None
    # Palabra única TODO EN MAYÚSCULAS = código/canal ("BANCOLMARTES"),
    # no el nombre de un producto -- un nombre real tiene espacios o
    # mayúsculas y minúsculas mezcladas.
    if " " not in limpia and limpia.isupper():
        return None
    # Instrucción de cupón suelta (Clubgratis: "3 unidades", "3 cupones"):
    # no es el producto, aunque no traiga el "Agrega" delante.
    if re.match(r"^\d+\s+(?:unidades?|cupones?)$", limpia, re.IGNORECASE):
        return None
    # Los canales traen títulos algo largos (p.ej. televisores): se respeta
    # casi todo (160) y solo se corta en palabra para no dejar el final a
    # media palabra.
    return _truncar_en_palabra(limpia, 160)


def _titulo_del_canal(texto_original):
    """Título sin IA: los canales ya traen el producto ordenado.
    1) Línea '📦 Producto: ...' (ElPromoHunter, Clubgratis).
    2) La línea de texto real que sigue a la del precio (ReviuDescuentos:
       'Por sólo ✅$14.99' -> nombre del producto).
    Devuelve None si ninguna de las dos señales existe, para que recién
    ahí se use la IA como respaldo."""
    lineas = [l.strip() for l in texto_original.splitlines()]

    for linea in lineas:
        match = re.match(r"^(?:📦\s*)?producto\s*:\s*(.+)$", linea, re.IGNORECASE)
        if match:
            candidata = _limpiar_candidata(match.group(1))
            if candidata:
                return candidata

    for i, linea in enumerate(lineas):
        if not _es_linea_precio(linea):
            continue
        # Algunos canales pegan el título y el precio en la MISMA línea
        # (ofertU: "Bomba de aire ... 3600 mAh 5C💲 $ 42.988💰"). Se prueba
        # primero lo que va antes del precio; si no alcanza a ser título
        # (p. ej. "Por sólo ✅$14.99", que deja solo "Por sólo"), se sigue
        # con las líneas de abajo como siempre.
        m_precio = re.search(r"[💰💲$]\s?\d", linea)
        # DescuentosTech encabeza con hashtag + precio en la MISMA línea
        # ("#Monitor ✨Por solo✨ USD$161✅"): lo de antes del precio es la
        # etiqueta y el "Por solo", no el nombre. Ahí se baja a la línea del
        # producto en vez de devolver "Monitor Por solo USD".
        if m_precio and not linea.lstrip().startswith("#"):
            candidata = _limpiar_candidata(linea[:m_precio.start()])
            if candidata:
                return candidata
        # Se miran las 5 líneas siguientes por si entre el precio y el
        # nombre se coló una línea de badge/cupón/link (se salta, no corta).
        for siguiente in lineas[i + 1:i + 6]:
            if not siguiente or siguiente.startswith("#"):
                continue
            candidata = _limpiar_candidata(siguiente)
            if candidata:
                return candidata
        # Algunos canales (ofertu) ponen el nombre ARRIBA del precio:
        #   "Falda de árbol de Navidad blanca de 60 pulgadas"
        #   "💲 $ 69.408💰"
        # Si abajo no hubo nada, se busca hacia arriba (lo más cercano
        # primero) sin cruzar encabezados promocionales ni otros precios.
        for anterior in reversed(lineas[max(0, i - 5):i]):
            if not anterior or anterior.startswith("#"):
                continue
            candidata = _limpiar_candidata(anterior)
            if candidata:
                return candidata

    return None


def _es_linea_precio(texto):
    """Línea que en los canales encabeza/baja el precio: '$27.00', '💰179',
    'precio incluye envío', 'Precio: $324.971 COP', 'Por sólo ✅$14.99'."""
    return bool(re.search(
        r"💰|precio\s*:|\$\s*[\d.,]+|✅\s*\$|por\s+s[oó]lo",
        texto, re.IGNORECASE,
    ))


def _titulo_de_respaldo(texto_original):
    """Título sin IA y sin señal de canal: de todas las líneas con texto real
    del mensaje se elige la MÁS LARGA, pero ignorando las líneas que son
    campos/llamados del canal (Cupón, Código, Calificación, Precio, Aportes,
    "Ir a", Compra, avisos ⚠️...) -- antes esas líneas competían por ser las
    más largas y a veces se colaban como si fueran el producto."""
    candidatas = []
    for linea in texto_original.splitlines():
        bruta = linea.strip()
        if not bruta or bruta.startswith("#"):
            continue  # línea de puros hashtags, no es el título
        if _es_linea_etiqueta(bruta):
            continue  # campo del canal (cupón/precio/compra/aviso), no el producto
        limpia = html.unescape(re.sub(r"https?://\S+", "", bruta)).strip()
        limpia = re.sub(r"[^\w\sÁÉÍÓÚáéíóúÑñ.,%()'\u2019+/–—-]", "", limpia).strip()
        limpia = re.sub(r"^\s*amazon\.?\s*", "", limpia, flags=re.IGNORECASE).strip()
        limpia = re.sub(r"^\s*(?:producto|oferta)\s*:?\s*", "", limpia, flags=re.IGNORECASE).strip()
        if len(limpia) >= 8 and not _es_titulo_basura(limpia) and not _es_linea_etiqueta(limpia):
            if " " not in limpia and limpia.isupper():
                continue  # palabra única en mayúsculas = código, no producto
            candidatas.append(limpia)
    if not candidatas:
        return None
    return _truncar_en_palabra(max(candidatas, key=len), 160)


def limpiar_titulo(titulo):
    """Quita del título lo que algunos canales le pegan al final (o al
    inicio) y no es parte del producto: "- CUPÓN", "CUPÓN", "CÓDIGO:",
    separadores sueltos y espacios repetidos. No traduce ni cambia marcas."""
    if not titulo:
        return titulo
    limpio = re.sub(r"\s+", " ", str(titulo)).strip()
    for _ in range(3):
        anterior = limpio
        limpio = re.sub(
            r"(?:\s*[-–—|,:(]\s*|\s+)"
            r"(?:cup[oó]n(?:es)?|c[oó]digo(?:\s+de\s+cup[oó]n)?)"
            r"\s*[\)\]]*\s*$",
            "",
            limpio,
            flags=re.IGNORECASE,
        ).strip()
        limpio = re.sub(
            r"^\s*(?:cup[oó]n(?:es)?|c[oó]digo(?:\s+de\s+cup[oó]n)?)"
            r"\s*(?:[:|–—-]\s*|\s+)",
            "",
            limpio,
            flags=re.IGNORECASE,
        ).strip()
        if limpio == anterior:
            break
    limpio = re.sub(r"[\s\-–—|,;:·]+$", "", limpio).strip()
    limpio = re.sub(r"^[\-–—|,;:·]+\s*", "", limpio).strip()
    limpio = re.sub(r"\s+", " ", limpio)
    return limpio


def _truncar_en_palabra(texto, maximo):
    """Recorta a lo sumo a `maximo` caracteres, pero nunca a mitad de una
    palabra -- retrocede hasta el último espacio completo antes del
    límite, para que el título siempre termine en una palabra coherente."""
    if len(texto) <= maximo:
        return texto.strip()
    recorte = texto[:maximo]
    ultimo_espacio = recorte.rfind(" ")
    if ultimo_espacio > 20:  # evita dejar un título absurdamente corto
        recorte = recorte[:ultimo_espacio]
    return recorte.strip()


CATEGORIAS_HASHTAGS = {
    # categoría: (palabras clave a buscar -- sin tildes, se comparan como
    # palabra completa, no como substring --, hashtags a usar). Las frases
    # de varias palabras pesan más que una palabra suelta para desempatar
    # ("para perro" gana a "abrigo", "caminadora walking pad" gana a
    # "monitor digital").
    "audio": (["audifono", "audifonos", "auricular", "auriculares", "altavoz",
               "altavoces", "parlante", "parlantes", "bocina", "bocinas",
               "speaker", "speakers", "earbuds", "audifonos inalambricos",
               "soundbar", "barra de sonido", "torre de sonido", "sonido envolvente",
               "subwoofer", "bocina portatil", "parlante portatil",
               "headphones", "headphone", "noise cancelling",
               "audifonos con cancelacion de ruido"],
              ["#Audio", "#Tecnologia"]),
    "gaming": (["gamer", "gaming", "consola", "consolas", "playstation", "ps5",
                "ps4", "xbox", "nintendo", "switch", "control de mando",
                "mando de juego", "joystick", "gamepad", "control gamer",
                "teclado gamer", "mouse gamer", "silla gamer", "videojuego",
                "videojuegos", "grand theft auto", "gta", "hyperx",
                "game console", "game consoles", "consola de juegos",
                "plug and play", "controlador de juegos", "game controller",
                "controlador inalambrico", "controlador para pc",
                "control inalambrico"],
               ["#Gaming", "#Videojuegos"]),
    # celulares va antes que computo: un "Celular ... con RAM" empataba en
    # palabras con "computo" (por "ram") y terminaba en #PCGamer.
    "celulares": (["celular", "celulares", "iphone", "samsung galaxy", "galaxy",
                   "smartphone", "tablet", "tablets", "tableta", "tabletas",
                   "ipad", "funda celular",
                   "funda para celular", "funda magsafe", "magsafe",
                   "cartera magsafe", "mica", "mica de vidrio",
                   "protector de pantalla", "carcasa", "cargador celular",
                   "carga inalambrica", "estacion de carga inalambrica",
                   "power bank", "bateria portatil", "estabilizador de celular"],
                  ["#Celulares", "#Tecnologia"]),
    "computo": (["laptop", "laptops", "portatil", "portatiles", "computador",
                 "computadora", "computadores", "computadoras", "pc", "mini pc",
                 "monitor", "monitores", "monitor de juegos", "monitor gamer",
                 "teclado", "teclados", "mouse", "raton", "ram", "memoria ram",
                 "ddr4", "ddr5", "ssd", "disco duro", "disco externo",
                 "tarjeta grafica", "procesador", "procesadores", "webcam",
                 "camara", "camaras", "camara web", "camara digital",
                 "camara de accion", "camara deportiva", "camara termica",
                 "tripode", "grabadora de voz",
                 "router", "enrutador", "hub usb", "cargador laptop",
                 "amplificador de senal wifi", "amplificador wifi",
                 "repetidor wifi", "extensor wifi", "kindle", "ebook",
                 "lector de libros", "regleta", "multitoma",
                 "supresor de picos", "protector de sobretensiones",
                 "tira de alimentacion", "marco de fotos digital",
                 "microsd", "microsdhc", "microsdxc", "tarjeta micro sd",
                 "memoria flash"],
                ["#Tecnologia", "#PCGamer"]),
    "seguridad": (["camara de seguridad", "camara espia", "camara ip",
                   "videovigilancia", "seguridad", "alarma", "cerradura",
                   "cerradura inteligente", "sensor", "sensores",
                   "timbre inteligente", "camara de timbre",
                   "camara de timbre inalambrica", "timbre de video",
                   "timbre con camara", "rastreador", "localizador", "gps",
                   "detector de humo", "tracker", "localizador bluetooth",
                   "etiqueta rastreadora"],
                  ["#Seguridad", "#Tecnologia"]),
    "televisores": (["televisor", "televisores", "smart tv", "android tv",
                     "google tv", "roku tv", "pantalla de tv", "tv led",
                     "tv qled", "tv oled", "tv 4k", "fire tv",
                     "smart fire tv"],
                    ["#Televisor", "#Tecnologia"]),
    "hogar": (["cocina", "hogar", "electrodomestico", "electrodomesticos",
               "aspiradora", "aspiradoras", "licuadora", "licuadoras", "freidora",
               "freidora de aire", "olla", "ollas", "organizador", "organizadores",
               "decoracion", "ventilador", "ventiladores", "purificador de aire",
               "bombillo inteligente", "taza", "tazas", "cafe", "cafetera",
               "cafetera de expreso", "maquina de cafe", "manta", "cobija",
               "sabana", "sabanas", "almohada", "almohadas", "edredon",
               "edredones", "toalla", "toallas", "cortina", "cortinas",
               "vajilla",
               # Ollas, sartenes y utensilios de cocina (un juego de
               # sartenes estaba saliendo con #Tecnologia por caer al
               # hashtag original del canal).
               "sarten", "sartenes", "cacerola", "cacerolas", "wok",
               "sandwichera", "waflera", "tostadora", "horno",
               "horno electrico", "microondas", "nevera", "nevecon",
               "refrigerador", "estufa", "batidora", "exprimidor",
               "procesador de alimentos", "cuchillo", "cuchillos",
               "cuchara", "cucharas", "tabla de picar", "tabla de cortar",
               "cubiertos", "utensilios de cocina", "bateria de cocina",
               "plato", "platos", "bowl", "vaso", "vasos", "recipiente",
               "recipientes", "contenedor", "contenedores", "almacenamiento",
               "estante", "estantes", "colchon", "colchones", "alfombra",
               "alfombras", "alfombrilla", "lampara", "lamparas", "detergente",
               "suavizante", "limpiador", "desinfectante", "cloro",
               "arbol de navidad", "navidad", "navideno", "navidena",
               "navidenos", "navidenas", "papa noel", "comedor", "comedores",
               "botella", "botellas", "termo", "botella termica",
               "botella de agua", "calentador de alimentos",
               "alfombrilla calentadora", "trapeador", "trapeador de vapor",
               "aspirador", "robot aspirador", "cabezal de ducha",
               "ducha", "calentador", "calefactor", "calentador electrico",
               "calefactor electrico", "calentador de espacio",
               "calentador de torre", "prensa panini", "panini",
               "parrilla electrica", "grill electrico",
               "carpet cleaner", "upholstery cleaner", "plancha de ropa",
               "plancha para ropa", "plancha de vapor",
               "plancha de vapor para ropa", "vaporera",
               "procesador y vaporera", "vaporera para alimentos",
               "molinillo", "molinillo electrico", "molinillo de sal",
               "molinillo de pimienta", "salero", "pimentero",
               "selladora de vacio", "selladora al vacio",
               "maquina selladora", "maquina selladora al vacio",
               "envasadora al vacio", "sellador de vacio"],
              ["#Hogar", "#Cocina"]),
    "maquillaje": (["maquillaje", "labial", "labiales", "pintalabios",
                    "brillo labial", "balsamo labial", "balsamos labiales",
                    "delineador", "delineadores", "mascara de pestanas",
                    "mascaras de pestanas", "pestanas", "pestaninas",
                    "sombra de ojos", "sombras de ojos", "rubor facial",
                    "rubor para mejillas", "polvo de rubor", "base de maquillaje",
                    "bases de maquillaje", "esmalte", "esmalte de unas",
                    "esmaltes", "corrector de ojeras", "polvo compacto",
                    "rimel", "lapiz labial", "lapiz de cejas",
                    "paleta de maquillaje", "paleta de sombras",
                    "kit de maquillaje"],
                   ["#Belleza", "#Maquillaje"]),
    "belleza": (["skincare", "perfume", "perfumes", "eau de toilette",
                 "eau de parfum", "colonia", "colonias", "fragancia",
                 "fragancias", "crema facial", "crema corporal",
                 "crema hidratante", "crema para manos", "crema para piel",
                 "crema antiedad", "crema antienvejecimiento", "locion",
                 "serum", "hidratante", "limpiador facial", "mascarilla facial",
                 "protector solar", "bloqueador solar", "jabon facial",
                 "tonico facial", "desmaquillante", "balsamo multiple",
                 "balsamo para ojos", "secador", "secador de cabello",
                 "hair dryer", "plancha de cabello", "plancha para cabello",
                 "rizador", "rizador de cabello", "cuidado personal",
                 "cepillo electrico", "cepillo de dientes electrico",
                 "desodorante", "antitranspirante", "shampoo", "acondicionador",
                 "crema dental", "pasta dental", "cepillo dental",
                 "blanqueamiento dental", "kit de blanqueamiento dental",
                 "jabon", "gel de ducha", "afeitadora", "afeitadora de bikini",
                 "rasuradora", "maquina de afeitar", "depiladora",
                 "cepillo para cabello", "colageno",
                 "almohadillas reafirmantes", "parches para ojeras",
                 "parches nasales", "roll on facial", "recortadora",
                 "recortadora de barba", "cortadora de pelo",
                 "maquina de cortar pelo", "cortapelo", "suero",
                 "suero facial", "suero peptidico", "masajeador",
                 "masajeador electrico", "masajeador de pies",
                 "masajeador de cuello", "terapia de luz roja",
                 "luz roja", "mascara led", "plancha alisadora",
                 "alisadora", "plancha de pelo"],
                ["#Belleza", "#CuidadoPersonal"]),
    "fitness": (["proteina", "proteinas", "protein", "whey", "creatina",
                 "creatinas", "creatine", "suplemento", "suplementos",
                 "preentreno", "bcaa", "aminoacidos", "omega 3",
                 "multivitaminico", "multivitaminicos", "vitamina",
                 "vitaminas", "gimnasio", "fitness", "banda elastica",
                 "bandas elasticas", "mancuerna", "mancuernas", "pesa",
                 "pesas", "kettlebell", "pesa rusa", "ejercicio",
                 "entrenamiento", "cuerda para saltar", "esterilla", "yoga",
                 "caminadora", "caminadoras", "trotadora", "trotadoras",
                 "walking pad", "cinta de correr", "plataforma vibratoria",
                 "bicicleta estatica", "bicicletas estaticas",
                 "chaleco con peso", "proteina en polvo", "gold standard",
                 "monohidrato de creatina", "creatina monohidratada",
                 "gomitas de creatina", "alfombrilla de yoga",
                 "tapete de yoga", "esterilla de yoga",
                 "pistola de masaje", "pistola masajeadora",
                 "masajeador muscular", "masajeador de tejido profundo"],
                ["#Fitness", "#Salud"]),
    "deportes": (["futbol", "futbol americano", "balon", "balones",
                  "baloncesto", "basket", "basquetbol", "raqueta", "raquetas",
                  "badminton", "bicicleta", "bicicletas", "ciclismo",
                  "ciclista", "patineta", "patines", "boxeo",
                  "guantes de boxeo", "maquina de boxeo", "bolsa de boxeo",
                  "natacion", "gafas de natacion", "pelota", "pelotas",
                  "voleibol", "voley", "balon de voleibol", "tenis de mesa",
                  "ping pong", "raqueta de tenis", "raqueta de ping pong",
                  "patinaje", "monopatin", "scooter"],
                 ["#Deportes", "#Deporte"]),
    "calzado": (["zapato", "zapatos", "zapatilla", "zapatillas", "tenis",
                 "tennis", "sneaker", "sneakers", "calzado deportivo",
                 "calzado", "bota", "botas", "botines", "sandalia",
                 "sandalias", "chancla", "chanclas", "alpargata",
                 "alpargatas", "tacones", "tacon", "zuecos", "mocasines",
                 "botines de futbol", "zapatos de futbol", "guayos",
                 "zapatillas de futbol", "zapatos de futbol sala"],
                ["#Zapatillas", "#Moda"]),
    "moda": (["ropa", "camisa", "camisas", "camiseta", "camisetas", "blusa",
              "blusas", "pantalon", "pantalones", "short", "shorts", "falda",
              "faldas", "vestido", "vestidos", "chaqueta", "chaquetas",
              "abrigo", "abrigos", "sueter", "sueteres", "cardigan",
              "sudadera", "hoodie", "saco", "lenceria", "tankini",
              "traje de bano", "pijama", "pijamas", "calzoncillo",
              "calzoncillos", "calzon", "boxer", "boxers", "boxer briefs",
              "medias", "calcetines", "bufanda", "guantes", "sombrero",
              "gorra", "gorras", "cinturon", "accesorio moda", "reloj",
              "reloj inteligente", "smartwatch", "bolso", "bolsos", "cartera",
              "carteras", "billetera", "mochila", "mochilas", "maleta",
              "maletas", "gafas de sol", "lentes de sol", "estuche", "joyeria",
              "collar", "pulsera", "pulseras", "aretes", "anillo", "anillos",
              "bandolera", "bolso bandolera", "impermeable"],
             ["#Moda", "#Estilo"]),
    # "perro" y "gato" sueltos NO van: un labial "con diseño de gato" o una
    # manta "de perrito" terminaban en #Mascotas. Solo frases que de verdad
    # hablan de una mascota (y las frases de dos palabras pesan más).
    "mascotas": (["mascota", "mascotas", "cachorro", "cachorros", "comedero",
                  "comederos", "bebedero", "bebederos", "correa", "correas",
                  "arnes", "arenero", "rascador", "transportadora",
                  "para perro", "para gato", "para perros", "para gatos",
                  "para mascota", "para mascotas", "fuente de agua para gatos",
                  "fuente de agua para perros", "fuente de agua para mascotas",
                  "cama para perro", "cama para gato", "juguete para perro",
                  "juguete para gato", "alimento para perro", "alimento para gato",
                  "comida para perro", "comida para gato", "cepillo para perro",
                  "cepillo para gato", "collar para perro", "collar para gato",
                  "ropa para perro", "ropa para gato", "abrigo para perro",
                  "abrigo para gato", "sueter para perro", "sueter para gato",
                  "traje para perro", "traje para gato"],
                 ["#Mascotas", "#PetLovers"]),
    "juguetes": (["juguete", "juguetes", "muneca", "munecas", "lego",
                  "peluche", "peluches", "juego de mesa", "juegos de mesa",
                  "drone", "dron", "tren", "trenes", "pista", "pistas",
                  "didactico", "didacticos", "rompecabezas", "disfraz",
                  "disfraces", "hot wheels", "nerf", "nerf elite",
                  "lanzador nerf", "lanzadores nerf", "pistola de juguete",
                  "pistolas de burbujas", "maquina de burbujas", "burbujas",
                  "funko", "funko pop", "figura de accion",
                  "figuras de accion", "figura coleccionable",
                  "figuras coleccionables", "figura de vinilo",
                  "coleccionable", "coleccionables", "carro rc", "coche rc",
                  "coches rc", "auto rc", "camion rc", "carro de juguete",
                  "coche de juguete", "auto de juguete",
                  "auto de control remoto", "coche de control remoto",
                  "carro de control remoto", "control de videojuego",
                  "construccion", "bloques", "barbie", "play-doh", "play doh",
                  "playdoh", "arcilla", "manualidades", "basta",
                  "juego de pistas", "tops de batalla", "trompo", "trompos",
                  "peonza", "peonzas", "camara infantil"],
                 ["#Juguetes", "#Niños"]),
    "manualidades": (["cricut", "prensa termica", "kit de manualidades",
                      "resina", "bisuteria", "scrapbook", "pintura acrilica",
                      "pinceles", "lienzo", "telar", "crochet",
                      "costura", "maquina de coser", "fieltro", "foami"],
                     ["#Manualidades", "#Creatividad"]),
    "oficina": (["oficina", "papeleria", "escritorio", "escritorios",
                 "silla oficina", "silla de oficina", "silla ergonomica",
                 "silla ergonomica de oficina", "impresora", "impresoras",
                 "proyector", "proyectores", "cuaderno", "cuadernos",
                 "boligrafo", "boligrafos", "marcadores", "resma",
                 "archivador", "organizador de escritorio", "etiquetadora",
                 "maquina laminadora", "laminadora", "plastificadora",
                 "engrapadora", "grapadora", "calculadora", "agenda",
                 "libreta", "libretas", "toner", "cartucho de tinta",
                 "escuela", "escolar", "utiles escolares",
                 "material escolar", "escritorio pequeno", "escritorio gamer",
                 "escritorio de juegos", "escritorio ajustable",
                 "escritorio electrico de altura"],
                ["#Oficina", "#Productividad"]),
    "herramientas": (["herramienta", "herramientas", "taladro", "taladros",
                      "taladro inalambrico", "destornillador",
                      "destornilladores", "atornillador", "atornilladora",
                      "martillo", "sierra", "sierras", "lijadora", "llave",
                      "llaves", "juego de llaves", "kit de herramientas",
                      "juego de herramientas", "kit de mano",
                      "caja de herramientas", "inflador", "inflador de aire",
                      "inflador de neumaticos", "inflador de llantas",
                      "compresor", "compresor de aire", "soldador",
                      "soldadura", "careta de soldar", "multimetro",
                      "pistola de calor", "hidrolavadora", "hidrolavadoras",
                      "detector de metales", "nivel laser", "cinta metrica",
                      "calibrador", "pulidora", "amoladora", "esmeril",
                      "generador", "grupo electrogeno", "lavadora a presion",
                      "lavadora de presion", "pistola para pintar",
                      "pistola de pintar", "rociador de pintura"],
                      ["#Herramientas", "#Hogar"]),
    # OJO: "auto" NO va suelto en la lista -- matcheaba dentro de marcas como
    # "Grand Theft Auto" y mandaba controles de juego a #Carros. Solo frases
    # con contexto ("cargador auto", "accesorio carro", ...).
    "automotriz": (["carro", "carros", "vehiculo", "vehiculos", "moto",
                    "motos", "motocicleta", "motocicletas", "accesorio carro",
                    "accesorios carro", "accesorios para carro",
                    "accesorios para moto", "alforjas",
                    "alforjas para motocicleta", "cargador auto",
                    "cargador para carro", "gps vehicular", "camara de reversa",
                    "camara para carro", "dash cam", "limpiaparabrisas",
                    "parabrisas", "compresor de aire para carro", "maletero",
                    "baul", "llanta", "llantas", "neumatico", "neumaticos",
                    "repuesto", "repuestos", "aceite de motor", "casco de moto",
                    "casco de motocicleta", "cascos de motocross",
                    "casco de motocross", "guantes de moto", "carplay",
                    "android auto", "pantalla para automovil",
                    "pantalla para coche", "pantalla para carro",
                    "pantalla carplay", "tapiceria", "funda para carro",
                    "cubiertas para carro", "camara de tablero"],
                    ["#Automotriz", "#Carros"]),
    "bebes": (["bebe", "bebes", "panal", "panales", "coche bebe",
               "coche de bebe", "silla auto bebe", "silla para auto bebe",
               "biberon", "biberones", "monitor bebe", "monitor de bebe",
               "monitor para bebe", "cuna", "cunas", "andador", "andadores",
               "corral", "tetero", "teteros", "chupete", "chupetes",
               "mordedera", "mordederas", "cochecito", "cochecito de bebe",
               "juguete para bebe", "ropa para bebe", "bata para bebe",
               "termometro para bebe", "banera", "baneras", "silla de comer",
               "portabebe", "porta bebe", "asiento de entrenamiento",
               "asiento para ir al bano", "asiento de inodoro",
               "adaptador de inodoro", "para ir al bano", "bacinilla",
               "orinal", "orinales"],
              ["#Bebes", "#Maternidad"]),
    "bebidas": (["bebida", "bebidas", "aguardiente", "cerveza", "cervezas",
                 "vino", "vinos", "licor", "licores", "ron", "whisky",
                 "tequila", "vodka", "gaseosa", "gaseosas", "jugo", "jugos",
                 "agua saborizada", "bebida energetica", "bebidas energeticas",
                 "energizante", "energizantes", "agua mineral", "hidromiel",
                 "sidra", "espumoso", "champan", "coctel", "cocteles"],
                ["#Bebidas", "#Mercado"]),
    "alimentos": (["alimento", "alimentos", "lacteo", "lacteos", "yogur",
                   "yogurt", "queso", "quesos", "leche", "cereal", "cereales",
                   "avena", "galleta", "galletas", "chocolate", "chocolates",
                   "snack", "snacks", "arroz", "pasta", "pastas", "aceite",
                   "aceites", "salsa", "salsas", "miel", "pan", "panes",
                   "cafe molido", "cafe en grano", "te verde", "te negro",
                   "infusion", "infusiones", "comida", "comidas", "enlatado",
                   "enlatados", "conserva", "conservas", "gomitas", "dulces",
                   "caramelos", "chicle", "chicles", "mermelada", "arequipe",
                   "panela", "harina", "azucar", "sal", "condimento",
                   "condimentos", "especias", "vinagre", "mayonesa", "mostaza",
                   "ketchup", "sopa", "sopas", "caldo", "caldos",
                   "frutos secos", "almendras", "nueces", "mani", "granola",
                   "barra de cereal", "barras de cereal"],
                  ["#Alimentos", "#Mercado"]),
}


def _categoria_hashtags(texto):
    """Elige la categoría con más palabras clave en `texto` (sin tildes y
    como palabra completa). Una frase de varias palabras pesa más que una
    palabra suelta. Devuelve sus hashtags o None."""
    base = re.sub(r"\s+", " ", _sin_tildes((texto or "").lower()))
    mejor_hashtags = None
    mejor_cantidad = 0
    for _categoria, (palabras, hashtags) in CATEGORIAS_HASHTAGS.items():
        cantidad = 0
        for palabra in palabras:
            palabra_norm = re.sub(r"\s+", " ", _sin_tildes(palabra.lower())).strip()
            if re.search(rf"\b{re.escape(palabra_norm)}\b", base):
                # Una frase de varias palabras pesa más que una palabra
                # suelta (y un punto extra por ser más específica).
                partes = len(palabra_norm.split())
                cantidad += partes + (1 if partes > 1 else 0)
        if cantidad > mejor_cantidad:
            mejor_cantidad = cantidad
            mejor_hashtags = hashtags
    return mejor_hashtags


def generar_hashtags(titulo, texto_original):
    """
    Mira PRIMERO el título del producto (es lo que de verdad describe la
    categoría); solo si ahí no hay pista busca en el texto original. Así un
    labial "con diseño de gato" no termina en #Mascotas por culpa de una
    palabra suelta de la descripción. Si hay varias categorías, se queda
    con la que tuvo más coincidencias. Si no matchea ninguna, reusa los
    hashtags del mensaje original (máximo 2) con mayúscula inicial; si ese
    tampoco trae, usa genéricos.
    """
    hashtags = _categoria_hashtags(titulo)
    if hashtags:
        return hashtags
    hashtags = _categoria_hashtags(texto_original)
    if hashtags:
        return hashtags

    # Sin categoría propia: se reusan los hashtags que trajo el mensaje
    # original del canal (ej. "#deportes", "#Amazon") en vez de caer
    # siempre en los genéricos. Se ignoran "#ad" y duplicados, máximo 2.
    originales = re.findall(r"#(\w+)", texto_original or "")
    elegidos, vistos = [], set()
    for tag in originales:
        clave = tag.lower()
        if clave == "ad" or clave in vistos:
            continue
        vistos.add(clave)
        elegidos.append("#" + tag[:1].upper() + tag[1:])
        if len(elegidos) == 2:
            break
    if elegidos:
        return elegidos

    return ["#Ofertas", "#Descuentos"]


_RE_CUPON_POR_PAGINA = re.compile(r"^(?:Seleccionable\s+)?(\d{1,2})\s*%$", re.IGNORECASE)


def _armar_lineas_cupon(cupon, texto_minimo=""):
    """Separa lo que se COPIA (códigos, en <code>) de lo que se SELECCIONA
    en la página ("Seleccionable 29%" o "20%"). Devuelve una o dos líneas."""
    codigos, porcentajes = [], []
    for valor in cupon:
        m = _RE_CUPON_POR_PAGINA.match(valor)
        if m:
            porcentajes.append(f"{m.group(1)}%")
        else:
            codigos.append(valor)

    lineas = []
    minimo_en_codigo = bool(codigos)
    if codigos:
        partes = [
            ("<code>" + html.escape(c, quote=False) + "</code>")
            if re.match(r"^[A-Za-z0-9-]{3,20}$", c)
            else html.escape(c, quote=False)
            for c in codigos
        ]
        lineas.append(f"🏷️ Código de cupón: {' + '.join(partes)}{texto_minimo}")
    if porcentajes:
        if len(porcentajes) == 1:
            accion = f"selecciona el cupón del {porcentajes[0]}"
        else:
            accion = (
                "selecciona los cupones del "
                + ", ".join(porcentajes[:-1])
                + f" y del {porcentajes[-1]}"
            )
        lineas.append(
            f"🎟️ En la página: {accion}"
            + ("" if minimo_en_codigo else texto_minimo)
        )
    return lineas


def reescribir_texto(texto_original, link, titulo_respaldo=None, link_secundario=None):
    """
    Arma el mensaje final con campos fijos: producto, calificación (si se
    detecta), precio (si se detecta), cupón (o "no necesita"), link, y aviso
    de vigencia -- igual al formato que usan varios canales de ofertas.
    Calificación y precio se extraen del texto original con reglas simples
    (no con IA), para no inventar datos que no estaban ahí.

    titulo_respaldo (opcional): título a usar si el mensaje no trae uno
    usable (hoy solo Éxito, que saca el nombre del link).

    link_secundario (opcional): el otro producto del mensaje, el que completa
    el mínimo de compra del cupón. Va en su PROPIA línea, debajo de
    "⚡ Ver oferta:" -- nunca en la misma línea y nunca con el prefijo
    "⚡ Ver oferta:", para que Oferta Radar siga leyendo solo el producto
    principal (sus patrones son por línea).

    Devuelve (mensaje, titulo, precio) -- titulo y precio se devuelven
    aparte para que quien llama pueda decidir si la oferta cumple el
    mínimo de campos requeridos antes de mandarla a revisión.
    """
    titulo = limpiar_titulo(_extraer_titulo(texto_original))
    if not titulo and titulo_respaldo:
        titulo = limpiar_titulo(titulo_respaldo)
    # MercadoLibre y Éxito: precio exacto de la publicación, sin colchón del
    # 3.7% ni redondeo (el cliente paga justo eso, no hay conversión de
    # moneda -- las dos son tiendas colombianas con precio en pesos).
    es_cop_exacto = _precio_exacto(link)
    # Amazon (incluye link.amazon/amzn.to y amazon.co.jp): solo ahí se muestra
    # el precio anterior escrito, porque solo ahí el canal lo trae en el texto.
    es_amazon = detectar_dominio_tienda(link) == "amazon."
    precio = extraer_precio(texto_original, link, sin_colchon=es_cop_exacto)
    # Nota bajo el precio ("Este precio ya incluye IVA/impuestos/importación/
    # envío"). Se calcula antes de las insignias.
    _, _tipo_precio = _match_precio_total(texto_original)
    nota = NOTAS_PRECIO_INCLUIDO.get(_tipo_precio)
    badges = extraer_badges(texto_original)
    # Si el original trae "Envío GRATIS e IMPUESTOS INCLUIDOS" (o menciona
    # IVA/importación) pero NO un total con impuestos, la nota de impuestos
    # sale en su propia línea debajo del precio, igual que la de IVA, en vez
    # de pegada a la insignia de envío. No aplica a Casillero (ahí el
    # impuesto de importación no viene incluido) ni cuando la nota de precio
    # ya avisa de IVA/impuestos/importación (evita repetir).
    notas_extra = []
    if _tipo_precio not in ("iva", "impuestos", "importacion") and any(
        b in badges
        for b in (BADGE_ENVIO_PRIME, BADGE_ENVIO_ELEGIBLE, BADGE_ENVIO_GRATIS)
    ):
        nota_impuestos = nota_impuestos_por_envio(texto_original)
        if nota_impuestos:
            notas_extra.append(nota_impuestos)
    calificacion = extraer_calificacion(texto_original)
    cupon = extraer_cupon(texto_original)
    # Link de activación del cupón (cuando el canal no da un código sino un
    # link aparte del producto). Nunca es el link del producto.
    links_cupon = extraer_link_cupon(texto_original, link)
    # Mínimo de compra del cupón, SOLO si el canal lo escribió (ver
    # extraer_minimo_cupon). Si no viene, queda None y no se muestra.
    minimo_cupon = extraer_minimo_cupon(texto_original)
    texto_minimo = f" · {minimo_cupon}" if minimo_cupon else ""
    hashtags = generar_hashtags(titulo, texto_original)

    # quote=False: en Telegram el HTML solo necesita escapar &, < y >;
    # con quote=True el apóstrofe ' se volvía &#x27; y salía literal en el
    # nombre del producto ("Levi&#x27;s", "Women&#x27;s"). El href sí usa
    # quote=True más abajo (ahí un " sí rompería el atributo).
    # Cabecera compacta (28-dic-2026): el título va en negrita sin la
    # etiqueta "Producto:". La calificación conserva la palabra
    # "Calificación:" (pedida por el dueño): "⭐️ Calificación: 4.6 (191)".
    # Los lectores aceptan también el formato viejo para los pendientes que
    # ya estaban guardados.
    titulo_html = html.escape(titulo, quote=False) if titulo else "Oferta encontrada"
    lineas = [f"📦 <b>{titulo_html}</b>", ""]
    if calificacion:
        lineas.append(f"⭐️ Calificación: {html.escape(calificacion, quote=False)}")
    if precio:
        # Amazon: si el canal escribió el precio anterior ("$76.215 COP
        # (original $191.898 COP)"), se muestra al lado para que se vea el
        # descuento real. En las demás tiendas la línea queda igual que antes.
        anterior = (
            _precio_anterior_para_mostrar(texto_original, link, precio)
            if es_amazon
            else None
        )
        sufijo = f" {html.escape(anterior, quote=False)}" if anterior else ""
        lineas.append(f"💸 Precio: {html.escape(precio, quote=False)}{sufijo}")
        # "🧾 Este precio ya incluye IVA" / "✈️ Este precio ya incluye
        # importación" / "🚚 Este precio ya incluye envío": el canal escribió
        # un total (Precio con IVA, Total + importación, Total + envío) y hay
        # que decir claro que el monto mostrado ya lo incluye. Va en su propia
        # línea para no tocar lo que leen Oferta Radar y el badge de la foto
        # (cortan en "(" o leen la línea de precio completa).
        if nota:
            lineas.append(nota)
        for _nota_extra in notas_extra:
            lineas.append(_nota_extra)
    if badges:
        lineas.append(" | ".join(badges))
    # Cupones claros: lo que se COPIA va como "🏷️ Código de cupón:" (cada
    # código en <code>, se copia con un toque) y lo que se SELECCIONA en la
    # página va en su propia línea "🎟️ En la página: selecciona el cupón del
    # 29%". Si hay los dos, salen dos líneas separadas.
    for linea_cupon in _armar_lineas_cupon(cupon, texto_minimo):
        lineas.append(linea_cupon)
    # Sin cupón Y sin link de cupón: no se escribe ninguna línea. Antes salía
    # "🏷️ Cupón: ¡No necesita!", que se leía como si el canal hubiera
    # confirmado algo que en realidad nadie verificó.
    # Link de activación (el cupón no se copia, se abre): va en su PROPIA
    # línea, con su propio prefijo (nunca "⚡ Ver oferta:"), pasado por el tag
    # de afiliado del dueño. Así la oferta se publica igual y el cupón queda
    # usable.
    # El texto visible es "Activa el cupón aquí" (clickeable en Telegram) en
    # vez de la URL completa; en Facebook _html_a_texto_plano() la deja como
    # "Activa el cupón aquí: URL".
    for enlace_cupon in links_cupon:
        url_cupon = html.escape(_link_cupon_con_tag(enlace_cupon), quote=True)
        # El mínimo ya va en la línea del código; solo se repite aquí cuando
        # el cupón no trae código (es solo link).
        sufijo_minimo = "" if cupon else texto_minimo
        # Todo el texto visible es el enlace: en Telegram se ve "Activa tu
        # cupón aquí" (clickeable) y en Facebook queda "Activa tu cupón
        # aquí: URL" sin repetir la misma frase dos veces.
        lineas.append(
            f'🎟️ <a href="{url_cupon}">Activa tu cupón aquí</a>{sufijo_minimo}'
        )
    lineas.append(f"⚡ Ver oferta: {link}")

    # Segundo producto: los cupones con mínimo de compra a veces necesitan
    # otro artículo para llegar al monto. Va en su PROPIA línea y con su
    # propio prefijo (nunca "⚡ Ver oferta:") para no confundir a Oferta
    # Radar, que lee solo el producto principal.
    if link_secundario:
        lineas.append(f"➕ Suma este para llegar al mínimo: {link_secundario}")

    # Enlace de la prueba de Prime: cuando la oferta muestra la insignia
    # de envío con PRIME o la de "🅿️ Solo con Prime" (badges.py),
    # y va justo debajo de "Ver oferta". En el segundo caso el precio exige
    # Prime, así que el enlace también sirve. Se arma con el tag de
    # config.py, así que se publica con el tag real: el mensaje de revisión
    # lo oculta con quitar_tag_afiliado() igual que cualquier otro link, pero
    # el texto guardado y publicado lo conserva.
    # es_cop_exacto (MercadoLibre y Éxito): el enlace de Prime es solo de
    # Amazon, así que en esas dos tiendas no se agrega.
    if (
        BADGE_ENVIO_PRIME in badges
        or BADGE_PRIME_EXCLUSIVA in badges
    ) and not es_cop_exacto:
        id_afiliado_amazon = TIENDAS.get("amazon.", {}).get("id_afiliado")
        if id_afiliado_amazon:
            # Línea en blanco antes para separar el bloque del enlace de la
            # oferta (queda más ordenado visualmente en el canal).
            lineas.append("")
            lineas.append(
                "🎁 Prueba gratis de Prime (se renueva solo; cancela cuando quieras): "
                f"https://www.amazon.com/prime?tag={id_afiliado_amazon}"
            )

    lineas.append("")
    lineas.append("⚠️ La oferta puede expirar en cualquier momento.")
    lineas.append("#ad " + " ".join(hashtags))

    return "\n".join(lineas), titulo, precio


# Cuántos intentos hace una publicación en Telegram antes de darse por
# perdida, y cuánto se espera entre uno y otro.
_INTENTOS_TELEGRAM = 2
_PAUSA_REINTENTO_SEG = 3


def _telegram_confirmo(resp):
    """True solo si Telegram contestó {"ok": true}. Un 200 con ok:false (o
    una respuesta que no es JSON) cuenta como NO publicado."""
    try:
        return bool(resp.ok) and bool(resp.json().get("ok", False))
    except Exception:
        return False


def _fallo_transitorio(resp=None, exc=None):
    """Dice si vale la pena reintentar la publicación.

    Solo se reintenta lo que puede salir bien al segundo intento:
    - 5xx de Telegram (servidor saturado) y 429 (límite de ritmo).
    - ConnectTimeout / ConnectionError: la petición NO llegó a salir.

    NUNCA tras ReadTimeout: ahí la petición SÍ pudo haber llegado y
    reintentar publicaría la oferta DOS VECES en el canal.
    """
    if resp is not None:
        return resp.status_code == 429 or 500 <= resp.status_code < 600
    if isinstance(exc, requests.exceptions.ConnectTimeout):
        return True
    if isinstance(exc, requests.exceptions.ConnectionError):
        return True
    return False


def _espera_antes_de_reintentar(resp=None):
    """Respeta el retry_after que manda Telegram; si no viene, una pausa
    corta. Se topa a 30s para no colgar la corrida."""
    if resp is not None:
        try:
            retry_after = resp.json().get("parameters", {}).get("retry_after")
            if retry_after:
                return min(float(retry_after), 30.0)
        except Exception:
            pass
    return _PAUSA_REINTENTO_SEG


def _post_telegram(url, rebobinar=None, **kwargs):
    """POST a Telegram con reintentos acotados. Devuelve la respuesta que
    confirmó el envío, o None si no se pudo publicar.

    rebobinar: función opcional que vuelve al inicio el archivo de imagen
    antes de cada reintento (si no, el segundo envío iría vacío)."""
    ultimo_error = None
    for intento in range(1, _INTENTOS_TELEGRAM + 1):
        # Se rebobina SIEMPRE, también en el primer intento: otro envío
        # (ej. Facebook) pudo haber consumido el mismo buffer y Telegram
        # rechazaría el archivo vacío con "file must be non-empty".
        if rebobinar:
            try:
                rebobinar()
            except Exception:
                pass
        resp = None
        try:
            resp = requests.post(url, **kwargs)
            if _telegram_confirmo(resp):
                return resp
            ultimo_error = f"Telegram rechazó la petición: {resp.text}"
        except Exception as e:
            ultimo_error = e
            resp = None

        if intento < _INTENTOS_TELEGRAM and _fallo_transitorio(resp=resp, exc=ultimo_error if resp is None else None):
            espera = _espera_antes_de_reintentar(resp)
            print(f"[WARN] Telegram falló (intento {intento}/{_INTENTOS_TELEGRAM}): {ultimo_error}. "
                  f"Reintentando en {espera:.0f}s...")
            time.sleep(espera)
            continue
        break

    print(f"[WARN] No se pudo publicar en Telegram: {ultimo_error}")
    return None


def _imagen_tiene_contenido(imagen_bytes):
    """True si el buffer de imagen trae bytes de verdad. Evita mandarle a
    Telegram un archivo vacío (error 400 'file must be non-empty')."""
    if not imagen_bytes:
        return False
    try:
        posicion = imagen_bytes.tell()
        imagen_bytes.seek(0, 2)
        tamano = imagen_bytes.tell()
        imagen_bytes.seek(posicion)
        return tamano > 0
    except Exception:
        # Si no se puede medir (objeto no buscable), se deja pasar: requests
        # sí puede leerlo.
        return True


def publicar(chat_id, texto, imagen_bytes=None):
    """Publica en un canal de Telegram y devuelve True solo si Telegram
    confirmó el mensaje.

    El llamador DEBE revisar este valor antes de marcar el ASIN como
    publicado o de registrar la oferta: si devuelve False, la oferta no
    salió y hay que poder reintentarla."""
    if not chat_id:
        return False

    if imagen_bytes is not None and not _imagen_tiene_contenido(imagen_bytes):
        print("[WARN] La imagen llegó vacía; se publica solo el texto.")
        imagen_bytes = None

    rebobinar = (lambda: imagen_bytes.seek(0)) if imagen_bytes else None
    try:
        if imagen_bytes and len(texto) > 1024:
            # El texto no cabe como caption de foto (links de afiliado muy
            # largos, ej. AliExpress) -- se manda la foto sola, y el texto
            # completo aparte, como mensaje normal (sin ese límite).
            if _post_telegram(f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto",
                              rebobinar=rebobinar,
                              data={"chat_id": chat_id},
                              files={"photo": ("oferta.jpg", imagen_bytes, "image/jpeg")},
                              timeout=60) is None:
                # La foto falló, pero el texto (con el link de la oferta)
                # todavía puede salir: eso sigue siendo una publicación.
                print(f"[WARN] La foto no se publicó en el canal {chat_id}; se intenta el texto igual.")
            resp = _post_telegram(f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                                  json={"chat_id": chat_id, "text": texto, "parse_mode": "HTML"},
                                  timeout=15)
        elif imagen_bytes:
            resp = _post_telegram(f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto",
                                  rebobinar=rebobinar,
                                  data={"chat_id": chat_id, "caption": texto, "parse_mode": "HTML"},
                                  files={"photo": ("oferta.jpg", imagen_bytes, "image/jpeg")},
                                  timeout=60)
        else:
            resp = _post_telegram(f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                                  json={"chat_id": chat_id, "text": texto, "parse_mode": "HTML"},
                                  timeout=15)
    except Exception as e:
        print(f"[WARN] No se pudo publicar en Telegram (chat {chat_id}): {e}")
        registrar_fallo("Publicar en Telegram")
        return False

    if resp is None:
        registrar_fallo("Publicar en Telegram")
        return False
    return True


def publicar_oferta_completa(texto_nuevo, url_imagen=None, imagen_bytes=None, imagen_original_bytes=None,
                              texto_original=None, dominio=None):
    """Publica de verdad: prepara la imagen con logo (o usa la que ya viene
    lista, ej. una foto que subiste tú a mano), publica VIP+Facebook ya, y
    programa el canal gratis con retraso. Usada tanto en modo directo como
    después de una aprobación manual.

    imagen_original_bytes (sin logo) solo llega poblado en el caso manual
    (foto subida por Telegram) -- es la que se sube a Supabase Storage.
    Las ofertas automáticas de Amazon NUNCA tocan Storage: a Oferta Radar
    se le manda directo la URL que ya tiene Amazon.

    texto_original (opcional): el mensaje tal cual lo escribió el canal,
    solo se usa para el historial de selección de video (leer el % de
    descuento si lo mencionan) -- no afecta la publicación en sí.

    Devuelve True SOLO si la oferta salió de verdad en ese momento (VIP o
    Facebook confirmaron, o el canal gratis cuando no hay VIP). El canal
    gratis programado con retraso NO cuenta: todavía no se publicó. Quien
    llame a esta función debe revisar el valor antes de bloquear el ASIN."""
    # Caso manual (foto subida por Telegram, sin URL propia): se sube a
    # Supabase UNA sola vez aquí, al principio, y se guarda en url_imagen
    # -- así el badge, Oferta Radar y el historial de video usan la misma
    # URL, en vez de subirla dos veces como pasaba antes.
    if url_imagen is None and imagen_original_bytes:
        url_imagen = subir_a_supabase(imagen_original_bytes)

    logo_aplicado = False
    if imagen_bytes is None and url_imagen:
        m = re.search(r"💸 Precio: ([^\n🔻(]+)", texto_nuevo)
        precio_para_badge = m.group(1).strip().lstrip("~").strip() if m else None
        if dominio is None:
            # El texto ya trae el link final (⚡ Ver oferta: ...), así que la
            # tienda se puede sacar de ahí aunque quien llame no la pase.
            dominio = tienda_de_url(texto_nuevo)
        imagen_bytes = preparar_imagen_con_logo(url_imagen, precio_texto=precio_para_badge, tienda=dominio)
        logo_aplicado = True

    # Precio de lista ("tachado") para Oferta Radar, si el canal lo trajo.
    # Se calcula aquí y se reusa en los dos envíos posibles (bridge y normal).
    precio_original = extraer_precio_original(texto_original, texto_nuevo) if texto_original else None

    # Si el bridge está activo, primero se crea la oferta en Oferta Radar
    # para conseguir SU link, y se usa ese en vez del de Amazon al publicar
    # en Telegram/Facebook (mejor tracking para cuando corras anuncios).
    # Si Oferta Radar falla, se sigue con el link de Amazon -- nunca se
    # pierde la publicación por eso.
    url_oferta_radar = None
    if USAR_BRIDGE_OFERTA_RADAR:
        try:
            url_oferta_radar = enviar_a_oferta_radar(texto_nuevo, url_imagen, precio_original=precio_original)
        except Exception as e:
            print(f"Oferta Radar: error al importar (fallo inesperado): {e}")

        if url_oferta_radar:
            texto_nuevo = re.sub(r"⚡ Ver oferta: \S+", f"⚡ Ver oferta: {url_oferta_radar}", texto_nuevo)

    vip_ok = publicar(CANAL_DESTINO_VIP, texto_nuevo, imagen_bytes) if CANAL_DESTINO_VIP else False
    fb_ok = publicar_facebook(texto_nuevo, imagen_bytes)

    if not USAR_BRIDGE_OFERTA_RADAR:
        # Modo normal (sin bridge): Oferta Radar se crea DESPUÉS de publicar,
        # como siempre -- el link que la gente vio ya fue el de Amazon.
        try:
            enviar_a_oferta_radar(texto_nuevo, url_imagen, precio_original=precio_original)
        except Exception as e:
            print(f"Oferta Radar: error al importar (fallo inesperado, sin detener el resto): {e}")

    if not CANAL_DESTINO_VIP:
        # No hay canal VIP todavía -- no tiene sentido hacer esperar al
        # canal gratis por un VIP que no existe, se publica ya mismo. Aquí
        # el canal gratis SÍ confirma en el momento, así que cuenta.
        gratis_ok = publicar(CANAL_DESTINO_GRATIS, texto_nuevo, imagen_bytes)
        publicada = bool(gratis_ok or fb_ok)
    else:
        pendientes_gratis = cargar_estado().get("pendientes_gratis", [])
        pendientes_gratis.append({"texto": texto_nuevo, "hora": time.time()})
        estado = cargar_estado()
        estado["pendientes_gratis"] = pendientes_gratis
        guardar_estado(estado)

        # El canal gratis programado (15 min después) NO cuenta como
        # confirmación: todavía no salió. Solo VIP o Facebook confirman aquí.
        publicada = bool(vip_ok or fb_ok)

    if publicada:
        # Copia para el consolidado de WhatsApp. Solo lectura: si falla, la
        # publicación normal ya salió y no se toca.
        try:
            registrar_para_digest(
                texto_nuevo,
                url_imagen=url_imagen,
                con_logo=logo_aplicado,
                tienda=dominio,
            )
        except Exception as e:
            print(f"[WARN] consolidado WhatsApp: no se pudo anotar la oferta: {e}")

    return publicada


def publicar_pendientes_gratis():
    estado = cargar_estado()
    pendientes = estado.get("pendientes_gratis", [])
    quedan = []
    for item in pendientes:
        if time.time() - item["hora"] >= RETRASO_GRATIS_SEGUNDOS:
            publicar(CANAL_DESTINO_GRATIS, item["texto"])
        else:
            quedan.append(item)
    estado["pendientes_gratis"] = quedan
    guardar_estado(estado)


# Links de los canales aliados (Clubgratis manda joylink.io/clubgratis/...):
# NO son productos, así que nunca sirven como "segundo producto".
_RE_LINK_ALIADO = re.compile(r"joylink\.io|clubgratis", re.IGNORECASE)


def _segundo_link_tienda(links, link_elegido, dominio_elegido, url_imagen_manual=None,
                         link_limpio_elegido=None):
    """Busca el SEGUNDO producto de un mensaje que trae dos links.

    Sirve para los mensajes donde el cupón exige un mínimo de compra: el
    primer link es el producto de la oferta y el segundo es el que completa
    ese mínimo. Devuelve (link_limpio, dominio) o (None, None) si el mensaje
    no trae otro producto de verdad.

    Reglas:
    - Nunca devuelve el link ya elegido ni el de la imagen del mensaje.
    - Se saltan los links de canales aliados (joylink.io/clubgratis) y los de
      tiendas pausadas o ignoradas.
    - Se prefiere un link de la MISMA tienda que el principal; si no hay, se
      usa el primero de otra tienda válida.
    - Si el segundo link es el mismo producto (mismo ASIN / mismo ID), no
      cuenta: no es otro producto.
    """
    candidatos = []
    asin_principal = _asin_en_url(link_elegido) if dominio_elegido == "amazon." else None

    for link in links:
        if link == link_elegido or link == url_imagen_manual:
            continue
        if _RE_LINK_ALIADO.search(link):
            continue
        if _link_de_tienda_pausada(link):
            continue

        dominio = detectar_dominio_tienda(link)
        if not dominio or dominio in TIENDAS_IGNORADAS:
            continue

        if dominio == "amazon.":
            # Amazon JP / otras tiendas de Amazon no se usan como segundo
            # producto (mismo criterio que la oferta principal, y de paso
            # evita la verificación de ASIN contra amazon.com).
            netloc = urlsplit(link).netloc.lower().split(":")[0]
            if (not _es_amazon_us(netloc) and not _es_acortador_amazon(link)
                    and not _es_acortador_elph(link)):
                continue

        limpio = limpiar_link_tienda(link, dominio)
        if not limpio or limpio == link_elegido:
            continue
        if link_limpio_elegido and limpio == link_limpio_elegido:
            continue  # es el mismo producto ya elegido, solo que sin limpiar

        if dominio == "amazon." and asin_principal:
            if _asin_en_url(limpio) == asin_principal:
                continue  # es el mismo producto, no un segundo producto

        candidatos.append((limpio, dominio))

    if not candidatos:
        return None, None

    for limpio, dominio in candidatos:
        if dominio == dominio_elegido:
            return limpio, dominio
    return candidatos[0]


def preparar_oferta(oferta_id, texto, asins_en_vuelo=None, fecha_mensaje=None):
    """FASE 1: todos los filtros y la extracción (link, afiliado, texto,
    imagen) SIN decidir todavía nada. Devuelve el pedido preparado (dict)
    para que finalizar_oferta() ejecute la decisión después -- así el
    escaneo puede juntar TODAS las ofertas de la corrida y mandar a
    revisión primero las que traen foto.

    asins_en_vuelo (opcional): conjunto de ASINs ya preparados EN ESTA
    corrida, para no procesar dos veces el mismo producto aunque aparezca
    en dos mensajes antes de que el primero se publique.

    fecha_mensaje (opcional): cuándo se publicó el mensaje original en el
    canal. Se guarda para volver a revisar la antigüedad justo antes de
    publicar (entre el escaneo y la publicación pueden pasar minutos)."""
    m_img = _RE_IMAGEN_MANUAL.search(texto)
    url_imagen_manual = m_img.group(1) if m_img else None
    # La línea "imagen: <url>" es una instrucción para el bot, no parte de la
    # oferta: se quita antes de analizar el texto (título con IA, precio,
    # hashtags) para que esa URL no se cuele en el post publicado.
    texto_analisis = _RE_IMAGEN_MANUAL.sub("", texto)
    # Comprueba temprano si el mensaje trae algún cupón bloqueado por el
    # admin ("agotado JOJOJO"): se descarta antes de resolver links, generar
    # afiliado o pedir imágenes. Las ofertas manuales del admin se respetan
    # (igual que el bloqueo de duplicados): si él las manda, es porque quiere.
    es_manual = str(oferta_id).startswith("Manual:")
    cupones_oferta = extraer_cupon(texto_analisis)
    if cupones_oferta and not es_manual:
        cupon_bloqueado_en = cupon_bloqueado(cupones_oferta)
        if cupon_bloqueado_en:
            registrar_descarte("cupon_agotado")
            print(f"[SKIP] {oferta_id}: cupón {cupon_bloqueado_en} bloqueado "
                  f"(agotado), se descarta sin resolver el link")
            return
    # El link de la imagen (media-amazon.com) se saca de la lista: su dominio
    # contiene "amazon." y se confundiría con el link de la tienda.
    links_en_mensaje = [l for l in extraer_links(texto_analisis) if l != url_imagen_manual]
    if not links_en_mensaje:
        return

    # Tienda pausada (TIENDAS_IGNORADAS): se descarta de una, sin resolver
    # redirects ni llamar a la IA. Los acortadores de las tiendas pausadas
    # se reconocen por host, aunque el link final todavía no se conozca.
    for link in links_en_mensaje:
        if _link_de_tienda_pausada(link):
            print(f"[SKIP] {oferta_id}: tienda pausada ({urlsplit(link).netloc}), se descarta sin gastar tiempo")
            return

    link_final = None
    dominio = None
    for link in links_en_mensaje:
        dominio = detectar_dominio_tienda(link)
        if dominio:
            link_final = link
            break

    if not link_final:
        resuelto = resolver_link_final(links_en_mensaje[0])
        if resuelto:
            dominio = detectar_dominio_tienda(resuelto)
            link_final = resuelto

    if not link_final or not dominio:
        print("[SKIP] No se pudo resolver un link de tienda válido")
        return

    if dominio in TIENDAS_IGNORADAS:
        print(f"[SKIP] {oferta_id}: tienda {dominio} está en TIENDAS_IGNORADAS, se descarta sin gastar tiempo")
        return

    link_limpio = limpiar_link_tienda(link_final, dominio, texto=texto_analisis)
    if not link_limpio:
        print(f"[SKIP] Link de {dominio} inválido o roto, se descarta")
        return

    # Bloqueo de duplicados: mismo producto de Amazon (mismo ASIN) publicado
    # hace menos de HORAS_BLOQUEO_DUPLICADO -- pasado ese tiempo, se permite
    # de nuevo (la oferta puede seguir vigente o repetirse otro día).
    # MercadoLibre no tiene ASIN: se usa el ID del producto de la URL
    # (MELI:MCO123...), con el mismo bloqueo de horas.
    # Solo se CHEQUEA aquí; el marcado como "ya publicado" se hace más abajo,
    # justo antes de publicar/enviar a revisión -- así, si la oferta se
    # descarta después por otro motivo (sin link de afiliado, sin título o
    # precio), la clave no queda bloqueada sin haberse publicado nunca.
    clave_dup = None
    if dominio == "amazon.":
        m_asin = re.search(r"/dp/([A-Z0-9]{10})", link_limpio)
        if m_asin:
            clave_dup = m_asin.group(1)
    elif dominio == "mercadolibre.com":
        clave_dup = _id_producto_meli(link_limpio)
    elif dominio == "exito.com":
        clave_dup = _id_producto_exito(link_limpio)

    # Las ofertas que manda el admin a mano nunca se bloquean por duplicado
    # (es_manual ya se calculó arriba, junto con el chequeo de cupones).
    # Aviso de cupón/promo (no es un producto): se descarta y se cuenta.
    # Se revisa antes de pedir link de afiliado, título o foto para no gastar
    # tiempo/IA en algo que no se va a publicar. Las ofertas manuales del
    # admin se respetan: si él las manda, es porque quiere publicarlas.
    if not es_manual and _es_aviso(texto_analisis):
        registrar_descarte("aviso")
        print(f"[SKIP] {oferta_id}: aviso/cupón (no es producto), se descarta")
        return

    asin = clave_dup
    if clave_dup and not es_manual:
        if asins_en_vuelo is not None and clave_dup in asins_en_vuelo:
            print(f"[SKIP] {oferta_id}: producto {clave_dup} ya preparado en esta corrida, se descarta")
            return None
        ultimos = cargar_estado().get("ultimos_publicados_asin", {})
        visto_en = ultimos.get(clave_dup)
        if visto_en and (time.time() - visto_en) < HORAS_BLOQUEO_DUPLICADO * 3600:
            horas_falta = HORAS_BLOQUEO_DUPLICADO - (time.time() - visto_en) / 3600
            print(f"[SKIP] {oferta_id}: producto {clave_dup} ya se publicó, "
                  f"faltan {horas_falta:.1f}h para poder repetirlo, se descarta")
            return
    elif clave_dup:
        print(f"[INFO] {oferta_id}: oferta manual, se ignora el bloqueo de "
              f"duplicados ({clave_dup})")

    # Segundo producto del mensaje (el que completa el mínimo de compra del
    # cupón). No entra en el bloqueo de duplicados ni se marca como
    # publicado: ese control es solo del producto principal, para no
    # gastarle el turno cuando después salga solo como oferta principal.
    link_sec_limpio, dominio_sec = _segundo_link_tienda(
        links_en_mensaje, link_final, dominio, url_imagen_manual,
        link_limpio_elegido=link_limpio,
    )
    link_sec_afiliado = (
        generar_link_afiliado(link_sec_limpio, dominio_sec) if link_sec_limpio else None
    )

    link_con_afiliado = generar_link_afiliado(link_limpio, dominio)
    if not link_con_afiliado:
        print(f"[SKIP] {oferta_id}: no se pudo generar link de afiliado propio, se descarta")
        return
    # Éxito: el nombre y la foto oficiales salen del catálogo VTEX, que sí
    # responde desde servidor (la ficha www.exito.com da 403 por Cloudflare).
    # Se pide UNA vez aquí y se reutiliza para el título de respaldo y para
    # la foto, así el dueño solo tiene que aportar su link de Clickam.
    datos_exito = (
        datos_producto_exito(link_limpio) if dominio == "exito.com" else None
    )

    texto_nuevo, titulo, precio = reescribir_texto(
        texto_analisis,
        link_con_afiliado,
        titulo_respaldo=(
            (datos_exito or {}).get("titulo")
            or (
                _titulo_desde_slug(link_limpio)
                if dominio in ("exito.com", "mercadolibre.com")
                else None
            )
        ),
        link_secundario=link_sec_afiliado,
    )

    # Filtro de mínimos: si no se pudo sacar título o precio, no vale la
    # pena mandarla a revisión -- el link (link_con_afiliado) ya está
    # garantizado en este punto, siempre lo tiene toda oferta que llega aquí.
    # Excepción: Éxito. Su ficha responde 403 al bot, así que si el mensaje
    # del canal no trae precio se manda igual al interno y el dueño lo
    # completa con "precio: $X" antes de responder con su link.
    if not titulo or not precio:
        if dominio == "exito.com" and titulo:
            print(f"[INFO] {oferta_id}: Éxito sin precio en el mensaje, "
                  f"va al interno para completarlo a mano")
        else:
            faltante = "título" if not titulo else "precio"
            print(f"[SKIP] {oferta_id}: sin {faltante}, no cumple el mínimo, se descarta")
            return

    # La imagen se pide con el link LIMPIO (sin tag de afiliado): ninguna
    # petición automática del script debe contar como clic nuestro.
    if dominio == "exito.com":
        # Primero la foto que el dueño puso a mano (si la hay); si no, la
        # oficial del catálogo VTEX. Solo si ninguna de las dos existe, la
        # oferta va al interno pidiendo la foto.
        url_imagen = None
        if url_imagen_manual and _es_imagen_valida(url_imagen_manual) \
                and _imagen_descargable(url_imagen_manual):
            url_imagen = url_imagen_manual
        elif datos_exito and datos_exito.get("imagen"):
            url_imagen = datos_exito["imagen"]
    elif url_imagen_manual and _es_imagen_valida(url_imagen_manual) and _imagen_descargable(url_imagen_manual):
        url_imagen = url_imagen_manual
    else:
        url_imagen = extraer_imagen_producto(link_limpio)
        if not url_imagen:
            # MercadoLibre suele responder con captcha a la ficha del
            # producto desde IPs de servidor. La imagen del producto
            # compartido ya se leyó de la página social, así que se usa
            # como respaldo antes de mandar la oferta sin foto.
            url_imagen = _IMAGEN_SOCIAL_MELI.get(link_limpio)

    if asins_en_vuelo is not None and asin:
        asins_en_vuelo.add(asin)

    return {
        "oferta_id": oferta_id,
        "texto": texto,               # texto original del canal
        "texto_nuevo": texto_nuevo,   # mensaje armado listo para publicar
        "url_imagen": url_imagen,
        "dominio": dominio,
        "asin": asin,
        "cupones": cupones_oferta,
        "titulo_normalizado": _sin_tildes(titulo.lower()),
        "requiere_casillero": requiere_casillero(texto_analisis),
        # Amazon JP: el link se dejó en su tienda (no se pasó a amazon.com),
        # así que la oferta nunca se auto-publica: va al interno para que el
        # dueño la revise a mano.
        "revision_manual": dominio == "amazon." and _es_amazon_jp(urlsplit(link_limpio).netloc),
        # Éxito: el link de afiliado es por producto (panel de Clickam). La
        # foto y el nombre ya salen solos del catálogo VTEX; va al interno y
        # se publica sola cuando el dueño responde con su link (ver
        # aprobaciones.py).
        "exito_manual": dominio == "exito.com",
        "fecha_mensaje": fecha_mensaje,
    }


def _titulo_en_lista_negra(titulo_normalizado):
    """True si el título es de un tema que nunca se auto-publica.

    La mayoría de palabras se buscan por substring, pero dos se buscan como
    palabra completa porque como substring rompían cosas que no tienen nada
    que ver:
      - "body" pegaba en "Calvin Klein Crossbody bag", "Dove Body Scrub".
      - "sosten" pegaba en "sostenible" (bolsas, cepillos de bambú, etc.).
    Un body de lencería de verdad sigue cayendo por "encaje" o por estas
    variantes.
    """
    for mala in PALABRAS_NO_AUTO:
        if mala == "body":
            if _RE_BODY_LENCERIA.search(titulo_normalizado):
                return True
            continue
        if mala == "sosten":
            if _RE_SOSTEN.search(titulo_normalizado):
                return True
            continue
        # "Recortadora de bikini" es un aparato de depilación, no una prenda:
        # si el título trae el aparato, bikini/monokini no bloquean.
        if mala in ("bikini", "monokini"):
            if _RE_BIKINI_APARATO.search(titulo_normalizado):
                continue
        # "Cafetera de goteo 12 tazas" es capacidad, no vajilla: "taza" no
        # bloquea cuando el título es de una cafetera.
        if mala == "taza":
            if _RE_TAZA_CAFETERA.search(titulo_normalizado):
                continue
        if mala in titulo_normalizado:
            return True
    return False


# Aparatos de depilación/afeitado: con estos en el título, "bikini" se
# refiere a la zona del cuerpo, no a ropa de baño.
_RE_BIKINI_APARATO = re.compile(
    r"\b(?:recortadora|recortador|maquina|maquinilla|afeitadora|depiladora|"
    r"rasuradora|trimmer|groomer|depilacion)\b"
)


# "12 tazas" en una cafetera es capacidad, no un juego de tazas.
_RE_TAZA_CAFETERA = re.compile(r"\bcafetera\b|\bcapacidad\b")


_RE_BODY_LENCERIA = re.compile(
    r"\bbodysuit\b|\bbody\s+(?:de\s+encaje|lencer|femenin|de\s+mujer|para\s+mujer|"
    r"sin\s+mangas|manga\s+larga|manga\s+corta|negro|blanco|rojo|estilo)|\bbody\s*$"
)


# "sostén"/"sostenes" como palabra completa: como substring bloqueaba
# "sostenible", "sostenibilidad" y demás palabras que no son lencería.
_RE_SOSTEN = re.compile(r"\bsosten(?:es)?\b")


def _es_tecnologia(titulo_normalizado):
    """True si el título es de tecnología. Solo se usa para ORDENAR la
    Fase 2 (lo tech sale primero); no decide si se publica o no."""
    return any(palabra in titulo_normalizado for palabra in PALABRAS_TECNOLOGIA)


def finalizar_oferta(prep):
    """FASE 2: decide y ejecuta lo que preparó preparar_oferta() --
    se publica sola, se manda a revisión, o se publica directo. Corre
    DESPUÉS de tener todas las ofertas de la corrida, para poder mandar
    a revisión primero las que traen foto."""
    oferta_id = prep["oferta_id"]
    texto = prep["texto"]
    texto_nuevo = prep["texto_nuevo"]
    url_imagen = prep["url_imagen"]
    dominio = prep["dominio"]
    asin = prep["asin"]

    # Lista negra: aunque tenga foto+precio+palabra permitida, si el título
    # trae ropa interior/lencería (decisión del admin) nunca publica sola.
    hay_prohibida = _titulo_en_lista_negra(prep["titulo_normalizado"])

    # Amazon JP: link dejado en su tienda a propósito, siempre revisión manual.
    revision_manual = prep.get("revision_manual", False)

    # Re-chequeo de antigüedad justo antes de publicar: la primera revisión
    # fue al escanear el mensaje, y entre eso y este punto la oferta puede
    # haber esperado en la cola. Una oferta vieja suele tener el precio ya
    # vencido, así que no se publica sola. (No aplica a las aprobaciones
    # manuales del admin: ahí decides tú.)
    fecha_mensaje = prep.get("fecha_mensaje")
    if fecha_mensaje and (datetime.now(timezone.utc) - fecha_mensaje) > timedelta(hours=MAX_ANTIGUEDAD_OFERTA_HORAS):
        print(f"[SKIP] {oferta_id}: la oferta superó {MAX_ANTIGUEDAD_OFERTA_HORAS}h mientras esperaba, "
              f"no se publica sola")
        return True  # se procesó (se decidió descartarla), cuenta para el tope por corrida

    # Lista blanca SOLO si el dueño la reactiva (USAR_LISTA_BLANCA = True en
    # config.py). Con el modelo de lista negra vigente, cualquier oferta
    # completa pasa sin necesidad de traer una palabra concreta.
    cumple_lista_blanca = (not USAR_LISTA_BLANCA) or any(
        palabra in prep["titulo_normalizado"] for palabra in PALABRAS_AUTO_PERMITIDAS
    )

    if MODO_REVISION and AUTO_PUBLICAR_SI_COMPLETA and url_imagen and dominio not in TIENDAS_SIEMPRE_MANUAL \
            and not prep["requiere_casillero"] \
            and not hay_prohibida \
            and not revision_manual \
            and cumple_lista_blanca:
        # Título y precio ya están garantizados en la fase 1 (si faltaba
        # alguno, se descartó ahí) -- con imagen también presente, la
        # oferta está completa y se publica sola, sin pasar por revisión.
        print(f"[OFERTA] {dominio} -> completa (imagen+título+precio), publicando automático ({oferta_id})")
        publicado = publicar_oferta_completa(texto_nuevo, url_imagen, texto_original=texto)
        if publicado:
            # El ASIN se bloquea SOLO después de confirmar que la oferta
            # salió de verdad. Antes se marcaba antes de publicar: si la
            # publicación fallaba, el producto quedaba bloqueado 12h sin
            # haberse publicado nunca.
            _marcar_asin_publicado(asin)
            registrar_auto_publicacion(oferta_id.split(":", 1)[0])
        else:
            print(f"[WARN] {oferta_id}: no se pudo publicar; el ASIN {asin} NO se bloquea")
    elif MODO_REVISION:
        motivo = "Amazon JP — revisión manual" if revision_manual \
            else "requiere casillero" if prep["requiere_casillero"] \
            else "requiere revisión manual (link)" if dominio in TIENDAS_SIEMPRE_MANUAL \
            else "lista negra" if hay_prohibida \
            else "sin imagen" if not url_imagen \
            else "sin palabra permitida" if USAR_LISTA_BLANCA \
            else "no cumple las condiciones de auto-publicación"
        print(f"[OFERTA] {dominio} -> {motivo}, enviada a revisión manual ({oferta_id})")
        # Mandar a revisión NO marca el ASIN: si no se publica, el producto
        # queda libre para volver a aparecer cuando quiera.
        enviar_para_revision(oferta_id, texto_nuevo, url_imagen, texto_original=texto, asin=asin,
                             exito_manual=prep.get("exito_manual", False),
                             auto_bloqueada=hay_prohibida,
                             cupones=prep.get("cupones"))
    else:
        print(f"[OFERTA] {dominio} -> publicando directo")
        publicado = publicar_oferta_completa(texto_nuevo, url_imagen, texto_original=texto)
        if publicado:
            _marcar_asin_publicado(asin)
            registrar_auto_publicacion(oferta_id.split(":", 1)[0])
        else:
            print(f"[WARN] {oferta_id}: no se pudo publicar; el ASIN {asin} NO se bloquea")
    return True  # sí contó como oferta procesada, para el tope por corrida


def procesar_mensaje(oferta_id, texto):
    """Prepara y finaliza en UN solo paso. La ruta manual (URL que manda
    el admin al bot) sigue usando esta; el escaneo de canales usa las dos
    fases por separado para poder ordenar la cola por foto."""
    prep = preparar_oferta(oferta_id, texto)
    if not prep:
        return None
    return finalizar_oferta(prep)


INTENTOS_LECTURA_CANAL = 3


def _leer_mensajes_canal(client, canal, ultimo_id):
    """Lee los mensajes nuevos de UN canal, sin tumbar la corrida si falla.

    Telegram a veces responde "internal issues" y Telethon agota sus
    reintentos internos con "ValueError: Request was unsuccessful 6 time(s)".
    Ese error no puede llevarse por delante toda la corrida: ni las ofertas
    que ya se prepararon de los otros canales, ni la publicación de la fase 2.
    Se reintenta aquí unas cuantas veces con espera creciente y, si sigue
    caído, se devuelve None para saltar SOLO este canal. Como su estado no
    avanza, esos mensajes se retoman en la próxima corrida.
    """
    for intento in range(1, INTENTOS_LECTURA_CANAL + 1):
        try:
            return list(client.iter_messages(canal, min_id=ultimo_id, limit=50))
        except Exception as e:
            print(f"[WARN] {canal}: no se pudo leer el historial "
                  f"(intento {intento}/{INTENTOS_LECTURA_CANAL}): {e}")
            if intento < INTENTOS_LECTURA_CANAL:
                time.sleep(20 * intento)  # 20s y luego 40s
    return None


def main():
    # 0. Limpia la cola de revisión: lo que lleva demasiado esperando ya no
    # sirve (el cupón o el precio vencieron). Se hace UNA vez por corrida,
    # antes de revisar respuestas del admin.
    limpiar_pendientes_viejos()

    # 0.1 Reintenta ofertas que fallaron al importar a Oferta Radar en
    # corridas anteriores (ej. errores 500 puntuales, caídas cortas).
    reintentar_pendientes()

    # 1. Revisa si el admin aprobó/descartó ofertas, o mandó una foto propia
    revisar_actividad_admin(
        publicar_oferta_completa,
        manual_func=procesar_mensaje,
        marcar_publicado_func=_marcar_asin_publicado,
        asin_publicado_func=_asin_ya_publicado,
    )

    # 1.5 Ofertas directas de AliExpress -- siempre a revisión manual,
    # nunca automático, aunque vengan completas (contenido nuevo sin validar).
    if ACTIVAR_BUSCADOR_ALIEXPRESS:
        estado_ali = cargar_estado()
        vistos = set(estado_ali.get("aliexpress_vistos", []))
        for oferta in obtener_ofertas_calientes():
            if oferta["id"] in vistos:
                print(f"[INFO] AliExpress {oferta['id']} ya se había enviado antes, se salta")
                continue
            print(f"[OFERTA] aliexpress.com (buscador) -> enviada a revisión ({oferta['id']})")
            enviado = enviar_para_revision(f"aliexpress_hot:{oferta['id']}", construir_texto(oferta), oferta["imagen"])
            if enviado:
                vistos.add(oferta["id"])
            else:
                print(f"[WARN] Oferta AliExpress {oferta['id']} no se pudo enviar, se reintenta en la próxima corrida")
        estado_ali["aliexpress_vistos"] = list(vistos)[-500:]  # no crece sin límite
        guardar_estado(estado_ali)

    # 2. Revisa canales por mensajes nuevos, respetando el tope por corrida
    # Cada canal tiene su propia cuota (CUOTA_POR_CANAL) -- los que más
    # rinden reciben más cupo, en vez de repartir parejo entre todos.
    # Solo se PREPARA durante el escaneo; la decisión/publicación corre
    # después (fase 2, más abajo) para poder ordenar la cola por foto.
    estado = cargar_estado()
    ofertas_procesadas = 0
    preparadas = []
    asins_en_vuelo = set()

    with TelegramClient(
        StringSession(SESSION), API_ID, API_HASH,
        connection_retries=8, retry_delay=3, timeout=20, request_retries=5,
        auto_reconnect=True,
        # El script solo hace iter_messages() puntual, nunca escucha eventos
        # en vivo -- sin esto, Telethon igual procesa TODO lo que publican
        # los canales en tiempo real de fondo (la cuenta es miembro de
        # todos), lo que con canales muy activos generaba una avalancha de
        # "Server sent a very old message"/"Too many messages had to be
        # ignored" y alargaba la corrida innecesariamente.
        receive_updates=False,
    ) as client:
        for canal in CANALES_ORIGEN:
            if ofertas_procesadas >= MAX_OFERTAS_POR_CORRIDA:
                print(f"[INFO] Tope de {MAX_OFERTAS_POR_CORRIDA} alcanzado, "
                      f"{canal} se revisa en la próxima corrida")
                break

            ultimo_id = estado.get(canal, 0)
            mensajes_nuevos = _leer_mensajes_canal(client, canal, ultimo_id)
            if mensajes_nuevos is None:
                print(f"[ERROR] {canal}: Telegram no respondió al leer el "
                      f"canal; se salta SOLO este canal (su estado no avanza, "
                      f"se retoma en la próxima corrida) y se sigue con los demás")
                continue

            if not mensajes_nuevos:
                print(f"[INFO] {canal}: sin mensajes nuevos")
                continue

            ofertas_de_este_canal = 0
            tope_por_canal = CUOTA_POR_CANAL.get(canal, 5)
            ultimo_evaluado = ultimo_id
            for msg in reversed(mensajes_nuevos):  # orden cronológico
                if ofertas_procesadas >= MAX_OFERTAS_POR_CORRIDA:
                    break
                if ofertas_de_este_canal >= tope_por_canal:
                    print(f"[INFO] {canal}: alcanzó su cuota de esta corrida "
                          f"({tope_por_canal}), sigue en la próxima")
                    break
                antiguedad = datetime.now(timezone.utc) - msg.date
                if antiguedad > timedelta(hours=MAX_ANTIGUEDAD_OFERTA_HORAS):
                    print(f"[SKIP] Mensaje {canal}:{msg.id} tiene "
                          f"{antiguedad.total_seconds() / 3600:.1f}h, "
                          f"posible oferta ya expirada, se descarta")
                    ultimo_evaluado = msg.id
                    continue
                if msg.raw_text:
                    oferta_id = f"{canal}:{msg.id}"
                    prep = preparar_oferta(oferta_id, msg.raw_text, asins_en_vuelo,
                                           fecha_mensaje=msg.date)
                    if prep:
                        preparadas.append(prep)
                        ofertas_procesadas += 1
                        ofertas_de_este_canal += 1
                ultimo_evaluado = msg.id

            # IMPORTANTE: NO reescribir la copia `estado` cargada al inicio de
            # `main()` -- durante esta corrida otras rutas ya actualizaron el
            # archivo con datos nuevos (p. ej. `_marcar_asin_publicado` guarda
            # los ASIN publicados, y `_publicar` suma pendientes para el canal
            # gratis). Guardar la copia vieja tal cual PISABA esos cambios y
            # dejaba sin efecto el bloqueo de duplicados por ASIN. Se refresca
            # el archivo y solo se fusiona la clave de este canal.
            estado = cargar_estado()
            estado[canal] = ultimo_evaluado
            guardar_estado(estado)

    # 2.5 FASE 2: se ejecutan las decisiones en orden -- PRIMERO las que
    # traen foto (es lo que más se revisa en el chat del admin), y al final
    # las sin foto (que igual se mandan marcadas como tales). Dentro de cada
    # grupo va primero la tecnología, para que no la tape la moda cuando la
    # corrida se llena. Si una falla, no tumba el resto de la corrida.
    preparadas.sort(key=lambda p: (p["url_imagen"] is None,
                                   not _es_tecnologia(p["titulo_normalizado"])))
    con_foto = sum(1 for p in preparadas if p["url_imagen"])
    tech = sum(1 for p in preparadas if _es_tecnologia(p["titulo_normalizado"]))
    print(f"[INFO] Fase 2: {len(preparadas)} oferta(s) preparadas "
          f"({con_foto} con foto, {len(preparadas) - con_foto} sin foto; "
          f"{tech} de tecnología) -- primero las con foto y, dentro de ellas, tecnología")
    for prep in preparadas:
        try:
            finalizar_oferta(prep)
        except Exception as e:
            print(f"[ERROR] Falló finalizar {prep['oferta_id']}, se sigue con las demás: {e}")

    # 3. Publica lo que ya cumplió el tiempo de espera para el canal gratis
    publicar_pendientes_gratis()

    # 4. Consolidado interno para WhatsApp: solo copia al chat privado del
    #    admin; no cambia lo que ya se publicó en Telegram/Facebook/web.
    try:
        enviar_digest_si_toca()
    except Exception as e:
        print(f"[WARN] consolidado WhatsApp: falló el envío: {e}")

    verificar_y_enviar_reporte(enviar_alerta)
    avisar_si_hubo_fallos()


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        avisar_corrida_caida(e)
        raise  # que GitHub Actions siga marcando la corrida como fallida
