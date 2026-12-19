from datetime import datetime, timezone

from carreras.costs import collect, ecb_usd_rate, region_from_title, to_eur

NOW = datetime(2026, 12, 21, 5, 30, tzinfo=timezone.utc)


def job(start, end=None, status="completed"):
    return {"started_at": start, "completed_at": end, "status": status}


RUNS = [
    {"id": 1, "status": "completed", "conclusion": "success", "event": "schedule",
     "display_title": "Actualización semanal · provincia-de-sevilla", "run_started_at": "2026-12-14T02:00:00Z"},
    {"id": 2, "status": "completed", "conclusion": "failure", "event": "workflow_dispatch",
     "display_title": "Actualización semanal", "run_started_at": "2026-12-15T10:00:00Z"},
    {"id": 3, "status": "in_progress", "conclusion": None, "event": "schedule",
     "display_title": "Actualización semanal · comunidad-de-madrid", "run_started_at": "2026-12-21T05:00:00Z"},
    {"id": 4, "status": "in_progress", "event": "schedule", "run_started_at": "2026-12-21T05:10:00Z"},
]
JOBS = {
    1: [job("2026-12-14T02:00:00Z", "2026-12-14T02:10:30Z"), job("2026-12-14T02:11:00Z", "2026-12-14T02:11:10Z")],
    2: [job("2026-12-15T10:00:00Z", "2026-12-15T10:02:00Z")],
    3: [job("2026-12-21T05:00:00Z", "2026-12-21T05:20:00Z"), job("2026-12-21T05:29:00Z", status="in_progress")],
}


def fake_get(path):
    if path == "/repos/o/r":
        return {"private": False}
    if "/workflows/weekly.yml/runs" in path:
        return {"workflow_runs": RUNS if path.endswith("page=1") else []}
    run_id = int(path.split("/runs/")[1].split("/")[0])
    return {"jobs": JOBS[run_id]}


def test_collect_recent_and_average():
    report = collect(fake_get, "o/r", current_run_id=3, usd_per_minute=0.006, now=NOW)
    # la ejecución en curso va primero; la 4 (otra en curso) no cuenta
    assert [c.run_id for c in report.recent] == [3, 2, 1]
    current = report.recent[0]
    assert current.in_progress and current.region_id == "comunidad-de-madrid"
    assert current.minutes == 21 and current.duration_s == 20 * 60 + 60
    # 10:30 → 11 min y 10 s → 1 min: cada job se redondea por separado
    assert report.recent[2].minutes == 12 and report.recent[2].cost == 0.072
    assert report.recent[1].region_id is None
    # la media solo usa las terminadas: (12 + 2) min × 0,006
    assert report.runs_count == 2 and report.total_minutes == 14
    assert round(report.average_cost, 4) == 0.042
    assert report.public_repo and report.since.day == 14


def test_region_from_title():
    assert region_from_title("Actualización semanal · provincia-de-barcelona") == "provincia-de-barcelona"
    assert region_from_title("Actualización semanal") is None


ECB_XML = """<?xml version="1.0" encoding="UTF-8"?><gesmes:Envelope><Cube><Cube time='2026-12-18'>
<Cube currency='JPY' rate='172.87'/><Cube currency='USD' rate='1.0704'/></Cube></Cube></gesmes:Envelope>"""


def test_ecb_rate_and_conversion():
    assert ecb_usd_rate(ECB_XML) == (1.0704, "2026-12-18")
    report = to_eur(collect(fake_get, "o/r", current_run_id=3, now=NOW), *ecb_usd_rate(ECB_XML))
    assert report.currency == "EUR" and report.fx_date == "2026-12-18"
    assert report.recent[2].cost == round(0.072 / 1.0704, 4)
    assert report.total_cost == round(0.084 / 1.0704, 4)
    assert report.total_minutes == 14  # los minutos no cambian
