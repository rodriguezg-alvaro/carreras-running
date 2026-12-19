"""Interfaz común de los adaptadores y registro de fuentes (docs/SPEC.md §3)."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Protocol, runtime_checkable

from carreras.models import RawRace, RegionQuery, SourceKind


@runtime_checkable
class SourceAdapter(Protocol):
    id: str
    kind: SourceKind
    supported_countries: set[str]  # {"ES", "PT", ...} o {"*"}

    def fetch(self, query: RegionQuery) -> Iterable[RawRace]: ...


REGISTRY: dict[str, Callable[[], SourceAdapter]] = {}


def register(cls: type) -> type:
    """Decorador: añade el adaptador al registro con su `id`."""
    source_id = getattr(cls, "id", None)
    if not source_id:
        raise ValueError(f"{cls.__name__} no define 'id'")
    if source_id in REGISTRY:
        raise ValueError(f"Fuente duplicada: {source_id}")
    REGISTRY[source_id] = cls
    return cls


def supports_country(adapter: SourceAdapter, country: str) -> bool:
    return "*" in adapter.supported_countries or country.upper() in adapter.supported_countries
