from datetime import date

import pytest

from carreras.config import load_region
from carreras.geo import Municipalities
from carreras.models import RaceStatus, RawRace, SourceKind
from carreras.overrides import Overrides, load_overrides
from carreras.process import process
from carreras.store import update_master, upcoming

TODAY = date(2026, 12, 19)
REGION = load_region("comunidad-de-madrid")
MUNIS = Municipalities(REGION.municipalities_file, REGION.municipality_aliases_file)
KINDS = {"youevent": SourceKind.INSCRIPCION, "running_life": SourceKind.AGREGADOR, "dorsal_pro": SourceKind.AGREGADOR}

OVERRIDES_YAML = """
merge:
  - reason: misma carrera, fechas muy distintas
    urls: [https://youevent/villaretrail, https://running_life/villaretrail]
exclude:
  - url: https://dorsal_pro/beer-night
    reason: es en Ávila
add:
  - name: Medio Maratón Las Rozas
    date: 2027-03-07
    confirmed: false
    municipality: Las Rozas de Madrid
    distances: ["21.0975 km"]
    type: road
    reason: no la publica ninguna fuente
"""


def raw(source, slug, name, municipality, day, distances=("12 km",), **kw) -> RawRace:
    return RawRace(source=source, source_url=f"https://{source}/{slug}", name=name, municipality=municipality,
                   date_text=day, distances_text=list(distances), **kw)


@pytest.fixture
def overrides(tmp_path) -> Overrides:
    path = tmp_path / "o.yaml"
    path.write_text(OVERRIDES_YAML, encoding="utf-8")
    return load_overrides(path, "ES")


def run_process(overrides):
    raws = {
        "youevent": [raw("youevent", "villaretrail", "IX VILLARETRAIL", "Villarejo de Salvanés", "2027-02-21")],
        "running_life": [raw("running_life", "villaretrail", "Villaretrail", "Villarejo de Salvanés", "2027-04-18",
                             date_confirmed=False)],
        "dorsal_pro": [raw("dorsal_pro", "beer-night", "Beer Night Trail de Navas del Marqués", "Madrid", "2027-08")],
    }
    return process(raws, REGION, MUNIS, KINDS, today=TODAY, overrides=overrides)


def test_region_overrides_file_is_valid():
    o = load_overrides(REGION.overrides_file, REGION.country)
    assert o.merge and all(len(urls) >= 2 for urls in o.merge)
    assert all(reason for reason in o.exclude.values())


def test_missing_file_means_no_overrides(tmp_path):
    assert load_overrides(tmp_path / "no.yaml", "ES") == Overrides()
    assert load_overrides(None, "ES") == Overrides()


def test_merge_exclude_and_add(overrides):
    races, stats = run_process(overrides)
    by_name = {r.nombre: r for r in races}
    assert set(by_name) == {"Villaretrail", "Medio Maratón Las Rozas"}  # el nombre en mayúsculas pierde
    villaretrail = by_name["Villaretrail"]
    assert villaretrail.fuentes == ["youevent", "running_life"]
    assert villaretrail.fecha_inicio == date(2027, 2, 21)  # manda la plataforma de inscripción
    assert stats.discarded["excluida a mano"] == 1
    rozas = by_name["Medio Maratón Las Rozas"]
    assert rozas.fuentes == ["manual"] and rozas.distancias_km == [21.0975]
    assert rozas.municipio == "Las Rozas de Madrid" and rozas.fecha_confirmada is False


def test_without_overrides_nothing_changes():
    races, stats = run_process(None)
    assert len(races) == 3 and "excluida a mano" not in stats.discarded


def test_excluded_race_already_in_master_is_kept_but_hidden(overrides):
    races, _ = run_process(None)
    stored, _ = update_master([], races, REGION.region_id, {"youevent", "running_life", "dorsal_pro"}, TODAY)
    stored, report = update_master(stored, [], REGION.region_id, {"dorsal_pro"}, TODAY, excluded=overrides.exclude)
    beer = next(s.race for s in stored if "Beer" in s.race.nombre)
    assert beer.estado == RaceStatus.EXCLUIDA and "excluida a mano: es en Ávila" in beer.notas
    assert [c.kind for c in report.changes] == ["excluida"]
    assert beer not in upcoming(stored, TODAY)
    # Ni caduca ni se vuelve a avisar en las semanas siguientes.
    stored, report = update_master(stored, [], REGION.region_id, {"dorsal_pro"}, date(2027, 9, 1),
                                   excluded=overrides.exclude)
    assert next(s.race for s in stored if "Beer" in s.race.nombre).estado == RaceStatus.EXCLUIDA
    assert "excluida" not in [c.kind for c in report.changes]
