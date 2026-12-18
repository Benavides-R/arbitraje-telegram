"""Consolidado interno para WhatsApp.

Qué hace (y qué NO hace):
- NO cambia ni retrasa nada de lo que el bot ya publica en Telegram, Facebook
  o la web. Es solo una copia de lectura.
- Cada oferta que se publica con éxito se anota aquí (título, precio, cupón,
  link y foto).
- Cada `WHATSAPP_DIGEST_INTERVALO_MINUTOS` (60 = cada hora) el bot manda al
  chat privado del admin: primero el encabezado "🟢 Ofertas para WhatsApp" y
  luego cada oferta como foto real con su texto completo de caption (título,
  precio, cupón y link) listo para copiar y pegar en el canal de WhatsApp.
  Si la foto no se puede descargar/enviar, o el texto no cabe en el caption
  de 1024 caracteres, la oferta igual llega completa como texto.
- Si algo falla en este módulo, se avisa en el log y la publicación normal
  sigue su curso: nunca tumba la corrida.

El texto de cada oferta usa `*negrita*` estilo WhatsApp, así que al pegarlo
en el canal se ve formateado sin tocar nada.
"""

import html
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from config import (
    ADMIN_CHAT_ID,
    PALABRAS_TECNOLOGIA,
    WHATSAPP_DIGEST_ACTIVO,
    WHATSAPP_DIGEST_HORA_FIN,
    WHATSAPP_DIGEST_HORA_INICIO,
    WHATSAPP_DIGEST_INCLUIR_FOTO,
    WHATSAPP_DIGEST_INTERVALO_MINUTOS,
    WHATSAPP_DIGEST_MAX_ANTIGUEDAD_HORAS,
    WHATSAPP_DIGEST_MAX_OFERTAS,
)

RUTA_ESTADO = Path(__file__).parent / "data" / "digest_whatsapp.json"
BOGOTA = timezone(timedelta(hours=-5))
CAPTION_MAX_CHARS = 1024
_TIMEOUT_FOTO = 10

_RE_TITULO = re.compile(r"📦\s*<b>Producto:</b>\s*(.+)")
_RE_PRECIO = re.compile(r"💸\s*Precio:\s*([^\n]+)")
_RE_CUPON = re.compile(r"🏷️\s*Cupón:\s*([^\n]+)")
_RE_LINK = re.compile(r"⚡\s*Ver oferta:\s*(\S+)")
_RE_NUMERO = re.compile(r"\$\s*([\d.]+)")
_RE_ORIGINAL = re.compile(r"(?:original|antes)\s*\$?\s*([\d.]+)", re.IGNORECASE)


def _limpiar_html(texto):
    texto = re.sub(r"<[^>]+>", "", texto)
    return html.unescape(texto).strip()


def _a_entero(texto_numero):
    """'46.624' -> 46624 (los precios en COP usan punto de miles)."""
    try:
        return int(texto_numero.replace(".", ""))
    except (ValueError, AttributeError):
        return None


def _descuento_porcentaje(linea_precio):
    """Porcentaje de descuento si la línea trae precio actual y 'original'."""
    if not linea_precio:
        return None
    if "USD" in linea_precio.upper() or "US$" in linea_precio.upper():
        return None
    m_actual = _RE_NUMERO.search(linea_precio)
    m_orig = _RE_ORIGINAL.search(linea_precio)
    if not m_actual or not m_orig:
        return None
    actual = _a_entero(m_actual.group(1))
    original = _a_entero(m_orig.group(1))
    if not actual or not original or original <= actual:
        return None
    return round((1 - actual / original) * 100)


def parsear_oferta(texto_nuevo, url_imagen=None):
    """Saca de `texto_nuevo` (el mensaje HTML de Telegram) lo que hace falta
    para el consolidado. Devuelve None si no encuentra título o link."""
    if not texto_nuevo:
        return None
    m_titulo = _RE_TITULO.search(texto_nuevo)
    m_link = _RE_LINK.search(texto_nuevo)
    if not m_titulo or not m_link:
        return None

    titulo = _limpiar_html(m_titulo.group(1))
    if not titulo:
        return None

    precio = ""
    m_precio = _RE_PRECIO.search(texto_nuevo)
    if m_precio:
        precio = _limpiar_html(m_precio.group(1))

    cupon = ""
    m_cupon = _RE_CUPON.search(texto_nuevo)
    if m_cupon:
        cupon = _limpiar_html(m_cupon.group(1))

    link = m_link.group(1).strip()
    descuento = _descuento_porcentaje(precio)

    titulo_norm = titulo.lower()
    es_tech = any(p in titulo_norm for p in PALABRAS_TECNOLOGIA)
    # Ordena qué tan "buena" es la oferta para el consolidado: manda el
    # descuento real; tecnología y cupón suman porque es lo que más se mueve.
    puntaje = (descuento or 0) + (10 if es_tech else 0) + (5 if cupon else 0)

    return {
        "titulo": titulo,
        "precio": precio,
        "descuento": descuento,
        "cupon": cupon,
        "link": link,
        "foto": url_imagen or "",
        "puntaje": puntaje,
    }


def _cargar_estado():
    if RUTA_ESTADO.exists():
        try:
            datos = json.loads(RUTA_ESTADO.read_text(encoding="utf-8"))
            if isinstance(datos, dict):
                datos.setdefault("pendientes", [])
                datos.setdefault("ultimo_envio", 0)
                return datos
        except Exception:
            pass
    return {"pendientes": [], "ultimo_envio": 0}


def _guardar_estado(estado):
    RUTA_ESTADO.parent.mkdir(parents=True, exist_ok=True)
    RUTA_ESTADO.write_text(
        json.dumps(estado, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def registrar_para_digest(texto_nuevo, url_imagen=None, ahora=None):
    """Anota una oferta publicada para el próximo consolidado. No lanza."""
    if not WHATSAPP_DIGEST_ACTIVO:
        return
    oferta = parsear_oferta(texto_nuevo, url_imagen=url_imagen)
    if not oferta:
        return

    ahora = time.time() if ahora is None else ahora
    estado = _cargar_estado()
    pendientes = estado.get("pendientes", [])

    # Mismo link ya anotado: no se repite.
    if any(p.get("link") == oferta["link"] for p in pendientes):
        return

    oferta["ts"] = ahora
    pendientes.append(oferta)

    corte = ahora - WHATSAPP_DIGEST_MAX_ANTIGUEDAD_HORAS * 3600
    pendientes = [p for p in pendientes if p.get("ts", 0) >= corte]
    # Tope de seguridad para que el JSON no crezca sin control si el envío
    # está apagado o en horas de silencio: se quedan las de mejor puntaje.
    if len(pendientes) > 80:
        pendientes = sorted(pendientes, key=lambda p: p.get("puntaje", 0), reverse=True)[:80]

    estado["pendientes"] = pendientes
    _guardar_estado(estado)


def _enviar_telegram(mensaje):
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        print("[WARN] consolidado WhatsApp: falta TELEGRAM_BOT_TOKEN, no se envía")
        return False
    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={
                "chat_id": ADMIN_CHAT_ID,
                "text": mensaje,
                "disable_web_page_preview": True,
            },
            timeout=15,
        )
        return bool(resp.ok and resp.json().get("ok", False))
    except Exception as e:
        print(f"[WARN] consolidado WhatsApp: no se pudo enviar al admin: {e}")
        return False


def _enviar_foto_telegram(imagen_bytes, caption):
    """Manda una foto real al privado del admin con caption (texto plano
    estilo WhatsApp, sin parse_mode, para que se copie tal cual)."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        print("[WARN] consolidado WhatsApp: falta TELEGRAM_BOT_TOKEN, no se envía la foto")
        return False
    if not imagen_bytes:
        return False
    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{token}/sendPhoto",
            data={"chat_id": ADMIN_CHAT_ID, "caption": caption},
            files={"photo": ("oferta.jpg", imagen_bytes, "image/jpeg")},
            timeout=20,
        )
        return bool(resp.ok and resp.json().get("ok", False))
    except Exception as e:
        print(f"[WARN] consolidado WhatsApp: no se pudo enviar la foto al admin: {e}")
        return False


def _descargar_foto(url):
    """Descarga la foto de la oferta. None si falla (se cae a texto)."""
    if not url:
        return None
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=_TIMEOUT_FOTO,
        )
        if resp.ok and resp.content:
            return resp.content
    except Exception as e:
        print(f"[WARN] consolidado WhatsApp: no se pudo descargar la foto: {e}")
    return None


def formatear_encabezado(cantidad, hora_local):
    return f"🟢 Ofertas para WhatsApp · {hora_local} ({cantidad})"


def formatear_oferta(oferta, indice):
    """Texto completo de una oferta en formato WhatsApp (*negrita*)."""
    lineas = [f"*{indice}. {oferta['titulo']}*"]
    detalle = oferta.get("precio") or ""
    extras = []
    if oferta.get("descuento"):
        extras.append(f"{oferta['descuento']}% DTO.")
    if extras:
        detalle = f"{detalle} · {' · '.join(extras)}" if detalle else " · ".join(extras)
    if detalle:
        lineas.append(detalle)
    if oferta.get("cupon"):
        lineas.append(f"🏷️ Cupón: {oferta['cupon']}")
    lineas.append(f"👉 {oferta['link']}")
    return "\n".join(lineas)


def formatear_digest(ofertas, hora_local):
    """Mensaje completo en texto plano (encabezado + ofertas). Se mantiene
    para usos/pruebas que arman todo junto; el envío real manda cada oferta
    por separado con su foto."""
    lineas = [formatear_encabezado(len(ofertas), hora_local)]
    for i, o in enumerate(ofertas, 1):
        lineas.append("")
        lineas.append(formatear_oferta(o, i))
    return "\n".join(lineas)


def _caption_corto(oferta, indice):
    texto = f"*{indice}. {oferta['titulo']}*"
    if len(texto) > CAPTION_MAX_CHARS:
        texto = texto[: CAPTION_MAX_CHARS - 1] + "…"
    return texto


def _enviar_oferta(oferta, indice, enviar, enviar_foto, descargar_foto):
    """Manda UNA oferta: foto real + caption con el texto completo; si el
    texto excede el caption de Telegram (1024) manda el resto como texto
    aparte. Si la foto falla, cae a texto completo por sendMessage."""
    texto = formatear_oferta(oferta, indice)
    if WHATSAPP_DIGEST_INCLUIR_FOTO and oferta.get("foto"):
        imagen = descargar_foto(oferta["foto"])
        if imagen:
            excede = len(texto) > CAPTION_MAX_CHARS
            caption = _caption_corto(oferta, indice) if excede else texto
            if enviar_foto(imagen, caption):
                if not excede:
                    return True
                return bool(enviar(texto))
    return bool(enviar(texto))


def enviar_digest_si_toca(
    ahora=None, enviar=None, enviar_foto=None, descargar_foto=None
):
    """Manda el consolidado si ya pasó el intervalo, hay ofertas pendientes y
    estamos en horario. Devuelve True solo si se envió todo."""
    if not WHATSAPP_DIGEST_ACTIVO:
        return False

    ahora = time.time() if ahora is None else ahora
    estado = _cargar_estado()

    corte = ahora - WHATSAPP_DIGEST_MAX_ANTIGUEDAD_HORAS * 3600
    pendientes = [p for p in estado.get("pendientes", []) if p.get("ts", 0) >= corte]
    estado["pendientes"] = pendientes
    if not pendientes:
        _guardar_estado(estado)
        return False

    if ahora - estado.get("ultimo_envio", 0) < WHATSAPP_DIGEST_INTERVALO_MINUTOS * 60:
        _guardar_estado(estado)
        return False

    momento = datetime.fromtimestamp(ahora, BOGOTA)
    if not (WHATSAPP_DIGEST_HORA_INICIO <= momento.hour < WHATSAPP_DIGEST_HORA_FIN):
        _guardar_estado(estado)
        return False

    ordenadas = sorted(pendientes, key=lambda p: p.get("puntaje", 0), reverse=True)
    elegidas = ordenadas[:WHATSAPP_DIGEST_MAX_OFERTAS]

    remitente = enviar or _enviar_telegram
    remitente_foto = enviar_foto or _enviar_foto_telegram
    bajada_foto = descargar_foto or _descargar_foto

    encabezado = formatear_encabezado(len(elegidas), momento.strftime("%H:%M"))
    if not remitente(encabezado):
        _guardar_estado(estado)
        return False

    links_enviados = set()
    todos_ok = True
    for indice, oferta in enumerate(elegidas, 1):
        try:
            ok = _enviar_oferta(
                oferta, indice, remitente, remitente_foto, bajada_foto
            )
        except Exception as e:
            print(f"[WARN] consolidado WhatsApp: falló una oferta: {e}")
            ok = False
        if ok:
            links_enviados.add(oferta["link"])
        else:
            todos_ok = False

    if not links_enviados:
        _guardar_estado(estado)
        return False

    estado["pendientes"] = [
        p for p in pendientes if p.get("link") not in links_enviados
    ]
    estado["ultimo_envio"] = ahora
    _guardar_estado(estado)
    return todos_ok
