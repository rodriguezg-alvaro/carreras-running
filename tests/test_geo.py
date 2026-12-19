from pathlib import Path

import pytest

from carreras.geo import Municipalities, normalize_place

MADRID = Path("config/municipios/es-madrid.csv")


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
