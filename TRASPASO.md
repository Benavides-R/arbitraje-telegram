# Traspaso — estado del bot (01-dic-2026)

Documento para continuar el trabajo en otro equipo/IA. Resume qué quedó
desplegado, qué reglas rigen hoy, qué se midió con datos reales y qué falta
decidir. **No sustituye al código**: si algo aquí no coincide con
`config.py` / `revisar_canales.py`, manda el código.

Último cambio de código: 1-dic-2026 (reenvío manual sin bloqueo de
duplicados y extracción de links meli.la/social; además, segundo producto en
el mensaje y canal `Republicadescuentos`, ver §8.2 y §12). Antes, `cf30ea89` (30-nov-2026) y el
arreglo del `NameError` de Prime (§11). Después de cada cambio el bot sigue
agregando commits de estado con los datos de `data/` en cada corrida (para
ver el último: `git log --oneline -1`).

---

## 0. Plan en curso (30-nov-2026): Éxito entra por flujo MANUAL

Esta sección es lo que hay que leer primero si se retoma el trabajo en otra
máquina o con otra IA. Lo demás del documento sigue vigente.

### 0.1 Hecho en esta sesión (27–30 nov 2026)

| Commit | Qué cambió |
|---|---|
| `ccfe6d3` | Títulos de Clubgratis: "Agrega 3 al carrito", "Agregas 2 unidades", "3 unidades" y "40.27 con bancolblack" ya no se toman como nombre del producto (se ignoran como líneas de etiqueta). |
| `cf30ea89` | Las ofertas **manuales** del admin ya no se bloquean por duplicado: ni en `preparar_oferta` (ASIN publicado <24 h) ni en el botón "Publicar" de `aprobaciones.py` (<12 h). El escaneo automático sigue bloqueando igual. |
| `9dd31654` (previo) | Links `meli.la` de ElPromoHunter que caen en `/social/`: se saca el producto real del primer polycard, se usa su `og:image` como respaldo y se conserva el `MCO` exacto de `pdp_filters`. Precio tachado de MELI sin colchón. |
| `a2409372`+ | **Éxito pasa a flujo manual** (ver 0.2). Logo de Éxito en la pastilla de la foto. Precio de Éxito exacto, sin colchón del 3.7 %. |
| (2-dic-2026) | **Éxito ya se importa a Oferta Radar**: `tienda: exito`, `EXITO:<id>`, sin `amazonUrl` y sin Prime. Ver 0.5. |
| (10-dic-2026) | **Foto y nombre de Éxito automáticos** desde el catálogo VTEX (la ficha sigue con 403). El dueño ya solo manda el link de Clickam. Ver 0.2. |
| (10-dic-2026) | **Foto de MELI automática** pidiendo la ficha con UA de bot de vista previa; se acaban los "Sin imagen" en ofertas de MercadoLibre. Ver 8.3. |

### 0.2 Cómo funciona ahora Éxito (foto y nombre automáticos; link de Clickam a mano)

Clickam **no se puede automatizar**: su API y el panel están detrás de
Cloudflare y bloquean a los servidores de GitHub Actions (403 "Un momento…",
sin `cf_clearance`) incluso con Chrome real + xvfb. Se probó 3 veces en
Actions (`46504276176`, `46504744699`, `46506280998`) y siempre falló, así
que se borró el código de Clickam (`clickam.py`, `probar_clickam.py` y su
workflow, commit `2c4b4d1c`). Los secrets `CLICKAM_USER` / `CLICKAM_PASS`
quedaron creados pero **sin uso**.

La ficha `www.exito.com` sigue dando 403 al bot (Cloudflare), pero **la foto
y el nombre ya no dependen de ella**: el catálogo público que alimenta esa
misma ficha vive en el dominio de VTEX
(`exitocol.vtexcommercestable.com.br/api/catalog_system/pub/products/search`),
no está detrás del WAF y sí responde desde el servidor. Se consulta por el ID
del producto que ya viene en el link (`-<id>/p`) y devuelve el nombre oficial
y la foto del CDN `vteximg.com.br`. Ver `datos_producto_exito()` en
`procesar_oferta.py`.

Flujo actual:

1. La oferta de Éxito que llega por un canal (hoy solo Clubgratis, vía
   `btz.es`, que sí resuelve a `exito.com` desde el servidor) **no se
   descarta**: `limpiar_link_tienda` deja
   `https://www.exito.com/<slug>-<id>/p`, se toma el título del mensaje (o el
   nombre oficial del catálogo como respaldo) y el precio del texto.
2. El bot saca **solo** la foto oficial del catálogo y arma la imagen con el
   logo de Éxito. Va al chat interno con un encabezado especial: **"ya tengo
   la foto oficial; solo responde con tu link de afiliado"**.
3. El dueño responde al mensaje con su **link de Clickam**
   (`exito.com/...utm_campaign=…`). El bot reemplaza el link del producto por
   el suyo y **publica sola en esa misma corrida** (no hace falta tocar
   Publicar). Si manda el link en el pie de una foto, también sirve (y esa
   foto reemplaza a la del catálogo). Excepción: si el título está en la
   **lista negra** (ropa interior/lencería), no se publica sola ni aunque esté
   completa; hay que tocar Publicar a propósito.
4. Si el catálogo no responde o el producto no aparece, la oferta **igual va
   al interno** y el dueño puede mandar la foto a mano, como antes. Ese es el
   respaldo: la automatización nunca deja la oferta botada.
5. Si toca "Publicar" antes de tener foto + link, el bot avisa qué falta y
   la deja en la cola. Si manda un link que no es de Éxito, avisa y no lo
   guarda.

Puntos del código: `config.py` (`TIENDAS["exito.com"]`,
`TIENDAS_SIEMPRE_MANUAL`), `procesar_oferta.py` (`datos_producto_exito`),
`revisar_canales.py` (`_limpiar_link_exito`, `_id_producto_exito` clave
`EXITO:<id>`, `_titulo_desde_slug`, `exito_manual` en el prep) y
`aprobaciones.py` (`enviar_para_revision(..., exito_manual=True)`,
`_exito_falta`, `_exito_publicar`, ramas de foto y de link en
`revisar_actividad_admin`).

### 0.3 Reglas del link de Clickam (para el dueño)

- El link de afiliado **no usa tag**: la identidad va en los UTM
  (`utm_source=clickam`, `utm_medium=referral`,
  `utm_campaign=<nombre><idUsuario>/<idLink>`).
- El número final (`/3490668`, `/3490660`…) **es un ID por link** que asigna
  el panel de Clickam. No se puede inventar ni copiar de otra persona.
- Los links viejos del dueño quedaron muertos cuando recreó la cuenta
  (con Google no podía poner contraseña); hay que generar links nuevos.
- Links de Éxito que llegan por canales traen la campaña de **otra** persona
  (`bryan alexander82880/3347733`, `jorge102903/…`). Al limpiar el link se
  quita esa query completa: nunca se publica la comisión ajena.

### 0.4 Qué canales mandan Éxito hoy

- **Clubgratis**: sí, vía acortador `btz.es` ("Comprar en exito
  https://btz.es/..."). En las últimas ~230 publicaciones había 3 de Éxito:
  volumen bajo (unos pocos por semana).
- **ReviuDescuentos y ofertU**: ya no. Sus links `joylink.io` resuelven a
  Amazon (probados 6). El comentario viejo de `config.py` que decía
  "éxito u Olímpica" quedó desactualizado.
- Las ofertas **manuales** del admin también funcionan (link pegado al bot).

### 0.5 Precio y logo de Éxito

- Precio **exacto** en COP, sin el colchón del 3.7 % ni redondeo (igual que
  MercadoLibre: es una tienda colombiana, no hay conversión de moneda). Ver
  `_precio_exacto()` en `revisar_canales.py`.
- Logo de Éxito (`assets/tiendas/exito.png`) en la pastilla blanca de arriba a
  la derecha, como Amazon y MercadoLibre. Desde el 11-dic-2026 el asset es el
  wordmark horizontal "éxito" con el punto rojo sobre fondo transparente (el
  mismo criterio de `amazon.png` y `mercadolibre.png`), no el círculo
  amarillo: así la pastilla sale alargada y del tamaño de las otras dos. El
  texto va en minúscula porque así es el logo oficial.
- Si el mensaje del canal no trae precio, la oferta **igual va al interno**
  para completarlo (`precio: $X`) antes de responder con el link.
- **Oferta Radar**: desde el 2-dic-2026 Éxito **sí se envía** al sitio. El
  import ya acepta `tienda: "exito"`, guarda el link de afiliado intacto y
  deduplica con `EXITO:<id>`. `oferta_radar.py` detecta el host, deja
  `amazonUrl` vacío y fuerza `isPrime: false`. Con la foto automática del
  catálogo la oferta ya lleva `url_imagen`, así que también se puede importar
  al sitio; solo si el catálogo falla y el dueño sube la foto a mano quedaría
  sin URL pública para Radar.

### 0.7 Pendientes de la auditoría de 20 corridas (sin implementar)

Números reales del 28-nov (07:00–16:30 UTC): 20/20 corridas OK, 128
preparadas, 108 auto (84 %), 20 a revisión, Radar 108/108, Facebook 108/108,
máximo 12.6 min.

1. **Reintentar links**: 48 descartes por link no resuelto (30 `meli.la`,
   11 genéricos, 7 Amazon). 5 de 6 probados resolvieron al reintentar →
   fallo transitorio. Tocar `resolver_link_final` y `_resolver_acortador_meli`
   (2–3 intentos, `domcontentloaded` en vez de `networkidle`).
2. **Lista negra sin cola**: 57 de los 91 pendientes son lista negra; se
   pueden descartar de una sin mandarlos a revisión.
3. **MELI sin foto no debe consumir cupo**: en una corrida DescuentosTech
   gastó 4/4 cupos en MELI que igual iban a revisión.
4. **Cupo de `ofertU` ocioso**: no publica desde el 24-nov 15:09; reasignar
   mientras esté seco.

### 0.8 Reglas para quien continúe

- `git pull --rebase --autostash` antes de tocar nada (el bot commitea
  estado en cada corrida).
- Subir **solo código**; nunca `data/`.
- Push solo con aprobación explícita del dueño; verificar con
  `git ls-remote origin refs/heads/main` (PowerShell devuelve exit 1 aunque
  el push haya funcionado).
- Timeout del job: 60 min. Caché de pip/Playwright activa.
- Nunca ropa interior/lencería de dama.
- Fotos: de la página/CDN del producto, **no** la del mensaje de origen.
- Corridas en orden (viejo → nuevo), sin recortar la ventana.

---

## 1. Regla de publicación vigente (cambio importante)

Antes: **lista blanca**. Una oferta solo se auto-publicaba si el título
contenía alguna de las 211 palabras de `PALABRAS_AUTO_PERMITIDAS`.
Ese era el cuello de botella: ofertas buenas con foto, título y precio se
quedaban esperando aprobación manual solo por no traer la palabra exacta.

Ahora: **solo lista negra**. `config.py` → `USAR_LISTA_BLANCA = False`.
Todo lo que esté completo se auto-publica **salvo** lo que caiga en
`PALABRAS_NO_AUTO` (150 entradas).

La lista blanca histórica **no se borró**: sigue en `config.py` (marcada
como histórica, ya solo se consulta si `USAR_LISTA_BLANCA = True`) y está
copiada palabra por palabra en `LISTA_BLANCA_HISTORICA.md`, con los pasos
para revertir.

### Qué sigue frenando una oferta (no es la lista negra)
1. `requiere_casillero` — bloqueo duro en `finalizar_oferta`, no es una
   palabra de la lista.
2. Tiendas pausadas: `TIENDAS_IGNORADAS` / `TIENDAS_SIEMPRE_MANUAL`
   (MercadoLibre, Temu, AliExpress).
3. Sin imagen.
4. Antigüedad mayor a `MAX_ANTIGUEDAD_OFERTA_HORAS` (6 h).
5. Duplicado por ASIN dentro de `HORAS_BLOQUEO_DUPLICADO` (24 h).
6. Topes de la corrida: `MAX_OFERTAS_POR_CORRIDA = 31` y
   `CUOTA_POR_CANAL` (ElPromoHunter 15, ReviuDescuentos 12, Clubgratis 8).
7. **Amazon Japón** (`amazon.co.jp`): nunca se auto-publica, siempre va al
   interno (ver abajo).

### Amazon JP: no se pasa a amazon.com (resuelto el 22-nov-2026)
Antes, cualquier link de Amazon que no fuera de EE.UU. se verificaba en
`amazon.com` y, si el ASIN no existía, se descartaba (o se reescribía a
`amazon.com`). Con Japón eso no servía: el producto no está en el catálogo
de EE.UU. y se perdía.

Ahora, por decisión del dueño (hoy no le interesa JP):

- Se detecta por **sufijo de host**: `_es_amazon_jp()` → `host.endswith(
  "amazon.co.jp")`, así cubre `www.` y cualquier subdominio.
- El link se deja **en su propia tienda**, limpio:
  `https://www.amazon.co.jp/dp/ASIN` (con `smid` si venía). No se consulta
  `_asin_existe_en_amazon_com` para JP.
- Los **links cortos** que resuelven a JP también conservan la tienda JP
  (`host_destino` en `_limpiar_link_amazon_corto`).
- `preparar_oferta` pone `"revision_manual": True` y `finalizar_oferta`
  salta la auto-publicación y la manda al interno con el motivo
  **"Amazon JP — revisión manual"** (usa `enviar_para_revision`, el mismo
  camino de siempre; no hay ruta nueva).
- `amazon.ca` / `amazon.co.uk` siguen como antes (se verifican en
  `amazon.com`).

Prueba en seco: `pruebas_jp.py` (0 fallos) — JP conserva tienda y no
consulta amazon.com, US intacto, `amazon.ca` mantiene su comportamiento,
link corto JP conserva JP, y JP no publica ni marca el ASIN.

### Regla de oro que NO se debe romper
El ASIN se marca como publicado **solo cuando la oferta se publicó de
verdad** (`aprobaciones.py`). Nunca al aprobarla ni al prepararla. Mandar a
revisión (incluido Amazon JP) **no** marca nada.

---

## 2. Verificación hecha con datos reales (no estimaciones)

Sobre las 99 ofertas que estaban en `data/pendientes_revision.json`:

| Resultado con la regla nueva | Cantidad |
|---|---|
| Se auto-publicarían | **63** |
| Siguen bloqueadas por lista negra | 14 |
| Requieren casillero | 9 |
| Sin imagen | 13 |
| Otros motivos | 0 |

Además: `pruebas_seco.py` 30/30 OK, y un control de 30 títulos
(`spot_negra.py`) con solo un falso positivo aceptado (`americana`).

Los pendientes actuales **no se re-evalúan solos**: se van con la poda
(6 h con cupón / 24 h sin cupón). Las ofertas nuevas entran ya con la
regla nueva.

---

## 3. Detalles del match de la lista negra (para no romperlo)

El match es **substring** sobre el título normalizado (sin tildes,
minúsculas). Por eso:

- **No se pueden usar** estas palabras: `mono` (está dentro de "monitor"),
  `top` (dentro de "laptop"/"desktop"), `cartera` (en Colombia = billetera,
  ya permitida).
- `body` y `sosten` se buscan como **palabra completa** (`_RE_BODY_LENCERIA`,
  `_RE_SOSTEN`), porque como substring atrapaban "Crossbody" y "sostenible".
- `moldeador` a secas se descartó: atrapaba secadores y planchas de pelo.
  Solo se usan `moldeador corporal`, `moldeador de cuerpo`,
  `moldeadora corporal` (más `faja`).
- Se agregaron `usada` / `usadas` / `usados` / `reacondicionada`: con
  `usado` solo, los avisos en femenino se colaban.
- **Cocina y mesa (21-nov-2026)**: `plato`, `cuchara`, `cucharon`,
  `tenedor`, `cubiertos`, `vajilla`, `cuberteria`, `utensilio`,
  `escurridor`, `vaso`, `mantel`, `servilleta` y las 6 variantes de tazas.
  Se usó `cubiertos` (plural) y no `cubierto`, porque "cubierto" está dentro
  de "cubierta de celular".
- **Fuera de la lista a propósito**: `sarten`, `cuchillo` y `tabla de picar`
  se agregaron y el dueño los mandó a quitar el mismo día (22-nov-2026):
  los quiere seguir viendo. No volver a meterlos sin que lo pida.
- **Navidad (22-nov-2026)**: `navidad`, `navidena`, `navideno`. Van sin
  tilde porque el título se normaliza con `_sin_tildes` antes de comparar:
  `navidena` atrapa "navideña" y `navideno` atrapa "navideño". `navidad`
  cubre "árbol de navidad", "luces de navidad", "esfera navideña" cae por
  `navidena`.
- **"taza" sola NO se bloquea**: rompía "cafetera de goteo 12 tazas". Solo
  se bloquea con material (`taza/tazas de ceramica`, `de porcelana`) o en
  juego (`juego/set de tazas`).
- **Pestañas (21-nov-2026)**: `pestana`, `pestanina`, `rimel`,
  `mascara de pestanas`, `mascara para pestanas`, `pegante de pestanas`.
  `pestana` también atrapa bisagras ("pestaña de puerta"): se aceptó.

### Duplicados: solo por ASIN (decisión cerrada)
El bloqueo de repetidos es **únicamente por ASIN** durante 24 h. Se
descartó a propósito una segunda llave por título/marca: el usuario pidió
"solo ASIN" y preferir bloquear más productos por lista negra. Consecuencia
conocida: el mismo producto publicado por otro vendedor llega con ASIN
distinto y sí se vuelve a publicar (visto con PUMA `B0D7CRQJN5` vs
`B0FHB9YK3P` y Under Armour `B0CJW9YTZB` vs `B0874W4WS5`).

---

## 4. Ritmo de publicación (lo que no hay que tocar)

- Facebook: `FACEBOOK_SEGUNDOS_ENTRE_POSTS = 60` (1 por minuto), 20-40
  ofertas/hora. Es lo que evita que Facebook limite la página.
- Canal gratis: `RETRASO_GRATIS_SEGUNDOS = 15 min`, pero con
  `CANAL_DESTINO_VIP = None` **no aplica**: publica al instante y cuenta
  como publicado.
- Orden: Telegram primero, Facebook después (en fila).
- `concurrency: revisar-canales` con `cancel-in-progress: false`: dos
  corridas nunca se enciman, se encolan.

---

## 5. Por qué las ofertas salen con retraso (análisis)

Caso real reportado: una oferta del canal Reviu salió a la 1:00 y se
publicó a las 4:00 (≈3 h).

Tres causas, en orden de peso:

1. **Revisión manual (la principal, ya resuelta).** La oferta entraba a
   `pendientes_revision.json` y esperaba aprobación humana. Con la regla
   nueva eso deja de pasar para todo lo que no esté en lista negra.
2. **El disparador corre ~1 vez por hora.** Evidencia: los commits
   `Actualiza estado` salen a las 02:19, 03:21, 04:20, 05:16, 06:21,
   07:07, 08:05, 09:05, 10:04, 11:00, 12:00. Ahí se van hasta 60 min.
   El disparo es **externo** (cron-job.org llamando a `workflow_dispatch`);
   el `schedule` nativo de GitHub está comentado a propósito en
   `.github/workflows/revisar.yml`.
3. **Cola secuencial de publicación**: Telegram primero y Facebook a 1 por
   minuto; 31 ofertas ≈ 30 min de cola.

### Telegram NO es el cuello de botella
Los errores viejos (`Too many messages had to be ignored`,
`Server sent a very old message`) no los causaba el intervalo: los causaba
Telethon procesando **en vivo** todo lo que publican los canales de fondo
(la cuenta es miembro de todos). Eso está apagado con
`receive_updates=False` en la construcción del `TelegramClient`.

- Leer: 1 sola petición por canal por corrida (`iter_messages(limit=50)`).
- Publicar: 20-40 mensajes/hora en el propio canal está dentro de lo normal.
- Si Telegram frena, Telethon duerme solo (FloodWait hasta 60 s) y sigue.
- **Una falla de Telegram ya no tumba la corrida** (23-nov-2026): la lectura
  de cada canal pasa por `_leer_mensajes_canal()` con
  `INTENTOS_LECTURA_CANAL = 3` y esperas de 20 s y 40 s. Si aun así falla
  (p. ej. `ValueError: Request was unsuccessful 6 time(s)`), se salta **solo
  ese canal** y su estado no avanza, así que esos mensajes se retoman en la
  próxima corrida; las ofertas ya preparadas de los otros canales y la
  fase 2 de publicación siguen normales.

### Lo que sí cuesta y crece con más corridas: Amazon
`data/estadisticas.json` → `imagenes_origen`: api_creators 1079, captcha
5400, html 2620, navegador 587, asin 536, navegador_tras_captcha 100,
fallo 150. `tiempo_navegador`: 19.335 s en 5.808 intentos ≈ **3,3 s por
intento**. Ahí está el tiempo real de cada corrida.

### Recomendación
Poner el disparador externo en **20 minutos** (no 15): baja el retraso de
~60 a ~20 min y deja margen para que una corrida lenta no se encime.
Cómo verificarlo sin adivinar: en Actions, comparar la **duración de la
corrida** contra el intervalo. Si dura menos, sobra margen; si dura más,
subir a 30 min.

---

## 6. Pendientes de decisión (nada de esto está implementado)

1. **Joyería y maquillaje**: hoy pasarían (la base de maquillaje también,
   aunque las pestañas y el rímel ya se bloquean). ¿Se agregan a la lista
   negra?
2. ~~**Navidad**~~: **resuelto el 22-nov-2026**, ya está bloqueada
   (`navidad`, `navidena`, `navideno`).
3. **Los 9 de casillero**: ¿publicar con una etiqueta que avise, o seguir
   frenándolos?
4. **Contador de descartes**: hoy los `[SKIP]` solo van a stdout y se
   pierden. Candidato: `data/estadisticas.json`.
5. **Línea "Prueba de Prime"**: commits ajenos `679e8d3` + `0d0f3ac`
   (enlace `/prime` con el tag, solo con insignia PRIME, bajo "Ver
   oferta", con aviso de renovación automática). Aceptada sin revisar a
   fondo.
6. **Pinterest**: opción C (pin vertical 1000x1500 + texto por Telegram)
   recomendada, y opción A (API oficial) en paralelo. Sin respuesta.
7. **Link corto / tag**: `amzn.eu` está excluido del acortador; el tag
   `benatechs00-20` está atado a `"amazon."` y no atribuye en
   `amazon.ca/.co.uk`. `amazon.co.jp` ya no importa: desde el 22-nov-2026
   no se pasa a amazon.com y siempre va al interno para revisión manual
   (ver §1). Sin resolver lo de `.ca/.co.uk` y `amzn.eu`.
8. **Los 99 pendientes**: si se quieren publicar ya, hay que volver a
   pasarlos por la regla nueva (no se re-evalúan solos).

---

## 7. Riesgos aceptados al ampliar la lista negra

- `americana` bloquea "nevera americana" (y "chaqueta americana"). Si
  molesta, cambiarla por `chaqueta americana` / `traje americano`.
- `push up` (fitness), `clutch` (autos), `plataforma`, `sueter`.
- Palabras que también existen fuera de cocina/maquillaje: `plato` (plato
  de ducha), `vaso`, `pestana` (pestaña de puerta), `mantel`.
  En títulos de ofertas casi no aparecen así; si molestan, se quitan de
  `PALABRAS_NO_AUTO` sin tocar nada más.

---

## 8. Qué NO se debe tocar sin autorización

Tags de afiliado, lógica base de bloqueo de duplicados, imágenes/logo
(las **posiciones** de la imagen y el logo de Benatechs no se mueven; el
color y la letra del badge sí se pueden ajustar siguiendo el punto 10),
ritmo de Facebook (`FACEBOOK_SEGUNDOS_ENTRE_POSTS`), auto-publicación,
Oferta Radar, selección de ofertas, `MAX_OFERTAS_POR_CORRIDA`,
`CUOTA_POR_CANAL`, Supabase, `concurrency` y la frecuencia del cron (salvo
la recomendación del punto 5).

Los secrets `CREATORS_CREDENTIAL_ID` / `CREATORS_CREDENTIAL_SECRET`
**funcionan**: la Creators API sí responde, no borrarlos.

---

## 8.1 Bridge a Oferta Radar (Amazon y MercadoLibre)

`oferta_radar.py` envía la oferta a `POST /api/offers/import` **después** de
publicarla en Telegram/Facebook. Con `USAR_BRIDGE_OFERTA_RADAR = False`, la web
se crea en paralelo y el link que ve la gente sigue siendo el de la tienda.

- **Amazon**: se limpia la URL, se extrae el ASIN y se mantiene el tag de
  afiliado (`AMAZON_TAG`).
- **MercadoLibre**: se envía `tienda: "mercadolibre"`, `marketplaceId`/`externalId`
  con el `MCO…` (de `/p/MCO…`, `/MCO-…` o `item_id=`), `amazonUrl` vacío,
  `currency: "COP"` y el enlace de afiliado **tal cual** (no se toca
  `matt_tool`). No se envía Prime.
- Si el mensaje de MercadoLibre viene en otra moneda, se descarta sin encolar.
- Si falla la red o el sitio responde 5xx, la oferta se guarda en
  `data/oferta_radar_pendientes.json` y se reintenta en la siguiente corrida.

Pruebas (sin red ni claves):

```bash
python -m unittest test_oferta_radar.py
```

---

## 8.2 Links `meli.la` de PromoHunter y envíos manuales (30-nov-2026)

### MercadoLibre: links cortos que caen en `/social/`

ElPromoHunter comparte MercadoLibre con links `meli.la/...`. Esos links ya no
redirigen a la ficha del producto: caen en
`https://www.mercadolibre.com.co/social/<perfil>?ref=...`, la página de perfil
del afiliado. Antes el scraper los descartaba como "perfil/vitrina" y las
ofertas de MercadoLibre de ese canal se perdían.

Ahora `_producto_desde_social_meli()` (en `revisar_canales.py`) abre esa
página, lee el JSON `__NORDIC_RENDERING_CTX__` y saca el primer polycard, que
es el producto compartido (el `ref` del link es el que lo selecciona). De ahí
salen la URL real y la imagen `og:image`. La imagen se guarda en
`_IMAGEN_SOCIAL_MELI` y se usa como respaldo si la ficha del producto responde
con captcha. El link se limpia y se le agrega el afiliado propio como siempre.

Esto **no es exclusivo de PromoHunter**: sirve para cualquier canal que use el
mismo patrón `meli.la`/`mercadol.ink` → `/social/`. Los links directos
(`/p/MCO...`, `/MCO-...`, `/up/MCOU...`) ya funcionaban y siguen igual.

También se ajustó `_RE_MCO_QUERY` en `oferta_radar.py` para reconocer
`pdp_filters=item_id%3AMCO...`, y `extraer_precio_original()` para que el
precio tachado de MercadoLibre salga exacto (sin el colchón del 3.7% de
Amazon).

### 8.3 MercadoLibre: foto automática con UA de bot de vista previa (10-dic-2026)

La ficha de MELI redirige a `/gz/account-verification` cuando la piden
navegadores que vienen de servidores, así que varias ofertas llegaban al
interno con "📸 Sin imagen". Pero MELI sí entrega su página pública (con el
`og:image` del producto) cuando la petición llega con el UA de un bot de
vista previa: el mismo que usan Telegram/Twitter para armar las tarjetas de
link. El `og:image` es la foto oficial del producto, la misma de la ficha.

`_imagen_og_meli()` en `procesar_oferta.py` pide la ficha con
`User-Agent: TelegramBot (like TwitterBot)` y acepta solo fotos del CDN de
productos (contiene `mlstatic.com` y `/D_...`), para no publicar logos ni
banners del frontend de MELI. `extraer_imagen_producto()` lo intenta antes
del HTML normal en cualquier link de MELI (`mercadolibre.*`, `meli.la`,
`mercadol.ink`). Si MELI responde el muro de verificación o una página sin
foto real (p. ej. `/up/MCOU...` con logo), se descarta y sigue el camino
anterior: HTML con navegador y respaldo `_IMAGEN_SOCIAL_MELI`.

### Envíos manuales del admin

Los mensajes nuevos del admin con una URL (`Manual:<message_id>`) ya no pasan
por el bloqueo de duplicados de `HORAS_BLOQUEO_DUPLICADO` (24 h). Así se puede
volver a publicar el mismo producto con otro cupón o precio aunque haya salido
hace minutos. El bloqueo sigue aplicando a los canales automáticos.

El bypass está en dos puntos:

- `preparar_oferta()`: omite el chequeo de `ultimos_publicados_asin` si el
  `oferta_id` empieza por `Manual:`.
- `revisar_actividad_admin()`: al aprobar con botón una oferta `Manual:`, no
  llama a `asin_publicado_func`.

La oferta manual **sí se marca** como publicada al salir, para que los canales
automáticos no la repitan de inmediato.

---

## 9. Cómo comprobar que no se rompió

Los scripts de prueba viven **fuera del repo**, en
`C:\Users\CUENTA\AppData\Local\Temp\opencode\`:

- `pruebas_seco.py` — 30 pruebas en seco (deben ser 30/30).
- `verif_negra.py` — evalúa los pendientes reales contra las listas.
- `spot_negra.py` — 30 títulos de control (pasar / bloquear).
- `chk_md.py` — confirma que el bloque Python de
  `LISTA_BLANCA_HISTORICA.md` es idéntico a
  `config.PALABRAS_AUTO_PERMITIDAS`.
- `gen_whitelist_md.py` — regenera el `.md` desde `config.py`.

Para importar `revisar_canales` en un script hace falta stubear `requests`
en `sys.modules` y definir `TELEGRAM_API_ID=1`, `TELEGRAM_API_HASH=x`,
`TELEGRAM_SESSION=x`, `TELEGRAM_BOT_TOKEN=x`.

---

## 10. Imagen publicada: diseño y fuentes (21-nov-2026)

Todo vive en `procesar_oferta.py`. El bloque de dibujo va desde
`_COLORES_TIENDA` hasta `_dibujar_redes_sociales` (justo antes de
`aplicar_logo_a_bytes`) y se pinta sobre la imagen ya normalizada a
`TAMANO_ESTANDAR = 1100`.

**Posiciones (no se cambian sin pedirlo)**

| Zona | Qué va |
|---|---|
| arriba izquierda | badge del precio |
| arriba derecha | logo de la tienda en una pastilla |
| abajo izquierda | líneas de redes (`REDES_SOCIALES_LINEAS`) |
| abajo derecha | logo de Benatechs (`LOGO_PATH`) |

**Color del badge según el precio** (`_precio_en_cop` + `_colores_precio`)

| Precio | Relleno | Borde |
|---|---|---|
| menos de $30.000 | verde hoja `(22,128,61)` | `(134,239,172)` |
| menos de $50.000 | verde esmeralda `(6,120,86)` | `(52,211,153)` |
| menos de $100.000 | naranja `(194,65,12)` | `(251,191,36)` |
| menos de $200.000 | vino `(139,30,30)` | `(248,113,113)` |
| $200.000 o más | índigo `(49,46,129)` | dorado `(250,204,21)` |
| el texto no dice "COP" | negro `(15,15,15)` | naranja `(255,176,32)` |

Son **5 tramos** desde el 22-nov-2026 (antes eran 3). Los cinco rellenos
dan al menos 5:1 de contraste con la letra blanca, así que el precio se lee
sobre cualquier foto.

`_precio_en_cop` devuelve `None` cuando el texto no trae "COP": ahí queda
el color neutro, **nunca se inventa un rango**. Entiende `$45.900 COP`,
`$45,900 COP` y `~$45.900 COP`.

**Anillo de la tienda** (`_COLORES_TIENDA`): Amazon naranja
`(255,153,0)`; MercadoLibre azul `(52,131,250)`.

**Letras**: `assets/fuentes/ArchivoBlack-Regular.ttf` para el precio y
`assets/fuentes/Poppins-SemiBold.ttf` para las redes (también está
`Poppins-Bold.ttf`). Las elige `_cargar_fuente(tamano, estilo="precio"` o
`"redes")`, con respaldo a DejaVu/Liberation y, de última, a la letra por
defecto de Pillow: si falta el `.ttf`, la imagen sale igual.

**Helpers nuevos, reutilizables**: `_oscurecer`, `_degradado_vertical`,
`_pastilla` (pastilla con degradado, borde y esquinas redondeadas) y
`_pegar_con_sombra` (sombra difusa detrás). El precio usa Archivo Black a
`0.062 × ancho`; las redes, Poppins a `0.030 × ancho` con contorno negro y
sombra suave (antes eran 8 copias del texto para simular el borde).

**Cómo ver la imagen sin publicar nada**: `probar_imagen.py`, fuera del
repo en `C:\Users\CUENTA\AppData\Local\Temp\opencode\`; genera 6 muestras
(una por cada tramo de precio + sin COP) en `...\opencode\muestras\` y
verifica los cortes y el contraste con la letra blanca. Hay que stubear
`requests` antes de importar `procesar_oferta` (en este equipo no está
instalado).

---

## 11. Caída de la noche del 30-nov al 1-dic-2026 (arreglada)

**Qué pasó.** 13 corridas seguidas (runs 2741 a 2753, entre 02:30 y 08:30
UTC) fallaron en el paso `python -u revisar_canales.py`, a los 8-11
segundos. Las de antes y después salieron en verde; no hubo ningún commit
de código entre la buena y la mala.

**La causa fue una sola línea.** Al sumar Éxito a la familia MercadoLibre,
la variable `es_meli` se renombró a `es_cop_exacto` en
`extraer_precio_original`, pero quedó un `es_meli` viejo en
`reescribir_texto` (rama del enlace de prueba de Prime). Python no lo
detecta al leer el archivo, solo al ejecutar esa rama:

```
NameError: name 'es_meli' is not defined
```

**Por qué era intermitente.** El `es_meli` estaba a la derecha de un `and`:

```python
if (insignia de Prime) and not es_meli:
    ...  # enlace "Prueba gratis de Prime"
```

Python solo evalúa el lado derecho si la oferta **trae insignia de
Prime**. Por eso las corridas 2740, 2754 y 2755 pasaron: ninguna topó una
oferta Prime en ese momento.

**Arreglo.** `and not es_meli` → `and not es_cop_exacto`, con comentario
de por qué (el enlace de Prime es exclusivo de Amazon). Además se renombró
la variable local que quedaba con el nombre viejo, para que nadie se
confunda después.

**No se perdió nada.** Las corridas malas sí alcanzaron a guardar el
estado (`estadisticas.json` subió de 7566 a 7610 `api_creators`), así que
solo se perdió la publicación de esa franja, no los datos.

**Cómo comprobarlo.** `probar_prime.py`, fuera del repo en
`C:\Users\CUENTA\AppData\Local\Temp\opencode\` (mismo stub de `requests`).
Cubre los cuatro casos: Amazon con Prime (era el que tumbaba la corrida),
MercadoLibre con la misma insignia, Éxito con la misma insignia y Amazon
sin insignia. Debe imprimir `TODO OK`.

**Chequeo de nombres viejos.** `chk_nombres.py`, también fuera del repo:
recorre el árbol de sintaxis de los 15 `.py` y avisa de cualquier nombre
usado y no definido (el mismo tipo de bug). Hoy da 0 problemas.

---

## 12. Segundo producto en el mensaje + canal Republicadescuentos (1-dic-2026)

Dos cambios de esta sesión: una **segunda línea con otro link** para cuando
un cupón exige comprar más de un producto, y **un canal de origen nuevo**.

### 12.1 Qué se publica ahora

Cuando el mensaje del canal trae **más de un link de tienda válido**, el
post sale con dos líneas de link en vez de una:

```
📦 <b>Producto:</b> Cafetera Oster 12 tazas
🏷️ Cupón: 20% en la segunda unidad
⚡ Ver oferta: https://www.amazon.com/dp/B0C1AAAAAA?tag=benatechs00-20
➕ Suma este para llegar al mínimo: https://www.amazon.com/dp/B0C2BBBBBB?tag=benatechs00-20
```

- La línea nueva es `➕ Suma este para llegar al mínimo: <link>`.
- Antes **solo se publicaba el primer link válido** y los demás se
  descartaban sin aviso; por eso el cupón de "mínimo de compra" quedaba
  incompleto.
- Si el mensaje trae **un solo link**, el post sale exactamente igual que
  antes (no aparece la línea nueva).

### 12.2 Qué link se elige como segundo

`_segundo_link_tienda()` (en `revisar_canales.py`, justo antes de
`preparar_oferta`) decide. Orden de preferencia:

1. Un link de **la misma tienda** que el principal (así el cupón suele
   aplicar al mismo carrito).
2. Si no hay, el primero de **otra tienda válida**.

Se descartan siempre: el link ya elegido como principal, el de la línea
`imagen:`, los de `joylink.io` / `clubgratis` (links de afiliado ajenos),
los de tiendas pausadas (`TIENDAS_IGNORADAS`) y cualquier link con el mismo
ASIN/ID que el principal (mismo producto repetido con otro parámetro).

### 12.3 Lo que NO hace (a propósito)

- **No marca el ASIN como publicado** ni entra en el bloqueo de 24 h. Si
  después ese producto sale como oferta principal, se publica normal.
- **No toca Oferta Radar.** `oferta_radar.py` lee por línea
  `📦 <b>Producto:</b> …` y `⚡ Ver oferta: …`; la línea `➕ …` no coincide
  con ninguno de los dos patrones, así que Radar sigue leyendo **solo el
  producto principal**. Hay pruebas que lo confirman.
- **No reutiliza el prefijo** `⚡ Ver oferta:` (era el riesgo de que Radar
  tomara dos ofertas del mismo post).

### 12.4 Cuántas ofertas lo usan en la práctica

Medido sobre las 62 ofertas reales de `data/pendientes_revision.json`:
**43 traen 1 link**, **19 traen 2**, **ninguna trae 3 o más**. De esas 19,
**12 son producto + link del canal Clubgratis** (se descartan por
`joylink.io`/`clubgratis`) y **7 son dos links cortos de Amazon distintos**.
O sea: la línea nueva aparece en **~1 de cada 9 ofertas o menos**.

### 12.5 Canal Republicadescuentos

- Agregado a `CANALES_ORIGEN` en `config.py`.
- Entra con **cupo 4** en `CUOTA_POR_CANAL`. Para que el total siguiera
  siendo 40, se bajaron dos canales de 12 a 10:
  `ElPromoHunter` 12→10 y `ReviuDescuentos` 12→10.
- Reparto vigente: `ElPromoHunter 10 + ReviuDescuentos 10 + Clubgratis 4 +
  ofertu 8 + DescuentosTech 4 + Republicadescuentos 4 = 40`.
- `MAX_OFERTAS_POR_CORRIDA` sigue en 40 (no se tocó).
- No se implementó repartir "cupo sobrante" en una segunda pasada (idea
  descartada). Lo que no se alcanza a procesar se retoma en la corrida
  siguiente; solo se descarta lo de más de 6 horas.

### 12.6 Cómo comprobarlo

Dos scripts fuera del repo, en `C:\Users\CUENTA\AppData\Local\Temp\opencode\`
(necesitan el stub de `requests` porque en este equipo no está instalado):

- `prueba_producto2.py` — 19 comprobaciones: dos productos, un solo
  producto, casos que NO son segundo producto (Clubgratis, repetido, mismo
  ASIN, link de la imagen, tienda distinta, preferencia por la misma
  tienda) y que Oferta Radar siga leyendo solo el principal.
- `pruebas_seco.py` — 30 comprobaciones en seco del flujo normal.

Ambos deben salir sin fallos. En Facebook el post con dos links muestra una
sola vista previa (la del primer link): es comportamiento normal de
Facebook, no un error.

---

## 13. Título basura "- Descuento máximo 20.000" (arreglado el 4-dic-2026)

**Qué pasó.** Una oferta de MercadoLibre (un cargador portátil de 20.000 mAh)
salió publicada así:

```
📦 Producto: - Descuento máximo 20.000
💸 Precio: $80.000 COP
🏷️ Cupón: ¡No necesita!
⚡ Ver oferta: https://www.mercadolibre.com.co/cargador-portatil-1hora-bat201-de-20000mah-.../p/MCO65038543?...
```

El nombre del producto estaba en el link y se perdió.

### 13.1 La causa

El canal traía una línea promocional ("- Descuento máximo 20.000") y el
sistema la tomó como nombre del producto, por dos huecos:

1. **Las listas de "esto no es un título" no tenían las palabras de
   descuento.** `_RE_TITULO_BASURA` y `_RE_LINEA_ETIQUETA` filtraban
   "cupones", "off", "compra mínima", etc., pero no `descuento`, `dcto`,
   `ahorra` ni `rebaja`. Como además `_limpiar_candidata` acepta guiones
   (`-` está permitido), el `- Descuento máximo 20.000` pasaba completito.
2. **En MercadoLibre no existía título de respaldo desde el link.** El
   respaldo por link (`_titulo_desde_slug`) solo se usaba para Éxito, así
   que al quedar el título del canal inservible no había de dónde sacar el
   nombre real.

### 13.2 Los tres cambios (`revisar_canales.py`)

- **`_RE_TITULO_BASURA`**: se le sumó `descuentos? | dcto | ahorras? |
  rebajas?`. Cualquier línea con esas palabras ya no puede ser el nombre.
- **`_RE_LINEA_ETIQUETA`**: las mismas cuatro palabras. Esta lista es la
  que marca "esta línea es una etiqueta, el nombre viene después", así que
  ahora el sistema busca la línea siguiente en vez de quedarse con el
  descuento.
- **`_titulo_desde_slug(link)`** ahora también sirve para MercadoLibre, y
  se le pusieron **guardas**:
  - Solo funciona en `exito.com` y `mercadolibre.com.co`. En un acortador
    (`meli.la/2kbVbnb`), en un perfil social o en una ruta de Amazon
    (`/dp/B0...`) devuelve `None`: **mejor sin título que con una palabra
    inventada**.
  - En MercadoLibre quita el código del producto adelante
    (`MCO-123456789-`) y el sufijo `_JM`.
  - En MercadoLibre exige **3 palabras o más**. Un slug de dos palabras no
    es un producto.
- El llamado en `preparar_oferta` pasó de `dominio == "exito.com"` a
  `dominio in ("exito.com", "mercadolibre.com")`, así que el respaldo
  ahora también entra para MercadoLibre.

Con eso, el caso real queda: el título del canal se rechaza, el respaldo
lee `cargador-portatil-1hora-bat201-de-20000mah-...` y el post sale con el
nombre del producto.

### 13.3 Lo que NO se tocó

- La línea `➕ Suma este para llegar al mínimo:` y el segundo producto.
- El formato del post, los badges, los cupones, los precios, las imágenes.
- La detección de duplicados por ASIN, los tags de afiliado y el flujo de
  publicación (VIP / Facebook / canal gratis).
- Amazon: no se saca título de un link de Amazon (no hay nombre ahí).
  Sigue igual que antes.

### 13.4 Cómo comprobarlo

`prueba_titulo_cupon.py`, fuera del repo en
`C:\Users\CUENTA\AppData\Local\Temp\opencode\` (necesita el stub de
`requests`, igual que las otras). **28 comprobaciones**:

- La línea de cupón/descuento nunca es título (6 variantes).
- El texto real del caso reportado ya no produce título basura.
- Respaldo desde el slug de MercadoLibre: `/p/MCO65038543`, `MCO-...-_JM`,
  `meli.la/2kbVbnb` y `amazon.com/dp/ASIN` (estos dos últimos deben
  devolver `None`).
- Éxito sigue sacando el nombre del link, sin cambios.
- El post final queda con el nombre real y la línea `⚡ Ver oferta:`
  intacta.
- Títulos legítimos (que sí contienen la palabra "descuento" en otro
  contexto, o nombres normales) no se tumban.
- La línea `➕` no se toca.

Debe imprimir `28/28 pruebas OK`. Además `pruebas_seco.py` (30/30) y
`prueba_producto2.py` (19/19) siguen en verde: el cambio no afectó el
flujo normal ni el segundo producto.

**Nota honesta**: el caso real (`MCO65038543`) no quedó guardado en
`data/` (las publicadas no guardan el texto del canal), así que la prueba
se hizo con las reglas y con casos armados a mano a partir del texto
reportado. Si vuelve a salir un título raro, guardar el texto original del
mensaje para poder reproducirlo tal cual.

### 13.5 Comprobado con un mensaje real del canal (5-dic-2026)

Cristian mandó el único mensaje que encontró (link corto `meli.la/1xU9MUX`,
cargador 1Hora BAT201). Corrido con el código ya arreglado, **sale bien**:

- `_titulo_desde_slug("https://meli.la/1xU9MUX")` → `None` (el acortador no
  lleva el nombre en la ruta; se mantiene a propósito).
- `_titulo_del_canal` → `None` (el mensaje no tiene campo "Producto:").
- `_titulo_de_respaldo` / `_extraer_titulo` → el nombre real:
  `Cargador Portátil 1Hora BAT201 de 20000mAh para Carga Rápida PD de 22.5W
  en Color Negro`.

O sea: **ese mensaje no era el culpable** (no contiene ninguna línea de
descuento), pero sirve de control: un mensaje con acortador `meli.la` hoy
sale con el nombre real sacado de una línea del texto, no con una etiqueta.
El título `- Descuento máximo 20.000` salía de un mensaje que sí traía esa
línea, y ese camino ya queda cerrado por §13.2.

### 13.6 Título basura "Figuras Por solo USD" / "Juguete Por solo USD" (arreglado el 5-dic-2026)

**Qué pasó.** Dos ofertas de Amazon salieron así:

```
📦 Producto: Figuras Por solo USD
💸 Precio: ~$28.800 COP
🅿️ ¡Envío Gratis Con PRIME!
🏷️ Cupón: ¡No necesita!
⚡ Ver oferta: https://www.amazon.com/dp/B0FDH2CB79?...
```

y otra con `📦 Producto: Juguete Por solo USD`. El nombre real del producto
estaba en una línea del mensaje, pero no se usó.

**La causa.** Muchos canales escriben el precio en una plantilla de una sola
línea, por ejemplo `#Calzado ✨Por solo✨ USD$20✅`. El código ya tenía un
guard para ese caso: si la línea **empieza con `#`**, no se toma como título.
Pero cuando la misma plantilla llega **sin el `#` al inicio**
(`Figuras Por solo USD$28.80✅`), el guard no aplicaba, se cortaba el texto
antes del precio y quedaba `Figuras Por solo USD` — 20 caracteres, con
palabras normales, así que pasaba todos los filtros y se publicaba tal cual.

**El arreglo (2 puntos, en `revisar_canales.py`).**

1. `_RE_TITULO_BASURA` ahora incluye `por\s+s[oó]lo`. Cualquier candidata que
   traiga esa frase (con o sin tilde) se descarta y el sistema sigue bajando
   a las líneas siguientes hasta encontrar el nombre real.
2. Nuevo `_RE_TITULO_MONEDA_FINAL`: si la candidata **termina** en una moneda
   suelta (`USD`, `COP`, `EUR`, `MXN`, `GBP`, `CAD`, `BRL`, `PEN`), también se
   descarta. Esto atrapa los restos de la plantilla aunque cambie de forma
   (`Figuras USD`, `Calzado COP`) y se aplica dentro de `_es_titulo_basura`,
   o sea en el mismo punto donde ya se filtraba lo demás.

Nada más se tocó: los canales que sí ponen `#` al inicio siguen exactamente
igual (ese camino nunca falló), el respaldo por link, el cupón, el segundo
producto (`➕`) y la Oferta Radar quedan intactos.

**Resultado.** Los dos casos reportados ahora salen con el nombre de la línea
del producto (`Set de 4 figuras decorativas...`, `Camión de bomberos a control
remoto...`). Si el mensaje **solo** trae la plantilla y ningún nombre real, el
sistema no inventa nada: cae al respaldo de siempre.

**Nota honesta.** Los textos originales de esas dos ofertas no quedaron
guardados (`data/` no guarda el texto del canal en las aprobadas), así que la
prueba se hizo con las 4 muestras reales de plantilla `Por solo` que sí
están en `data/pendientes_revision.json` (canal DescuentosTech) más un caso
armado a mano con el texto reportado.

**Cómo comprobarlo.** `prueba_porsolo.py`, fuera del repo en
`C:\Users\CUENTA\AppData\Local\Temp\opencode\` — **13 comprobaciones**:
los dos casos reportados toman la línea del producto, no arrastran `USD`
suelto, la variante con tilde (`Por sólo`) también se filtra, `#` al inicio
sigue funcionando, `_limpiar_candidata` rechaza `Figuras USD` y
`Figuras Por solo USD` pero acepta un título real, y un mensaje normal sin
plantilla sigue sacando su título. Debe imprimir `13/13 pruebas pasaron`.
Las otras tres siguen en verde: `prueba_titulo_cupon.py` 28/28,
`pruebas_seco.py` 30/30 y `prueba_producto2.py` 19/19.

### 13.7 Título basura "aplicar cupón 70 dólares" (arreglado el 8-dic-2026)

**Qué pasó.** Salió una oferta así:

```
📦 Producto: aplicar cupón 70 dólares

💸 Precio: ~$219.700 COP
🏷️ Cupón: ¡No necesita!
⚡ Ver oferta: https://www.amazon.com/dp/B0H1DQ3QH5?tag=benatechs00-20
```

El título no es un producto: es una **instrucción de cupón** del canal (tipo
Clubgratis: "aplicar cupón de 70 dólares" para completar el mínimo de compra).
Venía en minúscula y con la palabra "dólares", así que pasaba los filtros que
había.

**La causa (reproducida, no supuesta).** Se armó el mensaje a mano y se
corrieron las tres vías que deciden el título. El texto entraba por dos lados
distintos:

1. Si el canal trae la línea `📦 Producto: aplicar cupón 70 dólares`, entra
   directo por `_titulo_del_canal` y `_limpiar_candidata` no la rechazaba
   (ningún patrón cubría "aplicar cupón").
2. Si el canal **no** trae campo "Producto:", la instrucción quedaba como
   candidata y el respaldo de "la línea más larga" (`_titulo_de_respaldo`) la
   volvía a levantar.

En los dos casos `_RE_LINEA_ETIQUETA` tampoco la frenaba: ya cubría
`agreg(?:a|as|ar)` ("Agrega 3 al carrito"), pero no el verbo **aplicar**.

**El arreglo (3 puntos, todos en `revisar_canales.py`).**

1. `_RE_TITULO_BASURA` suma
   `aplic(?:a|ar|as|ando)\s+(?:el|la|tu|este|esta)?\s*cup[oó]n` — la
   instrucción de cupón nunca es el nombre de un producto, venga en la forma
   que venga.
2. `_RE_LINEA_ETIQUETA` suma `aplic(?:a|as|ar|ando)\b` junto a
   `agreg(?:a|as|ar)\b`, para que esa línea se trate como campo del canal (y
   el título se busque en las líneas de abajo).
3. `_RE_TITULO_BASURA` suma también un **monto suelto en dólares**
   (`^\W*(?:US\$|\$|USD)?\s*\d[\d.,]*\s*(?:USD|d[oó]lares?)\W*$`): por si el
   canal parte la instrucción en dos líneas y queda solo "70 dólares". Se exige
   que **toda** la cadena sea el monto, así que un nombre real como "Billete de
   2 dólares coleccionable" no se tumba.

Nada más se tocó: el cupón real (`extraer_cupon`) sigue igual, y palabras como
"Aplicador de crema", "Aplicaciones Android" u "Organizador de cupones de
supermercado" no matchean (el `\b` después de `aplic` evita cortar esas
palabras).

**Cuidado con el nombre del producto.** Si el mensaje no trae ningún nombre
real (solo la instrucción y el precio), el sistema **no inventa**: se queda sin
título de canal y usa el respaldo de siempre. Por eso un post como el del caso
puede salir sin nombre propio del producto, en vez de con texto basura.

**Cómo comprobarlo.** `prueba_aplicar_cupon.py`, fuera del repo en
`C:\Users\CUENTA\AppData\Local\Temp\opencode\`, imprime `TODO OK` (44
comprobaciones): 6 variantes de la instrucción (con tilde, sin tilde, "de 70",
"Aplicar el cupón antes de pagar", "aplicando"), 4 montos sueltos, el mensaje
completo del caso real (ni `_titulo_del_canal` ni `_titulo_de_respaldo` ni
`_extraer_titulo` lo toman, y el post no lo publica), el mismo mensaje con un
producto real (sale el producto y la instrucción no aparece), 9 nombres
legítimos que no se tumban y 5 comprobaciones del cupón.
Las otras cuatro siguen en verde: `prueba_titulo_cupon.py` 28/28,
`pruebas_seco.py` 30/30, `prueba_producto2.py` 19/19 y `prueba_porsolo.py`
13/13. `python -m py_compile revisar_canales.py` también pasa.

**Nota honesta.** El texto original de esa oferta no quedó guardado (en `data/`
no se guarda el texto del canal de las ofertas ya publicadas; `B0H1DQ3QH5`
solo aparece en `data/ultimo_id.json`). La reproducción se hizo con un mensaje
armado a partir del post reportado, que es el mismo tipo de texto que ya traen
las muestras reales de Clubgratis en `data/pendientes_revision.json`. Si vuelve
a salir un título raro y lo quieres reproducir tal cual, guarda el mensaje
original del canal.

**Estado.** Listo, validado y subido a `main`.

### 13.8 Avisos de cupón publicados como producto ("vuelve CASITA", 10-dic-2026)

**Qué pasó.** Salió al canal un aviso de cupón como si fuera una oferta:

```
📦 Producto: Mañana 10 de Diciembre vuelve CASITA
💸 Precio: ~$36.300 COP
```

No era un producto: era el aviso del cupón **CASITA** ($10 USD de descuento
en Amazon desde $80 USD). El bot tomó el link corto de Amazon que traía el
aviso (`link.amazon/B04aimEZP` → `B0GWHMLV1W`) y lo publicó como producto. Los
`~$36.300` salieron de convertir los **$10 USD del descuento** (10 × tasa ×
3,7 %), no de un precio de producto.

**Las dos causas (reproducidas con el texto real).**

1. **Precio.** La línea era `💰 Obtén $10 USD de descuento en compras desde
   $80 USD`. El filtro de montos de cupón miraba lo que venía después del
   monto, pero exigía que `de descuento` fuera inmediatamente después: la
   moneda (`USD`) en medio lo dejaba pasar. Resultado: `$10` se tomaba como
   precio del producto.
2. **Título.** `Mañana 10 de Diciembre vuelve CASITA` no coincidía con ningún
   filtro (no era "Producto:", no era etiqueta, no era basura), así que se usó
   como nombre del producto.

**Los cambios (todos en `revisar_canales.py` y `estadisticas.py`).**

1. `_RE_PRECIO_NO_PRODUCTO_DESPUES` acepta la moneda entre el monto y la
   condición (`$10 USD de descuento`). `_RE_PRECIO_NO_PRODUCTO_ANTES` acepta
   `DESCUENTO DE $10` y `_RE_PRECIO_NO_PRODUCTO_LINEA` suma `Obtén`/`Obtenga`.
   Con esto, el aviso CASITA se queda **sin precio**.
2. `_RE_TITULO_ANUNCIO`: rechaza titulares con fecha + `vuelve/regresa/se
   viene` (`Mañana 10 de diciembre vuelve...`, `El 10 de diciembre vuelve...`)
   y frases como `muy pronto`, `próximamente`, `no te lo pierdas` o `últimas
   horas`. Es a propósito estrecho: `Vuelve a casa`, `Regresa el set de
   sábanas` o `Este producto regresa a su precio normal` **no** se tumban.
3. `_RE_LINEA_ETIQUETA` suma `paga con` (`💳 Paga con tus tarjetas...`) y
   `_es_aviso()` detecta el aviso completo (código promocional, `$X USD de
   descuento`, `rediman su cupón`, cupones de MELI, compras desde US$).
   En `preparar_oferta` se descarta **antes** de pedir link de afiliado,
   título o foto, y se cuenta con `registrar_descarte("aviso")` →
   `data/estadisticas.json` → `descartes.aviso`. Las ofertas `Manual:` no se
   tocan: si el dueño las manda, se publican.
4. No se manda al interno: el aviso no es un producto y la cola es para
   ofertas que necesitan foto/precio. Se decidió con datos: en las últimas
   ~120 publicaciones de los 6 canales solo 1 aviso traía link de producto
   (CASITA), y en 5.634 ofertas públicas de Oferta Radar solo 1 tenía título
   de aviso. Es ~1 de cada varios miles; no vale un flujo aparte.

**Cómo comprobarlo.** Con el texto exacto del aviso: `_titulo_del_canal`
devuelve `None`, `extraer_precio` devuelve `None` y `_es_aviso` devuelve
`True`, así que `preparar_oferta` lo descarta. Pruebas en seco: 287 títulos ya
aprobados → 0 falsos positivos; 12 títulos legítimos/avisos de muestra → solo
los avisos dan `True`; `registrar_descarte` escribe
`{"descartes": {"aviso": 2}}`; `python -m py_compile` pasa. En la corrida real
debe aparecer `[SKIP] ...: aviso/cupón (no es producto), se descarta` y subir
`descartes.aviso`.

**Nota honesta.** El post de CASITA del 10-dic ya salió al canal; esto aplica
de la próxima corrida en adelante. Los avisos que no traen link de producto ya
se caían solos antes de este cambio; el hueco era el aviso que sí traía un
link de producto escondido.

**Estado.** Listo, validado y subido a `main`.

### 13.9 Logo de Éxito chiquito en la pastilla (arreglado el 11-dic-2026)

**Qué pasó.** Al lado de Amazon y MercadoLibre, la pastilla de Éxito salía
redonda y pequeña. El asset era el logo oficial en **círculo** (276 × 276) y
la pastilla se dimensiona por el **alto** del logo: un cuadrado daba 114 × 102
(relación 1,1) contra 271 × 102 de Amazon (2,7) y 142 × 102 de MELI. Peor: la
palabra solo ocupa ~35 % del alto del círculo, así que en la foto el wordmark
quedaba a ~24 px de alto.

**El cambio.** `assets/tiendas/exito.png` pasó de círculo a **wordmark
horizontal** ("éxito" + punto rojo) sobre fondo transparente, con el mismo
criterio de `amazon.png` y `mercadolibre.png` y el ancho relativo de Amazon
(332 × 100). El aro amarillo de la pastilla (`_COLORES_TIENDA`) mantiene el
color de la marca. No se tocó código: `_dibujar_marca_tienda` ya escala por el
alto del asset y calcula el ancho solo.

**Resultado.** Pastilla de 272 × 102, igual que Amazon (271 × 102), y el
wordmark pasa de ~24 px a ~50 px de alto. Igual en fotos de cualquier tamaño
(el alto del logo es `producto.width * 0,062`).

**Cómo comprobarlo.** Dibujar la marca sobre una foto de 1100 px
(`_dibujar_marca_tienda(img, "exito.com")`) y medir: debe salir ~272 × 102 y
el texto debe quedar centrado, sin recortes. Si el asset falta, la oferta sale
igual (el `try` de siempre). El logo viejo (círculo) queda en el historial de
git si algún día se quiere volver.

**Estado.** Listo, validado y subido a `main`.

### 13.10 Cupón basura "wwwmercadolibrecomco + ofertas" (arreglado el 15-dic-2026)

**Qué pasó.** Salió al canal una oferta de MercadoLibre (Proteína Whey Pure)
con esta línea:

```
🏷️ Cupón: wwwmercadolibrecomco + ofertas
```

El mensaje de origen decía `Cupón 20%` y, en la misma línea, traía la URL
`https://www.mercadolibre.com.co/ofertas`.

**La causa.** `extraer_cupon()` parte el valor de la etiqueta por `+`, `,`,
`/` y `y`, y después limpia la puntuación de cada pedazo. La URL quedaba
partida en `www.mercadolibre.com.co` y `ofertas`; al quitar los puntos, el
primer pedazo (`wwwmercadolibrecomco`, 20 caracteres) y el segundo
(`ofertas`) pasaban `_RE_CODIGO_VALIDO` como si fueran códigos.

**El cambio (en `revisar_canales.py` y `aprobaciones.py`).**

1. Antes de partir el valor se quitan las URLs (`https://…`, `www.…`) y los
   dominios sueltos (`mercadolibre.com.co/ruta`), así sus pedazos ya no
   llegan a la validación.
2. Se acepta el porcentaje suelto: `Cupón 20%` ahora publica
   `🏷️ Cupón: 20%` en vez de `¡No necesita!` (el descuento existe aunque no
   haya código que copiar).
3. `_pendiente_tenia_cupon()` de `aprobaciones.py` (copia del mismo criterio)
   también reconoce el porcentaje suelto, para que la oferta use la ventana
   de 6 h con cupón y no la de 24 h.
4. Nada más se tocó: los códigos con URL en la misma línea
   (`Cupón: ABC123 https://…`) siguen saliendo bien, y los códigos de banco,
   "Seleccionable 29%" y los cupones múltiples siguen igual.

**Cómo comprobarlo.** Con el mensaje real (con y sin la URL en la línea del
cupón), `extraer_cupon()` devuelve `['20%']` y el post queda con
`🏷️ Cupón: 20%`. Pruebas en seco: los ocho casos de cupón (código + URL,
dominio sin esquema, porcentaje + código, seleccionable, banco en hashtag)
dan lo esperado; `python -m unittest test_oferta_radar.py` sigue 10/10 y
`python -m py_compile revisar_canales.py` pasa.

**Nota honesta.** El post del 15-dic ya salió al canal con el cupón basura;
esto aplica de la próxima corrida en adelante.

**Estado.** Listo y validado en local; pendiente de subir a `main`.

### 13.11 Cupón falso "¡No necesita!" y link de activación (15-dic-2026)

**Qué pasó (lo reportó el dueño).** En MercadoLibre salieron ofertas con
`🏷️ Cupón: ¡No necesita!` cuando el cupón **sí existía**: no venía como código
sino como un link aparte que hay que abrir para activarlo. El caso más claro es
el canal `ReviuDescuentos`, que en **todos** sus posts de MELI escribe
`Activar cupón: https://www.mercadolibre.com.co/ofertas/cupones-relampago?...`.
Al dueño le molestó por dos motivos: (a) el `¡No necesita!` afirma algo que
nadie verificó y se lee como si el canal lo hubiera dicho; (b) el cupón real se
perdía y la oferta salía sin la línea.

**La causa (tres cosas, todas en el armado del mensaje).**

1. `reescribir_texto()` terminaba siempre con
   `lineas.append(f"🏷️ Cupón: ... if cupon else '¡No necesita!'")`: la línea se
   escribía aunque no hubiera cupón, y el "no necesita" era una invención del bot.
2. `extraer_cupon()` quita las URLs del valor de la etiqueta (arreglo del
   §13.10), así que el link de "Activar cupón:" se tiraba a la basura: el cupón
   quedaba como "no hay" y la oferta salía sin nada.
3. `aprobaciones.py` repetía el mismo texto: al responder `cupon: no` por
   Telegram volvía a escribir `🏷️ Cupón: ¡No necesita!`.

**El cambio.**

*En `revisar_canales.py`:*

1. **Sin cupón no se escribe nada.** `if cupon:` antes de agregar la línea.
   Aplica a **todas** las tiendas, no solo Amazon.
2. **`extraer_link_cupon(texto_original, link_principal=None)`** (nueva, junto a
   `extraer_cupon`): recorre las líneas que hablan de cupón
   (`_RE_LINEA_HABLA_CUPON`, nueva: `código|cupón|code`, sin exigir espacio
   detrás para que `Cupón:https://…` también cuente) y saca los links de
   `_RE_URL_EN_VALOR`, **excluyendo el link del producto** y los repetidos.
   Devuelve máximo 2.
3. **`_link_cupon_con_tag(enlace)`** (nueva): le pone el tag del dueño con
   `detectar_dominio_tienda` + `generar_link_afiliado`. Si la tienda no está en
   `TIENDAS`, está en `TIENDAS_IGNORADAS` o es `aliexpress.com`, devuelve el link
   tal cual (sirve igual aunque no dé comisión). Cualquier error → link original
   con un `[WARN]`, nunca se cae la oferta.
4. El link de activación va en **línea propia** con prefijo
   `🎟️ Activa tu cupón aquí:`, **nunca** con `⚡ Ver oferta:`. Motivo: Oferta
   Radar lee el post con `_RE_CUPON_LINEA` / `_RE_LINK` / `_RE_CODIGOS_EN_LINEA`
   (`oferta_radar.py:38-40`); meter un segundo link en la línea de "Ver oferta"
   le movería el link que usa hoy.
5. **Amazon, precio anterior:** `_precio_anterior_para_mostrar()` +
   `_precio_mostrado_a_entero()` (nuevas) agregan `(antes $199.000 COP)` al lado
   del precio **solo en Amazon** y **solo si el "antes" viene escrito** en el
   texto del canal. `extraer_precio_original()` ganó el parámetro
   `solo_escrito=False`, que conserva el comportamiento anterior para Oferta
   Radar (reconstruir desde el "% Off") y con `True` no inventa nada.

*En `aprobaciones.py`:*

6. Al responder `cupon: no` / `no necesita` / `ninguno`, el patrón pasa a
   `🏷️ Cupón: [^\n]*\n?` y el reemplazo a `""`: **borra la línea**. Si el
   mensaje sí trae un código, se reescribe como siempre.
7. El respaldo que reinserta la línea cuando no existía ahora es
   `if n == 0 and reemplazo:`; con reemplazo vacío no hay nada que agregar.

**Los tres casos, tal como los pidió el dueño.**

| El canal trae… | Qué sale en el post |
|---|---|
| `Cupón: aguinaldo` (código) | `🏷️ Cupón: <code>aguinaldo</code>` y sigue normal |
| `Activar cupón: <link aparte>` | `🎟️ Activa tu cupón aquí: <link con el tag>` y la oferta pasa normal |
| Nada de cupón | **sin línea de cupón** (antes: `¡No necesita!`) |

**Cómo comprobarlo.** Siete pruebas en seco con el texto **real** de
`ReviuDescuentos` (guardado en `data/pendientes_revision.json`, título
`Llantas En Promocion Rin 14 X2 185/60r14 82h Blazer Hp`, precio `$215.200 COP`):
código + link, link de cupón igual al del producto (no se repite), Amazon sin
cupón (no aparece la línea), Amazon con código, dominio desconocido (link
intacto), link repetido (solo uno) y el caso base. Todas dan lo esperado;
`test_oferta_radar.py` sigue 10/10 y `py_compile` de los dos archivos pasa.

**Lo que NO se tocó.** Tags, duplicados por ASIN, imágenes/logo, ritmo de
Facebook (1/min, 20-40/h), `FACEBOOK_SEGUNDOS_ENTRE_POSTS`, Oferta Radar,
`MAX_OFERTAS_POR_CORRIDA`, `CUOTA_POR_CANAL`, Supabase, `concurrency`, el cron
de 30 min, `CREATORS_CREDENTIAL_ID/SECRET` ni los cupos por canal.

**Ojo con lo que sigue abierto.** `aliexpress_ofertas.py:64` tiene el mismo
literal `🏷️ Cupón: ¡No necesita!` en `construir_texto`; no se tocó porque el
buscador de AliExpress está apagado (`ACTIVAR_BUSCADOR_ALIEXPRESS = False`). Si
se vuelve a encender, aplicarle el mismo criterio. Tampoco hay forma de saber si
un producto de Amazon tiene "clip coupon" sin abrir la página (descartado por
riesgo de bloqueo): para Amazon solo se usa lo que venga escrito en el texto.

**Estado.** Listo, validado y subido a `main`.


### 13.12 Cupón amarrado a SU producto, link clickeable y mínimo escrito (15-dic-2026)

**Qué pidió el dueño.** Tres cosas sobre el mismo tema: (a) que el link de
activación del cupón se vea **clickeable** en el canal y no como una URL suelta;
(b) que el cupón quede **amarrado al producto** de la oferta publicada — porque en
MercadoLibre el `cupones-relampago` es genérico y si el producto cambió ya no es
"su" cupón; (c) que si el canal escribe el **mínimo de compra** del cupón
(«mínimo $150.000»), se muestre, sin inventar nada cuando no viene.

**El cambio, en `revisar_canales.py`.**

1. **`extraer_link_cupon()` ya no devuelve cualquier link.** Firma igual
   (`texto_original, link_principal=None`) pero ahora:
   - devuelve **máximo 1** link (antes 2);
   - descarta el link del producto publicado (`_clave_link` / `_clave_producto_link`);
   - descarta links de **otros** productos (ASIN de Amazon, id de MELI, id de Éxito);
   - descarta lo que esté a **más de 6 líneas** de la línea del producto
     (`_CERCA_CUPON_LINEAS = 6`), para no agarrar el link de la oferta de al lado
     cuando el mensaje trae 2 o 3 productos con 2 o 3 cupones.
2. **`extraer_minimo_cupon()`** (nueva) + `_RE_MINIMO_CUPON`: lee `mínimo $150.000`,
   `minimo de compra: 150.000`, `mín. $80.000`. El monto exige separadores de miles
   o 4+ dígitos, así que `mínimo 2 unidades` **no** es un monto. `_formatear_monto()`
   lo deja legible (`150000` → `150.000`).
3. **El mínimo se muestra donde corresponde**: en la línea `🏷️ Cupón:` cuando hay
   código, y en la línea `🎟️` cuando solo hay link. Nunca se calcula ni se supone.
4. **La línea `🎟️` se arma como enlace entero**:
   `🎟️ <a href="…">Activa tu cupón aquí</a>`, con el link pasado por
   `_link_cupon_con_tag()` y escapado con `html.escape(..., quote=True)`. Telegram
   la pinta clickeable; Facebook la recibe como
   `🎟️ Activa tu cupón aquí: URL` gracias a `_html_a_texto_plano()`, sin repetir la
   frase (se quitó el prefijo `Activa tu cupón aquí:` que antes quedaba duplicado).
   Va en **línea propia**, nunca como `⚡ Ver oferta:`, para no ensuciar
   `_RE_CUPON_LINEA` / `_RE_LINK` / `_RE_CODIGOS_EN_LINEA` de Oferta Radar.

**Dos defectos que salieron al probar y se corrigieron de una.**

- **El código se perdía con el mínimo.** `Cupón: JBL10 · mínimo $150.000` devolvía
  el valor completo como `code`. Ahora `extraer_cupon()` limpia el mínimo con
  `_RE_MINIMO_CUPON.sub(" ", valor)` **antes** de partir, y el `re.split` incluye
  `·` (y `|`, `+`, `,`, `/`, `y`): devuelve `['JBL10']`.
- **El título del producto salía como `Activar cupón (mínimo de compra 150000)`.**
  La línea hablaba de cupón y `_titulo_del_canal` la tomaba como nombre del
  producto. Se amplió `_RE_LINEA_ETIQUETA` (**no** `_RE_TITULO_ANUNCIO`, para no
  descartar el mensaje completo como "aviso") con `activ(?:a|as|ar|ando)` y
  `m[ií]nim[oa]` junto a `aplic(?:a|as|ar|ando)`. El título vuelve a ser el
  bueno (`Televisor 55`, `Llantas En Promocion Rin 14 X2 …`).

**Los tres casos de cupón, como quedaron.**

| El canal trae… | Qué sale en el post |
|---|---|
| `Cupón: aguinaldo` (+ mínimo opcional) | `🏷️ Cupón: <code>aguinaldo</code> · mínimo $150.000` y sigue normal |
| `Activar cupón: <link cerca de la oferta>` | `🎟️ Activa tu cupón aquí` (clickeable, con el tag) y la oferta pasa |
| `Activar cupón: <link de OTRO producto>` | se descarta: la oferta sale **sin** línea de cupón (nunca un cupón que no es suyo) |
| Nada de cupón | **sin línea de cupón** |

**Cómo comprobarlo.** Siete pruebas en seco (`t3.py`, fuera del repo) con texto
real de `ReviuDescuentos` y casos sintéticos: código + link, dos productos (el link
de cupón equivocado no se pega), código Amazon, sin cupón, mínimo con código,
mínimo con link y "mínimo 2 unidades" (no se confunde con monto). Todas dan lo
esperado; `python -m unittest test_oferta_radar.py` sigue **10/10** y
`py_compile` de `revisar_canales.py`, `aprobaciones.py`, `publicar_facebook.py` y
`oferta_radar.py` pasa. Barrido con el `_RE_LINEA_ETIQUETA` nuevo sobre las 121
ofertas de `data/pendientes_revision.json`: **0 falsos rechazos**.

**Lo que NO se tocó.** Tags, duplicados por ASIN, imágenes/logo, ritmo de Facebook
(1/min, 20-40/h), `FACEBOOK_SEGUNDOS_ENTRE_POSTS`, Oferta Radar (solo se respetó su
formato de línea), `MAX_OFERTAS_POR_CORRIDA`, `CUOTA_POR_CANAL`, Supabase,
`concurrency`, el cron de 30 min, `CREATORS_CREDENTIAL_ID/SECRET` ni los cupos por
canal. Tampoco se abre la página de Amazon a buscar "clip coupon" (riesgo de
bloqueo): para Amazon se sigue usando solo lo que venga escrito en el texto, y si
no viene nada no se imprime la línea.

**Estado.** Listo y validado en local; pendiente de subir a `main`.

### 13.13 Cupón "HORALOCA" con descripción detrás (arreglado el 16-dic-2026)

**Caso.** Republicadescuentos manda la primera línea
`#MERCADOLIBRE #COMPRAS #AD🛍CUPON HORALOCA  - OFERTON ⚠️`. El código
`HORALOCA` se perdía porque `extraer_cupon()` recibía como valor
`HORALOCA  - OFERTON ⚠️`, que tiene espacios y no pasaba la validación de
token único. La oferta salía sin línea de cupón (Monitor Samsung Essential 22).

**Cambio (`revisar_canales.py`).** Nuevo `_RE_CODIGO_CON_SEPARADOR`:
cuando el valor empieza con un token en MAYÚSCULAS/números (3-20) seguido
de guion (` - `, en raya o em dash) y una descripción, se toma solo ese
primer token como código. Sigue sin confundir frases como "Cupón válido -
hasta agotar" porque exige mayúsculas/números.

**Resultado.** El post ahora incluye `🏷️ Cupón: <code>HORALOCA</code>`
(debajo del precio y el envío gratis), copiable con un toque.

**Pruebas.** Nuevo `test_cupones.py` (5 pruebas: HORALOCA, mayúscula con
guion, frases que no deben confundirse, cupones existentes y el mensaje
completo de Republicadescuentos). `python -m unittest discover -s . -p "test_*.py"`
da **15/15** y `py_compile` pasa. La revisión diaria ahora corre todos los
`test_*.py`.

### 13.14 Redirect simple con Location no UTF-8 (arreglado el 17-dic-2026)

**Caso.** Logs de Actions del 17-dic (corrida `49976145060`): dos links de
`joylink.io` fallaban en el intento simple con
`'utf-8' codec can't decode byte 0xb0` / `0xc5` y caían al navegador, que
también agotaba timeout (`Page.goto: Timeout 30000ms exceeded`). El header
`Location` venía con bytes latin-1 y `requests` revienta al decodificarlo
como UTF-8 al seguir redirects automáticamente.

**Cambio (`procesar_oferta.py`).**
- Nuevo `_decodificar_location`: reinterpreta el `Location` como UTF-8 si
  se puede y, si no, lo deja latin-1 y lo escapa (`quote`) para pedirlo.
- Nuevo `_seguir_redirects_simple`: sigue los 30x a mano con
  `allow_redirects=False` y una `requests.Session` (conserva cookies), sin
  dejar que `requests` decodifique el `Location`.
- `resolver_link_final` usa ese helper en el intento 1.
- Fallback de navegador: `wait_until="domcontentloaded"` en vez de
  `networkidle` (evita timeouts por recursos lentos; igual espera 2 s
  después de cargar el DOM).

**Pruebas.** Nuevo `test_redirects.py` (5 pruebas: `Location` latin-1,
`Location` UTF-8 leído como latin-1, redirect 307 con cookies/`Session`,
`Location` relativo y que `resolver_link_final` use el redirect simple).
`python -m unittest discover -s . -p "test_*.py"` da **20/20** y
`py_compile` pasa.

**Estado.** Validado en local; pendiente de confirmación para commit y push.

## 13.15 Consolidado interno para WhatsApp (`digest_whatsapp.py`)

**Pedido (17-dic-2026).** Telegram, Facebook y la web siguen publicando igual
que siempre (no se baja el volumen). Además, el bot debe mandar al chat
privado del admin las mejores ofertas (1, 2, 3 o las que sean) cada hora o
cada 2 horas, ya en texto plano listo para copiar y pegar en el canal de
WhatsApp.

**Cambio.**
- Nuevo `digest_whatsapp.py`:
  - `registrar_para_digest(texto_nuevo, url_imagen)`: lee la oferta publicada
    (título, precio, cupón, link, foto), calcula el % de descuento si hay
    precio anterior (`original` o `antes`) y la guarda en
    `data/digest_whatsapp.json` (pendientes, sin duplicar por link, caducan a
    las 3 h).
  - `enviar_digest_si_toca()`: si ya pasó el intervalo, hay pendientes y es
    horario (6:00–23:00 Colombia), manda al `ADMIN_CHAT_ID` las mejores por
    puntaje (descuento + 10 si es tecnología + 5 si trae cupón). Tope de
    ofertas por mensaje configurable. Texto con `*negrita*` estilo WhatsApp.
  - Cualquier fallo se avisa en el log y no afecta la publicación normal.
- `revisar_canales.py`:
  - `publicar_oferta_completa` anota la oferta (solo si salió de verdad) justo
    antes de devolver; no cambia ninguna publicación.
  - `main()` llama a `enviar_digest_si_toca()` después de
    `publicar_pendientes_gratis()`.
- `config.py`: `WHATSAPP_DIGEST_ACTIVO`, `WHATSAPP_DIGEST_INTERVALO_MINUTOS`
  (60; 120 = cada 2 horas), `WHATSAPP_DIGEST_MAX_OFERTAS` (3),
  `WHATSAPP_DIGEST_MAX_ANTIGUEDAD_HORAS` (3), `WHATSAPP_DIGEST_HORA_INICIO`
  (6), `WHATSAPP_DIGEST_HORA_FIN` (23) y `WHATSAPP_DIGEST_INCLUIR_FOTO`.
- `.github/workflows/revisar.yml`: agrega `data/digest_whatsapp.json` al
  commit de estado (si no, se reenviarían las mismas ofertas cada corrida).

**Pruebas.** Nuevo `test_digest_whatsapp.py` (11 pruebas: parseo, descuento
con `original`/`antes`, moneda extranjera, top 3 por puntaje, intervalo,
horario de silencio, duplicados, foto y caducidad). Total del repo: 21.

## 13.16 Consolidado de WhatsApp con foto real y oferta completa (17-dic-2026)

**Pedido.** Que el mensaje del consolidado se llame "Ofertas para WhatsApp" y
llegue con las ofertas completas y con foto, listas para copiar y pegar en el
canal de WhatsApp; si la foto falla, que igual llegue el texto completo.

**Cambio (solo `digest_whatsapp.py` y su prueba; nada más del bot se tocó).**
- `enviar_digest_si_toca()` mantiene las mismas reglas (cada 60 min, horario
  6:00–23:00 Colombia, tope 3, caducidad 3 h, sin repetir link, fallos no
  tumban la corrida) pero ahora manda:
  1. Encabezado `🟢 Ofertas para WhatsApp · HH:MM (N)` por `sendMessage`.
  2. Una oferta por mensaje con **foto real** (`sendPhoto`, descargando la foto
     de la oferta) y en el caption el texto completo en formato WhatsApp:
     título en `*negrita*`, precio y `% DTO.` si hay precio original, línea
     `🏷️ Cupón: ...` solo si tiene cupón, y `👉 link`.
- Si la foto no se descarga o `sendPhoto` falla, la oferta llega completa como
  texto por `sendMessage`. Si el texto supera el caption de 1024 caracteres,
  la foto va con caption corto (el título) y el texto completo va aparte.
- Se conserva `formatear_digest()` por compatibilidad; `formatear_oferta()` y
  `formatear_encabezado()` arman el texto por oferta.
- Si una oferta falla, las demás sí se envían y solo se descuentan de
  pendientes las que salieron de verdad.

**Pruebas.** `test_digest_whatsapp.py` pasa a 19 pruebas (parseo, envío con
foto y caption completo, respaldo por fallo de foto o de envío, corte de 1024
con texto aparte, `sendPhoto` contra el endpoint correcto, sin token, y las
anteriores de tope/intervalo/horario/duplicados/caducidad). Validado 19/19.

## 13.17 Consolidado WhatsApp con texto exacto y foto de marca (18-dic-2026)

**Pedido.** Que al admin le llegue el texto completo tal cual se publicó en
Telegram (emojis, calificación, Prime, cupón, Ver oferta, prueba de Prime,
aviso y hashtags) listo para copiar y pegar en WhatsApp, y la misma foto que
sale en Telegram/Facebook (con logo y badge de precio), no la foto limpia.

**Cambio.**
- `digest_whatsapp.py`:
  - `parsear_oferta()` guarda `texto` plano con `_html_a_texto_plano()` (los
    `<a href>` quedan como `texto: URL`), más `precio_badge`, `tienda` y
    `con_logo`.
  - `formatear_oferta()` devuelve ese texto original (si una oferta vieja del
    estado no lo trae, cae al resumen anterior). El caption de la foto es el
    texto completo; si supera 1024 caracteres, la foto va con el texto
    recortado y el texto completo se manda aparte.
  - `_descargar_foto(url, oferta)`: si `con_logo` es verdadero reconstruye la
    foto de marca con `preparar_imagen_con_logo(url, precio_texto, tienda)`
    (la misma que se publica); si no, descarga la imagen tal cual.
- `revisar_canales.py`: `publicar_oferta_completa()` marca `logo_aplicado`
  cuando prepara la imagen automática y pasa `con_logo=logo_aplicado` y
  `tienda=dominio` a `registrar_para_digest()`.
- Sin cambios en frecuencia: sigue cada 60 min (6:00–23:00 Colombia), tope 3
  ofertas por envío, caducidad 3 h y sin repetir link.

**Pruebas.** `test_digest_whatsapp.py` pasa a 22 pruebas (texto completo con
emojis y enlaces, datos de foto de marca, caption sin numeración, respaldo por
fallo de foto/envío, corte de 1024, reconstrucción con logo, descarga limpia,
y las anteriores).

## 13.18 Nombres de producto y categorías corregidos (20-dic-2026)

**Pedido.** Corregir ofertas que salían con el nombre mal (apóstrofes raros,
títulos genéricos) y con categorías/hashtags equivocados.

**Cambio (solo `revisar_canales.py` y prueba nueva; nada más del bot se tocó).**
- `reescribir_texto()`: el texto visible ahora usa `html.escape(..., quote=False)`
  (Telegram solo necesita escapar `&`, `<` y `>`). Antes `quote=True` convertía
  el apóstrofe en `&#x27;` y se publicaba "Levi&#x27;s", "Women&#x27;s". El
  `href` del enlace de cupón conserva `quote=True`.
- `_limpiar_candidata()` y `_titulo_de_respaldo()`: aplican `html.unescape`
  antes de limpiar, por si el canal trae entidades HTML literales.
- Títulos genéricos rechazados:
  - "Aprovecha para ahorrar…" se agregó a `_RE_TITULO_BASURA` (no a
    `_RE_TITULO_ANUNCIO`, para no descartar la oferta completa). Así
    `_extraer_titulo` devuelve None y MercadoLibre entra por
    `_titulo_desde_slug` (ej. "Consola nintendo switch tlo zelda edicion
    aniversario").
  - "exclusiva para casillero" se agregó a `_RE_TITULO_BASURA` y a
    `_RE_LINEA_ETIQUETA` (aviso de envío de ofertU), para que suba el nombre
    real de la línea anterior al precio.
- `CATEGORIAS_HASHTAGS`:
  - `seguridad`: se quitaron "camara"/"camaras" sueltos; quedan frases
    específicas ("camara de seguridad", "camara espia", "camara ip",
    "videovigilancia").
  - `hogar`: se agregaron taza(s), cafe, cafetera, manta, cobija, sabana(s),
    almohada, edredon(es), toalla, cortina(s), vajilla.
  - `juguetes`: se agregaron tren, pista(s), nino/nina/ninos/ninas, infantil,
    didactico, rompecabezas (y "muneca" sin tilde).
  - `computo` → `celulares`: "tablet" e "ipad" se movieron a `celulares`
    (hashtags `#Celulares #Tecnologia`, sin `#PCGamer`).

**Pruebas.** Nuevo `test_nombres_categorias.py` (9 pruebas): apóstrofe sin
`&#x27;`, entidad literal decodificada, "Aprovecha para ahorrar" descartado y
slug de MercadoLibre, "exclusiva para casillero" descartado, y categorías de
taza, tren, manta y tablet. Suite completa: 51/51 OK.

## 13.19 Aviso de impuestos/importación en las insignias de envío (24-dic-2026)

**Pedido.** ReviuDescuentos ya implementó el aviso de impuestos/importación
en su mensaje; replicarlo en el nuestro. El 19% aplica a compras
internacionales (IVA del 19% desde el 1-ene-2027 en compras hasta US$200,
según el mensaje del propio canal Reviu del 21-dic); MercadoLibre sigue tal
cual. No inventar causas ni datos: solo se replicó el texto que ya usa Reviu.

**Verificado en ReviuDescuentos (`t.me/s/`).** Del 17 al 23-dic: 0 mensajes
con "IMPUESTOS INCLUIDOS"; el 24-dic desde ~04:15 UTC: 59/59 mensajes lo traen.
El cambio exacto en Reviu: `¡Elegible para ENVÍO GRATIS!` →
`¡Elegible para ENVÍO GRATIS e IMPUESTOS INCLUIDOS!`; `¡ENVÍO GRATIS!` →
`¡ENVÍO GRATIS e IMPUESTOS INCLUIDOS!`; y en Prime `¡ENVÍO E IMPUESTOS
INCLUIDOS!` (cuando el original decía solo "Envío Gratis" con Prime).

**Cambio (solo `badges.py`, comentario de `revisar_canales.py` y pruebas;
nada del motor de ofertas se tocó).**
- `badges.py` (fuente única):
  - `BADGE_ENVIO_GRATIS = "🚚 ¡Envío GRATIS e IMPUESTOS INCLUIDOS!"`
  - `BADGE_ENVIO_ELEGIBLE = "🚚 ¡Elegible para envío GRATIS e IMPUESTOS INCLUIDOS!"`
  - `BADGE_ENVIO_PRIME = "🅿️ ¡Envío Gratis Con PRIME e IMPUESTOS INCLUIDOS!"`
  - `BADGE_ENVIO_CASILLERO` queda igual (sin impuestos incluidos: ahí el
    impuesto de importación no viene incluido en el precio).
  - `BADGES_ENVIO_ANTERIORES`: los 3 textos anteriores (prime/elegible/gratis)
    se suman a `_NUCLEOS` DESPUÉS de los nuevos, para que `detectar_envio()`
    siga reconociendo mensajes viejos ya guardados (pendientes/aprobados) y
    los nuevos; los nuevos ganan cuando el texto los trae. `oferta_radar.py`
    sigue leyendo `shipping` igual (prime/elegible/gratis/casillero).
- `revisar_canales.py`: `reescribir_texto()` escribe la insignia nueva por
  venir de `badges.py` (sin cambios de lógica); solo se actualizó un
  comentario que citaba el texto viejo.

**Pruebas.** Nuevo `test_badges.py` (10 pruebas): las 3 insignias nuevas
avisan "IMPUESTOS INCLUIDOS", casillero no; `detectar_envio` con insignias
nuevas; retrocompatibilidad exacta con las 3 anteriores (con emoji y sin
emoji/tildes); sin insignia devuelve None; y `reescribir_texto` publicado
lleva la insignia nueva en gratis, elegible y Prime (con la línea de prueba
gratis de Prime), y casillero sin impuestos. Se actualizó la aserción de
`test_cupones.py` al texto nuevo. Suite completa: 78/78 OK.

**Pendiente.** Evaluar leer las ofertas de ElPromoHunter: desde el 23-dic sus
links de Amazon son `https://elph.site/<código>` → redirige a
`https://www.elpromohunter.com/oferta/<id>` → el link real de tienda está en
la página (`Ver oferta en Amazon →` → `https://link.amazon/<ASIN>`). El bot
hoy solo resuelve tiendas y acortadores conocidos, por eso las salta
(`[SKIP] No se pudo resolver un link de tienda válido`). No implementado aún.
(Implementado en §13.20.)

## 13.20 Soporte para links de ElPromoHunter (`elph.site` / `elpromohunter.com`)

**Motivo.** Desde el 23-dic-2026 ElPromoHunter comparte sus ofertas de Amazon
con `https://elph.site/<código>` (302 a
`https://www.elpromohunter.com/oferta/<id>?utm_source=telegram`), además de
`meli.la` (MercadoLibre). El bot no conocía ni el acortador ni la página, por
eso las ofertas de Amazon de ese canal se descartaban.

**Verificado en vivo (24-dic-2026, lectura pública de
`https://t.me/s/ElPromoHunter`).** 19 códigos de la portada probados: todos
`elph.site/<código>` → 200 en `elpromohunter.com/oferta/<id>`. La página trae
el botón principal `<a class="btn-primary ..."
href="https://link.amazon/<código>">Ver oferta en Amazon →</a>`; las
recomendaciones usan `class="dealcard-cta"` con `Ver oferta ›` y un JSON RSC
del `deal` con `"enlace_afiliado": "https://link.amazon/<código>"`,
`"enlace": "https://www.amazon.com/dp/<ASIN>"` y `"asin"`. El código de
`link.amazon/<código>` tiene **9 caracteres** (no es un ASIN): al seguirlo
redirige a `https://www.amazon.com/dp/<ASIN de 10>` (ej. `elph.site/uggzpT`
→ oferta 98213 → `link.amazon/B0f2cxQnO` → `amazon.com/dp/B0GYYYNPKK`).
Con el helper real ya implementado se repitió en vivo con `uggzpT`, `YKf5Wd`
y `6zg5tm` → `amazon.com/dp/B0GYYYNPKK`, `B0BTZB7F88` y `B0D6NN87T8`.

**Cambio (solo `revisar_canales.py`; motor de cálculo/reglas intacto).**
- Helpers y regex nuevos (~L250–335): `_es_link_de_amazon`, 
  `_href_principal_elph(pagina)` con prioridad:
  1. ancla `class="btn-primary"` (regex en orden normal e invertido) si su
     `href` es de Amazon;
  2. ancla cuyo texto normalizado es "ver oferta en amazon" y `href` de
     Amazon;
  3. JSON RSC: primero `"enlace_afiliado"`, luego `"enlace"`, validando que
     sea de Amazon.
  Si nada sirve devuelve `None` (nunca se inventa un link).
- `_limpiar_link_elph(link)`: `requests.get` con `HEADERS`, timeout 20 y
  `allow_redirects=True`; exige 200; extrae el href principal y delega en
  `_limpiar_link_amazon_corto(href)` (que sigue el redirect una vez hasta el
  `/dp/<ASIN>` de 10). Ante no-200, error de red o página sin link de Amazon
  avisa (`[WARN]`/`[SKIP]`) y devuelve `None`.
- `_ACORTADORES_ELPH = {"elph.site", "elpromohunter.com"}` +
  `_es_acortador_elph(link)` (normaliza `www.`). `detectar_dominio_tienda()`
  devuelve `"amazon."` para esos hosts. `limpiar_link_tienda()` llama a
  `_limpiar_link_elph` en la rama Amazon antes de exigir ASIN en la URL.
  `_segundo_link_tienda()` incorpora `and not _es_acortador_elph(link)` en la
  condición de Amazon US: como segundo link ya no se descarta por no ser host
  de `amazon.com`, se resuelve y compite como otro producto (con una petición
  HTTP extra si se usa).
- No cambia el manejo de `link.amazon` directo, `amzn.to`, `meli.la` ni
  `amazon.com/dp/<ASIN>`.

**Pruebas.** Nuevo `test_elph.py` (14 pruebas, sin red real: `requests.get`
parcheado): `detectar_dominio_tienda`/`_es_acortador_elph` para `elph.site` y
`www.elpromohunter.com` sin afectar acortadores conocidos; resolución desde el
botón principal (2 peticiones y URLs exactas, sigue redirects); respaldo por
ancla con texto "Ver oferta en Amazon" (ignora recomendaciones); respaldo por
JSON RSC con `enlace_afiliado` y con `enlace` solo; HTML sin link de Amazon →
`None`; no-200 → `None`; excepción de red → `None` sin reventar;
`link.amazon/B08y6Y6VPX` directo y `amazon.com/dp/...` no hacen ninguna
petición; `_segundo_link_tienda` acepta un `elph.site` de otro producto y
rechaza el mismo ASIN. Suite completa: **92/92 OK**.

**Pendiente.** Correr el workflow en producción y confirmar en los logs que
las ofertas de Amazon de ElPromoHunter dejan de saltarse (y que el costo de
las 2 peticiones extra por link elph es aceptable).

## 13.21 Precio con IVA / importación / envío explicado en el mensaje (24-dic-2026)

**Motivo.** ElPromoHunter (Amazon) manda, además del precio base, una línea
con el monto que la persona paga de verdad, en tres formatos:
`🧾 Precio con IVA: $40.507 COP`, `✈️ Total + importación: $1.373.692 COP`
y `🚚 Total + envío: $531.841 COP` (leído en vivo de `t.me/s/ElPromoHunter`,
24-dic-2026: en 280 mensajes había 58 con "Total + importación", 21 con
"Total + envío" y 6 con "Precio con IVA"). "Total + importación" y
"Total + envío" ya se usaban como precio; **"Precio con IVA" no**: el bot
publicaba el precio base y encima la insignia "e IMPUESTOS INCLUIDOS" (se
contradecía). Además, los mensajes con "Total + ..." salían sin ninguna
nota que aclarara que el monto ya incluye importación / envío.

**Cambio (solo `revisar_canales.py` y prueba nueva; motor de ofertas intacto).**
- `_RE_PRECIO_CON_IVA` (nuevo) reconoce `Precio con IVA`, `Precio con
  impuestos`, `Total con IVA`, `Total con impuestos` e `IVA/impuestos
  incluido(s):` seguidos de un monto. Tiene prioridad sobre
  `_RE_PRECIO_TOTAL` (`Total + importación/envío`, `Envío incluido`...).
- `_match_precio_total()` y `nota_precio_incluido()` (nuevos):
  `extraer_precio()` usa el monto total (IVA / importación / envío) y
  `nota_precio_incluido()` devuelve la línea que lo explica:
  `🧾 El precio incluye IVA`, `✈️ El precio incluye importación` o
  `🚚 El precio incluye envío` (None si el mensaje no trae ninguna).
- `reescribir_texto()`: justo debajo de `💸 Precio: ...` agrega esa nota en
  SU PROPIA línea (no toca la línea de precio: Oferta Radar, el badge de la
  foto y el digest cortan en `(` o leen el texto completo sin conflicto).
  El `(antes $...)` sigue igual (solo si el "original" escrito por el canal
  es mayor que el precio mostrado).

**Pruebas.** Nuevo `test_precio_impuestos.py` (11 pruebas, con mensajes
reales 100154, 100169, 100161 y 100180): `Precio con IVA` manda sobre el
precio base (~$42.100 en vez de ~$21.500; ~$181.500 en vez de ~$142.500),
nota de IVA / importación / envío en el mensaje publicado, mensaje normal
sin nota, la insignia "IMPUESTOS INCLUIDOS!" no se confunde con "Precio con
IVA", `IVA incluido: $X` también cuenta, y Oferta Radar lee el precio con
IVA (42100 COP), el total con importación (1424600 COP), el cupón y el
shipping ("elegible") sin cambios. Suite completa: **103/103 OK**.

**Oferta Radar / digest / badge.** Sin cambios de formato para ellos: la
línea `💸 Precio: ...` conserva su estructura (`~$X COP (antes $Y COP)`) y
la nota va aparte. Lo único que cambia para Oferta Radar es el VALOR del
precio en las ofertas con "Precio con IVA": ahora recibe el precio con IVA
(el que se publica) en vez del precio base.

**Pendiente.** Correr el workflow en producción y confirmar en los logs /
canal que las ofertas con "Precio con IVA" salen con el monto con IVA y su
nota.

## 13.22 "IMPUESTOS INCLUIDOS" solo si el original lo menciona (24-dic-2026)

**Motivo.** Salió una oferta de MercadoLibre (TV Hisense 50U6ESV, canal
original de ElPromoHunter) con la insignia `🚚 ¡Envío GRATIS e IMPUESTOS
INCLUIDOS!`, pero el mensaje original solo decía `Envio Gratis`: no
mencionaba impuestos, IVA ni importación. El dueño pidió: "si no sale que
impuestos o IVA o importación no lo pongas".

**Cambio (solo `badges.py`, `revisar_canales.py` y pruebas).**
- `badges.py`: se agregan las versiones SIN la coletilla
  `BADGE_ENVIO_GRATIS_SIN_IMPUESTOS = "🚚 ¡Envío GRATIS!"`,
  `BADGE_ENVIO_ELEGIBLE_SIN_IMPUESTOS = "🚚 ¡Elegible para envío GRATIS!"` y
  `BADGE_ENVIO_PRIME_SIN_IMPUESTOS = "🅿️ ¡Envío Gratis Con PRIME!"` (son los
  mismos textos anteriores). `BADGES_ENVIO_ANTERIORES` ahora las referencia y
  `detectar_envio()` sigue reconociendo ambas versiones (con y sin
  impuestos) para Oferta Radar y mensajes viejos guardados.
- `revisar_canales.py` → `extraer_badges()`: calcula
  `menciona_impuestos` con `\bimpuestos?\b|\biva\b|\bimportaci[oó]n\b`
  sobre el texto original normalizado (sin tildes). Si aparece alguna de esas
  palabras usa la insignia CON `e IMPUESTOS INCLUIDOS`; si no, usa la versión
  SIN la coletilla. Casillero sigue igual (nunca dice impuestos). El chequeo
  de "Oferta Prime sin mención de envío" y el enlace de prueba gratis de
  Prime ahora reconocen también la versión sin impuestos.
- No se toca el monto del precio ni la nota de §13.21 (`El precio incluye
  IVA / importación / envío`): eso sigue saliendo solo cuando el original
  trae "Precio con IVA" / "Total + importación" / "Total + envío".

**Pruebas.** `test_badges.py` actualizado (21 pruebas): sin mención de
impuestos las insignias salen sin la coletilla (gratis, elegible y Prime, y
el enlace de prueba de Prime se conserva); con "Impuestos incluidos",
"Precio con IVA" o "Total + importación" sí sale con "IMPUESTOS INCLUIDOS";
"privada" no se confunde con "IVA"; casillero nunca lo dice; y el caso real
del TV Hisense de MercadoLibre sale con `🚚 ¡Envío GRATIS!` sin "IMPUESTOS
INCLUIDOS". `test_cupones.py` actualizado al texto sin impuestos (el original
solo dice "Envio Gratis"). Suite completa: **109/109 OK**.

**Pendiente.** Confirmar en producción que la próxima oferta de MercadoLibre
(o cualquier canal que solo diga "Envío Gratis") sale con `🚚 ¡Envío GRATIS!`
y que las de ElPromoHunter con "Precio con IVA" / "Total + importación"
conservan su insignia con "IMPUESTOS INCLUIDOS".

## 13.23 Bloqueo temporal de cupones agotados por comando del admin (24-dic-2026)

**Motivo.** Los cupones de MercadoLibre se agotan rápido (ej. `JOJOJO` en las
ofertas de República de Descuentos del 24-dic) y el bot seguía publicando
ofertas con ese cupón. El dueño pidió poder avisarle al bot que un cupón
está agotado para bloquearlo unas horas (3 h), y reactivarlo con un mensaje
simple si vuelve a estar disponible.

**Comandos (solo desde `ADMIN_CHAT_ID`, mensaje de texto al bot; puede ser
suelto o respuesta a una oferta):**
- `agotado JOJOJO` → bloquea `JOJOJO` **3 h** (`HORAS_BLOQUEO_CUPON` en
  `config.py`). También acepta `agotar`, `expirado`, `expiró`, `bloquear`,
  `cupón agotado JOJOJO`, `cupón JOJOJO agotado`, `código JOJOJO agotado`.
  Duración opcional: `agotado JOJOJO 6h` (horas 0 < x ≤ 72).
- `activo JOJOJO` → lo reactiva al instante. También `reactivar`,
  `desbloquear`, `cupón activo JOJOJO`, `cupón JOJOJO activo`.
- El bot responde en el chat del admin: `🚫 Cupón JOJOJO bloqueado por 3 h...`
  (y cuántas ofertas quitó de la cola) o `✅ Cupón JOJOJO reactivado...`.

**Cambio.**
- Nuevo `cupones_bloqueados.py` (fuente única): lee/escribe
  `data/cupones_bloqueados.json` (`{CODIGO: expira_epoch}`), normaliza
  códigos a MAYÚSCULAS, valida `[A-Z0-9-]{3,20}` (no bloquea porcentajes
  genéricos como `20%` ni `Seleccionable 29%`), vence solo por tiempo y
  expone `parsear_comando`, `bloquear_cupon`, `reactivar_cupon`,
  `cupon_bloqueado`, `bloqueados_activos`.
- `config.py`: `HORAS_BLOQUEO_CUPON = 3`.
- `revisar_canales.py` → `preparar_oferta()`: extrae los cupones apenas
  normaliza el texto; si alguno está bloqueado, descarta la oferta **antes
  de resolver links/imágenes** (`[SKIP] ... cupón X bloqueado (agotado)`,
  cuenta `registrar_descarte("cupon_agotado")`) y avanza el puntero del canal
  como cualquier descarte. Las ofertas manuales del admin (`Manual:`) siguen
  sin bloquearse, igual que con duplicados. El dict preparado ahora lleva
  `cupones` y `enviar_para_revision()` lo guarda en el pendiente.
- `aprobaciones.py` → `revisar_actividad_admin()`: procesa los comandos de
  cupones antes de los casos de URL/fotos/respuestas. Al bloquear, quita de
  `pendientes_revision.json` las ofertas que usen ese cupón y avisa. Al
  aprobar (botón `Publicar`, respuesta `si`, o auto-publicación de Éxito en
  `_exito_publicar`), si la oferta usa un cupón bloqueado **no se publica** y
  se avisa (`🚫 No se publicó: el cupón X está bloqueado...`). Cubre también
  pendientes viejos sin el campo `cupones`: saca los códigos de la línea
  `🏷️ Cupón: ...` del mensaje guardado.
- `.github/workflows/revisar.yml`: agrega `data/cupones_bloqueados.json` a la
  lista de archivos de estado que se versionan tras cada corrida (solo si
  existe). El archivo se crea con el primer comando `agotado`.
- **Alcance:** el bloqueo aplica a ofertas nuevas escaneadas y a ofertas en
  cola de revisión; no borra ofertas ya publicadas. El bot lee los comandos
  al inicio de la próxima corrida (no en tiempo real). Si el cupón se
  reactiva antes de las 3 h, `activo CODIGO` lo libera en la siguiente
  corrida.

**Pruebas.** Nuevo `test_cupones_bloqueados.py` (17 pruebas, sin red):
comandos de bloquear/reactivar (variantes y horas), textos que NO son
comando (`producto agotado`, `cupon: JOJOJO`, `20%`, horas inválidas),
bloqueo por defecto de 3 h y vencimiento exacto, horas personalizadas,
persistencia en archivo, reactivar, normalización a mayúsculas, rechazo de
códigos genéricos, `preparar_oferta` descarta oferta de cupón bloqueado sin
resolver link y cuenta el descarte, oferta manual no se bloquea, bloqueo
vencido no aplica, y `revisar_actividad_admin` con Telegram simulado:
`agotado JOJOJO` bloquea 3 h y quita de la cola solo las ofertas de ese
cupón, `agotado JOJOJO 6h` usa 6 h, `activo JOJOJO` lo libera, botón
Publicar y respuesta `si` no publican oferta con cupón bloqueado y avisan,
y pendiente viejo sin `cupones` se reconoce por su línea `🏷️ Cupón:`.
Suite completa: **126/126 OK**.

**Pendiente / uso real.**
- Cuando un cupón se agote: mandar al bot `agotado JOJOJO` (3 h por defecto);
  si vuelve antes de tiempo: `activo JOJOJO`.
- Confirmar en producción en la próxima corrida con cupón agotado que: (a)
  el bot responde con el aviso de bloqueo, (b) las ofertas nuevas de ese
  cupón salen como `[SKIP] ... cupón ... bloqueado (agotado)`, y (c)
  `data/cupones_bloqueados.json` aparece versionado en el commit
  `Actualiza estado` y se mantiene entre corridas.

## 13.24 Pausa temporal del canal `ofertu` (26-dic-2026)

**Motivo.** A pedido del dueño: las ofertas de `ofertu` no están teniendo en
cuenta el precio con IVA/importación, así que se deja por fuera del escaneo
hasta nuevo aviso.

**Cambio.** Solo `config.py`: se comenta `"ofertu"` dentro de
`CANALES_ORIGEN` (igual que la pausa del 2-dic-2026). Se conservan su cupo en
`CUOTA_POR_CANAL` y su avance en `data/ultimo_id.json`, para retomarlo donde
quedó cuando se reactive. No se toca el motor de ofertas ni los demás canales.

**Efecto.** En la próxima corrida `revisar_canales.py` ya no lee mensajes de
`ofertu` (el log dirá `[INFO] ofertu: sin mensajes nuevos` o no aparecerá en
el repaso; las ofertas nuevas de ese canal dejan de entrar). Las 6 ofertas de
`ofertu` que ya estaban en `data/pendientes_revision.json` se vencen solas en
≤24 h y no se publican si no se aprueban.

**Pruebas.** Suite completa: **126/126 OK**; `py_compile` OK.

**Estado.** Cambio local listo; pendiente de OK para commit y push.

## 13.25 Reactivación del canal `ofertu` (27-dic-2026)

**Motivo.** A pedido del dueño: las ofertas de `ofertu` ya no dicen IVA ni
importación en el texto, pero los valores que publica el canal ya concuerdan
con impuestos/importación incluidos. Se vuelve a incluir en el escaneo.

**Cambio.** Solo `config.py`: se descomenta `"ofertu"` dentro de
`CANALES_ORIGEN` y se actualiza el comentario. Se conservan su cupo
(`CUOTA_POR_CANAL["ofertu"] = 8`) y su avance en `data/ultimo_id.json`
(`ofertu`: 18619), así que retoma justo donde quedó. No se toca el motor de
ofertas ni los demás canales.

**Efecto.** En la próxima corrida `revisar_canales.py` vuelve a leer
`ofertu`. Los mensajes acumulados de la pausa con más de 6 h
(`MAX_ANTIGUEDAD_OFERTA_HORAS`) se descartan solos sin gastar cupo y el
puntero avanza hasta los recientes. Como el texto de `ofertu` no menciona
IVA/impuestos/importación, las ofertas salen sin la nota "El precio incluye
..." y sin la coletilla "e IMPUESTOS INCLUIDOS" en la insignia de envío
(§13.22); el precio se toma tal cual lo escribe el canal (ya en COP, §13.21).

**Pruebas.** `py_compile` OK; suite completa: **126/126 OK**.

**Estado.** Cambio local listo; commit y push hechos.

**Pendiente.** Confirmar en la próxima corrida de producción que aparecen
ofertas nuevas de `ofertu` y que los precios/insignias salen como se espera.

## 13.26 Precio más claro: nota "Este precio ya incluye…" sin repetir impuestos (27-dic-2026)

**Motivo.** A pedido del dueño: que el mensaje final se entienda mejor.
Antes el bot podía avisar de impuestos dos veces y con palabras distintas:
la nota bajo el precio decía "El precio incluye IVA" y la insignia de envío
seguía diciendo "e IMPUESTOS INCLUIDOS". Además, si el canal escribía
"Precio con impuestos" (no "IVA"), la nota igual decía "IVA".

**Cambio (`revisar_canales.py`).**
- Textos de la nota (`NOTAS_PRECIO_INCLUIDO`): ahora dicen
  "🧾 Este precio ya incluye IVA" / "🧾 Este precio ya incluye impuestos" /
  "✈️ Este precio ya incluye importación" / "🚚 Este precio ya incluye envío".
- `_match_precio_total` distingue `"iva"` de `"impuestos"` según la palabra
  que escribió el canal (si la etiqueta contiene "impuesto" → `"impuestos"`;
  si no → `"iva"`). Se mantiene la prioridad de "Precio con IVA/impuestos"
  sobre "Total + importación/envío" y nunca se suma nada.
- `extraer_badges(texto_original, impuestos_ya_avisados=False)`: cuando la
  nota ya avisa de IVA, impuestos o importación (cualquier tipo salvo
  `"envio"`), la insignia de envío se escribe en su versión
  `_SIN_IMPUESTOS` y no repite "e IMPUESTOS INCLUIDOS". Si la nota es de
  envío, la insignia sí conserva "e IMPUESTOS INCLUIDOS" cuando el original
  lo menciona. Si no hay nota, todo sigue como en §13.22.

**Efecto.** `💸 Precio: ~$42.100 COP (antes $61.300 COP)` →
`🧾 Este precio ya incluye IVA` → insignia de envío sin coletilla de
impuestos. Si el canal dijo "impuestos", la nota dice "impuestos". Oferta
Radar y `detectar_envio()` no cambian (siguen leyendo la línea de precio y
reconocen ambas versiones de insignia).

**Pruebas.** `test_precio_impuestos.py` y `test_badges.py` actualizados
(textos nuevos, insignia sin repetir impuestos, caso "impuestos", caso
"envío" que conserva impuestos, y prueba directa de
`impuestos_ya_avisados`). `py_compile` OK; suite completa: **131/131 OK**.

**Estado.** Cambio local listo; commit y push hechos.

## 13.27 Lista negra: tazones (27-dic-2026)

**Motivo.** A pedido del dueño: seguían llegando ofertas de tazones.
`"taza"` ya estaba en la lista negra desde el 2026-12-03, pero "tazón" y
"tazones" son palabras distintas y no se bloqueaban.

**Cambio (`config.py`).** Se agregó `"tazon"` a `PALABRAS_NO_AUTO` en una
sección nueva "Pedido del dueño (2026-12-27)". El título se normaliza sin
tildes y en minúsculas antes de comparar, así que `"tazon"` atrapa por
substring "tazón", "tazones", "tazona" y "tazonas". No choca con "taza" ni
con la excepción de cafeteras (`_RE_TAZA_CAFETERA`, que solo aplica a
`"taza"`): "Cafetera de goteo 12 tazas" sigue permitida.

**Textos (`aprobaciones.py`).** Los avisos al admin decían "Lista negra
(ropa interior/lencería)", lo que confundía al ver una oferta de vajilla
bloqueada. Ahora dicen "ropa interior, vajilla y otros temas bloqueados".

**Efecto.** Títulos con tazón/tazones/tazonas ya no se auto-publican ni se
mandan como oferta normal: caen en la lista negra y, si tienen foto y
precio, van a revisión manual con el aviso correspondiente. Si el dueño
toca Publicar, se publica igual que cualquier oferta en lista negra.

**Pruebas.** Nuevo `test_lista_negra.py` (6 pruebas): bloquea tazón,
tazones y tazonas; permite cafetera con "12 tazas"; mantiene bloqueada la
taza de mesa; no bloquea productos de tecnología ni bolsos. Suite
completa: **137/137 OK**.

**Estado.** Cambio local listo; commit y push hechos.

## 13.28 "Impuestos incluidos" en su propia línea, como la nota de IVA (28-dic-2026)

**Motivo.** A pedido del dueño: la coletilla `e IMPUESTOS INCLUIDOS` pegada
a la insignia de envío se veía fea. Quiere que los impuestos se avisen en
una línea aparte debajo del precio, igual que la nota de IVA.

**Cambio (`badges.py`, `revisar_canales.py`, pruebas).**
- `badges.py`: las insignias de envío (`BADGE_ENVIO_PRIME`,
  `BADGE_ENVIO_ELEGIBLE`, `BADGE_ENVIO_GRATIS`) vuelven a su texto limpio
  sin `e IMPUESTOS INCLUIDOS`. Las versiones viejas con la coletilla quedan
  como `*_CON_IMPUESTOS` y en `BADGES_ENVIO_ANTERIORES` solo para que
  `detectar_envio()` siga reconociendo mensajes viejos guardados.
- `revisar_canales.py` → `nota_impuestos_por_envio(texto_original)`: si el
  original menciona impuestos/IVA/importación junto al envío y NO hay ya una
  nota de precio que lo diga, devuelve la misma nota de siempre
  (`🧾 Este precio ya incluye impuestos` / `... IVA` / `✈️ ... importación`)
  usando la palabra que escribió el canal. `extraer_badges()` ya no recibe
  `impuestos_ya_avisados` ni pega impuestos a la insignia.
- `reescribir_texto()`: imprime esa nota en su propia línea justo debajo del
  precio y antes de la insignia de envío, sin repetirla si la nota de precio
  ya habla de IVA/impuestos/importación. Casillero no la lleva (ahí el
  impuesto de importación no viene incluido). Si la nota de precio es solo
  de envío y el original también menciona impuestos, salen las dos líneas.

**Efecto.** Antes: `💸 Precio: ~$36.500 COP` →
`🚚 ¡Elegible para envío GRATIS e IMPUESTOS INCLUIDOS!`. Ahora:
`💸 Precio: ~$36.500 COP` → `🧾 Este precio ya incluye impuestos` →
`🚚 ¡Elegible para envío GRATIS!`.

**Pruebas.** `test_badges.py` y `test_precio_impuestos.py` actualizados
(insignias limpias, nota en línea aparte, retrocompatibilidad con insignias
viejas, sin repetición cuando ya hay nota de IVA/impuestos/importación).
`py_compile` OK; suite completa: **137/137 OK**.

**Estado.** Cambio local listo; pendiente de aprobación para push.

## 13.29 Cabecera compacta: título en negrita y calificación corta (28-dic-2026)

**Motivo.** A pedido del dueño (único punto que eligió de la propuesta
estética): quitar las etiquetas repetidas para que el post se lea más
rápido. Antes: `📦 <b>Producto:</b> Título` y
`⭐️ Calificación: 4.6 (191)`. Ahora: `📦 <b>Título</b>` y `⭐️ 4.6 (191)`.

**Cambio.**
- `revisar_canales.py` → `reescribir_texto()`: arma la cabecera nueva. El
  título sigue escapado para HTML y en negrita; si no hay título usa
  `Oferta encontrada` en negrita. La calificación va sola, sin etiqueta.
- Lectores actualizados para aceptar formato nuevo y viejo (los pendientes
  ya guardados conservan el formato anterior):
  - `oferta_radar.py`: `_RE_PRODUCTO` y `_RE_CALIFICACION`.
  - `digest_whatsapp.py`: `_RE_TITULO`.
  - `estadisticas.py`: `_registrar_aprobacion_detalle()`.
  - `aprobaciones.py`: edición manual del título (`titulo: ...` o texto
    suelto) reemplaza ambos formatos y escribe el nuevo; el fallback para
    insertar precio/cupón cuando falta la línea también reconoce ambos.
- No se tocó el link, el precio, las insignias, los cupones, los filtros,
  `data/`, Supabase, Facebook, cron ni el logo/imagen.

**Pruebas.** Nuevo `test_cabecera_compacta.py` (7 pruebas): cabecera nueva,
título de respaldo, lectura nueva y vieja en Oferta Radar/digest/estadísticas.
`py_compile` OK; suite completa: **144/144 OK**.

**Estado.** Subido a `main` (commit `cb04e745`).

## 13.30 Títulos y hashtags limpios, cupones claros y "Calificación:" de vuelta (28-dic-2026)

**Motivo.** A pedido del dueño: implementar los puntos 3 y 4 de la propuesta
(limpiar títulos/hashtags y separar el cupón que se copia del que se
selecciona en la página) y devolver la palabra "Calificación:" junto a las
estrellas.

**Cambio.**
- `revisar_canales.py`:
  - `limpiar_titulo()`: quita "- CUPÓN", "CUPÓN" o "CÓDIGO:" al inicio o al
    final, separadores sueltos y espacios repetidos; no traduce ni cambia
    marcas. `reescribir_texto()` lo aplica al título final.
  - `generar_hashtags()`: mira primero el título y solo después el texto
    original. "perro" y "gato" sueltos ya no cuentan como `#Mascotas`; nueva
    categoría `maquillaje` (`#Belleza #Maquillaje` para labiales). Los
    hashtags reusados del canal quedan con mayúscula inicial
    (`#salud` -> `#Salud`).
  - Cabecera: `⭐️ Calificación: 4.6 (191)` (se conserva el título compacto
    `📦 <b>Título</b>`, sin "Producto:").
  - Cupones con `_armar_lineas_cupon()`: los códigos van en
    `🏷️ Código de cupón: <code>...</code>` y lo seleccionable/porcentaje en
    `🎟️ En la página: selecciona el cupón del 15%`. Si hay ambos, van en
    líneas separadas; el mínimo de compra queda pegado al código.
- Lectores compatibles con formato nuevo y viejo:
  - `oferta_radar.py`: arma el mismo `coupon` de antes
    (`Seleccionable 15% + 4BVU7QF5`).
  - `digest_whatsapp.py`: lee código y página nuevos.
  - `aprobaciones.py`: `_cupones_de_oferta()`, `_pendiente_tenia_cupon()` y
    edición manual de cupón reemplazan/borran ambos formatos.
- No se tocó link, precio, insignias, filtros, `data/`, Supabase, Facebook,
  cron, logo/imagen ni cupos.

**Pruebas.** Actualizadas `test_cabecera_compacta.py`, `test_cupones.py`,
`test_nombres_categorias.py`, `test_cupones_bloqueados.py` y
`test_digest_whatsapp.py`. `py_compile` OK; suite completa: **153/153 OK**.

**Estado.** Subido a `main` (commit `3f6a91fd`).

## 13.31 Sartenes y utensilios de cocina en #Hogar #Cocina (28-dic-2026)

**Motivo.** Una oferta de "Juego de 3 sartenes antiadherentes Lunalua" salió
con `#ad #Tecnologia`: la palabra "sartén/sartenes" no estaba en la categoría
de hogar y el bot terminó reusando el hashtag original del canal.

**Cambio (`revisar_canales.py`).** Se agregaron a `hogar` las palabras de
ollas, sartenes y utensilios de cocina: `sarten`, `sartenes`, `cacerola`,
`cacerolas`, `wok`, `cuchillo`, `cuchillos`, `tabla de picar`, `cubiertos`,
`utensilios de cocina`, `bateria de cocina`, `plato`, `platos`, `bowl`,
`vaso`, `vasos`.

**Pruebas.** Nuevo caso en `test_nombres_categorias.py` para las sartenes.
`py_compile` OK; suite completa: **154/154 OK**.

**Estado.** Cambio local en commit `5ba49a14`; pendiente de aprobación para push.

## 13.32 Revisión de hashtags en varias categorías (28-dic-2026)

**Motivo.** A pedido del dueño, revisar que los hashtags queden bien en varias
categorías y no solo en las sartenes. Se probó el clasificador contra los
títulos reales de `data/aprobadas.json` y `data/pendientes_revision.json`.

**Cambio (`revisar_canales.py`).**
- `_categoria_hashtags()`: normaliza también las palabras clave con
  `_sin_tildes` (antes "muñeca"/"pañal" nunca coincidían) y da más peso a las
  frases de varias palabras que a una palabra suelta; así "caminadora...
  monitor" queda en fitness y no en computo, o "para perro" gana a "abrigo".
- Categorías corregidas/ampliadas:
  - `audio`: `altavoces`, `bocina`, `parlante`, `torre de sonido`,
    `headphones`, `noise cancelling`.
  - `gaming`: `gamepad`, `hyperx`, `game console`, `controlador de juegos`,
    `control inalambrico`.
  - `celulares`: `tableta(s)`, `magsafe`, `cartera magsafe`, `estabilizador`.
  - `computo`: `mini pc`, `ddr4/ddr5`, `monitor de juegos`, `camara(s)`,
    `camara digital/accion/deportiva`, `tripode`, `grabadora de voz`,
    `regleta`, `multitoma`, `protector de sobretensiones`, `microsd`,
    `marco de fotos digital`, `kindle`.
  - `seguridad`: `camara de timbre`, `timbre de video`, `tracker`.
  - `televisores` (nueva): `televisor`, `smart tv`, `roku tv`, `fire tv`.
  - `hogar`: ollas/sartenes/utensilios, `sandwichera`, `waflera`, `nevera`,
    `nevecon`, `vajilla`, `cubiertos`, `tabla de cortar`, `contenedor`,
    `almacenamiento`, `estante`, `alfombra`, `lampara`, `navidad`, `comedor`,
    `botella`, `termo`, `trapeador`, `aspirador`, `ducha`, `calentador`,
    `vaporera`, `plancha de ropa/de vapor`, `prensa panini`.
  - `maquillaje`: `rimel`, `lapiz labial`, `paleta de maquillaje`,
    `balsamos labiales`; se quitó `rubor` suelto (mandaba una prensa térmica
    "color rosa rubor" a maquillaje).
  - `belleza`: `crema hidratante/facial/corporal`, `serum/suero`,
    `protector solar`, `perfume`/`eau de toilette`, `desodorante`, `shampoo`,
    `afeitadora`, `recortadora`, `cortadora de pelo`, `rizador`,
    `plancha alisadora`, `masajeador`, `terapia de luz roja`, etc.
  - `fitness`: `creatina`, `suplemento`, `vitamina(s)`, `omega 3`,
    `walking pad`, `caminadora`, `chaleco con peso`, `gomitas de creatina`
    (gana a "gomitas... sin azúcar" de alimentos).
  - `deportes`: `boxeo`, `maquina de boxeo`, `tenis de mesa`, `raqueta de
    tenis`, `natacion`, `voleibol`, `patineta`.
  - `calzado`: `botines de futbol`, `guayos`, `sandalia`, `tacones`, etc.
  - `moda`: `boxer(s)`, `calzoncillos`, `sueter`, `cardigan`, `lenceria`,
    `tankini`, `bandolera`, `anillos`, `joyeria`, `impermeable`.
  - `mascotas`: solo frases con contexto (`para perro/gato`,
    `fuente de agua para gatos`, `abrigo para perro`); ya no `gato`/`perro`
    sueltos ni `niño(s)`/`niña(s)` en juguetes.
  - `juguetes`: `funko`, `figura de vinilo`, `hot wheels`, `nerf`,
    `pistolas de burbujas`, `auto/coche rc`, `carro de control remoto`,
    `disfraz`, `play-doh`, `lego`, `trompo`, `camara infantil`.
  - `manualidades` (nueva): `cricut`, `prensa termica`, `resina`, `crochet`,
    `costura`, etc.
  - `oficina`: `etiquetadora`, `laminadora`, `escuela`, `escritorio pequeño`,
    `silla ergonomica`, `impresora`, `proyector`.
  - `herramientas`: `hidrolavadora`, `inflador de neumaticos`, `taladro`,
    `juego de herramientas`, `detector de metales`, `lavadora a presion`,
    `pistola para pintar`.
  - `automotriz`: `alforjas`, `maletero`, `baul`, `carplay`, `android auto`,
    `pantalla para coche/automovil`, `dash cam`/`camara de tablero`,
    `casco de motocross`, `llantas`, `aceite de motor`.
  - `bebes`: `pañal`, `biberon`, `cuna`, `andador`, `monitor de bebe`,
    `asiento de entrenamiento` / `para ir al bano` (antes una bacinilla de
    entrenamiento salía como `#Fitness` por "entrenamiento").
  - `bebidas` (nueva): `aguardiente`, `cerveza`, `vino`, `licor`, `gaseosa`.
  - `alimentos`: `lacteo`, `yogur`, `queso`, `cereal`, `galleta`, `cafe`,
    `salsa`, `enlatado`, etc.
  - Ajustes extra detectados en la revisión: `molinillo` y `selladora al
    vacio` van a `hogar`; `pistola de masaje` va a `fitness` (antes caía en
    `manualidades` por la palabra "tejido"); se quitó `tejido` de
    `manualidades`.
- Resultado sobre los datos reales: de 305 ofertas aprobadas, 304 caen en
  una categoría clara (antes muchas terminaban con el hashtag del canal o
  genéricos); los 44 pendientes también quedan categorizados.

**Pruebas.** Ampliado `test_nombres_categorias.py` con casos reales de
televisor, caminadora, monitor, celular con RAM, suéter para perro, gomitas
de creatina, botines, etiquetadora, crema hidratante, HOT WHEELS, audífonos
y una tabla de casos mal clasificados (plancha de vapor, inflador, tableta,
escritorio, herramientas, controlador, auto RC, pistola de pintar, pistola
de masaje, molinillo, selladora al vacío y asiento de entrenamiento).
`py_compile` OK; suite completa: **166/166 OK**.

**Estado.** Cambio local listo; pendiente de aprobación para push.

## 13.33 Armador LOCAL para publicar a mano (29-dic-2026)

**Motivo.** El bot @Descuentos_Col_bot está bloqueado por Telegram (apelación
enviada el 29-dic-2026). Mientras esperan, el dueño necesita pasar un mensaje
de canal y recibir todo listo para copiar y pegar (texto con su link de
afiliado + imagen con precio y logo) sin usar el bot ni publicar solos.

**Cambio (nuevo, no toca el bot).**
- armar_publicacion.py: reutiliza el pipeline real del bot
  (revisar_canales.preparar_oferta con oferta Manual:local para saltar
  bloqueo de duplicados y cupones agotados) y preparar_imagen_con_logo.
  Genera el texto en formato actual (con tag de Amazon o matt_tool de
  MercadoLibre), la imagen con badge de precio + logos + redes, y guarda
  ambos en salida/ (ignorada por git). No envía nada a Telegram, Facebook,
  Oferta Radar ni Supabase. Neutraliza la escritura de
  estadisticas._guardar para no ensuciar data/.
- Modo página local (por defecto): python armar_publicacion.py abre
  http://127.0.0.1:8765 con un cuadro para pegar el mensaje, botón para
  copiar el texto y vista previa/descarga de la imagen. También
  armar_publicacion.bat para doble clic en Windows.
- Modo consola: --consola (y opcional --texto / --archivo).
- Avisos en pantalla: para Éxito recuerda que el link de Clickam es manual;
  si falta imagen o precio lo indica.
- .gitignore: agrega salida/.

**Pruebas.** Nuevo test_armar_publicacion.py (9 pruebas sin red: precio,
texto plano con links visibles, guardado de .txt/.jpg, avisos de Éxito y de
imagen faltante, error sin precio, texto vacío y no escritura en
data/estadisticas.json). py_compile OK; suite completa: **176/176 OK**.
Probado en vivo con una oferta real de Amazon: resolvió el link, puso
tag=benatechs00-20 y generó la imagen con el precio y los logos. También probado el flujo completo en el navegador (botón Armar, copiar y vista previa de imagen).

**Estado.** Cambio local listo; pendiente de aprobación para push.
