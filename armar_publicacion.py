r"""
Armador LOCAL de publicaciones para publicar a mano en el canal mientras el
bot @Descuentos_Col_bot está bloqueado (o cuando se quiera revisar una oferta
antes de publicarla).

Qué hace:
  - Toma el mensaje original de un canal de ofertas (texto pegado).
  - Reutiliza el mismo pipeline del bot: resuelve el link, genera el link de
    afiliado propio (Amazon/MercadoLibre), extrae título/precio/cupones y
    arma el texto con el formato actual del canal.
  - Descarga la foto del producto y le pone el precio, el logo de la tienda,
    las redes y tu logo (igual que la publicación automática).
  - Entrega el texto listo para copiar y pegar y la imagen lista para adjuntar.

NO publica en Telegram, NO usa el bot, NO envía nada a Facebook/Oferta Radar
y NO modifica archivos de data/.

Uso:
  - Doble clic en armar_publicacion.bat (abre una página local en el navegador)
  - o: .venv\Scripts\python.exe -X utf8 armar_publicacion.py
  - o en consola: .venv\Scripts\python.exe -X utf8 armar_publicacion.py --consola
  - o con un texto/archivo:
      armar_publicacion.py --texto "..." --consola
      armar_publicacion.py --archivo mensaje.txt --consola
"""

import argparse
import contextlib
import html
import io
import json
import os
import re
import sys
import time
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import unquote

# El bot exige estas variables al importarse. En local no hay sesión de
# Telegram ni token del bot; se dejan vacías para que los avisos de Telegram
# sean un no-op y el script no intente conectarse a nada que no sea la tienda.
for _var in (
    "TELEGRAM_API_ID",
    "TELEGRAM_API_HASH",
    "TELEGRAM_SESSION",
    "TELEGRAM_BOT_TOKEN",
):
    os.environ.setdefault(_var, "")

RAIZ = Path(__file__).resolve().parent
SALIDA_DIR = RAIZ / "salida"

# estadisticas.py guarda contadores en data/estadisticas.json. Este script es
# una herramienta local de apoyo: no debe ensuciar los datos que el bot
# commitea en cada corrida. Se neutraliza solo la escritura; la lectura sigue.
import estadisticas  # noqa: E402

estadisticas._guardar = lambda datos: None  # noqa: E731

import revisar_canales as rc  # noqa: E402
from publicar_facebook import _html_a_texto_plano  # noqa: E402


def _precio_desde_texto(texto_nuevo):
    """Saca el precio que se muestra en el texto armado, para el badge de la
    imagen. Mismo criterio que publicar_oferta_completa: se corta antes del
    precio anterior entre paréntesis."""
    m = re.search(r"(?m)^.*?Precio:\s*([^\n]+)$", texto_nuevo or "")
    if not m:
        return None
    valor = html.unescape(m.group(1)).strip()
    valor = re.split(r"\s*\(", valor)[0].strip()
    return valor.lstrip("~").strip() or None


def _explicar_fallo(logs):
    """Traduce el motivo técnico del log a algo útil para el dueño."""
    texto = logs or ""
    if "tienda pausada" in texto or "TIENDAS_IGNORADAS" in texto:
        return "Esa tienda está pausada (Temu o AliExpress); no se publica."
    if "cupón" in texto and "bloqueado" in texto:
        return "El cupón de esa oferta está bloqueado como agotado."
    if "No se pudo resolver un link de tienda" in texto:
        return ("No pude resolver el link de la tienda. Prueba pegando el link "
                "directo del producto (Amazon, MercadoLibre o Éxito).")
    if "Link de" in texto and "inválido o roto" in texto:
        return "El link de la tienda llegó roto o inválido."
    if "sin precio" in texto:
        return "No encontré el precio en el mensaje. Agrega una línea tipo 'Precio: $X COP' y vuelve a intentar."
    if "sin título" in texto:
        return "No encontré el nombre del producto en el mensaje."
    if "no se pudo generar link de afiliado" in texto:
        return "No se pudo generar tu link de afiliado para esa tienda."
    if not texto.strip():
        return "No se pudo armar la oferta con ese mensaje."
    # Última línea del log como pista, sin volcar todo.
    ultimas = [l.strip() for l in texto.splitlines() if l.strip()]
    return "No se pudo armar la oferta: " + (ultimas[-1] if ultimas else "intenta con otro mensaje.")


def _avisos_oferta(prep, imagen_generada, precio=None):
    avisos = []
    dominio = prep.get("dominio")
    if dominio == "exito.com":
        avisos.append(
            "Éxito: el link de afiliado de Clickam no se puede generar automático. "
            "Reemplaza el link de 'Ver oferta' por tu link de Clickam antes de publicar."
        )
    if not precio:
        avisos.append(
            "No encontré el precio en el mensaje: el texto y la imagen salen sin precio. "
            "Agrégalo a mano o incluye una línea 'Precio: $X COP' y vuelve a intentar."
        )
    if not imagen_generada:
        avisos.append(
            "No se pudo generar la imagen automática. Adjunta una foto a mano "
            "(o agrega una línea 'imagen: https://...' al mensaje y vuelve a intentar)."
        )
    return avisos


def armar_oferta(texto, guardar=True):
    """Procesa un mensaje pegado y devuelve el texto listo + la imagen.

    Devuelve un dict serializable (sin bytes) con:
      ok, texto, texto_html, imagen_archivo, imagen_url, avisos, logs, error
    """
    texto = (texto or "").strip()
    if not texto:
        return {"ok": False, "error": "Pega primero el mensaje de la oferta."}

    logs = io.StringIO()
    with contextlib.redirect_stdout(logs):
        prep = rc.preparar_oferta("Manual:local", texto)

    logs_txt = logs.getvalue().strip()
    if not prep:
        return {"ok": False, "error": _explicar_fallo(logs_txt), "logs": logs_txt}

    texto_html = prep.get("texto_nuevo") or ""
    texto_plano = _html_a_texto_plano(texto_html)
    precio = _precio_desde_texto(texto_html)

    imagen = None
    if prep.get("url_imagen"):
        logs_img = io.StringIO()
        with contextlib.redirect_stdout(logs_img):
            imagen = rc.preparar_imagen_con_logo(
                prep["url_imagen"],
                precio_texto=precio,
                tienda=prep.get("dominio"),
            )
        extra = logs_img.getvalue().strip()
        if extra:
            logs_txt = (logs_txt + "\n" + extra).strip()

    avisos = _avisos_oferta(prep, imagen is not None, precio=precio)

    imagen_archivo = None
    imagen_url = None
    archivo_texto = None
    if guardar:
        SALIDA_DIR.mkdir(parents=True, exist_ok=True)
        sello = datetime.now().strftime("%Y%m%d_%H%M%S")
        clave = re.sub(r"[^A-Za-z0-9_-]+", "", str(prep.get("asin") or ""))[:24]
        base = f"oferta_{sello}_{clave or 'local'}"
        # Evita choques si se procesan dos ofertas en el mismo segundo.
        sufijo = 1
        while (SALIDA_DIR / f"{base}.txt").exists():
            sufijo += 1
            base = f"oferta_{sello}_{clave or 'local'}_{sufijo}"

        ruta_txt = SALIDA_DIR / f"{base}.txt"
        ruta_txt.write_text(texto_plano, encoding="utf-8")
        archivo_texto = ruta_txt.name

        if imagen is not None:
            try:
                if hasattr(imagen, "seek"):
                    imagen.seek(0)
                datos_imagen = imagen.read()
            except Exception:
                datos_imagen = None
            if datos_imagen:
                ruta_img = SALIDA_DIR / f"{base}.jpg"
                ruta_img.write_bytes(datos_imagen)
                imagen_archivo = ruta_img.name
                imagen_url = f"/salida/{ruta_img.name}"

    return {
        "ok": True,
        "texto": texto_plano,
        "texto_html": texto_html,
        "imagen_archivo": imagen_archivo,
        "imagen_url": imagen_url,
        "archivo_texto": archivo_texto,
        "dominio": prep.get("dominio"),
        "avisos": avisos,
        "logs": logs_txt,
    }


def _leer_texto_de_entrada(args):
    if args.texto:
        return args.texto
    if args.archivo:
        return Path(args.archivo).read_text(encoding="utf-8")
    if sys.stdin is not None and not sys.stdin.isatty():
        return sys.stdin.read()
    print("Pega el mensaje completo del canal y luego presiona Ctrl+Z y Enter:")
    return sys.stdin.read()


def modo_consola(args):
    texto = _leer_texto_de_entrada(args)
    resultado = armar_oferta(texto)
    if not resultado.get("ok"):
        print()
        print("No se pudo armar la oferta:", resultado.get("error"))
        if resultado.get("logs"):
            print()
            print("Detalle:")
            print(resultado["logs"])
        return 1

    print()
    print("=" * 70)
    print("TEXTO LISTO PARA COPIAR Y PEGAR")
    print("=" * 70)
    print(resultado["texto"])
    print("=" * 70)
    if resultado.get("imagen_archivo"):
        print("Imagen lista:", SALIDA_DIR / resultado["imagen_archivo"])
    else:
        print("Imagen: no se generó automáticamente.")
    if resultado.get("archivo_texto"):
        print("Texto guardado en:", SALIDA_DIR / resultado["archivo_texto"])
    for aviso in resultado.get("avisos", []):
        print("AVISO:", aviso)
    return 0


PAGINA_HTML = r"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Armar oferta para publicar a mano</title>
<style>
  body { font-family: system-ui, Segoe UI, Arial, sans-serif; max-width: 900px;
         margin: 24px auto; padding: 0 16px; color: #111; }
  h1 { font-size: 1.35rem; }
  p.ayuda { color: #444; font-size: .95rem; }
  textarea { width: 100%; min-height: 190px; box-sizing: border-box;
             font-family: inherit; font-size: 15px; padding: 10px; }
  button { font-size: 15px; padding: 9px 16px; border: 0; border-radius: 8px;
           background: #2563eb; color: white; cursor: pointer; margin-top: 10px; }
  button:disabled { opacity: .55; cursor: wait; }
  button.sec { background: #374151; margin-left: 8px; }
  .oculto { display: none; }
  .tarjeta { border: 1px solid #ddd; border-radius: 10px; padding: 14px;
             margin-top: 18px; }
  .error { background: #fee2e2; border-color: #fca5a5; color: #7f1d1d; }
  .aviso { background: #fef3c7; border: 1px solid #fcd34d; padding: 10px;
           border-radius: 8px; margin: 10px 0; }
  #textoResultado { min-height: 260px; }
  #imagenPreview { max-width: 100%; border-radius: 10px; margin-top: 10px;
                   border: 1px solid #ddd; }
  pre#logs { white-space: pre-wrap; font-size: 12px; color: #555;
             background: #f5f5f5; padding: 10px; border-radius: 8px; }
  a.descarga { display: inline-block; margin-top: 8px; }
</style>
</head>
<body>
<h1>Armar oferta para publicar a mano</h1>
<p class="ayuda">Pega el mensaje original del canal. Se genera el texto con tu
link de afiliado y la imagen con precio y logo. No publica en Telegram.</p>

<textarea id="textoEntrada" placeholder="Pega aquí el mensaje de la oferta..."></textarea>
<button id="btnArmar" onclick="armar()">Armar oferta</button>

<div id="errorBox" class="tarjeta error oculto"></div>

<div id="resultado" class="oculto">
  <div id="avisos"></div>
  <div class="tarjeta">
    <strong>Texto listo para copiar y pegar</strong>
    <textarea id="textoResultado" readonly></textarea>
    <button class="sec" onclick="copiarTexto()">Copiar texto</button>
    <span id="copiado"></span>
  </div>
  <div class="tarjeta">
    <strong>Imagen lista para adjuntar</strong>
    <div id="sinImagen" class="oculto"></div>
    <div id="conImagen" class="oculto">
      <img id="imagenPreview" alt="Imagen de la oferta">
      <br>
      <a id="linkDescarga" class="descarga" href="#" download>Descargar imagen</a>
      <p class="ayuda">También puedes hacer clic derecho sobre la imagen y elegir
      "Copiar imagen" para pegarla directo en Telegram.</p>
    </div>
  </div>
  <details><summary>Ver registro técnico</summary><pre id="logs"></pre></details>
</div>

<script>
const entrada = document.getElementById('textoEntrada');
const btn = document.getElementById('btnArmar');

async function armar() {
  const texto = entrada.value.trim();
  const errorBox = document.getElementById('errorBox');
  const resultado = document.getElementById('resultado');
  errorBox.classList.add('oculto');
  resultado.classList.add('oculto');
  if (!texto) {
    errorBox.textContent = 'Pega primero el mensaje de la oferta.';
    errorBox.classList.remove('oculto');
    return;
  }
  btn.disabled = true;
  btn.textContent = 'Armando... (puede tardar unos segundos)';
  try {
    const resp = await fetch('/api/armar', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({texto}),
    });
    const data = await resp.json();
    if (!data.ok) {
      errorBox.textContent = data.error || 'No se pudo armar la oferta.';
      if (data.logs) errorBox.textContent += '\n\n' + data.logs;
      errorBox.classList.remove('oculto');
      return;
    }
    document.getElementById('textoResultado').value = data.texto || '';
    const avisos = document.getElementById('avisos');
    avisos.innerHTML = '';
    for (const aviso of (data.avisos || [])) {
      const div = document.createElement('div');
      div.className = 'aviso';
      div.textContent = aviso;
      avisos.appendChild(div);
    }
    const conImagen = document.getElementById('conImagen');
    const sinImagen = document.getElementById('sinImagen');
    if (data.imagen_url) {
      document.getElementById('imagenPreview').src = data.imagen_url + '?t=' + Date.now();
      const link = document.getElementById('linkDescarga');
      link.href = data.imagen_url;
      link.download = data.imagen_archivo || 'oferta.jpg';
      conImagen.classList.remove('oculto');
      sinImagen.classList.add('oculto');
    } else {
      conImagen.classList.add('oculto');
      sinImagen.textContent = 'No se generó imagen automática; adjunta una foto a mano.';
      sinImagen.classList.remove('oculto');
    }
    document.getElementById('logs').textContent = data.logs || '';
    document.getElementById('copiado').textContent = '';
    resultado.classList.remove('oculto');
  } catch (e) {
    errorBox.textContent = 'Error de conexión con el armador local: ' + e;
    errorBox.classList.remove('oculto');
  } finally {
    btn.disabled = false;
    btn.textContent = 'Armar oferta';
  }
}

async function copiarTexto() {
  const area = document.getElementById('textoResultado');
  try {
    await navigator.clipboard.writeText(area.value);
    document.getElementById('copiado').textContent = '¡Copiado!';
  } catch (e) {
    area.select();
    document.execCommand('copy');
    document.getElementById('copiado').textContent = '¡Copiado!';
  }
}
</script>
</body>
</html>
"""


class ManejadorLocal(BaseHTTPRequestHandler):
    def log_message(self, formato, *args):
        pass  # consola limpia; solo se muestran errores propios si hacen falta

    def _enviar(self, codigo, contenido, tipo):
        if isinstance(contenido, str):
            contenido = contenido.encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(contenido)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(contenido)

    def do_GET(self):
        ruta = unquote(self.path.split("?", 1)[0])
        if ruta in ("/", "/index.html"):
            self._enviar(200, PAGINA_HTML, "text/html; charset=utf-8")
            return
        if ruta.startswith("/salida/"):
            nombre = ruta[len("/salida/"):]
            if not nombre or Path(nombre).name != nombre or "/" in nombre or "\\" in nombre:
                self._enviar(404, "No encontrado", "text/plain; charset=utf-8")
                return
            archivo = SALIDA_DIR / nombre
            if not archivo.is_file():
                self._enviar(404, "No encontrado", "text/plain; charset=utf-8")
                return
            tipo = "image/jpeg" if archivo.suffix.lower() in (".jpg", ".jpeg") else "application/octet-stream"
            self._enviar(200, archivo.read_bytes(), tipo)
            return
        self._enviar(404, "No encontrado", "text/plain; charset=utf-8")

    def do_POST(self):
        if self.path.split("?", 1)[0] != "/api/armar":
            self._enviar(404, "No encontrado", "text/plain; charset=utf-8")
            return
        try:
            largo = int(self.headers.get("Content-Length", "0"))
            if largo <= 0 or largo > 300_000:
                self._enviar(400, json.dumps({"ok": False, "error": "Mensaje vacío o demasiado largo."}),
                             "application/json; charset=utf-8")
                return
            datos = json.loads(self.rfile.read(largo).decode("utf-8"))
            texto = datos.get("texto", "")
        except Exception as e:
            self._enviar(400, json.dumps({"ok": False, "error": f"Datos inválidos: {e}"}),
                         "application/json; charset=utf-8")
            return
        try:
            resultado = armar_oferta(texto)
        except Exception as e:
            resultado = {"ok": False, "error": f"Error inesperado: {type(e).__name__}: {e}"}
        self._enviar(200, json.dumps(resultado, ensure_ascii=False),
                     "application/json; charset=utf-8")


def modo_web(args):
    servidor = None
    puerto = args.puerto
    for intento in range(8):
        try:
            servidor = HTTPServer(("127.0.0.1", puerto), ManejadorLocal)
            break
        except OSError:
            puerto += 1
    if servidor is None:
        print("No se pudo abrir un puerto local para el armador.")
        return 1
    url = f"http://127.0.0.1:{puerto}/"
    print("Armador de ofertas local listo en:", url)
    print("Deja esta ventana abierta mientras lo usas. Para cerrarlo: Ctrl+C.")
    if not args.no_abrir:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print()
        print("Armador cerrado.")
    finally:
        servidor.server_close()
    return 0


def main():
    parser = argparse.ArgumentParser(description="Arma una oferta lista para copiar y pegar sin usar el bot.")
    parser.add_argument("--consola", action="store_true", help="Modo terminal (sin abrir navegador)")
    parser.add_argument("--texto", help="Mensaje de la oferta como argumento")
    parser.add_argument("--archivo", help="Archivo de texto con el mensaje de la oferta")
    parser.add_argument("--puerto", type=int, default=8765, help="Puerto local para el modo página (por defecto 8765)")
    parser.add_argument("--no-abrir", action="store_true", help="No abrir el navegador automáticamente")
    args = parser.parse_args()

    if args.consola or args.texto or args.archivo:
        return modo_consola(args)
    return modo_web(args)


if __name__ == "__main__":
    sys.exit(main())
