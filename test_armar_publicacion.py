"""Pruebas del armador local de publicaciones (sin red)."""

import io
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

import armar_publicacion as ap


class PrecioDesdeTextoTest(unittest.TestCase):
    def test_precio_simple(self):
        texto = "📦 <b>Producto</b>\n\n💰 Precio: $20.45 USD\n🔗 Ver oferta: https://x"
        self.assertEqual(ap._precio_desde_texto(texto), "$20.45 USD")

    def test_precio_con_anterior_entre_parentesis(self):
        texto = "💰 Precio: $76.215 COP (original $191.898 COP)"
        self.assertEqual(ap._precio_desde_texto(texto), "$76.215 COP")

    def test_sin_precio(self):
        self.assertIsNone(ap._precio_desde_texto("solo texto"))


class ArmarOfertaTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.patch_salida = patch.object(ap, "SALIDA_DIR", Path(self.tmp.name))
        self.patch_salida.start()
        self.addCleanup(self.patch_salida.stop)

    def _prep(self, dominio="amazon.", url_imagen="https://img.test/foto.jpg"):
        texto_html = (
            "📦 <b>Audífonos Bluetooth de prueba</b>\n\n"
            "💰 Precio: $25.00 USD (original $40.00 USD)\n"
            "🏷️ Código de cupón: <code>PRUEBA</code>\n"
            '🎟️ <a href="https://www.amazon.com/promo?tag=benatechs00-20">Activa tu cupón aquí</a>\n'
            "🔗 Ver oferta: https://www.amazon.com/dp/B0TEST1234?tag=benatechs00-20\n"
            "#ad #Tecnologia"
        )
        return {
            "oferta_id": "Manual:local",
            "texto_nuevo": texto_html,
            "url_imagen": url_imagen,
            "dominio": dominio,
            "asin": "B0TEST1234",
        }

    def test_arma_texto_plano_y_guarda_imagen(self):
        prep = self._prep()
        with patch.object(ap.rc, "preparar_oferta", return_value=prep), \
             patch.object(ap.rc, "preparar_imagen_con_logo",
                          return_value=io.BytesIO(b"jpeg-falso")) as mock_img:
            res = ap.armar_oferta("mensaje original")

        self.assertTrue(res["ok"])
        self.assertNotIn("<b>", res["texto"])
        self.assertNotIn("<code>", res["texto"])
        self.assertIn("https://www.amazon.com/dp/B0TEST1234?tag=benatechs00-20", res["texto"])
        self.assertIn("Activa tu cupón aquí: https://www.amazon.com/promo?tag=benatechs00-20", res["texto"])
        self.assertEqual(res["avisos"], [])
        self.assertTrue(res["imagen_archivo"].endswith(".jpg"))
        self.assertTrue((Path(self.tmp.name) / res["imagen_archivo"]).is_file())
        self.assertEqual(
            (Path(self.tmp.name) / res["imagen_archivo"]).read_bytes(), b"jpeg-falso"
        )
        self.assertTrue(res["archivo_texto"].endswith(".txt"))
        self.assertEqual(
            (Path(self.tmp.name) / res["archivo_texto"]).read_text(encoding="utf-8"),
            res["texto"],
        )
        self.assertEqual(mock_img.call_args.kwargs["precio_texto"], "$25.00 USD")
        self.assertEqual(mock_img.call_args.kwargs["tienda"], "amazon.")

    def test_sin_imagen_avisa_pero_entrega_texto(self):
        prep = self._prep(url_imagen=None)
        with patch.object(ap.rc, "preparar_oferta", return_value=prep):
            res = ap.armar_oferta("mensaje original")
        self.assertTrue(res["ok"])
        self.assertIsNone(res["imagen_archivo"])
        self.assertTrue(any("No se pudo generar la imagen" in a for a in res["avisos"]))

    def test_exito_avisa_link_clickam_manual(self):
        prep = self._prep(dominio="exito.com")
        prep["texto_nuevo"] = prep["texto_nuevo"].replace(
            "https://www.amazon.com/dp/B0TEST1234?tag=benatechs00-20",
            "https://www.exito.com/producto-1234/p",
        )
        with patch.object(ap.rc, "preparar_oferta", return_value=prep), \
             patch.object(ap.rc, "preparar_imagen_con_logo",
                          return_value=io.BytesIO(b"jpeg-falso")):
            res = ap.armar_oferta("mensaje original")
        self.assertTrue(res["ok"])
        self.assertTrue(any("Clickam" in a for a in res["avisos"]))

    def test_falla_si_no_hay_precio(self):
        def falso_preparar(_id, _texto):
            print("[SKIP] Manual:local: sin precio, no cumple el mínimo, se descarta")
            return None

        with patch.object(ap.rc, "preparar_oferta", side_effect=falso_preparar):
            res = ap.armar_oferta("mensaje sin precio")
        self.assertFalse(res["ok"])
        self.assertIn("precio", res["error"].lower())
        self.assertIn("sin precio", res["logs"])

    def test_texto_vacio(self):
        res = ap.armar_oferta("   ")
        self.assertFalse(res["ok"])
        self.assertIn("Pega", res["error"])

    def test_no_escribe_data_estadisticas(self):
        # La herramienta local no debe tocar los contadores del bot.
        ruta = ap.estadisticas.ARCHIVO
        antes = ruta.read_bytes() if ruta.exists() else None
        ap.estadisticas.registrar_descarte("aviso")
        despues = ruta.read_bytes() if ruta.exists() else None
        self.assertEqual(antes, despues)

    def test_js_de_la_pagina_conserva_salto_de_linea_escapado(self):
        # Regresión: PAGINA_HTML debe ser raw; si no, el '\n' se vuelve un
        # salto real dentro de las comillas JS y el botón "Armar" no funciona.
        self.assertIn(r"errorBox.textContent += '\n\n' + data.logs;", ap.PAGINA_HTML)


if __name__ == "__main__":
    unittest.main()
