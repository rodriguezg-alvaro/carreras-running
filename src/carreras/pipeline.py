"""Punto de entrada: python -m carreras.pipeline --region comunidad-de-madrid

Recorre las fuentes configuradas de la región, ejecuta las que tienen
adaptador y guarda lo que devuelven en data/raw/. Si una fuente falla, el resto sigue y el
error queda en el resumen.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path

from carreras.config import DEFAULT_CONFIG, load_region
from carreras.geo import Municipalities
from carreras.models import RawRace, SourceKind
from carreras.overrides import MANUAL_SOURCE, load_overrides
from carreras.process import format_stats, process
from carreras.export import export_all
from carreras.store import append_run_log, read_master, upcoming, update_master, write_master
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


def save_raw(source_id: str, races: list[RawRace], raw_dir: Path | None, region_id: str) -> None:
    """Guarda lo que devolvió la fuente en data/raw/<región>/<fuente>/<fecha>.json (auditoría)."""
    if raw_dir is None:
        return
    out = raw_dir / region_id / source_id / f"{date.today().isoformat()}.json"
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
            save_raw(source_id, races, raw_dir, region_id)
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
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--site-data-dir", type=Path, default=Path("site/data"))
    parser.add_argument("--no-write", action="store_true", help="no tocar el CSV ni las exportaciones")
    parser.add_argument("--no-email", action="store_true",
                        help="esta ejecución no enviará email: sus novedades pasan al siguiente")
    parser.add_argument("--no-export", action="store_true",
                        help="no regenerar el Excel ni los JSON de la web (carreras.export)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    for noisy in ("urllib3", "requests_cache", "carreras.process"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    today = date.today()
    results = run(args.region, args.config, raw_dir=None if args.no_write else args.data_dir / "raw", only=args.only)
    region = load_region(args.region, args.config)
    municipalities = Municipalities(region.municipalities_file, region.municipality_aliases_file)
    overrides = load_overrides(region.overrides_file, region.country)
    races, stats = process(
        {r.source_id: r.races for r in results if r.status == "ok"},
        region,
        municipalities,
        {r.source_id: r.kind for r in results if r.kind is not None},
        today=today,
        overrides=overrides,
    )
    text = [summary(results), "", format_stats(stats)]

    if not args.no_write:
        report = publish(args, region.region_id, races, results, stats, today, overrides.exclude)
        text += [
            "",
            f"**Dato maestro:** {report['total_maestro']} carreras ({report['publicadas_region']} próximas publicadas). "
            f"Esta ejecución: {report['nuevas']} nuevas, {report['actualizadas']} ya conocidas, "
            f"{len(report['cambios']) - report['nuevas']} cambios relevantes.",
        ]
        if args.only:
            text.append("_Ejecución parcial (--only): las ausencias no se han contado._")

    out = "\n".join(text)
    print(out)
    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_file:
        with open(summary_file, "a", encoding="utf-8") as f:
            f.write(out + "\n")
    return 1 if any(r.status == "error" for r in results) else 0


def publish(args, region_id, races, results, stats, today, excluded=None) -> dict:
    """Actualiza data/races.csv y data/runs.json y, salvo --no-export, genera el Excel y los JSON."""
    master = args.data_dir / "races.csv"
    runs_log = args.data_dir / "runs.json"
    previous_runs = json.loads(runs_log.read_text(encoding="utf-8")) if runs_log.exists() else []
    same_day = any(r["fecha"] == today.isoformat() and r["region_id"] == region_id for r in previous_runs)

    stored = read_master(master)
    stored, report = update_master(
        stored,
        races,
        region_id,
        sources_ok={r.source_id for r in results if r.status == "ok"} | {MANUAL_SOURCE},
        today=today,
        # Una ejecución parcial o repetida el mismo día no cuenta ausencias.
        count_misses=not same_day and not args.only,
        excluded=excluded,
    )
    write_master(master, stored, today)
    published = upcoming(stored, today)
    if not args.no_export:
        export_all(args.data_dir, args.site_data_dir, args.config, today)

    entry = {
        "fecha": today.isoformat(),
        "region_id": region_id,
        "fuentes": {
            r.source_id: {"estado": r.status, "carreras": len(r.races), "error": r.error} for r in results
        },
        "descartes": dict(stats.discarded),
        "tras_deduplicar": stats.final,
        "nuevas": report.new,
        "actualizadas": report.updated,
        "total_maestro": sum(1 for s in stored if s.race.region_id == region_id),
        "publicadas": len(published),
        "publicadas_region": sum(1 for r in published if r.region_id == region_id),
        "cambios": [asdict(c) for c in report.changes],
        "email": not args.no_email,
    }
    append_run_log(runs_log, entry)
    return entry


if __name__ == "__main__":
    sys.exit(main())
