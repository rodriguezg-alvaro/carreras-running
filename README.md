# carreras-running

Recopila cada semana, de forma automática, las carreras de running de 5 km a maratón (asfalto y trail) de una región y las publica en CSV/Excel, en una web de GitHub Pages y en un email semanal. El MVP cubre la Comunidad de Madrid.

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
| `data/races.csv` | **Dato maestro.** Una carrera por fila (columnas de SPEC §5). Nunca se borran filas: pasan a `celebrada`, `no_verificada` o `cancelada`. La columna interna `ejecuciones_sin_ver` cuenta las ejecuciones seguidas en que no ha aparecido (a las 3 pasa a `no_verificada`). |
| `data/races.xlsx` | Generado del CSV. Hoja «Próximas» (filtros, enlaces y nuevas resaltadas) y hoja «Dato maestro» con el CSV completo. |
| `site/data/races.json` | Generado del CSV para la web: solo carreras futuras. |
| `data/runs.json` | Registro de cada ejecución: estado de cada fuente, descartes, nuevas y cambios relevantes (para el email). |
| `data/raw/<fuente>/<fecha>.json` | Lo que devolvió cada fuente, para auditar. |

## Web

`site/` es una página estática para GitHub Pages: lee `site/data/races.json` y permite filtrar por fechas, municipio, tipo, distancia, nuevas, inscripción abierta y fecha confirmada. Las fechas aún no confirmadas llevan la etiqueta «prevista». El botón «Descargar Excel» apunta a `site/data/races.xlsx`, que el workflow del paso 7 copiará desde `data/races.xlsx` al desplegar (no se versiona).

Para verla en local:

```bash
cp data/races.xlsx site/data/ && python -m http.server 8000 -d site
```

Una carrera se reconoce de una semana a otra aunque la fuente cambie su nombre: primero por la URL de la fuente (si las fechas están a menos de 120 días; running.life reutiliza la URL en cada edición), luego por `race_id` y, si no, con las reglas de deduplicación. Una ejecución parcial (`--only`) o repetida el mismo día no cuenta ausencias.

## Estado

- [x] 1. Esqueleto, modelos, `config/regions.yaml` y municipios del INE (179)
- [x] 2. Verificación de fuentes
- [ ] 3. Adaptadores: running.life, GoTrail y Sportmaniacs hechos; faltan PDF del Ayuntamiento y Correrjuntos
- [x] 4. Normalización, validación geográfica, filtro y deduplicación
- [x] 5. CSV maestro, Excel y JSON
- [x] 6. Web (`site/index.html`)
- [ ] 7. Workflow semanal y email
- [ ] 8. Auditoría de cobertura
