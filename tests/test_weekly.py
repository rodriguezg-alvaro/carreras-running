"""Planificación semanal: que ninguna región se quede sin ejecutar (carreras.weekly)."""

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from carreras import weekly
from carreras.config import load_regions
from carreras.weekly import TZ, NoGit, assess, build_summary, due, load_state, run_region, slot_offset, summary_due

ROOT = Path(__file__).resolve().parents[1]
REGIONS = load_regions(ROOT / "config/regions.yaml")
MONDAY = datetime(2026, 12, 28, tzinfo=TZ)


def at(day: int, clock: str) -> datetime:
    h, m = map(int, clock.split(":"))
    return MONDAY + timedelta(days=day, hours=h, minutes=m)


def new_state(now=MONDAY):
    return load_state(Path("no-existe.json"), now)


def done(region_ids, estado="ok", intentos=1):
    return {r: {"estado": estado, "intentos": intentos, "problemas": [], "carreras": 5, "nuevas": 1} for r in region_ids}


def test_slots_every_30_minutes_and_fixed_ones_kept():
    assert len(REGIONS) == 50
    offsets = sorted(slot_offset(r.slot) for r in REGIONS.values())
    assert offsets == [timedelta(minutes=30 * i) for i in range(50)]
    assert REGIONS["provincia-de-sevilla"].slot == "lunes 03:00"
    assert REGIONS["comunidad-de-madrid"].slot == "lunes 06:00"
    assert REGIONS["provincia-de-barcelona"].slot == "lunes 09:00"


def test_punctual_launches_run_one_region_each():
    state, order = new_state(), []
    for i in range(50):
        queue = due(state, REGIONS, MONDAY + timedelta(minutes=30 * i))
        assert len(queue) == 1
        order += queue
        state["regiones"].update(done(queue))
    assert set(order) == set(REGIONS)


def test_a_single_late_launch_recovers_everything():
    assert len(due(new_state(), REGIONS, at(0, "09:10"))) == 19
    assert set(due(new_state(), REGIONS, at(1, "05:00"))) == set(REGIONS)


def test_failures_are_retried_in_later_launches_up_to_the_limit():
    state = new_state()
    state["regiones"] = done(["navarra"], "fallida", 1) | done(["asturias"], "fallida", weekly.MAX_ATTEMPTS)
    queue = due(state, REGIONS, at(1, "05:00"))
    assert queue[-1] == "navarra" and "asturias" not in queue  # el reintento, detrás de las que no han salido
    assert "navarra" not in due(state, REGIONS, at(1, "05:00"), tried={"navarra"})


def test_week_starts_on_monday_in_spanish_time(tmp_path):
    # 23:30 UTC del domingo = 00:30 del lunes en España
    now = datetime.fromisoformat("2026-12-27T23:30:00+00:00")
    path = tmp_path / "weekly.json"
    path.write_text(json.dumps({"semana": "2026-12-21", "resumen_enviado": "x", "regiones": done(["navarra"])}))
    state = load_state(path, now)
    assert state["semana"] == "2026-12-28" and not state["regiones"]
    assert len(due(state, REGIONS, now)) == 2


def test_summary_once_when_all_finished_or_after_the_deadline():
    state = new_state()
    state["regiones"] = done(list(REGIONS)[:-1])
    assert not summary_due(state, REGIONS, at(1, "03:00"))
    assert summary_due(state, REGIONS, at(1, "12:00"))
    state["regiones"] = done(REGIONS)
    assert summary_due(state, REGIONS, at(1, "03:00"))
    state["resumen_enviado"] = "ya"
    assert not summary_due(state, REGIONS, at(1, "12:00"))


def test_summary_counts_good_bad_and_missing():
    state = new_state()
    ids = list(REGIONS)
    state["regiones"] = done(ids[:47]) | done([ids[47]], "avisos") | done([ids[48]], "fallida", 3)
    state["regiones"][ids[47]]["problemas"] = ["gotrail: <timeout>"]
    state["regiones"][ids[48]]["problemas"] = ["ha superado 45 minutos"]
    state["regiones"][ids[0]]["newsletter"] = "error"
    email = build_summary(state, REGIONS)
    assert "48 de 50 provincias han salido, 2 mal" in email.subject
    assert "Bien: 46 · Con avisos: 2 · Mal: 1 · Sin salir: 1" in email.text
    assert "gotrail: &lt;timeout&gt;" in email.html and "newsletter no se ha podido crear" in email.text
    assert all(r.name in email.text for r in REGIONS.values())


def _run(**sources):
    return {"region_id": "navarra", "nuevas": 1, "publicadas_region": 9,
            "fuentes": {k: {"estado": v[0], "carreras": v[1], "error": v[2]} for k, v in sources.items()}}


def test_assess_run():
    ok, bad = ("ok", 20, None), ("error", 0, "Timeout")
    assert assess(_run(a=ok, b=ok), None) == ("ok", [])
    assert assess(_run(a=ok, b=bad), None) == ("avisos", ["b: Timeout"])
    assert assess(_run(a=bad, b=bad), None)[0] == "fallida"
    status, problems = assess(_run(a=ok, b=("ok", 0, None)), _run(a=ok, b=ok))
    assert status == "avisos" and "0 carreras" in problems[0]
    assert assess(_run(a=ok, b=("ok", 0, None)), _run(a=ok, b=("ok", 3, None)))[0] == "ok"


@pytest.mark.parametrize("handled", [False, True])
def test_run_region_updates_state(tmp_path, handled):
    state, seen = new_state(), {}
    if handled:
        state["regiones"] = done(["navarra"])
        state["regiones"]["navarra"]["newsletter"] = "ok"

    def pipeline(region_id, data_dir, config, email):
        seen["email"] = email
        (data_dir / "runs.json").write_text(json.dumps([_run(a=("ok", 20, None))]))

    entry = run_region("navarra", state, tmp_path, Path("x"), lambda: MONDAY, NoGit(), pipeline=pipeline)
    assert entry["estado"] == "ok" and state["regiones"]["navarra"] is entry
    assert seen["email"] is (not handled)  # ya hubo newsletter: las novedades pasan a la siguiente
    assert entry.get("newsletter") == ("ok" if handled else None)


def test_run_region_without_data_is_a_failure(tmp_path):
    state = new_state()
    entry = run_region("navarra", state, tmp_path, Path("x"), lambda: MONDAY, NoGit(), pipeline=lambda *a: "roto")
    assert entry["estado"] == "fallida" and entry["problemas"] == ["roto"]
    assert "navarra" in due(state, REGIONS, at(1, "05:00"))


def test_newsletters_only_once(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(weekly.newsletter, "main", lambda argv: calls.append(argv[1]) or (argv[1] == "asturias"))
    state = new_state()
    state["regiones"] = done(["navarra", "asturias"]) | done(["cantabria"], "fallida")
    for _ in range(4):
        weekly.send_newsletters(state, REGIONS, tmp_path, Path("x"))
    assert calls == ["navarra", "asturias", "asturias"]
    assert state["regiones"]["asturias"]["newsletter"] == "error"


def test_every_region_can_be_launched_by_hand():
    workflow = (ROOT / ".github/workflows/weekly.yml").read_text(encoding="utf-8")
    options = re.search(r"options:\n((?: +- .+\n)+)", workflow).group(1)
    assert re.findall(r"- (\S+)", options) == ["pendientes", *REGIONS]
    assert workflow.count('timezone: "Europe/Madrid"') == workflow.count("- cron:") == 3


def test_week_with_few_launches_a_flaky_region_and_a_broken_one(tmp_path, monkeypatch):
    """Solo 7 de los 73 lanzamientos previstos: salen todas, se reintenta y hay un único resumen."""
    calls, sent, letters, fails = [], [], [], {"navarra": 1, "provincia-de-lugo": 99}

    def pipeline(region_id, data_dir, config, email):
        calls.append(region_id)
        if fails.get(region_id, 0) > 0:
            fails[region_id] -= 1
            return "error simulado"
        path = data_dir / "runs.json"
        runs = json.loads(path.read_text()) if path.exists() else []
        path.write_text(json.dumps([*runs, {**_run(a=("ok", 3, None)), "region_id": region_id}]))

    class Clock(datetime):
        current = MONDAY

        @classmethod
        def now(cls, tz=None):
            return cls.current.astimezone(tz)

    original = weekly.run_region
    monkeypatch.setattr(weekly, "datetime", Clock)
    monkeypatch.setattr(weekly, "run_region", lambda *a: original(*a, pipeline=pipeline))
    monkeypatch.setattr(weekly, "send", lambda email, settings: sent.append(email.subject))
    monkeypatch.setattr(weekly.SmtpSettings, "from_env", classmethod(lambda cls: None))
    monkeypatch.setattr(weekly.newsletter, "main", lambda argv: letters.append(argv[1]) or 0)
    monkeypatch.setenv("BUTTONDOWN_API_KEY", "x")
    common = ["--data-dir", str(tmp_path), "--config", str(ROOT / "config/regions.yaml")]
    for hours in (0, 7.5, 25, 26, 27, 28, 37):
        Clock.current = MONDAY + timedelta(hours=hours)
        weekly.main(["run", *common])
        weekly.main(["notify", *common])
    assert set(calls) == set(REGIONS)
    assert calls.count("navarra") == 2 and calls.count("provincia-de-lugo") == weekly.MAX_ATTEMPTS
    assert len(letters) == len(set(letters)) == 49
    assert len(sent) == 1 and "49 de 50 provincias han salido, 1 mal" in sent[0]


def test_git_pushes_over_code_changes_but_not_over_data_changes(tmp_path, monkeypatch):
    import subprocess

    def git(cwd, *args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                              cwd=cwd, check=True, text=True, capture_output=True).stdout

    monkeypatch.setattr(weekly.time, "sleep", lambda s: None)
    for var in ("GIT_AUTHOR", "GIT_COMMITTER"):
        monkeypatch.setenv(f"{var}_NAME", "t")
        monkeypatch.setenv(f"{var}_EMAIL", "t@example.com")
    git(tmp_path, "init", "-q", "--bare", "-b", "main", "remote.git")
    git(tmp_path, "init", "-q", "-b", "main", "mine")
    mine = tmp_path / "mine"
    (mine / "data").mkdir()
    for name in ("races.csv", "runs.json", "weekly.json"):
        (mine / "data" / name).write_text("0\n")
    (mine / "code.py").write_text("0\n")
    git(mine, "add", "-A")
    git(mine, "commit", "-qm", "inicio")
    git(mine, "remote", "add", "origin", str(tmp_path / "remote.git"))
    git(mine, "push", "-q", "origin", "main")
    git(tmp_path, "clone", "-q", "remote.git", "other")
    other = tmp_path / "other"
    monkeypatch.chdir(mine)
    repo = weekly.Git(Path("data"), "main")

    (other / "code.py").write_text("1\n")
    git(other, "commit", "-qam", "código")
    git(other, "push", "-q", "origin", "main")
    (mine / "data/races.csv").write_text("1\n")
    repo.commit("datos")
    git(other, "pull", "-q", "origin", "main")
    assert (other / "data/races.csv").read_text() == "1\n" and (mine / "code.py").read_text() == "1\n"

    (mine / "data/races.csv").write_text("a medias")
    repo.restore()
    assert (mine / "data/races.csv").read_text() == "1\n"

    (other / "data/races.csv").write_text("2\n")
    git(other, "commit", "-qam", "otros datos")
    git(other, "push", "-q", "origin", "main")
    (mine / "data/races.csv").write_text("3\n")
    with pytest.raises(RuntimeError, match="ha cambiado data/"):
        repo.commit("datos")
    git(other, "pull", "-q", "origin", "main")
    assert (other / "data/races.csv").read_text() == "2\n"
