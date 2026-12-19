# CLAUDE.md — carreras-running

Proyecto personal: recopilar cada semana, de forma automática, todas las carreras de running de 5 km a maratón (asfalto y trail) de una región. Se publican en CSV/Excel, en una web de GitHub Pages y en un email semanal. El MVP cubre la Comunidad de Madrid y debe poder ampliarse a otras regiones y países.

**Lee `docs/SPEC.md` antes de empezar cualquier tarea.** Contiene el alcance, la arquitectura, el modelo de datos, las fuentes y las reglas de negocio.

## Principios que no se negocian

- **El código va por fuente y las regiones son configuración.** Los adaptadores en `src/carreras/sources/` no contienen nada específico de Madrid: todo llega por `RegionQuery` desde `config/regions.yaml`.
- **Preparado para lo internacional:** fechas ISO, km, moneda ISO 4217, país ISO-3166 y `supported_countries` en cada adaptador.
- **El CSV es el dato maestro** (`data/races.csv`). El Excel y el JSON se generan a partir de él.
- **Una carrera = una fila.** Las distancias van como lista.
- **Nunca se borran carreras.** Pasan a `no_verificada`, `cancelada`, `celebrada` o, por corrección manual, `excluida`.
- **Scraping respetuoso:** respetar robots.txt y términos de uso, User-Agent identificable, ~1 petición/s por dominio y caché. Si una fuente lo prohíbe, no se usa.

## Convenciones

- Python 3.12. Identificadores en inglés; documentación, README, mensajes de commit y textos de la web en español.
- Cada adaptador lleva tests en `tests/` sobre fixtures HTML guardadas en `tests/fixtures/<fuente>/`. Los tests no llaman a la red.
- Antes de hacer commit: `pytest` en verde y una ejecución local del pipeline (`python -m carreras.pipeline --region comunidad-de-madrid`).
- Secretos (SMTP, emails) solo en GitHub Secrets o en un `.env` local ignorado por git. Nunca en el repositorio.
- Tras verificar una fuente, anotar en `docs/sources.md` qué se comprobó: acceso, robots.txt, formato y cobertura.

## Al terminar una tarea

Resume qué fuentes funcionan, cuántas carreras aporta cada una, cuántas quedan tras deduplicar y qué ha fallado.
