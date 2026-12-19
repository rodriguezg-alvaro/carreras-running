"""dorsal.pro (mercado de dorsales con calendario por provincia). Ver docs/sources.md.

`/carreras/provincia/<provincia>` es una sola página con todas las carreras de la
provincia agrupadas por mes (`<section id="2027-01">`). Cada fila trae el día (o
«Por confirmar»), el nombre, el lugar y la distancia o el tipo. Las carreras «por
confirmar» solo tienen mes: se emiten como "AAAA-MM" y el pipeline las guarda con
`fecha_precision = "mes"` (no se inventa el día).

La ficha (JSON-LD `SportsEvent`) aporta la hora, el enlace del organizador y el de
inscripción. Cuando dorsal.pro no conoce el lugar pone la capital como recinto y
como municipio; en ese caso se busca en el nombre de la carrera un municipio de la
región («IBERIKA TRAIL - MataElPino» -> Mataelpino) y, si no aparece, se avisa en
`extra["municipio_sin_verificar"]`.

Parámetros en regions.yaml:
  province: provincia tal y como aparece en la URL (`madrid`) (obligatorio)
  details:  abrir las fichas (por defecto true)
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from urllib.parse import urljoin

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from carreras.geo import normalize_place
from carreras.models import RawRace, RegionQuery, SourceKind
from carreras.sources._html import HttpGetter, json_ld, text
from carreras.sources.base import register

log = logging.getLogger(__name__)

BASE_URL = "https://www.dorsal.pro"
DISTANCE_TOKEN = re.compile(r"^\d+(?:[.,]\d+)?\s*(?:k|km)$", re.I)
NAMED_DISTANCES = {"maraton": "maratón", "media maraton": "media maratón", "medio maraton": "media maratón"}
TYPE_HINTS = {"trail": "trail"}
NAME_DISTANCE = re.compile(r"\s*\((\d+(?:[.,]\d+)?\s*km)\)\s*$", re.I)


def label_parts(label: str) -> tuple[list[str], str | None]:
    """«Trail · 13 km» -> (["13 km"], "trail"); «Media maratón» -> (["media maratón"], None)."""
    distances: list[str] = []
    hint = None
    for part in (p.strip() for p in label.split("·")):
        key = normalize_place(part)
        if key in NAMED_DISTANCES:
            distances.append(NAMED_DISTANCES[key])
        elif DISTANCE_TOKEN.match(part):
            distances.append(part)
        elif key in TYPE_HINTS:
            hint = TYPE_HINTS[key]
    return distances, hint


def _haystack(name: str) -> str:
    return f" {normalize_place(re.sub(r'[-–—()/]', ' ', name))} "


def in_name(name: str, place: str) -> bool:
    return bool(place) and f" {normalize_place(place)} " in _haystack(name)


def municipality_in_name(name: str, known: frozenset[str], current: str) -> str | None:
    """El municipio de la región que aparece en el nombre (el más largo), si no es el actual."""
    if in_name(name, current):
        return None
    haystack = _haystack(name)
    found = [m for m in known if f" {m} " in haystack]
    return max(found, key=len) if found else None


@register
class DorsalProAdapter:
    id = "dorsal_pro"
    name = "dorsal.pro"  # nombre para el email
    kind = SourceKind.AGREGADOR
    supported_countries = {"ES"}

    def __init__(self, client: HttpGetter | None = None) -> None:
        if client is None:
            from carreras.fetching import PoliteClient

            client = PoliteClient()
        self.client = client

    def fetch(self, query: RegionQuery) -> Iterator[RawRace]:
        province = query.params["province"]
        details = bool(query.params.get("details", True))
        rows = self.parse_listing(self.client.get(f"{BASE_URL}/carreras/provincia/{province}").text)
        log.info("dorsal_pro: %d carreras en el listado", len(rows))
        for row in rows:
            race = self.to_raw(row, query.country)
            if details:
                try:
                    self.enrich_from_detail(race, self.client.get(row["url"]).text, query.municipalities)
                except Exception as exc:  # una ficha rota no tumba la fuente
                    log.warning("dorsal_pro: ficha %s ilegible: %s", row["url"], exc)
            yield race

    # ----------------------------------------------------------------- parseo

    @staticmethod
    def parse_listing(html: str) -> list[dict]:
        rows: list[dict] = []
        seen: set[str] = set()
        for section in HTMLParser(html).css("section[id]"):
            m = re.fullmatch(r"(\d{4})-(\d{2})", section.attributes.get("id") or "")
            if not m:
                continue
            for li in section.css("li"):
                a = li.css_first('a[href^="/carreras/"]')
                day_node = li.css_first("span.w-24")
                if a is None or day_node is None:
                    continue
                url = urljoin(BASE_URL, a.attributes.get("href") or "")
                if url in seen:
                    continue
                seen.add(url)
                day = re.search(r"\d{1,2}", text(day_node))
                place_label = text(li.css_first("span.flex-col > span"))
                place, _, label = place_label.partition("·")
                name = text(a)
                name_distance = NAME_DISTANCE.search(name)
                rows.append({
                    "url": url,
                    "name": NAME_DISTANCE.sub("", name).strip(),
                    "date": f"{m[1]}-{m[2]}-{int(day[0]):02d}" if day else f"{m[1]}-{m[2]}",
                    "place": place.strip(),
                    "label": label.strip(),
                    "name_distance": name_distance[1] if name_distance else None,
                })
        return rows

    @classmethod
    def to_raw(cls, row: dict, country: str) -> RawRace:
        distances, hint = label_parts(row["label"])
        if row["name_distance"] and row["name_distance"] not in distances:
            distances.insert(0, row["name_distance"])
        return RawRace(
            source=cls.id,
            source_url=row["url"],
            name=row["name"],
            date_text=row["date"],
            date_confirmed=len(row["date"]) == 10,
            municipality=row["place"],
            country=country,
            distances_text=distances,
            race_type_hint=hint,
        )

    @staticmethod
    def enrich_from_detail(race: RawRace, html: str, known: frozenset[str] = frozenset()) -> None:
        ev = next((o for o in json_ld(HTMLParser(html)) if o.get("@type") == "SportsEvent"), None)
        if ev is None:
            return
        location = ev.get("location") or {}
        addr = location.get("address") or {}
        locality = addr.get("addressLocality") or race.municipality or ""
        race.province = addr.get("addressRegion") or race.province
        if normalize_place(location.get("name") or "") == normalize_place(locality) and not (
            in_name(race.name, locality)
        ):
            # Sin recinto: dorsal.pro no sabe dónde es y pone la capital.
            better = municipality_in_name(race.name, known, locality)
            if better:
                race.municipality = better
            else:
                race.extra["municipio_sin_verificar"] = True
        start = ev.get("startDate") or ""
        if len(start) > 10 and race.date_text and start[:10] == race.date_text:
            race.start_time = start[11:16]
        if ev.get("eventStatus"):
            race.extra["event_status"] = ev["eventStatus"].rsplit("/", 1)[-1]
        organizer = (ev.get("organizer") or {}).get("url")
        offers = ev.get("offers") or []
        if isinstance(offers, dict):
            offers = [offers]
        official = [o for o in offers if "dorsal.pro" not in (o.get("url") or "")]
        if official:
            race.registration_url = official[0].get("url")
            if official[0].get("price") and official[0].get("priceCurrency"):
                race.price_text = [str(official[0]["price"])]
                race.currency = official[0]["priceCurrency"]
        if organizer and "dorsal.pro" not in organizer:
            race.official_url = organizer
