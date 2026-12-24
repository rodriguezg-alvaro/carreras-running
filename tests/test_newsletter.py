import json
from datetime import date

import pytest

from carreras import newsletter
from carreras.models import Race
from carreras.newsletter import (
    NewsletterError, build_newsletter, create_email, new_races, payload, race_updates, week_races,
)


def race(race_id, nombre, fecha, region_id="comunidad-de-madrid", **kw):
    base = dict(
        race_id=race_id, nombre=nombre, fecha_inicio=fecha, municipio="Aranjuez", provincia="Madrid",
        region_id=region_id, pais="ES", distancias_km=[10.0, 21.0975],
        primera_vez_visto=date(2026, 12, 21), ultima_vez_visto=date(2026, 12, 21),
    )
    base.update(kw)
    return Race(**base)


RACES = [
    race("a", "10K Aranjuez", date(2027, 2, 14), precio_min=12.0, precio_max=15.0, tipo="asfalto",
         url_inscripcion="https://inscripcion.example/a"),
    race("b", "Trail *Rascafría* [B]", date(2027, 1, 10), tipo="trail"),
    race("c", "Cancelada", date(2027, 1, 12), estado="cancelada"),
    race("d", "Cursa de Sitges", date(2027, 1, 11), region_id="provincia-de-barcelona"),
    race("e", "Vieja", date(2027, 1, 20)),
]
CHANGES = [
    {"race_id": "a", "kind": "nueva"},
    {"race_id": "b", "kind": "nueva"},
    {"race_id": "c", "kind": "nueva"},
    {"race_id": "d", "kind": "nueva"},
    {"race_id": "e", "kind": "fecha_cambiada"},
]


def test_new_races_only_active_new_of_region_sorted():
    got = new_races(CHANGES, RACES, "comunidad-de-madrid")
    assert [r.race_id for r in got] == ["b", "a"]


def test_build_newsletter_content():
    races = new_races(CHANGES, RACES, "comunidad-de-madrid")
    nl = build_newsletter(date(2026, 12, 21), races, "comunidad-de-madrid", "Comunidad de Madrid",
                          site_url="https://x.github.io/carreras-running/")
    assert nl.subject == "2 carreras nuevas en Comunidad de Madrid · semana 52 (21-27 dic)"
    assert nl.slug == "comunidad-de-madrid-2026-s52"
    # HTML para Buttondown, sin frontmatter (lo rechaza)
    assert nl.body.startswith(newsletter.EDITOR_MODE)
    # De la más cercana a la más lejana
    assert nl.body.index("Rascafr") < nl.body.index("10K Aranjuez")
    assert 'href="https://inscripcion.example/a"' in nl.body
    assert "12–15€" in nl.body
    # Los nombres de terceros se escapan
    assert "Trail *Rascafría* [B]" in nl.body and "<B>" not in nl.body
    assert "https://x.github.io/carreras-running/" in nl.body
    assert "No hay carreras con fecha" in nl.body  # sección de la semana vacía
    assert "Atento a estas" not in nl.body          # sin avisos, sin sección


def test_singular_and_truncation():
    one = build_newsletter(date(2026, 12, 21), RACES[:1], "comunidad-de-madrid", "Comunidad de Madrid")
    assert one.subject.startswith("1 carrera nueva en")
    many = [race(str(i), f"Carrera {i}", date(2027, 3, 1 + i)) for i in range(12)]
    nl = build_newsletter(date(2026, 12, 21), many, "comunidad-de-madrid", "Comunidad de Madrid")
    assert nl.total == 12
    assert "… y 2 más" in nl.body
    assert "Carrera 9<" in nl.body and "Carrera 10<" not in nl.body


def test_week_races_and_new_badge():
    run = date(2026, 12, 21)
    races = [
        race("w1", "San Silvestre", date(2026, 12, 27), hora_salida="12:00"),
        race("w2", "Legua", date(2026, 12, 22)),
        race("w3", "Fuera", date(2026, 12, 28)),
        race("w4", "Solo mes", date(2026, 12, 23), fecha_precision="mes"),
        race("w5", "Otra región", date(2026, 12, 23), region_id="provincia-de-sevilla"),
    ]
    week = week_races(races, "comunidad-de-madrid", run)
    assert [r.race_id for r in week] == ["w2", "w1"]
    nl = build_newsletter(run, [races[1]], "comunidad-de-madrid", "Comunidad de Madrid", week=week)
    assert nl.week_total == 2
    assert "del lun 21 dic al dom 27 dic" in nl.body
    assert nl.body.count(">Nueva<") == 1


def test_no_new_races_but_week_still_builds():
    run = date(2026, 12, 21)
    week = [race("w1", "San Silvestre", date(2026, 12, 27))]
    nl = build_newsletter(run, [], "comunidad-de-madrid", "Comunidad de Madrid", week=week)
    assert nl.subject == "Carreras de esta semana en Comunidad de Madrid · semana 52 (21-27 dic)"
    assert not nl.empty
    assert build_newsletter(run, [], "comunidad-de-madrid", "Comunidad de Madrid").empty


def test_race_updates_only_future_region_and_not_new():
    run = date(2026, 12, 21)
    races = [
        race("u1", "Abre", date(2027, 1, 10)),
        race("u2", "Cambia", date(2027, 2, 1)),
        race("u3", "Pasada", date(2026, 12, 1)),
        race("u4", "Nueva", date(2027, 1, 5)),
        race("u5", "Cancelada", date(2027, 3, 1), estado="cancelada"),
        race("u6", "Sevilla", date(2027, 1, 5), region_id="provincia-de-sevilla"),
    ]
    changes = [
        {"race_id": "u2", "nombre": "Cambia", "kind": "fecha_cambiada", "detail": "2027-01-25 → 2027-02-01"},
        {"race_id": "u1", "nombre": "Abre", "kind": "inscripcion_abierta"},
        {"race_id": "u3", "nombre": "Pasada", "kind": "inscripcion_abierta"},
        {"race_id": "u4", "nombre": "Nueva", "kind": "inscripcion_abierta"},
        {"race_id": "u5", "nombre": "Cancelada", "kind": "cancelada"},
        {"race_id": "u6", "nombre": "Sevilla", "kind": "cancelada"},
        {"race_id": "u1", "nombre": "Abre", "kind": "no_verificada"},  # solo para el propietario
    ]
    ups = race_updates(changes, races, "comunidad-de-madrid", run, skip={"u4"})
    assert [(u["race"].race_id, u["kind"]) for u in ups] == [
        ("u5", "cancelada"), ("u2", "fecha_cambiada"), ("u1", "inscripcion_abierta")]
    nl = build_newsletter(run, [], "comunidad-de-madrid", "Comunidad de Madrid", updates=ups)
    assert "Atento a estas" in nl.body and "lun 25 ene 2027 → lun 1 feb 2027" in nl.body
    assert nl.subject == "Novedades de carreras en Comunidad de Madrid · semana 52 (21-27 dic)"


def test_payload_filters_by_region_and_checks_status():
    nl = build_newsletter(date(2026, 12, 21), RACES[:1], "provincia-de-sevilla", "Provincia de Sevilla")
    p = payload(nl, "draft")
    assert p["status"] == "draft"
    assert p["filters"]["filters"] == [
        {"field": "subscriber.metadata.region", "operator": "equals", "value": "provincia-de-sevilla"}
    ]
    with pytest.raises(NewsletterError):
        payload(nl, "sent")


class FakeResponse:
    def __init__(self, status, body):
        self.status_code, self._body, self.text = status, body, json.dumps(body)

    def json(self):
        return self._body


class FakeSession:
    def __init__(self, resp):
        self.resp, self.calls = resp, []

    def post(self, url, **kw):
        self.calls.append((url, kw))
        return self.resp


def test_create_email_sends_auth_and_version():
    nl = build_newsletter(date(2026, 12, 21), RACES[:1], "comunidad-de-madrid", "Comunidad de Madrid")
    s = FakeSession(FakeResponse(201, {"id": "em_1"}))
    assert create_email(nl, "secreta", "draft", session=s) == {"id": "em_1"}
    url, kw = s.calls[0]
    assert url == "https://api.buttondown.com/v1/emails"
    assert kw["headers"]["Authorization"] == "Token secreta"
    assert kw["headers"]["X-API-Version"] == newsletter.API_VERSION
    assert kw["json"]["slug"] == nl.slug


def test_create_email_error_does_not_leak_key():
    nl = build_newsletter(date(2026, 12, 21), RACES[:1], "comunidad-de-madrid", "Comunidad de Madrid")
    s = FakeSession(FakeResponse(400, {"code": "slug_already_exists"}))
    with pytest.raises(NewsletterError) as exc:
        create_email(nl, "secreta", "draft", session=s)
    assert "400" in str(exc.value) and "secreta" not in str(exc.value)


def test_main_without_new_races_does_not_call_api(tmp_path, monkeypatch, capsys):
    (tmp_path / "runs.json").write_text(json.dumps([
        {"fecha": "2026-12-21", "region_id": "comunidad-de-madrid", "cambios": []}
    ]), encoding="utf-8")
    monkeypatch.setattr(newsletter, "read_master", lambda path: [])
    monkeypatch.setattr(newsletter, "create_email", lambda *a, **k: pytest.fail("no debería llamar a la API"))
    monkeypatch.delenv("BUTTONDOWN_API_KEY", raising=False)
    assert newsletter.main(["--region", "comunidad-de-madrid", "--data-dir", str(tmp_path)]) == 0
    assert "no se crea newsletter" in capsys.readouterr().out


def test_subject_dates_cross_month():
    nl = build_newsletter(date(2026, 12, 28), [], "comunidad-de-madrid", "Comunidad de Madrid")
    assert nl.subject == "Novedades de carreras en Comunidad de Madrid · semana 53 (28 dic - 3 ene)"
    assert "Semana 53 · 28 dic - 3 ene" in nl.body


def test_week_limit_prefers_popular_distances():
    run = date(2026, 12, 21)
    # 11 carreras: las 3 primeras con distancias raras (6 km), el resto de 10K
    week = [race(f"r{i}", f"Rara {i}", date(2026, 12, 22), distancias_km=[6.0]) for i in range(3)]
    week += [race(f"k{i}", f"Diez {i}", date(2026, 12, 23), distancias_km=[10.0]) for i in range(8)]
    nl = build_newsletter(run, [], "comunidad-de-madrid", "Comunidad de Madrid", week=week)
    assert nl.week_total == 11
    assert nl.body.count("Diez ") == 8 and nl.body.count("Rara ") == 2
    # Siguen en orden de fecha y se explica el recorte
    assert nl.body.index("Rara ") < nl.body.index("Diez ")
    assert "… y 1 más en la web" in nl.body and "Primero salen las de 5K, 10K, media y maratón" in nl.body


def test_updates_limit_keeps_most_important():
    run = date(2026, 12, 21)
    races = [race(f"i{i}", f"Abre {i}", date(2027, 1, 10 + i)) for i in range(9)]
    races += [race(f"c{i}", f"Cancelada {i}", date(2027, 2, 1 + i), estado="cancelada") for i in range(3)]
    changes = [{"race_id": r.race_id, "nombre": r.nombre,
                "kind": "cancelada" if r.race_id.startswith("c") else "inscripcion_abierta"} for r in races]
    ups = race_updates(changes, races, "comunidad-de-madrid", run)
    nl = build_newsletter(run, [], "comunidad-de-madrid", "Comunidad de Madrid", updates=ups)
    assert nl.updates_total == 12
    assert nl.body.count("Cancelada ") == 3 and nl.body.count("Abre ") == 7
    assert "(7 de 9)" in nl.body and "(3)" in nl.body
    assert "… y 2 más en la web" in nl.body


def test_new_races_limit():
    many = [race(str(i), f"Carrera {i}", date(2027, 3, 1 + i)) for i in range(14)]
    nl = build_newsletter(date(2026, 12, 21), many, "comunidad-de-madrid", "Comunidad de Madrid")
    assert sum(f"Carrera {i}<" in nl.body for i in range(14)) == 10
    assert "… y 4 más en la web" in nl.body


def test_about_to_send_confirms_sending():
    nl = build_newsletter(date(2026, 12, 21), RACES[:1], "comunidad-de-madrid", "Comunidad de Madrid")
    s = FakeSession(FakeResponse(201, {"id": "em_2"}))
    create_email(nl, "secreta", "about_to_send", session=s)
    _, kw = s.calls[0]
    assert kw["headers"]["X-Buttondown-Live-Dangerously"] == "true"
    assert kw["json"]["status"] == "about_to_send"
    # Los borradores no llevan la confirmación
    s = FakeSession(FakeResponse(201, {"id": "em_3"}))
    create_email(nl, "secreta", "draft", session=s)
    assert "X-Buttondown-Live-Dangerously" not in s.calls[0][1]["headers"]
