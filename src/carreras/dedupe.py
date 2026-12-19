"""Fusión y deduplicación de carreras entre fuentes (docs/SPEC.md §6).

- Candidatas a duplicado: mismo municipio y fecha a ±1 día; si una fecha es
  imprecisa (solo mes o prevista), hasta 15 días de margen con nombres casi iguales.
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
# Con fechas imprecisas (solo mes, o fecha prevista sin confirmar) se admite más
# distancia entre fechas, pero solo si los nombres son prácticamente iguales.
STRONG_THRESHOLD = 95
LOOSE_DAYS = 15


def _date_window(a: Race, b: Race) -> str | None:
    """'cerca' si las fechas encajan, 'holgada' si solo encajan siendo imprecisas."""
    if "mes" in (a.fecha_precision, b.fecha_precision):
        lo = max(a.fecha_inicio, b.fecha_inicio)
        hi = min(a.ultimo_dia(), b.ultimo_dia())
        gap = (lo - hi).days  # <= 0: los intervalos se solapan
        if gap <= 0:
            return "cerca"
        return "holgada" if gap <= LOOSE_DAYS else None
    days = abs((a.fecha_inicio - b.fecha_inicio).days)
    if days <= 1:
        return "cerca"
    unconfirmed = not (a.fecha_confirmada and b.fecha_confirmada)
    return "holgada" if unconfirmed and days <= LOOSE_DAYS else None


def same_race(a: Race, b: Race, threshold: int = SIMILARITY_THRESHOLD) -> bool:
    if a.municipio != b.municipio:
        return False
    window = _date_window(a, b)
    if window is None:
        return False
    if window == "holgada":
        threshold = max(threshold, STRONG_THRESHOLD)
    ka, kb = name_key(a.nombre), name_key(b.nombre)
    if not ka or not kb:
        return ka == kb
    wa, wb = ka.split(), kb.split()
    if min(len(wa), len(wb)) == 1:
        # Con una sola palabra significativa ("Cross", "Leganés"), token_set_ratio
        # daría 100 con cualquier nombre que la contenga: se pide parecido total,
        # salvo que sea una palabra larga y propia ("Villaretrail") en fecha cercana.
        word, other = (wa[0], wb) if len(wa) == 1 else (wb[0], wa)
        if window == "cerca" and len(word) >= 8 and word in other:
            return True
        return fuzz.ratio(ka, kb) >= threshold
    return fuzz.token_set_ratio(ka, kb) >= threshold


SAME_DISTANCE_RATIO = 0.10


def union_distances(lists: list[list[float]]) -> list[float]:
    """Une las distancias de varias fuentes, en orden de prioridad. Una distancia a
    menos de un 10 % de otra ya incluida es la misma prueba con otra cifra (10 km
    redondeados frente a los 10,4 medidos): manda la de la fuente prioritaria."""
    out: list[float] = []
    for values in lists:
        for d in values:
            if not any(abs(d - o) < SAME_DISTANCE_RATIO * max(d, o) for o in out):
                out.append(d)
    return merge_distances(out)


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

    distances = union_distances([r.distancias_km for r in ordered])
    data["distancias_km"] = distances
    data["categorias"] = categories(distances)
    desnivel: dict[float, int] = {}
    for r in reversed(ordered):
        desnivel.update(r.desnivel_positivo_m)
    data["desnivel_positivo_m"] = {k: v for k, v in desnivel.items() if k in distances}

    # Fecha: la confirmada gana a la prevista y la que tiene día a la de solo mes,
    # aunque venga de una fuente menos prioritaria.
    with_day = [r for r in ordered if r.fecha_precision == "dia"]
    dated = next((r for r in with_day if r.fecha_confirmada), with_day[0] if with_day else best)
    data["fecha_inicio"], data["fecha_fin"] = dated.fecha_inicio, dated.fecha_fin
    data["fecha_precision"] = dated.fecha_precision
    data["fecha_confirmada"] = dated.fecha_confirmada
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
