"""Pruebas de las insignias de envío con aviso de impuestos (sin red).

Desde el 24-dic-2026 el bot avisa "e IMPUESTOS INCLUIDOS" en las insignias de
envío gratis / elegible / Prime, igual que ReviuDescuentos. Casillero NO lo
dice (ahí el impuesto de importación no viene incluido en el precio).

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
    def test_insignias_nuevas_avisan_impuestos_incluidos(self):
        for insignia in (
            badges.BADGE_ENVIO_GRATIS,
            badges.BADGE_ENVIO_ELEGIBLE,
            badges.BADGE_ENVIO_PRIME,
        ):
            self.assertIn("IMPUESTOS INCLUIDOS", insignia)

    def test_casillero_no_afirma_impuestos_incluidos(self):
        self.assertNotIn("IMPUESTOS", badges.BADGE_ENVIO_CASILLERO)

    def test_detectar_envio_con_insignias_nuevas(self):
        self.assertEqual(badges.detectar_envio(badges.BADGE_ENVIO_PRIME), "prime")
        self.assertEqual(badges.detectar_envio(badges.BADGE_ENVIO_ELEGIBLE), "elegible")
        self.assertEqual(badges.detectar_envio(badges.BADGE_ENVIO_GRATIS), "gratis")
        self.assertEqual(
            badges.detectar_envio(badges.BADGE_ENVIO_CASILLERO), "casillero"
        )

    def test_retrocompatibilidad_con_insignias_anteriores(self):
        # Mensajes viejos ya guardados (pendientes/aprobados) sin la coletilla
        # de impuestos tienen que seguir detectando su envío igual que antes.
        for valor, insignia in badges.BADGES_ENVIO_ANTERIORES:
            self.assertEqual(badges.detectar_envio(insignia), valor)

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
    def _texto(self, pie):
        original = (
            "OFERTA\n\n"
            "Audífonos Bluetooth con cancelación de ruido\n\n"
            "Precio: $120.000 COP\n\n"
            f"{pie}\n\n"
            "https://www.amazon.com/dp/B000000000"
        )
        texto, _, _ = rc.reescribir_texto(original, "https://www.amazon.com/dp/B000000000")
        return texto

    def test_envio_gratis_lleva_impuestos_incluidos(self):
        texto = self._texto("Envío Gratis")
        self.assertIn(badges.BADGE_ENVIO_GRATIS, texto)
        self.assertIn("IMPUESTOS INCLUIDOS", texto)

    def test_elegible_lleva_impuestos_incluidos(self):
        texto = self._texto("Elegible para envío GRATIS")
        self.assertIn(badges.BADGE_ENVIO_ELEGIBLE, texto)

    def test_prime_lleva_impuestos_incluidos_y_prueba(self):
        texto = self._texto("Envío gratis con Prime")
        self.assertIn(badges.BADGE_ENVIO_PRIME, texto)
        self.assertIn("IMPUESTOS INCLUIDOS", texto)
        self.assertIn("🎁 Prueba gratis de Prime", texto)

    def test_casillero_no_dice_impuestos(self):
        texto = self._texto("Requiere casillero USA")
        self.assertIn(badges.BADGE_ENVIO_CASILLERO, texto)
        self.assertNotIn("IMPUESTOS INCLUIDOS", texto)


if __name__ == "__main__":
    unittest.main()
