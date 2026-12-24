"""Sportmaniacs (plataforma de inscripción de Cronochip). Ver docs/sources.md.

El filtro de provincia de la web es un POST a /es/app/..., que robots.txt
prohíbe. Por eso:
  1. se recorre el listado público `/es/races?page=N` (nombre, fecha, municipio);
  2. si la región trae lista de municipios, solo se abren las fichas de las
     carreras cuyo municipio está en ella;
  3. la ficha (JSON-LD `SportsEvent`) confirma la provincia (`addressRegion`)
     y aporta distancias, precios y estado de inscripción.

Parámetros en regions.yaml:
  province:  provincia tal y como la escribe Sportmaniacs, o lista de grafías (obligatorio)
  lang:      idioma de las URLs (por defecto "es")
  max_pages: tope de páginas (por defecto 50)
"""

from __future__ import annotations

import html as htmllib
import logging
import re
from collections.abc import Iterator
from urllib.parse import urljoin

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from carreras.geo import municipality_in_name, normalize_place, province_keys
from carreras.models import RawRace, RegionQuery, SourceKind
from carreras.sources._html import HttpGetter, json_ld, text
from carreras.sources.base import register

log = logging.getLogger(__name__)

BASE_URL = "https://sportmaniacs.com"
CURRENCY_SYMBOLS = {"€": "EUR", "$": "USD", "£": "GBP"}


@register
class SportmaniacsAdapter:
    id = "sportmaniacs"
    name = "Sportmaniacs"  # nombre para el email
    kind = SourceKind.INSCRIPCION
    supported_countries = {"ES"}

    def __init__(self, client: HttpGetter | None = None) -> None:
        if client is None:
            from carreras.fetching import PoliteClient

            client = PoliteClient()
        self.client = client

    def fetch(self, query: RegionQuery) -> Iterator[RawRace]:
        provinces = province_keys(query.params["province"])
        lang = query.params.get("lang", "es")
        max_pages = int(query.params.get("max_pages", 50))
        listing_url = f"{BASE_URL}/{lang}/races"

        candidates: list[dict] = []
        seen: set[str] = set()
        last_page, page = 1, 1
        while page <= min(last_page, max_pages):
            html = self.client.get(listing_url if page == 1 else f"{listing_url}?page={page}").text
            if page == 1:
                last_page = self.last_page(html)
            cards = [c for c in self.parse_listing(html, lang) if c["url"] not in seen]
            if not cards:
                break
            for c in cards:
                seen.add(c["url"])
                if not query.municipalities or normalize_place(c["place"]) in query.municipalities:
                    candidates.append(c)
            page += 1

        log.info("sportmaniacs: %d tarjetas, %d candidatas", len(seen), len(candidates))
        for card in candidates:
            try:
                resp = self.client.get(card["url"])
                race = self.parse_detail(resp.text, str(getattr(resp, "url", card["url"])))
            except Exception as exc:
                log.warning("sportmaniacs: ficha %s ilegible: %s", card["url"], exc)
                continue
            if race is None:
                log.warning("sportmaniacs: ficha sin JSON-LD SportsEvent: %s", card["url"])
                continue
            if normalize_place(race.province or "") not in provinces:
                log.info("sportmaniacs: %s es de %s, no de %s", race.name, race.province, query.name)
                continue
            if normalize_place(race.municipality or "") in provinces:
                # A veces ponen la capital por defecto: «IV Trail la Foguera (Canals)», en Valencia.
                better = municipality_in_name(race.name, query.municipalities, race.municipality or "")
                race.municipality = better or race.municipality
            race.source_url = card["url"]
            yield race

    # ----------------------------------------------------------------- parseo

    @staticmethod
    def last_page(html: str) -> int:
        return max((int(n) for n in re.findall(r'href="\?page=(\d+)"', html)), default=1)

    @staticmethod
    def parse_listing(html: str, lang: str = "es") -> list[dict]:
        cards = []
        for a in HTMLParser(html).css("a.raceCard"):
            href = a.attributes.get("href") or ""
            time = a.css_first("time")
            footer = a.css_first(".card-footer")
            place = text(footer)
            if time is not None:
                place = place.replace(text(time), "", 1).strip()
            # El pie llega doblemente escapado: «Sant Sadurní d&#039;Anoia».
            place = htmllib.unescape(place)
            cards.append(
                {
                    "url": urljoin(BASE_URL, href),
                    "name": text(a.css_first(".card-title")),
                    "date": ((time.attributes.get("datetime") if time else "") or "")[:10],
                    "place": place,
                }
            )
        return cards

    @staticmethod
    def parse_detail(html: str, url: str) -> RawRace | None:
        tree = HTMLParser(html)
        ev = next((o for o in json_ld(tree) if o.get("@type") == "SportsEvent"), None)
        if ev is None:
            return None
        addr = (ev.get("location") or {}).get("address") or {}

        # Pruebas de la ficha: data-event-id -> nombre, distancia y si está abierta.
        subevents: dict[str, dict] = {}
        for card in tree.css("#registrations .event-card[data-event-id]"):
            title = card.css_first(".event-title")
            dist = text(card.css_first(".event-distance"))
            name = text(title)
            if dist:
                name = name.replace(dist, "").strip()
            subevents[card.attributes["data-event-id"]] = {
                "name": name,
                "distance": dist or None,
                "open": card.attributes.get("data-status") == "1",
                "price": None,
                "currency": None,
            }

        offers = ev.get("offers") or []
        if isinstance(offers, dict):
            offers = [offers]
        prices: list[str] = []
        currency = None
        for offer in offers:
            sub_id = (offer.get("url") or "").rstrip("/").rsplit("/", 1)[-1]
            cur = offer.get("priceCurrency")
            cur = CURRENCY_SYMBOLS.get(cur, cur)
            price = offer.get("price")
            if sub_id in subevents:
                subevents[sub_id]["price"] = price
                subevents[sub_id]["currency"] = cur
            # Sin moneda, Sportmaniacs pone "0.00" aunque la inscripción no sea gratis.
            if cur and price not in (None, ""):
                prices.append(str(price))
                currency = cur

        any_open = any(s["open"] for s in subevents.values())
        return RawRace(
            source=SportmaniacsAdapter.id,
            source_url=url,
            name=htmllib.unescape(ev.get("name") or "").strip(),
            date_text=ev.get("startDate"),
            end_date_text=ev.get("endDate"),
            municipality=htmllib.unescape(addr.get("addressLocality") or "") or None,
            province=addr.get("addressRegion"),
            country=addr.get("addressCountry"),
            distances_text=[s["distance"] for s in subevents.values() if s["distance"]],
            price_text=prices,
            currency=currency,
            registration_status_text=("abierta" if any_open else "cerrada") if subevents else None,
            registration_url=url,
            extra={"subevents": list(subevents.values())},
        )
