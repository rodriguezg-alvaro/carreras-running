# carreras-running

Recopila cada semana, de forma automática, las carreras de running de 5 km a maratón (asfalto y trail) de una región y las publica en CSV/Excel, en una web de GitHub Pages y en un email semanal. El MVP cubre la Comunidad de Madrid; desde el 19/12/2026 también se recopilan las provincias de Barcelona y Sevilla.

- Especificación: [`docs/SPEC.md`](docs/SPEC.md)
- Estado de las fuentes: [`docs/sources.md`](docs/sources.md)

## Uso

```bash
python3.12 -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
pytest
python -m carreras.pipeline --region comunidad-de-madrid
python -m carreras.pipeline --region provincia-de-barcelona
python -m carreras.pipeline --region provincia-de-sevilla
```

Para ver qué fuentes son accesibles desde la máquina actual:

```bash
python scripts/check_sources.py
```

## Datos

| Fichero | Qué es |
|---|---|
| `data/races.csv` | **Dato maestro.** Una carrera por fila (columnas de SPEC §5). Nunca se borran filas: pasan a `celebrada`, `no_verificada`, `cancelada` o `excluida`. La columna interna `ejecuciones_sin_ver` cuenta las ejecuciones seguidas en que no ha aparecido (a las 3 pasa a `no_verificada`). |
| `data/races.xlsx` | Generado del CSV. Hoja «Próximas» (filtros, enlaces y nuevas resaltadas) y hoja «Dato maestro» con el CSV completo. |
| `site/data/races.json` | Generado del CSV para la web: solo carreras futuras. |
| `data/runs.json` | Registro de cada ejecución: estado de cada fuente, descartes, nuevas y cambios relevantes (para el email). |
| `data/raw/<región>/<fuente>/<fecha>.json` | Lo que devolvió cada fuente, para auditar. |

## Web

`site/` es una página estática para GitHub Pages: lee `site/data/races.json` (todas las regiones juntas) y muestra una región cada vez, que se elige en el selector de ciudad (`?region=<id>`; sin parámetro, Madrid). Permite filtrar por fechas, municipio, tipo, distancia, nuevas, inscripción abierta y fecha confirmada. Las fechas aún no confirmadas llevan la etiqueta «prevista». El botón «Descargar Excel» apunta a `site/data/races.xlsx`, que el workflow del paso 7 copiará desde `data/races.xlsx` al desplegar (no se versiona).

Para verla en local:

```bash
cp data/races.xlsx site/data/ && python -m http.server 8000 -d site
```

Una carrera se reconoce de una semana a otra aunque la fuente cambie su nombre: primero por la URL de la fuente (si las fechas están a menos de 120 días; running.life reutiliza la URL en cada edición), luego por `race_id` y, si no, con las reglas de deduplicación. Una ejecución parcial (`--only`) o repetida el mismo día no cuenta ausencias.

## Automatización semanal

El workflow «Actualización semanal» (`.github/workflows/weekly.yml`) se lanza cada lunes una vez por región, y también a mano desde la pestaña *Actions* (eligiendo la región):

| Región | Hora (España, invierno) | Cron (UTC) |
|---|---|---|
| Provincia de Sevilla | 03:00 | `0 2 * * 1` |
| Comunidad de Madrid | 06:00 | `0 5 * * 1` |
| Provincia de Barcelona | 09:00 | `0 8 * * 1` |

Los cron van en UTC, así que en verano se lanzan una hora más tarde (04:00, 07:00 y 10:00). Cada ejecución hace esto con su región:

1. Ejecuta el pipeline y escribe el resumen de cada fuente en el *job summary*.
2. Hace commit de `data/` y `site/data/` si han cambiado.
3. Copia `data/races.xlsx` a `site/` y publica la web en GitHub Pages.
4. Envía el email semanal de esa región (uno para cada región) y guarda una vista previa como artefacto (`email-preview`).
5. Si alguna fuente ha fallado, los datos de las demás se publican igual, el email lo cuenta y el workflow termina en rojo para que se vea.

Las regiones comparten `data/` y `site/`, así que nunca corren dos a la vez: si lanzas Madrid mientras corre Barcelona, Madrid espera en cola y empieza desde los datos que Barcelona acaba de subir. GitHub solo mantiene **una** ejecución en espera: si lanzas una tercera mientras tanto, se cancela la que esperaba. Si aun así los datos cambian durante una ejecución, esta se para antes de publicar (la web se queda como estaba) y basta con volver a lanzarla. Por eso los cron de las regiones están separados tres horas; a mano, lanza las regiones de una en una.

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

Para probar el email en local sin enviarlo:

```bash
python -m carreras.notify --region comunidad-de-madrid --dry-run
```

Deja `email-preview/email.txt` y `email-preview/email.html`. Para enviarlo de verdad, pon las variables anteriores en un `.env` local (ignorado por git):

```bash
set -a && . ./.env && set +a && python -m carreras.notify --region comunidad-de-madrid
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
