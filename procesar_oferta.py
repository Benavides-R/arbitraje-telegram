"""
Funciones para:
1. Resolver un link que pasa por páginas intermedias hasta llegar a la tienda real
2. Extraer la foto oficial del producto desde la tienda
3. Ponerle tu logo encima antes de publicar
"""

import re
import io
import json
import html
import time
import requests
from pathlib import Path
from urllib.parse import quote, urljoin, urlsplit
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from config import DOMINIOS_TIENDA_FINAL, LOGO_PATH, REDES_SOCIALES_LINEAS
from estadisticas import registrar_imagen_origen, registrar_tiempo_navegador
from amazon_creators import obtener_item

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "es-US,es;q=0.9,en;q=0.8",
}


def es_tienda_final(url):
    return any(dominio in url for dominio in DOMINIOS_TIENDA_FINAL)


def tienda_de_url(url):
    """Tienda de un link, solo para saber qué logo ponerle a la foto.
    Devuelve None si no es una tienda con logo propio."""
    if not url:
        return None
    if "meli.la" in url or "mercadol.ink" in url or "mercadolibre." in url:
        return "mercadolibre.com"
    if "amazon." in url or "amzn.to" in url or "link.amazon" in url:
        return "amazon."
    if "exito.com" in url:
        return "exito.com"
    return None


def _decodificar_location(location):
    """Convierte el header Location a una URL segura de pedir.

    Algunos servidores (joylink.io, 17-dic-2026) mandan bytes latin-1 en
    Location (p. ej. 0xB0) y `requests` revienta al intentar decodificarlos
    como UTF-8 ("'utf-8' codec can't decode byte 0xb0..."). Aquí se
    reinterpreta como UTF-8 si se puede; si no, se deja como latin-1 y se
    escapa para poder pedirla."""
    loc = (location or "").strip()
    try:
        crudo = loc.encode("latin-1")
    except UnicodeEncodeError:
        crudo = None
    if crudo is not None:
        try:
            loc = crudo.decode("utf-8")
        except UnicodeDecodeError:
            loc = crudo.decode("latin-1")
    return quote(loc, safe=":/?#[]@!$&'()*+,;=%-._~")


def _seguir_redirects_simple(url, timeout=10, max_saltos=8):
    """Sigue redirects HTTP a mano (`allow_redirects=False`) para no tropezar
    con la decodificación UTF-8 que hace `requests` de headers Location que
    no vienen en UTF-8. La Session conserva cookies entre saltos."""
    with requests.Session() as sesion:
        actual = url
        for _ in range(max_saltos + 1):
            resp = sesion.get(actual, headers=HEADERS, timeout=timeout,
                              allow_redirects=False)
            location = resp.headers.get("location") \
                if resp.status_code in (301, 302, 303, 307, 308) else None
            if location:
                actual = urljoin(actual, _decodificar_location(location))
                continue
            return resp.url
        return actual


def resolver_link_final(url):
    """
    Sigue redirects hasta llegar a la tienda real.
    Intenta primero con un request simple (rápido, cubre la mayoría de casos:
    sitio propio con redirect de servidor). Si no llega a un dominio de
    tienda conocido, intenta con navegador headless (cubre redirects hechos
    con JavaScript, típico de páginas "landing" antes del link final).
    Nota: links de Facebook son los más propensos a fallar aquí -- Facebook
    bloquea navegación automatizada agresivamente.
    """
    # Intento 1: redirect simple por HTTP (siguiendo Location a mano para
    # tolerar headers con bytes latin-1 que `requests` no sabe decodificar)
    try:
        final = _seguir_redirects_simple(url)
        if es_tienda_final(final):
            return final
    except Exception as e:
        print(f"[WARN] Redirect simple falló para {url}: {e}")

    # Intento 2: navegador headless, para redirects hechos con JS
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(extra_http_headers=HEADERS)
            page.goto(url, timeout=30000, wait_until="domcontentloaded")
            page.wait_for_timeout(2000)

            if es_tienda_final(page.url):
                resultado = page.url
            else:
                # busca un enlace clicable que ya apunte a una tienda conocida
                resultado = None
                for enlace in page.query_selector_all("a"):
                    href = enlace.get_attribute("href") or ""
                    if es_tienda_final(href):
                        resultado = href
                        break

            browser.close()
            return resultado
    except Exception as e:
        print(f"[WARN] Resolución con navegador falló para {url}: {e}")
        return None


_PATRONES_IMAGEN_INVALIDA = re.compile(
    r"(sprite|icon|loading|transparent-pixel|grey-pixel|nav-sprite|"
    r"gift-card|logo|placeholder)",
    re.IGNORECASE,
)


def _es_imagen_valida(url):
    """Filtro de seguridad: rechaza iconos, sprites de navegación, logos
    y placeholders -- solo deja pasar lo que parece una foto real de
    producto. Nunca acepta nada que no sea una URL http(s)."""
    if not url or not isinstance(url, str) or not url.startswith("http"):
        return False
    return not _PATRONES_IMAGEN_INVALIDA.search(url)


# Catálogo público de Éxito. La ficha www.exito.com está detrás de
# Cloudflare y devuelve 403 a los servidores, pero el catálogo que alimenta
# esa MISMA ficha vive en el dominio de VTEX y sí responde: entrega el
# nombre, el precio de lista y la foto oficial (servida por su CDN
# vteximg.com.br). Se consulta por el ID del producto, que ya viene en el
# link (-<id>/p), así que no hay que buscar ni adivinar nada.
_EXITO_CATALOGOS = (
    "https://exitocol.vtexcommercestable.com.br"
    "/api/catalog_system/pub/products/search",
    "https://exitocol.myvtex.com"
    "/api/catalog_system/pub/products/search",
)


def datos_producto_exito(url_tienda):
    """Nombre y foto oficiales de un producto de Éxito, sacados de su
    catálogo VTEX (la misma data que muestra exito.com).

    Devuelve {"titulo": str|None, "imagen": str|None}, o None si el link no
    trae ID de producto o el catálogo no responde. Se pide con el link
    LIMPIO, sin tag de afiliado, igual que las fotos de Amazon/MercadoLibre:
    la petición automática no debe contar como un clic.
    """
    m = re.search(r"-(\d{4,})/p(?:$|[/?#])", url_tienda or "")
    if not m:
        return None
    id_producto = m.group(1)

    productos = None
    error = None
    for catalogo in _EXITO_CATALOGOS:
        try:
            resp = requests.get(
                catalogo,
                params={"fq": f"productId:{id_producto}"},
                headers=HEADERS,
                timeout=10,
            )
            if resp.status_code == 200:
                productos = resp.json()
                break
            error = f"HTTP {resp.status_code}"
        except Exception as e:
            error = str(e)
    if productos is None:
        print(f"[WARN] Catálogo de Éxito no respondió para el producto "
              f"{id_producto}: {error}")
        return None

    if not isinstance(productos, list) or not productos:
        return None
    producto = productos[0]
    titulo = re.sub(r"\s+", " ", str(producto.get("productName") or "")).strip() or None

    imagen = None
    for item in producto.get("items") or []:
        for img in item.get("images") or []:
            candidata = img.get("imageUrl")
            if _es_imagen_valida(candidata):
                imagen = candidata
                break
        if imagen:
            break

    if imagen:
        _registrar_origen_seguro("catalogo_exito")
    return {"titulo": titulo, "imagen": imagen}


def _imagen_desde_json_ld(html_texto):
    """Busca bloques <script type="application/ld+json"> con un campo
    "image" -- lo usan las páginas de producto que siguen el estándar
    schema.org/Product (Amazon lo trae en varias plantillas)."""
    for bloque in re.findall(
        r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        html_texto, re.DOTALL | re.IGNORECASE,
    ):
        try:
            data = json.loads(bloque.strip())
        except Exception:
            continue
        for item in (data if isinstance(data, list) else [data]):
            if not isinstance(item, dict):
                continue
            imagen = item.get("image")
            if isinstance(imagen, list) and imagen:
                imagen = imagen[0]
            if isinstance(imagen, dict):
                imagen = imagen.get("url")
            if _es_imagen_valida(imagen):
                return imagen
    return None


def _imagen_desde_galeria_amazon(html_texto):
    """Busca el atributo data-a-dynamic-image que Amazon incrusta en el
    HTML del producto -- es un diccionario {url: [ancho, alto]} con TODAS
    las resoluciones disponibles de la imagen PRINCIPAL (no de productos
    relacionados). Se elige la de mayor resolución -- las miniaturas de
    navegación no sirven para publicar."""
    match = re.search(r'data-a-dynamic-image="([^"]+)"', html_texto)
    if not match:
        return None
    try:
        mapa = json.loads(html.unescape(match.group(1)))
    except Exception:
        return None

    mejor_url, mejor_area = None, 0
    for url, dimensiones in mapa.items():
        if not _es_imagen_valida(url):
            continue
        area = dimensiones[0] * dimensiones[1] if isinstance(dimensiones, list) and len(dimensiones) == 2 else 0
        if area >= mejor_area:
            mejor_area, mejor_url = area, url
    return mejor_url


def _es_captcha_amazon(texto_html):
    """True cuando la respuesta de Amazon es su desafío "no eres un robot"
    en vez de la página del producto (bloqueo por IP -- típico desde las
    IPs de GitHub Actions). Sirve para contarlo aparte en las estadísticas:
    si domina "captcha", el problema es la IP y ningún truco de navegador
    lo arregla; si domina "fallo", sí vale la pena seguir afinando."""
    bajo = texto_html.lower()
    return any(m in bajo for m in (
        "validatecaptcha", "cvf_captcha", "api-services-support@amazon",
        "type the characters you see", "not a robot", "no es un robot",
    ))


def _extraer_por_html(url_tienda):
    """Intento A→C sobre el HTML que el servidor devuelve tal cual (sin
    navegador): og:image, JSON-LD y galería de Amazon. Rápido y es lo que
    más funciona cuando Amazon no bloquea la IP. Devuelve (imagen, captcha):
    captcha=True cuando respondieron con el desafío de robot."""
    try:
        resp = requests.get(url_tienda, headers=HEADERS, timeout=15)
        texto_html = resp.text

        if _es_captcha_amazon(texto_html):
            print(f"[CAPTCHA] Amazon devolvió el desafío de robot ({url_tienda})")
            return None, True

        match = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)', texto_html)
        if match and _es_imagen_valida(match.group(1)):
            return match.group(1), False

        candidato = _imagen_desde_json_ld(texto_html)
        if candidato:
            return candidato, False

        candidato = _imagen_desde_galeria_amazon(texto_html)
        if candidato:
            return candidato, False
    except Exception as e:
        print(f"[WARN] Request simple para imagen falló ({url_tienda}): {e}")
    return None, False


def _extraer_por_navegador(url_tienda):
    """Intento D con navegador headless (último recurso). Devuelve
    (imagen, hubo_error, captcha): hubo_error=True cuando la excepción vino
    de la infraestructura del navegador (chromium no arrancó, timeout, ...),
    que es el único caso donde reintentarlo merece la pena; captcha=True
    cuando Amazon mostró su desafío de robot (bloqueo por IP -- reintentar
    no sirve, hay que cambiar de IP o usar la API oficial)."""
    inicio = time.time()
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=["--disable-blink-features=AutomationControlled"],
            )
            # UA alineado a la versión REAL de chromium instalado: si el UA
            # dice otra versión que los client-hints (sec-ch-ua), Amazon lo
            # toma como señal de automatización de una sola mirada.
            version_mayor = (browser.version or "").split(".")[0] or "140"
            ua_navegador = (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                f"(KHTML, like Gecko) Chrome/{version_mayor}.0.0.0 Safari/537.36"
            )
            page = browser.new_page(
                user_agent=ua_navegador,
                extra_http_headers={**HEADERS, "User-Agent": ua_navegador},
                viewport={"width": 1366, "height": 900},
                locale="es-US",
            )
            # Sin esto, navigator.webdriver=true delata el navegador
            # automatizado en las pruebas de bot de Amazon.
            page.add_init_script(
                "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
            )
            page.goto(url_tienda, timeout=30000, wait_until="load")
            page.wait_for_timeout(2500)

            html_render = page.content()
            if _es_captcha_amazon(html_render):
                print(f"[CAPTCHA] El navegador recibió el desafío de robot ({url_tienda})")
                browser.close()
                return None, False, True

            contenido = None
            elemento = page.query_selector('meta[property="og:image"]')
            if elemento:
                candidato = elemento.get_attribute("content")
                if _es_imagen_valida(candidato):
                    contenido = candidato

            if not contenido:
                # Con la página ya renderizada por JS, reintenta B y C sobre
                # el HTML final (a veces solo aparecen después de cargar).
                contenido = _imagen_desde_json_ld(html_render) or _imagen_desde_galeria_amazon(html_render)

            if not contenido:
                for selector in ["#landingImage", "#imgBlkFront", ".a-dynamic-image"]:
                    img = page.query_selector(selector)
                    if img:
                        candidato = img.get_attribute("src")
                        if _es_imagen_valida(candidato):
                            contenido = candidato
                            break

            browser.close()
            return contenido, False, False
    except Exception as e:
        print(f"[WARN] No se pudo extraer imagen con navegador ({url_tienda}): {e}")
        return None, True, False
    finally:
        # Métrica de duración: cuánto tiempo real consume el navegador por
        # corrida -- alimenta la decisión de si conviene saltarlo/simplificarlo.
        registrar_tiempo_navegador(time.time() - inicio)


# MercadoLibre bloquea la ficha de producto a los navegadores que vienen de
# servidores (redirige a /gz/account-verification). Pero MELI SÍ entrega la
# página pública con su og:image cuando la petición viene de un bot de vista
# previa (el que usan Telegram/Twitter para armar las tarjetas de link): esa
# es exactamente la foto oficial del producto, la misma que muestra la ficha.
_UA_VISTA_PREVIA = "TelegramBot (like TwitterBot)"


def _es_link_meli(url):
    host = urlsplit(url or "").netloc.lower()
    return (
        "mercadolibre." in host
        or host == "meli.la" or host.endswith(".meli.la")
        or host == "mercadol.ink" or host.endswith(".mercadol.ink")
    )


def _imagen_og_meli(url_tienda):
    """Foto oficial de una ficha de MELI leída de su og:image, pidiendo la
    página como bot de vista previa. Devuelve None si MELI responde el muro
    de verificación o si lo que viene no es una foto de producto."""
    try:
        resp = requests.get(
            url_tienda,
            headers={**HEADERS, "User-Agent": _UA_VISTA_PREVIA},
            timeout=15,
        )
        if resp.status_code != 200 or "/gz/account-verification" in resp.url:
            return None
        m = re.search(
            r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)',
            resp.text,
        )
        candidata = m.group(1) if m else None
        # Solo fotos del CDN de productos (D_NQ_NP...). Fuera de eso MELI
        # devuelve logos/banners de su frontend para páginas sin foto.
        if (candidata and _es_imagen_valida(candidata)
                and "mlstatic.com" in candidata and "/D_" in candidata):
            return candidata
    except Exception as e:
        print(f"[WARN] Foto de MELI con UA de vista previa falló ({url_tienda}): {e}")
    return None


def extraer_imagen_producto(url_tienda):
    """
    Extrae la URL de la foto oficial del producto, probando varias fuentes
    en orden (A→D), todas sacadas de la MISMA página del producto -- nunca
    se busca una imagen en Google/Pexels/Pixabay ni en ningún sitio externo,
    así que lo que se encuentra siempre pertenece de verdad a esa oferta,
    o si no se encuentra nada confiable, se devuelve None (va a revisión
    manual en vez de arriesgar una imagen que no corresponde):
      A) meta og:image
      B) JSON-LD (schema.org/Product)
      C) galería embebida de Amazon (data-a-dynamic-image), la de mayor resolución
      D) selectores HTML de la imagen principal (con navegador, último recurso)

    En MELI se prueba primero su og:image con el UA de un bot de vista previa
    (ver `_imagen_og_meli`): su ficha redirige a /gz/account-verification a
    los navegadores que llegan desde servidores, pero al bot de vista previa
    le entrega la página pública con la foto oficial.

    Si el primer par (HTML simple → navegador) falla SIN captcha en el
    HTML, espera 5s y repite -- hay días donde el primer intento se
    bloquea de forma transitoria y el reintento sí pasa (la extracción
    histórica variaba de 0% a 94% según el día). Si el HTML ya dio
    captcha, NO se reintenta: repetir 5s después casi nunca gana (la
    captcha es por IP y dura minutos) y solo alargaba la corrida. El
    navegador solo se relanza si antes ERRO (infraestructura caída), no
    si simplemente no halló imagen.

    Cada resultado queda registrado en estadísticas: html / navegador /
    navegador_tras_captcha (el navegador ganó DESPUÉS de que el HTML ligero
    ya dio captcha -- el dato que mide cuánto costaría saltárselo) /
    captcha (Amazon devolvió el desafío "no eres un robot" -- bloqueo por
    IP) / fallo, más los segundos totales consumidos por el navegador
    (tiempo_navegador), para poder medir la tasa de éxito día a día y
    decidir con números si el cuello de botella es la IP o el navegador.
    """
    vio_captcha = False        # cualquier intento (bucket final)
    captcha_en_html = False    # solo el HTML ligero (costo de la opción "A")

    # MercadoLibre: su og:image pedido como bot de vista previa (ver
    # `_imagen_og_meli`). Se intenta antes del HTML normal porque ese camino
    # casi siempre cae en el muro de verificación desde servidores.
    if _es_link_meli(url_tienda):
        imagen = _imagen_og_meli(url_tienda)
        if imagen:
            _registrar_origen_seguro("meli_vista_previa")
            return imagen

    # Fuente oficial: Amazon Creators API (credenciales v3.1). Si no hay
    # credenciales, el ASIN no existe o la API falla, devuelve None y todo
    # sigue exactamente como antes (HTML -> navegador -> ASIN).
    m_asin = re.search(r"/dp/([A-Z0-9]{10})", url_tienda or "")
    if m_asin:
        datos_api = obtener_item(m_asin.group(1))
        if datos_api and datos_api.get("imagen") and _es_imagen_valida(datos_api["imagen"]):
            _registrar_origen_seguro("api_creators")
            return datos_api["imagen"]

    imagen, captcha = _extraer_por_html(url_tienda)
    if imagen:
        _registrar_origen_seguro("html")
        return imagen
    vio_captcha = vio_captcha or captcha
    captcha_en_html = captcha_en_html or captcha

    imagen, error_navegador, captcha = _extraer_por_navegador(url_tienda)
    if imagen:
        _registrar_origen_seguro("navegador_tras_captcha" if captcha_en_html else "navegador")
        return imagen
    vio_captcha = vio_captcha or captcha

    # Reintento del par completo tras una pausa corta -- SOLO si el HTML
    # ligero no dio captcha. Si Amazon ya retó ese request, repetirlo 5s
    # después casi nunca gana (la captcha es por IP y dura minutos); solo
    # alarga la corrida. Si fue el navegador el retado (no el HTML), el
    # reintento SÍ vale la pena y se hace igual que antes.
    if not captcha_en_html:
        time.sleep(5)
        imagen, captcha = _extraer_por_html(url_tienda)
        if imagen:
            _registrar_origen_seguro("html")
            return imagen
        vio_captcha = vio_captcha or captcha
        captcha_en_html = captcha_en_html or captcha

    if error_navegador:
        imagen, _, captcha = _extraer_por_navegador(url_tienda)
        if imagen:
            _registrar_origen_seguro("navegador_tras_captcha" if captcha_en_html else "navegador")
            return imagen
        vio_captcha = vio_captcha or captcha

    # Último recurso: Amazon publica la foto principal en una URL estable
    # por ASIN, sin pasar por la página del producto. Sirve cuando el
    # servidor de GitHub está bloqueado con captcha (pasa seguido) y evita
    # mandar a revisión una oferta que sí tiene foto buena.
    imagen = _imagen_por_asin(url_tienda)
    if imagen:
        _registrar_origen_seguro("asin")
        return imagen

    _registrar_origen_seguro("captcha" if vio_captcha else "fallo")
    return None


def _imagen_por_asin(url_tienda):
    """Foto principal de Amazon por ASIN, sin abrir la página del producto.

    La URL m.media-amazon.com/images/P/<ASIN>.01._SCLZZZZZZZ_.jpg es
    estable y responde aunque amazon.com dé captcha. Devuelve la URL solo
    si es una imagen real: cuando el ASIN no tiene foto, Amazon responde
    un gif de 43 bytes (el "sin imagen"), que se descarta."""
    match = re.search(r"/(?:dp|gp/product)/([A-Z0-9]{10})", url_tienda or "", re.IGNORECASE)
    if not match:
        return None

    asin = match.group(1).upper()
    url = f"https://m.media-amazon.com/images/P/{asin}.01._SCLZZZZZZZ_.jpg"
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
    except Exception:
        return None

    if resp.status_code != 200:
        return None
    if not resp.headers.get("Content-Type", "").lower().startswith("image"):
        return None
    if len(resp.content) < 2000:
        return None  # gif de "sin imagen" (43 bytes)
    return url


def _registrar_origen_seguro(origen):
    """La métrica de extracción NUNCA debe tumbar la oferta -- si el
    archivo de estadísticas falla, se ignora silenciosamente."""
    try:
        registrar_imagen_origen(origen)
    except Exception:
        pass



TAMANO_ESTANDAR = 1100  # todas las ofertas quedan exactamente en este tamaño


def _normalizar_tamano(imagen):
    """
    Formato fijo 1100x1100, cuadrado 1:1, para TODAS las ofertas -- el
    producto se escala para verse lo más grande posible dentro del
    cuadrado (se agranda si la foto original es chica, se achica si es
    grande), sin recortar nunca nada y sin deformar, centrado, con fondo
    blanco limpio.
    """
    imagen = imagen.convert("RGBA")
    ancho, alto = imagen.size
    escala = min(TAMANO_ESTANDAR / ancho, TAMANO_ESTANDAR / alto)
    nuevo_ancho, nuevo_alto = round(ancho * escala), round(alto * escala)
    imagen = imagen.resize((nuevo_ancho, nuevo_alto), Image.LANCZOS)

    lienzo = Image.new("RGBA", (TAMANO_ESTANDAR, TAMANO_ESTANDAR), (255, 255, 255, 255))
    posicion = ((TAMANO_ESTANDAR - nuevo_ancho) // 2, (TAMANO_ESTANDAR - nuevo_alto) // 2)
    lienzo.paste(imagen, posicion, imagen)
    return lienzo


# Tipografías propias (2026-11-21). Van en el repo para que el runner de
# GitHub Actions las tenga siempre, sin depender de lo que traiga Ubuntu.
#   - Precio: Archivo Black (súper gruesa, se lee desde lejos).
#   - Redes: Poppins SemiBold (más limpia que DejaVu).
# Si un archivo faltara, se cae a las fuentes del sistema y luego a la de
# Pillow: la oferta nunca se pierde por esto.
_RUTA_FUENTES = Path(__file__).resolve().parent / "assets" / "fuentes"

_FUENTES_PROPIAS = {
    "precio": ["ArchivoBlack-Regular.ttf"],
    "redes": ["Poppins-SemiBold.ttf", "Poppins-Bold.ttf"],
}


def _cargar_fuente(tamano, estilo=None):
    """Fuente para el texto de la imagen.

    estilo="precio" -> Archivo Black; estilo="redes" -> Poppins. Con
    estilo=None (o si el archivo no está) usa las bold del sistema, como
    antes.
    """
    for nombre in _FUENTES_PROPIAS.get(estilo, []):
        try:
            return ImageFont.truetype(str(_RUTA_FUENTES / nombre), tamano)
        except Exception:
            continue
    rutas_posibles = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ]
    for ruta in rutas_posibles:
        try:
            return ImageFont.truetype(ruta, tamano)
        except Exception:
            continue
    return ImageFont.load_default()


# Logos de tienda que se pegan arriba a la derecha de la foto, para que se
# vea de un vistazo si la oferta es de Amazon, MercadoLibre o Éxito.
_TIENDAS_CON_LOGO = {
    "amazon.": "amazon",
    "mercadolibre.com": "mercadolibre",
    "exito.com": "exito",
}
_RUTA_LOGOS_TIENDA = Path(__file__).resolve().parent / "assets" / "tiendas"


# Anillo de color de cada tienda en su pastilla (2026-11-21).
_COLORES_TIENDA = {
    "amazon": (255, 153, 0),         # naranja Amazon
    "mercadolibre": (52, 131, 250),  # azul MercadoLibre
    "exito": (255, 232, 0),          # amarillo Éxito
}

# Rango de precio -> (relleno, borde) del badge. El corte es el precio en
# pesos: menos de 30.000, 50.000, 100.000, 200.000 y de ahi para arriba.
# 2026-11-22: de 3 tramos a 5, para que el color diga el rango de un vistazo
# (verde hoja -> verde esmeralda -> naranja -> vino -> indigo con dorado).
# Todos los rellenos dan al menos 5:1 de contraste con la letra blanca.
_COLORES_PRECIO = (
    (30_000, (22, 128, 61), (134, 239, 172)),    # verde hoja
    (50_000, (6, 120, 86), (52, 211, 153)),      # verde esmeralda
    (100_000, (194, 65, 12), (251, 191, 36)),    # naranja
    (200_000, (139, 30, 30), (248, 113, 113)),   # vino
)
_COLOR_PRECIO_CARO = ((49, 46, 129), (250, 204, 21))   # indigo + borde dorado
_COLOR_PRECIO_NEUTRO = ((15, 15, 15), (255, 176, 32))  # sin dato: como antes

_RE_PRECIO_COP = re.compile(r"(\d[\d.,\s]*)\s*COP", re.IGNORECASE)


def _oscurecer(color, factor=0.72):
    """Version mas oscura de un color, para el degradado de las pastillas."""
    return tuple(max(0, min(255, round(c * factor))) for c in color[:3])


def _degradado_vertical(ancho, alto, color_arriba, color_abajo):
    """Degradado suave de arriba a abajo (le da volumen a la pastilla)."""
    ancho, alto = max(1, int(ancho)), max(2, int(alto))
    franja = Image.new("RGBA", (1, alto))
    for y in range(alto):
        t = y / (alto - 1)
        color = tuple(round(a + (b - a) * t) for a, b in zip(color_arriba, color_abajo))
        franja.putpixel((0, y), color + (255,))
    return franja.resize((ancho, alto), Image.BILINEAR)


def _pastilla(ancho, alto, radio, color_arriba, color_abajo, borde=None, grosor_borde=3):
    """Pastilla redondeada con degradado, recortada con su propia mascara."""
    ancho, alto = max(1, int(ancho)), max(1, int(alto))
    capa = _degradado_vertical(ancho, alto, color_arriba, color_abajo)
    mascara = Image.new("L", (ancho, alto), 0)
    ImageDraw.Draw(mascara).rounded_rectangle(
        (0, 0, ancho - 1, alto - 1), radius=radio, fill=255
    )
    capa.putalpha(mascara)
    if borde:
        ImageDraw.Draw(capa).rounded_rectangle(
            (0, 0, ancho - 1, alto - 1), radius=radio,
            outline=borde, width=grosor_borde,
        )
    return capa


def _pegar_con_sombra(producto, capa, x, y, desplazamiento=(4, 6), desenfoque=8, opacidad=110):
    """Pega una capa RGBA con una sombra suave detras (le da volumen)."""
    alfa = capa.getchannel("A").point(lambda v: v * opacidad // 255)
    sombra = Image.new("RGBA", capa.size, (0, 0, 0, 0))
    sombra.putalpha(alfa)
    sombra = sombra.filter(ImageFilter.GaussianBlur(desenfoque))
    producto.alpha_composite(sombra, (x + desplazamiento[0], y + desplazamiento[1]))
    producto.alpha_composite(capa, (x, y))


def _precio_en_cop(precio_texto):
    """Monto en pesos a partir del texto del canal ("$45.900 COP").

    Devuelve None si el texto no dice COP o si no hay un numero legible: en
    ese caso el badge usa el color neutro de siempre. Nunca se inventa un
    rango.
    """
    if not precio_texto:
        return None
    texto = str(precio_texto)
    if "cop" not in texto.lower():
        return None
    coincidencias = _RE_PRECIO_COP.findall(texto)
    if not coincidencias:
        return None
    digitos = re.sub(r"\D", "", coincidencias[-1])
    return int(digitos) if digitos else None


def _colores_precio(valor_cop):
    """(relleno, borde) del badge segun el precio: muy barato, barato,
    medio, caro o premium (5 tramos desde 2026-11-22)."""
    if valor_cop is None:
        return _COLOR_PRECIO_NEUTRO
    for tope, relleno, borde in _COLORES_PRECIO:
        if valor_cop < tope:
            return relleno, borde
    return _COLOR_PRECIO_CARO


def _dibujar_marca_tienda(producto, tienda=None):
    """Logo de la tienda en una pastilla blanca, esquina superior derecha.
    Va ahi porque la superior izquierda ya la ocupa el precio, la inferior
    izquierda las redes y la inferior derecha el logo de Benatechs.

    2026-11-21: pastilla con degradado suave y anillo del color de la tienda
    (naranja Amazon, azul MercadoLibre), logo un poco mas grande y sombra
    mas suave: se distingue de un vistazo y se ve mas moderna.
    """
    nombre = _TIENDAS_CON_LOGO.get(tienda)
    if not nombre:
        return
    ruta = _RUTA_LOGOS_TIENDA / f"{nombre}.png"
    if not ruta.exists():
        return  # sin asset no se rompe nada: la oferta sale igual
    try:
        marca = Image.open(ruta).convert("RGBA")

        alto_logo = max(22, int(producto.width * 0.062))
        ancho_logo = max(1, round(marca.width * (alto_logo / marca.height)))
        marca = marca.resize((ancho_logo, alto_logo), Image.LANCZOS)

        pad_x = max(10, int(alto_logo * 0.34))
        pad_y = max(8, int(alto_logo * 0.26))
        ancho_pastilla = ancho_logo + pad_x * 2
        alto_pastilla = alto_logo + pad_y * 2
        margen = 24
        x = producto.width - ancho_pastilla - margen
        y = margen

        pastilla = _pastilla(
            ancho_pastilla, alto_pastilla,
            radio=alto_pastilla // 2,
            color_arriba=(255, 255, 255),
            color_abajo=(236, 236, 240),
            borde=_COLORES_TIENDA.get(nombre, (205, 205, 205)),
            grosor_borde=max(2, int(alto_logo * 0.06)),
        )
        _pegar_con_sombra(producto, pastilla, x, y, desenfoque=7, opacidad=95)
        producto.alpha_composite(marca, (x + pad_x, y + pad_y))
    except Exception as e:
        print(f"[WARN] No se pudo poner el logo de {tienda}: {e}")


def _dibujar_badge_precio(producto, precio_texto):
    """Badge con el precio en grande, esquina superior izquierda.

    Color por rango (2026-11-22, 5 tramos):
      - menos de $30.000  -> verde hoja
      - menos de $50.000  -> verde esmeralda
      - menos de $100.000 -> naranja
      - menos de $200.000 -> vino
      - $200.000 o mas    -> indigo con borde dorado
    Si el texto no trae "COP" queda el color neutro de siempre (nunca se
    inventa un rango).
    """
    if not precio_texto:
        return
    draw = ImageDraw.Draw(producto, "RGBA")
    fuente = _cargar_fuente(int(producto.width * 0.062), estilo="precio")

    relleno, borde = _colores_precio(_precio_en_cop(precio_texto))

    padding_x, padding_y = 30, 18
    caja = draw.textbbox((0, 0), precio_texto, font=fuente)
    ancho_texto = caja[2] - caja[0]
    alto_texto = caja[3] - caja[1]

    margen = 24
    ancho = ancho_texto + padding_x * 2
    alto = alto_texto + padding_y * 2
    radio = min(alto // 2, 36)

    pastilla = _pastilla(
        ancho, alto, radio,
        color_arriba=relleno,
        color_abajo=_oscurecer(relleno, 0.68),
        borde=borde,
        grosor_borde=4,
    )
    _pegar_con_sombra(
        producto, pastilla, margen, margen,
        desplazamiento=(4, 6), desenfoque=9, opacidad=120,
    )

    draw = ImageDraw.Draw(producto, "RGBA")
    draw.text(
        (margen + padding_x, margen + padding_y - caja[1]),
        precio_texto, font=fuente, fill=(255, 255, 255, 255),
    )


def _dibujar_redes_sociales(producto):
    """Tus redes sociales, abajo a la izquierda -- configurable en
    config.py (REDES_SOCIALES_LINEAS); si esta vacio, no dibuja nada.

    2026-11-21: Poppins SemiBold con contorno grueso y sombra suave (antes
    era DejaVu con 8 copias del texto alrededor).
    """
    if not REDES_SOCIALES_LINEAS:
        return
    draw = ImageDraw.Draw(producto, "RGBA")
    tamano_fuente = int(producto.width * 0.030)
    fuente = _cargar_fuente(tamano_fuente, estilo="redes")
    contorno = max(2, round(tamano_fuente * 0.10))

    margen = 22
    interlineado = int(tamano_fuente * 1.42)
    y = producto.height - margen - interlineado * len(REDES_SOCIALES_LINEAS)

    for linea in REDES_SOCIALES_LINEAS:
        x = margen
        # Sombra suave + contorno negro + relleno blanco: se lee sobre
        # cualquier fondo, claro u oscuro.
        draw.text(
            (x + 2, y + 2), linea, font=fuente, fill=(0, 0, 0, 120),
            stroke_width=contorno, stroke_fill=(0, 0, 0, 120),
        )
        draw.text(
            (x, y), linea, font=fuente, fill=(255, 255, 255, 255),
            stroke_width=contorno, stroke_fill=(0, 0, 0, 235),
        )
        y += interlineado


def aplicar_logo_a_bytes(imagen_bytes_original, precio_texto=None, tienda=None):
    """
    Toma los bytes de una imagen (ya descargada, ej. la que tú subes a mano),
    la encaja completa con un margen blanco mínimo (sin recortar ni deformar), y le agrega el
    badge de precio (si se pasa), tus redes sociales, tu logo y el logo de la
    tienda (Amazon / MercadoLibre) arriba a la derecha.
    """
    try:
        producto = Image.open(io.BytesIO(imagen_bytes_original)).convert("RGBA")
        producto = _normalizar_tamano(producto)

        _dibujar_badge_precio(producto, precio_texto)
        _dibujar_marca_tienda(producto, tienda)
        _dibujar_redes_sociales(producto)

        logo = Image.open(LOGO_PATH).convert("RGBA")
        ancho_logo = int(producto.width * 0.18)
        alto_logo = int(logo.height * (ancho_logo / logo.width))
        logo = logo.resize((ancho_logo, alto_logo))

        posicion = (producto.width - ancho_logo - 15, producto.height - alto_logo - 15)
        producto.paste(logo, posicion, logo)

        buffer = io.BytesIO()
        producto.convert("RGB").save(buffer, format="JPEG", quality=90)
        buffer.seek(0)
        return buffer
    except Exception as e:
        print(f"[WARN] No se pudo aplicar el logo a la imagen: {e}")
        return None


# La descarga de la foto puede fallar por un hipo de DNS/red del runner
# (pasó el 18-nov-2026 con m.media-amazon.com: "Failed to resolve"). Antes
# se rendía al primer intento y la oferta salía sin foto; ahora se
# reintenta 3 veces con esperas cortas, porque esos hipos duran segundos.
_INTENTOS_IMAGEN = 4           # 1 descarga + 3 reintentos
_ESPERAS_IMAGEN = (1, 4, 10)   # segundos entre intento e intento


def preparar_imagen_con_logo(url_imagen_producto, precio_texto=None, tienda=None):
    """
    Descarga la imagen del producto desde una URL y le superpone tu logo
    (versión automática, para las imágenes que el sistema extrae solo).

    Reintenta la descarga ante fallos de red/DNS (3 reintentos: 1s, 4s,
    10s). Un 4xx que no sea 429 no se reintenta: esa URL ya no sirve. Si
    aun así no se puede, devuelve None y la oferta sale sin foto.
    """
    ultimo_error = None
    for intento in range(1, _INTENTOS_IMAGEN + 1):
        try:
            img_resp = requests.get(url_imagen_producto, headers=HEADERS, timeout=15)
            img_resp.raise_for_status()
        except requests.HTTPError as e:
            codigo = getattr(e.response, "status_code", 0)
            # 404/403 no se arreglan reintentando; 5xx y 429 sí.
            if codigo and codigo < 500 and codigo != 429:
                print(f"[WARN] La imagen del producto dio HTTP {codigo}; "
                      f"no se reintenta, la oferta saldrá sin foto.")
                return None
            ultimo_error = e
        except Exception as e:
            ultimo_error = e
        else:
            return aplicar_logo_a_bytes(img_resp.content, precio_texto=precio_texto, tienda=tienda)

        if intento < _INTENTOS_IMAGEN:
            espera = _ESPERAS_IMAGEN[intento - 1]
            print(f"[WARN] No se pudo descargar la imagen del producto "
                  f"(intento {intento}/{_INTENTOS_IMAGEN}): {ultimo_error}. "
                  f"Reintentando en {espera}s...")
            time.sleep(espera)

    print(f"[WARN] No se pudo descargar la imagen del producto tras "
          f"{_INTENTOS_IMAGEN} intentos: {ultimo_error}")
    return None
