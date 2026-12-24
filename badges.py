"""
Insignias (badges) del mensaje final -- fuente UNICA.

Las mismas cadenas se usan en dos lugares:
  * revisar_canales.py las ESCRIBE en la linea de insignias del mensaje.
  * oferta_radar.py las LEE de vuelta para armar shipping/isPrime.

Antes cada archivo tenia su propia copia del texto: si cambiabas una y
te olvidabas de la otra, Oferta Radar dejaba de leer el envio en
silencio. Aqui se cambian una sola vez y cambian en los dos lados.
"""

import re
import unicodedata

# Texto EXACTO de cada insignia, tal como aparece en el mensaje publicado.
# Envío gratis / elegible / Prime avisan "e IMPUESTOS INCLUIDOS" SOLO cuando
# el mensaje ORIGINAL menciona impuestos, IVA o importación (ver
# extraer_badges en revisar_canales.py). Si el canal solo dijo "Envío Gratis"
# (ej. MercadoLibre) se usa la versión de abajo, SIN inventar impuestos.
# Casillero NO lo dice nunca: ahí el impuesto de importación no viene
# incluido en el precio.
BADGE_ENVIO_CASILLERO = "📦 Requiere Casillero USA"
BADGE_ENVIO_PRIME = "🅿️ ¡Envío Gratis Con PRIME e IMPUESTOS INCLUIDOS!"
BADGE_ENVIO_ELEGIBLE = "🚚 ¡Elegible para envío GRATIS e IMPUESTOS INCLUIDOS!"
BADGE_ENVIO_GRATIS = "🚚 ¡Envío GRATIS e IMPUESTOS INCLUIDOS!"
BADGE_RELAMPAGO = "⚡️¡Oferta Relámpago!"

# Versiones SIN "e IMPUESTOS INCLUIDOS": el canal no mencionó impuestos, IVA
# ni importación, así que no se afirma nada al respecto. Son los mismos textos
# anteriores al 24-dic-2026 y detectar_envio() los sigue reconociendo.
BADGE_ENVIO_PRIME_SIN_IMPUESTOS = "🅿️ ¡Envío Gratis Con PRIME!"
BADGE_ENVIO_ELEGIBLE_SIN_IMPUESTOS = "🚚 ¡Elegible para envío GRATIS!"
BADGE_ENVIO_GRATIS_SIN_IMPUESTOS = "🚚 ¡Envío GRATIS!"

# Textos ANTERIORES de las insignias de envío (antes del aviso de impuestos).
# Se siguen escribiendo cuando el original no menciona impuestos/IVA/
# importación, y detectar_envio() los tiene que reconocer para que los
# mensajes viejos guardados (pendientes/aprobados) no pierdan su envío.
BADGES_ENVIO_ANTERIORES = [
    ("prime", BADGE_ENVIO_PRIME_SIN_IMPUESTOS),
    ("elegible", BADGE_ENVIO_ELEGIBLE_SIN_IMPUESTOS),
    ("gratis", BADGE_ENVIO_GRATIS_SIN_IMPUESTOS),
]

# NO es una insignia de ENVÍO: dice que el PRECIO de la oferta es solo para
# miembros Prime. Va aparte y NUNCA entra en BADGES_ENVIO, para que
# detectar_envio() no la confunda con "envío gratis" (no afirma nada del
# envío). Puede salir junto con "Oferta Relámpago".
BADGE_PRIME_EXCLUSIVA = "🅿️ Solo con Prime"

# (valor para Oferta Radar, insignia). El ORDEN importa: de mas
# especifica a mas generica ("Envio Gratis Con PRIME" y "Elegible para
# envio GRATIS" contienen "envio gratis", asi que el generico va al
# final). Solo UNA de envio puede salir a la vez.
BADGES_ENVIO = [
    ("prime", BADGE_ENVIO_PRIME),
    ("elegible", BADGE_ENVIO_ELEGIBLE),
    ("gratis", BADGE_ENVIO_GRATIS),
    ("casillero", BADGE_ENVIO_CASILLERO),
]


def _normalizar(texto):
    """Minusculas, sin tildes y espacios colapsados -- para que una
    correccion manual del mensaje (mas minusculas, sin tildes, doble
    espacio) siga coincidiendo con la insignia."""
    texto = unicodedata.normalize("NFD", texto.lower())
    texto = "".join(c for c in texto if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", texto)


def _nucleo(insignia):
    """Solo letras y espacios de la insignia (sin emoji, sin signos):
    si alguien edita el mensaje a mano y quita el "¡...!" o el emoji,
    sigue coincidiendo sin tener que reescribir el texto en ningun
    otro archivo."""
    return re.sub(r"\s+", " ", re.sub(r"[^0-9a-z ]+", " ", _normalizar(insignia))).strip()


# (valor, nucleo de la insignia) calculado una sola vez, en orden de
# mas especifico a mas generico. Los nucleos de los textos anteriores van
# despues: solo empatan cuando el texto no trae la insignia nueva.
_NUCLEOS = [
    (valor, _nucleo(insignia))
    for valor, insignia in BADGES_ENVIO + BADGES_ENVIO_ANTERIORES
]


def detectar_envio(texto):
    """Devuelve "prime" | "elegible" | "gratis" | "casillero" segun la
    insignia que aparezca en el texto del mensaje aprobado, o None si no
    hay ninguna (nunca inventa envio)."""
    if not texto:
        return None
    normalizado = _normalizar(texto)
    for valor, nucleo in _NUCLEOS:
        if nucleo in normalizado:
            return valor
    return None
