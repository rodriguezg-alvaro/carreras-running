import json
from datetime import date

import pytest

from carreras import notify
from carreras.models import Race, RaceStatus
from carreras.notify import Email, NotifyError, SmtpSettings, build_email, last_run, week_changes


def race(race_id, nombre, fecha, **kw):
    base = dict(
        race_id=race_id, nombre=nombre, fecha_inicio=fecha, municipio="Aranjuez", provincia="Madrid",
        region_id="comunidad-de-madrid", pais="ES", distancias_km=[10.0, 21.0975],
        primera_vez_visto=date(2026, 12, 21), ultima_vez_visto=date(2026, 12, 21),
    )
    base.update(kw)
    return Race(**base)


RUN = {
    "fecha": "2026-12-21",
    "region_id": "comunidad-de-madrid",
    "fuentes": {
        "running_life": {"estado": "ok", "carreras": 385, "error": None},
        "ahotu": {"estado": "error", "carreras": 0, "error": "BlockedBySite: 403 en https://x"},
        "correrjuntos": {"estado": "sin_adaptador", "carreras": 0, "error": None},
    },
    "tras_deduplicar": 3, "publicadas": 3, "total_maestro": 4,
    "cambios": [
        {"race_id": "b", "nombre": "Media <Aranjuez>", "kind": "nueva", "detail": ""},
        {"race_id": "a", "nombre": "10K Aranjuez", "kind": "nueva", "detail": ""},
        {"race_id": "c", "nombre": "Trail Rascafría", "kind": "fecha_cambiada", "detail": "2027-01-10 → 2027-01-17"},
        {"race_id": "d", "nombre": "Cross Viejo", "kind": "no_verificada", "detail": ""},
    ],
}
RACES = [
    race("a", "10K Aranjuez", date(2027, 1, 10), precio_min=12.0, precio_max=15.0,
         url_inscripcion="https://inscripcion.example/a"),
    race("b", "Media <Aranjuez>", date(2027, 1, 3), fecha_confirmada=False, urls_fuente=["https://running.life/b"]),
    race("c", "Trail Rascafría", date(2027, 1, 17)),
    race("d", "Cross Viejo", date(2027, 2, 1), estado=RaceStatus.NO_VERIFICADA),
]


def test_subject_and_order():
    email = build_email(RUN, RACES, "Comunidad de Madrid", "https://site.example/")
    assert email.subject == "Update Comunidad de Madrid - Semana 51 (15-21 dic)"
    # ordenadas por fecha: la media (3 ene) antes que el 10K (10 ene)
    assert email.text.index("Media <Aranjuez>") < email.text.index("10K Aranjuez")
    assert "dom 3 ene 2027 (prevista)" in email.text
    assert "10 km, media" in email.text
    assert "12–15€" in email.text
    assert "https://inscripcion.example/a" in email.text
    assert "Fecha cambiada (1)\n- Trail Rascafría (dom 10 ene 2027 → dom 17 ene 2027)" in email.text
    assert "Ya no aparecen en las fuentes (1)" in email.text
    assert "ahotu: ⛔ bloqueada" in email.text
    assert "running_life: ✅ ok · 385 carreras" in email.text
    assert "Web y Excel: https://site.example/" in email.text


def test_html_escapes_names():
    email = build_email(RUN, RACES, "Comunidad de Madrid")
    assert "Media &lt;Aranjuez&gt;" in email.html
    assert "<Aranjuez>" not in email.html
    assert 'href="https://inscripcion.example/a"' in email.html


def test_singular_and_empty_week():
    run = {**RUN, "cambios": [RUN["cambios"][1]]}
    assert build_email(run, RACES, "Comunidad de Madrid").text.count("\n- ") >= 1
    empty = build_email({**RUN, "cambios": []}, RACES, "Comunidad de Madrid")
    assert "0 nuevas" in empty.text
    assert "Esta semana no hay carreras nuevas." in empty.text
    assert "Sin cambios relevantes." in empty.text


def test_truncates_long_lists():
    email = build_email(RUN, RACES, "Comunidad de Madrid", "https://site.example/", max_new=1)
    assert "CARRERAS NUEVAS (2)" in email.text
    assert "… y 1 más en https://site.example/" in email.text
    assert "10K Aranjuez —" not in email.text


def test_last_run_picks_region(tmp_path):
    path = tmp_path / "runs.json"
    path.write_text(json.dumps([RUN, {**RUN, "region_id": "otra"}, {**RUN, "fecha": "2026-12-28"}]))
    assert last_run(path, "comunidad-de-madrid")["fecha"] == "2026-12-28"
    with pytest.raises(NotifyError):
        last_run(path, "no-existe")
    with pytest.raises(NotifyError):
        last_run(tmp_path / "nada.json", "comunidad-de-madrid")


def test_settings_from_env():
    with pytest.raises(NotifyError, match="SMTP_PASSWORD, NOTIFY_EMAIL"):
        SmtpSettings.from_env({"SMTP_USER": "yo@example.com"})
    s = SmtpSettings.from_env({"SMTP_USER": "yo@example.com", "SMTP_PASSWORD": "x", "NOTIFY_EMAIL": "a@example.com"})
    assert (s.host, s.port, s.sender) == ("smtp.gmail.com", 465, "yo@example.com")


class FakeSMTP:
    sent = []

    def __init__(self, host, port, **kw):
        self.host, self.port, self.calls = host, port, []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, context=None):
        self.calls.append("starttls")

    def login(self, user, password):
        self.calls.append(("login", user))

    def send_message(self, msg):
        FakeSMTP.sent.append((self, msg))


@pytest.mark.parametrize("port,cls_name,tls", [(465, "SMTP_SSL", False), (587, "SMTP", True)])
def test_send(monkeypatch, port, cls_name, tls):
    FakeSMTP.sent = []
    monkeypatch.setattr(notify.smtplib, cls_name, FakeSMTP)
    settings = SmtpSettings("smtp.example", port, "user", "pw", "from@example.com", "to@example.com")
    notify.send(Email("Asunto ñ", "texto", "<p>html</p>"), settings)
    smtp, msg = FakeSMTP.sent[0]
    assert ("starttls" in smtp.calls) is tls
    assert ("login", "user") in smtp.calls
    assert msg["To"] == "to@example.com" and msg["Subject"] == "Asunto ñ"
    assert msg.get_body(("html",)).get_content().strip() == "<p>html</p>"


def test_cli_dry_run_and_stale(tmp_path, monkeypatch):
    from carreras.store import StoredRace, write_master

    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)  # sin repositorio: no hay apartado de costes

    data = tmp_path / "data"
    data.mkdir()
    (data / "runs.json").write_text(json.dumps([RUN]))
    write_master(data / "races.csv", [StoredRace(r) for r in RACES], date(2026, 12, 21))
    preview = tmp_path / "preview"
    args = ["--region", "comunidad-de-madrid", "--data-dir", str(data), "--preview-dir", str(preview)]
    assert notify.main(args + ["--dry-run"]) == 0
    assert (preview / "email.txt").read_text().startswith("Asunto: Update Comunidad de Madrid - Semana 51 (15-21 dic)")
    assert notify.main(args + ["--dry-run", "--require-date", "2026-12-28"]) == 1
    # sin secretos no envía y falla de forma controlada
    for k in ("SMTP_USER", "SMTP_PASSWORD", "NOTIFY_EMAIL"):
        monkeypatch.delenv(k, raising=False)
    assert notify.main(args) == 1


def test_month_only_race_line():
    line = notify.race_line(race("m", "Cross de Sanse", date(2027, 2, 1), fecha_precision="mes",
                                 fecha_confirmada=False))
    assert line["fecha"] == "febrero 2027 (sin día)"


def test_region_site_url():
    from carreras.notify import region_site_url

    assert region_site_url(None, "provincia-de-barcelona") is None
    assert region_site_url("https://x.github.io/carreras-running/", "provincia-de-barcelona") == (
        "https://x.github.io/carreras-running/?region=provincia-de-barcelona"
    )


def test_upcoming_section_lists_this_week():
    soon = race("s", "San Silvestre Aranjuez", date(2026, 12, 24), hora_salida="18:00")
    later = race("l", "Lejana", date(2027, 3, 1))
    email = build_email(RUN, [*RACES, soon, later], "Comunidad de Madrid")
    upcoming = email.text.split("== PRÓXIMOS 7 DÍAS (1) ==")[1].split("== FUENTES")[0]
    assert "San Silvestre Aranjuez" in upcoming and "jue 24 dic 2026 18:00" in upcoming
    assert "Lejana" not in upcoming
    assert "San Silvestre Aranjuez" in email.html


def test_new_races_grouped_by_month_and_excluded_hidden():
    excluded = race("x", "No es de aquí", date(2027, 1, 5), estado=RaceStatus.EXCLUIDA)
    run = {**RUN, "cambios": [*RUN["cambios"], {"race_id": "x", "nombre": "No es de aquí", "kind": "nueva"}]}
    email = build_email(run, [*RACES, excluded], "Comunidad de Madrid")
    assert "== CARRERAS NUEVAS (2) ==" in email.text
    assert "\nENERO 2027\n" in email.text
    assert "No es de aquí" not in email.text


def test_merged_change_shows_target_name():
    run = {**RUN, "cambios": [{"race_id": "zz", "nombre": "10K Aranjuez bis", "kind": "fusionada", "detail": "a"}]}
    email = build_email(run, RACES, "Comunidad de Madrid")
    assert "- 10K Aranjuez bis (con «10K Aranjuez»)" in email.text


def test_week_changes_only_takes_runs_not_yet_emailed():
    m = "comunidad-de-madrid"
    runs = [
        # 19/12, a mano y con email: la carga inicial, ya enviada
        {"fecha": "2026-12-19", "region_id": m, "cambios": [{"race_id": "vallecana", "kind": "nueva"}]},
        {"fecha": "2026-12-19", "region_id": m, "email": True, "cambios": [{"race_id": "b", "kind": "nueva"}]},
        # sin email: sus novedades pasan al siguiente
        {"fecha": "2026-12-20", "region_id": m, "email": False,
         "cambios": [{"race_id": "a", "kind": "nueva"}, {"race_id": "c", "kind": "fecha_cambiada", "detail": "1"}]},
        {"fecha": "2026-12-20", "region_id": "otra", "cambios": [{"race_id": "o", "kind": "nueva"}]},
        {"fecha": "2026-12-21", "region_id": m, "cambios": [{"race_id": "c", "kind": "fecha_cambiada", "detail": "2"}]},
    ]
    got = week_changes(runs, m)
    assert [(c["race_id"], c.get("detail")) for c in got] == [("a", None), ("c", "2")]


def test_week_changes_does_not_repeat_races_of_previous_email():
    m = "comunidad-de-madrid"
    runs = [
        {"fecha": "2026-12-19", "region_id": m, "cambios": [{"race_id": "vallecana", "kind": "nueva"}]},
        {"fecha": "2026-12-21", "region_id": m, "email": True, "cambios": [{"race_id": "x", "kind": "nueva"}]},
    ]
    assert [c["race_id"] for c in week_changes(runs, m)] == ["x"]


def test_subject_uses_iso_week():
    from carreras.notify import make_subject
    # lunes 21: cubre del martes 15 al lunes 21, semana 51
    assert make_subject("Comunidad de Madrid", date(2026, 12, 21)) == "Update Comunidad de Madrid - Semana 51 (15-21 dic)"
    assert make_subject("Comunidad de Madrid", date(2026, 12, 24)) == "Update Comunidad de Madrid - Semana 52 (18-24 dic)"
    # cambio de mes y de año
    assert make_subject("Provincia de Sevilla", date(2027, 1, 4)) == "Update Provincia de Sevilla - Semana 53 (29 dic - 4 ene)"
    assert make_subject("Provincia de Sevilla", date(2027, 1, 11)) == "Update Provincia de Sevilla - Semana 1 (5-11 ene)"


def test_costs_section():
    from datetime import datetime, timezone
    from carreras.costs import CostReport, RunCost

    t = datetime(2026, 12, 21, 5, 0, tzinfo=timezone.utc)
    report = CostReport(
        recent=[RunCost(9, t, "comunidad-de-madrid", "schedule", None, 400, 8, 0.048, in_progress=True),
                RunCost(8, t, None, "workflow_dispatch", "success", 900, 17, 0.102)],
        runs_count=10, total_cost=1.2, total_minutes=200, since=t, usd_per_minute=0.006, public_repo=True,
    )
    email = build_email(RUN, RACES, "Comunidad de Madrid", costs=report)
    assert "== SOLO PARA TI · COSTE DE LAS EJECUCIONES ==" in email.text
    assert "comunidad-de-madrid (programada) · 6 min 40 s (en curso) · 8 min · 0,048 USD" in email.text
    assert "— (manual) · 15 min 00 s · 17 min · 0,10 USD" in email.text
    assert "Media de todo el periodo (10 ejecuciones desde el 21/12/2026): 0,12 USD por ejecución (20,0 min)" in email.text
    assert "coste real es 0" in email.text
    from dataclasses import replace
    eur = build_email(RUN, RACES, "Comunidad de Madrid",
                      costs=replace(report, currency="EUR", usd_per_eur=1.0704, fx_date="2026-12-18"))
    assert "0,12 € por ejecución" in eur.text
    assert "cambio del BCE del 18/12/2026 (1 € = 1,0704 USD)" in eur.text
    assert "Solo para ti" in email.html and "Media por ejecución" in email.html
    assert email.text.index("== FUENTES ==") < email.text.index("SOLO PARA TI")
    assert "SOLO PARA TI" not in build_email(RUN, RACES, "Comunidad de Madrid").text


def test_sources_block_html():
    email = build_email(RUN, RACES, "Comunidad de Madrid")
    assert "📡 Fuentes" in email.html
    assert "1/2 · 1 con problemas" in email.html          # sin_adaptador no cuenta
    assert "running.life" in email.html and "Agregador" in email.html   # nombre y tipo del adaptador
    assert "Bloqueada" in email.html and "BlockedBySite: 403" in email.html
    assert ">385<" in email.html


def test_limits_new_changes_and_upcoming():
    from datetime import timedelta

    news = [race(f"n{i}", f"Nueva {i:02d}", date(2027, 3, 1) + timedelta(days=i)) for i in range(14)]
    # 14 inscripciones abiertas y 1 cancelada: la cancelada tiene prioridad aunque vaya después
    chg = [{"race_id": f"n{i}", "nombre": f"Nueva {i:02d}", "kind": "inscripcion_abierta", "detail": ""}
           for i in range(14)]
    chg.append({"race_id": "c", "nombre": "Trail Rascafría", "kind": "cancelada", "detail": ""})
    chg += [{"race_id": r.race_id, "nombre": r.nombre, "kind": "nueva"} for r in news]
    # 12 carreras esta semana: solo 3 con distancias relevantes, y van al final del día
    week = [race(f"w{i}", f"Semana {i:02d}", date(2026, 12, 22), distancias_km=[7.0], hora_salida=f"0{i % 10}:00")
            for i in range(9)]
    week += [race("r5", "Relevante 5K", date(2026, 12, 26), distancias_km=[5.5]),
             race("r10", "Relevante 10K", date(2026, 12, 27), distancias_km=[10.4]),
             race("rm", "Relevante media", date(2026, 12, 27), distancias_km=[21.0975])]
    email = build_email({**RUN, "cambios": chg}, [*RACES, *news, *week], "Comunidad de Madrid")
    text = email.text

    new_part = text.split("== CARRERAS NUEVAS (14) ==")[1].split("== CAMBIOS")[0]
    assert new_part.count("\n- Nueva") == 10 and "Nueva 09" in new_part and "Nueva 10" not in new_part
    assert "… y 4 más en la web" in new_part

    chg_part = text.split("== CAMBIOS (15) ==")[1].split("== PRÓXIMOS")[0]
    assert chg_part.index("Canceladas (1)") < chg_part.index("Inscripción abierta (9 de 14)")
    assert chg_part.count("\n- ") == 10 and "… y 5 cambios más en la web" in chg_part

    up_part = text.split("== PRÓXIMOS 7 DÍAS (12) ==")[1].split("== FUENTES")[0]
    assert up_part.count("\n- ") == 10
    assert all(n in up_part for n in ("Relevante 5K", "Relevante 10K", "Relevante media"))
    assert "Semana 07" not in up_part and "Semana 06" in up_part   # caen las últimas no relevantes
    assert up_part.index("Semana 00") < up_part.index("Relevante 5K")  # y se muestran por fecha
    assert "… y 2 más en la web (primero salen las de 5K, 10K, media y maratón)" in up_part
    assert "9 de 14" in email.html and "5 cambios más en la web" in email.html
    assert "Primero salen las de 5K, 10K, media y maratón." in email.html  # sin pasar 5K a «5k»
