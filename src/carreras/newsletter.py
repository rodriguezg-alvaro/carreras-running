"""Newsletter pública semanal (SPEC §12 bis).

A diferencia del email del propietario (`notify.py`), este va a los suscriptores: solo lleva las
carreras nuevas de la semana de una región, sin estado de fuentes ni costes.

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
from carreras.notify import MONTHS_LONG, last_run, race_card, region_site_url, week_changes
from carreras.store import read_master

log = logging.getLogger(__name__)

API_URL = "https://api.buttondown.com/v1"
API_VERSION = "2026-11-10"  # versión fijada: un cambio de la API no rompe el envío sin avisar
STATUSES = ("draft", "about_to_send")
MAX_RACES = 60  # el primer envío de una región puede traer muchas: el resto, en la web
TYPE_LABELS = {"asfalto": "asfalto", "trail": "montaña", "mixto": "mixto"}


class NewsletterError(RuntimeError):
    pass


@dataclass
class Newsletter:
    subject: str
    body: str  # Markdown
    slug: str
    region_id: str
    total: int


def new_races(changes: list[dict[str, Any]], races: list[Race], region_id: str) -> list[Race]:
    """Carreras nuevas y activas de la región, por fecha (las de solo mes, al final de su mes)."""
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


def _md(text: str) -> str:
    """Escapa lo que Markdown interpretaría en nombres que vienen de webs de terceros."""
    for ch in "\\`*_[]<>#|":
        text = text.replace(ch, "\\" + ch)
    return text


def _race_md(race: Race) -> str:
    card = race_card(race)
    name = f"**[{_md(card['nombre'])}]({card['url']})**" if card["url"] else f"**{_md(card['nombre'])}**"
    details = [card["fecha"], _md(card["municipio"]), card["distancias"]]
    if card["tipo"] in TYPE_LABELS:
        details.append(TYPE_LABELS[card["tipo"]])
    if card["precio"]:
        details.append(card["precio"])
    return f"{name}  \n{' · '.join(details)}"


def build_newsletter(
    run_date: date, races: list[Race], region_id: str, region_name: str, site_url: str | None = None,
    max_races: int = MAX_RACES,
) -> Newsletter:
    total = len(races)
    week = run_date.isocalendar()
    title = "1 carrera nueva" if total == 1 else f"{total} carreras nuevas"
    lines = [f"Esta semana hay **{title}** en {region_name}.", ""]
    month = None
    for r in races[:max_races]:
        key = (r.fecha_inicio.year, r.fecha_inicio.month)
        if key != month:
            month = key
            lines += [f"## {MONTHS_LONG[key[1] - 1].capitalize()} {key[0]}", ""]
        lines += [_race_md(r), ""]
    if total > max_races:
        lines += [f"Y {total - max_races} más en la web.", ""]
    if site_url:
        lines += [f"[Ver todas las carreras de {region_name} →]({site_url})", ""]
    lines.append("Comprueba siempre los detalles en la web de cada carrera antes de inscribirte.")
    return Newsletter(
        subject=f"{title.capitalize()} en {region_name} · semana {week.week}",
        body="\n".join(lines),
        slug=f"{region_id}-{week.year}-s{week.week:02d}",
        region_id=region_id,
        total=total,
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


def create_email(nl: Newsletter, api_key: str, status: str, session: requests.Session | None = None) -> dict[str, Any]:
    """Crea el email en Buttondown. Con status «about_to_send» se envía en ese momento."""
    http = session or requests.Session()
    resp = http.post(
        f"{API_URL}/emails",
        headers={"Authorization": f"Token {api_key}", "X-API-Version": API_VERSION},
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
        changes = week_changes(json.loads(runs_path.read_text(encoding="utf-8")), args.region, run_date)
        races = new_races(changes, [s.race for s in read_master(args.data_dir / "races.csv")], args.region)
        nl = build_newsletter(run_date, races, region.region_id, region.name,
                              region_site_url(args.site_url, region.region_id))
        if args.dry_run:
            args.preview_dir.mkdir(parents=True, exist_ok=True)
            (args.preview_dir / f"{nl.slug}.md").write_text(f"Asunto: {nl.subject}\n\n{nl.body}\n", encoding="utf-8")
            print(f"Vista previa en {args.preview_dir}/{nl.slug}.md · {nl.total} carreras nuevas")
            return 0
        if nl.total == 0:
            print("Sin carreras nuevas esta semana: no se crea newsletter")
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
