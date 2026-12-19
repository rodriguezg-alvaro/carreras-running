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


def test_every_region_is_scheduled_and_published():
    """Al añadir una región hay que tocar el workflow semanal y la web: que no se olvide ninguna."""
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    workflow = (root / ".github/workflows/weekly.yml").read_text(encoding="utf-8")
    site = (root / "site/index.html").read_text(encoding="utf-8")
    crons = re.findall(r'cron: "([^"]+)"', workflow)
    for region_id in load_regions():
        assert f"- {region_id}\n" in workflow, f"{region_id} no está en las opciones de workflow_dispatch"
        assert f'id: "{region_id}"' in site, f"{region_id} no está en REGIONS de site/index.html"
    scheduled = {region_id for cron, region_id in re.findall(r"github\.event\.schedule == '([^']+)' && '([^']+)'", workflow)}
    default = re.search(r"\|\| inputs\.region \|\| '([^']+)'", workflow).group(1)
    assert scheduled | {default} == set(load_regions())
    assert len(crons) == len(set(crons)) == len(load_regions())
