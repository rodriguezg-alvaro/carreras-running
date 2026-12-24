# carreras-running — Especificación del MVP

> Documento de referencia del proyecto. Recoge las decisiones tomadas antes de empezar a programar.
> Última actualización: 24/12/2026.

## 1. Objetivo

Reunir de forma automática, cada semana, **todas las carreras de running de entre 5 km y maratón (42,195 km)**, tanto de asfalto como de trail, en una región concreta. La información se obtiene de muchas fuentes, se limpia, se deduplica y se publica en:

- un **Excel** descargable,
- una **web** con filtros (GitHub Pages),
- un **email semanal** para el propietario con las carreras nuevas.

El MVP empieza por la **Comunidad de Madrid**. El diseño tiene que permitir añadir otras regiones de España y del extranjero **sin escribir código nuevo**, salvo cuando haga falta una fuente local.

## 2. Alcance del MVP

| Decisión | Valor |
|---|---|
| Región | Comunidad de Madrid (sus 179 municipios) |
| Distancias | Se incluye la carrera si **al menos una** de sus distancias está entre 4,5 y 42,5 km. Se muestran todas sus distancias. |
| Tipo | Asfalto y trail/montaña, clasificadas en el campo `tipo` |
| Horizonte | Todo lo publicado: cualquier carrera futura que aparezca en alguna fuente |
| Datos por carrera | Fecha, municipio, distancias, enlace de inscripción, precio, estado de inscripción y desnivel (trail) |
| Salidas | CSV maestro, Excel, web con filtros y email semanal al propietario |
| Novedades | Las carreras nuevas aparecen marcadas como "nueva" en la web y el Excel, y llegan en un email semanal al propietario |
| Frecuencia | Semanal y automática (GitHub Actions), con opción de lanzarla a mano |
| MVP terminado cuando | **(1)** Madrid tiene cobertura completa y fiable **y (2)** el proceso funciona solo cada semana sin intervención |

**Fuera del MVP:** mapa, anuncios y dominio propio. La newsletter pública se añadió el 19/12/2026 (§12 bis).

**Regiones añadidas después del MVP:** provincia de Barcelona (19/12/2026; 311 municipios, región `provincia-de-barcelona`) y provincia de Sevilla (19/12/2026; 106 municipios, región `provincia-de-sevilla`). Las otras 47 provincias se añadieron el 24/12/2026 (Ceuta y Melilla, fuera por ahora). Mismo proceso que Madrid: CSV, Excel y web compartidos (la web elige la provincia en su selector) y un único email resumen (§12).

## 3. Arquitectura

**Principio:** el código va por fuente y las regiones son configuración.

- Un **adaptador** sabe leer una fuente concreta (Finishers, Sportmaniacs, etc.). Se escribe una sola vez.
- Una **región** se define en `config/regions.yaml`. Indica qué fuentes usar y con qué parámetros (slug, provincia, código de país…).
- Añadir una región nueva consiste en añadir un bloque de configuración. Solo las fuentes locales, como el PDF del Ayuntamiento de Madrid, están ligadas a una región concreta.

```
config/regions.yaml ──► para cada región:
   para cada fuente configurada:
      fetch (con caché, respetando robots.txt)
      → parse            → RawRace[]           (datos tal cual vienen de la fuente)
      → normalize        → Race[]              (fechas ISO, km, moneda ISO, tipo)
      → geo-validate     (¿el municipio pertenece de verdad a la región?)
      → filter           (distancia 4,5–42,5 km; fecha futura)
   merge + dedupe de todas las fuentes
   → actualizar data/races.csv  (dato maestro)
   → exportar data/races.xlsx y site/data/regiones/<región>.json
   → newsletter de la región y, cuando han salido todas, el email resumen
```

### Interfaz de un adaptador

```python
class SourceAdapter(Protocol):
    id: str                       # "finishers", "sportmaniacs"...
    kind: Literal["oficial", "inscripcion", "agregador", "editorial"]
    supported_countries: set[str] # {"ES", "PT", "FR", ...} o {"*"}

    def fetch(self, query: RegionQuery) -> Iterable[RawRace]: ...
```

`RegionQuery` lleva `region_id`, `country` (ISO-3166) y los parámetros propios de cada fuente sacados del YAML. Los adaptadores **no saben nada de Madrid**: todo lo que depende de la región llega por parámetro.

### Preparado para la expansión internacional

- Fechas en ISO 8601, distancias siempre en km (convirtiendo millas cuando haga falta) y precios con su moneda ISO 4217.
- Las fuentes declaran en `supported_countries` los países que cubren.
- La validación geográfica es configurable por región: lista de municipios (MVP) o geocodificación más adelante.
- Tanto el texto de los nombres como su normalización deben funcionar con acentos y en cualquier idioma.

Ejemplo de `config/regions.yaml`:

```yaml
comunidad-de-madrid:
  country: ES
  name: Comunidad de Madrid
  municipalities_file: config/municipios/es-madrid.csv   # INE, 179 municipios
  sources:
    finishers:    { slug: "europa/espana/comunidad-autonoma-de-madrid" }
    sportmaniacs: { province: "Madrid" }
    ahotu:        { slug: "madrid-esp" }
    gotrail:      { slug: "espana/comunidad-de-madrid" }
    ayto_madrid_pdf: {}          # fuente local de la capital
    # rockthesport, deporticket, eventsthinker... cuando se verifiquen
```

## 4. Fuentes

Prioridad para el MVP. **Antes de programar cada adaptador hay que verificar:** que el listado es accesible, si se puede filtrar por región, si los datos están en el HTML o llegan por JS/API, qué dice el robots.txt y qué dicen los términos de uso.

| # | Fuente | Tipo | Cobertura | Notas | Prioridad |
|---|---|---|---|---|---|
| 1 | Sportmaniacs (`sportmaniacs.com/es/races`) | Inscripción | España y otros | Listado de próximas carreras con filtro por provincia y paginado. Tiene carreras muy locales. | Alta |
| 2 | Finishers (`finishers.com`) | Agregador | Internacional (Europa sobre todo) | 38 carreras en la Comunidad de Madrid, con pueblos y trail. **Asigna mal algunas carreras** (Maratón de Almagro, de Ciudad Real, aparece en Madrid), así que la validación geográfica es imprescindible. | Alta |
| 3 | Ayuntamiento de Madrid (PDF anual de carreras urbanas) | Oficial | Solo la capital | Trae distancias y distrito. Usar el **PDF**, no el JSON de datos abiertos (casi vacío y sin distancias). Leer con pdfplumber. | Alta |
| 4 | GoTrail.run / running.life | Agregador de trail | Internacional | ~31 trails en la región de Madrid y mínimo 5 km. running.life devolvió error con acceso automático: comprobar si bloquea bots. | Alta (trail) |
| 5 | Ahotu (`ahotu.com`) | Agregador | Internacional (decenas de miles de eventos) | Datos en el HTML. Clave para la expansión. | Media-alta |
| 6 | RockTheSport | Inscripción | España y Portugal | Gestiona grandes carreras (Maratón de Madrid). No se encontró aún su calendario público: investigar. | Alta si es accesible |
| 7 | Deporticket | Inscripción | España | Por verificar | Alta si es accesible |
| 8 | Eventsthinker | Inscripción/cronometraje | Madrid | Aparece en muchas carreras del PDF del Ayuntamiento. Por verificar. | Media-alta |
| 9 | Otras plataformas de inscripción y cronometraje (p. ej. Toprun, MyChip, Cronochip, RunRunSports) | Inscripción | España | Hacer un inventario: ver qué plataformas aparecen en las URLs de inscripción de las carreras ya obtenidas y priorizarlas según cuántas carreras cubren. | Media |
| 10 | Correrjuntos | Editorial | España y Latinoamérica | Grandes carreras con estado oficial/provisional. Útil para **confirmar fechas**. | Media-baja |
| 11 | Fed. Madrileña de Montañismo (vía carrerasdemontana.com) | Oficial/blog | Madrid trail | Pocas pruebas (~8/año) y texto libre. | Baja |
| 12 | RFEA, calendario nacional (PDF) | Oficial | España | Solo carreras homologadas. Sirve para validar. | Baja |
| — | Fed. de Atletismo de Madrid | Oficial | Madrid | No se encontró un calendario de ruta en su web. Descartada por ahora. | — |

**Truco para descubrir fuentes:** cada carrera tiene una `url_inscripcion`. Contar los dominios que aparecen en esas URLs dice qué plataformas de inscripción conviene integrar a continuación.

## 5. Modelo de datos (`data/races.csv`)

Una fila por **carrera** (evento). Las distancias van como lista dentro de la misma fila.

| Campo | Tipo | Ejemplo / notas |
|---|---|---|
| `race_id` | str | Estable: slug del nombre normalizado + año + municipio |
| `nombre` | str | "Medio Maratón de Carabanchel" |
| `fecha_inicio` | date | 2027-05-16 |
| `fecha_fin` | date? | Para eventos de varios días |
| `hora_salida` | str? | "09:00" |
| `municipio` | str | "Madrid" |
| `distrito_zona` | str? | "Carabanchel" |
| `provincia` | str | "Madrid" |
| `region_id` | str | "comunidad-de-madrid" |
| `pais` | str | "ES" |
| `lat`, `lon` | float? | Para el mapa futuro |
| `tipo` | enum | `asfalto` · `trail` · `mixto` · `desconocido` |
| `distancias_km` | list[float] | `5;10;21.0975` |
| `categorias` | list[str] | `5K;10K;Media` (ver §6) |
| `desnivel_positivo_m` | str? | Por distancia en trail: `25:1200;10:400` |
| `precio_min`, `precio_max` | float? | |
| `moneda` | str | "EUR" |
| `inscripcion_estado` | enum | `abierta` · `proximamente` · `cerrada` · `agotada` · `desconocido` |
| `url_oficial` | url? | |
| `url_inscripcion` | url? | |
| `fecha_confirmada` | bool | Falso si la fuente la marca como provisional |
| `fuentes` | list[str] | `finishers;sportmaniacs` |
| `urls_fuente` | list[url] | |
| `primera_vez_visto` | date | Para detectar novedades |
| `ultima_vez_visto` | date | Para comprobar que la carrera sigue publicada |
| `estado` | enum | `activa` · `no_verificada` · `cancelada` · `celebrada` · `excluida` (corrección manual) |
| `es_nueva` | bool | Derivado: `primera_vez_visto` en los últimos 7 días |
| `notas` | str? | |

Además, en `data/raw/<región>/<fuente>/<fecha>.json` se guarda lo que devolvió cada fuente, para poder auditar y depurar. No se versiona: en Actions se guarda 90 días como artefacto.

## 6. Reglas de negocio

**Categorías de distancia** (para filtrar en la web):

| Categoría | Rango (km) |
|---|---|
| 5K | 4,5 – 6 |
| 6–9K | 6 – 9,5 |
| 10K | 9,5 – 10,5 |
| 11–20K | 10,5 – 20,5 (15K, 16K…) |
| Media | 20,5 – 21,5 |
| 22–41K | 21,5 – 41,5 |
| Maratón | 41,5 – 42,5 |

Las distancias fuera de 4,5–42,5 km (infantiles, ultras) se guardan, pero no cuentan para incluir la carrera.

**Tipo:** se clasifica como `trail` si la fuente lo dice o si aparecen palabras como trail, montaña, cross de montaña, CxM o skyrace. Si no, `asfalto`. Si hay dudas, `desconocido`, y se revisa en la ficha.

**Distancia que falta:** si el listado no trae la distancia, se abre la ficha de la carrera (o su web oficial) para obtenerla.

**Validación geográfica:** el municipio tiene que estar en la lista de municipios de la región (INE). Si no está, la carrera se descarta y se anota en el log. Así se evita el caso de Almagro.

**Deduplicación y fusión:**
- Son candidatas a duplicado las carreras con fecha a ±1 día y el mismo municipio.
- Se comparan los nombres normalizados (minúsculas, sin tildes, sin números de edición romanos u ordinales, sin años ni patrocinadores frecuentes) con `rapidfuzz` (`token_set_ratio ≥ 85`).
- Al fusionar, cada campo se toma de la fuente de mayor prioridad: oficial > inscripción > agregador > editorial. Las distancias se unen. Las fuentes se acumulan.

**Comprobación de vigencia:**
- Cada ejecución actualiza `ultima_vez_visto` de las carreras encontradas.
- Una carrera futura que lleva 3 ejecuciones sin aparecer en ninguna fuente pasa a `no_verificada`. **No se borra nunca.**
- Una carrera con fecha pasada pasa a `celebrada` y deja de mostrarse en la web, pero se mantiene en el histórico.

**Correcciones manuales** (`config/overrides/<region>.yaml`, añadidas el 19/12/2026): fusionar carreras que las reglas no detectan, excluir las que una fuente pone en la región por error (pasan a `excluida`, no se borran) y añadir las que no publica ninguna fuente (fuente `manual`, prioridad oficial). Cada entrada lleva su motivo.

## 7. Buenas prácticas de scraping

- Comprobar el robots.txt antes de cada fuente y respetarlo. Si los términos de uso prohíben el scraping, la fuente no se usa.
- User-Agent identificable, con una URL o email de contacto.
- Como máximo ~1 petición por segundo y por dominio. Caché HTTP (`requests-cache`). Reintentos con espera creciente.
- Usar Playwright solo si los datos se cargan con JS y no hay una API pública. Antes, mirar si existe JSON en la página (`__NEXT_DATA__`, JSON-LD `schema.org/Event`).
- Si una fuente falla, el resto del proceso sigue y el error queda en el resumen.

## 8. Stack técnico

- Python 3.12
- `httpx` o `requests` + `requests-cache`; `selectolax` o `beautifulsoup4`; `pdfplumber`
- `pydantic` para el modelo de datos; `rapidfuzz` para la deduplicación
- `pandas` + `openpyxl` para el CSV y el Excel
- `pytest`, con **fixtures HTML guardadas** de cada fuente (los tests no dependen de la red)
- Web: HTML + JS sin frameworks que lee `regiones.json` y el JSON de cada región, publicada en GitHub Pages
- Email: SMTP (por ejemplo, Gmail con contraseña de aplicación) o Resend. Credenciales en **GitHub Secrets**.

## 9. Estructura del repositorio

```
carreras-running/
├── CLAUDE.md
├── README.md
├── docs/SPEC.md
├── config/
│   ├── regions.yaml
│   └── municipios/es-madrid.csv
├── src/carreras/
│   ├── models.py          # Race, RawRace, RegionQuery
│   ├── sources/           # un fichero por adaptador
│   ├── normalize.py
│   ├── geo.py
│   ├── dedupe.py
│   ├── store.py           # lectura y escritura de CSV, exportación a XLSX y JSON
│   ├── export.py          # Excel y JSON de la web a partir del CSV
│   ├── weekly.py          # planificación semanal de todas las regiones y email resumen
│   ├── notify.py          # email detallado de una región (a mano)
│   ├── newsletter.py      # newsletter pública (Buttondown)
│   └── pipeline.py        # punto de entrada: python -m carreras.pipeline --region comunidad-de-madrid
├── tests/
│   ├── fixtures/<fuente>/*.html
│   └── test_*.py
├── data/
│   ├── races.csv
│   ├── runs.json
│   └── weekly.json
├── site/
│   ├── index.html
│   └── data/              # generado al publicar
└── .github/workflows/weekly.yml
```

## 10. Automatización (GitHub Actions)

`weekly.yml`:
- Una provincia cada **30 minutos** desde el lunes a las **00:00**, hora peninsular (`timezone: Europe/Madrid`), hasta el martes a las 00:30. Se mantienen Sevilla a las 03:00, Madrid a las 06:00 y Barcelona a las 09:00. El turno de cada región es su `slot` en `config/regions.yaml`.
- **Ninguna se queda sin salir:** GitHub retrasa o descarta lanzamientos, así que cada uno ejecuta todas las regiones cuyo turno ya ha pasado y siguen pendientes en `data/weekly.json`. Hay repescas cada hora durante el martes. Una región que falla se reintenta hasta 3 veces.
- También a mano (`workflow_dispatch`): las pendientes o una región concreta.
- Las ejecuciones no se solapan (`concurrency`): todas escriben en el mismo `data/races.csv`.
- Pasos: instalar → por cada región, pipeline y commit de `data/` → exportar y publicar en GitHub Pages → newsletters → email resumen si ya toca.
- El resumen de cada fuente (carreras encontradas, errores) se escribe en el *job summary* de Actions.

## 11. Web (GitHub Pages)

- Una sola página con una tabla de carreras futuras ordenadas por fecha.
- Filtros por fechas, categoría de distancia, tipo (asfalto/trail), municipio, inscripción abierta y "solo nuevas".
- Etiqueta visible **NUEVA** y botón para descargar el Excel.
- Pensada para móvil.

## 12. Email resumen (solo para el propietario)

Desde el 24/12/2026 hay **un único email por semana** para todas las provincias (`carreras.weekly`). Se envía cuando han salido todas o han agotado sus 3 intentos y, como tarde, en el primer lanzamiento a partir del martes a las 12:00. Contenido provisional, pendiente de concretar con el propietario:

- Asunto y titular: cuántas provincias han salido y cuántas han fallado.
- Cifras: bien, con avisos (alguna fuente ha fallado o ha pasado de 10 o más carreras a 0), mal y sin salir; total de carreras nuevas.
- Lista de problemas, con su causa.
- Tabla de todas las provincias: resultado, carreras, nuevas y hora.

### Email detallado de una región (ya no se envía solo; `python -m carreras.notify`)

- Asunto: "Update <región> - Semana <N> (<días>)", con los 7 días que cubre el email (los que acaban el día de la ejecución) y N la semana ISO del día central de ese periodo, para que número y fechas cuadren (p. ej. la ejecución del lunes 21/12/2026: "Update Comunidad de Madrid - Semana 51 (15-21 dic)"; al cambiar de mes, "(29 dic - 4 ene)").
- Contenido, en este orden:
  1. Cabecera con la semana y cuatro cifras: nuevas, cambios, carreras en los próximos 7 días y fuentes ok.
  2. **Carreras nuevas**, agrupadas por mes: fecha, nombre (enlazado), municipio, hora, distancias, tipo (asfalto/trail), precio, estado de la inscripción y desnivel. Las excluidas no salen.
  3. **Cambios** agrupados por tipo (inscripción abierta, fecha cambiada/confirmada, canceladas, no verificadas, fusionadas…), ordenados por fecha de la carrera.
  4. **Próximos 7 días**: lista compacta de todas las carreras activas de la semana que empieza.
  5. Botón a la web y, al pie, estado de cada fuente y cifras del proceso.
  6. **Solo para ti · coste de las ejecuciones**: las 4 últimas ejecuciones del workflow (fecha, región, duración, minutos facturables y coste) y la media y el total de todo el periodo. Sale de la API de GitHub Actions (`src/carreras/costs.py`): cada job se redondea hacia arriba al minuto y se multiplica por la tarifa del runner (`ACTIONS_USD_PER_MINUTE`, por defecto 0,006 USD/min). El importe se muestra en euros con el tipo de cambio de referencia del BCE del último día publicado (si no se puede leer, en USD). Con el repositorio público GitHub no cobra nada: la cifra es lo que costaría en uno privado. La región se lee del `run-name` del workflow.
- Límites para que el email pese poco (el resto, en la web; las cifras de la cabecera son siempre las totales):
  - **Nuevas:** como máximo 10, las de fecha más cercana.
  - **Cambios:** como máximo 10 en total, por orden de importancia: canceladas, fecha cambiada, inscripción abierta, fecha confirmada, ya tiene día, no verificadas, reaparecen, excluidas, fusionadas.
  - **Próximos 7 días:** como máximo 10. Si hay más, primero las que tienen alguna distancia de las categorías 5K, 10K, Media o Maratón; se muestran por fecha.
- Las novedades suman todas las ejecuciones de la región de los últimos 7 días, para no perder las de una ejecución manual entre semana.
- HTML pensado para clientes de correo (tablas y estilos en línea) y versión en texto plano con el mismo contenido.
- Destinatario en un secret (`NOTIFY_EMAIL`).

## 12 bis. Newsletter pública (añadida el 19/12/2026)

- Formulario en la web (bloque «Las nuevas, cada lunes.») con casilla de consentimiento obligatoria y enlace a `site/privacidad.html`.
- **Los emails de los suscriptores se guardan en Buttondown, nunca en el repositorio.** Cada suscriptor lleva su región en `metadata.region`.
- Cada semana, al salir cada región, `carreras.newsletter` crea en Buttondown un email por región, filtrado a los suscriptores de esa región. Usa el estilo del email del propietario, más resumido, con tres secciones: carreras nuevas de la más cercana a la más lejana (como mucho 10), las que se corren esa semana (como mucho 10, primero las de 5K, 10K, media y maratón) y avisos de carreras que ya estaban (se cancelan, cambian de fecha o abren inscripción; como mucho 10). El resto, en la web. Si las tres están vacías, no se crea.
- Asunto: "<N carreras nuevas> en <región> · semana <S> (<días>)", con los 7 días que empiezan el día de la ejecución (los de «esta semana») y S su semana ISO; la cabecera muestra lo mismo. Mira hacia delante, al revés que el email del propietario: el lunes 21/12/2026 la newsletter dice "semana 52 (21-27 dic)" y el email del propietario "Semana 51 (15-21 dic)".
- Por defecto se crea como borrador; con la variable `NEWSLETTER_STATUS = about_to_send` se envía sola. La clave va en el secret `BUTTONDOWN_API_KEY`.
- Puesta en marcha y detalles: `docs/newsletter.md`.

## 13. Orden de construcción

1. Esqueleto del repositorio, modelos, `regions.yaml` y lista de municipios del INE.
2. Verificar cada fuente de §4 (accesibilidad, robots.txt, términos de uso, formato) y apuntar el resultado en `docs/sources.md`.
3. Adaptadores, empezando por los de prioridad Alta, cada uno con tests sobre fixtures.
4. Normalización, validación geográfica, filtro y deduplicación.
5. CSV maestro, exportación a Excel y JSON.
6. Web en GitHub Pages.
7. Workflow semanal y email.
8. Auditoría de cobertura: comparar con el PDF del Ayuntamiento y una muestra manual de pueblos, e inventariar las plataformas de inscripción que falten.

## 14. Decisiones pendientes

- Proveedor de email (SMTP de Gmail o Resend).
- Si un adaptador necesita Playwright, valorar su coste en Actions.
- Más adelante: mapa, dominio propio y alojamiento para anuncios (Cloudflare Pages o Netlify).
