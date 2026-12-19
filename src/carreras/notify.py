"""Email semanal para el propietario (SPEC §12).

Lee la última ejecución de `data/runs.json` y el dato maestro `data/races.csv`, y compone un
email con las carreras nuevas, los cambios relevantes y el estado de cada fuente.

El envío es por SMTP, así que vale para Gmail (contraseña de aplicación) y para Resend
(smtp.resend.com, usuario «resend»). La configuración llega por variables de entorno, que en
GitHub Actions salen de los Secrets:

    SMTP_HOST (por defecto smtp.gmail.com), SMTP_PORT (465 = SSL, 587 = STARTTLS),
    SMTP_USER, SMTP_PASSWORD, SMTP_FROM (por defecto SMTP_USER), NOTIFY_EMAIL (destinatario)

Uso:
    python -m carreras.notify --region comunidad-de-madrid             # envía
    python -m carreras.notify --region comunidad-de-madrid --dry-run   # guarda una vista previa
"""

from __future__ import annotations

import argparse
import html
import json
import logging
import os
import smtplib
import ssl
import sys
from dataclasses import dataclass
from datetime import date
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from carreras.config import DEFAULT_CONFIG, load_region
from carreras.models import Race
from carreras.store import read_master

log = logging.getLogger(__name__)

MAX_NEW_IN_EMAIL = 100  # la primera ejecución trae todas como nuevas: el resto, en la web
CHANGE_LABELS = {
    "fecha_cambiada": "Fecha cambiada",
    "fecha_confirmada": "Fecha confirmada",
    "fecha_concretada": "Ya tiene día (antes solo el mes)",
    "inscripcion_abierta": "Inscripción abierta",
    "no_verificada": "Ya no aparece en las fuentes (no verificada)",
    "reaparece": "Vuelve a aparecer",
    "cancelada": "Cancelada",
    "excluida": "Excluida a mano",
    "fusionada": "Era un duplicado: fusionada con otra",
}
SOURCE_STATES = {
    "ok": "✅ ok",
    "error": "❌ error",
    "bloqueada": "⛔ bloqueada",
    "sin_adaptador": "— sin adaptador",
    "pais_no_soportado": "— país no soportado",
}
WEEKDAYS = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"]
MONTHS_LONG = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
               "septiembre", "octubre", "noviembre", "diciembre"]
MONTHS = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


class NotifyError(RuntimeError):
    pass


@dataclass
class Email:
    subject: str
    text: str
    html: str


# --------------------------------------------------------------------------- datos


def last_run(runs_path: Path, region_id: str) -> dict[str, Any]:
    if not runs_path.exists():
        raise NotifyError(f"No existe {runs_path}: ejecuta antes el pipeline")
    runs = [r for r in json.loads(runs_path.read_text(encoding="utf-8")) if r.get("region_id") == region_id]
    if not runs:
        raise NotifyError(f"No hay ejecuciones de {region_id} en {runs_path}")
    return runs[-1]


def fmt_date(d: date) -> str:
    return f"{WEEKDAYS[d.weekday()]} {d.day} {MONTHS[d.month - 1]} {d.year}"


def fmt_km(km: float) -> str:
    named = {42.195: "maratón", 21.0975: "media"}
    if km in named:
        return named[km]
    return f"{km:g}".replace(".", ",") + " km"


def fmt_price(race: Race) -> str:
    if race.precio_min is None:
        return ""
    symbol = "€" if race.moneda == "EUR" else f" {race.moneda}"
    lo = f"{race.precio_min:g}".replace(".", ",")
    if race.precio_max is not None and race.precio_max != race.precio_min:
        hi = f"{race.precio_max:g}".replace(".", ",")
        return f"{lo}–{hi}{symbol}"
    return f"{lo}{symbol}"


def best_url(race: Race) -> str | None:
    for url in (race.url_oficial, race.url_inscripcion, *race.urls_fuente):
        if url and url.startswith(("http://", "https://")):
            return url
    return None


def race_line(race: Race) -> dict[str, str]:
    when = fmt_date(race.fecha_inicio)
    if race.fecha_precision == "mes":
        when = f"{MONTHS_LONG[race.fecha_inicio.month - 1]} {race.fecha_inicio.year} (sin día)"
    elif not race.fecha_confirmada:
        when += " (prevista)"
    return {
        "nombre": race.nombre,
        "fecha": when,
        "municipio": race.municipio,
        "distancias": ", ".join(fmt_km(k) for k in race.distancias_km) or "distancia sin confirmar",
        "precio": fmt_price(race),
        "url": best_url(race) or "",
    }


# --------------------------------------------------------------------------- composición


def build_email(
    run: dict[str, Any],
    races: list[Race],
    region_name: str,
    site_url: str | None = None,
    max_new: int = MAX_NEW_IN_EMAIL,
) -> Email:
    by_id = {r.race_id: r for r in races}
    run_date = date.fromisoformat(run["fecha"])
    changes = run.get("cambios", [])

    new = sorted(
        (by_id[c["race_id"]] for c in changes if c["kind"] == "nueva" and c["race_id"] in by_id),
        key=lambda r: (r.fecha_inicio, r.nombre),
    )
    shown = [race_line(r) for r in new[:max_new]]
    hidden = len(new) - len(shown)
    other = [c for c in changes if c["kind"] in CHANGE_LABELS]
    sources = run.get("fuentes", {})

    n = len(new)
    subject = (
        f"🏃 {n} {'carrera nueva' if n == 1 else 'carreras nuevas'} en {region_name}"
        f" · semana {run_date.day:02d}/{run_date.month:02d}"
    )
    return Email(
        subject=subject,
        text=_text(run, region_name, shown, hidden, other, sources, site_url),
        html=_html(run, region_name, shown, hidden, other, sources, site_url),
    )


def _source_rows(sources: dict[str, Any]) -> list[tuple[str, str, str]]:
    rows = []
    for source_id, info in sources.items():
        status = info.get("estado", "")
        error = (info.get("error") or "")[:200]
        if status == "error" and error.startswith(("BlockedBySite", "RobotsDisallowed")):
            status = "bloqueada"
        state = SOURCE_STATES.get(status, status)
        extra = f"{info.get('carreras', 0)} carreras" if status == "ok" else error
        rows.append((source_id, state, extra))
    return rows


def _text(run, region_name, shown, hidden, other, sources, site_url) -> str:
    out = [f"Carreras de running en {region_name} · datos del {fmt_date(date.fromisoformat(run['fecha']))}", ""]
    out.append(f"CARRERAS NUEVAS ({len(shown) + hidden})")
    if not shown:
        out.append("Esta semana no hay carreras nuevas.")
    for r in shown:
        price = f" · {r['precio']}" if r["precio"] else ""
        out.append(f"- {r['nombre']} — {r['fecha']} — {r['municipio']} — {r['distancias']}{price}")
        if r["url"]:
            out.append(f"  {r['url']}")
    if hidden:
        out.append(f"… y {hidden} más" + (f" en {site_url}" if site_url else " en la web"))
    out += ["", f"CAMBIOS ({len(other)})"]
    if not other:
        out.append("Sin cambios relevantes.")
    for c in other:
        detail = f" ({c['detail']})" if c.get("detail") else ""
        out.append(f"- {CHANGE_LABELS[c['kind']]}: {c['nombre']}{detail}")
    out += ["", "FUENTES"]
    for source_id, state, extra in _source_rows(sources):
        out.append(f"- {source_id}: {state}" + (f" · {extra}" if extra else ""))
    out += [
        "",
        f"Tras deduplicar: {run.get('tras_deduplicar', 0)} · publicadas en la web: {run.get('publicadas', 0)}"
        f" · total en el dato maestro: {run.get('total_maestro', 0)}",
    ]
    if site_url:
        out.append(f"Web y Excel: {site_url}")
    return "\n".join(out) + "\n"


def _html(run, region_name, shown, hidden, other, sources, site_url) -> str:
    e = html.escape
    cell = 'style="padding:6px 8px;border-bottom:1px solid #e5e7eb;vertical-align:top"'
    head = 'style="padding:6px 8px;text-align:left;background:#f3f4f6;font-size:12px;color:#4b5563"'
    parts = [
        '<div style="font-family:-apple-system,Segoe UI,Roboto,sans-serif;font-size:14px;color:#111827;max-width:760px">',
        f'<h2 style="margin:0 0 4px">Carreras de running en {e(region_name)}</h2>',
        f'<p style="margin:0 0 16px;color:#6b7280">Datos del {e(fmt_date(date.fromisoformat(run["fecha"])))}</p>',
        f"<h3>Carreras nuevas ({len(shown) + hidden})</h3>",
    ]
    if shown:
        parts.append('<table style="border-collapse:collapse;width:100%">')
        parts.append(
            "<tr>" + "".join(f"<th {head}>{h}</th>" for h in ("Carrera", "Fecha", "Municipio", "Distancias", "Precio"))
            + "</tr>"
        )
        for r in shown:
            name = e(r["nombre"])
            if r["url"]:
                name = f'<a href="{e(r["url"], quote=True)}" style="color:#0b5cad">{name}</a>'
            parts.append(
                f"<tr><td {cell}>{name}</td><td {cell} nowrap>{e(r['fecha'])}</td><td {cell}>{e(r['municipio'])}</td>"
                f"<td {cell}>{e(r['distancias'])}</td><td {cell}>{e(r['precio'])}</td></tr>"
            )
        parts.append("</table>")
    else:
        parts.append("<p>Esta semana no hay carreras nuevas.</p>")
    if hidden:
        more = f"… y {hidden} más"
        if site_url:
            more += f' en <a href="{e(site_url, quote=True)}">la web</a>'
        parts.append(f"<p>{more}</p>")

    parts.append(f"<h3>Cambios ({len(other)})</h3>")
    if other:
        parts.append("<ul>")
        for c in other:
            detail = f" <span style=\"color:#6b7280\">({e(c['detail'])})</span>" if c.get("detail") else ""
            parts.append(f"<li><b>{e(CHANGE_LABELS[c['kind']])}:</b> {e(c['nombre'])}{detail}</li>")
        parts.append("</ul>")
    else:
        parts.append("<p>Sin cambios relevantes.</p>")

    parts.append('<h3>Fuentes</h3><table style="border-collapse:collapse">')
    for source_id, state, extra in _source_rows(sources):
        parts.append(f"<tr><td {cell}>{e(source_id)}</td><td {cell}>{e(state)}</td><td {cell}>{e(extra)}</td></tr>")
    parts.append("</table>")
    parts.append(
        f'<p style="color:#6b7280">Tras deduplicar: {run.get("tras_deduplicar", 0)} · publicadas en la web: '
        f'{run.get("publicadas", 0)} · total en el dato maestro: {run.get("total_maestro", 0)}</p>'
    )
    if site_url:
        parts.append(f'<p><a href="{e(site_url, quote=True)}">Ver la web y descargar el Excel</a></p>')
    parts.append("</div>")
    return "\n".join(parts)


# --------------------------------------------------------------------------- envío


@dataclass
class SmtpSettings:
    host: str
    port: int
    user: str
    password: str
    sender: str
    recipient: str

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> SmtpSettings:
        env = dict(os.environ if env is None else env)
        missing = [k for k in ("SMTP_USER", "SMTP_PASSWORD", "NOTIFY_EMAIL") if not env.get(k)]
        if missing:
            raise NotifyError("Faltan variables de entorno: " + ", ".join(missing))
        return cls(
            host=env.get("SMTP_HOST") or "smtp.gmail.com",
            port=int(env.get("SMTP_PORT") or 465),
            user=env["SMTP_USER"],
            password=env["SMTP_PASSWORD"],
            sender=env.get("SMTP_FROM") or env["SMTP_USER"],
            recipient=env["NOTIFY_EMAIL"],
        )


def to_message(email: Email, settings: SmtpSettings) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = email.subject
    msg["From"] = formataddr(("carreras-running", settings.sender))
    msg["To"] = settings.recipient
    msg["Message-ID"] = make_msgid(domain="carreras-running")
    msg.set_content(email.text)
    msg.add_alternative(email.html, subtype="html")
    return msg


def send(email: Email, settings: SmtpSettings) -> None:
    msg = to_message(email, settings)
    context = ssl.create_default_context()
    if settings.port == 465:
        with smtplib.SMTP_SSL(settings.host, settings.port, context=context, timeout=60) as smtp:
            smtp.login(settings.user, settings.password)
            smtp.send_message(msg)
    else:
        with smtplib.SMTP(settings.host, settings.port, timeout=60) as smtp:
            smtp.starttls(context=context)
            smtp.login(settings.user, settings.password)
            smtp.send_message(msg)


# --------------------------------------------------------------------------- CLI


def region_site_url(site_url: str | None, region_id: str) -> str | None:
    """La web es una sola para todas las regiones: cada una se abre con ?region=<id>."""
    if not site_url:
        return None
    return f"{site_url.split('?')[0]}?{urlencode({'region': region_id})}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Envía el email semanal con las carreras nuevas.")
    parser.add_argument("--region", required=True)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--site-url", default=os.environ.get("SITE_URL"), help="URL de la web (enlace en el email)")
    parser.add_argument("--dry-run", action="store_true", help="No envía: guarda la vista previa")
    parser.add_argument("--preview-dir", type=Path, default=Path("email-preview"))
    parser.add_argument(
        "--require-date", help="Falla si la última ejecución no es de esta fecha (YYYY-MM-DD)", default=None
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    try:
        region = load_region(args.region, args.config)
        run = last_run(args.data_dir / "runs.json", args.region)
        if args.require_date and run["fecha"] != args.require_date:
            raise NotifyError(f"La última ejecución es del {run['fecha']}, no del {args.require_date}")
        races = [s.race for s in read_master(args.data_dir / "races.csv")]
        email = build_email(run, races, region.name, region_site_url(args.site_url, region.region_id))
        if args.dry_run:
            args.preview_dir.mkdir(parents=True, exist_ok=True)
            (args.preview_dir / "email.txt").write_text(f"Asunto: {email.subject}\n\n{email.text}", encoding="utf-8")
            (args.preview_dir / "email.html").write_text(email.html, encoding="utf-8")
            print(f"Vista previa en {args.preview_dir}/ · asunto: {email.subject}")
            return 0
        send(email, SmtpSettings.from_env())
        print(f"Email enviado · asunto: {email.subject}")
        return 0
    except NotifyError as exc:
        log.error("%s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
