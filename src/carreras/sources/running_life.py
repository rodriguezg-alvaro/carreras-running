"""running.life y GoTrail.run (misma plataforma). Ver docs/sources.md.

Listado: `https://<dominio>/<path>?page=N`, 20 tarjetas por página, servidas en
HTML. Cada tarjeta trae nombre, día/mes, municipio + región, tipo y distancias.
El JSON-LD `ItemList` de la página solo cubre parte de las tarjetas: se usa
para completar la fecha exacta y las coordenadas cuando está.

Parámetros en regions.yaml:
  path:      ruta del calendario de la región (obligatorio)
  details:   true para abrir la ficha de cada carrera (web oficial, coordenadas).
             Si la región trae su lista de municipios, solo se abren las fichas de
             las carreras de esos municipios (útil cuando el calendario es más amplio
             que la región, p. ej. toda Cataluña para la provincia de Barcelona)
  max_pages: tope de páginas (por defecto 60)
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from datetime import date
from urllib.parse import urljoin

from selectolax.lexbor import LexborHTMLParser as HTMLParser, LexborNode as Node

from carreras.geo import normalize_place
from carreras.models import RawRace, RegionQuery, SourceKind
from carreras.sources._html import HttpGetter, infer_date, json_ld, text
from carreras.sources.base import register

log = logging.getLogger(__name__)

TYPE_LABELS = {
    "label-trailrun": "trail",
    "label-roadrun": "asfalto",
    "label-mudrun": "obstaculos",
    "label-backyardultra": "backyard",
}


class LivewireCalendarAdapter:
    """Adaptador común a los calendarios de running.life y gotrail.run."""

    id: str
    base_url: str
    kind = SourceKind.AGREGADOR
    supported_countries = {"*"}
    default_type: str | None = None

    def __init__(self, client: HttpGetter | None = None, today: date | None = None) -> None:
        if client is None:
            from carreras.fetching import PoliteClient

            client = PoliteClient()
        self.client = client
        self.today = today or date.today()

    # ----------------------------------------------------------------- red

    def fetch(self, query: RegionQuery) -> Iterator[RawRace]:
        path = query.params["path"].strip("/")
        max_pages = int(query.params.get("max_pages", 60))
        details = bool(query.params.get("details", False))
        url = f"{self.base_url}/{path}"

        seen: set[str] = set()
        last_page = 1
        page = 1
        while page <= min(last_page, max_pages):
            page_url = url if page == 1 else f"{url}?page={page}"
            html = self.client.get(page_url).text
            races = self.parse_listing(html, page_url)
            if page == 1:
                last_page = self.last_page(html)
            new = [r for r in races if r.source_url not in seen]
            if not new:
                break
            for race in new:
                seen.add(race.source_url)
                if details and self._in_region(race, query):
                    try:
                        self.enrich_from_detail(race, self.client.get(race.source_url).text)
                    except Exception as exc:  # una ficha rota no tumba el listado
                        log.warning("%s: ficha %s ilegible: %s", self.id, race.source_url, exc)
                yield race
            page += 1

    @staticmethod
    def _in_region(race: RawRace, query: RegionQuery) -> bool:
        """¿Merece la pena abrir la ficha? Sin lista de municipios, siempre."""
        if not query.municipalities or not race.municipality:
            return True
        return normalize_place(race.municipality) in query.municipalities

    # ----------------------------------------------------------------- parseo

    @staticmethod
    def last_page(html: str) -> int:
        pages = [int(n) for n in re.findall(r"[?&]page=(\d+)", html)]
        return max(pages, default=1)

    def parse_listing(self, html: str, page_url: str = "") -> list[RawRace]:
        tree = HTMLParser(html)
        ld = self._ld_events(tree)
        races = []
        for card in tree.css("div[data-race-url]"):
            race = self._parse_card(card, ld, page_url)
            if race:
                races.append(race)
        return races

    @staticmethod
    def _ld_events(tree: HTMLParser) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for obj in json_ld(tree):
            if obj.get("@type") == "ItemList":
                for item in obj.get("itemListElement", []):
                    ev = item.get("item", {}) if isinstance(item, dict) else {}
                    if ev.get("url"):
                        out[ev["url"]] = ev
            elif obj.get("@type") == "SportsEvent" and obj.get("url"):
                out[obj["url"]] = obj
        return out

    def _parse_card(self, card: Node, ld: dict[str, dict], page_url: str) -> RawRace | None:
        url = card.attributes.get("data-race-url")
        name = text(card.css_first(".event-card-title"))
        if not url or not name:
            return None
        url = urljoin(page_url or self.base_url, url)

        municipality = region = None
        loc = text(card.css_first(".event-card-location"))
        if loc:
            if "," in loc:
                municipality, region = (p.strip() for p in loc.rsplit(",", 1))
            else:
                municipality = loc

        race_type = self.default_type
        distances: list[str] = []
        for label in card.css(".event-card-distances a"):
            cls = label.attributes.get("class") or ""
            if "label-distance" in cls:
                distances.append(text(label))
            else:
                for key, value in TYPE_LABELS.items():
                    if key in cls:
                        race_type = value

        # La fecha sale de la tarjeta: el JSON-LD (y la ficha) pueden traer la de
        # la edición anterior cuando la próxima aún no está confirmada.
        # Fecha atenuada (event-calendar-muted) = "se espera el...", sin confirmar.
        cal_node = card.css_first(".event-calendar")
        muted = "event-calendar-muted" in ((cal_node.attributes.get("class") if cal_node else "") or "")
        cal = [text(n) for n in card.css(".event-calendar div div")]
        ev = ld.get(url, {})
        date_text, end_date_text = self._card_dates(cal) if len(cal) >= 2 else (None, None)
        if not date_text and not muted:
            date_text, end_date_text = ev.get("startDate"), ev.get("endDate")
        if not date_text:
            log.warning("%s: sin fecha en %s", self.id, url)
            return None

        race = RawRace(
            source=self.id,
            source_url=url,
            name=name,
            date_text=date_text,
            end_date_text=end_date_text,
            municipality=municipality,
            region=region,
            distances_text=distances,
            race_type_hint=race_type,
            date_confirmed=not muted,
        )
        self._apply_ld(race, ev)
        return race

    def _card_dates(self, cal: list[str]) -> tuple[str | None, str | None]:
        """Fecha(s) de la tarjeta: ["dic", "19", "sá"] o, en rangos, ["jun", "19-20", "sá - do"]."""
        month, days = cal[0], cal[1]
        weekdays = [w.strip() for w in (cal[2] if len(cal) > 2 else "").split("-")]
        m = re.fullmatch(r"(\d{1,2})(?:\s*-\s*(\d{1,2}))?", days)
        if not m:
            return None, None
        start = infer_date(month, int(m.group(1)), weekdays[0] or None, self.today)
        if start is None:
            return None, None
        end = None
        if m.group(2):
            end_day = int(m.group(2))
            # Si el día final es menor, el evento acaba en el mes siguiente.
            end_month = start.month if end_day >= start.day else start.month % 12 + 1
            end_year = start.year + (1 if end_month < start.month else 0)
            try:
                end = date(end_year, end_month, end_day)
            except ValueError:
                end = None
        return start.isoformat(), end.isoformat() if end else None

    @staticmethod
    def _apply_ld(race: RawRace, ev: dict) -> None:
        if not ev:
            return
        addr = (ev.get("location") or {}).get("address") or {}
        geo = (ev.get("location") or {}).get("geo") or {}
        race.municipality = race.municipality or addr.get("addressLocality")
        race.region = race.region or addr.get("addressRegion")
        race.country = race.country or addr.get("addressCountry")
        if geo.get("latitude") is not None and geo.get("longitude") is not None:
            race.lat, race.lon = float(geo["latitude"]), float(geo["longitude"])
        if ev.get("description"):
            race.extra["description"] = ev["description"]
        status = (ev.get("eventStatus") or "").rsplit("/", 1)[-1]
        if status:
            race.extra["event_status"] = status
        offers = ev.get("offers")
        if isinstance(offers, dict) and offers.get("url"):
            race.official_url = offers["url"]

    def enrich_from_detail(self, race: RawRace, html: str) -> None:
        """Completa con la ficha: web oficial (offers.url) y coordenadas.

        Las fechas de la ficha no se usan: si la próxima edición no está
        confirmada, son las de la edición anterior.
        """
        for obj in json_ld(HTMLParser(html)):
            if obj.get("@type") == "SportsEvent":
                if obj.get("startDate") and obj["startDate"][:10] != (race.date_text or "")[:10]:
                    race.extra["detail_start_date"] = obj["startDate"]
                self._apply_ld(race, obj)
                break


@register
class RunningLifeAdapter(LivewireCalendarAdapter):
    id = "running_life"
    name = "running.life"  # nombre para el email
    base_url = "https://running.life"


@register
class GoTrailAdapter(LivewireCalendarAdapter):
    id = "gotrail"
    name = "gotrail.run"  # nombre para el email
    base_url = "https://gotrail.run"
    default_type = "trail"
