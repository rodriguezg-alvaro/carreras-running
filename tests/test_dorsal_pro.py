from pathlib import Path

from carreras.geo import Municipalities
from carreras.models import RegionQuery
from carreras.sources.dorsal_pro import DorsalProAdapter, label_parts, municipality_in_name

from conftest import FakeClient, fixture

ROOT = Path(__file__).resolve().parents[1]
KNOWN = Municipalities(
    ROOT / "config/municipios/es-madrid.csv", ROOT / "config/municipios/es-madrid-alias.csv"
).normalized_names()


def rows():
    return DorsalProAdapter.parse_listing(fixture("dorsal_pro/listado_madrid.html"))


def row(name):
    return next(r for r in rows() if r["name"] == name)


def test_label_parts():
    assert label_parts("Trail · 13 km") == (["13 km"], "trail")
    assert label_parts("Media maratón") == (["media maratón"], None)
    assert label_parts("10K") == (["10K"], None)
    assert label_parts("Trail") == ([], "trail")


def test_municipality_in_name():
    assert municipality_in_name("IBERIKA TRAIL - MataElPino", KNOWN, "Madrid") == "mataelpino"
    assert municipality_in_name("10K Sanchinarro", KNOWN, "Madrid") is None
    assert municipality_in_name("La Carrera de la Mujer", frozenset({"la carrera"}), "Ávila") is None
    assert municipality_in_name("San Silvestre de Madrid", KNOWN, "Madrid") is None
    # Si el nombre ya contiene el municipio de la ficha, no se cambia por otro.
    assert municipality_in_name("Carrera Popular de Humanes de Madrid", KNOWN, "Humanes de Madrid") is None
    assert municipality_in_name("Barbie Run Alcobendas Madrid", KNOWN, "Alcobendas") is None


def test_parse_listing():
    rs = rows()
    assert len(rs) > 150
    assert len({r["url"] for r in rs}) == len(rs)
    # Con día: fecha completa. «Por confirmar»: solo el mes de su sección.
    assert any(len(r["date"]) == 10 for r in rs) and any(len(r["date"]) == 7 for r in rs)
    hortaleza = row("San Silvestre de Hortaleza")  # el «(10 km)» del nombre pasa a distancia
    assert hortaleza["name_distance"] == "10 km"
    mataelpino = row("IBERIKA TRAIL - MataElPino")
    assert (mataelpino["date"], mataelpino["place"], mataelpino["label"]) == ("2027-03", "Madrid", "Trail · 20,29 km")


def test_to_raw_month_only():
    raw = DorsalProAdapter.to_raw(row("IBERIKA TRAIL - MataElPino"), "ES")
    assert raw.date_text == "2027-03" and raw.date_confirmed is False
    assert raw.distances_text == ["20,29 km"] and raw.race_type_hint == "trail"


def test_detail_without_venue_uses_name():
    raw = DorsalProAdapter.to_raw(row("IBERIKA TRAIL - MataElPino"), "ES")
    DorsalProAdapter.enrich_from_detail(raw, fixture("dorsal_pro/ficha_mataelpino.html"), KNOWN)
    assert raw.municipality == "mataelpino"
    assert "municipio_sin_verificar" not in raw.extra


def test_detail_without_venue_flags_unverified():
    raw = DorsalProAdapter.to_raw(row("10K Sanchinarro"), "ES")
    DorsalProAdapter.enrich_from_detail(raw, fixture("dorsal_pro/ficha_sanchinarro.html"), KNOWN)
    assert raw.municipality == "Madrid"
    assert raw.extra["municipio_sin_verificar"] is True
    assert raw.start_time == "10:00"


def test_detail_links_and_price():
    raw = DorsalProAdapter.to_raw(row("Media Maratón de Fuencarral - El Pardo"), "ES")
    DorsalProAdapter.enrich_from_detail(raw, fixture("dorsal_pro/ficha_fuencarral.html"), KNOWN)
    assert raw.municipality == "Las Tablas"  # barrio: lo resuelve la tabla de alias
    assert raw.registration_url == "https://www.mediamaratonfuencarralelpardo.com"
    assert raw.official_url == "https://www.mediamaratonfuencarralelpardo.com"
    assert (raw.price_text, raw.currency) == (["17.00"], "EUR")

    complutense = DorsalProAdapter.to_raw(row("San Silvestre Complutense"), "ES")
    DorsalProAdapter.enrich_from_detail(complutense, fixture("dorsal_pro/ficha_complutense.html"), KNOWN)
    assert complutense.official_url.startswith("https://deporticket.com/")
    assert "municipio_sin_verificar" not in complutense.extra


def test_fetch():
    client = FakeClient([
        (r"/provincia/madrid$", "dorsal_pro/listado_madrid.html"),
        (r"mataelpino", "dorsal_pro/ficha_mataelpino.html"),
        (r"/carreras/.+", "dorsal_pro/ficha_complutense.html"),
    ])
    query = RegionQuery(region_id="comunidad-de-madrid", country="ES", name="Comunidad de Madrid",
                        params={"province": "madrid"}, municipalities=KNOWN)
    races = list(DorsalProAdapter(client).fetch(query))
    assert len(races) == len(rows())
    assert next(r for r in races if r.name == "IBERIKA TRAIL - MataElPino").municipality == "mataelpino"
