from datetime import date

from carreras.models import RegionQuery
from carreras.normalize import is_running_race
from carreras.sources.correrjuntos import CorrerjuntosAdapter, card_date, card_distances

from conftest import FakeClient, fixture


def madrid_cards():
    cards = CorrerjuntosAdapter.parse_listing(fixture("correrjuntos/listado.html"))
    return {c["name"]: c for c in cards if c["province"] == "Madrid"}


def test_card_date_and_distances():
    assert card_date("4 de abril de 2027") == "2027-04-04"
    assert card_date("Octubre 2026") is None
    assert card_date("Fecha por confirmar") is None
    assert card_distances("5 y 10 km", "Popular") == ["5 km", "10 km"]
    assert card_distances("6,4 km", "Popular") == ["6,4 km"]
    assert card_distances("H6 · 6 rondas", "Circuito FETRI") == []
    assert card_distances("21K", "Media maratón") == ["media maratón"]
    assert card_distances("42.195K", "Maratón") == ["maratón"]


def test_parse_listing():
    cards = CorrerjuntosAdapter.parse_listing(fixture("correrjuntos/listado.html"))
    assert len(cards) == 69
    assert len({c["url"] for c in cards}) == len(cards)
    madrid = madrid_cards()
    assert len(madrid) == 15
    sansil = madrid["San Silvestre Vallecana"]
    assert (sansil["date"], sansil["distance"], sansil["badge"]) == ("2026-12-31", "10K", "10K")
    assert sansil["url"].endswith("/blog/san-silvestre-vallecana-guia")
    ruta = madrid["Carrera Solidaria Ruta 091 Madrid"]
    assert (ruta["municipality"], ruta["district"], ruta["past_edition"]) == ("Madrid", "Casa de Campo", True)
    assert madrid["Carrera de los Parques Madrid"]["date"] is None
    assert madrid["Maratón Alpino Madrileño"]["category"] == "trail"


def test_to_raw():
    raw = CorrerjuntosAdapter.to_raw(madrid_cards()["Movistar Medio Maratón de Madrid"], "ES")
    assert raw.date_text == "2027-04-04"
    assert raw.distances_text == ["media maratón"]
    assert (raw.municipality, raw.province, raw.country) == ("Madrid", "Madrid", "ES")
    alpino = CorrerjuntosAdapter.to_raw(madrid_cards()["Maratón Alpino Madrileño"], "ES")
    assert alpino.race_type_hint == "trail"


def test_detail_only_enriches_same_edition():
    card = madrid_cards()["Maratón Alpino Madrileño"]
    raw = CorrerjuntosAdapter.to_raw(card, "ES")
    CorrerjuntosAdapter.enrich_from_detail(raw, fixture("correrjuntos/ficha_alpino.html"))
    assert raw.municipality == "Navacerrada"
    assert raw.currency == "EUR" and raw.price_text == ["30", "50"]

    # La ficha es de otra edición: no se toca nada salvo apuntar su fecha.
    raw.date_text = "2027-06-13"
    raw.price_text, raw.currency = [], None
    CorrerjuntosAdapter.enrich_from_detail(raw, fixture("correrjuntos/ficha_alpino.html"))
    assert raw.price_text == [] and raw.extra["detail_start_date"] == "2026-06-14"


def test_detail_official_url():
    card = madrid_cards()["Carrera de la Ciencia CSIC Madrid"]
    raw = CorrerjuntosAdapter.to_raw({**card, "date": "2026-10-18"}, "ES")
    CorrerjuntosAdapter.enrich_from_detail(raw, fixture("correrjuntos/ficha_ciencia.html"))
    assert raw.official_url == "https://www.carreradelaciencia.com/"
    assert raw.price_text == ["15.60"]


def test_fetch_filters_region_and_skips_undated():
    client = FakeClient([
        (r"/carreras$", "correrjuntos/listado.html"),
        (r"maraton-alpino-madrileno", "correrjuntos/ficha_alpino.html"),
        (r"/carreras/.+", "correrjuntos/ficha_ciencia.html"),  # otra edición: no aporta nada
    ])
    query = RegionQuery(region_id="comunidad-de-madrid", country="ES", name="Comunidad de Madrid",
                        params={"province": "Madrid"})
    races = list(CorrerjuntosAdapter(client).fetch(query))
    names = {r.name for r in races}
    assert len(races) == 13  # 15 de Madrid menos 2 sin fecha concreta
    assert "Carrera de los Parques Madrid" not in names
    assert all(r.province == "Madrid" for r in races)
    # Las guías del blog no se abren: no tienen JSON-LD.
    assert not any("/blog/" in url for url in client.requested if url != "https://www.correrjuntos.com/carreras")
    hyatlon = next(r for r in races if r.name.startswith("Hyatlón"))
    assert not is_running_race(hyatlon)


def test_fetch_other_country_is_empty():
    client = FakeClient([(r"/carreras$", "correrjuntos/listado.html")])
    query = RegionQuery(region_id="x", country="PT", name="Lisboa", params={"province": "Lisboa"})
    assert list(CorrerjuntosAdapter(client).fetch(query)) == []
