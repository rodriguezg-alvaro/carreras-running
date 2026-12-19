"""De lo que devuelven las fuentes a una lista limpia de carreras (paso 4).

    RawRace[] -> geo-validate -> normalize -> filtros -> dedupe -> Race[]
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date

from carreras.config import RegionConfig
from carreras.dedupe import dedupe, merge
from carreras.geo import Municipalities
from carreras.models import SOURCE_KIND_PRIORITY, Race, RawRace, SourceKind
from carreras.normalize import MAX_KM, MIN_KM, in_scope, is_running_race, to_race
from carreras.overrides import MANUAL_SOURCE, Overrides, apply_merges

log = logging.getLogger(__name__)


@dataclass
class ProcessStats:
    raw: Counter = field(default_factory=Counter)        # por fuente
    kept: Counter = field(default_factory=Counter)       # por fuente, antes de deduplicar
    discarded: Counter = field(default_factory=Counter)  # por motivo
    discarded_examples: dict[str, list[str]] = field(default_factory=dict)
    without_distance: int = 0
    final: int = 0
    multi_source: int = 0

    def discard(self, reason: str, raw: RawRace) -> None:
        self.discarded[reason] += 1
        examples = self.discarded_examples.setdefault(reason, [])
        if len(examples) < 10:
            examples.append(f"{raw.name} ({raw.municipality}, {raw.date_text}) [{raw.source}]")
        log.info("Descartada (%s): %s — %s, %s", reason, raw.name, raw.municipality, raw.source_url)


def process(
    raw_by_source: dict[str, list[RawRace]],
    region: RegionConfig,
    municipalities: Municipalities,
    source_kinds: dict[str, SourceKind],
    today: date | None = None,
    overrides: Overrides | None = None,
) -> tuple[list[Race], ProcessStats]:
    today = today or date.today()
    stats = ProcessStats()
    overrides = overrides or Overrides()
    if overrides.add:
        raw_by_source = {MANUAL_SOURCE: overrides.add, **raw_by_source}
        source_kinds = {MANUAL_SOURCE: SourceKind.OFICIAL, **source_kinds}
    order = {s: i for i, s in enumerate([MANUAL_SOURCE, *region.sources])}

    def priority(race: Race) -> tuple[int, int]:
        return min(
            (SOURCE_KIND_PRIORITY[source_kinds.get(s, SourceKind.EDITORIAL)], order.get(s, 99))
            for s in race.fuentes
        )

    races: list[Race] = []
    for source_id, raws in raw_by_source.items():
        stats.raw[source_id] += len(raws)
        for raw in raws:
            if overrides.is_excluded([raw.source_url]):
                stats.discard("excluida a mano", raw)
                continue
            race = _process_one(raw, region, municipalities, today, stats)
            if race is not None:
                stats.kept[source_id] += 1
                races.append(race)

    merged = dedupe(races, priority)
    merged = apply_merges(merged, overrides, lambda group: merge(group, priority))
    merged.sort(key=lambda r: (r.fecha_inicio, r.municipio, r.nombre))
    stats.final = len(merged)
    stats.multi_source = sum(1 for r in merged if len(r.fuentes) > 1)
    stats.without_distance = sum(1 for r in merged if not r.distancias_km)
    return merged, stats


def _process_one(
    raw: RawRace, region: RegionConfig, municipalities: Municipalities, today: date, stats: ProcessStats
) -> Race | None:
    row = municipalities.match(raw.municipality)
    if row is None:
        stats.discard("municipio fuera de la región", raw)
        return None
    if not is_running_race(raw):
        stats.discard("no es carrera a pie", raw)
        return None
    race = to_race(
        raw,
        municipality=row["nombre"],
        province=row.get("provincia") or "",
        region_id=region.region_id,
        country=region.country,
        seen_on=today,
    )
    if race is None:
        stats.discard("sin fecha", raw)
        return None
    if race.ultimo_dia() < today:
        stats.discard("ya celebrada", raw)
        return None
    if race.distancias_km and not in_scope(race.distancias_km):
        stats.discard(f"ninguna distancia entre {MIN_KM} y {MAX_KM} km", raw)
        return None
    if not race.distancias_km:
        # No se descarta: falta abrir la ficha o la web oficial (SPEC §6).
        race.notas = "; ".join(filter(None, [race.notas, "sin distancia: revisar"]))
    return race


def format_stats(stats: ProcessStats) -> str:
    lines = ["| Fuente | Recibidas | Válidas |", "|---|---|---|"]
    for source, n in stats.raw.items():
        lines.append(f"| {source} | {n} | {stats.kept[source]} |")
    lines += ["", "| Descarte | Carreras |", "|---|---|"]
    for reason, n in stats.discarded.most_common():
        lines.append(f"| {reason} | {n} |")
    lines += [
        "",
        f"**Tras deduplicar: {stats.final} carreras** "
        f"({stats.multi_source} en varias fuentes, {stats.without_distance} sin distancia conocida).",
    ]
    return "\n".join(lines)


