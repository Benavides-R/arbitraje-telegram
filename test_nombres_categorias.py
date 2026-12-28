"""Pruebas de nombres de producto y categorías (sin red ni claves reales).

Cubren los casos reales detectados en los datos del bot (2026-12-20):
- apóstrofes que salían como &#x27; en el nombre del producto;
- títulos genéricos ("Aprovecha para ahorrar...", "exclusiva para casillero")
  que tapaban el nombre real;
- categorías/hashtags equivocados (taza, tren, manta, tablet).

Se ejecutan con:
    python -m unittest test_nombres_categorias.py
"""

import os
import unittest

for _var in (
    "TELEGRAM_API_ID",
    "TELEGRAM_API_HASH",
    "TELEGRAM_SESSION",
    "TELEGRAM_BOT_TOKEN",
):
    os.environ.setdefault(_var, "prueba")

import revisar_canales as rc


LINK_AMAZON = "https://www.amazon.com/dp/B000000000"
LINK_MELI_SWITCH = (
    "https://www.mercadolibre.com.co/consola-nintendo-switch-2-tlo-zelda-"
    "edicion-40-aniversario/p/MCO79887706"
)

MENSAJE_MELI_SWITCH = (
    "📦 Producto: Aprovecha para ahorrar en tus próximas compras.\n\n"
    "💸 Precio: $80.000 COP\n"
    f"⚡ Ver oferta: {LINK_MELI_SWITCH}\n\n"
    "⚠️ La oferta puede expirar en cualquier momento.\n"
    "#ad #meli"
)

MENSAJE_OFERTU_CASILLERO = (
    "Calvin Klein Eternity Eau de Toilette para Hombre de 343 ml\n"
    "💲 $ 338.586💰\n"
    "🚚 ¡Oferta exclusiva para casillero!🇺🇸\n"
    "🔗 https://joylink.io/amazon/fantastic-long-lasting-gift-set"
)


class ApóstrofesTest(unittest.TestCase):
    def test_apostrofe_no_sale_como_entidad_html(self):
        original = (
            "Calvin Klein Women's Mandy Top Zip Crossbody, bolso de mujer.\n"
            "💲 $ 338.586💰"
        )
        texto, titulo, _ = rc.reescribir_texto(original, LINK_AMAZON)
        self.assertIn("Women's", titulo)
        self.assertIn("Women's", texto)
        self.assertNotIn("&#x27;", texto)

    def test_entidad_html_literal_se_decodifica_al_limpiar(self):
        self.assertEqual(
            rc._limpiar_candidata("Calvin Klein Women&#x27;s bolso"),
            "Calvin Klein Women's bolso",
        )


class TitulosGenericosTest(unittest.TestCase):
    def test_aprovecha_para_ahorrar_no_es_el_producto(self):
        self.assertIsNone(rc._extraer_titulo(MENSAJE_MELI_SWITCH))
        self.assertTrue(rc._es_titulo_basura("Aprovecha para ahorrar en tus próximas compras."))

    def test_mercadolibre_usa_el_slug_cuando_el_titulo_es_generico(self):
        titulo = rc._titulo_desde_slug(LINK_MELI_SWITCH)
        self.assertEqual(titulo, "Consola nintendo switch tlo zelda edicion aniversario")
        self.assertEqual(
            rc.generar_hashtags(titulo, MENSAJE_MELI_SWITCH),
            ["#Gaming", "#Videojuegos"],
        )

    def test_exclusiva_para_casillero_no_es_el_producto(self):
        self.assertTrue(rc._es_titulo_basura("exclusiva para casillero"))
        self.assertTrue(rc._es_linea_etiqueta("🚚 ¡Oferta exclusiva para casillero!🇺🇸"))
        titulo = rc._extraer_titulo(MENSAJE_OFERTU_CASILLERO)
        self.assertEqual(titulo, "Calvin Klein Eternity Eau de Toilette para Hombre de 343 ml")


class CategoriasHashtagsTest(unittest.TestCase):
    def test_taza_no_se_clasifica_como_seguridad(self):
        titulo = "Taza de café con diseño de lente de cámara, adecuada para uso en viajes."
        self.assertEqual(rc.generar_hashtags(titulo, ""), ["#Hogar", "#Cocina"])

    def test_tren_de_ninos_es_juguete_no_automotriz(self):
        titulo = (
            "Juego de pistas de tren de Navidad para niños, 233 piezas, "
            "incluye mini tren y auto de Papá Noel."
        )
        self.assertEqual(rc.generar_hashtags(titulo, "#ad #automotriz"), ["#Juguetes", "#Niños"])

    def test_manta_es_hogar_no_moda(self):
        titulo = "Manta de tortilla de burrito para niños."
        self.assertEqual(rc.generar_hashtags(titulo, "#ad #moda"), ["#Hogar", "#Cocina"])

    def test_tablet_es_celulares_no_pcgamer(self):
        titulo = "Tablet SAMSUNG Galaxy Tab A11 128 Gb 8 Ram Gris"
        self.assertEqual(
            rc.generar_hashtags(titulo, "#ad #Tecnologia #PCGamer"),
            ["#Celulares", "#Tecnologia"],
        )

    def test_labial_con_gato_no_se_clasifica_como_mascota(self):
        titulo = "Labial líquido mate con diseño de gato para mujer"
        self.assertEqual(
            rc.generar_hashtags(titulo, "#ad #Mascotas #PetLovers"),
            ["#Belleza", "#Maquillaje"],
        )

    def test_hashtag_del_canal_queda_con_mayuscula_inicial(self):
        titulo = "Crema hidratante para piel seca"
        self.assertEqual(rc.generar_hashtags(titulo, "#ad #salud"), ["#Salud"])

    def test_sartenes_son_hogar_cocina_no_tecnologia(self):
        titulo = (
            "Juego de 3 sartenes antiadherentes Lunalua, incluye tamaños de "
            "14 (35.6 cm), 16 (40.6 cm) y 18 (45.7 cm)."
        )
        self.assertEqual(
            rc.generar_hashtags(titulo, "#ad #Tecnologia"),
            ["#Hogar", "#Cocina"],
        )


class LimpiarTituloTest(unittest.TestCase):
    def test_quita_cupon_al_final_y_separadores_sobrantes(self):
        self.assertEqual(
            rc.limpiar_titulo("HUANUO Reposapiés ergonómico de bambú ajustable - CUPÓN"),
            "HUANUO Reposapiés ergonómico de bambú ajustable",
        )
        self.assertEqual(
            rc.limpiar_titulo("CUPÓN Reloj inteligente HUAKUA"),
            "Reloj inteligente HUAKUA",
        )
        self.assertEqual(
            rc.limpiar_titulo("Audífonos Bluetooth  -  CUPÓN  "),
            "Audífonos Bluetooth",
        )

    def test_titulo_publicado_queda_limpio(self):
        original = (
            "HUANUO Reposapiés ergonómico de bambú ajustable - CUPÓN\n\n"
            "Precio: $120.000 COP\n"
            "https://www.amazon.com/dp/B000000000"
        )
        texto, titulo, _ = rc.reescribir_texto(
            original, "https://www.amazon.com/dp/B000000000"
        )
        self.assertEqual(
            titulo, "HUANUO Reposapiés ergonómico de bambú ajustable"
        )
        self.assertIn(
            "📦 <b>HUANUO Reposapiés ergonómico de bambú ajustable</b>", texto
        )
        self.assertNotIn("CUPÓN", texto.splitlines()[0])


if __name__ == "__main__":
    unittest.main()
