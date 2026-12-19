from datetime import date

from carreras.dedupe import dedupe, same_race
from carreras.models import Race, RaceType, RegistrationStatus

SEEN = date(2026, 12, 19)
PRIORITY = {"sportmaniacs": 1, "running_life": 2, "dorsal_pro": 2, "gotrail": 3}


def race(name, source, day=date(2026, 12, 31), municipio="Madrid", **kw) -> Race:
    data = dict(
        race_id=name, nombre=name, fecha_inicio=day, municipio=municipio, provincia="Madrid",
        region_id="r", pais="ES", fuentes=[source], urls_fuente=[f"https://{source}/{name}"],
        primera_vez_visto=SEEN, ultima_vez_visto=SEEN,
    )
    return Race(**(data | kw))


def prio(r: Race) -> int:
    return min(PRIORITY[s] for s in r.fuentes)


def test_same_race_rules():
    a = race("Nationale-Nederlanden San Silvestre Vallecana Popular 2026", "sportmaniacs")
    assert same_race(a, race("San Silvestre Vallecana", "running_life"))
    assert not same_race(a, race("San Silvestre Vicalvareña", "running_life"))  # 83 < 85
    assert not same_race(a, race("San Silvestre Vallecana", "running_life", municipio="Getafe"))
    assert same_race(a, race("San Silvestre Vallecana", "running_life", day=date(2027, 1, 1)))
    assert not same_race(a, race("San Silvestre Vallecana", "running_life", day=date(2027, 1, 2)))


def test_single_word_names_need_full_similarity():
    assert not same_race(race("Leganés", "a"), race("Carrera Solidaria de Leganés", "b"))


def test_merge_takes_fields_by_priority_and_unions_distances():
    sm = race("XLII CARRERA POPULAR - VILLA DE ARANJUEZ 2026", "sportmaniacs", municipio="Aranjuez",
              distancias_km=[10.0], categorias=["10K"], precio_min=12.0, precio_max=12.0,
              inscripcion_estado=RegistrationStatus.ABIERTA, url_inscripcion="https://sm/insc")
    rl = race("Carrera Popular Villa de Aranjuez", "running_life", municipio="Aranjuez",
              distancias_km=[5.0, 10.0], tipo=RaceType.ASFALTO, lat=40.0, lon=-3.6,
              url_oficial="https://oficial", fecha_confirmada=False)
    gt = race("Carrera Popular Villa de Aranjuez", "gotrail", municipio="Aranjuez", tipo=RaceType.TRAIL)
    (merged,) = dedupe([rl, gt, sm], prio)
    assert merged.fuentes == ["sportmaniacs", "running_life", "gotrail"]
    assert merged.nombre == "Carrera Popular Villa de Aranjuez"  # el de Sportmaniacs va en mayúsculas
    assert merged.distancias_km == [5.0, 10.0]
    assert merged.categorias == ["5K", "10K"]
    assert merged.precio_min == 12.0
    assert merged.inscripcion_estado == RegistrationStatus.ABIERTA
    assert merged.url_inscripcion == "https://sm/insc"
    assert merged.url_oficial == "https://oficial"
    assert (merged.lat, merged.lon) == (40.0, -3.6)
    assert merged.tipo == RaceType.ASFALTO  # Sportmaniacs no sabe; manda running.life
    assert merged.fecha_confirmada is True  # Sportmaniacs confirma la fecha que running.life daba como prevista
    assert len(merged.urls_fuente) == 3


def test_distinct_races_are_kept_and_sorted():
    out = dedupe([race("B", "running_life", day=date(2027, 2, 1)), race("A", "running_life")], prio)
    assert [r.nombre for r in out] == ["A", "B"]


def test_missing_distance_note_disappears_when_another_source_has_it():
    a = race("Carrera de Navidad", "sportmaniacs", notas="sin distancia: revisar")
    b = race("Carrera de Navidad", "running_life", distancias_km=[6.0])
    (merged,) = dedupe([a, b], prio)
    assert merged.distancias_km == [6.0]
    assert merged.notas is None


def test_brand_series_names_merge():
    from carreras.dedupe import same_race

    a = race("Zurich Rock'n'Roll Maratón Madrid", "correrjuntos", date(2027, 4, 25))
    b = race("Rock'n'Roll Running Series Madrid", "running_life", date(2027, 4, 25))
    assert same_race(a, b)


def test_month_only_matches_nearby_day_with_same_name():
    month = race("Las 2 Leguas de Leganés", "dorsal_pro", day=date(2027, 3, 1), municipio="Leganés",
                 fecha_precision="mes", fecha_confirmada=False)
    assert same_race(month, race("Las 2 Leguas de Leganés", "running_life", day=date(2027, 2, 28),
                                 municipio="Leganés"))
    assert same_race(month, race("Las 2 Leguas de Leganés", "running_life", day=date(2027, 3, 20),
                                 municipio="Leganés"))
    # Fuera del mes solo con el nombre casi idéntico, y nunca a más de 15 días.
    assert not same_race(month, race("Carrera Popular de Leganés Norte", "running_life",
                                     day=date(2027, 2, 27), municipio="Leganés"))
    assert not same_race(month, race("Las 2 Leguas de Leganés", "running_life", day=date(2027, 2, 1),
                                     municipio="Leganés"))


def test_expected_dates_allow_a_wider_margin_only_with_identical_names():
    expected = race("Iberika Trail Lozoyuela", "running_life", day=date(2027, 5, 30), fecha_confirmada=False)
    assert same_race(expected, race("Iberika Trail Lozoyuela", "dorsal_pro", day=date(2027, 5, 23)))
    confirmed = expected.model_copy(update={"fecha_confirmada": True})
    assert not same_race(confirmed, race("Iberika Trail Lozoyuela", "dorsal_pro", day=date(2027, 5, 23)))


def test_long_single_word_name_matches_inside_longer_name():
    a = race("Villaretrail", "running_life", day=date(2027, 4, 18))
    b = race("Villaretrail Homenaje al Atleta Antonio Cerezo", "dorsal_pro", day=date(2027, 4, 1),
             fecha_precision="mes", fecha_confirmada=False)
    assert same_race(a, b)
    assert not same_race(race("Cross", "running_life"), race("Cross de Navidad", "gotrail"))


def test_merge_prefers_confirmed_day_over_expected_and_month():
    month = race("Cross 3 Refugios", "dorsal_pro", day=date(2027, 11, 1), fecha_precision="mes",
                 fecha_confirmada=False, url_inscripcion="https://insc")
    expected = race("Cross 3 Refugios", "running_life", day=date(2027, 10, 31), fecha_confirmada=False)
    (merged,) = dedupe([month, expected], prio)
    assert (merged.fecha_inicio, merged.fecha_precision, merged.fecha_confirmada) == (date(2027, 10, 31), "dia", False)
    confirmed = race("Cross 3 Refugios", "sportmaniacs", day=date(2027, 11, 1))
    (merged,) = dedupe([month, expected, confirmed], prio)
    assert (merged.fecha_inicio, merged.fecha_confirmada) == (date(2027, 11, 1), True)


def test_union_distances_prefers_priority_source_figures():
    from carreras.dedupe import union_distances

    # Youevent (inscripción) mide 10,4 y 5,5; running.life redondea a 10 y 6.
    assert union_distances([[10.4, 5.5], [10.0, 6.0, 21.0975]]) == [5.5, 10.4, 21.0975]
    assert union_distances([[9.0, 22.0], [10.0, 25.0]]) == [9.0, 10.0, 22.0, 25.0]
