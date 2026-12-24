from datetime import date

import pytest

from carreras.models import RaceType, RawRace, RegistrationStatus
from carreras.normalize import (
    HALF_KM,
    MARATHON_KM,
    MILE_KM,
    categories,
    classify_type,
    distances_from_name,
    distances_from_text,
    in_scope,
    is_running_race,
    merge_distances,
    name_key,
    parse_date,
    parse_distance,
    prices_for,
    race_id,
    registration_status,
    to_race,
)


def raw(**kw) -> RawRace:
    base = {"source": "s", "source_url": "u", "name": "Carrera X", "date_text": "2027-05-16"}
    return RawRace(**(base | kw))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2026-12-20", date(2026, 12, 20)),
        ("2027-01-03T11:00:00.0000000", date(2027, 1, 3)),
        ("20 dic 2026", date(2026, 12, 20)),
        ("3 de enero", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_date(text, expected):
    assert parse_date(text) == expected


@pytest.mark.parametrize(
    ("text", "km"),
    [
        ("10 km", 10.0),
        ("0.2km", 0.2),
        ("21,0975", 21.0975),
        ("5K", 5.0),
        ("10 mi", 10 * MILE_KM),
        ("800 m", 0.8),
        ("Media maratón", HALF_KM),
        ("Maratón", MARATHON_KM),
        ("Half Marathon", HALF_KM),
        ("Carrera infantil", None),
    ],
)
def test_parse_distance(text, km):
    if km is None:
        assert parse_distance(text) is None
    else:
        assert parse_distance(text) == pytest.approx(km, abs=1e-3)


def test_distances_from_description():
    assert distances_from_text(
        "Carrera de montaña en Pedrezuela con recorridos de 9 y 22 kilómetros y desniveles de 330 y 930 metros"
    ) == [9.0, 22.0]
    assert distances_from_text("pruebas de 10,4 km, 5,5 km y categorías infantiles") == [10.4, 5.5]
    assert distances_from_text(None) == []


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Milla Urbana de Tres Cantos", [MILE_KM]),
        ("Maratón Joaquín Costa", [MARATHON_KM]),
        ("Media Maratón de Getafe", [HALF_KM]),
        ("MiniMaratón Madrid", []),
        ("10K Alcobendas", [10.0]),
        ("Carrera de la Mujer", []),
    ],
)
def test_distances_from_name(name, expected):
    assert distances_from_name(name) == pytest.approx(expected)


def test_merge_distances_keeps_official_values():
    assert merge_distances([21.0, HALF_KM, 10.0, 10.0, 5.0]) == [5.0, 10.0, HALF_KM]


def test_categories_and_scope():
    assert categories([5.0, 10.0, HALF_KM, MARATHON_KM]) == ["5K", "10K", "Media", "Maratón"]
    assert categories([15.0, 30.0, 7.2]) == ["6–9K", "11–20K", "22–41K"]
    assert in_scope([1.0, 4.5])
    assert not in_scope([1.0, 2.0, 100.0])


@pytest.mark.parametrize(
    ("kw", "expected"),
    [
        ({"race_type_hint": "trail"}, RaceType.TRAIL),
        ({"name": "III CxM Peñalara"}, RaceType.TRAIL),
        ({"name": "Skyrace Navacerrada"}, RaceType.TRAIL),
        ({"name": "Carrera de Montaña de Rascafría"}, RaceType.TRAIL),
        ({"race_type_hint": "asfalto"}, RaceType.ASFALTO),
        ({"name": "10K Alcobendas"}, RaceType.ASFALTO),
        ({"name": "Cross de Leganés"}, RaceType.DESCONOCIDO),
        ({"race_type_hint": "backyard"}, RaceType.DESCONOCIDO),
    ],
)
def test_classify_type(kw, expected):
    assert classify_type(raw(**kw)) == expected


@pytest.mark.parametrize(
    "name",
    ["100X100 OPEN SWIM ALCORCÓN", "Liga de Maratones de Patinaje - Roller Maratón", "Duatlón de Valdebebas",
     "Aquatlon Aquopolis", "Swimrun Madrid", "Gran Triatlón Madrid", "Triatló Ciutat de Mataró",
     "Añorgako Duatloia", "Galdakaoko Duatloi Txiki", "Aquatló CNB", "Ironman 70.3 Valencia", "Duatlón Cross",
     "Triatle Ciudad de Gijón", "TriTour Salou", "100x100Half Berga"],
)
def test_not_running(name):
    assert not is_running_race(raw(name=name))


def test_obstacle_hint_is_not_running():
    assert not is_running_race(raw(name="Survivor Madrid", race_type_hint="obstaculos"))
    assert is_running_race(raw(name="San Silvestre Vallecana"))


def test_prices_ignore_kids_subevents():
    r = raw(
        price_text=["7.00", "0.00"],
        extra={"subevents": [
            {"distance": "7km", "price": "7.00", "currency": "EUR"},
            {"distance": "0.2km", "price": "0.00", "currency": "EUR"},
            {"distance": None, "price": "3.00", "currency": "EUR"},
        ]},
    )
    assert prices_for(r) == (7.0, 7.0)
    assert prices_for(raw(price_text=["15,00 €", "16 €"])) == (15.0, 16.0)
    assert prices_for(raw()) == (None, None)


def test_registration_status():
    assert registration_status("abierta") == RegistrationStatus.ABIERTA
    assert registration_status("https://schema.org/SoldOut") == RegistrationStatus.AGOTADA
    assert registration_status(None) == RegistrationStatus.DESCONOCIDO


def test_name_key_strips_editions_years_and_sponsors():
    assert name_key("XLII CARRERA POPULAR - VILLA DE ARANJUEZ 2026") == "villa aranjuez"
    assert name_key("Carrera Popular Villa de Aranjuez") == "villa aranjuez"
    assert name_key("49ª Media Maratón Popular de Moratalaz") == "media maraton moratalaz"
    assert name_key("Nationale-Nederlanden San Silvestre Vallecana") == "san silvestre vallecana"


def test_race_id_is_stable_across_editions_and_sources():
    a = race_id("XLII Carrera Popular Villa de Aranjuez 2026", date(2026, 12, 20), "Aranjuez")
    b = race_id("Carrera Popular Villa de Aranjuez", date(2026, 12, 20), "Aranjuez")
    assert a == b == "villa-aranjuez-2026-aranjuez"


def test_to_race_uses_description_then_name():
    r = to_race(
        raw(name="Iberika Trail", distances_text=[], race_type_hint="trail",
            extra={"description": "recorridos de 9 y 22 kilómetros"}, date_confirmed=False),
        municipality="Pedrezuela", province="Madrid", region_id="r", country="ES", seen_on=date(2026, 12, 19),
    )
    assert r.distancias_km == [9.0, 22.0]
    assert r.categorias == ["6–9K", "22–41K"]
    assert r.tipo == RaceType.TRAIL
    assert r.fecha_confirmada is False
    assert r.notas == "distancias sacadas de la descripción"
    assert r.race_id == "iberika-trail-2027-pedrezuela"


def test_to_race_without_date_is_none():
    assert to_race(raw(date_text=None), municipality="M", province="P", region_id="r",
                   country="ES", seen_on=date(2026, 1, 1)) is None


def test_registration_platform_links_go_to_registration_url():
    from carreras.normalize import split_urls

    assert split_urls("https://www.deporticket.com/web-evento/1", None) == (None, "https://www.deporticket.com/web-evento/1")
    assert split_urls("https://web.rockthesport.com/es/event/x", "https://sm/i") == (None, "https://sm/i")
    assert split_urls("https://iberikatrail.es/info", None) == ("https://iberikatrail.es/info", None)
    assert split_urls(None, None) == (None, None)


def test_to_race_with_month_only_date():
    kw = dict(municipality="Leganés", province="Madrid", region_id="r", country="ES", seen_on=date(2026, 12, 19))
    r = to_race(raw(date_text="2027-03", distances_text=["10 km"]), **kw)
    assert (r.fecha_inicio, r.fecha_precision, r.fecha_confirmada) == (date(2027, 3, 1), "mes", False)
    assert r.ultimo_dia() == date(2027, 3, 31)
    flagged = to_race(raw(extra={"municipio_sin_verificar": True}), **kw)
    assert "municipio sin verificar" in flagged.notas
