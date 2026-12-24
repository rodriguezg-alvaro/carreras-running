# Verificación de fuentes

> Paso 2 del orden de construcción (SPEC §13). Comprobado el **18/12/2026** desde un
> entorno en la nube (IP de centro de datos), con el User-Agent del proyecto
> `carreras-running/0.1 (+https://github.com/rodriguezg-alvaro/carreras-running)`
> y siempre a ~1 petición/s. **No se ha usado ningún User-Agent de navegador ni se
> ha intentado saltar ningún bloqueo.**
>
> Para repetir la prueba de accesibilidad desde los runners de GitHub Actions:
> workflow **"Comprobar fuentes"** (`.github/workflows/check-sources.yml`, se lanza a mano),
> o en local `python scripts/check_sources.py`.

## Resumen

| # | Fuente | Acceso desde la nube | robots.txt | Términos de uso | Formato | Filtro por región | Carreras Madrid | Veredicto |
|---|---|---|---|---|---|---|---|---|
| 4 | **running.life** | ✅ 200 | ✅ permite listados y `?page=` | ✅ sin cláusula anti-scraping | HTML (Livewire) + JSON-LD parcial | ✅ URL por región | **385** | **Viable – prioridad 1** |
| 4 | GoTrail.run | ✅ 200 | ✅ | ✅ (misma empresa) | igual que running.life | ✅ | 114 (todas en running.life) | Viable, pero redundante: solo para marcar `trail` |
| 1 | **Sportmaniacs** | ✅ 200 | ⚠️ el filtro de provincia (`/es/app/…`) está prohibido; listado y fichas permitidos | ✅ sin cláusula anti-scraping | HTML estático + JSON-LD `SportsEvent` en la ficha | ❌ (filtramos en local) | 6 de 176 | **Viable** |
| 3 | **Ayto. Madrid (PDF)** | ❌ 403 Akamai (incluso robots.txt) | — (inaccesible) | Datos públicos | PDF anual | Solo la capital | no medible desde aquí | **Viable con descarga manual** |
| 10 | Correrjuntos | ✅ 200 | ✅ (solo `/api/`, `/supabase/`) | ✅ sin cláusula anti-scraping | HTML (Next.js) | ❌ (58 en toda España) | ~9 | Viable, baja prioridad |
| 12 | RFEA | ✅ 200 | ✅ | No revisados a fondo | HTML + PDF | Por campeonato | Pocas | Viable, baja prioridad (validación) |
| 11 | carrerasdemontana.com | ⚠️ HTML: 403 "Checking your browser"; RSS: ✅ | ✅ permite todo | No revisados | RSS (WordPress) | ❌ texto libre | ~8/año | Opcional vía RSS, baja prioridad |
| 2 | Finishers | ✅ 200 | ✅ (prohíbe solo filtros por query) | ❌ **CGU art. 13.4 prohíben scraping y crear calendarios** | `__NEXT_DATA__` | ✅ | 38 | **Descartada** |
| 6 | RockTheSport | ✅ 200 | ⚠️ el listado se carga de `/api/` (prohibido) | ❌ **Aviso legal prohíbe la extracción** | SPA + JSON-LD por ficha | ❌ | ? (3.428 eventos en sitemap, todos los deportes) | **Descartada** (pedir permiso) |
| 5 | Ahotu | ❌ 403 reto Cloudflare (incluso robots.txt) | — | — | — | — | — | **Bloqueada** |
| 7 | Deporticket | ❌ 403 reto Cloudflare | ✅ (bloquea bots de IA, no a nosotros) | — | — | — | — | **Bloqueada** |
| 8 | Eventsthinker | ❌ conexión reiniciada (HTTPS) | — | — | — | — | — | **Bloqueada**; inscribe vía RockTheSport |
| — | datos.madrid.es | ✅ 200 | ✅ | Datos abiertos | XML | Solo la capital | 3 | Confirmado casi vacío: no usar |

## Detalle por fuente

### running.life — viable (prioridad 1)
- **URL:** `https://running.life/calendario-carreras/espana/madrid` (y `?page=N`, 20 tarjetas por página; 20 páginas → 385 carreras únicas, del 19/12/2026 a noviembre de 2027, en ~60 municipios).
- **robots.txt:** solo prohíbe `?period=`, `/xx/map/`, `/demo-` y `/go/`. La paginación está permitida.
- **Términos:** la web solo publica política de privacidad y "about"; no hay términos con prohibición de extracción. Sus datos de lugares derivan de OpenStreetMap (ODbL).
- **Formato:** HTML servidor (Laravel Livewire). Cada tarjeta trae nombre, fecha, municipio + comunidad (`Pedrezuela, Comunidad de Madrid`), y **distancias** (`<a class="label-distance">10 km</a>`). Hay un JSON-LD `ItemList` de `SportsEvent` con geo, pero **solo cubre parte de las tarjetas**: el adaptador debe leer las tarjetas HTML y usar el JSON-LD como complemento.
- **Región:** el slug de región va en la URL → parámetro `path` en `regions.yaml`. Internacional (el mismo sitio cubre muchos países).
- **Ojo:** la SPEC decía que running.life devolvía error con acceso automático; desde aquí y con nuestro UA funciona.

### GoTrail.run — viable pero redundante
- Misma plataforma que running.life (mismo robots.txt y maquetación). `https://gotrail.run/calendario-montana/espana/madrid`: 114 carreras, **las 114 también están en running.life** (mismo slug).
- Propuesta: mismo adaptador parametrizado por dominio; usarlo solo para marcar `tipo = trail` en las carreras que aparecen aquí.

### Sportmaniacs — viable
- **Listado:** `https://sportmaniacs.com/es/races?page=N` (15 páginas, 176 próximas carreras de toda España). Cada tarjeta trae nombre, fecha (`<time datetime>`) y municipio, pero no provincia.
- **Filtro por provincia:** es un formulario POST a `/es/app/search-races-by-form`, y `/es/app` está **prohibido en robots.txt**. Los parámetros GET (`?province=28`…) se ignoran. Solución: recorrer las 15 páginas, preseleccionar por municipio de la región y abrir solo esas fichas.
- **Ficha:** `/es/races/<slug>` redirige a `/es/services/inscription/<slug>`, con JSON-LD `SportsEvent`: `startDate`, `addressLocality`, **`addressRegion` (provincia)** y `offers` con precio. Las distancias están en el texto de la ficha ("7km", "0.2km"...).
- **Términos:** aviso legal de CRONO CHIP S.L. (también es Cronochip, fuente #9) centrado en datos personales; sin cláusula sobre extracción.
- **Cobertura Madrid:** solo 6 candidatas hoy (incluye una de natación y una de patinaje que habrá que filtrar). Aporta poco volumen pero buen dato de inscripción y precio.
- **Ambigüedad:** municipio con el mismo nombre en otra provincia ("Rubio (El)" es de Sevilla) → confirmar con `addressRegion` de la ficha.

### Ayuntamiento de Madrid (PDF) — descartada (19/12/2026)
- `www.madrid.es` y `sede.madrid.es` devuelven **403 de Akamai a todo**, incluido robots.txt, desde la nube. Es muy probable que pase lo mismo en GitHub Actions (IPs de Azure). La búsqueda web encontró el PDF de 2025 (`/UnidadesDescentralizadas/Deportes/Promocionales/Promocionales 2025/calendarioCarreras/Ficheros/calendarioCarreras.pdf`); el de 2027 aún no parece publicado.
- **Propuesta:** como el PDF es **anual**, descargarlo a mano cuando salga y guardarlo en `data/manual/ayto-madrid/`. El adaptador lo lee del disco con pdfplumber (`pdf_file` en `regions.yaml`). Si el workflow de Actions demuestra que sí accede, se automatiza la descarga.
- `datos.madrid.es` sí es accesible, pero el XML "Agenda próximas carreras" solo tiene 3 entradas: confirma lo que decía la SPEC.
- **Descartada en el paso 8.** El calendario oficial solo está en el conjunto de datos «Calendario de carreras urbanas. Temporada vigente» de datos.madrid.es (CC BY 4.0), que cubre la temporada **2025**. Su robots.txt prohíbe las descargas automáticas (`Disallow: /dataset/*/resource/*/download`), y el propietario comprobó a mano que no hay un PDF vigente. Si el Ayuntamiento publica uno nuevo, se puede retomar con descarga manual a `data/manual/ayto-madrid/`.

### Correrjuntos — viable, baja prioridad
- `https://www.correrjuntos.com/carreras`: 58 carreras de toda España (~9 en Madrid). Ficha con fecha, distancia, precio, participantes y un aviso explícito cuando la fecha del año siguiente no está anunciada → útil para `fecha_confirmada`.
- robots.txt solo prohíbe `/api/` y `/supabase/` para `*`. Términos de uso: regulan la app, sin cláusula de extracción.

### RFEA — viable, baja prioridad
- Ahora es `atletismorfea.es` (rfea.es redirige). `/calendario` accesible; hay PDFs de calendario. Solo carreras homologadas: sirve para validar, no para cobertura.

### carrerasdemontana.com (FMM) — opcional
- La portada devuelve un reto "Checking your browser" (403) a nuestro UA, pero robots.txt lo permite todo y el **RSS `/feed/` responde 200**. Si se integra, vía RSS. Texto libre y ~8 pruebas/año.

### Finishers — descartada por términos de uso
- Técnicamente sería la más fácil (`__NEXT_DATA__` con 38 eventos estructurados en Madrid, coordenadas, disciplina y estado `confirmed`/`tba`), pero sus **CGU** (`legal.finishers.com/finishers/cgu`, art. 13) dicen:
  - 13.4: prohibido "extraire, copier, collecter ou indexer les contenus ou les données de la Plateforme au moyen de robots, crawlers, scrapers…" y "constituer, d'enrichir ou d'exploiter une base de données, un calendrier, un comparateur… à partir de ces contenus".
  - 13.3: se oponen expresamente a la minería de textos y datos.
- Según CLAUDE.md ("si una fuente lo prohíbe, no se usa"), **queda fuera**. Se puede usar a mano para la auditoría de cobertura (paso 8) o pedirles permiso.

### RockTheSport — descartada (salvo permiso)
- La web pública es `web.rockthesport.com`. El listado `/es/allEvents` se pinta en el navegador a partir de `/api/`, **prohibido en robots.txt**. Las fichas (`/es/event/<slug>`) sí están permitidas y tienen JSON-LD `SportsEvent` con lugar, geo, precio y estado, y el sitemap lista 3.428 eventos de todos los deportes.
- Pero su **aviso legal** (`/es/documentation/legal-notice`, Nuonet Gestión S.L.) prohíbe "la extracción y uso de elementos del sitio" y toda reproducción fuera del uso privado sin autorización escrita.
- **Propuesta:** no usar. Pedirles permiso por escrito (gestionan el Maratón de Madrid y las carreras de Eventsthinker, así que valdría la pena). Mientras tanto, esas carreras llegan vía running.life.

### Ahotu — bloqueada
- Toda la web, robots.txt incluido, responde **403 con reto gestionado de Cloudflare** (`cf-mitigated: challenge`). Sin ejecutar JavaScript no hay acceso, y saltarlo va contra las buenas prácticas del proyecto. No se pudieron leer sus términos. Para la expansión internacional, preguntar por una API o acuerdo.

### Deporticket — bloqueada
- 403 con reto de Cloudflare en portada y sitemap. Su robots.txt (que sí se pudo leer) bloquea GPTBot, ClaudeBot, CCBot, etc., y permite el resto.

### Eventsthinker — bloqueada / irrelevante
- `https://eventsthinker.com` reinicia la conexión TLS (`Connection reset by peer`); `http://` redirige a HTTPS. Sus carreras se inscriben en RockTheSport y aparecen en el PDF del Ayuntamiento y en running.life.

### Otras plataformas (#9)
- Toprun, MyChip, Cronochip y RunRunSports responden 200 y su robots.txt no las bloquea por completo. Verificadas en el paso 8: ninguna aporta carreras de Madrid (ver la tabla al final).

## Sobre GitHub Actions
- Los bloqueos de Ahotu, Deporticket y madrid.es son de CDN anti-bot (Cloudflare/Akamai) y afectan a IPs de centro de datos, así que **lo esperable es que GitHub Actions también quede bloqueado**. No se ha comprobado si el bloqueo depende del User-Agent porque eso exigiría hacerse pasar por un navegador.
- Las fuentes viables (running.life, Sportmaniacs, Correrjuntos, RFEA) respondieron sin problema desde la nube.
- Confirmación definitiva: lanzar el workflow "Comprobar fuentes" y comparar con esta tabla.
- **Comprobado el 19/12/2026:** la primera ejecución del workflow semanal en GitHub Actions recogió sin errores running.life (385 carreras), GoTrail (114) y Sportmaniacs (6). Correrjuntos, dorsal.pro y Youevent se añadieron después y aún no se han ejecutado allí.

## Estimación de cobertura
- Con running.life + Sportmaniacs + PDF del Ayuntamiento + Correrjuntos se cubren ~390 carreras antes de filtrar distancia (4,5–42,5 km) y deduplicar.
- Medida en la auditoría del paso 8: entre el 80 y el 90 % de las carreras de la región (ver `docs/coverage.md`).

## Adaptadores implementados (paso 3)

Primera ejecución real: **19/12/2026**, `python -m carreras.pipeline --region comunidad-de-madrid` (~7 min, casi todo por abrir las fichas de running.life a 1 petición/s).

| Fuente | Adaptador | Peticiones | Carreras | Notas |
|---|---|---|---|---|
| running.life | `sources/running_life.py` (`RunningLifeAdapter`) | 20 listados + 385 fichas | 385 | 306 tienen alguna distancia entre 4,5 y 42,5 km; 65 sin distancia en el listado |
| GoTrail | mismo módulo (`GoTrailAdapter`) | 6 listados | 114 | Las 114 están en running.life: solo sirve para marcar `trail` |
| Sportmaniacs | `sources/sportmaniacs.py` | 15 listados + 6 fichas | 6 | 4 son carreras a pie y ya están en running.life; las otras 2 son natación y patinaje |
| Correrjuntos | `sources/correrjuntos.py` | 1 listado + 10 fichas | 13 | Añadido el 19/12/2026. 10 son ediciones ya celebradas y 2 no tienen fecha concreta. Las 3 válidas (Maratón y Medio Maratón de Madrid, San Silvestre Vallecana) ya estaban en running.life |
| dorsal.pro | `sources/dorsal_pro.py` | 1 listado + 177 fichas | 177 | Añadido el 19/12/2026. 168 válidas; 145 solo tienen el mes («por confirmar»). Tras deduplicar quedan 28 carreras que no tenía ninguna otra fuente |
| Youevent | `sources/youevent.py` | 1 listado + 34 fichas | 34 | Añadido el 19/12/2026. 64 eventos en Madrid, 34 carreras a pie y 31 válidas. Solo 3 no las tenía otra fuente, pero aporta precio (25), desnivel (15), hora y estado de inscripción |

**Correrjuntos.** Es una web editorial: `/carreras` es una sola página con 69 tarjetas de varios países, con `data-countries` y `data-province`, así que el filtro por región se hace en local. Muchas fichas siguen mostrando la edición celebrada, de modo que la fecha sale siempre de la tarjeta; de la ficha (JSON-LD `SportsEvent`) solo se toman el municipio, el precio y la web oficial, y solo si su fecha coincide con la de la tarjeta. Las guías del blog (`/blog/...`) no tienen JSON-LD y no se abren. Aporta poco: confirma fechas y, cuando la edición coincide, precio y web oficial de las grandes carreras. Para que el Maratón se fusionara hubo que ignorar «running» y «series» al comparar nombres («Zurich Rock'n'Roll Maratón Madrid» frente a «Rock'n'Roll Running Series Madrid»).

### Lo aprendido al implementar
- **running.life**: las tarjetas no traen el año. Se deduce con el día de la semana (`infer_date`) y, si la página trae JSON-LD para esa carrera, se usa su `startDate`. Los eventos de varios días se muestran como `19-20` / `sá - do`. Con `details: true` se abre cada ficha para sacar la web oficial (`offers.url` del JSON-LD): solo 101 de 385 la tienen.
- **Sportmaniacs**: cuando una carrera no tiene inscripciones, su JSON-LD trae una coma colgando (JSON inválido). El lector de JSON-LD la tolera. Cuando no hay moneda, `price: "0.00"` no es un precio y no se guarda.
- **Pedanías**: running.life usa núcleos de población que no son municipios del INE (Alalpardo, Mataelpino, Cerceda, Lozoyuela, La Berzosa). En el paso 4 hará falta una tabla de alias (núcleo → municipio) para no descartarlas.
- **Deportes que no son carrera a pie**: natación, patinaje, triatlón, obstáculos... Se filtrarán en la normalización (paso 4) por palabras clave y por la etiqueta de tipo.

### Pistas para el inventario de plataformas (paso 8)
Dominios de las 101 webs oficiales que enlaza running.life: youevent.es (32), web.rockthesport.com (27), deporticket.com (27), inscripcionesdeportivas.timinglap.com (6), iberikatrail.es (2), ccnorte.com (2) y otros con una sola carrera. **Youevent** y **Timinglap** no estaban en la lista de la SPEC: conviene verificarlas.

### Fechas de running.life: confirmadas y esperadas (descubierto en el paso 4)
- Cuando la próxima edición no tiene fecha oficial, running.life muestra en el listado la fecha **esperada** con estilo atenuado (`event-calendar-muted`), y la ficha se titula "…2027: se espera el 24 de enero". El JSON-LD de esa ficha trae la fecha de la **edición anterior** (25/01/2026).
- Por eso la fecha sale siempre de la tarjeta del listado, una tarjeta atenuada se guarda con `fecha_confirmada = false` y la fecha de la ficha nunca sustituye a la del listado (si difiere, queda en `extra.detail_start_date`).
- El 19/12/2026, **231 de las 330 carreras** tenían fecha esperada y no confirmada.

## Resultado tras normalizar y deduplicar (paso 4, 19/12/2026)

| Fuente | Recibidas | Válidas |
|---|---|---|
| Sportmaniacs | 6 | 4 |
| running.life | 385 | 329 |
| GoTrail | 114 | 100 |

Descartes: 43 por no ser carreras a pie (duatlón, triatlón, natación, patinaje, obstáculos, swimrun…) y 29 porque ninguna de sus distancias está entre 4,5 y 42,5 km (millas, infantiles, ultras). Ninguna se descartó por municipio gracias a la tabla de alias de pedanías (`config/municipios/es-madrid-alias.csv`).

**Tras deduplicar quedan 330 carreras** en 101 municipios: 230 de asfalto, 93 de trail y 7 sin clasificar; 102 aparecen en más de una fuente y 24 no tienen distancia conocida (marcadas "sin distancia: revisar"; no se descartan).

**dorsal.pro.** Agregador con una página por provincia (`/carreras/provincia/{province}`), agrupada en secciones por mes (`<section id="2027-03">`). Cada fila trae día o «Por confirmar», nombre, municipio, tipo y distancia. Se abren todas las fichas (JSON-LD `SportsEvent`) para la provincia, la hora de salida, el estado, el precio y los enlaces de inscripción y oficial que no son de dorsal.pro. Comprobado el 19/12/2026: robots.txt solo prohíbe `/api`, `/admin` y `/cuenta`, y sus términos no prohíben la extracción. Lo aprendido:
- **Fechas de solo mes.** Las ediciones «por confirmar» solo tienen el mes. Se guardan como `fecha_precision = mes` (día 1 del mes, sin confirmar), la web y el email las muestran como «feb 2027 · sin día» y no pasan a `celebrada` hasta que acaba el mes. Cuando otra fuente da el día, ese día gana, y si la propia carrera pasa de mes a día se avisa como «Ya tiene día».
- **Deduplicación con fechas imprecisas.** Muchas coincidían con running.life con el mismo nombre pero en el mes de al lado (Las 2 Leguas de Leganés: marzo frente al 28 de febrero previsto). Ahora, si una fecha es solo de mes o prevista, se admiten hasta 15 días de margen siempre que los nombres sean casi idénticos (≥95). Al fusionar, la fecha confirmada gana a la prevista.
- **Municipio.** Cuando no sabe dónde es una carrera, dorsal.pro pone la capital y el recinto vacío. En ese caso se busca un municipio de la región en el nombre (Iberika Trail MataElPino → El Boalo) y, si no aparece, la carrera se marca «municipio sin verificar». También usa barrios de Madrid (Las Tablas, Arroyo del Fresno, Casa de Campo) como municipios: están en la tabla de equivalencias.
- **Fallo conocido:** «Beer Night Trail de Navas del Marqués» (Ávila) entra como Madrid, marcada «municipio sin verificar»: dorsal.pro la lista en la provincia de Madrid y no hay forma genérica de detectarlo.

**Youevent.** Plataforma de inscripción (prioridad alta, como Sportmaniacs). El calendario público (`/sport/Calendario.asp`) pinta la tabla con JavaScript a partir de `/sport/lista_eventos_calendario.asp`, que admite `provincia=<id>` (Madrid = 650) y `paginacion=0` para pedir todas las filas en una sola petición. Comprobado el 19/12/2026: no tiene robots.txt (404) y su política de privacidad no dice nada de extraer datos. Cada fila trae fecha, nombre, localidad, provincia, federación y modalidad; se descartan los eventos de ocio y las modalidades que no son carrera a pie (duatlón, motos, natación, cursos, escalada). De la ficha pública (`Tabla_FichaEventoDeportivo.asp?id_competicion=ID`) salen:
- **Distancias y desnivel** («Larga: 22 Km - 930 m D+»). Los metros vienen con punto de miles («10.400 m»), que se corrige. Las pruebas infantiles, las marchas y el «dorsal 0» se ignoran. Es la primera fuente que rellena `desnivel_positivo_m`.
- **Precio**: texto libre. Se quitan los importes de pruebas infantiles, los descuentos y los suplementos («3 € adicionales para no federados»).
- **Estado de inscripción**, a partir del plazo («A partir de … hasta el …»), y la hora de salida y la web del organizador.

Al fusionar con otras fuentes, ahora manda la distancia de la fuente prioritaria cuando dos difieren menos de un 10 % (10,4 km de Youevent frente a los 10 km redondeados de running.life). Casos sin fusionar: «IX Villaretrail» (21/02/2027 en Youevent frente al 18/04 previsto en running.life) y «III Carrera de Navidad de La Cabrera» frente a «Carrera la Cabrereña», el mismo día pero con nombres demasiado distintos.

## Fuentes verificadas en la auditoría (paso 8, 19/12/2026)

| Fuente | Acceso desde la nube | robots.txt | Términos | Madrid | Conclusión |
|---|---|---|---|---|---|
| **dorsal.pro** | OK | Permite todo salvo `/api`, `/admin`, `/cuenta` | Sin cláusula contra la extracción (titular SOPA LAB SL) | Página `/carreras/provincia/madrid` con 175 carreras en HTML | **Adaptador hecho** (ver arriba) |
| **Youevent** | OK | No tiene (404) | La política de privacidad no menciona la extracción | `Calendario.asp`: tabla con nombre, localidad, provincia y deporte; paginada por JavaScript | **Adaptador hecho** (ver arriba): aporta pocas carreras nuevas, pero precio, desnivel e inscripción |
| **ClubRunning** | OK | `Crawl-delay: 5`, permite el calendario | Aviso legal: prohíbe reproducir los contenidos «con fines comerciales» sin autorización | `/calendario/?provincia=Madrid` | Dudosa: el proyecto no es comercial, pero conviene pedir permiso antes |
| Trotealo | OK | Prohíbe los listados filtrados (`?provincia=`, `?mes=`…) | No revisados | Fichas sueltas | Descartada: el listado por provincia está prohibido |
| carreraspopulares.com | OK | Permite todo | No revisados | Listado de Madrid | Pendiente de revisar términos |
| Timinglap | OK | Permite las fichas | — | El listado exige iniciar sesión | Descartada como fuente (solo fichas sueltas) |
| Toprun | OK | Permite todo | — | App Angular centrada en la Comunidad Valenciana | Descartada: no aporta Madrid |
| Cronochip | OK | Permite todo | — | Cronometrador andaluz, sin calendario de Madrid | Descartada |
| RunRunSports | OK | Permite todo | — | Plataforma para organizadores, sin calendario de Madrid en portada | Descartada |
| MyChip | OK | No tiene (404) | — | App de una sola página sin listado en HTML | Descartada |
| Federación de Atletismo de Madrid | **403 (Cloudflare)** | Señales de contenido | — | Calendario de carreras populares | Bloqueada desde la nube; útil como referencia manual |

## Provincia de Barcelona (19/12/2026)

Segunda región (`provincia-de-barcelona`, 311 municipios del INE a 1/1/2026). Las fuentes
son las mismas que en Madrid; solo cambia la configuración (`config/regions.yaml`).
Comprobado desde la nube con el User-Agent del proyecto y ~1 petición/s, igual que en Madrid.

| Fuente | Acceso | Filtro por región | Recibidas | Válidas | Notas |
|---|---|---|---|---|---|
| running.life | ✅ 200 | ⚠️ no hay página por provincia: se lee **toda Cataluña** (`espana/cataluna`, 46 páginas) | 908 | 408 | Solo se abren las fichas de los municipios de la región (el resto se descarta igual en la validación geográfica). |
| GoTrail.run | ✅ 200 | ⚠️ igual: toda Cataluña (25 páginas) | 485 | 206 | Solo para marcar `trail`. |
| dorsal.pro | ✅ 200 | ✅ `/carreras/provincia/barcelona` | 234 | 223 | |
| Sportmaniacs | ✅ 200 | ❌ filtro en local (`province: "Barcelona"`) | 6 | 5 | El lugar de la tarjeta llega doblemente escapado (`d&#039;Anoia`): ahora se decodifica. |
| Correrjuntos | ✅ 200 | ❌ filtro en local (`data-province="Barcelona"`) | 10 | 3 | |
| Youevent | ⚠️ 500 | id de provincia 648 | 0 | 0 | **No se usa:** no tiene ninguna carrera en la provincia («No hay eventos con dichos criterios»), y con la lista vacía `paginacion=0` da un error del servidor (VBScript *Overflow*). Volver a probar más adelante. |

robots.txt y términos de uso: los mismos dominios que en Madrid (ver arriba); nada nuevo que lo impida.

**Tras deduplicar: 461 carreras** (278 en varias fuentes, 58 sin distancia conocida).
Descartes: 733 por municipio fuera de la región (casi todo Girona, Tarragona y Lleida, que
running.life y GoTrail traen con Cataluña), 44 sin ninguna distancia entre 4,5 y 42,5 km,
14 que no son carreras a pie y 7 ya celebradas.

**Nombres de municipio:** el INE escribe los artículos catalanes al final («Masnou, El»,
«Franqueses del Vallès, Les», «Hospitalet de Llobregat, L'»); la validación geográfica ya
reconoce `els` y `les` además de los artículos castellanos. Los nombres en castellano
(«Villanueva y Geltrú», «Moncada y Reixach»…), los núcleos («Bellaterra», «Corró d'Avall»,
«Torrebonica»…) y una errata de running.life («ViIassar de Mar») van en
`config/municipios/es-barcelona-alias.csv`. Quedan sin asignar, a propósito, nombres ambiguos
o que no son municipios: «Vallbona» (¿d'Anoia o de les Monges?), «Prats», «Pedraforca», «La Bleda».

## Provincia de Sevilla (19/12/2026)

Tercera región (`provincia-de-sevilla`, 106 municipios del INE a 1/1/2026). Mismas fuentes que
Barcelona; solo cambia la configuración (`config/regions.yaml`). Comprobado desde la nube con el
User-Agent del proyecto y ~1 petición/s. robots.txt y términos: los mismos dominios ya revisados.

| Fuente | Acceso | Filtro por región | Recibidas | Válidas | Notas |
|---|---|---|---|---|---|
| running.life | ✅ 200 | ⚠️ no hay página por provincia: se lee **toda Andalucía** (`espana/andalucia`, 57 páginas) | 1137 | 156 | `espana/andalucia/sevilla` existe, pero es «cerca de Sevilla» (por distancia), no la provincia. Solo se abren las fichas de los municipios de la región. |
| GoTrail.run | ✅ 200 | ⚠️ igual: toda Andalucía | 432 | 38 | Solo para marcar `trail`. |
| dorsal.pro | ✅ 200 | ✅ `/carreras/provincia/sevilla` | 74 | 73 | 33 sin lugar en la ficha: municipio deducido del nombre o la capital («municipio sin verificar»). |
| Sportmaniacs | ✅ 200 | ❌ filtro en local (`province: "Sevilla"`) | 5 | 4 | |
| Correrjuntos | ✅ 200 | ❌ filtro en local (`data-province="Sevilla"`) | 3 | 1 | |
| Youevent | ⚠️ 500 | id de provincia 651 | 0 | 0 | **No se usa:** «No hay eventos con dichos criterios» y, con la lista vacía, `paginacion=0` da error del servidor (igual que Barcelona). |

**Tras deduplicar: 169 carreras** (82 en varias fuentes, 11 sin distancia conocida; 132 de
asfalto, 35 de trail). Descartes: 1345 por municipio fuera de la región (el resto de Andalucía),
16 sin ninguna distancia entre 4,5 y 42,5 km, 16 que no son carreras a pie y 2 ya celebradas.

**Alias** (`config/municipios/es-sevilla-alias.csv`): «El Cuervo» (El Cuervo de Sevilla),
«Valdezorras» (Sevilla), «Fuente del Rey» y «Montequinto» (Dos Hermanas), «San José de la
Rinconada» (La Rinconada). Sin asignar a propósito: «El Viso», que en running.life es El Viso
(Córdoba) y no El Viso del Alcor.

## Las otras 47 provincias (24/12/2026)

Mismas seis fuentes y mismos accesos que Madrid, Barcelona y Sevilla; ninguna ha fallado. Lo que cambia es cómo filtra cada una:

- **running.life y GoTrail:** solo tienen página por comunidad autónoma. Cada provincia lee el listado de toda su comunidad y abre únicamente las fichas de sus municipios, así que la cifra «recibidas» se repite entre provincias de la misma comunidad.
- **dorsal.pro:** página propia para las 47 (Baleares es `illes-balears`; Murcia, `murcia`).
- **Sportmaniacs y Correrjuntos:** filtro en local; `province` admite varias grafías (`Baleares (Illes)`, `Vizcaya`/`Bizkaia`…). Sportmaniacs pone a veces la capital por defecto: si el nombre de la carrera cita un municipio de la región, se usa ese.
- **Youevent:** el servidor da error 500 en las provincias sin eventos. Se pide el listado nacional (`province_id: 0`) y se filtra en local. Fuera de Madrid solo hay carreras a pie en Segovia, Guadalajara y Las Palmas.

**Municipios.** Lista oficial del INE a 01/01/2026 (`scripts/ine_municipios.py`), con las dos grafías de los nombres bilingües. Los alias (`config/municipios/es-*-alias.csv`) añaden nombres en castellano o en la lengua cooficial, y núcleos que las fuentes tratan como municipios. Sin asignar a propósito, por ambiguos: «Cantabria», «Mallorca», «Menorca», «Gran Canaria», «Picos de Europa». «Tenerife» se asigna a Puerto de la Cruz porque solo la usa la Tenerife Bluetrail.

**Otros deportes.** Se añadieron al filtro las formas catalanas, vascas y asturianas de triatlón, duatlón y acuatlón, además de Ironman, TriTour, 100x100Half y las cicloturistas.

Recibidas de cada fuente y carreras tras deduplicar («sin verificar»: la fuente no dice el municipio y se ha deducido o es la capital):

| Provincia | running.life | GoTrail | dorsal.pro | Sportmaniacs | Correrjuntos | Youevent | Tras deduplicar | Sin verificar |
|---|---|---|---|---|---|---|---|---|
| A Coruña | 417 | 138 | 108 | 3 | 0 | 0 | **181** | 33 |
| Albacete | 406 | 117 | 25 | 0 | 0 | 0 | **72** | 8 |
| Alicante | 785 | 257 | 147 | 2 | 1 | 0 | **231** | 41 |
| Almería | 1140 | 433 | 40 | 3 | 1 | 0 | **114** | 12 |
| Asturias | 188 | 98 | 77 | 5 | 1 | 0 | **170** | 42 |
| Badajoz | 203 | 75 | 44 | 1 | 0 | 0 | **122** | 11 |
| Baleares | 246 | 78 | 152 | 5 | 0 | 0 | **225** | 76 |
| Bizkaia | 359 | 173 | 85 | 6 | 2 | 0 | **148** | 31 |
| Burgos | 520 | 205 | 13 | 2 | 0 | 0 | **50** | 5 |
| Cantabria | 91 | 51 | 22 | 9 | 0 | 0 | **71** | 13 |
| Castellón | 785 | 257 | 75 | 6 | 0 | 0 | **144** | 21 |
| Ciudad Real | 406 | 117 | 31 | 3 | 0 | 0 | **71** | 12 |
| Cuenca | 406 | 117 | 25 | 0 | 0 | 0 | **66** | 15 |
| Cáceres | 203 | 75 | 25 | 9 | 0 | 0 | **62** | 11 |
| Cádiz | 1140 | 433 | 100 | 2 | 0 | 0 | **190** | 44 |
| Córdoba | 1140 | 433 | 47 | 0 | 1 | 0 | **111** | 20 |
| Gipuzkoa | 359 | 173 | 86 | 0 | 3 | 0 | **153** | 30 |
| Girona | 906 | 486 | 86 | 1 | 2 | 0 | **154** | 35 |
| Granada | 1140 | 433 | 65 | 1 | 0 | 0 | **150** | 13 |
| Guadalajara | 406 | 117 | 24 | 0 | 0 | 8 | **60** | 11 |
| Huelva | 1140 | 433 | 33 | 2 | 3 | 0 | **66** | 7 |
| Huesca | 244 | 116 | 30 | 0 | 1 | 0 | **52** | 10 |
| Jaén | 1140 | 433 | 33 | 2 | 0 | 0 | **113** | 13 |
| La Rioja | 55 | 23 | 18 | 0 | 0 | 0 | **51** | 12 |
| Las Palmas | 237 | 130 | 58 | 4 | 1 | 1 | **87** | 30 |
| León | 520 | 205 | 26 | 2 | 0 | 0 | **89** | 13 |
| Lleida | 906 | 486 | 39 | 1 | 0 | 0 | **151** | 12 |
| Lugo | 417 | 138 | 37 | 1 | 0 | 0 | **83** | 16 |
| Murcia | 237 | 90 | 108 | 0 | 0 | 0 | **234** | 54 |
| Málaga | 1140 | 433 | 110 | 1 | 2 | 0 | **197** | 11 |
| Navarra | 173 | 85 | 46 | 0 | 0 | 0 | **148** | 25 |
| Ourense | 417 | 138 | 29 | 3 | 0 | 0 | **60** | 4 |
| Palencia | 520 | 205 | 13 | 0 | 0 | 0 | **43** | 4 |
| Pontevedra | 417 | 138 | 44 | 0 | 0 | 0 | **104** | 22 |
| Salamanca | 520 | 205 | 26 | 0 | 0 | 0 | **65** | 10 |
| Segovia | 520 | 205 | 21 | 0 | 0 | 9 | **43** | 6 |
| Soria | 520 | 205 | 16 | 0 | 0 | 0 | **26** | 4 |
| Tarragona | 906 | 486 | 72 | 9 | 0 | 0 | **151** | 28 |
| Tenerife | 237 | 130 | 78 | 2 | 1 | 0 | **132** | 36 |
| Teruel | 244 | 116 | 27 | 1 | 0 | 0 | **48** | 9 |
| Toledo | 406 | 117 | 51 | 20 | 0 | 0 | **130** | 21 |
| Valencia | 785 | 257 | 217 | 17 | 6 | 0 | **413** | 43 |
| Valladolid | 520 | 205 | 24 | 0 | 0 | 0 | **69** | 10 |
| Zamora | 520 | 205 | 12 | 1 | 0 | 0 | **49** | 2 |
| Zaragoza | 244 | 116 | 59 | 1 | 2 | 0 | **118** | 19 |
| Álava | 359 | 173 | 16 | 0 | 0 | 0 | **41** | 3 |
| Ávila | 520 | 205 | 31 | 0 | 0 | 0 | **64** | 12 |

## Tipo de cambio del BCE (no es fuente de carreras)

Comprobado el 19/12/2026. Solo lo usa el apartado de costes del email para pasar a euros la tarifa de GitHub Actions (en USD).

- Acceso: XML público de tipos de referencia diarios, `https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml`, sin clave.
- robots.txt: no prohíbe esa ruta (solo bloquea variantes de idioma de páginas `_content.*.html`).
- Formato: `<Cube time='AAAA-MM-DD'>` con `<Cube currency='USD' rate='1.0704'/>` (dólares por 1 €). Se publica los días laborables hacia las 16:00 CET.
- Uso: una petición por email enviado, con el User-Agent del proyecto. Si falla, el email muestra los costes en USD.
