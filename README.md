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

## Estado

- [x] 1. Esqueleto, modelos, `config/regions.yaml` y municipios del INE (179)
- [x] 2. Verificación de fuentes
- [ ] 3. Adaptadores: running.life, GoTrail y Sportmaniacs hechos; faltan PDF del Ayuntamiento y Correrjuntos
- [x] 4. Normalización, validación geográfica, filtro y deduplicación
- [ ] 5. CSV maestro, Excel y JSON
- [ ] 6. Web
- [ ] 7. Workflow semanal y email
- [ ] 8. Auditoría de cobertura
