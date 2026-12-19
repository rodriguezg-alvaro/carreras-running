"""Punto de entrada: python -m carreras.pipeline --region comunidad-de-madrid

Recorre las fuentes configuradas de la región, ejecuta las que tienen
adaptador y guarda lo que devuelven en data/raw/. Si una fuente falla, el resto sigue y el
error queda en el resumen.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from carreras.config import DEFAULT_CONFIG, load_region
from carreras.geo import Municipalities
from carreras.models import RawRace, SourceKind
from carreras.process import format_stats, process
from carreras.sources import REGISTRY
from carreras.sources.base import supports_country

log = logging.getLogger("carreras")


@dataclass
class SourceResult:
    source_id: str
    status: str  # ok | error | sin_adaptador | pais_no_soportado
    races: list[RawRace] = field(default_factory=list)
    error: str | None = None
    kind: SourceKind | None = None


def save_raw(source_id: str, races: list[RawRace], raw_dir: Path | None) -> None:
    """Guarda lo que devolvió la fuente en data/raw/<fuente>/<fecha>.json (auditoría)."""
    if raw_dir is None:
        return
    out = raw_dir / source_id / f"{date.today().isoformat()}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = [r.model_dump(mode="json") for r in races]
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


def run(
    region_id: str, config_path: Path = DEFAULT_CONFIG, raw_dir: Path | None = Path("data/raw"),
    only: list[str] | None = None,
) -> list[SourceResult]:
    region = load_region(region_id, config_path)
    municipalities = Municipalities(region.municipalities_file, region.municipality_aliases_file)
    log.info("Región %s (%s): %d municipios", region.name, region.country, len(municipalities))

    results: list[SourceResult] = []
    for source_id in region.sources:
        if only and source_id not in only:
            continue
        factory = REGISTRY.get(source_id)
        if factory is None:
            results.append(SourceResult(source_id, "sin_adaptador"))
            continue
        adapter = factory()
        if not supports_country(adapter, region.country):
            results.append(SourceResult(source_id, "pais_no_soportado"))
            continue
        try:
            query = region.query_for(source_id, municipalities.normalized_names())
            races = list(adapter.fetch(query))
            save_raw(source_id, races, raw_dir)
            results.append(SourceResult(source_id, "ok", races, kind=adapter.kind))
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
    parser.add_argument("--only", nargs="*", help="ejecutar solo estas fuentes")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    results = run(args.region, args.config, only=args.only)
    print(summary(results))

    region = load_region(args.region, args.config)
    municipalities = Municipalities(region.municipalities_file, region.municipality_aliases_file)
    races, stats = process(
        {r.source_id: r.races for r in results if r.status == "ok"},
        region,
        municipalities,
        {r.source_id: r.kind for r in results if r.kind is not None},
    )
    print()
    print(format_stats(stats))
    return 1 if any(r.status == "error" for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
