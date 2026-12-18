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
