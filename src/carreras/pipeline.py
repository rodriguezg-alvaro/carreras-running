"""Punto de entrada: python -m carreras.pipeline --region comunidad-de-madrid

Por ahora (pasos 1-2 de §13) recorre las fuentes configuradas de la región y
ejecuta las que ya tienen adaptador. Si una fuente falla, el resto sigue y el
error queda en el resumen.
"""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import dataclass, field
from pathlib import Path

from carreras.config import DEFAULT_CONFIG, load_region
from carreras.geo import Municipalities
from carreras.models import RawRace
from carreras.sources import REGISTRY
from carreras.sources.base import supports_country

log = logging.getLogger("carreras")


@dataclass
class SourceResult:
    source_id: str
    status: str  # ok | error | sin_adaptador | pais_no_soportado
    races: list[RawRace] = field(default_factory=list)
    error: str | None = None


def run(region_id: str, config_path: Path = DEFAULT_CONFIG) -> list[SourceResult]:
    region = load_region(region_id, config_path)
    municipalities = Municipalities(region.municipalities_file)
    log.info("Región %s (%s): %d municipios", region.name, region.country, len(municipalities))

    results: list[SourceResult] = []
    for source_id in region.sources:
        factory = REGISTRY.get(source_id)
        if factory is None:
            results.append(SourceResult(source_id, "sin_adaptador"))
            continue
        adapter = factory()
        if not supports_country(adapter, region.country):
            results.append(SourceResult(source_id, "pais_no_soportado"))
            continue
        try:
            races = list(adapter.fetch(region.query_for(source_id)))
            results.append(SourceResult(source_id, "ok", races))
        except Exception as exc:  # una fuente caída no para el proceso
            log.exception("Fuente %s ha fallado", source_id)
            results.append(SourceResult(source_id, "error", error=f"{type(exc).__name__}: {exc}"))
    return results


def summary(results: list[SourceResult]) -> str:
    lines = ["| Fuente | Estado | Carreras | Error |", "|---|---|---|---|"]
    for r in results:
        lines.append(f"| {r.source_id} | {r.status} | {len(r.races)} | {r.error or ''} |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Recopila carreras de una región.")
    parser.add_argument("--region", required=True)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    results = run(args.region, args.config)
    print(summary(results))
    return 1 if any(r.status == "error" for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
