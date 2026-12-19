import pytest

from carreras.geo import normalize_place
from carreras.models import RegionQuery
from carreras.sources.sportmaniacs import SportmaniacsAdapter
from conftest import FakeClient, fixture


def test_listing_cards():
    cards = SportmaniacsAdapter.parse_listing(fixture("sportmaniacs/listado_p1.html"))
    assert len(cards) == 12
    alcorcon = next(c for c in cards if c["place"] == "Alcorcón")
    assert alcorcon["url"] == "https://sportmaniacs.com/es/races/100x100-open-swim-alcorcn"
    assert alcorcon["date"] == "2026-12-20"
    assert SportmaniacsAdapter.last_page(fixture("sportmaniacs/listado_p1.html")) == 15


def test_detail_madrid():
    race = SportmaniacsAdapter.parse_detail(fixture("sportmaniacs/ficha_aranjuez.html"), "u")
    assert race.name == "XLII CARRERA POPULAR - VILLA DE ARANJUEZ 2026"
    assert race.date_text == "2026-12-20"
    assert (race.municipality, race.province) == ("Aranjuez", "Madrid")
    assert race.distances_text == ["10km"]
    assert race.registration_status_text == "cerrada"
    assert race.price_text == []  # "0.00" sin moneda no es un precio


def test_detail_prices_and_subevents():
    race = SportmaniacsAdapter.parse_detail(fixture("sportmaniacs/ficha_el_rubio.html"), "u")
    assert race.province == "Sevilla"
    assert race.currency == "EUR"
    assert "7.00" in race.price_text
    assert race.registration_status_text == "abierta"
    adults = race.extra["subevents"][0]
    assert adults == {
        "name": "MAYORES CARRERA POPULAR DE NAVIDAD DE EL RUBIO 2026",
        "distance": "7km",
        "open": True,
        "price": "7.00",
        "currency": "EUR",
    }


@pytest.fixture
def client() -> FakeClient:
    return FakeClient(
        [
            (r"races\?page=\d+", "sportmaniacs/listado_p15.html"),
            (r"races$", "sportmaniacs/listado_p1.html"),
            (r"open-swim-alcorcn", "sportmaniacs/ficha_open_swim.html"),
            (r"el-rubio", "sportmaniacs/ficha_el_rubio.html"),
        ]
    )


def test_fetch_opens_only_candidate_municipalities(client):
    query = RegionQuery(
        region_id="r", country="ES", name="R", params={"province": "Madrid"},
        municipalities=frozenset({normalize_place("Alcorcón"), normalize_place("Madrid")}),
    )
    races = list(SportmaniacsAdapter(client=client).fetch(query))
    assert [r.name for r in races] == ["100X100 OPEN SWIM ALCORCÓN"]
    assert races[0].source_url == "https://sportmaniacs.com/es/races/100x100-open-swim-alcorcn"
    details = [u for u in client.requested if "/races/" in u]
    assert details == ["https://sportmaniacs.com/es/races/100x100-open-swim-alcorcn"]


def test_fetch_confirms_province_from_detail(client):
    # "Rubio (El)" no es de Madrid: aunque se abra la ficha, se descarta.
    query = RegionQuery(
        region_id="r", country="ES", name="R", params={"province": "Madrid"},
        municipalities=frozenset({normalize_place("Rubio (El)")}),
    )
    assert list(SportmaniacsAdapter(client=client).fetch(query)) == []
    assert any("el-rubio" in u for u in client.requested)


def test_detail_without_registrations_and_trailing_comma_json():
    # Sin pruebas de inscripción el JSON-LD sale con una coma colgando.
    race = SportmaniacsAdapter.parse_detail(fixture("sportmaniacs/ficha_sin_inscripciones.html"), "u")
    assert race is not None
    assert race.name == "XLII CROSS DE INVIERNO CIUDAD DE LOS POETAS 2026"
    assert (race.municipality, race.province, race.date_text) == ("Madrid", "Madrid", "2026-12-20")
    assert race.distances_text == []
    assert race.registration_status_text is None


def test_card_place_html_entities_are_decoded():
    places = [c["place"] for c in SportmaniacsAdapter.parse_listing(fixture("sportmaniacs/listado_p1.html"))]
    assert "Sant Sadurní d'Anoia" in places
    assert not any("&#" in p for p in places)
