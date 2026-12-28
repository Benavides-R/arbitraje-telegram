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
        # Título sin categoría propia: se reusa el hashtag del canal
        # normalizado con mayúscula inicial.
        titulo = "Set de regalo sorpresa"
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

    def test_televisor_es_televisor_no_pcgamer(self):
        titulo = "Televisor HISENSE 55 pulgadas ULED Uhd4K Smart TV 55U6ESV"
        self.assertEqual(
            rc.generar_hashtags(titulo, "#ad #Tecnologia"),
            ["#Televisor", "#Tecnologia"],
        )

    def test_caminadora_con_monitor_es_fitness_no_computo(self):
        titulo = (
            "Caminadora eléctrica Walking Pad con control remoto, plataforma "
            "vibratoria y monitor digital."
        )
        self.assertEqual(
            rc.generar_hashtags(titulo, "#ad #Tecnologia"),
            ["#Fitness", "#Salud"],
        )

    def test_monitor_con_altavoces_sigue_siendo_computo(self):
        titulo = (
            "Sceptre E275B-FW180T, monitor de juegos de 27 con 180Hz, "
            "DisplayPort x2 y HDMI x2, altavoces integrados"
        )
        self.assertEqual(
            rc.generar_hashtags(titulo, "#ad #Audio"),
            ["#Tecnologia", "#PCGamer"],
        )

    def test_celular_con_ram_es_celulares_no_pcgamer(self):
        titulo = (
            "Celular Xiaomi Poco F8 Pro con 12 GB de RAM y 256 GB de "
            "almacenamiento interno."
        )
        self.assertEqual(
            rc.generar_hashtags(titulo, "#ad #Tecnologia #PCGamer"),
            ["#Celulares", "#Tecnologia"],
        )

    def test_sueter_de_navidad_para_perro_es_mascotas_no_hogar(self):
        titulo = (
            "Suéter de Navidad Vehomy para perro, diseño de punto con cuello "
            "alto y estampados navideños."
        )
        self.assertEqual(
            rc.generar_hashtags(titulo, "#ad #Moda"),
            ["#Mascotas", "#PetLovers"],
        )

    def test_gomitas_de_creatina_son_fitness_no_alimentos(self):
        titulo = (
            "Gomitas de monohidrato de creatina, 5000 mg, veganas, sin azúcar, "
            "sabor cereza, 90 unidades."
        )
        self.assertEqual(
            rc.generar_hashtags(titulo, "#ad #Alimentos"),
            ["#Fitness", "#Salud"],
        )

    def test_botines_de_futbol_son_calzado_no_deportes(self):
        titulo = "Botines de fútbol Under Armour Spotlight Hammer para hombre."
        self.assertEqual(
            rc.generar_hashtags(titulo, "#ad #Deportes"),
            ["#Zapatillas", "#Moda"],
        )

    def test_etiquetadora_para_la_escuela_es_oficina_no_hogar(self):
        titulo = "Etiquetadora NIIMBOT B1 con cinta para hogar y escuela"
        self.assertEqual(
            rc.generar_hashtags(titulo, "#ad #Hogar"),
            ["#Oficina", "#Productividad"],
        )

    def test_crema_hidratante_es_belleza_cuidado_personal(self):
        titulo = "Crema hidratante para piel seca"
        self.assertEqual(
            rc.generar_hashtags(titulo, "#ad #salud"),
            ["#Belleza", "#CuidadoPersonal"],
        )

    def test_juguete_hot_wheels_no_se_va_a_automotriz(self):
        titulo = "Carro HOT WHEELS Paquete de 20"
        self.assertEqual(
            rc.generar_hashtags(titulo, "#ad #Automotriz #Carros"),
            ["#Juguetes", "#Niños"],
        )

    def test_audifonos_son_audio_no_pcgamer(self):
        titulo = "Audífonos Turtle Beach Recon 70p"
        self.assertEqual(
            rc.generar_hashtags(titulo, "#ad #PCGamer"),
            ["#Audio", "#Tecnologia"],
        )

    def test_casos_reales_mal_clasificados_quedan_en_su_categoria(self):
        casos = [
            (
                "Plancha de vapor portátil para ropa (110V)",
                "#ad #Tecnologia",
                ["#Hogar", "#Cocina"],
            ),
            (
                "Inflador de neumáticos portátil de 150 PSI con medidor digital",
                "#ad #Tecnologia",
                ["#Herramientas", "#Hogar"],
            ),
            (
                "Tableta Android de 11 pulgadas con 128 GB y teclado",
                "#ad #Tecnologia",
                ["#Celulares", "#Tecnologia"],
            ),
            (
                "Escritorio pequeño para computadora de juegos de 48 (122 cm) "
                "con luces LED",
                "#ad #Tecnologia",
                ["#Oficina", "#Productividad"],
            ),
            (
                "Juego de herramientas para el hogar de 58 piezas, kit de mano",
                "#ad #Hogar",
                ["#Herramientas", "#Hogar"],
            ),
            (
                "GameSir Nova Lite 2 Controlador Inalámbrico para PC con "
                "Sticks de Efecto Hall",
                "#ad #Tecnologia",
                ["#Gaming", "#Videojuegos"],
            ),
            (
                "Auto de control remoto AsyPlaer 114, velocidad de 30 km/h, "
                "camión RC todo terreno de 2.4 GHz.",
                "#ad #Automotriz",
                ["#Juguetes", "#Niños"],
            ),
            (
                "Pistola para pintar eléctrica Shark600",
                "#ad #Hogar",
                ["#Herramientas", "#Hogar"],
            ),
            (
                "TOLOCO Pistola de masaje de tejido profundo con 10 cabezales "
                "y motor silencioso.",
                "#ad #Manualidades",
                ["#Fitness", "#Salud"],
            ),
            (
                "Molinillo eléctrico de sal y pimienta",
                "#ad #Alimentos",
                ["#Hogar", "#Cocina"],
            ),
            (
                "Máquina selladora al vacío para alimentos secos/húmedos, con "
                "cortador integrado",
                "#ad #Alimentos",
                ["#Hogar", "#Cocina"],
            ),
            (
                "Asiento de entrenamiento para ir al baño WHFIFHD, ajustable "
                "en 8 alturas",
                "#ad #Fitness",
                ["#Bebes", "#Maternidad"],
            ),
        ]
        for titulo, original, esperado in casos:
            with self.subTest(titulo=titulo):
                self.assertEqual(rc.generar_hashtags(titulo, original), esperado)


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
