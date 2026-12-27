"""Pruebas de las insignias de envío con aviso de impuestos (sin red).

Desde el 24-dic-2026 el bot avisa "e IMPUESTOS INCLUIDOS" en las insignias de
envío gratis / elegible / Prime, PERO SOLO si el mensaje original menciona
impuestos, IVA o importación. Si el canal solo dice "Envío Gratis" (ej.
MercadoLibre de ElPromoHunter) la insignia sale sin esa coletilla. Casillero
NO lo dice nunca (ahí el impuesto de importación no viene incluido).

Se ejecutan con:
    python -m unittest test_badges.py
"""

import os
import unittest

# revisar_canales importa aprobaciones/config y exige estas variables al
# importarse; en producción vienen de los Secrets de GitHub Actions.
for _var in (
    "TELEGRAM_API_ID",
    "TELEGRAM_API_HASH",
    "TELEGRAM_SESSION",
    "TELEGRAM_BOT_TOKEN",
):
    os.environ.setdefault(_var, "prueba")

import badges
import revisar_canales as rc


class InsigniasEnvioTest(unittest.TestCase):
    def test_insignias_con_impuestos_avisan_impuestos_incluidos(self):
        for insignia in (
            badges.BADGE_ENVIO_GRATIS,
            badges.BADGE_ENVIO_ELEGIBLE,
            badges.BADGE_ENVIO_PRIME,
        ):
            self.assertIn("IMPUESTOS INCLUIDOS", insignia)

    def test_insignias_sin_impuestos_no_lo_afirman(self):
        for insignia in (
            badges.BADGE_ENVIO_GRATIS_SIN_IMPUESTOS,
            badges.BADGE_ENVIO_ELEGIBLE_SIN_IMPUESTOS,
            badges.BADGE_ENVIO_PRIME_SIN_IMPUESTOS,
        ):
            self.assertNotIn("IMPUESTOS", insignia)

    def test_casillero_no_afirma_impuestos_incluidos(self):
        self.assertNotIn("IMPUESTOS", badges.BADGE_ENVIO_CASILLERO)

    def test_detectar_envio_con_insignias_nuevas(self):
        self.assertEqual(badges.detectar_envio(badges.BADGE_ENVIO_PRIME), "prime")
        self.assertEqual(badges.detectar_envio(badges.BADGE_ENVIO_ELEGIBLE), "elegible")
        self.assertEqual(badges.detectar_envio(badges.BADGE_ENVIO_GRATIS), "gratis")
        self.assertEqual(
            badges.detectar_envio(badges.BADGE_ENVIO_CASILLERO), "casillero"
        )

    def test_retrocompatibilidad_con_insignias_sin_impuestos(self):
        # Textos anteriores / sin mención de impuestos: tienen que seguir
        # detectando su envío igual que antes.
        for valor, insignia in badges.BADGES_ENVIO_ANTERIORES:
            self.assertEqual(badges.detectar_envio(insignia), valor)
        self.assertEqual(badges.detectar_envio(badges.BADGE_ENVIO_GRATIS_SIN_IMPUESTOS), "gratis")
        self.assertEqual(badges.detectar_envio(badges.BADGE_ENVIO_ELEGIBLE_SIN_IMPUESTOS), "elegible")
        self.assertEqual(badges.detectar_envio(badges.BADGE_ENVIO_PRIME_SIN_IMPUESTOS), "prime")

    def test_retrocompatibilidad_sin_emoji_ni_signos(self):
        self.assertEqual(badges.detectar_envio("envio gratis con prime"), "prime")
        self.assertEqual(
            badges.detectar_envio("elegible para envio gratis"), "elegible"
        )
        self.assertEqual(badges.detectar_envio("envio gratis"), "gratis")

    def test_sin_insignia_no_inventa_envio(self):
        self.assertIsNone(badges.detectar_envio(""))
        self.assertIsNone(badges.detectar_envio(None))
        self.assertIsNone(badges.detectar_envio("solo con prime"))


class TextoPublicadoTest(unittest.TestCase):
    def _texto(self, pie, extra=""):
        original = (
            "OFERTA\n\n"
            "Audífonos Bluetooth con cancelación de ruido\n\n"
            "Precio: $120.000 COP\n\n"
            f"{pie}\n\n"
            f"{extra}\n\n"
            "https://www.amazon.com/dp/B000000000"
        )
        texto, _, _ = rc.reescribir_texto(original, "https://www.amazon.com/dp/B000000000")
        return texto

    def test_envio_gratis_sin_mencion_no_lleva_impuestos(self):
        texto = self._texto("Envío Gratis")
        self.assertIn(badges.BADGE_ENVIO_GRATIS_SIN_IMPUESTOS, texto)
        self.assertNotIn("IMPUESTOS INCLUIDOS", texto)

    def test_elegible_sin_mencion_no_lleva_impuestos(self):
        texto = self._texto("Elegible para envío GRATIS")
        self.assertIn(badges.BADGE_ENVIO_ELEGIBLE_SIN_IMPUESTOS, texto)
        self.assertNotIn("IMPUESTOS INCLUIDOS", texto)

    def test_prime_sin_mencion_no_lleva_impuestos_y_si_prueba(self):
        texto = self._texto("Envío gratis con Prime")
        self.assertIn(badges.BADGE_ENVIO_PRIME_SIN_IMPUESTOS, texto)
        self.assertNotIn("IMPUESTOS INCLUIDOS", texto)
        self.assertIn("🎁 Prueba gratis de Prime", texto)

    def test_envio_gratis_con_impuestos_mencionados_si_lleva(self):
        for extra in ("Impuestos incluidos", "Precio con IVA", "Total + importación"):
            texto = self._texto("Envío Gratis", extra)
            self.assertIn(badges.BADGE_ENVIO_GRATIS, texto, extra)
            self.assertIn("IMPUESTOS INCLUIDOS", texto, extra)

    def test_elegible_con_precio_con_iva_lo_dice_la_nota_no_la_insignia(self):
        # El canal escribió un monto con IVA: la nota bajo el precio ya avisa
        # del IVA, así que la insignia de envío NO repite "e IMPUESTOS INCLUIDOS".
        texto = self._texto("Elegible para envío GRATIS", "Precio con IVA: $140.000 COP")
        self.assertIn(badges.BADGE_ENVIO_ELEGIBLE_SIN_IMPUESTOS, texto)
        self.assertIn("🧾 Este precio ya incluye IVA", texto)
        self.assertNotIn("IMPUESTOS INCLUIDOS", texto)

    def test_prime_con_importacion_mencionada_lo_dice_la_nota_no_la_insignia(self):
        texto = self._texto("Envío gratis con Prime", "Total + importación: $150.000 COP")
        self.assertIn(badges.BADGE_ENVIO_PRIME_SIN_IMPUESTOS, texto)
        self.assertIn("✈️ Este precio ya incluye importación", texto)
        self.assertNotIn("IMPUESTOS INCLUIDOS", texto)
        self.assertIn("🎁 Prueba gratis de Prime", texto)

    def test_envio_gratis_con_precio_con_impuestos_usa_la_palabra_del_canal(self):
        texto = self._texto("Envío Gratis", "Precio con impuestos: $140.000 COP")
        self.assertIn(badges.BADGE_ENVIO_GRATIS_SIN_IMPUESTOS, texto)
        self.assertIn("🧾 Este precio ya incluye impuestos", texto)
        self.assertNotIn("IMPUESTOS INCLUIDOS", texto)

    def test_extraer_badges_respeta_impuestos_ya_avisados(self):
        original = "Envío GRATIS\n\nPrecio con IVA: $140.000 COP"
        self.assertIn(
            badges.BADGE_ENVIO_GRATIS,
            rc.extraer_badges(original, impuestos_ya_avisados=False),
        )
        self.assertIn(
            badges.BADGE_ENVIO_GRATIS_SIN_IMPUESTOS,
            rc.extraer_badges(original, impuestos_ya_avisados=True),
        )
        self.assertNotIn(
            "IMPUESTOS INCLUIDOS",
            " | ".join(rc.extraer_badges(original, impuestos_ya_avisados=True)),
        )

    def test_iva_no_se_confunde_dentro_de_otra_palabra(self):
        # "privada"/"derivada" contienen "iva" pero no son IVA.
        texto = self._texto("Envío Gratis", "Marca privada")
        self.assertIn(badges.BADGE_ENVIO_GRATIS_SIN_IMPUESTOS, texto)
        self.assertNotIn("IMPUESTOS INCLUIDOS", texto)

    def test_casillero_no_dice_impuestos(self):
        texto = self._texto("Requiere casillero USA", "Impuestos incluidos")
        self.assertIn(badges.BADGE_ENVIO_CASILLERO, texto)
        self.assertNotIn("IMPUESTOS INCLUIDOS", texto)


class EjemploMercadoLibreTest(unittest.TestCase):
    """Caso real reportado (TV Hisense): el original solo dice Envio Gratis."""

    def test_tv_hisense_mercadolibre_sin_impuestos(self):
        original = (
            "#MERCADOLIBRE #COMPRAS #AD🔥CUPON 200.000 OFF HISENSE\n\n"
            "1.349.900\n"
            "Envio Gratis\n\n"
            "Televisor Hisense | 50 Pulgadas | ULED MiniLED 4K | 50U6ESV\n\n"
            "COMPRA AQUI\n"
            "https://meli.la/17umMrp"
        )
        link = (
            "https://www.mercadolibre.com.co/televisor-hisense-50-pulgadas-"
            "uled-miniled-4k-50u6esv/p/MCO73403342"
            "?matt_tool=78241955&matt_word=mm20260910150339745"
        )
        texto, _, _ = rc.reescribir_texto(original, link)
        self.assertIn("🚚 ¡Envío GRATIS!", texto)
        self.assertNotIn("IMPUESTOS INCLUIDOS", texto)


if __name__ == "__main__":
    unittest.main()
