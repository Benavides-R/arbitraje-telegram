"""Pruebas de los links de ElPromoHunter (sin red real).

Desde el 23-dic-2026 ElPromoHunter comparte sus ofertas de Amazon con
https://elph.site/<codigo>, que redirige a www.elpromohunter.com/oferta/<id>.
La página de la oferta trae el link real de Amazon en el botón principal
("Ver oferta en Amazon ->", class="btn-primary", href="https://link.amazon/<codigo>").
Ese código de link.amazon tiene 9 caracteres (NO es un ASIN): al seguir su
redirect llega a https://www.amazon.com/dp/<ASIN de 10>.

Se ejecutan con:
    python -m unittest test_elph.py
"""

import os
import unittest
from unittest.mock import patch

# revisar_canales importa aprobaciones/config y exige estas variables al
# importarse; en producción vienen de los Secrets de GitHub Actions.
for _var in (
    "TELEGRAM_API_ID",
    "TELEGRAM_API_HASH",
    "TELEGRAM_SESSION",
    "TELEGRAM_BOT_TOKEN",
):
    os.environ.setdefault(_var, "prueba")

import requests

import revisar_canales as rc


class _RespuestaFalsa:
    def __init__(self, status_code, url, text=""):
        self.status_code = status_code
        self.url = url
        self.text = text


def _router(respuestas):
    """Devuelve un fake de requests.get que responde según el prefijo de URL."""
    llamadas = []

    def get(url, **kwargs):
        llamadas.append((url, kwargs))
        for prefijo, respuesta in respuestas.items():
            if url.startswith(prefijo):
                return respuesta() if callable(respuesta) else respuesta
        raise AssertionError(f"URL inesperada en la prueba: {url}")

    return get, llamadas


_PAGINA_REAL = (
    "<html><body>"
    '<a target="_blank" rel="noopener noreferrer" '
    'class="btn-primary mt-2 px-8 py-3 text-lg" '
    'href="https://link.amazon/B0f2cxQnO">Ver oferta en <!-- -->Amazon<!-- --> →</a>'
    '<a class="dealcard-cta" href="https://link.amazon/B0ijkMr5e">Ver oferta ›</a>'
    '<script>self.__next_f.push([1,"{\\"id\\":98213,'
    '\\"enlace\\":\\"https://www.amazon.com/dp/B0GYYYNPKK\\",'
    '\\"enlace_afiliado\\":\\"https://link.amazon/B0f2cxQnO\\",'
    '\\"asin\\":\\"B0GYYYNPKK\\"}"])</script>'
    "</body></html>"
)


class DetectarElphTest(unittest.TestCase):
    def test_detectar_dominio_tienda_elph(self):
        self.assertEqual(rc.detectar_dominio_tienda("https://elph.site/uggzpT"), "amazon.")
        self.assertEqual(
            rc.detectar_dominio_tienda(
                "https://www.elpromohunter.com/oferta/98213?utm_source=telegram"
            ),
            "amazon.",
        )

    def test_es_acortador_elph_por_host(self):
        self.assertTrue(rc._es_acortador_elph("https://elph.site/uggzpT"))
        self.assertTrue(rc._es_acortador_elph("https://WWW.ELPROMOHUNTER.COM/oferta/1"))
        self.assertFalse(rc._es_acortador_elph("https://notelph.site/x"))
        self.assertFalse(rc._es_acortador_elph("https://link.amazon/B0f2cxQnO"))

    def test_no_rompe_acortadores_conocidos(self):
        self.assertEqual(rc.detectar_dominio_tienda("https://link.amazon/B08y6Y6VPX"), "amazon.")
        self.assertEqual(rc.detectar_dominio_tienda("https://amzn.to/abc"), "amazon.")
        self.assertEqual(rc.detectar_dominio_tienda("https://meli.la/2kbVbnb"), "mercadolibre.com")


class LimpiarLinkElphTest(unittest.TestCase):
    def test_limpiar_link_elph_boton_principal(self):
        # elph.site/<codigo> -> pagina de oferta (stub) -> link real en el
        # boton principal (link.amazon de 9 chars) -> redirect al /dp/ASIN.
        get, llamadas = _router({
            "https://elph.site/uggzpT": _RespuestaFalsa(
                200, "https://www.elpromohunter.com/oferta/98213?utm_source=telegram",
                _PAGINA_REAL,
            ),
            "https://link.amazon/B0f2cxQnO": _RespuestaFalsa(
                200, "https://www.amazon.com/dp/B0GYYYNPKK/ref=sr_1_1?th=1&psc=1"
            ),
        })
        with patch.object(rc.requests, "get", side_effect=get):
            limpio = rc.limpiar_link_tienda("https://elph.site/uggzpT", "amazon.")

        self.assertEqual(limpio, "https://www.amazon.com/dp/B0GYYYNPKK")
        # Solo se abrieron la pagina de la oferta y el link.amazon principal:
        # ni la recomendacion (B0ijkMr5e) ni el JSON generan peticiones.
        self.assertEqual(
            [url for url, _ in llamadas],
            ["https://elph.site/uggzpT", "https://link.amazon/B0f2cxQnO"],
        )
        self.assertTrue(llamadas[0][1]["allow_redirects"])
        self.assertTrue(llamadas[1][1]["allow_redirects"])

    def test_respaldo_ancla_por_texto(self):
        # Sin boton btn-primary (o con un href que no es de Amazon), se busca
        # el ancla cuyo texto dice "Ver oferta en Amazon", no las recomendaciones.
        pagina = (
            "<html><body>"
            '<a class="btn-primary" href="https://example.com/no-es-amazon">Otro</a>'
            '<a class="dealcard-cta" href="https://link.amazon/B0recomend1">Ver oferta ›</a>'
            '<a href="https://link.amazon/B0TXTFA123"><span>Ver oferta en '
            "<!-- -->Amazon<!-- --> →</span></a>"
            "</body></html>"
        )
        get, llamadas = _router({
            "https://elph.site/otro1": _RespuestaFalsa(
                200, "https://www.elpromohunter.com/oferta/1", pagina
            ),
        })
        with patch.object(rc.requests, "get", side_effect=get):
            limpio = rc.limpiar_link_tienda("https://elph.site/otro1", "amazon.")

        # El ASIN de 10 viene en el propio link.amazon, no hace falta redirect.
        self.assertEqual(limpio, "https://www.amazon.com/dp/B0TXTFA123")
        self.assertEqual(len(llamadas), 1)

    def test_respaldo_json_enlace_afiliado_primero(self):
        # Si el HTML del boton cambia, se lee el JSON del deal principal:
        # enlace_afiliado primero y luego se sigue el redirect al ASIN.
        pagina = (
            '<html><body><script>self.__next_f.push([1,"{\\"id\\":9,'
            '\\"enlace\\":\\"https://www.amazon.com/dp/B0JSONEN12\\",'
            '\\"enlace_afiliado\\":\\"https://link.amazon/B0jsonAf9\\"}"])'
            "</script></body></html>"
        )
        get, llamadas = _router({
            "https://elph.site/json1": _RespuestaFalsa(
                200, "https://www.elpromohunter.com/oferta/9", pagina
            ),
            "https://link.amazon/B0jsonAf9": _RespuestaFalsa(
                200, "https://www.amazon.com/dp/B0JSONAF10?ref=abc"
            ),
        })
        with patch.object(rc.requests, "get", side_effect=get):
            limpio = rc.limpiar_link_tienda("https://elph.site/json1", "amazon.")

        self.assertEqual(limpio, "https://www.amazon.com/dp/B0JSONAF10")
        self.assertEqual(
            [url for url, _ in llamadas],
            ["https://elph.site/json1", "https://link.amazon/B0jsonAf9"],
        )

    def test_respaldo_json_enlace_si_no_hay_afiliado(self):
        pagina = (
            '<html><body><script>self.__next_f.push([1,"{\\"id\\":10,'
            '\\"enlace\\":\\"https://www.amazon.com/dp/B0JSONEN12\\"}"])'
            "</script></body></html>"
        )
        get, llamadas = _router({
            "https://elph.site/json2": _RespuestaFalsa(
                200, "https://www.elpromohunter.com/oferta/10", pagina
            ),
        })
        with patch.object(rc.requests, "get", side_effect=get):
            limpio = rc.limpiar_link_tienda("https://elph.site/json2", "amazon.")

        self.assertEqual(limpio, "https://www.amazon.com/dp/B0JSONEN12")
        self.assertEqual(len(llamadas), 1)

    def test_html_sin_link_de_amazon_se_descarta(self):
        pagina = (
            "<html><body>"
            '<a href="https://example.com/producto">Ver oferta en Amazon</a>'
            "</body></html>"
        )
        get, llamadas = _router({
            "https://elph.site/sinlink": _RespuestaFalsa(
                200, "https://www.elpromohunter.com/oferta/2", pagina
            ),
        })
        with patch.object(rc.requests, "get", side_effect=get):
            limpio = rc.limpiar_link_tienda("https://elph.site/sinlink", "amazon.")

        self.assertIsNone(limpio)
        self.assertEqual(len(llamadas), 1)

    def test_respuesta_no_200_se_descarta(self):
        get, llamadas = _router({
            "https://elph.site/caido": _RespuestaFalsa(
                503, "https://www.elpromohunter.com/oferta/3", _PAGINA_REAL
            ),
        })
        with patch.object(rc.requests, "get", side_effect=get):
            limpio = rc.limpiar_link_tienda("https://elph.site/caido", "amazon.")

        self.assertIsNone(limpio)
        self.assertEqual(len(llamadas), 1)

    def test_error_de_red_se_descarta_sin_reventar(self):
        def get(url, **kwargs):
            raise requests.RequestException("timeout simulado")

        with patch.object(rc.requests, "get", side_effect=get):
            limpio = rc.limpiar_link_tienda("https://elph.site/red", "amazon.")

        self.assertIsNone(limpio)


class NoRompeAmazonNormalTest(unittest.TestCase):
    def test_link_amazon_corto_con_asin_de_10_no_hace_red(self):
        get, llamadas = _router({})
        with patch.object(rc.requests, "get", side_effect=get):
            limpio = rc.limpiar_link_tienda("https://link.amazon/B08y6Y6VPX", "amazon.")

        self.assertEqual(limpio, "https://www.amazon.com/dp/B08Y6Y6VPX")
        self.assertEqual(llamadas, [])

    def test_link_amazon_largo_normal_queda_igual(self):
        get, llamadas = _router({})
        with patch.object(rc.requests, "get", side_effect=get):
            limpio = rc.limpiar_link_tienda(
                "https://www.amazon.com/dp/B0GYYYNPKK/ref=sr_1_1?th=1&psc=1", "amazon."
            )

        self.assertEqual(limpio, "https://www.amazon.com/dp/B0GYYYNPKK")
        self.assertEqual(llamadas, [])

    def test_segundo_link_tienda_acepta_elph_de_otro_producto(self):
        # ElPromoHunter como SEGUNDO link ya no se descarta por no ser
        # host de amazon.com: se resuelve y sirve para completar un minimo.
        principal = "https://www.amazon.com/dp/B0CKKN7Wr0"
        get, _ = _router({
            "https://elph.site/uggzpT": _RespuestaFalsa(
                200, "https://www.elpromohunter.com/oferta/98213", _PAGINA_REAL
            ),
            "https://link.amazon/B0f2cxQnO": _RespuestaFalsa(
                200, "https://www.amazon.com/dp/B0GYYYNPKK/ref=abc"
            ),
        })
        with patch.object(rc.requests, "get", side_effect=get):
            limpio, dominio = rc._segundo_link_tienda(
                [principal, "https://elph.site/uggzpT"], principal, "amazon."
            )

        self.assertEqual(limpio, "https://www.amazon.com/dp/B0GYYYNPKK")
        self.assertEqual(dominio, "amazon.")

    def test_segundo_link_tienda_no_repite_el_mismo_producto_elph(self):
        principal = "https://elph.site/uggzpT"
        get, _ = _router({
            "https://elph.site/uggzpT": _RespuestaFalsa(
                200, "https://www.elpromohunter.com/oferta/98213", _PAGINA_REAL
            ),
            "https://link.amazon/B0f2cxQnO": _RespuestaFalsa(
                200, "https://www.amazon.com/dp/B0GYYYNPKK/ref=abc"
            ),
        })
        with patch.object(rc.requests, "get", side_effect=get):
            limpio, dominio = rc._segundo_link_tienda(
                [principal, "https://www.amazon.com/dp/B0GYYYNPKK"],
                principal,
                "amazon.",
                link_limpio_elegido="https://www.amazon.com/dp/B0GYYYNPKK",
            )

        self.assertIsNone(limpio)
        self.assertIsNone(dominio)


if __name__ == "__main__":
    unittest.main()
