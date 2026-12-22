"""Pruebas de la extracción de productos de links meli.la (perfil social).

Caso real 2026-12-21: el link meli.la de la oferta de unos Audífonos JBL
Quantum 50 (ElPromoHunter) resolvía en un perfil social que devolvió como
primer polycard una cámara Mercusys; el bot publicó el título de los audífonos
con el link de la cámara. Ahora se valida que el producto coincida con el
título antes de publicar.

Se ejecutan con:
    python -m unittest test_meli_social.py
"""

import json
import os
import unittest
from unittest.mock import MagicMock, patch

for _var in (
    "TELEGRAM_API_ID",
    "TELEGRAM_API_HASH",
    "TELEGRAM_SESSION",
    "TELEGRAM_BOT_TOKEN",
):
    os.environ.setdefault(_var, "prueba")

import revisar_canales as rc


MENSAJE_JBL = (
    "🛒 Oferta de Mercado Libre 🛒\n\n"
    "📦 Producto: Audífonos JBL Quantum 50, color negro.\n\n"
    "⭐️ Calificación: 4.7 (6.286)\n"
    "💸 Precio: $76.705 COP (original $149.990 COP)\n"
    "🏷️ Cupón: ¡No necesita!\n"
    "🔗 Ir a Mercado Libre: https://meli.la/1C8Fip4\n\n"
    "⚠️ La oferta puede expirar en cualquier momento.\n"
    "#ad #tecnologia"
)

MENSAJE_XIAOMI = (
    "🛒 Oferta de Mercado Libre 🛒\n\n"
    "📦 Producto: Xiaomi Smart Band 11 Active Gris, smartwatch con "
    "funciones de seguimiento de actividad y salud.\n\n"
    "⭐️ Calificación: 4.9 (708)\n"
    "💸 Precio: $95.360 COP (original $199.900 COP)\n"
    "🔗 Ir a Mercado Libre: https://meli.la/2kmgXcM\n"
    "#ad"
)

URL_CAMARA = (
    "www.mercadolibre.com.co/mercusys-mc200-camara-wifi-seguridad-interior"
    "/p/MCO62320894"
)
URL_JBL = (
    "www.mercadolibre.com.co/audifonos-jbl-quantum-50-color-black/p/MCO18592847"
)
URL_CAFETERA = (
    "www.mercadolibre.com.co/cafetera-imusa-cafe-city-8000035657-color-negro"
    "/p/MCO18706339"
)
URL_XIAOMI = (
    "www.mercadolibre.com.co/xiaomi-smart-band-11-active-gris/p/MCO12345678"
)
URL_TV = (
    "www.mercadolibre.com.co/televisor-tcl-55-v6c-led-4k-smart-tv-google-negro"
    "/p/MCO51069838"
)
URL_SOCIAL = "https://www.mercadolibre.com.co/social/es20261126165900275?ref=abc"


def _pagina_social(polycards, imagen="https://http2.mlstatic.com/og.webp"):
    """Arma el HTML mínimo con el JSON que lee _producto_desde_social_meli."""
    data = {
        "appProps": {
            "pageProps": {
                "data": {
                    "components": [
                        {
                            "recommendation_data": {
                                "recommendation_info": {
                                    "polycards": [
                                        {
                                            "metadata": {
                                                "url": url,
                                                "url_params": "?matt_event_ts=1",
                                            }
                                        }
                                        for url in polycards
                                    ]
                                }
                            }
                        }
                    ]
                }
            }
        }
    }
    return (
        "<html><head>"
        f'<meta property="og:image" content="{imagen}">'
        "</head><body>"
        "<script id=\"__NORDIC_RENDERING_CTX__\">_n.ctx.r="
        f"{json.dumps(data)}</script></body></html>"
    )


def _respuesta(html, url=URL_SOCIAL):
    resp = MagicMock()
    resp.text = html
    resp.url = url
    resp.status_code = 200
    return resp


class ProductoDesdeSocialMeliTest(unittest.TestCase):
    def setUp(self):
        rc._IMAGEN_SOCIAL_MELI.clear()

    def test_elige_el_producto_que_coincide_con_el_titulo(self):
        # Reproduce el fallo: el primer polycard era una cámara y el bueno
        # (JBL Quantum 50) venía más abajo en la página.
        html = _pagina_social([URL_CAMARA, URL_JBL])
        with patch.object(rc.requests, "get", return_value=_respuesta(html)):
            producto, imagen = rc._producto_desde_social_meli(
                URL_SOCIAL, texto=MENSAJE_JBL
            )
        self.assertEqual(
            producto,
            "https://www.mercadolibre.com.co/audifonos-jbl-quantum-50-color-black"
            "/p/MCO18592847?matt_event_ts=1",
        )
        # El og:image era el de la cámara (primer polycard): no se usa.
        self.assertIsNone(imagen)

    def test_usa_imagen_si_el_producto_es_el_primero(self):
        html = _pagina_social(
            [URL_JBL], imagen="https://http2.mlstatic.com/jbl.webp"
        )
        with patch.object(rc.requests, "get", return_value=_respuesta(html)):
            producto, imagen = rc._producto_desde_social_meli(
                URL_SOCIAL, texto=MENSAJE_JBL
            )
        self.assertTrue(producto.endswith("/p/MCO18592847?matt_event_ts=1"))
        self.assertEqual(imagen, "https://http2.mlstatic.com/jbl.webp")

    def test_descarta_si_ningun_producto_coincide(self):
        html = _pagina_social([URL_CAMARA, URL_CAFETERA])
        with patch.object(rc.requests, "get", return_value=_respuesta(html)):
            producto, imagen = rc._producto_desde_social_meli(
                URL_SOCIAL, texto=MENSAJE_XIAOMI
            )
        self.assertIsNone(producto)
        self.assertIsNone(imagen)

    def test_palabra_generica_smart_no_valida_una_tv(self):
        # Caso real 2026-12-21/22: la página devolvió una TV TCL y "smart"
        # (genérica del título Xiaomi) la hizo pasar como coincidencia.
        html = _pagina_social([URL_TV])
        with patch.object(rc.requests, "get", return_value=_respuesta(html)):
            producto, imagen = rc._producto_desde_social_meli(
                URL_SOCIAL, texto=MENSAJE_XIAOMI
            )
        self.assertIsNone(producto)
        self.assertIsNone(imagen)

    def test_entre_recomendaciones_elige_el_xiaomi_y_no_la_tv(self):
        html = _pagina_social([URL_TV, URL_XIAOMI])
        with patch.object(rc.requests, "get", return_value=_respuesta(html)):
            producto, imagen = rc._producto_desde_social_meli(
                URL_SOCIAL, texto=MENSAJE_XIAOMI
            )
        self.assertTrue(producto.endswith("/p/MCO12345678?matt_event_ts=1"))
        self.assertIsNone(imagen)

    def test_lista_generica_sin_polycards_no_publica(self):
        # Variante /lists: no trae polycards (solo una vitrina genérica).
        data = {
            "appProps": {
                "pageProps": {
                    "lists": [{"item": [{"metadata": {"url": URL_CAMARA}}]}]
                }
            }
        }
        html = (
            "<html><head>"
            '<meta property="og:image" content="https://x/camara.webp">'
            "</head><body>"
            '<script id="__NORDIC_RENDERING_CTX__">_n.ctx.r='
            f"{json.dumps(data)}</script></body></html>"
        )
        with patch.object(rc.requests, "get", return_value=_respuesta(html)):
            producto, imagen = rc._producto_desde_social_meli(
                URL_SOCIAL, texto=MENSAJE_JBL
            )
        self.assertIsNone(producto)
        self.assertIsNone(imagen)

    def test_sin_texto_mantiene_primer_polycard(self):
        html = _pagina_social([URL_JBL])
        with patch.object(rc.requests, "get", return_value=_respuesta(html)):
            producto, imagen = rc._producto_desde_social_meli(URL_SOCIAL)
        self.assertTrue(producto.endswith("/p/MCO18592847?matt_event_ts=1"))
        self.assertIsNotNone(imagen)

    def test_titulo_tambien_funciona_con_xiaomi(self):
        html = _pagina_social([URL_CAFETERA, URL_XIAOMI])
        with patch.object(rc.requests, "get", return_value=_respuesta(html)):
            producto, imagen = rc._producto_desde_social_meli(
                URL_SOCIAL, texto=MENSAJE_XIAOMI
            )
        self.assertTrue(producto.endswith("/p/MCO12345678?matt_event_ts=1"))
        self.assertIsNone(imagen)

    def test_titulo_con_tildes_y_mayusculas_coincide(self):
        html = _pagina_social([URL_CAMARA, URL_JBL])
        texto = "📦 Producto: AUDÍFONOS JBL QUANTUM 50\n\n$ 76.705"
        with patch.object(rc.requests, "get", return_value=_respuesta(html)):
            producto, _ = rc._producto_desde_social_meli(
                URL_SOCIAL, texto=texto
            )
        self.assertTrue(producto.endswith("/p/MCO18592847?matt_event_ts=1"))

    def test_sin_titulo_en_el_mensaje_descarta(self):
        html = _pagina_social([URL_JBL])
        with patch.object(rc.requests, "get", return_value=_respuesta(html)):
            producto, imagen = rc._producto_desde_social_meli(
                URL_SOCIAL, texto="hola"
            )
        self.assertIsNone(producto)
        self.assertIsNone(imagen)

    def test_palabras_genericas_de_color_no_validan_otro_producto(self):
        self.assertEqual(
            rc._puntaje_producto_social(
                "Audífonos color negro", "https://www.mercadolibre.com.co/" + URL_CAMARA
            ),
            0,
        )
        self.assertEqual(
            rc._puntaje_producto_social(
                "Audífonos JBL Quantum 50, color negro",
                "https://www.mercadolibre.com.co/" + URL_JBL,
            ),
            3,
        )
        self.assertEqual(
            rc._puntaje_producto_social(
                "Xiaomi Smart Band 11 Active Gris, smartwatch con funciones",
                "https://www.mercadolibre.com.co/" + URL_TV,
            ),
            0,
        )
        # El número de modelo (13) ayuda a confirmar el producto correcto.
        self.assertEqual(
            rc._puntaje_producto_social(
                "Kit Instax Mini 13",
                "https://www.mercadolibre.com.co/kit-instax-mini-13/up/MCOU5908511847",
            ),
            2,
        )
        self.assertEqual(
            rc._puntaje_producto_social(
                "Kit Instax Mini 13",
                "https://www.mercadolibre.com.co/kit-instax-mini-12/up/MCOU5908511847",
            ),
            1,
        )

    def test_titulo_sin_palabras_suficientes_no_publica(self):
        # Título con una sola palabra distintiva: no alcanza para confirmar.
        html = _pagina_social([URL_JBL])
        texto = "📦 Producto: Audífonos color negro\n\n$ 76.705"
        with patch.object(rc.requests, "get", return_value=_respuesta(html)):
            producto, imagen = rc._producto_desde_social_meli(
                URL_SOCIAL, texto=texto
            )
        self.assertIsNone(producto)
        self.assertIsNone(imagen)


class AvisoPerfilMeliTest(unittest.TestCase):
    def setUp(self):
        rc._PERFILES_MELI_AVISADOS.clear()

    def test_avisa_una_vez_por_link_original(self):
        with patch.object(rc, "enviar_alerta") as alerta:
            rc._avisar_perfil_meli(
                "https://www.mercadolibre.com.co/social/perfil/lists",
                link_original="https://meli.la/AAA111",
            )
            rc._avisar_perfil_meli(
                "https://www.mercadolibre.com.co/social/perfil/lists",
                link_original="https://meli.la/BBB222",
            )
            rc._avisar_perfil_meli(
                "https://www.mercadolibre.com.co/social/perfil/lists",
                link_original="https://meli.la/AAA111",
            )
        self.assertEqual(alerta.call_count, 2)
        primer_mensaje = alerta.call_args_list[0].args[0]
        self.assertIn("https://meli.la/AAA111", primer_mensaje)
        self.assertIn("Abrió en:", primer_mensaje)


class LimpiarLinkMeliSocialTest(unittest.TestCase):
    def setUp(self):
        rc._IMAGEN_SOCIAL_MELI.clear()
        rc._PERFILES_MELI_AVISADOS.clear()

    def test_limpiar_link_meli_devuelve_el_producto_correcto(self):
        html = _pagina_social([URL_CAMARA, URL_JBL])
        with patch.object(rc.requests, "get", return_value=_respuesta(html)):
            limpio = rc._limpiar_link_meli(URL_SOCIAL, texto=MENSAJE_JBL)
        self.assertEqual(
            limpio,
            "https://www.mercadolibre.com.co/"
            "audifonos-jbl-quantum-50-color-black/p/MCO18592847",
        )

    def test_limpiar_link_meli_descarta_si_no_coincide(self):
        html = _pagina_social([URL_CAMARA])
        with patch.object(rc.requests, "get", return_value=_respuesta(html)), \
                patch.object(rc, "_avisar_perfil_meli") as avisar:
            limpio = rc._limpiar_link_meli(URL_SOCIAL, texto=MENSAJE_JBL)
        self.assertIsNone(limpio)
        avisar.assert_called_once_with(URL_SOCIAL, link_original=None)

    def test_link_directo_de_producto_no_se_modifica(self):
        directo = (
            "https://www.mercadolibre.com.co/audifonos-jbl-quantum-50-color-black"
            "/p/MCO18592847?matt_tool=78241955&matt_word=abc"
        )
        limpio = rc._limpiar_link_meli(directo, texto=MENSAJE_JBL)
        self.assertEqual(
            limpio,
            "https://www.mercadolibre.com.co/"
            "audifonos-jbl-quantum-50-color-black/p/MCO18592847",
        )

    def test_limpiar_link_tienda_pasa_el_texto(self):
        html = _pagina_social([URL_CAMARA, URL_JBL])
        with patch.object(rc.requests, "get", return_value=_respuesta(html)):
            limpio = rc.limpiar_link_tienda(
                URL_SOCIAL, "mercadolibre.com", texto=MENSAJE_JBL
            )
        self.assertEqual(
            limpio,
            "https://www.mercadolibre.com.co/"
            "audifonos-jbl-quantum-50-color-black/p/MCO18592847",
        )


if __name__ == "__main__":
    unittest.main()
