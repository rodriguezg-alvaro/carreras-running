"""Carga de config/regions.yaml y construcción de RegionQuery."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

from carreras.models import RegionQuery

DEFAULT_CONFIG = Path("config/regions.yaml")


@dataclass(frozen=True)
class RegionConfig:
    region_id: str
    country: str
    name: str
    municipalities_file: Path
    sources: dict[str, dict]
    municipality_aliases_file: Path | None = None
    overrides_file: Path | None = None  # correcciones manuales (carreras.overrides)
    short: str = ""   # nombre corto para la web («Málaga»)
    place: str = ""   # para frases: «los municipios de {la provincia de Málaga}»
    group: str = ""   # comunidad autónoma (agrupa el selector de la web)
    slot: str = ""    # turno semanal, hora peninsular: «lunes 00:30» (carreras.weekly)

    def query_for(self, source_id: str, municipalities: frozenset[str] = frozenset()) -> RegionQuery:
        return RegionQuery(
            region_id=self.region_id,
            country=self.country,
            name=self.name,
            params=dict(self.sources.get(source_id) or {}),
            municipalities=municipalities,
        )


def load_regions(path: Path = DEFAULT_CONFIG) -> dict[str, RegionConfig]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    regions = {}
    for region_id, cfg in data.items():
        regions[region_id] = RegionConfig(
            region_id=region_id,
            country=cfg["country"],
            name=cfg["name"],
            municipalities_file=Path(cfg["municipalities_file"]),
            sources={k: (v or {}) for k, v in (cfg.get("sources") or {}).items()},
            municipality_aliases_file=(
                Path(cfg["municipality_aliases_file"]) if cfg.get("municipality_aliases_file") else None
            ),
            overrides_file=Path(cfg["overrides_file"]) if cfg.get("overrides_file") else None,
            short=cfg.get("short") or cfg["name"],
            place=cfg.get("place") or cfg["name"],
            group=cfg.get("group") or "",
            slot=cfg.get("slot") or "",
        )
    return regions


def load_region(region_id: str, path: Path = DEFAULT_CONFIG) -> RegionConfig:
    regions = load_regions(path)
    if region_id not in regions:
        raise KeyError(f"Región desconocida: {region_id}. Disponibles: {', '.join(regions)}")
    return regions[region_id]
