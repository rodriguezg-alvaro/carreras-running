# carreras-running

Recopila cada semana, de forma automática, las carreras de running de 5 km a maratón (asfalto y trail) de una región y las publica en CSV/Excel, en una web de GitHub Pages y en un email semanal. Cubre las 50 provincias españolas (sin Ceuta ni Melilla).

- Especificación: [`docs/SPEC.md`](docs/SPEC.md)
- Estado de las fuentes: [`docs/sources.md`](docs/sources.md)

## Uso

```bash
python3.12 -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
pytest
python -m carreras.pipeline --region comunidad-de-madrid
```

Para ver qué fuentes son accesibles desde la máquina actual:

```bash
python scripts/check_sources.py
```

## Datos

| Fichero | Qué es |
|---|---|
| `data/races.csv` | **Dato maestro.** Una carrera por fila (columnas de SPEC §5). Nunca se borran filas: pasan a `celebrada`, `no_verificada`, `cancelada` o `excluida`. La columna interna `ejecuciones_sin_ver` cuenta las ejecuciones seguidas en que no ha aparecido (a las 3 pasa a `no_verificada`). |
| `data/races.xlsx` | Generado del CSV. Hoja «Próximas» (filtros, enlaces y nuevas resaltadas) y hoja «Dato maestro» con el CSV completo. No se versiona: se descarga desde la web. |
| `site/data/regiones.json`, `site/data/regiones/<región>.json` | Generados del CSV para la web: índice de provincias y carreras futuras de cada una. No se versionan. |
| `data/weekly.json` | Estado de la semana en curso: qué provincias han salido, cuáles han fallado y qué se ha enviado. |
| `data/runs.json` | Registro de cada ejecución: estado de cada fuente, descartes, nuevas y cambios relevantes (para el email). |
| `data/raw/<región>/<fuente>/<fecha>.json` | Lo que devolvió cada fuente, para auditar. No se versiona: en Actions se guarda 90 días como artefacto `raw`. |

## Web

`site/` es una página estática para GitHub Pages: lee `site/data/regiones.json` y descarga solo las carreras de la provincia que se está viendo, que se elige en el selector (`?region=<id>`; sin parámetro, Madrid). Permite filtrar por fechas, municipio, tipo, distancia, nuevas, inscripción abierta y fecha confirmada. Las fechas aún no confirmadas llevan la etiqueta «prevista». El botón «Descargar Excel» apunta a `site/data/races.xlsx`, que el workflow copia desde `data/races.xlsx` al desplegar (trae todas las provincias).

Para verla en local:

```bash
python -m carreras.export && cp data/races.xlsx site/data/ && python -m http.server 8000 -d site
```

Una carrera se reconoce de una semana a otra aunque la fuente cambie su nombre: primero por la URL de la fuente (si las fechas están a menos de 120 días; running.life reutiliza la URL en cada edición), luego por `race_id` y, si no, con las reglas de deduplicación. Una ejecución parcial (`--only`) o repetida el mismo día no cuenta ausencias.

## Automatización semanal

El workflow «Actualización semanal» (`.github/workflows/weekly.yml`) ejecuta una provincia cada 30 minutos desde el lunes a las 00:00, hora peninsular (también en verano). El turno de cada una está en `config/regions.yaml` (`slot`):

| Turno | Provincia | Turno | Provincia |
|---|---|---|---|
| lunes 00:00 | A Coruña | lunes 12:30 | Huesca |
| lunes 00:30 | Álava | lunes 13:00 | Baleares |
| lunes 01:00 | Albacete | lunes 13:30 | Jaén |
| lunes 01:30 | Alicante | lunes 14:00 | La Rioja |
| lunes 02:00 | Almería | lunes 14:30 | Las Palmas |
| lunes 02:30 | Asturias | lunes 15:00 | León |
| lunes 03:00 | Sevilla | lunes 15:30 | Lleida |
| lunes 03:30 | Ávila | lunes 16:00 | Lugo |
| lunes 04:00 | Badajoz | lunes 16:30 | Málaga |
| lunes 04:30 | Bizkaia | lunes 17:00 | Murcia |
| lunes 05:00 | Burgos | lunes 17:30 | Navarra |
| lunes 05:30 | Cáceres | lunes 18:00 | Ourense |
| lunes 06:00 | Madrid | lunes 18:30 | Palencia |
| lunes 06:30 | Cádiz | lunes 19:00 | Pontevedra |
| lunes 07:00 | Cantabria | lunes 19:30 | Salamanca |
| lunes 07:30 | Castellón | lunes 20:00 | Tenerife |
| lunes 08:00 | Ciudad Real | lunes 20:30 | Segovia |
| lunes 08:30 | Córdoba | lunes 21:00 | Soria |
| lunes 09:00 | Barcelona | lunes 21:30 | Tarragona |
| lunes 09:30 | Cuenca | lunes 22:00 | Teruel |
| lunes 10:00 | Gipuzkoa | lunes 22:30 | Toledo |
| lunes 10:30 | Girona | lunes 23:00 | Valencia |
| lunes 11:00 | Granada | lunes 23:30 | Valladolid |
| lunes 11:30 | Guadalajara | martes 00:00 | Zamora |
| lunes 12:00 | Huelva | martes 00:30 | Zaragoza |

**Los horarios son aproximados.** GitHub puede retrasar horas un lanzamiento programado o no llegar a hacerlo, y si se acumulan varios solo guarda uno en espera. Para que no se quede ninguna provincia sin salir, un lanzamiento no es «de» una provincia: mira `data/weekly.json` y ejecuta todas las que ya deberían haber salido y no lo han hecho. Si va puntual es una; si llega tarde, recupera las demás. El martes hay lanzamientos de repesca cada hora (de 01:15 a 23:15) que terminan enseguida si no queda nada.

Cada lanzamiento:

1. Ejecuta las provincias pendientes, una detrás de otra, y sube `data/` después de cada una. Pasados 150 minutos no empieza otra: la coge el siguiente.
2. Si una falla, sigue con las demás y la reintenta en los lanzamientos siguientes (hasta 3 intentos). Si solo falla alguna fuente, publica lo que hayan dado las otras y lo anota como aviso.
3. Regenera el Excel y los JSON y publica la web en GitHub Pages.
4. Crea la newsletter de cada provincia que acaba de salir.
5. Cuando han salido todas (o el martes a las 12:00, con las que falten) envía **un único email** al propietario: cuántas han salido bien, cuántas mal y qué problemas ha habido.

Un fallo en una provincia no pone el workflow en rojo, para no recibir además los avisos de GitHub: sale en el resumen. En rojo solo termina si falla el propio proceso.

A mano, desde *Actions*: `pendientes` ejecuta todo lo que falte de esta semana; eligiendo una provincia, solo esa.

### Añadir una región

Un bloque en `config/regions.yaml` (con su `slot`), la lista de municipios (`scripts/ine_municipios.py` la saca del Excel del INE) y su nombre en las opciones de `weekly.yml`. La web la coge sola.

### Puesta en marcha (una sola vez)

1. **Rama principal:** GitHub solo lanza los workflows programados desde la rama por defecto, y el entorno `github-pages` solo despliega desde ella. Hay que fusionar este trabajo en `main`.
2. **Pages:** *Settings → Pages → Build and deployment → Source: GitHub Actions*.
3. **Permisos:** *Settings → Actions → General → Workflow permissions: Read and write* (el workflow hace commit de los datos).
4. **Secrets** (*Settings → Secrets and variables → Actions*), nunca en el repositorio:

| Secret | Valor |
|---|---|
| `SMTP_USER` | Gmail: tu dirección. Resend: `resend` |
| `SMTP_PASSWORD` | Gmail: una [contraseña de aplicación](https://myaccount.google.com/apppasswords) (requiere verificación en dos pasos). Resend: la API key |
| `NOTIFY_EMAIL` | Destinatario del email |
| `SMTP_HOST` | Opcional. Por defecto `smtp.gmail.com`; Resend: `smtp.resend.com` |
| `SMTP_PORT` | Opcional. Por defecto `465` (SSL); `587` usa STARTTLS |
| `SMTP_FROM` | Opcional. Remitente; por defecto `SMTP_USER`. Con Resend, una dirección de un dominio verificado |

Sin estos secrets el workflow funciona igual, pero no envía el email (deja un aviso y la vista previa). La URL de la web del email se calcula sola; si usas un dominio propio, créala como *variable* `SITE_URL`.

Para ver el email resumen en local sin enviarlo (deja `email-preview/resumen.html` y `resumen.txt`):

```bash
python -m carreras.weekly notify --dry-run
```

El email detallado de una provincia (nuevas, cambios y costes), que antes salía cada lunes, ya no se envía solo, pero se puede generar a mano:

```bash
python -m carreras.notify --region comunidad-de-madrid --dry-run
```

## Correcciones manuales

Lo que las reglas automáticas no resuelven se corrige en `config/overrides/<region>.yaml` (cada entrada con su `reason`):

- **`merge`**: dos o más URLs de fuente (columna `urls_fuente` del CSV) que son la misma carrera. Manda la fuente más fiable. Si ya estaban en el CSV como filas separadas, la sobrante pasa a `excluida` con la nota «duplicado: fusionada con …» (lo mismo ocurre cuando las reglas automáticas fusionan dos filas que antes iban por separado).
- **`exclude`**: una URL de fuente que no es de la región o no es una carrera. Si ya estaba en el CSV, pasa a `excluida` y deja de publicarse.
- **`add`**: una carrera que no publica ninguna fuente (nombre, fecha, municipio y distancias). Pasa por los mismos filtros que el resto y aparece en la web como «añadida a mano».

Los cambios se aplican en la siguiente ejecución del pipeline. El archivo de Madrid trae comentado un ejemplo de `add`.

## Auditoría de cobertura

`data/audit/*.csv` son listas de referencia (de otras webs o hechas a mano) con las columnas `nombre, fecha, municipio, url, nota`. Para compararlas con el dato maestro y con lo que devolvieron las fuentes:

```bash
python -m carreras.audit --region comunidad-de-madrid data/audit/*.csv
```

Resultados y recomendaciones en `docs/coverage.md`.

## Estado

- [x] 1. Esqueleto, modelos, `config/regions.yaml` y municipios del INE (179)
- [x] 2. Verificación de fuentes
- [x] 3. Adaptadores: running.life, GoTrail, Sportmaniacs, Correrjuntos, dorsal.pro y Youevent (el PDF del Ayuntamiento se descarta: no hay calendario vigente)
- [x] 4. Normalización, validación geográfica, filtro y deduplicación
- [x] 5. CSV maestro, Excel y JSON
- [x] 6. Web (`site/index.html`)
- [x] 7. Workflow semanal y email (`.github/workflows/weekly.yml`, `src/carreras/notify.py`)
- [x] 8. Auditoría de cobertura (`docs/coverage.md`): cobertura estimada del 80–90 %
