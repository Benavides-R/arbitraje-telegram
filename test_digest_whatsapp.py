"""Pruebas del consolidado interno para WhatsApp (sin red ni Telegram real).

Se ejecutan con:
    python -m unittest test_digest_whatsapp.py
"""

import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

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
        # Texto completo, sin HTML, tal cual se copia y pega en WhatsApp.
        self.assertEqual(
            oferta["texto"],
            "📦 Producto: Audífonos Bluetooth Xiaomi\n\n"
            "💸 Precio: $89.900 COP (original $149.900 COP)\n"
            "🏷️ Cupón: XIAOMI15\n"
            "⚡ Ver oferta: https://www.amazon.com/dp/B0X?tag=benatechs00-20\n\n"
            "⚠️ La oferta puede expirar en cualquier momento.\n"
            "#ad #Tecnologia",
        )

    def test_guarda_texto_completo_datos_foto_marca_y_enlace_cupon(self):
        texto = (
            "📦 <b>Producto:</b> Telescopio Jvcla para niños\n\n"
            "⭐️ Calificación: 4.5 (60)\n"
            "💸 Precio: ~$64.600 COP (antes $179.500 COP)\n"
            "🅿️ Solo con Prime\n"
            "🏷️ Cupón: <code>FXEM5R94</code>\n"
            "🎟️ <a href=\"https://x.co/cupon?tag=benatechs00-20\">Activa tu cupón aquí</a>\n"
            "⚡ Ver oferta: https://www.amazon.com/dp/B0HF3RZZD6?tag=benatechs00-20\n\n"
            "🎁 Prueba gratis de Prime (se renueva solo; cancela cuando quieras): "
            "https://www.amazon.com/prime?tag=benatechs00-20\n\n"
            "⚠️ La oferta puede expirar en cualquier momento.\n"
            "#ad #Juguetes #Niños"
        )
        oferta = dw.parsear_oferta(
            texto,
            url_imagen="https://m.media-amazon.com/images/I/foto.jpg",
            con_logo=True,
            tienda="amazon.",
        )
        self.assertEqual(oferta["texto"], dw._html_a_texto_plano(texto))
        self.assertIn("📦 Producto: Telescopio Jvcla para niños", oferta["texto"])
        self.assertIn("⭐️ Calificación: 4.5 (60)", oferta["texto"])
        self.assertIn("🎁 Prueba gratis de Prime", oferta["texto"])
        self.assertIn("#ad #Juguetes #Niños", oferta["texto"])
        self.assertIn(
            "🎟️ Activa tu cupón aquí: https://x.co/cupon?tag=benatechs00-20",
            oferta["texto"],
        )
        self.assertEqual(oferta["precio_badge"], "$64.600 COP")
        self.assertTrue(oferta["con_logo"])
        self.assertEqual(oferta["tienda"], "amazon.")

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

    def test_lee_cupon_en_formato_nuevo_de_codigo_y_pagina(self):
        texto = (
            "📦 <b>Peptide Glow Serum</b>\n\n"
            "⭐️ Calificación: 4.7 (17)\n"
            "💸 Precio: ~$42.100 COP\n"
            "🏷️ Código de cupón: <code>4BVU7QF5</code>\n"
            "🎟️ En la página: selecciona el cupón del 15%\n"
            "⚡ Ver oferta: https://www.amazon.com/dp/B0BTZB7F88\n"
            "#ad #Salud"
        )
        oferta = dw.parsear_oferta(texto)
        self.assertEqual(oferta["titulo"], "Peptide Glow Serum")
        self.assertEqual(oferta["cupon"], "4BVU7QF5 + Seleccionable 15%")
        self.assertIn("🏷️ Código de cupón: 4BVU7QF5", oferta["texto"])
        self.assertIn(
            "🎟️ En la página: selecciona el cupón del 15%", oferta["texto"]
        )


class EnvioTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._patch = patch.object(dw, "RUTA_ESTADO", Path(self._tmp.name) / "digest.json")
        self._patch.start()
        self.enviados = []
        self.fotos = []
        self.descargas = []
        self.ofertas_descargadas = []
        self.foto_disponible = True
        self.foto_ok = True
        self.fallar_texto_con = None

    def tearDown(self):
        self._patch.stop()
        self._tmp.cleanup()

    def _enviar(self, mensaje):
        if self.fallar_texto_con and self.fallar_texto_con in mensaje:
            return False
        self.enviados.append(mensaje)
        return True

    def _enviar_foto(self, imagen_bytes, caption):
        if not self.foto_ok:
            return False
        self.fotos.append((imagen_bytes, caption))
        return True

    def _descargar(self, url, oferta=None):
        self.descargas.append(url)
        self.ofertas_descargadas.append(oferta)
        return b"bytes-de-foto" if self.foto_disponible else None

    def _enviar_digest(self, ahora):
        return dw.enviar_digest_si_toca(
            ahora=ahora,
            enviar=self._enviar,
            enviar_foto=self._enviar_foto,
            descargar_foto=self._descargar,
        )

    def _registrar(self, titulo, descuento_pct, link, ahora, cupon=None, foto=None,
                   con_logo=False, tienda=None):
        # Precio actual 100.000 y "original" según el porcentaje pedido.
        original = int(100000 / (1 - descuento_pct / 100)) if descuento_pct else None
        precio = "$100.000 COP" + (
            f" (original ${original:,.0f} COP)".replace(",", ".") if original else ""
        )
        dw.registrar_para_digest(
            _texto(titulo, precio, link, cupon=cupon),
            url_imagen=foto,
            ahora=ahora,
            con_logo=con_logo,
            tienda=tienda,
        )

    def test_envia_solo_las_tres_mejores(self):
        ahora = _ts_utc(2026, 12, 17, 17, 0)  # 12:00 en Colombia
        self._registrar("Oferta 20", 20, "https://x.co/1", ahora)
        self._registrar("Oferta 50", 50, "https://x.co/2", ahora)
        self._registrar("Oferta 30", 30, "https://x.co/3", ahora)
        self._registrar("Oferta 10", 10, "https://x.co/4", ahora)

        self.assertTrue(self._enviar_digest(ahora))
        # Encabezado + 3 ofertas (sin foto configurada van como texto).
        self.assertEqual(len(self.enviados), 4)
        self.assertEqual(self.enviados[0], "🟢 Ofertas para WhatsApp · 12:00 (3)")
        unido = "\n".join(self.enviados[1:])
        self.assertIn("📦 Producto: Oferta 50", self.enviados[1])
        self.assertIn("📦 Producto: Oferta 30", self.enviados[2])
        self.assertIn("📦 Producto: Oferta 20", self.enviados[3])
        self.assertNotIn("Oferta 10", unido)
        self.assertIn("⚡ Ver oferta: https://x.co/2", self.enviados[1])

    def test_respeta_el_intervalo_y_luego_envia_el_resto(self):
        t0 = _ts_utc(2026, 12, 17, 17, 0)
        for i in range(5):
            self._registrar(f"Oferta {i}", 10 + i, f"https://x.co/{i}", t0)

        self.assertTrue(self._enviar_digest(t0))
        # 30 minutos después no toca todavía
        self.assertFalse(self._enviar_digest(t0 + 30 * 60))
        # 61 minutos después sí, con las dos que quedaron
        self.assertTrue(self._enviar_digest(t0 + 61 * 60))
        self.assertEqual(self.enviados[0], "🟢 Ofertas para WhatsApp · 12:00 (3)")
        self.assertEqual(self.enviados[4], "🟢 Ofertas para WhatsApp · 13:01 (2)")
        self.assertIn("Oferta 1", self.enviados[5])
        self.assertIn("Oferta 0", self.enviados[6])

    def test_no_envia_de_madrugada(self):
        madrugada = _ts_utc(2026, 12, 17, 8, 0)  # 03:00 en Colombia
        self._registrar("Oferta", 30, "https://x.co/1", madrugada)
        self.assertFalse(self._enviar_digest(madrugada))
        self.assertEqual(self.enviados, [])

    def test_no_repite_el_mismo_link(self):
        ahora = _ts_utc(2026, 12, 17, 17, 0)
        self._registrar("Oferta", 30, "https://x.co/1", ahora)
        self._registrar("Oferta", 30, "https://x.co/1", ahora)
        self._enviar_digest(ahora)
        unido = "\n".join(self.enviados)
        self.assertEqual(unido.count("https://x.co/1"), 1)

    def test_envia_foto_real_con_texto_completo_de_caption(self):
        ahora = _ts_utc(2026, 12, 17, 17, 0)
        self._registrar(
            "Audífonos Bluetooth Xiaomi",
            50,
            "https://www.amazon.com/dp/B0X?tag=benatechs00-20",
            ahora,
            cupon="XIAOMI15",
            foto="https://m.media-amazon.com/images/I/foto.jpg",
            con_logo=True,
            tienda="amazon.",
        )
        with patch.object(dw, "WHATSAPP_DIGEST_INCLUIR_FOTO", True):
            self.assertTrue(self._enviar_digest(ahora))
        self.assertEqual(len(self.fotos), 1)
        imagen, caption = self.fotos[0]
        self.assertEqual(imagen, b"bytes-de-foto")
        self.assertEqual(self.descargas, ["https://m.media-amazon.com/images/I/foto.jpg"])
        # La foto se pide con los datos para reconstruir la de marca.
        self.assertTrue(self.ofertas_descargadas[0]["con_logo"])
        self.assertEqual(self.ofertas_descargadas[0]["tienda"], "amazon.")
        self.assertEqual(self.ofertas_descargadas[0]["precio_badge"], "$100.000 COP")
        # El caption es el texto completo original, sin numeración ni resumen.
        self.assertTrue(caption.startswith("📦 Producto: Audífonos Bluetooth Xiaomi"))
        self.assertIn("💸 Precio: $100.000 COP (original $200.000 COP)", caption)
        self.assertIn("🏷️ Cupón: XIAOMI15", caption)
        self.assertIn("⚡ Ver oferta: https://www.amazon.com/dp/B0X?tag=benatechs00-20", caption)
        self.assertIn("⚠️ La oferta puede expirar en cualquier momento.", caption)
        self.assertIn("#ad #Tecnologia", caption)
        # Con la foto entregada no se repite la oferta como texto aparte.
        self.assertEqual(self.enviados, ["🟢 Ofertas para WhatsApp · 12:00 (1)"])

    def test_si_falla_descarga_de_foto_igual_llega_texto_completo(self):
        ahora = _ts_utc(2026, 12, 17, 17, 0)
        self.foto_disponible = False
        self._registrar(
            "Oferta con cupón",
            30,
            "https://x.co/1",
            ahora,
            cupon="CODIGO10",
            foto="https://img.example/foto.jpg",
        )
        with patch.object(dw, "WHATSAPP_DIGEST_INCLUIR_FOTO", True):
            self.assertTrue(self._enviar_digest(ahora))
        self.assertEqual(self.fotos, [])
        texto = self.enviados[1]
        self.assertTrue(texto.startswith("📦 Producto: Oferta con cupón"))
        self.assertIn("🏷️ Cupón: CODIGO10", texto)
        self.assertIn("⚡ Ver oferta: https://x.co/1", texto)

    def test_si_falla_envio_de_foto_igual_llega_texto_completo(self):
        ahora = _ts_utc(2026, 12, 17, 17, 0)
        self.foto_ok = False
        self._registrar(
            "Oferta",
            20,
            "https://x.co/1",
            ahora,
            foto="https://img.example/foto.jpg",
        )
        with patch.object(dw, "WHATSAPP_DIGEST_INCLUIR_FOTO", True):
            self.assertTrue(self._enviar_digest(ahora))
        self.assertEqual(len(self.enviados), 2)
        self.assertTrue(self.enviados[1].startswith("📦 Producto: Oferta"))
        self.assertIn("⚡ Ver oferta: https://x.co/1", self.enviados[1])

    def test_sin_foto_configurada_manda_texto(self):
        ahora = _ts_utc(2026, 12, 17, 17, 0)
        self._registrar("Oferta", 20, "https://x.co/1", ahora, foto="https://img.example/foto.jpg")
        with patch.object(dw, "WHATSAPP_DIGEST_INCLUIR_FOTO", False):
            self.assertTrue(self._enviar_digest(ahora))
        self.assertEqual(self.fotos, [])
        self.assertEqual(self.descargas, [])
        self.assertIn("⚡ Ver oferta: https://x.co/1", self.enviados[1])

    def test_caption_largo_manda_texto_completo_aparte(self):
        ahora = _ts_utc(2026, 12, 17, 17, 0)
        titulo_largo = "Oferta enorme " + ("detalle " * 160)
        self._registrar(
            titulo_largo.strip(),
            30,
            "https://x.co/1",
            ahora,
            cupon="CUPONLARGO",
            foto="https://img.example/foto.jpg",
        )
        with patch.object(dw, "WHATSAPP_DIGEST_INCLUIR_FOTO", True):
            self.assertTrue(self._enviar_digest(ahora))
        self.assertEqual(len(self.fotos), 1)
        _, caption = self.fotos[0]
        self.assertLessEqual(len(caption), 1024)
        self.assertTrue(caption.startswith("📦 Producto: Oferta enorme"))
        self.assertEqual(len(self.enviados), 2)
        texto_aparte = self.enviados[1]
        self.assertGreater(len(texto_aparte), 1024)
        self.assertIn("CUPONLARGO", texto_aparte)
        self.assertIn("⚡ Ver oferta: https://x.co/1", texto_aparte)

    def test_fallo_en_una_oferta_conserva_esa_pendiente(self):
        ahora = _ts_utc(2026, 12, 17, 17, 0)
        self._registrar("Oferta Buena", 10, "https://x.co/buena", ahora)
        self._registrar("Oferta Mala", 40, "https://x.co/mala", ahora)
        self.fallar_texto_con = "Oferta Mala"
        self.assertFalse(self._enviar_digest(ahora))
        estado = json.loads(dw.RUTA_ESTADO.read_text(encoding="utf-8"))
        self.assertEqual([p["link"] for p in estado["pendientes"]], ["https://x.co/mala"])
        self.assertIn("Oferta Buena", "\n".join(self.enviados))

    def test_caduca_lo_viejo(self):
        t0 = _ts_utc(2026, 12, 17, 17, 0)
        self._registrar("Vieja", 50, "https://x.co/vieja", t0)
        # 5 horas después ya superó la antigüedad máxima (3 h)
        self.assertFalse(self._enviar_digest(t0 + 5 * 3600))
        self.assertEqual(self.enviados, [])


class TelegramRealTest(unittest.TestCase):
    def test_send_photo_usa_endpoint_y_caption(self):
        resp = MagicMock()
        resp.ok = True
        resp.json.return_value = {"ok": True}
        with patch.object(dw.requests, "post", return_value=resp) as post:
            with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "tok"}):
                ok = dw._enviar_foto_telegram(b"img", "caption de prueba")
        self.assertTrue(ok)
        args, kwargs = post.call_args
        self.assertIn("/bot" + "tok" + "/sendPhoto", args[0])
        self.assertEqual(kwargs["data"]["chat_id"], dw.ADMIN_CHAT_ID)
        self.assertEqual(kwargs["data"]["caption"], "caption de prueba")
        self.assertIn("photo", kwargs["files"])

    def test_sin_token_no_envia(self):
        with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": ""}):
            self.assertFalse(dw._enviar_foto_telegram(b"img", "x"))
            self.assertFalse(dw._enviar_telegram("x"))

    def test_descargar_foto_falla_devuelve_none(self):
        with patch.object(dw.requests, "get", side_effect=RuntimeError("sin red")):
            self.assertIsNone(dw._descargar_foto("https://img.example/foto.jpg"))

    def test_descarga_foto_con_logo_reconstruye_la_de_marca(self):
        oferta = {
            "con_logo": True,
            "precio_badge": "$64.600 COP",
            "tienda": "amazon.",
        }
        with patch(
            "procesar_oferta.preparar_imagen_con_logo", return_value=b"logo"
        ) as prep:
            resultado = dw._descargar_foto(
                "https://img.example/foto.jpg", oferta
            )
        self.assertEqual(resultado, b"logo")
        prep.assert_called_once_with(
            "https://img.example/foto.jpg",
            precio_texto="$64.600 COP",
            tienda="amazon.",
        )

    def test_descarga_foto_sin_logo_usa_la_url_tal_cual(self):
        resp = MagicMock()
        resp.ok = True
        resp.content = b"foto-limpia"
        oferta = {"con_logo": False}
        with patch.object(dw.requests, "get", return_value=resp) as get:
            resultado = dw._descargar_foto(
                "https://img.example/foto.jpg", oferta
            )
        self.assertEqual(resultado, b"foto-limpia")
        self.assertEqual(get.call_args.args[0], "https://img.example/foto.jpg")


if __name__ == "__main__":
    unittest.main()
