"""Coste de las ejecuciones del workflow semanal (apartado privado del email).

Lee de la API REST de GitHub las ejecuciones de `.github/workflows/weekly.yml` y la duración
de cada job. GitHub factura cada job redondeando hacia arriba al minuto, así que los minutos de
una ejecución son la suma de los de sus jobs. El coste es minutos × tarifa del runner.

En un repositorio público los runners estándar son gratis: GitHub no cobra nada y el coste que
se muestra es el que tendría la ejecución en un repositorio privado (sin contar los minutos
gratuitos del plan).

Variables de entorno (en Actions las pone el workflow):
    GITHUB_TOKEN, GITHUB_REPOSITORY (owner/repo), GITHUB_RUN_ID (ejecución en curso)
    ACTIONS_USD_PER_MINUTE (por defecto 0.006: Linux 2 núcleos x64, tarifa de GitHub)

GitHub factura en USD; el email lo muestra en euros con el tipo de cambio de referencia del BCE
del último día publicado (una petición al XML diario del BCE). Si no se puede leer, se queda en USD.
"""

from __future__ import annotations

import logging
import math
import os
import re
from dataclasses import replace
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

import requests

from carreras.fetching import USER_AGENT

log = logging.getLogger(__name__)

API = "https://api.github.com"
WORKFLOW_FILE = "weekly.yml"
DEFAULT_USD_PER_MINUTE = 0.006
ECB_DAILY_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
RUN_NAME_SEPARATOR = " · "  # run-name: "Actualización semanal · <region_id>"

Getter = Callable[[str], dict[str, Any]]


@dataclass
class RunCost:
    run_id: int
    started: datetime
    region_id: str | None
    event: str
    conclusion: str | None
    duration_s: int        # suma de la duración real de los jobs
    minutes: int           # minutos facturables (cada job redondeado hacia arriba)
    cost: float
    in_progress: bool = False


@dataclass
class CostReport:
    recent: list[RunCost]
    runs_count: int        # ejecuciones terminadas de todo el periodo
    total_cost: float
    total_minutes: int
    since: datetime | None
    usd_per_minute: float
    public_repo: bool
    currency: str = "USD"
    errors: list[str] = field(default_factory=list)
    usd_per_eur: float | None = None   # tipo de cambio usado (1 € = X USD), si se ha convertido
    fx_date: str | None = None         # fecha del tipo del BCE (YYYY-MM-DD)

    @property
    def average_cost(self) -> float:
        return self.total_cost / self.runs_count if self.runs_count else 0.0

    @property
    def average_minutes(self) -> float:
        return self.total_minutes / self.runs_count if self.runs_count else 0.0


def _parse(ts: str | None) -> datetime | None:
    return datetime.fromisoformat(ts.replace("Z", "+00:00")) if ts else None


def job_seconds(job: dict[str, Any], now: datetime) -> int:
    start = _parse(job.get("started_at"))
    if not start:
        return 0
    end = _parse(job.get("completed_at")) if job.get("status") == "completed" else now
    return max(0, int(((end or now) - start).total_seconds()))


def region_from_title(title: str | None) -> str | None:
    if title and RUN_NAME_SEPARATOR in title:
        return title.rsplit(RUN_NAME_SEPARATOR, 1)[1].strip() or None
    return None


def run_cost(run: dict[str, Any], jobs: list[dict[str, Any]], usd_per_minute: float, now: datetime) -> RunCost:
    seconds = [job_seconds(j, now) for j in jobs]
    minutes = sum(math.ceil(s / 60) for s in seconds)
    return RunCost(
        run_id=run["id"],
        started=_parse(run.get("run_started_at") or run.get("created_at")) or now,
        region_id=region_from_title(run.get("display_title")),
        event=run.get("event", ""),
        conclusion=run.get("conclusion"),
        duration_s=sum(seconds),
        minutes=minutes,
        cost=round(minutes * usd_per_minute, 4),
        in_progress=run.get("status") != "completed",
    )


def _paged(get: Getter, path: str, key: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    page = 1
    while True:
        sep = "&" if "?" in path else "?"
        data = get(f"{path}{sep}per_page=100&page={page}")
        batch = data.get(key, [])
        items += batch
        if len(batch) < 100:
            return items
        page += 1


def collect(
    get: Getter,
    repo: str,
    current_run_id: int | None = None,
    usd_per_minute: float = DEFAULT_USD_PER_MINUTE,
    recent: int = 4,
    now: datetime | None = None,
) -> CostReport:
    """Las `recent` últimas ejecuciones (incluida la que está en curso) y la media de todo el periodo."""
    now = now or datetime.now(timezone.utc)
    public = not get(f"/repos/{repo}").get("private", False)
    runs = _paged(get, f"/repos/{repo}/actions/workflows/{WORKFLOW_FILE}/runs", "workflow_runs")
    runs = [r for r in runs if r.get("status") == "completed" or r["id"] == current_run_id]
    runs.sort(key=lambda r: r.get("run_started_at") or r.get("created_at") or "", reverse=True)

    costs = [
        run_cost(r, _paged(get, f"/repos/{repo}/actions/runs/{r['id']}/jobs", "jobs"), usd_per_minute, now)
        for r in runs
    ]
    finished = [c for c in costs if not c.in_progress]
    return CostReport(
        recent=costs[:recent],
        runs_count=len(finished),
        total_cost=round(sum(c.cost for c in finished), 4),
        total_minutes=sum(c.minutes for c in finished),
        since=min((c.started for c in finished), default=None),
        usd_per_minute=usd_per_minute,
        public_repo=public,
    )


def ecb_usd_rate(xml: str) -> tuple[float, str]:
    """(USD por 1 €, fecha) del XML diario de tipos de referencia del BCE."""
    rate = re.search(r"currency=['\"]USD['\"]\s+rate=['\"]([0-9.]+)['\"]", xml)
    day = re.search(r"time=['\"](\d{4}-\d{2}-\d{2})['\"]", xml)
    if not rate or not day:
        raise ValueError("El XML del BCE no trae el tipo USD")
    return float(rate.group(1)), day.group(1)


def to_eur(report: CostReport, usd_per_eur: float, fx_date: str) -> CostReport:
    """Pasa todos los importes del informe (en USD) a euros."""
    def conv(x: float) -> float:
        return round(x / usd_per_eur, 4)
    return replace(
        report,
        recent=[replace(c, cost=conv(c.cost)) for c in report.recent],
        total_cost=conv(report.total_cost),
        currency="EUR",
        usd_per_eur=usd_per_eur,
        fx_date=fx_date,
    )


def fetch_ecb_rate(timeout: int = 30) -> tuple[float, str]:
    resp = requests.get(ECB_DAILY_URL, timeout=timeout,
                        headers={"User-Agent": USER_AGENT})
    resp.raise_for_status()
    return ecb_usd_rate(resp.text)


def github_getter(token: str | None, timeout: int = 30) -> Getter:
    session = requests.Session()
    session.headers.update({"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                            "User-Agent": USER_AGENT})
    if token:
        session.headers["Authorization"] = f"Bearer {token}"

    def get(path: str) -> dict[str, Any]:
        resp = session.get(API + path, timeout=timeout)
        resp.raise_for_status()
        return resp.json()

    return get


def from_env(env: dict[str, str] | None = None) -> CostReport | None:
    """Informe de costes con la configuración de Actions; None si no hay repositorio o falla la API."""
    env = dict(os.environ if env is None else env)
    repo = env.get("GITHUB_REPOSITORY")
    if not repo:
        return None
    run_id = env.get("GITHUB_RUN_ID")
    rate = float(env.get("ACTIONS_USD_PER_MINUTE") or DEFAULT_USD_PER_MINUTE)
    try:
        report = collect(github_getter(env.get("GITHUB_TOKEN")), repo, int(run_id) if run_id else None, rate)
    except (requests.RequestException, KeyError, ValueError) as exc:
        log.warning("No se han podido leer los costes de GitHub Actions: %s", exc)
        return CostReport([], 0, 0.0, 0, None, rate, True, errors=[str(exc)[:200]])
    try:
        return to_eur(report, *fetch_ecb_rate())
    except (requests.RequestException, ValueError) as exc:
        log.warning("Sin tipo de cambio del BCE: los costes quedan en USD (%s)", exc)
        return report
