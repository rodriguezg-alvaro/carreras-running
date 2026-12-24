"""Actualización semanal de todas las regiones, sin que se quede ninguna por el camino.

Cada región tiene su turno en config/regions.yaml (`slot: lunes 00:30`, hora peninsular).
GitHub Actions no garantiza ni la hora ni que un lanzamiento programado llegue a salir (con
varios en cola, cancela los que esperan). Por eso un lanzamiento no es «de» una región:
cada uno mira `data/weekly.json` y ejecuta **todas** las que ya deberían haber salido y no
lo han hecho. Si va puntual, es una; si llega tarde o se ha perdido alguno, recupera el resto.

    python -m carreras.weekly run                      # las pendientes a esta hora
    python -m carreras.weekly run --region navarra     # una concreta, aunque no toque
    python -m carreras.weekly notify                   # newsletters y, al acabar, el resumen
    python -m carreras.weekly notify --dry-run         # guarda una vista previa del resumen
"""

from __future__ import annotations

import argparse
import html
import json
import logging
import os
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from carreras import newsletter
from carreras.config import DEFAULT_CONFIG, RegionConfig, load_regions
from carreras.notify import Email, NotifyError, SmtpSettings, fmt_date, send

log = logging.getLogger(__name__)

TZ = ZoneInfo("Europe/Madrid")
DAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MAX_ATTEMPTS = 3
NEWSLETTER_ATTEMPTS = 2
REGION_TIMEOUT_S = 45 * 60
BUDGET_S = 150 * 60           # pasado este tiempo no se empieza otra región: la coge el siguiente lanzamiento
SUMMARY_DEADLINE = timedelta(days=1, hours=12)  # martes 12:00: el resumen sale aunque falte alguna
SUSPICIOUS_DROP = 10          # una fuente que daba al menos estas carreras y ahora da 0
STATE_FILES = ["races.csv", "runs.json", "weekly.json"]
DONE = ("ok", "avisos")

State = dict[str, Any]


# --------------------------------------------------------------------------- calendario y estado


def cycle_start(now: datetime) -> datetime:
    """Las 00:00 del lunes de esta semana (hora peninsular)."""
    local = now.astimezone(TZ)
    monday = local.date() - timedelta(days=local.weekday())
    return datetime(monday.year, monday.month, monday.day, tzinfo=TZ)


def slot_offset(slot: str) -> timedelta:
    """«martes 00:30» -> 1 día y 30 minutos desde el lunes a las 00:00."""
    day, _, clock = slot.partition(" ")
    hours, minutes = clock.split(":")
    return timedelta(days=DAYS.index(day), hours=int(hours), minutes=int(minutes))


def load_state(path: Path, now: datetime) -> State:
    """El estado de la semana en curso; si el guardado es de otra semana, empieza de cero."""
    cycle = cycle_start(now).date().isoformat()
    if path.exists():
        state = json.loads(path.read_text(encoding="utf-8"))
        if state.get("semana") == cycle:
            return state
    return {"semana": cycle, "resumen_enviado": None, "regiones": {}}


def save_state(path: Path, state: State) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def by_slot(regions: dict[str, RegionConfig]) -> list[str]:
    return sorted((r for r in regions if regions[r].slot), key=lambda r: slot_offset(regions[r].slot))


def due(state: State, regions: dict[str, RegionConfig], now: datetime, tried: set[str] = frozenset()) -> list[str]:
    """Regiones que toca ejecutar: primero las que no han salido, luego los reintentos.

    `tried`: las ya intentadas en este lanzamiento. Un fallo se reintenta en el siguiente, no
    en el acto: si una web está caída, unos minutos después suele seguir igual.
    """
    elapsed = now.astimezone(TZ).replace(tzinfo=None) - cycle_start(now).replace(tzinfo=None)
    first, retry = [], []
    for region_id in by_slot(regions):
        if region_id in tried or slot_offset(regions[region_id].slot) > elapsed:
            continue
        entry = state["regiones"].get(region_id)
        if entry is None:
            first.append(region_id)
        elif entry["estado"] not in DONE and entry["intentos"] < MAX_ATTEMPTS:
            retry.append(region_id)
    return first + retry


# --------------------------------------------------------------------------- ejecución


def _runs(data_dir: Path, region_id: str) -> list[dict[str, Any]]:
    path = data_dir / "runs.json"
    runs = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    return [r for r in runs if r["region_id"] == region_id]


def assess(run: dict[str, Any], previous: dict[str, Any] | None) -> tuple[str, list[str]]:
    """(estado, problemas) de una ejecución que ha terminado."""
    sources = run["fuentes"]
    problems = [f"{s}: {(i.get('error') or i['estado'])[:200]}" for s, i in sources.items() if i["estado"] != "ok"]
    if sources and not any(i["estado"] == "ok" for i in sources.values()):
        return "fallida", problems
    for source, info in sources.items():
        before = ((previous or {}).get("fuentes") or {}).get(source, {}).get("carreras") or 0
        if info["estado"] == "ok" and not info["carreras"] and before >= SUSPICIOUS_DROP:
            problems.append(f"{source}: 0 carreras (la vez anterior, {before}); puede haber cambiado la web")
    return ("avisos" if problems else "ok"), problems


def run_pipeline(region_id: str, data_dir: Path, config: Path, email: bool) -> str | None:
    """Lanza el pipeline en otro proceso. Devuelve el error si no ha podido terminar."""
    cmd = [sys.executable, "-m", "carreras.pipeline", "--region", region_id, "--no-export",
           "--config", str(config), "--data-dir", str(data_dir)]
    if not email:
        cmd.append("--no-email")
    try:
        code = subprocess.run(cmd, timeout=REGION_TIMEOUT_S).returncode
    except subprocess.TimeoutExpired:
        return f"ha superado {REGION_TIMEOUT_S // 60} minutos"
    return None if code == 0 else f"el pipeline ha terminado con código {code}"


class Git:
    """Sube los datos tras cada región: lo hecho no se pierde si el lanzamiento se corta."""

    def __init__(self, data_dir: Path, branch: str) -> None:
        self.data_dir, self.branch = data_dir, branch

    def _git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["git", *args], check=check, text=True, capture_output=True)

    def _paths(self) -> list[str]:
        return [str(self.data_dir / f) for f in STATE_FILES if (self.data_dir / f).exists()]

    def restore(self) -> None:
        """Deshace lo que haya dejado a medias una región fallida."""
        self._git("checkout", "--", str(self.data_dir / "races.csv"), str(self.data_dir / "runs.json"))

    def commit(self, message: str) -> None:
        base = self._git("rev-parse", "HEAD").stdout.strip()
        self._git("add", "--", *self._paths())
        if self._git("diff", "--cached", "--quiet", check=False).returncode == 0:
            return
        self._git("commit", "-q", "-m", message)
        for attempt in range(1, 5):
            if self._git("push", "-q", "origin", f"HEAD:{self.branch}", check=False).returncode == 0:
                return
            time.sleep(attempt * 5)
            if self._git("fetch", "-q", "origin", self.branch, check=False).returncode != 0:
                continue
            changed = self._git("diff", "--name-only", f"{base}...FETCH_HEAD", "--", str(self.data_dir)).stdout
            if changed.strip():
                raise RuntimeError("Alguien ha cambiado data/ mientras tanto: lo retoma el siguiente lanzamiento")
            self._git("rebase", "-q", "FETCH_HEAD")
        raise RuntimeError("No se han podido subir los datos")


class NoGit(Git):
    """En local: no toca git."""

    def __init__(self) -> None:
        pass

    def restore(self) -> None:
        pass

    def commit(self, message: str) -> None:
        pass


def run_region(
    region_id: str, state: State, data_dir: Path, config: Path, now: Callable[[], datetime],
    git: Git, with_newsletter: bool = True, pipeline=run_pipeline,
) -> dict[str, Any]:
    before = _runs(data_dir, region_id)
    old = state["regiones"].get(region_id) or {}
    # Si la newsletter de la semana ya ha salido, las novedades de esta ejecución van a la siguiente.
    email = with_newsletter and "newsletter" not in old
    start = now()
    error = pipeline(region_id, data_dir, config, email)
    after = _runs(data_dir, region_id)
    entry: dict[str, Any] = {"intentos": old.get("intentos", 0) + 1}
    if len(after) > len(before):  # ha escrito datos (código 1 = alguna fuente ha fallado)
        run = after[-1]
        entry["estado"], entry["problemas"] = assess(run, before[-1] if before else None)
        entry |= {"carreras": run["publicadas_region"], "nuevas": run["nuevas"]}
    else:
        entry |= {"estado": "fallida", "problemas": [error or "el pipeline no ha escrito datos"]}
    end = now()
    entry |= {"fin": end.astimezone(TZ).isoformat(timespec="minutes"), "segundos": int((end - start).total_seconds())}
    if entry["estado"] == "fallida":
        git.restore()
        if old.get("estado") in DONE:  # una repetición a mano que falla no borra lo que ya había salido bien
            return entry
    if "newsletter" in old:
        entry["newsletter"] = old["newsletter"]
    elif not with_newsletter:
        entry["newsletter"] = "omitida"
    state["regiones"][region_id] = entry
    return entry


def cmd_run(args: argparse.Namespace, regions: dict[str, RegionConfig]) -> int:
    def now() -> datetime:
        return datetime.now(TZ)

    if args.region and args.region not in regions:
        raise SystemExit(f"Región desconocida: {args.region}")
    git = Git(args.data_dir, args.push) if args.push else NoGit()
    path = args.data_dir / "weekly.json"
    state = load_state(path, now())
    started, processed, tried = time.monotonic(), [], set()
    while time.monotonic() - started < BUDGET_S:
        queue = [args.region] if args.region else due(state, regions, now(), tried)
        queue = [r for r in queue if r not in tried]
        if not queue:
            break
        region_id = queue[0]
        tried.add(region_id)
        print(f"::group::{regions[region_id].name}", flush=True)
        entry = run_region(region_id, state, args.data_dir, args.config, now, git, not args.no_newsletter)
        print("::endgroup::", flush=True)
        line = f"{regions[region_id].name}: {entry['estado']}"
        if entry["problemas"]:
            print(f"::warning::{line} · {' | '.join(entry['problemas'])}", flush=True)
        else:
            print(f"{line} · {entry['carreras']} carreras, {entry['nuevas']} nuevas", flush=True)
        save_state(path, state)
        git.commit(f"Datos: actualización semanal de {region_id} {now():%d/%m/%Y}")
        if entry["estado"] in DONE:
            processed.append(region_id)
    left = [] if args.region else due(state, regions, now(), tried)
    print(f"{len(processed)} regiones actualizadas; {len(left)} pendientes para el siguiente lanzamiento")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"processed={len(processed)}\n")
    return 0


# --------------------------------------------------------------------------- newsletters y resumen


def finished(state: State, regions: dict[str, RegionConfig]) -> bool:
    """¿Han salido todas, o han agotado sus intentos?"""
    entries = [state["regiones"].get(r) for r in by_slot(regions)]
    return all(e and (e["estado"] in DONE or e["intentos"] >= MAX_ATTEMPTS) for e in entries)


def summary_due(state: State, regions: dict[str, RegionConfig], now: datetime) -> bool:
    if state["resumen_enviado"]:
        return False
    late = now.astimezone(TZ).replace(tzinfo=None) >= cycle_start(now).replace(tzinfo=None) + SUMMARY_DEADLINE
    return late or finished(state, regions)


def send_newsletters(state: State, regions: dict[str, RegionConfig], data_dir: Path, config: Path) -> int:
    """Las de las regiones ya publicadas. El `slug` por semana impide que Buttondown envíe dos veces."""
    count = 0
    for region_id, entry in state["regiones"].items():
        if entry["estado"] not in DONE or "newsletter" in entry or region_id not in regions:
            continue
        code = newsletter.main(["--region", region_id, "--data-dir", str(data_dir), "--config", str(config)])
        tries = entry["newsletter_intentos"] = entry.get("newsletter_intentos", 0) + 1
        if code == 0:
            entry["newsletter"] = "ok"
        elif tries >= NEWSLETTER_ATTEMPTS:
            entry["newsletter"] = "error"
        count += 1
    return count


LABELS = {"ok": "Bien", "avisos": "Con avisos", "fallida": "Mal", "pendiente": "Sin salir"}
COLORS = {"ok": "#166534", "avisos": "#9a3412", "fallida": "#991b1b", "pendiente": "#991b1b"}


def build_summary(state: State, regions: dict[str, RegionConfig], site_url: str | None = None) -> Email:
    """El único email al propietario: cuántas regiones han salido bien, cuántas mal y qué ha pasado."""
    rows = []
    for region_id in by_slot(regions):
        e = state["regiones"].get(region_id) or {"estado": "pendiente", "problemas": ["no se ha llegado a ejecutar"]}
        problems = list(e["problemas"])
        if e.get("newsletter") == "error":
            problems.append("la newsletter no se ha podido crear")
        status = "avisos" if problems and e["estado"] == "ok" else e["estado"]
        rows.append({
            "name": regions[region_id].name, "status": status, "problems": problems,
            "count": e.get("carreras"), "new": e.get("nuevas"), "end": (e.get("fin") or "")[11:16],
            "minutes": round(e.get("segundos", 0) / 60),
        })
    n = {s: sum(r["status"] == s for r in rows) for s in LABELS}
    bad = n["fallida"] + n["pendiente"]
    monday = datetime.fromisoformat(state["semana"]).date()
    head = f"{n['ok'] + n['avisos']} de {len(rows)} provincias han salido"
    subject = f"Carreras · {head}" + (f", {bad} mal" if bad else "") + f" · semana del {fmt_date(monday)}"
    counts = " · ".join(f"{LABELS[s]}: {n[s]}" for s in LABELS)
    new_total = sum(r["new"] or 0 for r in rows)
    issues = [r for r in rows if r["problems"]]

    text = [head, counts, f"Carreras nuevas: {new_total}", ""]
    if issues:
        text.append("PROBLEMAS")
        text += [f"- {r['name']} ({LABELS[r['status']]}): {'; '.join(r['problems'])}" for r in issues]
        text.append("")
    else:
        text += ["Sin problemas.", ""]
    text.append("TODAS")
    text += [f"- {r['name']}: {LABELS[r['status']]}"
             + (f", {r['count']} carreras, {r['new']} nuevas, {r['end']}" if r["count"] is not None else "")
             for r in rows]
    if site_url:
        text += ["", site_url]

    esc = html.escape
    td = 'style="padding:6px 8px;border-bottom:1px solid #e5e7eb"'
    tdr = 'align="right" style="padding:6px 8px;border-bottom:1px solid #e5e7eb"'

    def badge(status: str) -> str:
        return f'<b style="color:{COLORS[status]}">{LABELS[status]}</b>'

    issues_html = "".join(
        f"<li style='margin-bottom:6px'><b>{esc(r['name'])}</b> ({badge(r['status'])}): "
        f"{esc('; '.join(r['problems']))}</li>" for r in issues
    )
    table = "".join(
        f"<tr><td {td}>{esc(r['name'])}</td><td {td}>{badge(r['status'])}</td>"
        f"<td {tdr}>{'—' if r['count'] is None else r['count']}</td>"
        f"<td {tdr}>{'—' if r['new'] is None else r['new']}</td><td {tdr}>{r['end'] or '—'}</td></tr>"
        for r in rows
    )
    link = f'<p><a href="{esc(site_url)}">Ver la web</a></p>' if site_url else ""
    body = (
        '<!DOCTYPE html><html lang="es"><body style="margin:0;padding:20px;background:#ffffff;color:#111827;'
        'font:15px/1.5 Arial,sans-serif"><div style="max-width:640px;margin:0 auto">'
        f"<h1 style='font-size:24px;margin:0 0 6px'>{esc(head)}</h1><p style='margin:0 0 18px'>{esc(counts)}<br>"
        f"Carreras nuevas: {new_total}</p>"
        + (f"<h2 style='font-size:18px'>Problemas</h2><ul style='padding-left:20px'>{issues_html}</ul>"
           if issues else "<p>Sin problemas.</p>")
        + "<h2 style='font-size:18px'>Todas las provincias</h2>"
        "<table width='100%' cellpadding='0' cellspacing='0' style='border-collapse:collapse;font-size:14px'>"
        f"<tr><th align='left' {td}>Provincia</th><th align='left' {td}>Resultado</th><th {tdr}>Carreras</th>"
        f"<th {tdr}>Nuevas</th><th {tdr}>Hora</th></tr>{table}</table>{link}</div></body></html>"
    )
    return Email(subject=subject, text="\n".join(text), html=body)


def cmd_notify(args: argparse.Namespace, regions: dict[str, RegionConfig]) -> int:
    now = datetime.now(TZ)
    path = args.data_dir / "weekly.json"
    state = load_state(path, now)
    if args.dry_run:
        email = build_summary(state, regions, args.site_url)
        args.preview_dir.mkdir(parents=True, exist_ok=True)
        (args.preview_dir / "resumen.html").write_text(email.html, encoding="utf-8")
        (args.preview_dir / "resumen.txt").write_text(f"Asunto: {email.subject}\n\n{email.text}", encoding="utf-8")
        print(f"Vista previa en {args.preview_dir}/ · asunto: {email.subject}")
        return 0
    code = 0
    if os.environ.get("BUTTONDOWN_API_KEY"):
        send_newsletters(state, regions, args.data_dir, args.config)
    if not args.no_summary and summary_due(state, regions, now):
        try:
            email = build_summary(state, regions, args.site_url)
            send(email, SmtpSettings.from_env())
            state["resumen_enviado"] = now.isoformat(timespec="minutes")
            print(f"Resumen enviado · {email.subject}")
        except (NotifyError, OSError) as exc:  # SMTPException es un OSError; se reintenta en el siguiente
            print(f"::warning::No se ha enviado el resumen: {exc}")
            code = 0 if isinstance(exc, NotifyError) else 1
    save_state(path, state)
    git = Git(args.data_dir, args.push) if args.push else NoGit()
    git.commit(f"Avisos de la semana del {state['semana']}")
    return code


def main(argv: list[str] | None = None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    common.add_argument("--data-dir", type=Path, default=Path("data"))
    common.add_argument("--push", metavar="RAMA", help="hacer commit y subir los datos a esta rama")
    parser = argparse.ArgumentParser(description="Actualización semanal de todas las regiones.")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("run", parents=[common], help="ejecuta las regiones pendientes a esta hora")
    p.add_argument("--region", help="solo esta, aunque no le toque")
    p.add_argument("--no-newsletter", action="store_true", help="sus novedades pasan a la newsletter siguiente")
    p = sub.add_parser("notify", parents=[common], help="newsletters y resumen al propietario")
    p.add_argument("--no-summary", action="store_true", help="no enviar el resumen")
    p.add_argument("--dry-run", action="store_true", help="guardar una vista previa del resumen")
    p.add_argument("--preview-dir", type=Path, default=Path("email-preview"))
    p.add_argument("--site-url", default=os.environ.get("SITE_URL"))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    regions = load_regions(args.config)
    return cmd_run(args, regions) if args.command == "run" else cmd_notify(args, regions)


if __name__ == "__main__":
    sys.exit(main())
