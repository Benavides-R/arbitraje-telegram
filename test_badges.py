"""Pruebas de las insignias de envío y la nota de impuestos (sin red).

Desde el 28-dic-2026 las insignias de envío ya NO llevan pegada la coletilla
"e IMPUESTOS INCLUIDOS": si el mensaje original menciona impuestos, IVA o
importación, el bot lo avisa en su propia línea debajo del precio
("🧾 Este precio ya incluye impuestos"), igual que la nota de IVA. Si el canal
solo dice "Envío Gratis" (ej. MercadoLibre de ElPromoHunter) no agrega nada de
impuestos. Casillero NO lo dice nunca (ahí el impuesto de importación no viene
incluido).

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
    def test_insignias_envio_no_llevan_impuestos_pegados(self):
        for insignia in (
            badges.BADGE_ENVIO_GRATIS,
            badges.BADGE_ENVIO_ELEGIBLE,
            badges.BADGE_ENVIO_PRIME,
            badges.BADGE_ENVIO_CASILLERO,
        ):
            self.assertNotIn("IMPUESTOS", insignia)

    def test_insignias_viejas_con_impuestos_se_siguen_reconociendo(self):
        for insignia in (
            badges.BADGE_ENVIO_GRATIS_CON_IMPUESTOS,
            badges.BADGE_ENVIO_ELEGIBLE_CON_IMPUESTOS,
            badges.BADGE_ENVIO_PRIME_CON_IMPUESTOS,
        ):
            self.assertIn("IMPUESTOS INCLUIDOS", insignia)

    def test_detectar_envio_con_insignias_nuevas(self):
        self.assertEqual(badges.detectar_envio(badges.BADGE_ENVIO_PRIME), "prime")
        self.assertEqual(badges.detectar_envio(badges.BADGE_ENVIO_ELEGIBLE), "elegible")
        self.assertEqual(badges.detectar_envio(badges.BADGE_ENVIO_GRATIS), "gratis")
        self.assertEqual(
            badges.detectar_envio(badges.BADGE_ENVIO_CASILLERO), "casillero"
        )

    def test_retrocompatibilidad_con_insignias_con_impuestos(self):
        # Mensajes viejos guardados (pendientes/aprobados) con la coletilla
        # "e IMPUESTOS INCLUIDOS": tienen que seguir detectando su envío.
        for valor, insignia in badges.BADGES_ENVIO_ANTERIORES:
            self.assertEqual(badges.detectar_envio(insignia), valor)
        self.assertEqual(
            badges.detectar_envio(
                "Oferta\n🚚 ¡Envío GRATIS e IMPUESTOS INCLUIDOS!\nPrecio $10.000"
            ),
            "gratis",
        )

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
        self.assertIn(badges.BADGE_ENVIO_GRATIS, texto)
        self.assertNotIn("IMPUESTOS", texto)
        self.assertNotIn("ya incluye impuestos", texto)

    def test_elegible_sin_mencion_no_lleva_impuestos(self):
        texto = self._texto("Elegible para envío GRATIS")
        self.assertIn(badges.BADGE_ENVIO_ELEGIBLE, texto)
        self.assertNotIn("IMPUESTOS", texto)
        self.assertNotIn("ya incluye impuestos", texto)

    def test_prime_sin_mencion_no_lleva_impuestos_y_si_prueba(self):
        texto = self._texto("Envío gratis con Prime")
        self.assertIn(badges.BADGE_ENVIO_PRIME, texto)
        self.assertNotIn("IMPUESTOS", texto)
        self.assertIn("🎁 Prueba gratis de Prime", texto)

    def test_impuestos_mencionados_salen_en_linea_aparte(self):
        casos = [
            ("Impuestos incluidos", "🧾 Este precio ya incluye impuestos"),
            ("Envío GRATIS e IMPUESTOS INCLUIDOS", "🧾 Este precio ya incluye impuestos"),
            ("Envío GRATIS e IVA incluido", "🧾 Este precio ya incluye IVA"),
            ("Precio con IVA", "🧾 Este precio ya incluye IVA"),
            ("Precio con IVA: $140.000 COP", "🧾 Este precio ya incluye IVA"),
            (
                "Total + importación",
                "✈️ Este precio ya incluye importación",
            ),
        ]
        for extra, nota_esperada in casos:
            pie = "Envío Gratis" if extra.startswith(("Impuestos", "Precio", "Total")) else ""
            if not pie:
                # El aviso viene en el propio pie ("Envío GRATIS e ...").
                texto = self._texto(extra)
            else:
                texto = self._texto(pie, extra)
            self.assertIn(nota_esperada, texto, extra)
            self.assertIn(badges.BADGE_ENVIO_GRATIS, texto, extra)
            self.assertNotIn("e IMPUESTOS INCLUIDOS", texto, extra)
            self.assertNotIn("IMPUESTOS INCLUIDOS", texto, extra)
            # La nota va en su propia línea, justo debajo del precio y antes
            # de la insignia de envío.
            lineas = texto.split("\n")
            i_precio = next(i for i, l in enumerate(lineas) if l.startswith("💸 Precio:"))
            i_nota = next(i for i, l in enumerate(lineas) if l == nota_esperada)
            i_badge = next(i for i, l in enumerate(lineas) if l == badges.BADGE_ENVIO_GRATIS)
            self.assertEqual(i_nota, i_precio + 1, extra)
            self.assertEqual(i_badge, i_nota + 1, extra)

    def test_elegible_con_precio_con_iva_lo_dice_la_nota_no_la_insignia(self):
        # El canal escribió un monto con IVA: la nota bajo el precio ya avisa
        # del IVA y no se repite en otra línea ni en la insignia de envío.
        texto = self._texto("Elegible para envío GRATIS", "Precio con IVA: $140.000 COP")
        self.assertIn(badges.BADGE_ENVIO_ELEGIBLE, texto)
        self.assertIn("🧾 Este precio ya incluye IVA", texto)
        self.assertEqual(texto.count("ya incluye IVA"), 1)
        self.assertNotIn("IMPUESTOS INCLUIDOS", texto)

    def test_prime_con_importacion_mencionada_lo_dice_la_nota_no_la_insignia(self):
        texto = self._texto("Envío gratis con Prime", "Total + importación: $150.000 COP")
        self.assertIn(badges.BADGE_ENVIO_PRIME, texto)
        self.assertIn("✈️ Este precio ya incluye importación", texto)
        self.assertNotIn("IMPUESTOS INCLUIDOS", texto)
        self.assertIn("🎁 Prueba gratis de Prime", texto)

    def test_envio_gratis_con_precio_con_impuestos_usa_la_palabra_del_canal(self):
        texto = self._texto("Envío Gratis", "Precio con impuestos: $140.000 COP")
        self.assertIn(badges.BADGE_ENVIO_GRATIS, texto)
        self.assertIn("🧾 Este precio ya incluye impuestos", texto)
        self.assertEqual(texto.count("ya incluye impuestos"), 1)
        self.assertNotIn("IMPUESTOS INCLUIDOS", texto)

    def test_extraer_badges_ya_no_mete_impuestos_en_la_insignia(self):
        original = "Envío GRATIS\n\nPrecio con IVA: $140.000 COP"
        self.assertIn(badges.BADGE_ENVIO_GRATIS, rc.extraer_badges(original))
        self.assertNotIn(
            "IMPUESTOS INCLUIDOS", " | ".join(rc.extraer_badges(original))
        )

    def test_nota_impuestos_por_envio(self):
        self.assertEqual(
            rc.nota_impuestos_por_envio("Envío GRATIS e IMPUESTOS INCLUIDOS"),
            "🧾 Este precio ya incluye impuestos",
        )
        self.assertEqual(
            rc.nota_impuestos_por_envio("Envío GRATIS e IVA incluido"),
            "🧾 Este precio ya incluye IVA",
        )
        self.assertEqual(
            rc.nota_impuestos_por_envio("Envío GRATIS + importación incluida"),
            "✈️ Este precio ya incluye importación",
        )
        self.assertIsNone(rc.nota_impuestos_por_envio("Envío Gratis"))

    def test_iva_no_se_confunde_dentro_de_otra_palabra(self):
        # "privada"/"derivada" contienen "iva" pero no son IVA.
        texto = self._texto("Envío Gratis", "Marca privada")
        self.assertIn(badges.BADGE_ENVIO_GRATIS, texto)
        self.assertNotIn("IMPUESTOS", texto)
        self.assertNotIn("ya incluye", texto)

    def test_casillero_no_dice_impuestos(self):
        texto = self._texto("Requiere casillero USA", "Impuestos incluidos")
        self.assertIn(badges.BADGE_ENVIO_CASILLERO, texto)
        self.assertNotIn("IMPUESTOS", texto)
        self.assertNotIn("ya incluye impuestos", texto)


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
        self.assertNotIn("ya incluye impuestos", texto)


if __name__ == "__main__":
    unittest.main()
