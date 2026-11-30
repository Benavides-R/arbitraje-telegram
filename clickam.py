"""Cliente de Clickam (Referidos Éxito).

Reproduce lo que hace el panel cuando uno pega una URL y le da "Convertir":

  1. POST  Authentication/login          {Username, Password: base64(clave)}
     ->    {state: "Success", objectResponse: {token, refreshToken, ...}}

  2. POST  Link/SaveLink                 (Authorization: Bearer <token>)
     {link: "<url>?utm_source=clickam&utm_medium=referral&utm_campaign={1}",
      identification, plu: <path>, business: 1 (Éxito) | 2 (Carulla),
      creationDate: "YYYY-MM-DD HH:MM"}
     ->    {state: "Success", objectResponse: {link: "<link con el /numero>"}}

El `{1}` lo reemplaza el servidor por la campaña de la cuenta
(nombre + identificación) y el número final (`/3490668`) lo asigna Clickam
al registrar el link. Por eso no se puede armar a mano.

La API está detrás de Cloudflare y responde 403 a requests normales, así que
todo se hace desde un navegador real (Playwright) y `fetch` dentro de la
misma página.
"""

from __future__ import annotations

import base64
import json
import os
import time
from datetime import datetime
from urllib.parse import urlparse

URL_SECURITY = "https://galio.grupo-exito.com/apiew/clickam/v1/WCMJXFCDTR/"
URL_REFERAL = "https://galio.grupo-exito.com/apiew/clickam/v1/ALPDQLKDKG/"

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


class ClickamError(RuntimeError):
    """Falla de login, de Cloudflare o de la API."""


class Clickam:
    def __init__(self, headless: bool | None = None):
        if headless is None:
            headless = os.environ.get("CLICKAM_HEADLESS", "1") != "0"
        self.headless = headless
        # En CI se usa el Chrome del sistema (channel="chrome") en modo
        # ventana con xvfb: Cloudflare castiga menos al navegador real que al
        # Chromium headless de Playwright.
        self.canal = os.environ.get("CLICKAM_CANAL", "").strip() or None
        self.token: str | None = None
        self.identification: str | None = None
        self.nombre: str | None = None
        self._pw = None
        self._browser = None
        self._page = None

    # -- ciclo de vida ----------------------------------------------------
    def __enter__(self) -> "Clickam":
        return self

    def __exit__(self, *_exc) -> None:
        self.cerrar()

    def cerrar(self) -> None:
        try:
            if self._browser:
                self._browser.close()
        finally:
            if self._pw:
                self._pw.stop()
            self._browser = self._pw = self._page = None

    def _abrir(self) -> None:
        if self._page is not None:
            return
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        opciones = dict(
            headless=self.headless,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
            ],
            ignore_default_args=["--enable-automation"],
        )
        self._browser = None
        if self.canal:
            try:
                self._browser = self._pw.chromium.launch(
                    channel=self.canal, **opciones
                )
            except Exception:
                self._browser = None
        if self._browser is None:
            self._browser = self._pw.chromium.launch(**opciones)
        contexto = self._browser.new_context(
            user_agent=UA,
            locale="es-CO",
            viewport={"width": 1366, "height": 900},
            timezone_id="America/Bogota",
        )
        self._page = contexto.new_page()
        # Cargar el panel primero: es el que abre la sesión contra la API y
        # deja la cookie de Cloudflare para galio.grupo-exito.com.
        try:
            self._page.goto(
                "https://www.referidosexito.com/",
                wait_until="domcontentloaded",
                timeout=60000,
            )
        except Exception:
            pass
        self._page.wait_for_timeout(6000)
        self._pasar_cloudflare()

    def _pasar_cloudflare(self) -> None:
        """Abre el dominio de la API hasta que Cloudflare deje pasar."""
        ultimo = ""
        for intento in range(5):
            try:
                respuesta = self._page.goto(
                    URL_SECURITY + "Authentication/login",
                    wait_until="domcontentloaded",
                    timeout=60000,
                )
            except Exception as exc:  # timeout del goto: se reintenta
                ultimo = str(exc)
                time.sleep(5)
                continue
            estado = respuesta.status if respuesta else 0
            # El reto de Cloudflare se resuelve solo en el navegador; se le
            # da tiempo y se comprueba que la página ya no sea el reto.
            for _ in range(20):
                if self._paso():
                    return
                self._page.wait_for_timeout(2000)
            ultimo = f"HTTP {estado} / {(self._page.title() or '')[:40]}"
            time.sleep(5)
        raise ClickamError(f"Cloudflare no dejó entrar ({ultimo})")

    def _paso(self) -> bool:
        try:
            titulo = (self._page.title() or "").lower()
            cuerpo = (self._page.content() or "")[:600].lower()
        except Exception:
            return False
        if "momento" in titulo or "just a moment" in titulo:
            return False
        if "just a moment" in cuerpo or "verificación de seguridad" in cuerpo:
            return False
        return True

    # -- llamadas ---------------------------------------------------------
    def _fetch(self, metodo: str, url: str, cuerpo: dict | None = None,
               con_token: bool = False) -> dict:
        self._abrir()
        cabeceras = {"Content-Type": "application/json"}
        if con_token:
            if not self.token:
                raise ClickamError("No hay token: primero hay que iniciar sesión")
            cabeceras["Authorization"] = "Bearer " + self.token

        crudo = {}
        for intento in range(3):
            crudo = self._page.evaluate(
                """async ({url, metodo, cabeceras, cuerpo}) => {
                    const opciones = {method: metodo, headers: cabeceras};
                    if (cuerpo !== null) opciones.body = JSON.stringify(cuerpo);
                    try {
                        const r = await fetch(url, opciones);
                        return {status: r.status, texto: await r.text()};
                    } catch (e) {
                        return {status: 0, texto: String(e)};
                    }
                }""",
                {"url": url, "metodo": metodo, "cabeceras": cabeceras,
                 "cuerpo": cuerpo},
            )
            texto = (crudo or {}).get("texto") or ""
            if not self._es_reto(texto):
                break
            # Cloudflare interceptó la llamada: se vuelve a abrir el dominio
            # para refrescar la cookie y se reintenta.
            self._pasar_cloudflare()
            self._page.wait_for_timeout(4000)

        texto = (crudo or {}).get("texto") or ""
        try:
            datos = json.loads(texto) if texto.strip() else {}
        except json.JSONDecodeError:
            datos = {"crudo": texto[:300]}
        datos["_status"] = (crudo or {}).get("status")
        return datos

    @staticmethod
    def _es_reto(texto: str) -> bool:
        muestra = texto[:800].lower()
        return "<!doctype html" in muestra or "just a moment" in muestra

    def diagnostico(self) -> dict:
        """Datos para entender por qué Cloudflare corta (sin secretos)."""
        info: dict = {"navegador": self.canal or "chromium", "headless": self.headless}
        if not self._page:
            return info
        try:
            info["url"] = self._page.url[:120]
            info["titulo"] = (self._page.title() or "")[:80]
            info["cookies"] = sorted({c["name"] for c in self._page.context.cookies()})
        except Exception as exc:
            info["error"] = str(exc)[:120]
        return info

    def iniciar_sesion(self, usuario: str, clave: str) -> dict:
        cuerpo = {
            "Username": usuario.strip(),
            "Password": base64.b64encode(clave.encode("utf-8")).decode("ascii"),
        }
        datos = self._fetch("POST", URL_SECURITY + "Authentication/login", cuerpo)
        if datos.get("state") != "Success":
            mensaje = datos.get("userMessage") or datos.get("crudo") or datos
            raise ClickamError(f"Login rechazado: {mensaje}")

        respuesta = datos.get("objectResponse") or {}
        self.token = respuesta.get("token")
        if not self.token:
            raise ClickamError("Login sin token en la respuesta")

        # La identificación y el nombre vienen en la misma respuesta
        # (el panel los usa para armar la campaña). Se buscan sin asumir
        # el nombre exacto del campo.
        plano = json.dumps(respuesta, ensure_ascii=False)
        self.identification = (
            respuesta.get("identification")
            or respuesta.get("identificacion")
            or respuesta.get("document")
        )
        for llave in ("name", "fullName", "names", "firstName", "username"):
            if respuesta.get(llave):
                self.nombre = respuesta[llave]
                break
        return {
            "state": datos.get("state"),
            "claves": sorted(respuesta.keys()),
            "identificacion": self.identification,
            "nombre": self.nombre,
            "resumen": plano[:400],
        }

    def total_links(self) -> int | None:
        datos = self._fetch(
            "GET", URL_REFERAL + "Link/GetTotalLinksGenerated", con_token=True
        )
        respuesta = datos.get("objectResponse")
        if isinstance(respuesta, int):
            return respuesta
        if isinstance(respuesta, dict):
            for llave in ("total", "totalLinks", "count", "value"):
                if isinstance(respuesta.get(llave), int):
                    return respuesta[llave]
        return None

    def crear_link(self, url_producto: str, identificacion: str | None = None,
                   negocio: int = 1) -> str:
        if not self.token:
            raise ClickamError("No hay token: primero hay que iniciar sesión")
        identificacion = identificacion or self.identification
        if not identificacion:
            raise ClickamError("Falta la identificación de la cuenta")

        base = url_producto.split("?")[0].rstrip("/")
        ruta = urlparse(base).path
        cuerpo = {
            "link": base + "?utm_source=clickam&utm_medium=referral&utm_campaign={1}",
            "identification": identificacion,
            "plu": ruta,
            "business": negocio,
            "creationDate": datetime.now().strftime("%Y-%m-%d %H:%M"),
        }
        datos = self._fetch("POST", URL_REFERAL + "Link/SaveLink", cuerpo, con_token=True)
        if datos.get("state") != "Success":
            mensaje = datos.get("userMessage") or datos.get("crudo") or datos
            raise ClickamError(f"No se pudo crear el link: {mensaje}")
        link = (datos.get("objectResponse") or {}).get("link")
        if not link:
            raise ClickamError("La API no devolvió el link")
        return link
