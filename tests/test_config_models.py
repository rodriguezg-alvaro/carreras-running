from pathlib import Path

import pytest
from pydantic import ValidationError

from carreras.config import load_region, load_regions
from carreras.models import RegionQuery


def test_madrid_region_config():
    region = load_region("comunidad-de-madrid")
    assert region.country == "ES"
    assert region.municipalities_file.exists()
    assert "sportmaniacs" in region.sources


def test_query_carries_only_source_params():
    q = load_region("comunidad-de-madrid").query_for("sportmaniacs")
    assert q.region_id == "comunidad-de-madrid"
    assert q.params == {"province": "Madrid"}


def test_every_region_config_is_complete():
    for region in load_regions().values():
        assert region.country == "ES"
        assert region.municipalities_file.exists(), region.region_id
        assert region.overrides_file is None or region.overrides_file.exists(), region.region_id
        assert region.municipality_aliases_file is None or region.municipality_aliases_file.exists()


def test_barcelona_region_config():
    region = load_region("provincia-de-barcelona")
    assert region.query_for("dorsal_pro").params["province"] == "barcelona"
    assert region.query_for("sportmaniacs").params["province"] == "Barcelona"


def test_unknown_region():
    with pytest.raises(KeyError):
        load_region("atlantida")


def test_country_is_iso_alpha2():
    assert RegionQuery(region_id="x", country="pt", name="X").country == "PT"
    with pytest.raises(ValidationError):
        RegionQuery(region_id="x", country="ESP", name="X")


def test_all_regions_point_to_existing_files():
    for region in load_regions().values():
        assert Path(region.municipalities_file).exists()


def test_sevilla_region_config():
    region = load_region("provincia-de-sevilla")
    assert region.query_for("dorsal_pro").params["province"] == "sevilla"
    assert region.query_for("running_life").params["path"] == "calendario-carreras/espana/andalucia"
    assert "youevent" not in region.sources


def test_every_region_is_complete_and_no_municipality_is_shared():
    """Un nombre que valga para dos provincias de la misma comunidad saldría en las dos:
    running.life y GoTrail se leen por comunidad autónoma."""
    from carreras.geo import Municipalities
    from carreras.sources import REGISTRY

    owners: dict[tuple[str, str], str] = {}
    for region_id, region in load_regions().items():
        assert region.short and region.place and region.group and region.slot
        assert set(region.sources) <= set(REGISTRY)
        assert Path(region.overrides_file).exists()
        for name in Municipalities(region.municipalities_file, region.municipality_aliases_file).normalized_names():
            other = owners.setdefault((region.group, name), region_id)
            assert other == region_id, f"{name}: {other} y {region_id}"
