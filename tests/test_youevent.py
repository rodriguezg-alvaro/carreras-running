from datetime import date

from carreras.models import RawRace, RegionQuery
from carreras.normalize import to_race
from carreras.sources.youevent import (
    YoueventAdapter,
    distance_lines,
    fix_thousands,
    long_date,
    prices,
    registration_status,
    start_time,
)

from conftest import FakeClient, fixture

TODAY = date(2026, 12, 19)


def rows():
    return YoueventAdapter.parse_listing(fixture("youevent/listado_madrid.html"))


def detail(name: str) -> RawRace:
    race = RawRace(source="youevent", source_url="u", name=name)
    YoueventAdapter.enrich_from_detail(race, fixture(f"youevent/ficha_{name}.html"), TODAY)
    return race


def test_parse_listing_keeps_only_foot_races():
    rs = rows()
    assert len(rs) > 50 and len({r["id"] for r in rs}) == len(rs)
    running = {r["name"] for r in rs if r["running"]}
    assert "IBERIKA TRAIL - PEDREZUELA 2026" in running
    assert "CARRERA POPULAR DE NAVIDAD DE SOTO DEL REAL 2026" in running
    # Motos, natación, cursos, duatlones y eventos de ocio fuera.
    assert not any(k in n for n in running for k in ("DUATL", "PAPANOELADA", "NATACIÓN", "SOCORRISMO", "BELÉN"))
    pedrezuela = next(r for r in rs if r["id"] == "8326")
    assert (pedrezuela["date"], pedrezuela["locality"], pedrezuela["trail"]) == ("2026-12-19", "PEDREZUELA", True)


def test_helpers():
    assert fix_thousands("10.400 m") == "10400 m"
    assert fix_thousands("10.4 km") == "10.4 km"
    assert long_date("Viernes, 18 de Diciembre  de 2026") == date(2026, 12, 18)
    assert distance_lines(["Larga: 22 Km - 930 m D+", "INFANTILES: 1.500 m", "DORSAL 0: Opción solidaria"]) == (
        ["22 Km"], ["22 Km=930"])
    assert prices(["Larga: 32 € (3 € adicionales para no federados)", "Carreras de Menores: 7 euros"]) == ["32"]
    assert start_time(["12:00 inicio de INFANTILES.", "10:40 inicio de Corta.", "9:30 inicio de Larga."]) == "09:30"
    period = ["A partir de Martes, 1 de Diciembre de 2026 hasta el Viernes, 18 de Diciembre de 2026"]
    assert registration_status(period, date(2026, 11, 30)) == "proximamente"
    assert registration_status(period, date(2026, 12, 10)) == "abierta"
    assert registration_status(period, date(2026, 12, 19)) == "cerrada"


def test_detail_trail_with_elevation_and_prices():
    r = detail("pedrezuela")
    assert r.distances_text == ["22 Km", "9 Km"]
    assert r.elevation_text == ["22 Km=930", "9 Km=330"]
    assert r.start_time == "10:00"
    assert "3" not in r.price_text and r.currency == "EUR"
    assert r.official_url == "https://iberikatrail.es/"
    assert r.registration_status_text == "cerrada"


def test_detail_road_race_skips_kids_walk_and_solidarity_bib():
    r = detail("soto")
    assert r.distances_text == ["10400 m", "5500 m"]  # sin la marcha nórdica ni las infantiles
    assert r.price_text == ["14"]
    assert r.municipality == "Soto Del Real"


def test_detail_price_sections_skip_kids_categories_and_discounts():
    r = detail("dehesas")
    assert min(float(p) for p in r.price_text) == 29.0
    assert r.registration_status_text == "abierta"


def test_to_race_fills_elevation():
    raw = detail("pedrezuela")
    raw.date_text = "2026-12-19"
    race = to_race(raw, municipality="Pedrezuela", province="Madrid", region_id="r", country="ES", seen_on=TODAY)
    assert race.distancias_km == [9.0, 22.0]
    assert race.desnivel_positivo_m == {22.0: 930, 9.0: 330}
    assert (race.precio_min, race.precio_max) == (22.0, 37.0)


def test_fetch_opens_only_running_rows():
    client = FakeClient([
        (r"lista_eventos_calendario\.asp\?.*provincia=650", "youevent/listado_madrid.html"),
        (r"id_competicion=8923$", "youevent/ficha_soto.html"),
        (r"id_competicion=\d+$", "youevent/ficha_pedrezuela.html"),
    ])
    query = RegionQuery(region_id="comunidad-de-madrid", country="ES", name="Comunidad de Madrid",
                        params={"province_id": 650})
    races = list(YoueventAdapter(client, today=TODAY).fetch(query))
    assert len(races) == sum(r["running"] for r in rows())
    assert len(client.requested) == len(races) + 1
    soto = next(r for r in races if r.source_url.endswith("8923"))
    assert soto.registration_url == soto.source_url and soto.race_type_hint is None


def test_whole_country_listing_is_filtered_by_province():
    client = FakeClient([(r"provincia=0&", "youevent/listado_madrid.html")])

    def names(province):
        query = RegionQuery(region_id="x", country="ES", name="X",
                            params={"province_id": 0, "province": province, "details": False})
        return [r.name for r in YoueventAdapter(client, TODAY).fetch(query)]

    assert len(names(["Madrid", "Comunidad de Madrid"])) == sum(r["running"] for r in rows())
    assert names("València") == []
