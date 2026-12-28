"""Pruebas de extracción de cupones (sin red ni claves reales).

Se ejecutan con:
    python -m unittest test_cupones.py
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

import revisar_canales as rc


MENSAJE_HORALOCA = (
    "#MERCADOLIBRE #COMPRAS #AD🛍CUPON HORALOCA  - OFERTON ⚠️\n\n"
    "184.000\n"
    "Envio Gratis\n\n"
    "Monitor Samsung Essential 22 120hz Vga Hdmi Fhd 22 S3\n\n"
    "HASTA 12 MESES SIN INTERESES 🎁⚠️\n\n"
    "COMPRA AQUI\n\n"
    "https://meli.la/1yagNiL"
)

LINK_MONITOR = (
    "https://www.mercadolibre.com.co/monitor-samsung-essential-22-120hz-"
    "vga-hdmi-fhd-22-s3/up/MCOU5348256401"
    "?pdp_filters=item_id%3AMCO2254969173"
    "&matt_tool=78241955&matt_word=mm20260910150339745"
)


class CuponHoraLocaTest(unittest.TestCase):
    def test_extrae_horaloca_con_descripcion(self):
        self.assertEqual(rc.extraer_cupon(MENSAJE_HORALOCA), ["HORALOCA"])

    def test_extrae_codigo_con_guion(self):
        self.assertEqual(rc.extraer_cupon("Cupón: HORALOCA - OFERTON"), ["HORALOCA"])
        self.assertEqual(rc.extraer_cupon("CUPON AGUINALDO – 15% OFF"), ["AGUINALDO"])

    def test_no_confunde_frases_con_guion(self):
        self.assertEqual(rc.extraer_cupon("Cupón válido - hasta agotar existencias"), [])
        self.assertEqual(rc.extraer_cupon("Cupón seleccionable - en la página"), [])

    def test_no_se_rompen_los_cupones_existentes(self):
        self.assertEqual(
            rc.extraer_cupon("Cupón: JBL10 · mínimo $150.000"), ["JBL10"]
        )
        self.assertEqual(
            rc.extraer_cupon("Cupón 20% https://www.mercadolibre.com.co/ofertas"),
            ["20%"],
        )
        self.assertEqual(
            rc.extraer_cupon("Cupón: Seleccionable 29% + BANCOLMARTES + TSOJTTYU"),
            ["Seleccionable 29%", "BANCOLMARTES", "TSOJTTYU"],
        )

    def test_mensaje_publicado_lleva_la_linea_de_cupon(self):
        texto, titulo, precio = rc.reescribir_texto(MENSAJE_HORALOCA, LINK_MONITOR)
        self.assertEqual(titulo, "Monitor Samsung Essential 22 120hz Vga Hdmi Fhd 22 S3")
        self.assertEqual(precio, "$184.000 COP")
        self.assertIn("🏷️ Código de cupón: <code>HORALOCA</code>\n", texto)
        # El original solo dice "Envio Gratis": sin mención de impuestos/IVA/
        # importación, la insignia va SIN "e IMPUESTOS INCLUIDOS".
        self.assertIn("🚚 ¡Envío GRATIS!", texto)
        self.assertNotIn("IMPUESTOS INCLUIDOS", texto)

    def test_cupon_seleccionable_se_explica_en_la_pagina(self):
        original = (
            "Monitor Samsung 22\n\n"
            "Precio: $184.000 COP\n"
            "Cupón: Seleccionable 29%\n\n"
            f"{LINK_MONITOR}"
        )
        texto, _, _ = rc.reescribir_texto(original, LINK_MONITOR)
        self.assertIn(
            "🎟️ En la página: selecciona el cupón del 29%", texto
        )
        self.assertNotIn("🏷️ Código de cupón:", texto)

    def test_cupon_con_codigo_y_seleccionable_van_en_lineas_separadas(self):
        original = (
            "Audífonos Bluetooth\n\n"
            "Precio: $120.000 COP\n"
            "Cupón: Seleccionable 15% + 4BVU7QF5\n\n"
            "https://www.amazon.com/dp/B000000000"
        )
        texto, _, _ = rc.reescribir_texto(
            original, "https://www.amazon.com/dp/B000000000"
        )
        lineas = texto.splitlines()
        self.assertIn("🏷️ Código de cupón: <code>4BVU7QF5</code>", lineas)
        self.assertIn("🎟️ En la página: selecciona el cupón del 15%", lineas)
        self.assertFalse(any("🏷️ Cupón:" in l for l in lineas))

    def test_minimo_queda_pegado_al_codigo(self):
        original = (
            "Audífonos Bluetooth\n\n"
            "Precio: $120.000 COP\n"
            "Cupón: JBL10 · mínimo $150.000\n\n"
            "https://www.amazon.com/dp/B000000000"
        )
        texto, _, _ = rc.reescribir_texto(
            original, "https://www.amazon.com/dp/B000000000"
        )
        self.assertIn(
            "🏷️ Código de cupón: <code>JBL10</code> · mínimo $150.000", texto
        )


if __name__ == "__main__":
    unittest.main()
