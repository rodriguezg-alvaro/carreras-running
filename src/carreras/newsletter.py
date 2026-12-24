"""Newsletter pública semanal (SPEC §12 bis).

A diferencia del email del propietario (`notify.py`), este va a los suscriptores. Tiene el mismo
estilo pero es más corto y no lleva estado de fuentes ni costes:

1. Carreras nuevas de la semana, de la más cercana a la más lejana (como mucho 10).
2. Las que se corren esta semana (los 7 días desde la ejecución del lunes).
3. «Atento a estas»: carreras que ya estaban y abren inscripción, cambian de fecha o se cancelan.

Los suscriptores viven en Buttondown, nunca en el repositorio. Cada uno se apunta desde la web
con su región (campo `metadata__region` del formulario) y aquí el envío se filtra por
`subscriber.metadata.region`, así que cada región recibe solo lo suyo.

Variables de entorno (en GitHub Actions salen de Secrets y Variables):

    BUTTONDOWN_API_KEY   clave de la API (secret)
    NEWSLETTER_STATUS    "draft" (por defecto: se crea como borrador para revisarlo en Buttondown)
                         o "about_to_send" (se envía en cuanto se crea)

Uso:
    python -m carreras.newsletter --region comunidad-de-madrid --dry-run   # vista previa
    python -m carreras.newsletter --region comunidad-de-madrid             # crea el email
"""

from __future__ import annotations

import argparse
import html
import json
import logging
import os
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import requests

from carreras.config import DEFAULT_CONFIG, load_region
from carreras.models import Race
from carreras.notify import (
    C_BG, C_BRAND, C_BRAND_DARK, C_CARD, C_LINE, C_MUTED, C_TEXT, C_ACCENT, FONT, MONTHS, WEEKDAYS,
    _button, _change_name, _short_range, _change_text, _pill, _race_row, _section_title, _upcoming_row,
    UPCOMING_PRIORITY_NOTE, last_run, pick_upcoming, race_card, region_site_url, week_changes,
)
from carreras.store import read_master

log = logging.getLogger(__name__)

API_URL = "https://api.buttondown.com/v1"
API_VERSION = "2026-11-10"  # versión fijada: un cambio de la API no rompe el envío sin avisar
STATUSES = ("draft", "about_to_send")
# Como mucho 10 carreras por sección, como en el email del propietario: el resto, en la web.
# Son constantes propias para poder cambiarlas sin tocar el email del propietario.
MAX_NEW = 10      # nuevas
MAX_WEEK = 10     # de esta semana (si hay más, primero las de 5K, 10K, media y maratón)
MAX_UPDATES = 10  # avisos de carreras que ya estaban
WEEK_DAYS = 7
# Avisos que interesan a quien corre (el resto de cambios solo van al propietario). Van en este
# orden, de más a menos importante, como en el email del propietario: si hay más de MAX_UPDATES,
# se recortan primero las inscripciones abiertas.
UPDATE_KINDS = [
    ("cancelada", "🚫", "Canceladas"),
    ("fecha_cambiada", "📅", "Cambian de fecha"),
    ("inscripcion_abierta", "🟢", "Abren inscripción"),
]
# Buttondown trata el cuerpo como HTML (sin pasarlo por Markdown) y lo envuelve en su plantilla,
# que añade el enlace de baja. Ver docs/newsletter.md.
EDITOR_MODE = "<!-- buttondown-editor-mode: fancy -->"


class NewsletterError(RuntimeError):
    pass


@dataclass
class Newsletter:
    subject: str
    body: str  # HTML (con el marcador de modo de Buttondown delante)
    slug: str
    region_id: str
    total: int  # carreras nuevas
    week_total: int = 0
    updates_total: int = 0

    @property
    def empty(self) -> bool:
        return not (self.total or self.week_total or self.updates_total)


def new_races(changes: list[dict[str, Any]], races: list[Race], region_id: str) -> list[Race]:
    """Carreras nuevas y activas de la región, de la más cercana a la más lejana.

    Las que solo tienen mes van al final de su mes.
    """
    by_id = {r.race_id: r for r in races if r.region_id == region_id}
    seen: set[str] = set()
    out = []
    for c in changes:
        r = by_id.get(c["race_id"])
        if c["kind"] == "nueva" and r and r.estado == "activa" and r.race_id not in seen:
            seen.add(r.race_id)
            out.append(r)
    return sorted(out, key=lambda r: (r.fecha_inicio.year, r.fecha_inicio.month, r.fecha_precision == "mes",
                                      r.fecha_inicio, r.nombre))


def week_races(races: list[Race], region_id: str, run_date: date) -> list[Race]:
    """Carreras activas de la región con día confirmado en los 7 días que empiezan en `run_date`."""
    return sorted(
        (r for r in races
         if r.region_id == region_id and r.estado == "activa" and r.fecha_precision == "dia"
         and 0 <= (r.fecha_inicio - run_date).days < WEEK_DAYS),
        key=lambda r: (r.fecha_inicio, r.hora_salida or "99", r.nombre),
    )


def race_updates(changes: list[dict[str, Any]], races: list[Race], region_id: str, run_date: date,
                 skip: set[str] = frozenset()) -> list[dict[str, Any]]:
    """Avisos útiles para el corredor sobre carreras que ya estaban: abren inscripción, cambian de
    fecha o se cancelan. Solo carreras futuras de la región y que no salgan ya como nuevas."""
    by_id = {r.race_id: r for r in races if r.region_id == region_id}
    out = []
    for kind, icon, label in UPDATE_KINDS:
        for c in changes:
            r = by_id.get(c["race_id"])
            if c["kind"] == kind and r and r.race_id not in skip and r.fecha_inicio >= run_date:
                out.append({"kind": kind, "icon": icon, "label": label, "change": c, "race": r})
    out.sort(key=lambda u: ([k for k, _, _ in UPDATE_KINDS].index(u["kind"]), u["race"].fecha_inicio))
    return out


def _subtitle(text: str) -> str:
    return (f'<tr><td style="padding:0 24px 6px;color:{C_MUTED};font-size:13px">{html.escape(text)}</td></tr>')


def _more(hidden: int, site_url: str | None, note: str = "") -> str:
    more = f"… y {hidden} más"
    if site_url:
        more += f' en <a href="{html.escape(site_url, quote=True)}" style="color:{C_BRAND}">la web</a>'
    else:
        more += " en la web"
    if note:
        more += f". {html.escape(note)}."
    return f'<tr><td style="padding:8px 24px;color:{C_MUTED};font-size:13px">{more}</td></tr>'


def _range_label(start: date) -> str:
    end = date.fromordinal(start.toordinal() + WEEK_DAYS - 1)
    def f(d: date) -> str:
        return f"{WEEKDAYS[d.weekday()]} {d.day} {MONTHS[d.month - 1]}"
    return f"del {f(start)} al {f(end)}"


def _updates_html(updates: list[dict[str, Any]], by_id: dict[str, Race], totals: dict[str, int]) -> str:
    """`updates` ya recortados; `totals`, cuántos había de cada tipo antes de recortar."""
    rows, current = [], None
    for u in updates:
        if u["kind"] != current:
            current = u["kind"]
            shown = sum(1 for x in updates if x["kind"] == current)
            count = f"{shown} de {totals[current]}" if totals[current] > shown else str(shown)
            rows.append(f'<tr><td style="padding:10px 0 4px;font-size:13px;font-weight:700;color:{C_TEXT}">'
                        f'{u["icon"]} {html.escape(u["label"])} <span style="color:{C_MUTED};font-weight:400">'
                        f'({count})</span></td></tr>')
        detail = _change_text(u["change"], by_id)
        rows.append(
            f'<tr><td style="padding:5px 0;border-top:1px solid {C_LINE};font-size:14px">'
            f'{_change_name(u["change"], by_id)}<span style="color:{C_MUTED};font-size:13px"> · '
            f'{html.escape(u["race"].municipio)}{" · " + html.escape(detail) if detail else ""}</span></td></tr>'
        )
    return (f'<tr><td style="padding:4px 24px"><table role="presentation" width="100%" cellpadding="0" '
            f'cellspacing="0" style="background:{C_BG};border-radius:10px"><tr><td style="padding:6px 14px 10px">'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0">{"".join(rows)}</table>'
            f'</td></tr></table></td></tr>')


def build_newsletter(
    run_date: date, new: list[Race], region_id: str, region_name: str, site_url: str | None = None,
    week: list[Race] | None = None, updates: list[dict[str, Any]] | None = None,
    max_new: int = MAX_NEW, max_week: int = MAX_WEEK, max_updates: int = MAX_UPDATES,
) -> Newsletter:
    """Newsletter en HTML con el estilo del email del propietario, pero más corta:
    1) carreras nuevas (de la más cercana a la más lejana, como mucho `max_new`),
    2) las que se corren esta semana y 3) avisos de carreras que ya estaban."""
    e = html.escape
    week, updates = week or [], updates or []
    by_id = {r.race_id: r for r in [*new, *week, *(u["race"] for u in updates)]}
    new_ids = {r.race_id for r in new}
    n_new, n_week, n_upd = len(new), len(week), len(updates)
    iso = run_date.isocalendar()
    # Mira hacia delante: los 7 días desde la ejecución (los de «Esta semana»). Si sale un lunes,
    # coinciden con la semana ISO; el email del propietario, en cambio, cubre los 7 días anteriores.
    days = _short_range(run_date, date.fromordinal(run_date.toordinal() + WEEK_DAYS - 1))

    def kpi(value: int, label: str, color: str = C_TEXT) -> str:
        return (f'<td align="center" width="33%" style="padding:12px 4px;background:#ffffff;border-radius:10px">'
                f'<div style="font-size:26px;font-weight:800;color:{color};line-height:30px">{value}</div>'
                f'<div style="font-size:11px;color:{C_MUTED};text-transform:uppercase;letter-spacing:.4px">'
                f'{label}</div></td>')

    rows = [
        f'<tr><td style="background:{C_BRAND};background-image:linear-gradient(135deg,{C_BRAND},{C_BRAND_DARK});'
        f'padding:26px 24px 18px;border-radius:14px 14px 0 0">'
        f'<div style="font-size:12px;color:#99f6e4;font-weight:700;letter-spacing:1px;text-transform:uppercase">'
        f'🏃 Semana {iso.week} · {e(days)}</div>'
        f'<div style="font-size:24px;font-weight:800;color:#ffffff;margin-top:4px">Carreras en {e(region_name)}</div>'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="6" style="margin-top:14px"><tr>'
        f'{kpi(n_new, "nuevas", C_ACCENT)}{kpi(n_week, "esta semana")}{kpi(n_upd, "avisos")}'
        f'</tr></table></td></tr>'
    ]

    # 1) Nuevas: de la más cercana a la más lejana
    rows.append(_section_title("Carreras nuevas", n_new))
    if new:
        rows.append(_subtitle("Han aparecido esta semana. De la más cercana a la más lejana."))
        rows += [_race_row(race_card(r), compact=True) for r in new[:max_new]]
        if n_new > max_new:
            rows.append(_more(n_new - max_new, site_url))
    else:
        rows.append(_subtitle("Esta semana no ha aparecido ninguna carrera nueva."))

    # 2) Esta semana
    rows.append(_section_title("Esta semana", n_week))
    if week:
        rows.append(_subtitle(f"Se corren {_range_label(run_date)}."))
        cards = []
        for r in pick_upcoming(week, max_week):
            row = _upcoming_row(race_card(r))
            if r.race_id in new_ids:
                row = row.replace("</b><br>", "</b> " + _pill("Nueva", "#ffffff", C_ACCENT) + "<br>", 1)
            cards.append(row)
        rows.append('<tr><td style="padding:4px 24px"><table role="presentation" width="100%" cellpadding="0" '
                    'cellspacing="0">' + "".join(cards) + "</table></td></tr>")
        if n_week > max_week:
            rows.append(_more(n_week - max_week, site_url, UPCOMING_PRIORITY_NOTE[0].upper() + UPCOMING_PRIORITY_NOTE[1:]))
    else:
        rows.append(_subtitle(f"No hay carreras con fecha {_range_label(run_date)}."))

    # 3) Avisos de carreras que ya estaban
    if updates:
        rows.append(_section_title("Atento a estas", n_upd))
        rows.append(_subtitle("Carreras que ya conocías y han cambiado esta semana."))
        totals = {k: sum(1 for u in updates if u["kind"] == k) for k, _, _ in UPDATE_KINDS}
        rows.append(_updates_html(updates[:max_updates], by_id, totals))
        if n_upd > max_updates:
            rows.append(_more(n_upd - max_updates, site_url))

    if site_url:
        rows.append(f'<tr><td align="center" style="padding:28px 24px 8px">'
                    f'{_button(site_url, f"Ver todas las carreras de {region_name}")}</td></tr>')
    rows.append(f'<tr><td style="padding:16px 24px 24px;color:{C_MUTED};font-size:12px;line-height:17px" '
                f'align="center">Datos recogidos automáticamente de webs públicas de carreras. Comprueba siempre '
                f'los detalles en la web de cada carrera antes de inscribirte.</td></tr>')

    body = (
        f"{EDITOR_MODE}\n"
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:640px;'
        f'margin:0 auto;background:{C_CARD};border:1px solid {C_LINE};border-radius:14px;font-family:{FONT};'
        f'color:{C_TEXT};font-size:14px;text-align:left">' + "\n".join(rows) + "</table>"
    )
    if n_new:
        title = "1 carrera nueva" if n_new == 1 else f"{n_new} carreras nuevas"
    elif n_week:
        title = "Carreras de esta semana"
    else:
        title = "Novedades de carreras"
    return Newsletter(
        subject=f"{title} en {region_name} · semana {iso.week} ({days})",
        body=body,
        slug=f"{region_id}-{iso.year}-s{iso.week:02d}",
        region_id=region_id,
        total=n_new,
        week_total=n_week,
        updates_total=n_upd,
    )


def payload(nl: Newsletter, status: str) -> dict[str, Any]:
    if status not in STATUSES:
        raise NewsletterError(f"NEWSLETTER_STATUS debe ser uno de {STATUSES}, no {status!r}")
    return {
        "subject": nl.subject,
        "body": nl.body,
        "slug": nl.slug,
        "status": status,
        # Solo los suscriptores de esta región (el formulario de la web guarda metadata.region).
        "filters": {
            "filters": [{"field": "subscriber.metadata.region", "operator": "equals", "value": nl.region_id}],
            "groups": [],
            "predicate": "and",
        },
    }


def headers(api_key: str, status: str) -> dict[str, str]:
    h = {"Authorization": f"Token {api_key}", "X-API-Version": API_VERSION}
    if status == "about_to_send":
        # Buttondown no deja enviar por la API sin esta confirmación explícita
        # (error «sending_requires_confirmation»). Con «draft» no hace falta.
        h["X-Buttondown-Live-Dangerously"] = "true"
    return h


def create_email(nl: Newsletter, api_key: str, status: str, session: requests.Session | None = None) -> dict[str, Any]:
    """Crea el email en Buttondown. Con status «about_to_send» se envía en ese momento."""
    http = session or requests.Session()
    resp = http.post(
        f"{API_URL}/emails",
        headers=headers(api_key, status),
        json=payload(nl, status),
        timeout=30,
    )
    if resp.status_code >= 400:
        # Nunca se registra la clave: solo el código y el principio de la respuesta.
        raise NewsletterError(f"Buttondown respondió {resp.status_code}: {resp.text[:300]}")
    return resp.json()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Crea en Buttondown la newsletter semanal de una región.")
    parser.add_argument("--region", required=True)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--site-url", default=os.environ.get("SITE_URL"))
    parser.add_argument("--status", default=os.environ.get("NEWSLETTER_STATUS") or "draft", choices=STATUSES)
    parser.add_argument("--dry-run", action="store_true", help="No llama a Buttondown: guarda la vista previa")
    parser.add_argument("--preview-dir", type=Path, default=Path("newsletter-preview"))
    parser.add_argument("--require-date", default=None, help="Falla si la última ejecución no es de esta fecha")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    try:
        region = load_region(args.region, args.config)
        runs_path = args.data_dir / "runs.json"
        run = last_run(runs_path, args.region)
        if args.require_date and run["fecha"] != args.require_date:
            raise NewsletterError(f"La última ejecución es del {run['fecha']}, no del {args.require_date}")
        run_date = date.fromisoformat(run["fecha"])
        changes = week_changes(json.loads(runs_path.read_text(encoding="utf-8")), args.region)
        all_races = [s.race for s in read_master(args.data_dir / "races.csv")]
        new = new_races(changes, all_races, args.region)
        nl = build_newsletter(
            run_date, new, region.region_id, region.name, region_site_url(args.site_url, region.region_id),
            week=week_races(all_races, args.region, run_date),
            updates=race_updates(changes, all_races, args.region, run_date, skip={r.race_id for r in new}),
        )
        if args.dry_run:
            args.preview_dir.mkdir(parents=True, exist_ok=True)
            preview = (f'<!DOCTYPE html><html lang="es"><head><meta charset="utf-8"><title>{html.escape(nl.subject)}'
                       f'</title></head><body style="margin:0;padding:20px 8px;background:{C_BG}">'
                       f'<p style="font-family:{FONT};color:{C_MUTED};text-align:center">Asunto: '
                       f'{html.escape(nl.subject)}</p>{nl.body}</body></html>')
            (args.preview_dir / f"newsletter-{nl.slug}.html").write_text(preview, encoding="utf-8")
            print(f"Vista previa en {args.preview_dir}/newsletter-{nl.slug}.html · {nl.total} nuevas, "
                  f"{nl.week_total} esta semana, {nl.updates_total} avisos")
            return 0
        if nl.empty:
            print("Sin carreras nuevas, ni de esta semana, ni avisos: no se crea newsletter")
            return 0
        api_key = os.environ.get("BUTTONDOWN_API_KEY", "")
        if not api_key:
            raise NewsletterError("Falta BUTTONDOWN_API_KEY")
        created = create_email(nl, api_key, args.status)
        what = "enviada" if args.status == "about_to_send" else "creada como borrador"
        print(f"Newsletter {what} · {nl.subject} · id {created.get('id', '?')}")
        return 0
    except NewsletterError as exc:
        log.error("%s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
