"""Validación geográfica: ¿el municipio pertenece a la región? (docs/SPEC.md §6)."""

from __future__ import annotations

import csv
import re
import unicodedata
from pathlib import Path

_ARTICLE_SUFFIX = re.compile(r"^(?P<name>.+?)\s*[,(]\s*(?P<art>el|la|los|las|l')\s*\)?$", re.I)


def normalize_place(name: str) -> str:
    """Minúsculas, sin tildes ni signos, y con el artículo delante.

    "Rozas de Madrid (Las)", "Rozas de Madrid, Las" y "Las Rozas de Madrid"
    dan lo mismo. Funciona con cualquier alfabeto latino.
    """
    text = name.strip()
    m = _ARTICLE_SUFFIX.match(text)
    if m:
        text = f"{m.group('art')} {m.group('name')}"
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = re.sub(r"[^\w]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


class Municipalities:
    """Lista de municipios de una región, cargada del CSV de config/municipios/."""

    def __init__(self, path: Path) -> None:
        self._by_key: dict[str, dict[str, str]] = {}
        with path.open(encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                for col in ("nombre", "nombre_ine"):
                    if row.get(col):
                        self._by_key[normalize_place(row[col])] = row

    def __len__(self) -> int:
        return len({r["ine_code"] for r in self._by_key.values()})

    def normalized_names(self) -> frozenset[str]:
        """Todas las variantes de nombre normalizadas (para RegionQuery.municipalities)."""
        return frozenset(self._by_key)

    def match(self, name: str | None) -> dict[str, str] | None:
        """Devuelve la fila del municipio o None si no pertenece a la región."""
        if not name:
            return None
        return self._by_key.get(normalize_place(name))
