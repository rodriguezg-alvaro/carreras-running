import json
from datetime import date

import pytest

from carreras import newsletter
from carreras.models import Race
from carreras.newsletter import NewsletterError, build_newsletter, create_email, new_races, payload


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
    assert nl.subject == "2 carreras nuevas en Comunidad de Madrid · semana 52"
    assert nl.slug == "comunidad-de-madrid-2026-s52"
    assert nl.body.index("## Enero 2027") < nl.body.index("## Febrero 2027")
    assert "**[10K Aranjuez](https://inscripcion.example/a)**" in nl.body
    assert "12–15€" in nl.body and "montaña" in nl.body
    # Los nombres de terceros no rompen el Markdown
    assert r"Trail \*Rascafría\* \[B\]" in nl.body
    assert "[Ver todas las carreras de Comunidad de Madrid →](https://x.github.io/carreras-running/)" in nl.body
    assert not nl.body.startswith("---")  # Buttondown rechaza los cuerpos con frontmatter


def test_singular_and_truncation():
    one = build_newsletter(date(2026, 12, 21), RACES[:1], "comunidad-de-madrid", "Comunidad de Madrid")
    assert one.subject.startswith("1 carrera nueva en")
    many = [race(str(i), f"Carrera {i}", date(2027, 3, 1)) for i in range(5)]
    nl = build_newsletter(date(2026, 12, 21), many, "comunidad-de-madrid", "Comunidad de Madrid", max_races=3)
    assert "Y 2 más en la web." in nl.body
    assert nl.body.count("**Carrera") == 3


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
    assert "Sin carreras nuevas" in capsys.readouterr().out
