"""Validación geográfica: ¿el municipio pertenece a la región? (docs/SPEC.md §6)."""

from __future__ import annotations

import csv
import re
import unicodedata
from pathlib import Path

_ARTICLE_SUFFIX = re.compile(r"^(?P<name>.+?)\s*[,(]\s*(?P<art>el|la|los|las|l'|els|les|a|o|as|os|es|sa|ses)\s*\)?$", re.I)


def province_keys(param: str | list[str]) -> frozenset[str]:
    """Parámetro `province` de regions.yaml: una grafía o varias («Bizkaia», «Vizcaya»)."""
    names = [param] if isinstance(param, str) else param
    return frozenset(normalize_place(n) for n in names)


def name_variants(name: str) -> list[str]:
    """«Donostia/San Sebastián» -> el nombre completo y cada mitad."""
    return [name, *name.split("/")] if "/" in name else [name]


def normalize_place(name: str) -> str:
    """Minúsculas, sin tildes ni signos, y con el artículo delante.

    "Rozas de Madrid (Las)", "Rozas de Madrid, Las" y "Las Rozas de Madrid"
    dan lo mismo. También con los artículos catalanes ("Masnou, El",
    "Franqueses del Vallès, Les", "Hospitalet de Llobregat, L'"), gallegos
    ("Coruña, A") y baleares ("Pobla, Sa"). Funciona con cualquier alfabeto latino.
    """
    text = name.strip()
    m = _ARTICLE_SUFFIX.match(text)
    if m:
        text = f"{m.group('art')} {m.group('name')}"
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = re.sub(r"[^\w]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


# Municipios que se llaman como una palabra corriente («Trail La Torre», «Sierra Nevada»).
_COMMON_WORDS = {"la carrera", "la torre", "nevada", "real"}


def _haystack(name: str) -> str:
    return f" {normalize_place(re.sub(r'[-–—()/]', ' ', name))} "


def in_name(name: str, place: str) -> bool:
    return bool(place) and f" {normalize_place(place)} " in _haystack(name)


def municipality_in_name(name: str, known: frozenset[str], current: str) -> str | None:
    """El municipio de la región que aparece en el nombre (el más largo), si no es el actual."""
    if in_name(name, current):
        return None
    haystack = _haystack(name)
    found = [m for m in known if m not in _COMMON_WORDS and f" {m} " in haystack]
    return max(found, key=len) if found else None


class Municipalities:
    """Lista de municipios de una región, cargada del CSV de config/municipios/."""

    def __init__(self, path: Path, aliases_path: Path | None = None) -> None:
        self._by_key: dict[str, dict[str, str]] = {}
        by_code: dict[str, dict[str, str]] = {}
        with path.open(encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                by_code[row["ine_code"]] = row
                for col in ("nombre", "nombre_ine"):
                    if row.get(col):
                        for variant in name_variants(row[col]):
                            self._by_key[normalize_place(variant)] = row
        # Núcleos de población y pedanías que las fuentes usan como si fueran municipios.
        if aliases_path is not None and aliases_path.exists():
            with aliases_path.open(encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f):
                    if row["ine_code"] not in by_code:
                        raise ValueError(f"Alias {row['alias']!r}: código INE desconocido {row['ine_code']}")
                    self._by_key.setdefault(normalize_place(row["alias"]), by_code[row["ine_code"]])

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
