"""Youevent (plataforma de inscripción). Ver docs/sources.md.

El calendario público (`/sport/Calendario.asp`) carga la tabla con
`lista_eventos_calendario.asp`, que admite filtrar por provincia y pedir todas las
filas de una vez (`paginacion=0`). Cada fila trae fecha, nombre, localidad,
provincia, federación y modalidad, y el id del evento. Solo se abren las fichas
públicas (`Tabla_FichaEventoDeportivo.asp?id_competicion=ID`) de las filas que son
carreras a pie; de ellas salen las distancias, el desnivel, la hora de salida, el
precio, el plazo de inscripción y la web del organizador.

Parámetros en regions.yaml:
  province_id: id de la provincia en el desplegable del calendario (obligatorio;
               Madrid = 650). Con 0 se leen todas y se filtra en local por `province`:
               al pedir una provincia sin carreras, el servidor responde 500
  province:    grafía o lista de grafías de la provincia en la tabla (solo con 0)
  details:     abrir las fichas (por defecto true)
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from datetime import date

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from carreras.geo import normalize_place, province_keys
from carreras.models import RawRace, RegionQuery, SourceKind
from carreras.sources._html import MONTHS, HttpGetter, text
from carreras.sources.base import register

log = logging.getLogger(__name__)

BASE_URL = "https://youevent.es/sport"
LIST_URL = (
    BASE_URL + "/lista_eventos_calendario.asp?order=fecha&direccion_order=ASC&paginacion=0"
    "&pagina=1&provincia={province_id}&tipoEvento=0&federacion=0&fecha_desde=&fecha_hasta="
)
DETAIL_URL = BASE_URL + "/Tabla_FichaEventoDeportivo.asp?id_competicion={id}"

# Modalidades que son carrera a pie (el resto: duatlón, motos, cursos, escalada...).
RUNNING_MODALITY = re.compile(r"carrera|cross|trail running|campo a traves", re.I)
NOT_RUNNING_MODALITY = re.compile(r"duatlon|triatlon|acuatlon|aquatlon|natacion|ciclismo", re.I)
TRAIL_MODALITY = re.compile(r"montana|trail", re.I)
# Pruebas de una ficha que no son la carrera: marcha, nórdica, infantiles, dorsal 0...
NOT_A_RUN = re.compile(
    r"marcha|nordic|senderis|andarin|caminan|dorsal 0|no participativ|infantil|alevin|benjamin"
    r"|chupetin|menores|peques|kids|txiki",
    re.I,
)
PRICE = re.compile(r"(\d+(?:[.,]\d{1,2})?)\s*(?:€|euros?\b)", re.I)


def row_date(raw: str) -> str | None:
    m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", raw.strip())
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else None


def long_date(raw: str) -> date | None:
    """«Viernes, 18 de Diciembre  de 2026» -> date(2026, 12, 18)."""
    m = re.search(r"(\d{1,2}) de ([a-záéíóú]+)\s+de (\d{4})", raw, re.I)
    if not m:
        return None
    month = MONTHS.get(normalize_place(m.group(2))[:3])
    return date(int(m.group(3)), month, int(m.group(1))) if month else None


def fix_thousands(value: str) -> str:
    """«10.400 m» son 10 400 metros, no 10,4."""
    return re.sub(r"\b(\d{1,3})\.(\d{3})\s*m\b", r"\1\2 m", value)


def split_lines(node) -> list[str]:
    if node is None:
        return []
    html = re.sub(r"<br\s*/?>", "\n", node.html or "", flags=re.I)
    return [line for line in (text(HTMLParser(f"<div>{s}</div>").body) for s in html.split("\n")) if line]


def distance_lines(lines: list[str]) -> tuple[list[str], list[str]]:
    """«10K - Carrera: 10.400 m» -> distancia «10400 m»; «Larga: 22 Km - 930 m D+» -> 22 Km y 930 m D+."""
    distances, elevations = [], []
    for line in lines:
        label, _, value = line.partition(":")
        if not value or NOT_A_RUN.search(normalize_place(label)):
            continue
        value = fix_thousands(value)
        m = re.search(r"(\d+(?:[.,]\d+)?)\s*(km|kms|k|m)\b", value, re.I)
        if not m:
            continue
        distances.append(f"{m.group(1)} {m.group(2)}")
        d_plus = re.search(r"(\d+(?:[.,]\d+)?)\s*m\s*(?:de\s*)?d\s*\+", value, re.I)
        elevations.append(f"{m.group(1)} {m.group(2)}={d_plus.group(1)}" if d_plus else "")
    return distances, [e for e in elevations if e]


def prices(lines: list[str]) -> list[str]:
    """Importes de la cuota, sin los de pruebas infantiles, marchas ni descuentos.

    La cuota es texto libre: a veces cada línea es «prueba: importe» y a veces hay
    encabezados («➡️ TRAIL RIO PRADILLO. Categorías Alevines...») con los importes
    debajo. Un encabezado de prueba que no es carrera excluye lo que le sigue.
    """
    out, skipping = [], False
    for line in lines:
        folded = normalize_place(line)
        if not PRICE.search(line):
            is_header = line.startswith(("➡", "-", "*", "•")) or line.upper() == line
            if NOT_A_RUN.search(folded):
                skipping = True
            elif is_header and re.search(r"[a-z]{3}", folded):
                skipping = False
            continue
        if skipping or "descuento" in folded or NOT_A_RUN.search(normalize_place(line.split(":")[0])):
            continue
        for m in PRICE.finditer(line):
            if re.match(r"\s*(?:€|euros?)?\s*adicional", line[m.end():], re.I):
                continue  # «3 € adicionales para no federados»
            out.append(m.group(1).replace(",", "."))
    return out


def start_time(lines: list[str]) -> str | None:
    times = [
        m.group(1).zfill(5)
        for line in lines
        if not NOT_A_RUN.search(normalize_place(line))
        for m in [re.match(r"(\d{1,2}:\d{2})", line)]
        if m
    ]
    return min(times) if times else None


def registration_status(lines: list[str], today: date) -> str | None:
    """«A partir de Martes, 1 de Diciembre de 2026 hasta el Viernes, 18 de Diciembre de 2026»."""
    joined = " ".join(lines)
    start_text, _, end_text = joined.partition("hasta")
    start, end = long_date(start_text), long_date(end_text)
    if end and today > end:
        return "cerrada"
    if start and today < start:
        return "proximamente"
    if start or end:
        return "abierta"
    return None


@register
class YoueventAdapter:
    id = "youevent"
    name = "YouEvent"  # nombre para el email
    kind = SourceKind.INSCRIPCION
    supported_countries = {"ES"}

    def __init__(self, client: HttpGetter | None = None, today: date | None = None) -> None:
        if client is None:
            from carreras.fetching import PoliteClient

            client = PoliteClient()
        self.client = client
        self.today = today or date.today()

    def fetch(self, query: RegionQuery) -> Iterator[RawRace]:
        details = bool(query.params.get("details", True))
        html = self.client.get(LIST_URL.format(province_id=query.params["province_id"])).text
        rows = self.parse_listing(html)
        if "province" in query.params:
            if not rows:  # en toda España siempre hay eventos: la página ha cambiado
                raise ValueError("youevent: listado vacío")
            provinces = province_keys(query.params["province"])
            rows = [r for r in rows if normalize_place(r["province"]) in provinces]
        log.info("youevent: %d eventos en el listado, %d carreras a pie", len(rows),
                 sum(1 for r in rows if r["running"]))
        for row in rows:
            if not row["running"]:
                continue
            race = self.to_raw(row, query.country)
            if details:
                self.enrich_from_detail(race, self.client.get(race.source_url).text, self.today)
            yield race

    @staticmethod
    def parse_listing(html: str) -> list[dict]:
        out, seen = [], set()
        for tr in HTMLParser(html).css("tr.evento_youevent"):
            button = tr.css_first("input[onclick*=mostrarEvento]")
            m = re.search(r"mostrarEvento\((\d+),\s*(\d+)\)", button.attributes.get("onclick", "")) if button else None
            cells = [text(td) for td in tr.css("td")]
            if not m or len(cells) < 6 or m.group(1) in seen:
                continue
            seen.add(m.group(1))
            date_cell = re.sub(r"^Ver mas\s*", "", cells[0], flags=re.I)
            modality = normalize_place(f"{cells[4]} {cells[5]}")
            out.append({
                "id": m.group(1),
                "date": row_date(date_cell),
                "name": cells[1],
                "locality": cells[2],
                "province": cells[3],
                "federation": cells[4],
                "modality": cells[5],
                # tipo_evento 1 = deportivo; 2 = ocio, 3 = solidario...
                "running": m.group(2) == "1" and bool(RUNNING_MODALITY.search(modality))
                and not NOT_RUNNING_MODALITY.search(modality),
                "trail": bool(TRAIL_MODALITY.search(modality)),
            })
        return out

    @staticmethod
    def to_raw(row: dict, country: str) -> RawRace:
        return RawRace(
            source="youevent",
            source_url=DETAIL_URL.format(id=row["id"]),
            name=row["name"],
            date_text=row["date"],
            municipality=row["locality"].title(),
            province=row["province"].title(),
            country=country,
            race_type_hint="trail" if row["trail"] else None,
            registration_url=DETAIL_URL.format(id=row["id"]),
            extra={"modalidad": row["modality"], "federacion": row["federation"]},
        )

    @staticmethod
    def enrich_from_detail(race: RawRace, html: str, today: date) -> None:
        fields: dict[str, object] = {}
        for tr in HTMLParser(html).css("tr"):
            label = tr.css_first("td[class^=info_evento_izq]")
            value = tr.css_first("td[class^=info_evento_drc]")
            if label is not None and value is not None:
                fields.setdefault(normalize_place(text(label)), value)
        get = fields.get
        if get("localidad") is not None and text(get("localidad")):
            race.municipality = text(get("localidad")).title()
        schedule = split_lines(get("horario actividades") or get("actividad") or get("actividades"))
        race.start_time = start_time(schedule) or race.start_time
        race.distances_text, race.elevation_text = distance_lines(split_lines(get("distancias duracion")))
        amounts = prices(split_lines(get("cuota importe")))
        if amounts:
            race.price_text, race.currency = amounts, "EUR"
        status = registration_status(split_lines(get("fecha limite inscripcion")), today)
        if status:
            race.registration_status_text = status
        web = get("web organizador")
        link = web.css_first("a[href^=http]") if web is not None else None
        if link is not None and "youevent.es" not in link.attributes["href"]:
            race.official_url = link.attributes["href"]
