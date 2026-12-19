"""Utilidades comunes para leer HTML de las fuentes."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any, Protocol

from selectolax.lexbor import LexborHTMLParser as HTMLParser, LexborNode as Node

log = logging.getLogger(__name__)


class HttpGetter(Protocol):
    """Lo mínimo que un adaptador necesita del cliente HTTP (PoliteClient o un doble de test)."""

    def get(self, url: str) -> Any: ...  # devuelve algo con .text y .url


def text(node: Node | None) -> str:
    """Texto de un nodo con los espacios colapsados."""
    if node is None:
        return ""
    return re.sub(r"\s+", " ", node.text(separator=" ")).strip()


def json_ld(tree: HTMLParser) -> Iterator[dict[str, Any]]:
    """Todos los objetos JSON-LD de la página (aplana listas y @graph)."""
    for node in tree.css('script[type="application/ld+json"]'):
        raw = node.text() or ""
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            # Algunas webs dejan comas colgando ("},\n }"): se quitan y se reintenta.
            try:
                data = json.loads(re.sub(r",\s*([}\]])", r"\1", raw))
            except json.JSONDecodeError:
                log.warning("JSON-LD inválido: %s", raw[:120])
                continue
        stack = data if isinstance(data, list) else [data]
        for item in stack:
            if isinstance(item, dict):
                if "@graph" in item and isinstance(item["@graph"], list):
                    yield from (g for g in item["@graph"] if isinstance(g, dict))
                else:
                    yield item


# --------------------------------------------------------------------------- fechas sin año

MONTHS: dict[str, int] = {
    # español
    "ene": 1, "feb": 2, "mar": 3, "abr": 4, "may": 5, "jun": 6,
    "jul": 7, "ago": 8, "sep": 9, "sept": 9, "set": 9, "oct": 10, "nov": 11, "dic": 12,
    # inglés
    "jan": 1, "apr": 4, "aug": 8, "dec": 12,
}

WEEKDAYS: dict[str, int] = {
    "lu": 0, "ma": 1, "mi": 2, "ju": 3, "vi": 4, "sá": 5, "sa": 5, "do": 6,
    "mo": 0, "tu": 1, "we": 2, "th": 3, "fr": 4, "su": 6,
}


def infer_date(month: str, day: int, weekday: str | None, today: date) -> date | None:
    """Fecha de una tarjeta que solo trae día, mes y día de la semana.

    Los calendarios solo muestran carreras próximas, así que se elige el primer
    año (desde el anterior a `today`) en el que la fecha no queda más de 7 días
    atrás y, si hay día de la semana, coincide con él.
    """
    m = MONTHS.get(month.strip(". ").lower()[:4]) or MONTHS.get(month.strip(". ").lower()[:3])
    if not m:
        return None
    wd = WEEKDAYS.get(weekday.strip(". ").lower()[:2]) if weekday else None
    fallback = None
    for year in range(today.year - 1, today.year + 3):
        try:
            d = date(year, m, day)
        except ValueError:
            continue
        if d < today - timedelta(days=7):
            continue
        if wd is None or d.weekday() == wd:
            return d
        fallback = fallback or d
    return fallback
