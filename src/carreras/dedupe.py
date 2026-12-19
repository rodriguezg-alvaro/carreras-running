"""Fusión y deduplicación de carreras entre fuentes (docs/SPEC.md §6).

- Candidatas a duplicado: fecha a ±1 día y mismo municipio.
- Se comparan los nombres normalizados (normalize.name_key) con rapidfuzz
  `token_set_ratio`; a partir de 85 son la misma carrera.
- Al fusionar, cada campo sale de la fuente de mayor prioridad
  (oficial > inscripción > agregador > editorial); las distancias se unen y
  las fuentes se acumulan.
"""

from __future__ import annotations

from collections.abc import Callable

from rapidfuzz import fuzz

from carreras.models import Race, RaceType, RegistrationStatus
from carreras.normalize import categories, merge_distances, name_key

SIMILARITY_THRESHOLD = 85


def same_race(a: Race, b: Race, threshold: int = SIMILARITY_THRESHOLD) -> bool:
    if a.municipio != b.municipio:
        return False
    if abs((a.fecha_inicio - b.fecha_inicio).days) > 1:
        return False
    ka, kb = name_key(a.nombre), name_key(b.nombre)
    if not ka or not kb:
        return ka == kb
    if min(len(ka.split()), len(kb.split())) == 1:
        # Con una sola palabra significativa ("Cross", "Leganés"), token_set_ratio
        # daría 100 con cualquier nombre que la contenga: se pide parecido total.
        return fuzz.ratio(ka, kb) >= threshold
    return fuzz.token_set_ratio(ka, kb) >= threshold


# Campos que se rellenan "el primero que lo tenga", en orden de prioridad.
_FIRST_FIELDS = (
    "fecha_fin", "hora_salida", "distrito_zona", "lat", "lon", "precio_min", "precio_max",
    "url_oficial", "url_inscripcion", "notas",
)


def merge(races: list[Race], priority: Callable[[Race], int]) -> Race:
    """Fusiona varias filas de la misma carrera. `priority`: menor = más fiable."""
    ordered = sorted(races, key=priority)
    best = ordered[0]
    data = best.model_dump()
    # Algunas plataformas escriben el nombre en mayúsculas: mejor el de otra fuente.
    if best.nombre.isupper():
        data["nombre"] = next((r.nombre for r in ordered if not r.nombre.isupper()), best.nombre)

    for name in _FIRST_FIELDS:
        if data[name] is None:
            data[name] = next((getattr(r, name) for r in ordered if getattr(r, name) is not None), None)
    if data["precio_min"] is not None:
        data["moneda"] = next(r.moneda for r in ordered if r.precio_min is not None)

    if best.tipo == RaceType.DESCONOCIDO:
        data["tipo"] = next((r.tipo for r in ordered if r.tipo != RaceType.DESCONOCIDO), best.tipo)
    if best.inscripcion_estado == RegistrationStatus.DESCONOCIDO:
        data["inscripcion_estado"] = next(
            (r.inscripcion_estado for r in ordered if r.inscripcion_estado != RegistrationStatus.DESCONOCIDO),
            best.inscripcion_estado,
        )

    distances = merge_distances([d for r in ordered for d in r.distancias_km])
    data["distancias_km"] = distances
    data["categorias"] = categories(distances)
    desnivel: dict[float, int] = {}
    for r in reversed(ordered):
        desnivel.update(r.desnivel_positivo_m)
    data["desnivel_positivo_m"] = desnivel

    data["fecha_confirmada"] = all(r.fecha_confirmada for r in ordered)
    data["fuentes"] = _unique(s for r in ordered for s in r.fuentes)
    data["urls_fuente"] = _unique(u for r in ordered for u in r.urls_fuente)
    data["primera_vez_visto"] = min(r.primera_vez_visto for r in ordered)
    data["ultima_vez_visto"] = max(r.ultima_vez_visto for r in ordered)
    notes = _unique(n for r in ordered if r.notas for n in r.notas.split("; "))
    if distances:
        notes = [n for n in notes if not n.startswith("sin distancia")]
    data["notas"] = "; ".join(notes) or None
    return Race(**data)


def dedupe(races: list[Race], priority: Callable[[Race], int]) -> list[Race]:
    """Agrupa las carreras duplicadas y devuelve una fila por carrera."""
    groups: list[list[Race]] = []
    # Recorremos en orden de prioridad para que cada grupo arranque con la mejor fuente.
    for race in sorted(races, key=lambda r: (priority(r), r.fecha_inicio, r.nombre)):
        for group in groups:
            if any(same_race(race, other) for other in group):
                group.append(race)
                break
        else:
            groups.append([race])
    merged = [merge(g, priority) if len(g) > 1 else g[0] for g in groups]
    return sorted(merged, key=lambda r: (r.fecha_inicio, r.municipio, r.nombre))


def _unique(items) -> list:
    out: list = []
    for item in items:
        if item not in out:
            out.append(item)
    return out
