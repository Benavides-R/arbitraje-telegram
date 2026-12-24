"""
Bloqueo temporal de cupones agotados (comandos del admin en Telegram).

Cuando el admin responde al bot (mensaje nuevo, no respuesta a una oferta):
    agotado JOJOJO            -> bloquea JOJOJO por HORAS_BLOQUEO_CUPON (3h)
    agotado JOJOJO 6h         -> bloquea 6 horas (opcional)
    activo JOJOJO             -> lo reactiva al instante (o "reactivar")

Mientras un cupón esté bloqueado, cualquier oferta que lo use se DESCARTA
(no se publica ni va a revisión). Pasado el tiempo el bloqueo vence solo.
Se guarda en data/cupones_bloqueados.json, que el workflow conserva entre
corridas igual que los demás archivos de estado.
"""

import json
import re
import time
import unicodedata
from pathlib import Path

from config import HORAS_BLOQUEO_CUPON

ARCHIVO = Path(__file__).parent / "data" / "cupones_bloqueados.json"

# Códigos reales: letras/números/guion, 3 a 20 caracteres (como el validador
# de extraer_cupon). Los porcentajes sueltos ("20%") o "Seleccionable 29%"
# NO se aceptan como comando: bloquearían ofertas que no son de ese cupón.
_RE_CODIGO = r"([a-z0-9-]{3,20})"
_RE_HORAS = r"(?:\s+(\d+(?:[.,]\d+)?)\s*(?:h|hs|horas?)?)?"

_RE_BLOQUEAR = re.compile(
    r"^(?:cupon\s+|codigo\s+)?"
    r"(?:agotado|agotar|expirado|expiro|expirar|bloquear)\s+"
    r"(?:(?:el\s+)?(?:cupon|codigo)\s+)?"
    + _RE_CODIGO + _RE_HORAS + r"$"
)
_RE_BLOQUEAR_POST = re.compile(
    r"^(?:el\s+)?(?:cupon|codigo)\s+" + _RE_CODIGO
    + r"\s+(?:agotado|expirado|bloqueado)$"
)
_RE_REACTIVAR = re.compile(
    r"^(?:cupon\s+|codigo\s+)?"
    r"(?:activo|activar|reactivar|reactivado|desbloquear|desbloqueado|disponible)\s+"
    r"(?:(?:el\s+)?(?:cupon|codigo)\s+)?"
    + _RE_CODIGO + r"$"
)
_RE_REACTIVAR_POST = re.compile(
    r"^(?:el\s+)?(?:cupon|codigo)\s+" + _RE_CODIGO
    + r"\s+(?:activo|reactivado|disponible)$"
)


def _sin_tildes(texto):
    texto = unicodedata.normalize("NFD", texto.lower())
    return "".join(c for c in texto if unicodedata.category(c) != "Mn")


def normalizar_codigo(codigo):
    """Código en mayúsculas y sin espacios alrededor; None si no es útil."""
    if not codigo:
        return None
    limpio = str(codigo).strip().upper()
    return limpio if re.match(r"^[A-Z0-9-]{3,20}$", limpio) else None


def parsear_comando(texto):
    """Devuelve (accion, codigo, horas) para un comando del admin, o None.

    accion: "bloquear" (con horas float) | "reactivar" (horas None)."""
    if not texto:
        return None
    limpio = re.sub(r"\s+", " ", _sin_tildes(str(texto)).strip())
    if not limpio:
        return None

    m = _RE_BLOQUEAR.match(limpio)
    if m:
        codigo = normalizar_codigo(m.group(1))
        horas = HORAS_BLOQUEO_CUPON
        if m.group(2):
            horas = float(m.group(2).replace(",", "."))
        if not codigo or horas <= 0 or horas > 72:
            return None
        return ("bloquear", codigo, horas)

    m = _RE_BLOQUEAR_POST.match(limpio)
    if m:
        codigo = normalizar_codigo(m.group(1))
        if codigo:
            return ("bloquear", codigo, float(HORAS_BLOQUEO_CUPON))

    m = _RE_REACTIVAR.match(limpio) or _RE_REACTIVAR_POST.match(limpio)
    if m:
        codigo = normalizar_codigo(m.group(1))
        if codigo:
            return ("reactivar", codigo, None)
    return None


def _cargar_activos(ahora=None):
    """{CODIGO: expira_ts} de los bloqueos todavía vigentes."""
    if not ARCHIVO.exists():
        return {}
    try:
        datos = json.loads(ARCHIVO.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(datos, dict):
        return {}
    ahora = time.time() if ahora is None else ahora
    activos = {}
    for codigo, expira in datos.items():
        clave = normalizar_codigo(codigo)
        try:
            expira_num = float(expira)
        except (TypeError, ValueError):
            continue
        if clave and expira_num > ahora:
            activos[clave] = expira_num
    return activos


def _guardar(activos):
    ARCHIVO.parent.mkdir(parents=True, exist_ok=True)
    ARCHIVO.write_text(
        json.dumps(activos, indent=2, ensure_ascii=False, sort_keys=True),
        encoding="utf-8",
    )


def bloqueados_activos(ahora=None):
    """Copia del mapa de cupones bloqueados vigentes ({CODIGO: expira_ts})."""
    return dict(_cargar_activos(ahora))


def bloquear_cupon(codigo, horas=None, ahora=None):
    """Bloquea el cupón por `horas` (por defecto HORAS_BLOQUEO_CUPON).
    Devuelve el timestamp de vencimiento (epoch)."""
    clave = normalizar_codigo(codigo)
    if not clave:
        raise ValueError(f"Código de cupón inválido: {codigo!r}")
    horas = HORAS_BLOQUEO_CUPON if horas is None else float(horas)
    if horas <= 0:
        raise ValueError("Las horas de bloqueo deben ser mayores a 0")
    ahora = time.time() if ahora is None else ahora
    activos = _cargar_activos(ahora)
    activos[clave] = ahora + horas * 3600
    _guardar(activos)
    return activos[clave]


def reactivar_cupon(codigo, ahora=None):
    """Quita el cupón del bloqueo. True si estaba bloqueado y vigente."""
    clave = normalizar_codigo(codigo)
    if not clave:
        return False
    ahora = time.time() if ahora is None else ahora
    activos = _cargar_activos(ahora)
    existia = activos.pop(clave, None) is not None
    _guardar(activos)
    return existia


def cupon_bloqueado(codigos, ahora=None):
    """Devuelve el primer código de `codigos` que esté bloqueado, o None."""
    if not codigos:
        return None
    if isinstance(codigos, str):
        codigos = [codigos]
    activos = _cargar_activos(ahora)
    for codigo in codigos:
        clave = normalizar_codigo(codigo)
        if clave and clave in activos:
            return clave
    return None
