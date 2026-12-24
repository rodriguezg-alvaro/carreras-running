import json
from datetime import date, timedelta

import pytest
from openpyxl import load_workbook

from carreras.models import Race, RaceStatus, RaceType, RegistrationStatus
from carreras.store import (
    COLUMNS,
    StoredRace,
    is_new,
    read_master,
    update_master,
    write_excel,
    write_json,
    write_master,
)

D0 = date(2026, 12, 21)  # lunes de la primera ejecución
REGION = "comunidad-de-madrid"


def race(name="Carrera Popular Villa de Aranjuez", day=date(2027, 3, 14), url=None, seen=D0, **kw) -> Race:
    data = dict(
        race_id=kw.pop("race_id", "villa-aranjuez-2027-aranjuez"), nombre=name, fecha_inicio=day,
        municipio="Aranjuez", provincia="Madrid", region_id=REGION, pais="ES",
        fuentes=["running_life"], urls_fuente=[url or "https://running.life/es/carrera/villa-aranjuez"],
        primera_vez_visto=seen, ultima_vez_visto=seen,
    )
    return Race(**(data | kw))


def run(stored, found, day, ok=("running_life",), **kw):
    return update_master(stored, found, REGION, set(ok), day, **kw)


def test_csv_round_trip(tmp_path):
    r = race(
        distancias_km=[5.0, 10.0, 21.0975], categorias=["5K", "10K", "Media"], tipo=RaceType.TRAIL,
        desnivel_positivo_m={25.0: 1200, 10.0: 400}, precio_min=12.5, precio_max=15.0,
        inscripcion_estado=RegistrationStatus.ABIERTA, fecha_confirmada=False, lat=40.754379, lon=-3.783217,  # el CSV guarda 6 decimales (~10 cm)
        notas="sin distancia: revisar; otra", fecha_fin=date(2027, 3, 15), hora_salida="09:30",
        fuentes=["sportmaniacs", "running_life"], urls_fuente=["https://a", "https://b"],
    )
    path = tmp_path / "races.csv"
    write_master(path, [StoredRace(r, 2)], D0)
    header = path.read_text(encoding="utf-8").splitlines()[0]
    assert header.split(",") == COLUMNS
    assert "5;10;21.0975" in path.read_text(encoding="utf-8")
    assert "10:400;25:1200" in path.read_text(encoding="utf-8")
    (back,) = read_master(path)
    assert back.race == r
    assert back.misses == 2


def test_new_race_then_same_race_with_new_name_keeps_identity():
    stored, rep = run([], [race()], D0)
    assert rep.new == 1 and [c.kind for c in rep.changes] == ["nueva"]
    # Una semana después la fuente cambia el nombre, el id calculado y la fecha (ahora confirmada).
    renamed = race(name="XLII Carrera Popular de Aranjuez", race_id="aranjuez-2027-aranjuez",
                   day=date(2027, 3, 21), seen=D0 + timedelta(7), fecha_confirmada=True)
    old_unconfirmed = stored[0].race.model_copy(update={"fecha_confirmada": False})
    stored[0].race = old_unconfirmed
    stored, rep = run(stored, [renamed], D0 + timedelta(7))
    assert len(stored) == 1
    r = stored[0].race
    assert r.race_id == "villa-aranjuez-2027-aranjuez"   # identidad estable
    assert r.nombre == "XLII Carrera Popular de Aranjuez"
    assert r.primera_vez_visto == D0 and r.ultima_vez_visto == D0 + timedelta(7)
    assert [(c.kind, c.detail) for c in rep.changes] == [("fecha_cambiada", "2027-03-14 → 2027-03-21 (confirmada)")]


def test_reused_url_for_next_edition_is_a_new_race():
    stored, _ = run([], [race(day=date(2027, 1, 10), race_id="cross-2027-leganes")], D0)
    stored, _ = run(stored, [], date(2027, 1, 11))
    assert stored[0].race.estado == RaceStatus.CELEBRADA
    nxt = race(day=date(2028, 1, 9), race_id="cross-2028-leganes", seen=date(2027, 1, 18))
    stored, rep = run(stored, [nxt], date(2027, 1, 18))
    assert len(stored) == 2 and rep.new == 1
    assert {s.race.estado for s in stored} == {RaceStatus.CELEBRADA, RaceStatus.ACTIVA}


def test_unverified_after_three_runs_and_back():
    stored, _ = run([], [race()], D0)
    for week in (1, 2):
        stored, rep = run(stored, [], D0 + timedelta(7 * week))
        assert stored[0].race.estado == RaceStatus.ACTIVA
    stored, rep = run(stored, [], D0 + timedelta(21))
    assert stored[0].race.estado == RaceStatus.NO_VERIFICADA
    assert [c.kind for c in rep.changes] == ["no_verificada"]
    stored, rep = run(stored, [race()], D0 + timedelta(28))
    assert stored[0].race.estado == RaceStatus.ACTIVA and stored[0].misses == 0
    assert [c.kind for c in rep.changes] == ["reaparece"]


def test_failed_source_or_same_day_rerun_do_not_count_as_absence():
    stored, _ = run([], [race()], D0)
    for week in (1, 2, 3):
        stored, _ = run(stored, [], D0 + timedelta(7 * week), ok=("sportmaniacs",))
    assert stored[0].misses == 0
    stored, _ = run(stored, [], D0 + timedelta(28), count_misses=False)
    assert stored[0].misses == 0


def test_past_races_become_celebrated_and_are_never_deleted():
    stored, _ = run([], [race(day=date(2026, 12, 27))], D0)
    stored, _ = run(stored, [], date(2026, 12, 28))
    assert len(stored) == 1 and stored[0].race.estado == RaceStatus.CELEBRADA


def test_registration_opening_is_reported():
    stored, _ = run([], [race()], D0)
    stored, rep = run(stored, [race(inscripcion_estado=RegistrationStatus.ABIERTA)], D0 + timedelta(7))
    assert [c.kind for c in rep.changes] == ["inscripcion_abierta"]


def test_colliding_ids_get_suffix():
    a = race(url="https://x/1")
    b = race(name="Trail Mar de Ontígola", url="https://x/2", day=date(2027, 9, 1))
    stored, _ = run([], [a, b], D0)
    assert sorted(s.race.race_id for s in stored) == ["villa-aranjuez-2027-aranjuez", "villa-aranjuez-2027-aranjuez-2"]


def test_is_new_window():
    r = race(seen=D0)
    assert is_new(r, D0) and is_new(r, D0 + timedelta(6))
    assert not is_new(r, D0 + timedelta(7))


@pytest.fixture
def published(tmp_path):
    races = [
        StoredRace(race()),
        StoredRace(race(name="Pasada", url="https://p", day=date(2026, 12, 1), estado=RaceStatus.CELEBRADA)),
        StoredRace(race(name="Vieja", url="https://v", seen=D0 - timedelta(30), day=date(2027, 2, 1),
                        url_oficial="https://oficial.example")),
    ]
    master = tmp_path / "races.csv"
    write_master(master, races, D0)
    return tmp_path, master, races


def test_json_export_has_only_upcoming_races(published):
    tmp, _, races = published
    n = write_json(tmp / "races.json", races, D0)
    data = json.loads((tmp / "races.json").read_text(encoding="utf-8"))
    assert n == data["total"] == 2
    assert [c["nombre"] for c in data["carreras"]] == ["Vieja", "Carrera Popular Villa de Aranjuez"]
    assert data["nuevas"] == 1
    assert data["carreras"][1]["es_nueva"] is True


def test_excel_export(published):
    tmp, master, races = published
    write_excel(tmp / "races.xlsx", master, races, D0)
    wb = load_workbook(tmp / "races.xlsx")
    assert wb.sheetnames == ["Próximas", "Dato maestro"]
    ws = wb["Próximas"]
    assert ws.max_row == 3
    assert ws["A3"].value == "NUEVA" and ws["A2"].value is None
    assert ws["R2"].hyperlink.target == "https://oficial.example"
    assert ws["I1"].value == "Provincia"
    assert wb["Dato maestro"].max_row == 4


def test_month_only_race_round_trip_past_and_day_announced(tmp_path):
    month = race(day=date(2027, 3, 1), fecha_precision="mes", fecha_confirmada=False)
    path = tmp_path / "races.csv"
    write_master(path, [StoredRace(month, 0)], D0)
    assert read_master(path)[0].race.fecha_precision == "mes"
    # Sigue siendo futura hasta que acaba el mes.
    stored, _ = run([], [month], date(2027, 3, 20))
    assert stored[0].race.estado != RaceStatus.CELEBRADA
    # Cuando la fuente publica el día se avisa como «fecha_concretada».
    stored, _ = run([], [month], D0)
    day = race(day=date(2027, 3, 14))
    stored, rep = run(stored, [day], D0 + timedelta(days=7))
    assert [c.kind for c in rep.changes] == ["fecha_concretada"]
    assert stored[0].race.fecha_precision == "dia"


def test_rows_that_arrive_merged_retire_the_spare_one():
    a = race(name="IX VILLARETRAIL", day=date(2027, 2, 21), url="https://youevent/9044", race_id="ix-villaretrail")
    b = race(name="Villaretrail", day=date(2027, 4, 18), url="https://running.life/villaretrail",
             race_id="villaretrail", fecha_confirmada=False)
    stored, _ = run([], [a, b], D0, ok=("youevent", "running_life"))
    assert len(stored) == 2
    merged = a.model_copy(update={"urls_fuente": ["https://youevent/9044", "https://running.life/villaretrail"],
                                  "fuentes": ["youevent", "running_life"]})
    stored, rep = run(stored, [merged], D0 + timedelta(days=7), ok=("youevent", "running_life"))
    states = sorted((s.race.race_id, s.race.estado) for s in stored)
    assert states == [("ix-villaretrail", RaceStatus.ACTIVA), ("villaretrail", RaceStatus.EXCLUIDA)]
    spare = next(s.race for s in stored if s.race.race_id == "villaretrail")
    assert "duplicado: fusionada con ix-villaretrail" in spare.notas
    assert [c.kind for c in rep.changes] == ["fusionada"]
    # La semana siguiente la carrera sigue reconociéndose en la fila buena.
    stored, rep = run(stored, [merged], D0 + timedelta(days=14), ok=("youevent", "running_life"))
    assert sorted((s.race.race_id, s.race.estado) for s in stored) == states and rep.new == 0
    # Si deja de fusionarse y la carrera vuelve a llegar sola, la fila se reactiva.
    b_again = b.model_copy(update={"fecha_inicio": date(2027, 4, 18)})
    stored, _ = run(stored, [a, b_again], D0 + timedelta(days=21), ok=("youevent", "running_life"))
    back = next(s.race for s in stored if s.race.race_id == "villaretrail")
    assert back.estado == RaceStatus.ACTIVA and "duplicado" not in (back.notas or "")


def test_other_sports_already_stored_are_excluded_not_deleted():
    stored = [StoredRace(race("Duatló Ciutat de Badalona"), 0), StoredRace(race(race_id="otra", url="https://x/otra"), 0)]
    stored, report = run(stored, [], D0 + timedelta(days=7))
    assert [s.race.estado for s in stored] == [RaceStatus.EXCLUIDA, RaceStatus.ACTIVA]
    assert stored[0].race.notas == "no es una carrera a pie"
