"""Pruebas de la lista negra de títulos (sin red).

Cubren el pedido del dueño del 2026-12-27: bloquear tazones (vajilla) sin
romper la excepción ya existente de "taza" en cafeteras ("12 tazas").

Se ejecutan con:
    python -m unittest test_lista_negra.py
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


def _normalizar(titulo):
    return rc._sin_tildes(titulo).lower()


class ListaNegraTazonesTest(unittest.TestCase):
    def test_tazon_bloquea(self):
        self.assertTrue(
            rc._titulo_en_lista_negra(_normalizar("Tazón de cerámica 15 cm")))
        self.assertTrue(
            rc._titulo_en_lista_negra(_normalizar("Tazón térmico acero inoxidable")))

    def test_tazones_bloquea(self):
        self.assertTrue(
            rc._titulo_en_lista_negra(_normalizar("Juego de 4 tazones de vidrio")))
        self.assertTrue(
            rc._titulo_en_lista_negra(_normalizar("TAZONES SOPA PORCELANA x6")))

    def test_tazonas_bloquea(self):
        self.assertTrue(
            rc._titulo_en_lista_negra(_normalizar("Tazonas plásticas para perro")))

    def test_cafetera_con_tazas_sigue_permitida(self):
        self.assertFalse(
            rc._titulo_en_lista_negra(_normalizar("Cafetera de goteo 12 tazas")))
        self.assertFalse(
            rc._titulo_en_lista_negra(_normalizar("Cafetera Imusa capacidad 12 tazas")))

    def test_taza_sigue_bloqueada(self):
        self.assertTrue(
            rc._titulo_en_lista_negra(_normalizar("Taza de cerámica personalizada")))

    def test_producto_cualquiera_no_se_bloquea(self):
        self.assertFalse(
            rc._titulo_en_lista_negra(_normalizar("Audífonos Bluetooth Xiaomi Redmi")))
        self.assertFalse(
            rc._titulo_en_lista_negra(_normalizar("Maleta de viaje rígida 20 pulgadas")))
        self.assertFalse(
            rc._titulo_en_lista_negra(_normalizar("Bolsas sostenibles de bambú")))


if __name__ == "__main__":
    unittest.main()
