"""Correrjuntos (web editorial con guías de grandes carreras). Ver docs/sources.md.

`/carreras` es una sola página con tarjetas de toda España y algún país más. Cada
tarjeta (`a.race-card`) trae nombre, distancia, fecha, categoría y los atributos
`data-countries` y `data-province`, así que el filtro por región se hace en local.

Muchas fichas son de la edición ya celebrada (`data-edicion="celebrada"`) y la web
avisa cuando no ha podido verificar la fecha: la fecha sale **siempre de la tarjeta**.
De la ficha (JSON-LD `SportsEvent`, solo en `/carreras/...`; las guías del blog no lo
tienen) se toman el municipio, el precio y la web oficial, y solo si su `startDate`
coincide con la fecha de la tarjeta.

Parámetros en regions.yaml:
  province: provincia tal y como la escribe Correrjuntos en `data-province`, o lista de grafías (obligatorio)
  details:  abrir las fichas (por defecto true)
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from urllib.parse import urljoin

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from carreras.geo import normalize_place, province_keys
from carreras.models import RawRace, RegionQuery, SourceKind
from carreras.normalize import parse_date
from carreras.sources._html import MONTHS, HttpGetter, json_ld, text
from carreras.sources.base import register

log = logging.getLogger(__name__)

BASE_URL = "https://www.correrjuntos.com"
CURRENCY_SYMBOLS = {"€": "EUR", "$": "USD", "£": "GBP"}
# Solo cifras con unidad: así «H6 · 6 rondas» (Hyatlón) no se lee como 6 km.
DISTANCE_TOKEN = re.compile(r"^\d+(?:[.,]\d+)?\s*(?:k|km)$", re.I)
NAMED_DISTANCES = {"maraton": "maratón", "media maraton": "media maratón"}
TYPE_HINTS = {"trail": "trail"}


def card_date(raw: str) -> str | None:
    """«4 de abril de 2027» -> 2027-04-04. «Octubre 2026» o «Fecha por confirmar» -> None."""
    m = re.fullmatch(r"(\d{1,2}) de ([a-záéíóú]+) de (\d{4})", raw.strip().lower())
    if not m:
        return None
    month = MONTHS.get(m.group(2)[:3])
    if month is None:
        return None
    return f"{int(m.group(3)):04d}-{month:02d}-{int(m.group(1)):02d}"


def card_distances(raw: str, badge: str) -> list[str]:
    named = NAMED_DISTANCES.get(normalize_place(badge))
    if named:
        return [named]
    parts = re.split(r"\s+y\s+|,\s+(?=\d)|/", raw.strip(), flags=re.I)
    if len(parts) > 1 and re.search(r"km$", parts[-1], re.I):
        # «5 y 10 km»: la unidad solo aparece al final.
        parts = [p if re.search(r"(k|km)$", p, re.I) else f"{p} km" for p in parts]
    return [p.strip() for p in parts if DISTANCE_TOKEN.match(p.strip())]


@register
class CorrerjuntosAdapter:
    id = "correrjuntos"
    name = "CorrerJuntos"  # nombre para el email
    kind = SourceKind.EDITORIAL
    supported_countries = {"*"}  # cada tarjeta dice su país en data-countries

    def __init__(self, client: HttpGetter | None = None) -> None:
        if client is None:
            from carreras.fetching import PoliteClient

            client = PoliteClient()
        self.client = client

    def fetch(self, query: RegionQuery) -> Iterator[RawRace]:
        provinces = province_keys(query.params["province"])
        details = bool(query.params.get("details", True))
        cards = self.parse_listing(self.client.get(f"{BASE_URL}/carreras").text)
        mine = [
            c for c in cards
            if query.country in c["countries"] and normalize_place(c["province"]) in provinces
        ]
        log.info("correrjuntos: %d tarjetas, %d de la región", len(cards), len(mine))
        for card in mine:
            if card["date"] is None:
                log.info("correrjuntos: %s sin fecha concreta (%s)", card["name"], card["date_text"])
                continue
            race = self.to_raw(card, query.country)
            if details and "/carreras/" in card["url"]:
                try:
                    self.enrich_from_detail(race, self.client.get(card["url"]).text)
                except Exception as exc:  # una ficha rota no tumba la fuente
                    log.warning("correrjuntos: ficha %s ilegible: %s", card["url"], exc)
            yield race

    # ----------------------------------------------------------------- parseo

    @staticmethod
    def parse_listing(html: str) -> list[dict]:
        cards: list[dict] = []
        seen: set[str] = set()
        for a in HTMLParser(html).css("a.race-card"):
            url = urljoin(BASE_URL, a.attributes.get("href") or "")
            if url in seen:  # la misma carrera sale en varias secciones
                continue
            seen.add(url)
            spans = a.css(".card-meta > span")
            badge = text(a.css_first(".card-meta .badge"))
            # La última columna es la etiqueta («10K», «Popular»…), que puede repetir la distancia.
            fields = [text(s) for s in spans if s.css_first(".badge") is None and text(s)]
            date_text = next((s for s in fields if re.search(r"\d{4}|confirmar", s, re.I)), "")
            distance = next((s for s in fields if s != date_text), "")
            city = text(a.css_first(".card-city")).lstrip("📍").strip()
            municipality, _, district = (p.strip() for p in city.partition("·"))
            cards.append({
                "url": url,
                "name": text(a.css_first("h3")),
                "date": card_date(date_text),
                "date_text": date_text,
                "distance": distance,
                "badge": badge,
                "category": a.attributes.get("data-category") or "",
                "countries": (a.attributes.get("data-countries") or "").split(),
                "province": a.attributes.get("data-province") or "",
                "municipality": municipality,
                "district": district or None,
                "past_edition": a.attributes.get("data-edicion") == "celebrada",
            })
        return cards

    @classmethod
    def to_raw(cls, card: dict, country: str) -> RawRace:
        return RawRace(
            source=cls.id,
            source_url=card["url"],
            name=card["name"],
            date_text=card["date"],
            municipality=card["municipality"],
            district=card["district"],
            province=card["province"],
            country=country,
            distances_text=card_distances(card["distance"], card["badge"]),
            race_type_hint=TYPE_HINTS.get(card["category"]),
            extra={"categoria": card["badge"] or card["category"]},
        )

    @staticmethod
    def enrich_from_detail(race: RawRace, html: str) -> None:
        ev = next((o for o in json_ld(HTMLParser(html)) if o.get("@type") == "SportsEvent"), None)
        if ev is None:
            return
        start = parse_date((ev.get("startDate") or "")[:10])
        if start is None or start.isoformat() != race.date_text:
            # Ficha de otra edición: no se mezclan datos de años distintos.
            race.extra["detail_start_date"] = ev.get("startDate")
            return
        addr = (ev.get("location") or {}).get("address") or {}
        if addr.get("addressLocality"):
            race.municipality = addr["addressLocality"]
        if ev.get("eventStatus"):
            race.extra["event_status"] = ev["eventStatus"].rsplit("/", 1)[-1]
        offers = ev.get("offers") or {}
        if isinstance(offers, list):
            offers = offers[0] if offers else {}
        currency = offers.get("priceCurrency")
        currency = CURRENCY_SYMBOLS.get(currency, currency)
        if currency:
            prices = [offers.get(k) for k in ("price", "lowPrice", "highPrice")]
            race.price_text = [str(p) for p in prices if p not in (None, "")]
            race.currency = currency
        # La web oficial: la del organizador o la de la oferta, si no son de Correrjuntos.
        for url in ((ev.get("organizer") or {}).get("url"), offers.get("url")):
            if url and "correrjuntos.com" not in url:
                race.official_url = url
                break
