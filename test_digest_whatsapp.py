"""Pruebas del consolidado interno para WhatsApp (sin red ni Telegram real).

Se ejecutan con:
    python -m unittest test_digest_whatsapp.py
"""

import os
import tempfile
import unittest
from datetime import datetime, timezone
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


def _texto(titulo, precio, link, cupon=None):
    lineas = [f"📦 <b>Producto:</b> {titulo}", "", f"💸 Precio: {precio}"]
    if cupon:
        lineas.append(f"🏷️ Cupón: <code>{cupon}</code>")
    lineas.append(f"⚡ Ver oferta: {link}")
    lineas.append("")
    lineas.append("⚠️ La oferta puede expirar en cualquier momento.")
    lineas.append("#ad #Tecnologia")
    return "\n".join(lineas)


def _ts_utc(anio, mes, dia, hora, minuto=0):
    return datetime(anio, mes, dia, hora, minuto, tzinfo=timezone.utc).timestamp()


class ParseoTest(unittest.TestCase):
    def test_extrae_campos_y_descuento(self):
        oferta = dw.parsear_oferta(
            _texto(
                "Audífonos Bluetooth Xiaomi",
                "$89.900 COP (original $149.900 COP)",
                "https://www.amazon.com/dp/B0X?tag=benatechs00-20",
                cupon="XIAOMI15",
            ),
            url_imagen="https://m.media-amazon.com/images/I/foto.jpg",
        )
        self.assertEqual(oferta["titulo"], "Audífonos Bluetooth Xiaomi")
        self.assertEqual(oferta["precio"], "$89.900 COP (original $149.900 COP)")
        self.assertEqual(oferta["cupon"], "XIAOMI15")
        self.assertEqual(oferta["descuento"], 40)
        self.assertEqual(oferta["link"], "https://www.amazon.com/dp/B0X?tag=benatechs00-20")
        self.assertEqual(oferta["foto"], "https://m.media-amazon.com/images/I/foto.jpg")
        # 40 de descuento + 10 por tecnología + 5 por cupón
        self.assertEqual(oferta["puntaje"], 55)

    def test_sin_original_no_inventa_descuento(self):
        oferta = dw.parsear_oferta(_texto("Camisa deportiva", "$59.900 COP", "https://x.co/1"))
        self.assertIsNone(oferta["descuento"])
        self.assertEqual(oferta["puntaje"], 0)

    def test_sin_link_se_ignora(self):
        self.assertIsNone(dw.parsear_oferta("📦 <b>Producto:</b> Algo\n💸 Precio: $10.000 COP"))

    def test_precio_en_otra_moneda_no_calcula_descuento(self):
        self.assertIsNone(dw._descuento_porcentaje("US$ 19.99 (original US$ 39.99)"))

    def test_descuento_con_la_palabra_antes(self):
        # Formato que usa el bot: "~$164.900 COP (antes $206.900 COP)".
        self.assertEqual(dw._descuento_porcentaje("~$164.900 COP (antes $206.900 COP)"), 20)


class EnvioTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._patch = patch.object(dw, "RUTA_ESTADO", Path(self._tmp.name) / "digest.json")
        self._patch.start()
        self.enviados = []

    def tearDown(self):
        self._patch.stop()
        self._tmp.cleanup()

    def _enviar(self, mensaje):
        self.enviados.append(mensaje)
        return True

    def _registrar(self, titulo, descuento_pct, link, ahora, cupon=None):
        # Precio actual 100.000 y "original" según el porcentaje pedido.
        original = int(100000 / (1 - descuento_pct / 100)) if descuento_pct else None
        precio = "$100.000 COP" + (f" (original ${original:,} COP)".replace(",", ".") if original else "")
        dw.registrar_para_digest(_texto(titulo, precio, link, cupon=cupon), ahora=ahora)

    def test_envia_solo_las_tres_mejores(self):
        ahora = _ts_utc(2026, 12, 17, 17, 0)  # 12:00 en Colombia
        self._registrar("Oferta 20", 20, "https://x.co/1", ahora)
        self._registrar("Oferta 50", 50, "https://x.co/2", ahora)
        self._registrar("Oferta 30", 30, "https://x.co/3", ahora)
        self._registrar("Oferta 10", 10, "https://x.co/4", ahora)

        self.assertTrue(dw.enviar_digest_si_toca(ahora=ahora, enviar=self._enviar))
        self.assertEqual(len(self.enviados), 1)
        mensaje = self.enviados[0]
        self.assertIn("Oferta 50", mensaje)
        self.assertIn("Oferta 30", mensaje)
        self.assertIn("Oferta 20", mensaje)
        self.assertNotIn("Oferta 10", mensaje)
        self.assertIn("*1. Oferta 50*", mensaje)
        self.assertIn("50% DTO.", mensaje)

    def test_respeta_el_intervalo_y_luego_envia_el_resto(self):
        t0 = _ts_utc(2026, 12, 17, 17, 0)
        for i in range(5):
            self._registrar(f"Oferta {i}", 10 + i, f"https://x.co/{i}", t0)

        self.assertTrue(dw.enviar_digest_si_toca(ahora=t0, enviar=self._enviar))
        # 30 minutos después no toca todavía
        self.assertFalse(dw.enviar_digest_si_toca(ahora=t0 + 30 * 60, enviar=self._enviar))
        # 61 minutos después sí, con las dos que quedaron
        self.assertTrue(dw.enviar_digest_si_toca(ahora=t0 + 61 * 60, enviar=self._enviar))
        self.assertEqual(len(self.enviados), 2)
        self.assertIn("(2)", self.enviados[1])
        self.assertIn("Oferta 1", self.enviados[1])
        self.assertIn("Oferta 0", self.enviados[1])

    def test_no_envia_de_madrugada(self):
        madrugada = _ts_utc(2026, 12, 17, 8, 0)  # 03:00 en Colombia
        self._registrar("Oferta", 30, "https://x.co/1", madrugada)
        self.assertFalse(dw.enviar_digest_si_toca(ahora=madrugada, enviar=self._enviar))

    def test_no_repite_el_mismo_link(self):
        ahora = _ts_utc(2026, 12, 17, 17, 0)
        self._registrar("Oferta", 30, "https://x.co/1", ahora)
        self._registrar("Oferta", 30, "https://x.co/1", ahora)
        dw.enviar_digest_si_toca(ahora=ahora, enviar=self._enviar)
        self.assertEqual(self.enviados[0].count("https://x.co/1"), 1)

    def test_incluye_foto_si_esta_configurada(self):
        ahora = _ts_utc(2026, 12, 17, 17, 0)
        dw.registrar_para_digest(
            _texto("Oferta", "$10.000 COP", "https://x.co/1"),
            url_imagen="https://img.example/foto.jpg",
            ahora=ahora,
        )
        with patch.object(dw, "WHATSAPP_DIGEST_INCLUIR_FOTO", True):
            dw.enviar_digest_si_toca(ahora=ahora, enviar=self._enviar)
        self.assertIn("📷 https://img.example/foto.jpg", self.enviados[0])

    def test_caduca_lo_viejo(self):
        t0 = _ts_utc(2026, 12, 17, 17, 0)
        self._registrar("Vieja", 50, "https://x.co/vieja", t0)
        # 5 horas después ya superó la antigüedad máxima (3 h)
        self.assertFalse(dw.enviar_digest_si_toca(ahora=t0 + 5 * 3600, enviar=self._enviar))
        self.assertEqual(self.enviados, [])


if __name__ == "__main__":
    unittest.main()
