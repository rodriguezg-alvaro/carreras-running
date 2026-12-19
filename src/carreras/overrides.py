"""Correcciones manuales de una región (config/overrides/<region>.yaml).

Para lo que las reglas automáticas no resuelven:

- merge:   carreras que son la misma aunque las reglas no lo vean (fechas o nombres
           demasiado distintos). Se identifican por la URL de alguna de sus fuentes.
- exclude: carreras que una fuente pone en la región por error. No se borran: las
           que ya estaban en el dato maestro pasan a `excluida` y dejan de publicarse.
- add:     carreras que no publica ninguna fuente. Entran como fuente «manual», con la
           máxima prioridad, y pasan por la misma normalización y filtros que el resto.

Todas las entradas llevan `reason`, para saber por qué se hizo cada corrección.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from carreras.models import RawRace

MANUAL_SOURCE = "manual"


@dataclass
class Overrides:
    merge: list[list[str]] = field(default_factory=list)
    exclude: dict[str, str] = field(default_factory=dict)  # url -> motivo
    add: list[RawRace] = field(default_factory=list)

    def is_excluded(self, urls: list[str]) -> str | None:
        """El motivo si alguna de las URLs está excluida."""
        return next((self.exclude[u] for u in urls if u in self.exclude), None)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def load_overrides(path: Path | None, country: str) -> Overrides:
    if path is None or not path.exists():
        return Overrides()
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    out = Overrides()
    for item in data.get("merge") or []:
        urls = list(item["urls"])
        if len(urls) < 2:
            raise ValueError(f"{path}: merge necesita al menos dos URLs: {urls}")
        out.merge.append(urls)
    for item in data.get("exclude") or []:
        out.exclude[item["url"]] = item["reason"]
    for item in data.get("add") or []:
        date_text = str(item["date"])
        out.add.append(RawRace(
            source=MANUAL_SOURCE,
            # Única por carrera: el dato maestro reconoce las carreras por su URL.
            source_url=f"manual:{_slug(item['name'])}-{date_text}",
            name=item["name"],
            date_text=date_text,
            date_confirmed=bool(item.get("confirmed", True)),
            start_time=item.get("time"),
            municipality=item["municipality"],
            country=country,
            distances_text=[str(d) for d in item.get("distances") or []],
            race_type_hint=item.get("type"),
            price_text=[str(p) for p in item.get("prices") or []],
            currency=item.get("currency"),
            official_url=item.get("official_url"),
            registration_url=item.get("registration_url"),
            extra={"motivo": item["reason"]},
        ))
    return out


def apply_merges(races: list, overrides: Overrides, merge: Callable[[list], object]) -> list:
    """Fusiona las carreras de cada grupo de `merge` (ya deduplicadas por las reglas)."""
    for urls in overrides.merge:
        group = [r for r in races if set(r.urls_fuente) & set(urls)]
        if len(group) < 2:
            continue
        ids = {id(r) for r in group}
        races = [r for r in races if id(r) not in ids] + [merge(group)]
    return races
