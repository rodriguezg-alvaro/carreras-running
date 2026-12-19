from datetime import date

import pytest

from carreras.geo import normalize_place
from carreras.models import RegionQuery
from carreras.sources._html import infer_date
from carreras.sources.running_life import GoTrailAdapter, RunningLifeAdapter
from conftest import FakeClient, fixture

TODAY = date(2026, 12, 18)  # fecha en que se capturaron las fixtures


@pytest.fixture
def adapter() -> RunningLifeAdapter:
    return RunningLifeAdapter(client=FakeClient([]), today=TODAY)


def test_listing_page_has_20_cards(adapter):
    races = adapter.parse_listing(fixture("running_life/listado_p1.html"), "https://running.life/x")
    assert len(races) == 20
    assert adapter.last_page(fixture("running_life/listado_p1.html")) == 20


def test_card_fields(adapter):
    races = adapter.parse_listing(fixture("running_life/listado_p1.html"))
    iberika = next(r for r in races if "Iberika" in r.name)
    assert iberika.source == "running_life"
    assert iberika.source_url == "https://running.life/es/carrera/iberika-trail-san-silvestre-pedrezuela"
    assert iberika.date_text == "2026-12-19"
    assert iberika.municipality == "Pedrezuela"
    assert iberika.region == "Comunidad de Madrid"
    assert iberika.distances_text == ["9 km", "22 km"]
    assert iberika.race_type_hint == "trail"
    assert iberika.lat == pytest.approx(40.744654)


def test_dates_without_json_ld_are_inferred(adapter):
    races = adapter.parse_listing(fixture("running_life/listado_p20.html"))
    assert len(races) == 5
    assert all(r.lat is None for r in races)  # esta página no trae JSON-LD útil
    alcobendas = next(r for r in races if r.name == "10K Alcobendas")
    assert alcobendas.date_text == "2027-12-12"
    assert alcobendas.municipality == "Alcobendas"


def test_detail_adds_official_url(adapter):
    race = adapter.parse_listing(fixture("running_life/listado_p1.html"))[1]
    adapter.enrich_from_detail(race, fixture("running_life/detalle.html"))
    assert race.official_url == "https://iberikatrail.es/info/san-silvestre-pedrezuela/programa-horarios-2026"
    assert race.date_text == "2026-12-19"


def test_expected_date_is_not_confirmed_and_detail_does_not_override_it(adapter):
    # "Cross de Leganés 2027: se espera el 24 de enero": fecha atenuada en el
    # listado; la ficha trae la edición anterior (25/01/2026).
    races = adapter.parse_listing(fixture("running_life/listado_estimada.html"))
    leganes = next(r for r in races if r.name == "Cross de Leganés")
    assert leganes.date_text == "2027-01-24"
    assert leganes.date_confirmed is False
    adapter.enrich_from_detail(leganes, fixture("running_life/detalle_estimada.html"))
    assert leganes.date_text == "2027-01-24"
    assert leganes.extra["detail_start_date"] == "2026-01-25"
    assert sum(not r.date_confirmed for r in races) == 1  # solo esa está atenuada en la página


def test_fetch_paginates_and_stops_on_repeated_page():
    client = FakeClient(
        [(r"page=\d+", "running_life/listado_p20.html"), (r"/madrid$", "running_life/listado_p1.html")]
    )
    adapter = RunningLifeAdapter(client=client, today=TODAY)
    query = RegionQuery(region_id="r", country="ES", name="R", params={"path": "calendario-carreras/espana/madrid"})
    races = list(adapter.fetch(query))
    assert len(races) == 25
    assert len({r.source_url for r in races}) == 25
    assert client.requested[0] == "https://running.life/calendario-carreras/espana/madrid"
    assert client.requested[1].endswith("?page=2")
    assert len(client.requested) == 3  # la página 3 repite la 2 y se para


def test_fetch_details_param_opens_each_race():
    client = FakeClient([(r"/es/carrera/", "running_life/detalle.html"), (r".", "running_life/listado_p20.html")])
    adapter = RunningLifeAdapter(client=client, today=TODAY)
    query = RegionQuery(region_id="r", country="ES", name="R", params={"path": "x", "details": True, "max_pages": 1})
    races = list(adapter.fetch(query))
    assert len(races) == 5
    assert sum("/es/carrera/" in u for u in client.requested) == 5


def test_fetch_details_only_for_municipalities_of_the_region():
    client = FakeClient([(r"/es/carrera/", "running_life/detalle.html"), (r".", "running_life/listado_p20.html")])
    adapter = RunningLifeAdapter(client=client, today=TODAY)
    listing = adapter.parse_listing(fixture("running_life/listado_p20.html"))
    keep = normalize_place(listing[0].municipality)
    query = RegionQuery(
        region_id="r", country="ES", name="R", params={"path": "x", "details": True, "max_pages": 1},
        municipalities=frozenset({keep}),
    )
    races = list(adapter.fetch(query))
    assert len(races) == 5  # se devuelven todas: la validación geográfica decide después
    opened = sum(normalize_place(r.municipality) == keep for r in races)
    assert sum("/es/carrera/" in u for u in client.requested) == opened < 5


def test_gotrail_marks_everything_as_trail():
    adapter = GoTrailAdapter(client=FakeClient([]), today=TODAY)
    races = adapter.parse_listing(fixture("gotrail/listado_p6.html"), "https://gotrail.run/x")
    assert len(races) == 14
    assert {r.race_type_hint for r in races} == {"trail"}
    assert all(r.source_url.startswith("https://gotrail.run/") for r in races)


@pytest.mark.parametrize(
    ("month", "day", "weekday", "expected"),
    [
        ("dic", 19, "sá", date(2026, 12, 19)),
        ("ene", 3, "do", date(2027, 1, 3)),
        ("dic", 12, "do", date(2027, 12, 12)),  # el 12/12/2026 es sábado: toca 2027
        ("dic", 15, None, date(2026, 12, 15)),
        ("xyz", 1, None, None),
    ],
)
def test_infer_date(month, day, weekday, expected):
    assert infer_date(month, day, weekday, TODAY) == expected


@pytest.mark.parametrize(
    ("cal", "expected"),
    [
        (["dic", "19", "sá"], ("2026-12-19", None)),
        (["jun", "19-20", "sá - do"], ("2027-06-19", "2027-06-20")),
        (["ene", "30-2", "sá - ma"], ("2027-01-30", "2027-02-02")),
        (["dic", "31-1", "vi - sá"], ("2027-12-31", "2028-01-01")),
        (["jun", "?", "sá"], (None, None)),
    ],
)
def test_card_dates_with_ranges(adapter, cal, expected):
    assert adapter._card_dates(cal) == expected
