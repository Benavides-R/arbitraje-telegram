"""Pruebas del resolver de redirects simples (sin red real).

Se ejecutan con:
    python -m unittest test_redirects.py
"""

import unittest
from unittest.mock import patch

import procesar_oferta


class _RespuestaFalsa:
    def __init__(self, status_code, url, headers=None):
        self.status_code = status_code
        self.url = url
        self.headers = headers or {}


class _SesionFalsa:
    def __init__(self, respuestas):
        self._respuestas = list(respuestas)
        self.llamadas = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def get(self, url, **kwargs):
        self.llamadas.append((url, kwargs))
        return self._respuestas.pop(0)


class RedirectsSimplesTest(unittest.TestCase):
    def test_decodifica_location_latin1_sin_reventar(self):
        # El byte 0xB0 (símbolo de grado en latin-1) es el que hacía fallar
        # a requests con "can't decode byte 0xb0".
        crudo = "https://www.amazon.com/dp/B0X?medida=80\u00b0"
        url = procesar_oferta._decodificar_location(crudo)
        self.assertTrue(url.endswith("80%C2%B0"))

    def test_decodifica_location_utf8_guardado_como_latin1(self):
        # Bytes UTF-8 de "é" leídos como latin-1 ("Ã©") se reinterpretan bien.
        crudo = "\u00c3\u00a9"
        url = procesar_oferta._decodificar_location(crudo)
        self.assertEqual(url, "%C3%A9")

    def test_sigue_redirect_con_location_no_utf8(self):
        sesion = _SesionFalsa([
            _RespuestaFalsa(307, "https://joylink.io/amazon/x", {
                "location": "https://www.amazon.com/dp/B0X?medida=80\u00b0",
            }),
            _RespuestaFalsa(200, "https://www.amazon.com/dp/B0X?medida=80%C2%B0"),
        ])
        with patch.object(procesar_oferta.requests, "Session", return_value=sesion):
            final = procesar_oferta._seguir_redirects_simple(
                "https://joylink.io/amazon/x"
            )
        self.assertEqual(final, "https://www.amazon.com/dp/B0X?medida=80%C2%B0")
        self.assertEqual(len(sesion.llamadas), 2)
        self.assertFalse(sesion.llamadas[0][1]["allow_redirects"])
        self.assertEqual(
            sesion.llamadas[1][0],
            "https://www.amazon.com/dp/B0X?medida=80%C2%B0",
        )

    def test_sigue_location_relativo(self):
        sesion = _SesionFalsa([
            _RespuestaFalsa(302, "https://tienda.example/ir", {
                "location": "/producto/1",
            }),
            _RespuestaFalsa(200, "https://tienda.example/producto/1"),
        ])
        with patch.object(procesar_oferta.requests, "Session", return_value=sesion):
            final = procesar_oferta._seguir_redirects_simple(
                "https://tienda.example/ir"
            )
        self.assertEqual(final, "https://tienda.example/producto/1")
        self.assertEqual(sesion.llamadas[1][0], "https://tienda.example/producto/1")

    def test_resolver_link_final_usa_redirect_simple(self):
        with patch.object(
            procesar_oferta, "_seguir_redirects_simple",
            return_value="https://www.amazon.com/dp/B0X",
        ):
            final = procesar_oferta.resolver_link_final("https://joylink.io/x")
        self.assertEqual(final, "https://www.amazon.com/dp/B0X")


if __name__ == "__main__":
    unittest.main()
