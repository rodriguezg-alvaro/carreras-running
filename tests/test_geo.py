from pathlib import Path

import pytest

from carreras.geo import Municipalities, normalize_place

MADRID = Path("config/municipios/es-madrid.csv")
BARCELONA = Path("config/municipios/es-barcelona.csv")
BARCELONA_ALIASES = Path("config/municipios/es-barcelona-alias.csv")


@pytest.fixture(scope="module")
def madrid() -> Municipalities:
    return Municipalities(MADRID)


def test_madrid_has_179_municipalities(madrid):
    assert len(madrid) == 179


@pytest.mark.parametrize(
    "name",
    ["Las Rozas de Madrid", "Rozas de Madrid, Las", "Rozas de Madrid (Las)", "LAS ROZAS DE MADRID"],
)
def test_article_variants(madrid, name):
    assert madrid.match(name)["ine_code"] == "28127"


def test_accents_are_ignored(madrid):
    assert madrid.match("El Alamo")["ine_code"] == "28004"
    assert madrid.match("Alcalá de Henares") == madrid.match("Alcala de Henares")


def test_municipality_outside_region(madrid):
    # Finishers asigna el Maratón de Almagro (Ciudad Real) a Madrid.
    assert madrid.match("Almagro") is None
    assert madrid.match("Rubio (El)") is None
    assert madrid.match(None) is None


def test_normalize_place():
    assert normalize_place("Rubio (El)") == "el rubio"
    assert normalize_place("  San Lorenzo de El Escorial ") == "san lorenzo de el escorial"


def test_aliases_map_to_municipality():
    m = Municipalities(MADRID, Path("config/municipios/es-madrid-alias.csv"))
    assert len(m) == 179
    assert m.match("Cerceda")["nombre"] == "El Boalo"
    assert m.match("Alalpardo")["ine_code"] == "28162"
    assert m.match("La Berzosa")["nombre"] == "Hoyo de Manzanares"
    assert m.match("Madrid")["ine_code"] == "28079"


@pytest.fixture(scope="module")
def barcelona() -> Municipalities:
    return Municipalities(BARCELONA, BARCELONA_ALIASES)


def test_barcelona_has_311_municipalities(barcelona):
    assert len(barcelona) == 311


@pytest.mark.parametrize(
    ("name", "code"),
    [
        ("L'Hospitalet de Llobregat", "08101"),
        ("Hospitalet de Llobregat, L'", "08101"),
        ("El Masnou", "08118"),
        ("Masnou, El", "08118"),
        ("Les Franqueses del Vallès", "08086"),
        ("Franqueses del Valles (Les)", "08086"),
        ("Els Hostalets de Pierola", "08162"),
        ("Sant Cugat del Vallès", "08205"),
    ],
)
def test_catalan_articles(barcelona, name, code):
    assert barcelona.match(name)["ine_code"] == code


def test_barcelona_excludes_other_catalan_provinces(barcelona):
    assert barcelona.match("Girona") is None
    assert barcelona.match("Tarragona") is None
    assert barcelona.match("Madrid") is None


def test_sevilla_aliases():
    from pathlib import Path

    from carreras.geo import Municipalities

    m = Municipalities(Path("config/municipios/es-sevilla.csv"), Path("config/municipios/es-sevilla-alias.csv"))
    names = m.normalized_names()
    for place in ("Sevilla", "Dos Hermanas", "Viso del Alcor, El", "El Cuervo", "Valdezorras", "Montequinto"):
        assert normalize_place(place) in names, place
    assert normalize_place("El Viso") not in names  # ambiguo: El Viso es de Córdoba
