"""RawRace -> Race: fechas ISO, km, moneda ISO 4217 y tipo (docs/SPEC.md §5 y §6).

Todo lo que depende de la región (municipios, país) llega por parámetro; aquí
solo hay reglas genéricas de texto. Las palabras clave cubren español, inglés,
catalán, portugués y francés para que sirvan fuera de Madrid.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date
from urllib.parse import urlsplit

from carreras.models import Race, RaceStatus, RaceType, RawRace, RegistrationStatus

MARATHON_KM = 42.195
HALF_KM = 21.0975
MILE_KM = 1.609344

# Rango que decide si la carrera entra (§2) y categorías para filtrar (§6).
MIN_KM, MAX_KM = 4.5, 42.5
CATEGORIES: list[tuple[str, float, float]] = [
    ("5K", 4.5, 6.0),
    ("6–9K", 6.0, 9.5),
    ("10K", 9.5, 10.5),
    ("11–20K", 10.5, 20.5),
    ("Media", 20.5, 21.5),
    ("22–41K", 21.5, 41.5),
    ("Maratón", 41.5, 42.5),
]


def fold(text: str) -> str:
    """Minúsculas y sin tildes (para comparar texto en cualquier idioma latino)."""
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", fold(text)).strip("-")


# --------------------------------------------------------------------------- fechas

SPANISH_MONTHS = {
    "ene": 1, "feb": 2, "mar": 3, "abr": 4, "may": 5, "jun": 6,
    "jul": 7, "ago": 8, "sep": 9, "oct": 10, "nov": 11, "dic": 12,
}


def parse_month(text: str | None) -> date | None:
    """Fecha con solo año y mes ("2027-01"): devuelve el día 1 de ese mes."""
    m = re.fullmatch(r"(\d{4})-(\d{2})", (text or "").strip())
    if not m or not 1 <= int(m[2]) <= 12:
        return None
    return date(int(m[1]), int(m[2]), 1)


def parse_date(text: str | None) -> date | None:
    """ISO ("2026-12-20", "2027-01-03T11:00:00.0000000") o "20 dic 2026"."""
    if not text:
        return None
    text = text.strip()
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", text)
    if m:
        try:
            return date(int(m[1]), int(m[2]), int(m[3]))
        except ValueError:
            return None
    m = re.match(r"(\d{1,2})\s+([a-zA-Z]+)\.?\s+(\d{4})", fold(text))
    if m and m[2][:3] in SPANISH_MONTHS:
        try:
            return date(int(m[3]), SPANISH_MONTHS[m[2][:3]], int(m[1]))
        except ValueError:
            return None
    return None


def parse_time(text: str | None) -> str | None:
    """Hora de salida "HH:MM" si la fecha ISO la trae y no es medianoche."""
    if not text:
        return None
    m = re.search(r"T(\d{2}):(\d{2})", text)
    if m and (m[1], m[2]) != ("00", "00"):
        return f"{m[1]}:{m[2]}"
    return None


# --------------------------------------------------------------------------- distancias

_NUM = r"(\d+(?:[.,]\d+)?)"


def parse_distance(text: str) -> float | None:
    """Un texto de distancia a km: "10 km", "0.2km", "21,0975", "5K", "10 mi",
    "800 m", "Media maratón", "Maratón", "Half marathon"."""
    t = fold(text).strip()
    if not t:
        return None
    if re.search(r"\b(media|medio|mitja|meia|semi|half)[ -]?marat", t):
        return HALF_KM
    if re.search(r"\bmarat", t):
        return MARATHON_KM
    m = re.search(_NUM + r"\s*(km|k|kilometros?|kms|mi|millas?|miles?|m|metros?)?\b", t)
    if not m:
        return None
    value = float(m[1].replace(",", "."))
    unit = m[2] or "km"
    if unit in ("mi", "milla", "millas", "mile", "miles"):
        value *= MILE_KM
    elif unit in ("m", "metro", "metros"):
        value /= 1000
    if value <= 0 or value > 500:
        return None
    return round(value, 4)


# "recorridos de 9 y 22 kilómetros", "pruebas de 10,4 km, 5,5 km", "un 10K"
_DESC_DIST = re.compile(
    r"((?:\d+(?:[.,]\d+)?\s*(?:,|y|e|and|et|o|/|-)\s*)*\d+(?:[.,]\d+)?)\s*(km|kilometros|k)\b"
)


def distances_from_text(text: str | None) -> list[float]:
    """Distancias mencionadas en un texto libre (descripción de la carrera)."""
    if not text:
        return []
    out: list[float] = []
    for m in _DESC_DIST.finditer(fold(text)):
        for n in re.findall(r"\d+(?:[.,]\d+)?", m[1]):
            d = parse_distance(n + " km")
            if d is not None:
                out.append(d)
    if re.search(r"\b(media|medio) maraton\b|\bhalf marathon\b", fold(text)):
        out.append(HALF_KM)
    return out


def distances_from_name(name: str) -> list[float]:
    """Distancia implícita en el nombre: "Milla de...", "10K de...", "Media Maratón..."."""
    t = fold(name)
    if re.search(r"\b(media|medio|mitja|meia|half)[ -]?marat", t):
        return [HALF_KM]
    if re.search(r"\bmarat(on|ona|hon)\b", t) and not re.search(r"\b(mini|medio|media)", t):
        return [MARATHON_KM]
    if re.search(r"\bmilla\b|\bmile\b", t):
        return [MILE_KM]
    out = []
    for m in re.finditer(r"\b(\d+(?:[.,]\d+)?)\s*(k|km)\b", t):
        d = parse_distance(m[1] + " km")
        if d is not None:
            out.append(d)
    return out


def merge_distances(values: list[float], tolerance_km: float = 0.25) -> list[float]:
    """Ordena y quita duplicados ("21 km" y 21,0975 son la misma prueba)."""
    out: list[float] = []
    for v in sorted(values):
        if out and abs(v - out[-1]) <= tolerance_km:
            # Nos quedamos con la cifra oficial si una de las dos lo es.
            if v in (HALF_KM, MARATHON_KM):
                out[-1] = v
            continue
        out.append(v)
    return out


def categories(distances: list[float]) -> list[str]:
    cats = []
    for name, lo, hi in CATEGORIES:
        if any(lo <= d < hi or (name == "Maratón" and d == hi) for d in distances):
            cats.append(name)
    return cats


def in_scope(distances: list[float]) -> bool:
    return any(MIN_KM <= d <= MAX_KM for d in distances)


# --------------------------------------------------------------------------- tipo y deporte

TRAIL_WORDS = re.compile(
    r"\b(trail|montana|muntanya|montanha|cxm|skyrace|sky race|ultra ?trail|vertical|kv|cross de montana)\b"
)
ROAD_HINTS = {"asfalto", "road", "ruta"}
TRAIL_HINTS = {"trail", "montana", "mountain"}

# Pruebas que no son carreras a pie aunque lleven distancia.
NOT_RUNNING = re.compile(
    r"\b(natacion|swim|open water|aguas abiertas|patinaje|patines|roller|ducross|aquarun|"
    # castellano, catalán (triatló), asturiano (triatle) y euskera (triatloia)
    r"(?:tria|dua|acua|aqua|cuadria|quadria)th?lo\w*|triatle|biatlon|trirelay|tritour|ironman|100x100half|swimrun|swim run|ciclismo|cicloturista|btt|mtb|gravel|"
    r"bike|bici|marcha nordica|nordic walking|obstaculos|spartan|hyrox|hyatlon|deka|padel|pickleball)\b"
)
NOT_RUNNING_HINTS = {"obstaculos", "triathlon", "swimbike", "nordic", "walking"}


def classify_type(raw: RawRace) -> RaceType:
    hint = fold(raw.race_type_hint or "")
    if hint in TRAIL_HINTS:
        return RaceType.TRAIL
    if TRAIL_WORDS.search(fold(raw.name)):
        return RaceType.TRAIL
    if hint in ROAD_HINTS:
        return RaceType.ASFALTO
    if raw.race_type_hint or re.search(r"\bcross\b", fold(raw.name)):
        # Etiqueta desconocida o cross (campo a través): se revisa en la ficha.
        return RaceType.DESCONOCIDO
    return RaceType.ASFALTO


def is_running_name(name: str) -> bool:
    return not NOT_RUNNING.search(fold(name))


def is_running_race(raw: RawRace) -> bool:
    """Falso si el nombre o la etiqueta dicen que es otro deporte."""
    if fold(raw.race_type_hint or "") in NOT_RUNNING_HINTS:
        return False
    return is_running_name(raw.name)


# --------------------------------------------------------------------------- precio e inscripción


def parse_price(text: str) -> float | None:
    m = re.search(r"(\d+(?:[.,]\d{1,2})?)", text.replace("\u00a0", " "))
    if not m:
        return None
    return float(m[1].replace(",", "."))


def prices_for(raw: RawRace) -> tuple[float | None, float | None]:
    """Precio mínimo y máximo. Si la fuente detalla pruebas (Sportmaniacs), solo
    cuentan las de distancia dentro del rango, para no mezclar la infantil."""
    values: list[float] = []
    subevents = raw.extra.get("subevents") or []
    if subevents:
        for sub in subevents:
            d = parse_distance(sub.get("distance") or "")
            p = parse_price(str(sub.get("price") or "")) if sub.get("currency") else None
            if d is not None and MIN_KM <= d <= MAX_KM and p:
                values.append(p)
    if not values:
        values = [p for p in (parse_price(t) for t in raw.price_text) if p]
    if not values:
        return None, None
    return min(values), max(values)


REGISTRATION_MAP = {
    "abierta": RegistrationStatus.ABIERTA,
    "open": RegistrationStatus.ABIERTA,
    "instock": RegistrationStatus.ABIERTA,
    "cerrada": RegistrationStatus.CERRADA,
    "closed": RegistrationStatus.CERRADA,
    "agotada": RegistrationStatus.AGOTADA,
    "soldout": RegistrationStatus.AGOTADA,
    "proximamente": RegistrationStatus.PROXIMAMENTE,
    "presale": RegistrationStatus.PROXIMAMENTE,
    "preorder": RegistrationStatus.PROXIMAMENTE,
}


def registration_status(text: str | None) -> RegistrationStatus:
    if not text:
        return RegistrationStatus.DESCONOCIDO
    key = re.sub(r"[^a-z]", "", fold(text.rsplit("/", 1)[-1]))
    return REGISTRATION_MAP.get(key, RegistrationStatus.DESCONOCIDO)


# Plataformas de inscripción: un enlace a ellas es la inscripción, no la web oficial.
REGISTRATION_DOMAINS = (
    "sportmaniacs.com", "rockthesport.com", "deporticket.com", "youevent.es", "timinglap.com",
    "eventsthinker.com", "toprun.es", "mychip.es", "cronochip.com", "runrunsports.com",
    "e3pd.com", "inscripcionesdeportivas", "kavval.com",
)


def is_registration_url(url: str | None) -> bool:
    if not url:
        return False
    host = urlsplit(url).netloc.lower()
    return any(d in host for d in REGISTRATION_DOMAINS)


def split_urls(official: str | None, registration: str | None) -> tuple[str | None, str | None]:
    """(url_oficial, url_inscripcion) moviendo a inscripción lo que lo sea."""
    if is_registration_url(official):
        return None, registration or official
    return official, registration


# --------------------------------------------------------------------------- nombres

ROMAN = r"(?=[mdclxvi])m{0,3}(?:cm|cd|d?c{0,3})(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3})"
# Patrocinadores y coletillas frecuentes que cambian de una fuente a otra.
NOISE_WORDS = {
    "carrera", "popular", "edicion", "ed", "trofeo", "memorial", "de", "del", "la", "el", "los",
    "las", "y", "en", "a", "por", "nationale", "nederlanden", "nn", "movistar", "zurich", "edp",
    "mapfre", "running", "series", "asics", "adidas", "nike", "powerade", "ibercaja", "toyota", "metlife",
}


def name_key(name: str) -> str:
    """Nombre normalizado para comparar entre fuentes: sin tildes, años,
    ediciones (romanos u ordinales) ni patrocinadores frecuentes."""
    t = fold(name)
    t = re.sub(r"\b(19|20)\d{2}\b", " ", t)                   # años
    t = re.sub(r"\b\d+\s*(?:a|o|ª|º|st|nd|rd|th)?\b\.?", " ", t)  # ordinales y números sueltos
    t = re.sub(rf"\b{ROMAN}\b", " ", t)                        # ediciones en romanos
    words = [w for w in re.findall(r"[a-z0-9]+", t) if w not in NOISE_WORDS]
    return " ".join(words)


def race_id(name: str, start: date, municipality: str) -> str:
    """Identificador estable: nombre normalizado + año + municipio."""
    key = name_key(name) or fold(name)
    return f"{slugify(key)[:60]}-{start.year}-{slugify(municipality)[:30]}"


# --------------------------------------------------------------------------- RawRace -> Race


def elevations(items: list[str], distances: list[float]) -> dict[float, int]:
    """«22 km=930» -> {22.0: 930}, solo para distancias que tiene la carrera."""
    out: dict[float, int] = {}
    for item in items:
        dist_text, _, metres = item.partition("=")
        d = parse_distance(dist_text)
        merged = merge_distances([d]) if d is not None else []
        if merged and merged[0] in distances and metres.strip().replace(".", "").isdigit():
            out[merged[0]] = int(metres.strip().replace(".", ""))
    return out


def to_race(
    raw: RawRace,
    *,
    municipality: str,
    province: str,
    region_id: str,
    country: str,
    seen_on: date,
    default_currency: str = "EUR",
) -> Race | None:
    """Convierte una RawRace ya validada geográficamente. None si no hay fecha."""
    start = parse_date(raw.date_text)
    precision = "dia"
    if start is None:
        start = parse_month(raw.date_text)
        precision = "mes"
    if start is None:
        return None
    end = parse_date(raw.end_date_text)

    distances = [d for d in (parse_distance(t) for t in raw.distances_text) if d is not None]
    notes = []
    if not distances:
        distances = distances_from_text(raw.extra.get("description"))
        if distances:
            notes.append("distancias sacadas de la descripción")
    if not distances:
        distances = distances_from_name(raw.name)
        if distances:
            notes.append("distancia deducida del nombre")
    distances = merge_distances(distances)
    pmin, pmax = prices_for(raw)
    elevation = elevations(raw.elevation_text, distances)
    official_url, registration_url = split_urls(raw.official_url, raw.registration_url)
    if raw.extra.get("municipio_sin_verificar"):
        notes.append("municipio sin verificar: la fuente no da el lugar")
    event_status = str(raw.extra.get("event_status") or "")
    if event_status in ("EventPostponed", "EventRescheduled"):
        notes.append("aplazada según la fuente")

    return Race(
        race_id=race_id(raw.name, start, municipality),
        nombre=re.sub(r"\s+", " ", raw.name).strip(),
        fecha_inicio=start,
        fecha_fin=end if end and end != start else None,
        hora_salida=raw.start_time or parse_time(raw.date_text),
        municipio=municipality,
        distrito_zona=raw.district,
        provincia=province,
        region_id=region_id,
        pais=country,
        lat=raw.lat,
        lon=raw.lon,
        tipo=classify_type(raw),
        distancias_km=distances,
        categorias=categories(distances),
        desnivel_positivo_m=elevation,
        precio_min=pmin,
        precio_max=pmax,
        moneda=(raw.currency or default_currency) if pmin is not None else default_currency,
        inscripcion_estado=registration_status(raw.registration_status_text),
        url_oficial=official_url,
        url_inscripcion=registration_url,
        fecha_confirmada=(raw.date_confirmed if raw.date_confirmed is not None else True) and precision == "dia",
        fecha_precision=precision,
        fuentes=[raw.source],
        urls_fuente=[raw.source_url],
        primera_vez_visto=seen_on,
        ultima_vez_visto=seen_on,
        estado=RaceStatus.CANCELADA if event_status == "EventCancelled" else RaceStatus.ACTIVA,
        notas="; ".join(notes) or None,
    )
