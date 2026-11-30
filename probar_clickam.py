"""Prueba de humo del cliente de Clickam.

Se corre a mano (o desde el workflow `probar_clickam.yml`) con
CLICKAM_USER y CLICKAM_PASS en el entorno. Nunca imprime la clave ni el
token completo: solo confirma que el login entra y que Clickam devuelve un
link con el número de registro.
"""

import os
import sys

from clickam import Clickam, ClickamError

# Producto real de Éxito para la prueba (colchón Spring doble).
PRODUCTO = (
    "https://www.exito.com/colchon-spring-doble-140-x-190-cm-equilibrium-pro-"
    "resortado-semifirme-2-almoh-silic-protector-3225456/p"
)


def main() -> int:
    usuario = os.environ.get("CLICKAM_USER", "").strip()
    clave = os.environ.get("CLICKAM_PASS", "")
    if not usuario or not clave:
        print("Faltan CLICKAM_USER / CLICKAM_PASS en el entorno")
        return 2

    print("usuario:", usuario)
    with Clickam() as clickam:
        try:
            info = clickam.iniciar_sesion(usuario, clave)
        except ClickamError as exc:
            print("LOGIN FALLÓ:", exc)
            try:
                print("url:", clickam._page.url[:120])
                print("titulo:", (clickam._page.title() or "")[:80])
                print("cuerpo:", clickam._page.inner_text("body")[:200].replace("\n", " | "))
            except Exception as detalle:
                print("sin diagnóstico:", detalle)
            return 1

        print("login:", info["state"])
        print("token: sí (%d caracteres)" % len(clickam.token or ""))
        print("identificación:", info["identificacion"])
        print("nombre:", info["nombre"])
        print("campos de la respuesta:", ", ".join(info["claves"]))
        print("resumen:", info["resumen"])

        antes = clickam.total_links()
        print("links generados antes:", antes)

        try:
            link = clickam.crear_link(PRODUCTO)
        except ClickamError as exc:
            print("CREAR LINK FALLÓ:", exc)
            return 1

        print("LINK NUEVO:", link)
        print("links generados después:", clickam.total_links())
    return 0


if __name__ == "__main__":
    sys.exit(main())
