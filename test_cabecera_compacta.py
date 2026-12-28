"""Pruebas de la cabecera compacta del mensaje publicado (sin red).

Desde el 28-dic-2026 el mensaje sale así:
    📦 <b>Título del producto</b>

    ⭐️ Calificación: 4.6 (191)
    💸 Precio: ...

sin la etiqueta "Producto:" pero conservando la palabra "Calificación:"
junto a las estrellas. Los lectores que ya existían (Oferta Radar, digest
de WhatsApp, estadísticas y edición manual) siguen aceptando también el
formato viejo para los pendientes guardados.

Se ejecutan con:
    python -m unittest test_cabecera_compacta.py
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

for _var in (
    "TELEGRAM_API_ID",
    "TELEGRAM_API_HASH",
    "TELEGRAM_SESSION",
    "TELEGRAM_BOT_TOKEN",
):
    os.environ.setdefault(_var, "prueba")

import digest_whatsapp as dw
import estadisticas as est
import oferta_radar
import revisar_canales as rc

LINK = "https://www.amazon.com/dp/B0FWB2G3Q8"

ORIGINAL = (
    "OFERTA\n\n"
    "Tenis de correr unisex adidas Adipure Shift\n\n"
    "Calificacion: 4.6 (191)\n"
    "Precio: $69.99 USD\n"
    "Envio GRATIS\n\n"
    f"{LINK}"
)


class CabeceraCompactaTest(unittest.TestCase):
    def test_titulo_en_negrita_sin_etiqueta_producto(self):
        texto, _, _ = rc.reescribir_texto(ORIGINAL, LINK)
        primera = texto.split("\n")[0]
        self.assertEqual(
            primera,
            "📦 <b>Tenis de correr unisex adidas Adipure Shift</b>",
        )
        self.assertNotIn("Producto:", texto)

    def test_calificacion_con_la_palabra_calificacion(self):
        texto, _, _ = rc.reescribir_texto(ORIGINAL, LINK)
        self.assertIn("⭐️ Calificación: 4.6 (191)", texto)

    def test_sin_titulo_usa_oferta_encontrada_en_negrita(self):
        texto, _, _ = rc.reescribir_texto(
            "Precio: $10.000 COP\n\nhttps://www.amazon.com/dp/B000000000",
            LINK,
        )
        self.assertTrue(texto.startswith("📦 <b>Oferta encontrada</b>"))

    def test_oferta_radar_lee_formato_nuevo(self):
        texto, _, _ = rc.reescribir_texto(ORIGINAL, LINK)
        datos = oferta_radar._extraer_datos_de_texto(texto)
        self.assertEqual(
            datos["product"], "Tenis de correr unisex adidas Adipure Shift"
        )
        self.assertEqual(datos["rating"], 4.6)
        self.assertEqual(datos["reviews"], 191)

    def test_oferta_radar_sigue_leyendo_formato_viejo(self):
        viejo = (
            "📦 <b>Producto:</b> Silla gamer ergonómica\n"
            "⭐️ Calificación: 4.7 (123)\n"
            "💸 Precio: $799.900 COP\n"
            "⚡ Ver oferta: https://www.mercadolibre.com.co/p/MCO1234567890\n"
            "#ad #hogar"
        )
        datos = oferta_radar._extraer_datos_de_texto(viejo)
        self.assertEqual(datos["product"], "Silla gamer ergonómica")
        self.assertEqual(datos["rating"], 4.7)
        self.assertEqual(datos["reviews"], 123)

    def test_digest_lee_formato_nuevo_y_viejo(self):
        nuevo, _, _ = rc.reescribir_texto(ORIGINAL, LINK)
        viejo = nuevo.replace(
            "📦 <b>Tenis de correr unisex adidas Adipure Shift</b>",
            "📦 <b>Producto:</b> Tenis de correr unisex adidas Adipure Shift",
        )
        for texto in (nuevo, viejo):
            oferta = dw.parsear_oferta(texto)
            self.assertIsNotNone(oferta)
            self.assertEqual(
                oferta["titulo"], "Tenis de correr unisex adidas Adipure Shift"
            )
        # El texto nuevo sale limpio; el viejo conserva su etiqueta tal cual.
        self.assertEqual(
            dw.parsear_oferta(nuevo)["texto"].splitlines()[0],
            "📦 Tenis de correr unisex adidas Adipure Shift",
        )
        self.assertEqual(
            dw.parsear_oferta(viejo)["texto"].splitlines()[0],
            "📦 Producto: Tenis de correr unisex adidas Adipure Shift",
        )

    def test_estadisticas_guardan_titulo_nuevo_y_viejo(self):
        with tempfile.TemporaryDirectory() as tmp:
            archivo = Path(tmp) / "aprobadas.json"
            with patch.object(est, "APROBADAS_FILE", archivo):
                est._registrar_aprobacion_detalle(
                    "gratis", "📦 <b>Título nuevo</b>\n💸 Precio: $10 COP", True
                )
                est._registrar_aprobacion_detalle(
                    "gratis",
                    "📦 <b>Producto:</b> Título viejo\n💸 Precio: $10 COP",
                    True,
                )
            registros = json.loads(archivo.read_text(encoding="utf-8"))
            self.assertEqual(
                [r["titulo"] for r in registros],
                ["Título nuevo", "Título viejo"],
            )


if __name__ == "__main__":
    unittest.main()
