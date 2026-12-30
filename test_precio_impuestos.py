"""Pruebas del precio total con IVA / importación / envío (sin red).

ElPromoHunter (Amazon) manda, además del precio base:
  "🧾 Precio con IVA: $40.507 COP"
  "✈️ Total + importación: $1.373.692 COP"
  "🚚 Total + envío: $531.841 COP"

El bot debe mostrar ESE monto (es lo que la persona paga de verdad) y una
línea debajo aclarando qué incluye. Los mensajes usados son reales del canal
(24-dic-2026, lectura pública de https://t.me/s/ElPromoHunter).

Se ejecutan con:
    python -m unittest test_precio_impuestos.py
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

import oferta_radar
import revisar_canales as rc

LINK_AMAZON = "https://www.amazon.com/dp/B0BTZB7F88"

# ElPromoHunter 100154 — Envío GRATIS + Precio con IVA.
MSG_ENVIO_GRATIS_IVA = (
    "🚚¡Envío GRATIS!🚚\n\n"
    "📦 Producto: Columbia Media cremallera Hart Mountain II para hombre.\n\n"
    "⭐️ Calificación: 4.6 (4.837)\n"
    "💸 Precio: $137.341 COP (original $274.683 COP)\n"
    "🧾 Precio con IVA: $174.997 COP\n"
    "🏷️ Cupón: ¡No necesita!\n"
    "🔗 Ver oferta: https://elph.site/y3r3ft\n\n"
    "⚠️ La oferta puede expirar en cualquier momento.\n#ad"
)

# ElPromoHunter 100169 — Elegible + Precio con IVA + cupón.
MSG_ELEGIBLE_IVA = (
    "🚚¡Elegible para envío GRATIS!🚚\n\n"
    "📦 Producto: Peptide Glow Serum, 1.35 fl oz para piel seca y opaca.\n\n"
    "⭐️ Calificación: 4.7 (17)\n"
    "💸 Precio: $20.653 COP (original $59.074 COP)\n"
    "🧾 Precio con IVA: $40.507 COP\n"
    "🏷️ Cupón: Seleccionable 15% + 4BVU7QF5\n"
    "🔗 Ver oferta: https://elph.site/eYsdXy\n\n"
    "⚠️ La oferta puede expirar en cualquier momento.\n#ad #salud"
)

# ElPromoHunter 100161 — Total + importación (sin insignia de envío).
MSG_IMPORTACION = (
    "📦 Producto: AMD Ryzen 7 7800X3D, procesador de escritorio de 8 núcleos y 16 hilos.\n\n"
    "⭐️ Calificación: 4.8 (8.586)\n"
    "💸 Precio: $1.146.714 COP (original $1.561.173 COP)\n"
    "✈️ Total + importación: $1.373.692 COP\n"
    "🏷️ Cupón: ¡No necesita!\n"
    "🔗 Ver oferta: https://elph.site/YKf5Wd\n\n"
    "⚠️ La oferta puede expirar en cualquier momento.\n#ad #pc"
)

# ElPromoHunter 100180 — Total + envío (sin insignia).
MSG_TOTAL_ENVIO = (
    "📦 Producto: Sceptre Monitor para juegos de 27\" (68.6 cm) con DisplayPort x2 y HDMI, 180 Hz.\n\n"
    "⭐️ Calificación: 4.6 (181)\n"
    "💸 Precio: $312.825 COP (original $399.750 COP)\n"
    "🚚 Total + envío: $531.841 COP\n"
    "🏷️ Cupón: ¡No necesita!\n"
    "🔗 Ver oferta: https://elph.site/Nq6b7w\n\n"
    "⚠️ La oferta puede expirar en cualquier momento.\n#ad #tecnologia"
)

# Mensaje normal, sin precio total.
MSG_NORMAL = (
    "OFERTA\n\n"
    "Audífonos Bluetooth con cancelación de ruido\n\n"
    "Precio: $120.000 COP\n\n"
    "Envío Gratis\n\n"
    "https://www.amazon.com/dp/B000000000"
)


class PrecioConIvaTest(unittest.TestCase):
    def test_extraer_precio_usa_el_precio_con_iva(self):
        self.assertEqual(rc.extraer_precio(MSG_ELEGIBLE_IVA, LINK_AMAZON), "~$42.100 COP")
        self.assertEqual(rc.extraer_precio(MSG_ENVIO_GRATIS_IVA, LINK_AMAZON), "~$181.500 COP")

    def test_nota_precio_incluye_iva(self):
        self.assertEqual(rc.nota_precio_incluido(MSG_ELEGIBLE_IVA), "🧾 Este precio ya incluye IVA")
        self.assertEqual(rc.nota_precio_incluido(MSG_ENVIO_GRATIS_IVA), "🧾 Este precio ya incluye IVA")

    def test_mensaje_publicado_muestra_precio_con_iva_y_nota(self):
        texto, _, precio = rc.reescribir_texto(MSG_ELEGIBLE_IVA, LINK_AMAZON)
        self.assertEqual(precio, "~$42.100 COP")
        self.assertIn("💸 Precio: ~$42.100 COP", texto)
        self.assertNotIn("~$21.500 COP", texto)  # el precio base ya no se muestra
        self.assertIn("🧾 Este precio ya incluye IVA", texto)
        # La nota ya avisa del IVA: la insignia de envío NO repite
        # "e IMPUESTOS INCLUIDOS".
        self.assertIn("Elegible para envío GRATIS!", texto)
        self.assertNotIn("IMPUESTOS INCLUIDOS", texto)

    def test_envio_gratis_con_iva_no_repite_impuestos_en_la_insignia(self):
        texto, _, precio = rc.reescribir_texto(MSG_ENVIO_GRATIS_IVA, LINK_AMAZON)
        self.assertEqual(precio, "~$181.500 COP")
        self.assertIn("💸 Precio: ~$181.500 COP", texto)
        self.assertIn("🧾 Este precio ya incluye IVA", texto)
        self.assertIn("🚚 ¡Envío GRATIS!", texto)
        self.assertNotIn("IMPUESTOS INCLUIDOS", texto)


class PrecioConImpuestosTest(unittest.TestCase):
    def test_precio_con_impuestos_usa_la_misma_palabra_del_canal(self):
        original = (
            "📦 Producto: Prueba\n\n"
            "💸 Precio: $100.000 COP\n"
            "🧾 Precio con impuestos: $119.000 COP\n"
            "🔗 Ver oferta: https://elph.site/abc123"
        )
        self.assertEqual(rc.nota_precio_incluido(original), "🧾 Este precio ya incluye impuestos")
        self.assertEqual(rc.extraer_precio(original, LINK_AMAZON), "~$123.500 COP")

    def test_total_con_impuestos_tambien_cuenta(self):
        original = (
            "📦 Producto: Prueba\n\n"
            "💸 Precio: $100.000 COP\n"
            "🧾 Total con impuestos: $119.000 COP\n"
        )
        self.assertEqual(rc.nota_precio_incluido(original), "🧾 Este precio ya incluye impuestos")
        self.assertIn(
            "🧾 Este precio ya incluye impuestos",
            rc.reescribir_texto(original, LINK_AMAZON)[0],
        )


class PrecioTotalTest(unittest.TestCase):
    def test_importacion_usa_el_total_y_agrega_nota(self):
        self.assertEqual(rc.extraer_precio(MSG_IMPORTACION, LINK_AMAZON), "~$1.424.600 COP")
        self.assertEqual(rc.nota_precio_incluido(MSG_IMPORTACION), "✈️ Este precio ya incluye importación")
        texto, _, precio = rc.reescribir_texto(MSG_IMPORTACION, LINK_AMAZON)
        self.assertEqual(precio, "~$1.424.600 COP")
        self.assertIn("💸 Precio: ~$1.424.600 COP", texto)
        self.assertIn("✈️ Este precio ya incluye importación", texto)
        self.assertNotIn("🧾 Este precio ya incluye IVA", texto)

    def test_total_mas_envio_usa_el_total_y_agrega_nota(self):
        self.assertEqual(rc.extraer_precio(MSG_TOTAL_ENVIO, LINK_AMAZON), "~$551.600 COP")
        self.assertEqual(rc.nota_precio_incluido(MSG_TOTAL_ENVIO), "🚚 Este precio ya incluye envío")
        texto, _, precio = rc.reescribir_texto(MSG_TOTAL_ENVIO, LINK_AMAZON)
        self.assertEqual(precio, "~$551.600 COP")
        self.assertIn("🚚 Este precio ya incluye envío", texto)

    def test_total_mas_envio_conserva_aviso_de_impuestos_en_linea_aparte(self):
        # La nota del precio habla del ENVÍO, no de impuestos: si el original
        # también trae "e IMPUESTOS INCLUIDOS", se conserva el aviso en su
        # propia línea debajo del precio y la insignia de envío queda limpia.
        original = (
            "🚚¡Envío GRATIS e IMPUESTOS INCLUIDOS!🚚\n\n"
            "📦 Producto: Prueba\n\n"
            "💸 Precio: $100.000 COP\n"
            "🚚 Total + envío: $120.000 COP\n"
            "🔗 Ver oferta: https://elph.site/abc123"
        )
        texto, _, _ = rc.reescribir_texto(original, LINK_AMAZON)
        self.assertIn("🚚 Este precio ya incluye envío", texto)
        self.assertIn("🧾 Este precio ya incluye impuestos", texto)
        self.assertIn("🚚 ¡Envío GRATIS!", texto)
        self.assertNotIn("e IMPUESTOS INCLUIDOS", texto)

    def test_mensaje_normal_no_lleva_nota(self):
        self.assertIsNone(rc.nota_precio_incluido(MSG_NORMAL))
        texto, _, _ = rc.reescribir_texto(MSG_NORMAL, "https://www.amazon.com/dp/B000000000")
        self.assertNotIn("Este precio ya incluye", texto)

    def test_insignia_impuestos_incluidos_no_se_confunde_con_precio(self):
        # La insignia "e IMPUESTOS INCLUIDOS!" no trae un monto pegado:
        # no debe tomarse como "Precio con IVA".
        texto = (
            "🚚¡Envío GRATIS e IMPUESTOS INCLUIDOS!🚚\n\n"
            "📦 Producto: Audífonos Bluetooth\n\n"
            "💸 Precio: $50.000 COP\n"
            "🔗 Ver oferta: https://elph.site/abc123"
        )
        self.assertIsNone(rc.nota_precio_incluido(texto))
        self.assertEqual(rc.extraer_precio(texto, LINK_AMAZON), "~$51.900 COP")

    def test_iva_incluido_con_dos_puntos_tambien_cuenta(self):
        texto = "📦 Producto: Prueba\n\n💸 Precio: $20.000 COP\n🧾 IVA incluido: $23.800 COP\n"
        self.assertEqual(rc.extraer_precio(texto, LINK_AMAZON), "~$24.700 COP")
        self.assertEqual(rc.nota_precio_incluido(texto), "🧾 Este precio ya incluye IVA")


class OfertaRadarNoSeRompeTest(unittest.TestCase):
    def test_oferta_radar_lee_el_precio_con_iva_y_la_nota_no_estorba(self):
        texto, _, _ = rc.reescribir_texto(MSG_ELEGIBLE_IVA, LINK_AMAZON, link_secundario=None)
        # El link real publicado lleva el tag de afiliado; para la prueba basta
        # reemplazarlo por el link limpio que espera Oferta Radar.
        texto = texto.replace(
            "⚡ Ver oferta: https://www.amazon.com/dp/B0BTZB7F88",
            f"⚡ Ver oferta: {LINK_AMAZON}?tag=benatechs00-20",
        )
        datos = oferta_radar._extraer_datos_de_texto(texto)
        self.assertEqual(datos["price"], 42100)
        self.assertEqual(datos["currency"], "COP")
        self.assertEqual(datos["tienda"], "amazon")
        self.assertEqual(datos["externalId"], "B0BTZB7F88")
        self.assertEqual(datos["shipping"], "elegible")
        self.assertFalse(datos["isPrime"])
        self.assertEqual(datos["product"], "Peptide Glow Serum, 1.35 fl oz para piel seca y opaca.")
        self.assertEqual(datos["coupon"], "Seleccionable 15% + 4BVU7QF5")
        self.assertEqual(
            datos["affiliateUrl"], "https://www.amazon.com/dp/B0BTZB7F88?tag=benatechs00-20"
        )

    def test_oferta_radar_lee_el_total_con_importacion(self):
        texto, _, _ = rc.reescribir_texto(MSG_IMPORTACION, LINK_AMAZON)
        texto = texto.replace(
            "⚡ Ver oferta: https://www.amazon.com/dp/B0BTZB7F88",
            f"⚡ Ver oferta: {LINK_AMAZON}?tag=benatechs00-20",
        )
        datos = oferta_radar._extraer_datos_de_texto(texto)
        self.assertEqual(datos["price"], 1424600)
        self.assertEqual(datos["currency"], "COP")
        self.assertEqual(datos["externalId"], "B0BTZB7F88")
        # La nota ("Este precio ya incluye importación") no es una insignia de envío.
        self.assertIsNone(datos["shipping"])
        self.assertFalse(datos["isPrime"])


class PrecioSinSeparadorMilesTest(unittest.TestCase):
    """Clubgratis escribe precios enteros en USD sin separador de miles
    ("💰1123 IVA Incluido"). Antes la regex tomaba solo 3 cifras ("112") y
    publicó la RTX 5070 de US$1123 en ~$397.000 COP (30-dic-2026)."""

    MSG_CLUBGRATIS_RTX = (
        "➡️  💰1123 IVA Incluido\n\n"
        "msi Tarjeta gráfica Gaming RTX 5070 12G Doctor Doom Edition OC\n"
        "#TarjetaGrafica #Gaming #PC\n"
        "#ad\n\n\n"
        " Comprar en Amazon https://joylink.io/clubgratis/flawless-doctor-doom-graphics-card\n\n"
        "Aportes con @Aclubgrabot"
    )

    def test_precio_entero_de_4_cifras_no_se_corta(self):
        # Tasa fija para que la prueba no dependa de la red.
        with patch.object(rc, "_obtener_tasa_a_cop", return_value=4000):
            precio = rc.extraer_precio(self.MSG_CLUBGRATIS_RTX, LINK_AMAZON)
        # 1123 USD x 4000 x 1.037 = 4.658.204 -> redondea a la centena arriba.
        self.assertEqual(precio, "~$4.658.300 COP")

    def test_precio_decimal_de_4_cifras_no_se_corta(self):
        # Clubgratis: "💰1399.99" (MacBook Air M5) se leía como 139.
        texto = "➡️  💰1399.99\n#ad\n\nApple MacBook Air 13 pulgadas M5"
        with patch.object(rc, "_obtener_tasa_a_cop", return_value=4000):
            precio = rc.extraer_precio(texto, LINK_AMAZON)
        # 1399.99 USD x 4000 x 1.037 = 5.807.158,52 -> centena arriba.
        self.assertEqual(precio, "~$5.807.200 COP")

    def test_precio_con_espacio_como_separador_de_miles(self):
        # Mensaje real de Clubgratis (22-dic-2026): "💰 117 915".
        texto = (
            "➡️ 💰 117 915\n"
            "🎟️ Cupón: YOREGALO\n\n"
            "Ventilador de Pedestal Samurai Air Power de 40.64 cm Negro con 3 Velocidades\n\n"
            "🛒 Comprar en Mercado Libre: https://meli.la/1Wje39C\n\n"
            "Aportes con @Aclubgrabot"
        )
        link_meli = (
            "https://www.mercadolibre.com.co/ventilador-de-pedestal-samurai-air-power-"
            "de-4064-cm-negro-con-3-velocidades/p/MCO28324014"
        )
        self.assertEqual(
            rc.extraer_precio(texto, link_meli, sin_colchon=True), "$117.915 COP"
        )

    def test_total_con_iva_de_varias_cifras_lee_el_monto_completo(self):
        texto = "Precio con IVA: $112 300 COP\n"
        self.assertEqual(rc.extraer_precio(texto, LINK_AMAZON), "~$116.500 COP")

    def test_precio_anterior_de_varias_cifras_lee_el_monto_completo(self):
        texto = "Precio: $900.000 COP (original $1 123 000 COP)"
        self.assertEqual(rc.extraer_precio_original(texto, LINK_AMAZON), 1164600)


if __name__ == "__main__":
    unittest.main()
