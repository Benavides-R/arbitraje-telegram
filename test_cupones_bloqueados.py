"""Pruebas del bloqueo temporal de cupones agotados (sin red real).

Comandos del admin al bot:
    agotado JOJOJO        -> bloquea 3 h (HORAS_BLOQUEO_CUPON)
    agotado JOJOJO 6h     -> bloquea 6 h
    activo JOJOJO         -> reactiva al instante

Mientras el cupón esté bloqueado, las ofertas que lo usan se descartan (no se
publican ni van a revisión) y las que ya estaban en la cola se quitan.

Se ejecutan con:
    python -m unittest test_cupones_bloqueados.py
"""

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

# revisar_canales/aprobaciones importan config y exigen estas variables al
# importarse; en producción vienen de los Secrets de GitHub Actions.
for _var in (
    "TELEGRAM_API_ID",
    "TELEGRAM_API_HASH",
    "TELEGRAM_SESSION",
    "TELEGRAM_BOT_TOKEN",
):
    os.environ.setdefault(_var, "prueba")

import aprobaciones as ap
import cupones_bloqueados as cb
import revisar_canales as rc


class _RespuestaFalsa:
    def __init__(self, datos):
        self._datos = datos
        self.status_code = 200
        self.text = ""

    def json(self):
        return self._datos


class ComandosTest(unittest.TestCase):
    def test_comandos_para_bloquear(self):
        casos = [
            ("agotado JOJOJO", ("bloquear", "JOJOJO", 3.0)),
            ("Agotado jojojo", ("bloquear", "JOJOJO", 3.0)),
            ("cupón agotado JOJOJO", ("bloquear", "JOJOJO", 3.0)),
            ("cupon agotado JOJOJO", ("bloquear", "JOJOJO", 3.0)),
            ("cupon JOJOJO agotado", ("bloquear", "JOJOJO", 3.0)),
            ("código JOJOJO agotado", ("bloquear", "JOJOJO", 3.0)),
            ("expirado JOJOJO 6h", ("bloquear", "JOJOJO", 6.0)),
            ("bloquear cupon JOJOJO 12 horas", ("bloquear", "JOJOJO", 12.0)),
            ("expiró JOJOJO 1,5h", ("bloquear", "JOJOJO", 1.5)),
        ]
        for texto, esperado in casos:
            with self.subTest(texto=texto):
                self.assertEqual(cb.parsear_comando(texto), esperado)

    def test_comandos_para_reactivar(self):
        for texto in (
            "activo JOJOJO",
            "Activo jojojo",
            "reactivar JOJOJO",
            "reactivar cupon JOJOJO",
            "desbloquear JOJOJO",
            "cupon activo JOJOJO",
            "cupón JOJOJO activo",
        ):
            with self.subTest(texto=texto):
                self.assertEqual(cb.parsear_comando(texto), ("reactivar", "JOJOJO", None))

    def test_textos_que_no_son_comando(self):
        for texto in (
            "hola",
            "agotado",
            "cupon JOJOJO",
            "cupon: JOJOJO",
            "producto agotado",
            "ejemplo activo",
            "agotado 20%",
            "agotado JOJOJO 0h",
            "agotado JOJOJO 100h",
            "",
        ):
            with self.subTest(texto=texto):
                self.assertIsNone(cb.parsear_comando(texto))


class ArchivoBloqueadosTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.archivo = Path(self.tmp.name) / "cupones_bloqueados.json"
        self.patch_archivo = patch.object(cb, "ARCHIVO", self.archivo)
        self.patch_archivo.start()
        self.addCleanup(self.patch_archivo.stop)

    def test_bloquea_por_tres_horas_por_defecto_y_vence(self):
        expira = cb.bloquear_cupon("jojojo", ahora=1000.0)
        self.assertEqual(expira, 1000.0 + 3 * 3600)
        self.assertEqual(cb.cupon_bloqueado(["JOJOJO"], ahora=1000.0), "JOJOJO")
        self.assertEqual(cb.cupon_bloqueado(["OTRO", "JOJOJO"], ahora=1000.0 + 3 * 3600 - 1), "JOJOJO")
        self.assertIsNone(cb.cupon_bloqueado(["JOJOJO"], ahora=1000.0 + 3 * 3600))

    def test_bloquea_horas_personalizadas(self):
        expira = cb.bloquear_cupon("JOJOJO", horas=6, ahora=1000.0)
        self.assertEqual(expira, 1000.0 + 6 * 3600)
        self.assertEqual(cb.cupon_bloqueado(["JOJOJO"], ahora=1000.0 + 5 * 3600), "JOJOJO")
        self.assertIsNone(cb.cupon_bloqueado(["JOJOJO"], ahora=1000.0 + 6 * 3600))

    def test_reactivar_quita_el_bloqueo(self):
        cb.bloquear_cupon("JOJOJO", ahora=1000.0)
        self.assertTrue(cb.reactivar_cupon("jojojo", ahora=1000.0))
        self.assertIsNone(cb.cupon_bloqueado(["JOJOJO"], ahora=1000.0))
        self.assertFalse(cb.reactivar_cupon("JOJOJO", ahora=1000.0))

    def test_archivo_guarda_codigos_en_mayusculas(self):
        cb.bloquear_cupon("jojojo", ahora=1000.0)
        datos = json.loads(self.archivo.read_text(encoding="utf-8"))
        self.assertIn("JOJOJO", datos)
        self.assertNotIn("jojojo", datos)

    def test_codigos_invalidos_no_se_bloquean(self):
        self.assertIsNone(cb.cupon_bloqueado(["20%"], ahora=1000.0))
        self.assertFalse(cb.reactivar_cupon("20%", ahora=1000.0))
        with self.assertRaises(ValueError):
            cb.bloquear_cupon("20%", ahora=1000.0)


class OfertaNuevaTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.archivo = Path(self.tmp.name) / "cupones_bloqueados.json"
        p1 = patch.object(cb, "ARCHIVO", self.archivo)
        p1.start()
        self.addCleanup(p1.stop)
        p2 = patch.object(rc, "registrar_descarte")
        self.registrar_descarte = p2.start()
        self.addCleanup(p2.stop)

    TEXTO_JOJOJO = (
        "#MERCADOLIBRE #COMPRAS #AD🔥CUPON JOJOJO\n\n"
        "629.900\n"
        "ENVIO GRATIS\n\n"
        "Monitor Samsung 27 Pulgadas Odyssey G5 G53f Qhd 200hz Gam\n\n"
        "COMPRA AQUI\n"
        "https://meli.la/1ga8yPi"
    )

    def test_preparar_oferta_descarta_cupon_bloqueado_sin_resolver_link(self):
        cb.bloquear_cupon("JOJOJO")
        with patch.object(rc, "extraer_links", side_effect=AssertionError("no debe resolver links")):
            prep = rc.preparar_oferta("Republicadescuentos:9", self.TEXTO_JOJOJO)
        self.assertIsNone(prep)
        self.registrar_descarte.assert_called_once_with("cupon_agotado")

    def test_preparar_oferta_manual_no_se_bloquea(self):
        cb.bloquear_cupon("JOJOJO")
        # La oferta manual del admin sigue el flujo normal (aquí se corta
        # en extraer_links porque el mock lo hace fallar a propósito).
        with patch.object(rc, "extraer_links", side_effect=RuntimeError("siguió al flujo")):
            with self.assertRaises(RuntimeError):
                rc.preparar_oferta("Manual:9", self.TEXTO_JOJOJO)

    def test_cupon_vencido_ya_no_bloquea(self):
        # Se guarda un bloqueo ya vencido directamente en el archivo.
        self.archivo.write_text(json.dumps({"JOJOJO": time.time() - 10}), encoding="utf-8")
        self.assertIsNone(cb.cupon_bloqueado(["JOJOJO"]))


class ComandosEnElBotTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        tmp = Path(self.tmp.name)
        self.archivo_bloqueos = tmp / "cupones_bloqueados.json"
        self.archivo_pendientes = tmp / "pendientes.json"
        self.archivo_offset = tmp / "offset.txt"
        for p in (
            patch.object(cb, "ARCHIVO", self.archivo_bloqueos),
            patch.object(ap, "PENDIENTES_FILE", self.archivo_pendientes),
            patch.object(ap, "OFFSET_FILE", self.archivo_offset),
        ):
            p.start()
            self.addCleanup(p.stop)

        self.publicar = MagicMock(return_value=True)
        self.marcar_publicado = MagicMock()
        self.pendientes = {
            "Republicadescuentos:1": {
                "texto": "📦 <b>Producto:</b> Monitor\n💸 Precio: $629.900 COP\n"
                         "🏷️ Cupón: <code>JOJOJO</code>",
                "cupones": ["JOJOJO"],
                "creado": time.time(),
                "message_id": 100,
                "asin": "MELI:MCO1",
            },
            "Republicadescuentos:2": {
                "texto": "📦 <b>Producto:</b> Teclado\n💸 Precio: $151.900 COP\n"
                         "🏷️ Cupón: <code>OTRO</code>",
                "cupones": ["OTRO"],
                "creado": time.time(),
                "message_id": 101,
                "asin": "MELI:MCO2",
            },
        }
        self.archivo_pendientes.write_text(
            json.dumps(self.pendientes, ensure_ascii=False), encoding="utf-8"
        )
        self.archivo_offset.write_text("0", encoding="utf-8")

    def _correr_bot(self, updates):
        posts = []

        def falso_post(url, **kwargs):
            posts.append((url, kwargs.get("data", {})))
            return _RespuestaFalsa({"ok": True, "result": {"message_id": 999}})

        get_updates = _RespuestaFalsa({"ok": True, "result": updates})
        with patch.object(ap.requests, "get", return_value=get_updates), \
             patch.object(ap.requests, "post", side_effect=falso_post):
            ap.revisar_actividad_admin(
                self.publicar,
                marcar_publicado_func=self.marcar_publicado,
                asin_publicado_func=lambda _asin: False,
            )
        return posts

    def _textos_de(self, posts):
        return [data.get("text", "") for _url, data in posts if data.get("text")]

    def test_comando_agotado_bloquea_3h_y_limpia_cola(self):
        update = {
            "update_id": 10,
            "message": {
                "message_id": 1,
                "chat": {"id": ap.ADMIN_CHAT_ID},
                "text": "agotado JOJOJO",
            },
        }
        posts = self._correr_bot([update])

        activos = cb.bloqueados_activos()
        self.assertIn("JOJOJO", activos)
        self.assertAlmostEqual(activos["JOJOJO"] - time.time(), 3 * 3600, delta=30)

        guardados = json.loads(self.archivo_pendientes.read_text(encoding="utf-8"))
        self.assertNotIn("Republicadescuentos:1", guardados)
        self.assertIn("Republicadescuentos:2", guardados)
        self.assertTrue(
            any("bloqueado por 3 h" in t and "1 oferta" in t for t in self._textos_de(posts)),
            self._textos_de(posts),
        )
        self.assertEqual(self.archivo_offset.read_text(encoding="utf-8"), "11")
        self.publicar.assert_not_called()

    def test_comando_con_horas_personalizadas(self):
        update = {
            "update_id": 11,
            "message": {
                "message_id": 2,
                "chat": {"id": ap.ADMIN_CHAT_ID},
                "text": "agotado JOJOJO 6h",
            },
        }
        self._correr_bot([update])
        activos = cb.bloqueados_activos()
        self.assertAlmostEqual(activos["JOJOJO"] - time.time(), 6 * 3600, delta=30)

    def test_comando_reactivar_quita_bloqueo(self):
        cb.bloquear_cupon("JOJOJO")
        update = {
            "update_id": 12,
            "message": {
                "message_id": 3,
                "chat": {"id": ap.ADMIN_CHAT_ID},
                "text": "activo JOJOJO",
            },
        }
        posts = self._correr_bot([update])
        self.assertIsNone(cb.cupon_bloqueado(["JOJOJO"]))
        self.assertTrue(any("reactivado" in t for t in self._textos_de(posts)))

    def test_boton_publicar_no_publica_si_el_cupon_esta_bloqueado(self):
        cb.bloquear_cupon("JOJOJO")
        update = {
            "update_id": 13,
            "callback_query": {
                "id": "cb1",
                "data": "aprobar:Republicadescuentos:1",
            },
        }
        posts = self._correr_bot([update])
        self.publicar.assert_not_called()
        self.marcar_publicado.assert_not_called()
        self.assertTrue(any("cupón JOJOJO está bloqueado" in t for t in self._textos_de(posts)))
        self.assertTrue(
            any("Cupón agotado (bloqueado)" in data.get("text", "")
                for url, data in posts if url.endswith("/answerCallbackQuery"))
        )
        guardados = json.loads(self.archivo_pendientes.read_text(encoding="utf-8"))
        self.assertNotIn("Republicadescuentos:1", guardados)

    def test_respuesta_si_no_publica_si_el_cupon_esta_bloqueado(self):
        cb.bloquear_cupon("JOJOJO")
        update = {
            "update_id": 14,
            "message": {
                "message_id": 4,
                "chat": {"id": ap.ADMIN_CHAT_ID},
                "text": "si",
                "reply_to_message": {"message_id": 100},
            },
        }
        posts = self._correr_bot([update])
        self.publicar.assert_not_called()
        self.assertTrue(any("cupón JOJOJO está bloqueado" in t for t in self._textos_de(posts)))

    def test_cupones_de_oferta_vieja_se_sacan_de_la_linea_del_mensaje(self):
        vieja = {
            "texto": "📦 <b>Producto:</b> X\n"
                     "🏷️ Cupón: <code>BANCOLMARTES</code> + <code>JOJOJO</code>\n"
                     "⚡ Ver oferta: https://x.test"
        }
        self.assertEqual(ap._cupones_de_oferta(vieja), ["BANCOLMARTES", "JOJOJO"])

    def test_cupones_de_oferta_nueva_se_sacan_de_codigo_y_pagina(self):
        nueva = {
            "texto": "📦 <b>X</b>\n"
                     "🏷️ Código de cupón: <code>JOJOJO</code>\n"
                     "🎟️ En la página: selecciona el cupón del 15%\n"
                     "⚡ Ver oferta: https://x.test"
        }
        self.assertEqual(
            ap._cupones_de_oferta(nueva), ["JOJOJO", "Seleccionable 15%"]
        )


if __name__ == "__main__":
    unittest.main()
