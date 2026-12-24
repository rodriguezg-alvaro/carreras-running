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
from datetime import date, timedelta
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from carreras import costs as costs_mod
from carreras.config import DEFAULT_CONFIG, load_region
from carreras.costs import CostReport
from carreras.models import Race
from carreras.normalize import categories
from carreras.store import read_master

log = logging.getLogger(__name__)

MAX_NEW_IN_EMAIL = 10  # para que el email pese poco: el resto, en la web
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

UPCOMING_DAYS = 7      # «Próximos días»: carreras de la semana que empieza
MAX_UPCOMING = 10
MAX_CHANGES = 10
# En «Próximos días», si hay más de MAX_UPCOMING, van primero las de estas categorías
# (las mismas que los filtros de la web, ver normalize.CATEGORIES).
RELEVANT_CATEGORIES = {"5K", "10K", "Media", "Maratón"}
CHANGE_GROUPS = [      # orden y aspecto de cada tipo de cambio; si hay más de MAX_CHANGES, manda este orden
    ("cancelada", "🚫", "Canceladas"),
    ("fecha_cambiada", "📅", "Fecha cambiada"),
    ("inscripcion_abierta", "🟢", "Inscripción abierta"),
    ("fecha_confirmada", "✅", "Fecha confirmada"),
    ("fecha_concretada", "📌", "Ya tiene día"),
    ("no_verificada", "❔", "Ya no aparecen en las fuentes"),
    ("reaparece", "↩️", "Vuelven a aparecer"),
    ("excluida", "✂️", "Excluidas a mano"),
    ("fusionada", "🔗", "Duplicados fusionados"),
]
TYPE_LABELS = {"asfalto": "Asfalto", "trail": "Trail", "mixto": "Mixto"}
REG_LABELS = {"abierta": "Inscripción abierta", "proximamente": "Inscripción próximamente",
              "cerrada": "Inscripción cerrada", "agotada": "Dorsales agotados"}

# Paleta (colores con fondo explícito para que el modo oscuro de los clientes no los invierta mal)
C_BRAND, C_BRAND_DARK, C_ACCENT = "#0f766e", "#134e4a", "#f97316"
C_TEXT, C_MUTED, C_LINE, C_BG, C_CARD = "#111827", "#6b7280", "#e5e7eb", "#f3f4f6", "#ffffff"
TYPE_COLORS = {"asfalto": ("#1e3a8a", "#dbeafe"), "trail": ("#7c2d12", "#ffedd5"), "mixto": ("#4c1d95", "#ede9fe")}
REG_COLORS = {"abierta": ("#166534", "#dcfce7"), "proximamente": ("#854d0e", "#fef9c3"),
              "cerrada": ("#4b5563", "#f3f4f6"), "agotada": ("#991b1b", "#fee2e2")}


def week_changes(runs: list[dict[str, Any]], region_id: str) -> list[dict[str, Any]]:
    """Cambios que aún no han salido en ningún email: los de la última ejecución de la región y los
    de las ejecuciones anteriores que se hicieron sin email (`"email": false`), hasta la última que
    sí lo envió.

    Así una ejecución a mano sin email no pierde sus novedades, y una carrera que ya salió como
    nueva en un email no vuelve a salir en el siguiente. Las ejecuciones antiguas, sin el campo
    `email`, cuentan como enviadas. Un mismo (carrera, tipo) se cuenta una vez: gana el más reciente.
    """
    own = [r for r in runs if r.get("region_id") == region_id]
    pending = own[-1:]
    for run in reversed(own[:-1]):
        if run.get("email", True):
            break
        pending.insert(0, run)
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for run in pending:
        for c in run.get("cambios", []):
            merged.pop((c["race_id"], c["kind"]), None)
            merged[(c["race_id"], c["kind"])] = c
    return list(merged.values())


def race_card(race: Race) -> dict[str, Any]:
    """Lo que el email muestra de una carrera (los textos ya formateados)."""
    line = race_line(race)
    d = race.fecha_inicio
    climbs = [f"{fmt_km(k)} +{m} m" for k, m in sorted(race.desnivel_positivo_m.items()) if m]
    return {
        **line,
        "dia": "?" if race.fecha_precision == "mes" else str(d.day),
        "mes": MONTHS[d.month - 1].upper(),
        "semana": "" if race.fecha_precision == "mes" else WEEKDAYS[d.weekday()],
        "hora": race.hora_salida or "",
        "tipo": race.tipo.value,
        "inscripcion": race.inscripcion_estado.value,
        "distancias_lista": [fmt_km(k) for k in race.distancias_km],
        "desnivel": " · ".join(climbs),
        "prevista": race.fecha_precision == "dia" and not race.fecha_confirmada,
        "mes_largo": f"{MONTHS_LONG[d.month - 1].capitalize()} {d.year}",
    }


def build_email(
    run: dict[str, Any],
    races: list[Race],
    region_name: str,
    site_url: str | None = None,
    max_new: int = MAX_NEW_IN_EMAIL,
    changes: list[dict[str, Any]] | None = None,
    max_upcoming: int = MAX_UPCOMING,
    max_changes: int = MAX_CHANGES,
    costs: CostReport | None = None,
) -> Email:
    by_id = {r.race_id: r for r in races}
    run_date = date.fromisoformat(run["fecha"])
    changes = run.get("cambios", []) if changes is None else changes

    new = sorted(
        (by_id[c["race_id"]] for c in changes
         if c["kind"] == "nueva" and c["race_id"] in by_id and by_id[c["race_id"]].estado == "activa"),
        # dentro de cada mes, las que aún no tienen día van al final
        key=lambda r: (r.fecha_inicio.year, r.fecha_inicio.month, r.fecha_precision == "mes", r.fecha_inicio, r.nombre),
    )
    upcoming = sorted(
        (r for r in races
         if r.region_id == run["region_id"] and r.estado == "activa" and r.fecha_precision == "dia"
         and 0 <= (r.fecha_inicio - run_date).days < UPCOMING_DAYS),
        key=lambda r: (r.fecha_inicio, r.hora_salida or "99", r.nombre),
    )
    groups, room, changes_total = [], max_changes, 0
    for kind, icon, title in CHANGE_GROUPS:
        items = [c for c in changes if c["kind"] == kind]
        items.sort(key=lambda c: (by_id[c["race_id"]].fecha_inicio if c["race_id"] in by_id else date.max,
                                  c.get("nombre", "")))
        changes_total += len(items)
        if items and room > 0:
            groups.append({"kind": kind, "icon": icon, "title": title, "items": items[:room], "total": len(items)})
            room -= len(groups[-1]["items"])

    ctx = {
        "region": region_name,
        "run_date": run_date,
        "new": [race_card(r) for r in new[:max_new]],
        "new_total": len(new),
        "upcoming": [race_card(r) for r in pick_upcoming(upcoming, max_upcoming)],
        "upcoming_total": len(upcoming),
        "groups": groups,
        "changes_total": changes_total,
        "changes_shown": sum(len(g["items"]) for g in groups),
        "by_id": by_id,
        "sources": _source_rows(run.get("fuentes", {})),
        "run": run,
        "site_url": site_url,
        "costs": costs,
    }
    subject = make_subject(region_name, run_date)
    return Email(subject=subject, text=_text(ctx), html=_html(ctx))


UPCOMING_PRIORITY_NOTE = "primero salen las de 5K, 10K, media y maratón"


def _group_count(g: dict[str, Any]) -> str:
    return f"{len(g['items'])} de {g['total']}" if g["total"] > len(g["items"]) else str(g["total"])


def is_relevant(race: Race) -> bool:
    """¿Tiene alguna distancia de las que más se buscan (5K, 10K, media, maratón)?"""
    return bool(RELEVANT_CATEGORIES & set(categories(race.distancias_km)))


def pick_upcoming(races: list[Race], limit: int) -> list[Race]:
    """Hasta `limit` carreras: primero las de distancias relevantes, luego el resto; por fecha."""
    if len(races) <= limit:
        return races
    chosen = sorted(races, key=lambda r: not is_relevant(r))[:limit]  # sorted es estable: mantiene la fecha
    keep = {id(r) for r in chosen}
    return [r for r in races if id(r) in keep]


def covered_days(run_date: date, days: int = 7) -> tuple[date, date]:
    """Los días que cubre el email: los `days` días que acaban el día de la ejecución."""
    return run_date - timedelta(days=days - 1), run_date


def _short_range(start: date, end: date) -> str:
    """«15-21 dic», «28 dic - 3 ene»."""
    if (start.year, start.month) == (end.year, end.month):
        return f"{start.day}-{end.day} {MONTHS[end.month - 1]}"
    return f"{start.day} {MONTHS[start.month - 1]} - {end.day} {MONTHS[end.month - 1]}"


def make_subject(region_name: str, run_date: date) -> str:
    """«Update Comunidad de Madrid - Semana 51 (15-21 dic)».

    El número es la semana ISO del día central del periodo cubierto, para que cuadre con las
    fechas: la ejecución del lunes 21 cubre del martes 15 al lunes 21, que es la semana 51.
    """
    start, end = covered_days(run_date)
    week = (start + timedelta(days=3)).isocalendar().week
    return f"Update {region_name} - Semana {week} ({_short_range(start, end)})"


def fmt_money(amount: float, currency: str = "USD") -> str:
    text = f"{amount:,.3f}" if 0 < amount < 0.1 else f"{amount:,.2f}"
    text = text.replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{text} €" if currency == "EUR" else f"{text} {currency}"


def fmt_duration(seconds: int) -> str:
    m, s = divmod(seconds, 60)
    return f"{m} min {s:02d} s" if m else f"{s} s"


def _cost_rows(report: CostReport) -> list[dict[str, str]]:
    rows = []
    for c in report.recent:
        d = c.started.date()
        rows.append({
            "fecha": f"{WEEKDAYS[d.weekday()]} {d.day} {MONTHS[d.month - 1]} {d.year}",
            "region": c.region_id or "—",
            "origen": "programada" if c.event == "schedule" else "manual",
            "fecha_corta": f"{WEEKDAYS[d.weekday()]} {d.day} {MONTHS[d.month - 1]}",
            "duracion": fmt_duration(c.duration_s) + (" (en curso)" if c.in_progress else ""),
            "duracion_corta": f"{c.duration_s // 60}:{c.duration_s % 60:02d}" + ("*" if c.in_progress else ""),
            "minutos": str(c.minutes),
            "coste": fmt_money(c.cost, report.currency),
        })
    return rows


def _cost_note(report: CostReport) -> str:
    rate = f"{report.usd_per_minute:g}".replace(".", ",")
    note = (f"Minutos facturables: cada job se redondea hacia arriba al minuto. Tarifa de GitHub: {rate} USD"
            f"/min (runner Linux de 2 núcleos).")
    if report.usd_per_eur and report.fx_date:
        fx = f"{report.usd_per_eur:g}".replace(".", ",")
        d = date.fromisoformat(report.fx_date)
        note += f" Pasado a euros con el cambio del BCE del {d.day:02d}/{d.month:02d}/{d.year} (1 € = {fx} USD)."
    if report.public_repo:
        note += (" El repositorio es público, así que GitHub no cobra estos minutos: el coste real es 0 y la"
                 " cifra es lo que costaría en un repositorio privado.")
    return note


KIND_LABELS = {"oficial": "web oficial", "inscripcion": "plataforma de inscripción",
               "agregador": "agregador", "editorial": "editorial"}
STATE_STYLE = {  # estado → (texto, color del texto, fondo)
    "ok": ("Funciona", "#166534", "#dcfce7"),
    "error": ("Error", "#991b1b", "#fee2e2"),
    "bloqueada": ("Bloqueada", "#9a3412", "#ffedd5"),
    "sin_adaptador": ("Sin adaptador", "#4b5563", "#e5e7eb"),
    "pais_no_soportado": ("País no soportado", "#4b5563", "#e5e7eb"),
}


def _source_items(sources: dict[str, Any]) -> list[dict[str, Any]]:
    """Fuentes con su nombre legible, tipo, estado normalizado, carreras y error."""
    from carreras.sources import REGISTRY

    items = []
    for source_id, info in sources.items():
        status = info.get("estado", "")
        error = (info.get("error") or "")[:200]
        if status == "error" and error.startswith(("BlockedBySite", "RobotsDisallowed")):
            status = "bloqueada"
        cls = REGISTRY.get(source_id)
        kind = getattr(cls, "kind", None)
        items.append({
            "id": source_id,
            "name": getattr(cls, "name", None) or source_id,
            "kind": KIND_LABELS.get(getattr(kind, "value", kind) or "", ""),
            "status": status,
            "count": int(info.get("carreras") or 0) if status == "ok" else 0,
            "error": error,
        })
    return items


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


def _sources_ok(ctx) -> tuple[int, int]:
    states = [s for _, s, _ in ctx["sources"]]
    counted = [s for s in states if not s.startswith("—")]
    return sum(s == SOURCE_STATES["ok"] for s in counted), len(counted)


def _change_text(c: dict[str, Any], by_id: dict[str, Race]) -> str:
    """Detalle legible de un cambio (fechas ISO → «dom 21 feb»)."""
    detail = c.get("detail") or ""
    if c["kind"] in ("fecha_cambiada", "fecha_confirmada", "fecha_concretada"):
        def nice(token: str) -> str:
            try:
                d = date.fromisoformat(token)
            except ValueError:
                return token
            return f"{WEEKDAYS[d.weekday()]} {d.day} {MONTHS[d.month - 1]} {d.year}"
        detail = " ".join(nice(t) for t in detail.split(" "))
    elif c["kind"] == "fusionada":
        target = by_id.get(detail)
        detail = f"con «{target.nombre}»" if target else ""
    elif c["kind"] == "inscripcion_abierta":
        race = by_id.get(c["race_id"])
        detail = fmt_date(race.fecha_inicio) if race else ""
    return detail


def _change_name(c: dict[str, Any], by_id: dict[str, Race]) -> str:
    name = html.escape(c["nombre"])
    race = by_id.get(c["race_id"])
    url = best_url(race) if race and c["kind"] != "fusionada" else None
    if url:
        return f'<a href="{html.escape(url, quote=True)}" style="color:{C_TEXT}">{name}</a>'
    return name


def _week_label(d: date) -> str:
    start, _ = covered_days(d)
    if start.month == d.month:
        return f"del {start.day} al {d.day} de {MONTHS_LONG[d.month - 1]} de {d.year}"
    return f"del {start.day} de {MONTHS_LONG[start.month - 1]} al {d.day} de {MONTHS_LONG[d.month - 1]} de {d.year}"


# ----------------------------------------------------------------- texto plano


def _text(ctx) -> str:
    run, site_url = ctx["run"], ctx["site_url"]
    ok, total = _sources_ok(ctx)
    out = [
        f"CARRERAS DE RUNNING · {ctx['region'].upper()}",
        f"Semana {_week_label(ctx['run_date'])}",
        "",
        f"{ctx['new_total']} nuevas · {ctx['changes_total']} cambios · {ctx['upcoming_total']} en los próximos"
        f" {UPCOMING_DAYS} días · fuentes {ok}/{total} ok",
        "",
    ]

    def race_txt(r: dict[str, Any]) -> list[str]:
        bits = [r["fecha"] + (f" {r['hora']}" if r["hora"] else ""), r["municipio"], r["distancias"]]
        if r["tipo"] in TYPE_LABELS:
            bits.append(TYPE_LABELS[r["tipo"]].lower())
        if r["precio"]:
            bits.append(r["precio"])
        if r["inscripcion"] in REG_LABELS:
            bits.append(REG_LABELS[r["inscripcion"]].lower())
        lines = [f"- {r['nombre']}", "  " + " · ".join(bits)]
        if r["url"]:
            lines.append(f"  {r['url']}")
        return lines

    out.append(f"== CARRERAS NUEVAS ({ctx['new_total']}) ==")
    if not ctx["new"]:
        out.append("Esta semana no hay carreras nuevas.")
    month = None
    for r in ctx["new"]:
        if r["mes_largo"] != month:
            month = r["mes_largo"]
            out += ["", month.upper()]
        out += race_txt(r)
    hidden = ctx["new_total"] - len(ctx["new"])
    if hidden:
        out.append(f"… y {hidden} más" + (f" en {site_url}" if site_url else " en la web"))

    out += ["", f"== CAMBIOS ({ctx['changes_total']}) =="]
    if not ctx["groups"]:
        out.append("Sin cambios relevantes.")
    for g in ctx["groups"]:
        out.append(f"{g['title']} ({_group_count(g)})")
        for c in g["items"]:
            detail = _change_text(c, ctx["by_id"])
            out.append(f"- {c['nombre']}" + (f" ({detail})" if detail else ""))
    if ctx["changes_total"] > ctx["changes_shown"]:
        out.append(f"… y {ctx['changes_total'] - ctx['changes_shown']} cambios más en la web")
    out.append("")
    out.append(f"== PRÓXIMOS {UPCOMING_DAYS} DÍAS ({ctx['upcoming_total']}) ==")
    if not ctx["upcoming"]:
        out.append("No hay carreras en los próximos días.")
    for r in ctx["upcoming"]:
        out += race_txt(r)
    if ctx["upcoming_total"] > len(ctx["upcoming"]):
        out.append(f"… y {ctx['upcoming_total'] - len(ctx['upcoming'])} más en la web ({UPCOMING_PRIORITY_NOTE})")

    out += ["", "== FUENTES =="]
    for source_id, state, extra in ctx["sources"]:
        out.append(f"- {source_id}: {state}" + (f" · {extra}" if extra else ""))
    out += [
        "",
        f"Tras deduplicar: {run.get('tras_deduplicar', 0)} · publicadas en la web: {run.get('publicadas', 0)}"
        f" · total en el dato maestro: {run.get('total_maestro', 0)}",
    ]
    if site_url:
        out.append(f"Web y Excel: {site_url}")
    report = ctx["costs"]
    if report is not None:
        out += ["", "== SOLO PARA TI · COSTE DE LAS EJECUCIONES =="]
        if report.errors:
            out.append("No se han podido leer los costes de GitHub Actions esta semana.")
        else:
            for r in _cost_rows(report):
                out.append(f"- {r['fecha']} · {r['region']} ({r['origen']}) · {r['duracion']} · "
                           f"{r['minutos']} min · {r['coste']}")
            since = report.since.date().strftime("%d/%m/%Y") if report.since else "—"
            avg_min = f"{report.average_minutes:.1f}".replace(".", ",")
            out.append(f"Media de todo el periodo ({report.runs_count} ejecuciones desde el {since}): "
                       f"{fmt_money(report.average_cost, report.currency)} por ejecución ({avg_min} min) · "
                       f"total {fmt_money(report.total_cost, report.currency)}")
            out.append(_cost_note(report))
    return "\n".join(out) + "\n"


# ----------------------------------------------------------------- HTML
# HTML de email: tablas y estilos en línea (Gmail y Outlook ignoran <style>, flexbox y grid).

FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"


def _pill(text: str, fg: str, bg: str) -> str:
    return (f'<span style="display:inline-block;padding:2px 8px;margin:2px 4px 2px 0;border-radius:999px;'
            f'background:{bg};color:{fg};font-size:12px;line-height:16px;font-weight:600;white-space:nowrap">'
            f'{html.escape(text)}</span>')


def _section_title(title: str, count: int | None = None, note: str = "") -> str:
    badge = (f' <span style="display:inline-block;min-width:20px;padding:1px 8px;border-radius:999px;'
             f'background:{C_BRAND};color:#ffffff;font-size:13px;text-align:center">{count}</span>'
             if count is not None else "")
    sub = f'<div style="color:{C_MUTED};font-size:13px;margin-top:2px">{note}</div>' if note else ""
    return (f'<tr><td style="padding:28px 24px 8px"><div style="font-size:18px;font-weight:700;color:{C_TEXT}">'
            f'{html.escape(title)}{badge}</div>{sub}</td></tr>')


def _race_row(r: dict[str, Any], compact: bool = False) -> str:
    e = html.escape
    name = e(r["nombre"])
    if r["url"]:
        name = f'<a href="{e(r["url"], quote=True)}" style="color:{C_TEXT};text-decoration:none">{name}</a>'
    meta = [e(r["municipio"])]
    if r["hora"]:
        meta.append(f"{e(r['hora'])} h")
    if r["prevista"]:
        meta.append('<span style="color:#b45309">fecha prevista</span>')
    if r["dia"] == "?":
        meta.append('<span style="color:#b45309">día sin confirmar</span>')
    chips = "".join(_pill(d, C_BRAND_DARK, "#ccfbf1") for d in r["distancias_lista"]) or _pill(
        "distancia sin confirmar", C_MUTED, C_BG)
    if r["tipo"] in TYPE_COLORS:
        chips += _pill(TYPE_LABELS[r["tipo"]], *TYPE_COLORS[r["tipo"]])
    if r["inscripcion"] in REG_COLORS and not compact:
        chips += _pill(REG_LABELS[r["inscripcion"]], *REG_COLORS[r["inscripcion"]])
    extra = []
    if r["precio"]:
        extra.append(f'<b style="color:{C_TEXT}">{e(r["precio"])}</b>')
    if r["desnivel"] and not compact:
        extra.append(f"⛰️ {e(r['desnivel'])}")
    extra_html = (f'<div style="font-size:13px;color:{C_MUTED};margin-top:4px">{" · ".join(extra)}</div>'
                  if extra else "")
    date_box = (
        f'<td width="56" valign="top" style="padding:12px 0 12px 0">'
        f'<table role="presentation" cellpadding="0" cellspacing="0" width="52" style="border-collapse:separate;'
        f'border:1px solid {C_LINE};border-radius:10px;background:#ffffff">'
        f'<tr><td align="center" style="background:{C_ACCENT};color:#ffffff;font-size:10px;font-weight:700;'
        f'letter-spacing:.5px;padding:2px 0;border-radius:9px 9px 0 0">{e(r["mes"])}</td></tr>'
        f'<tr><td align="center" style="font-size:20px;font-weight:800;color:{C_TEXT};line-height:24px;'
        f'padding-top:2px">{e(r["dia"])}</td></tr>'
        f'<tr><td align="center" style="font-size:10px;color:{C_MUTED};padding-bottom:3px">{e(r["semana"])}'
        f'&nbsp;</td></tr></table></td>'
    )
    return (
        f'<tr><td style="padding:0 24px"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        f'style="border-bottom:1px solid {C_LINE}"><tr>{date_box}'
        f'<td valign="top" style="padding:12px 0 12px 12px">'
        f'<div style="font-size:15px;font-weight:700;line-height:20px">{name}</div>'
        f'<div style="font-size:13px;color:{C_MUTED};margin:2px 0 4px">📍 {" · ".join(meta)}</div>'
        f'<div>{chips}</div>{extra_html}</td></tr></table></td></tr>'
    )


def _upcoming_row(r: dict[str, Any]) -> str:
    e = html.escape
    name = e(r["nombre"])
    if r["url"]:
        name = f'<a href="{e(r["url"], quote=True)}" style="color:{C_TEXT};text-decoration:none">{name}</a>'
    when = f"{r['semana']} {r['dia']}" + (f"<br>{e(r['hora'])}" if r["hora"] else "")
    dists = ", ".join(r["distancias_lista"]) or "?"
    kind = f" · {TYPE_LABELS[r['tipo']].lower()}" if r["tipo"] in TYPE_LABELS else ""
    return (
        f'<tr><td width="58" valign="top" style="padding:7px 8px 7px 0;border-top:1px solid {C_LINE};'
        f'font-size:12px;font-weight:700;color:{C_ACCENT};line-height:15px;white-space:nowrap">{when}</td>'
        f'<td valign="top" style="padding:7px 0;border-top:1px solid {C_LINE};font-size:14px;line-height:18px">'
        f'<b>{name}</b><br><span style="font-size:12px;color:{C_MUTED}">{e(r["municipio"])} · {e(dists)}{kind}'
        f'{" · " + e(r["precio"]) if r["precio"] else ""}</span></td></tr>'
    )


def _costs_html(report: CostReport) -> str:
    e = html.escape
    th = (f'style="padding:6px 8px;text-align:left;font-size:11px;color:{C_MUTED};text-transform:uppercase;'
          f'letter-spacing:.4px;border-bottom:1px solid {C_LINE}"')
    thr = th.replace("text-align:left", "text-align:right")
    td = f'style="padding:6px 8px;font-size:13px;border-bottom:1px solid {C_LINE}"'
    tdr = f'style="padding:6px 8px;font-size:13px;border-bottom:1px solid {C_LINE};text-align:right;white-space:nowrap"'
    head = (f'<div style="font-size:12px;font-weight:700;color:#5b21b6;text-transform:uppercase;letter-spacing:.6px">'
            f'🔒 Solo para ti</div><div style="font-size:16px;font-weight:700;color:{C_TEXT};margin:2px 0 10px">'
            f'Coste de las ejecuciones</div>')
    if report.errors:
        body = (f'<div style="font-size:13px;color:{C_MUTED}">No se han podido leer los costes de GitHub Actions '
                f'esta semana.</div>')
    else:
        trs = "".join(
            f'<tr><td {td}>{e(r["fecha_corta"])}<br><span style="color:{C_MUTED};font-size:11px">'
            f'{e(r["region"])} · {e(r["origen"])}</span></td><td {tdr}>{e(r["duracion_corta"])}</td>'
            f'<td {tdr}>{e(r["minutos"])}</td><td {tdr}><b>{e(r["coste"])}</b></td></tr>'
            for r in _cost_rows(report)
        )
        since = report.since.date().strftime("%d/%m/%Y") if report.since else "—"
        avg_min = f"{report.average_minutes:.1f}".replace(".", ",")
        body = (
            f'<div style="font-size:13px;font-weight:700;margin-bottom:4px">Últimas {len(report.recent)} ejecuciones'
            f'</div><table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#ffffff;'
            f'border-radius:8px"><tr><th {th}>Ejecución</th><th {thr}>Duración</th>'
            f'<th {thr}>Min</th><th {thr}>Coste</th></tr>{trs}</table>'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="6" style="margin-top:10px"><tr>'
            f'<td width="50%" style="background:#ffffff;border-radius:8px;padding:10px 12px">'
            f'<div style="font-size:11px;color:{C_MUTED};text-transform:uppercase;letter-spacing:.4px">'
            f'Media por ejecución</div><div style="font-size:20px;font-weight:800;color:#5b21b6">'
            f'{e(fmt_money(report.average_cost, report.currency))}</div><div style="font-size:12px;color:{C_MUTED}">'
            f'{avg_min} min · {report.runs_count} ejecuciones desde el {since}</div></td>'
            f'<td width="50%" style="background:#ffffff;border-radius:8px;padding:10px 12px">'
            f'<div style="font-size:11px;color:{C_MUTED};text-transform:uppercase;letter-spacing:.4px">'
            f'Total del periodo</div><div style="font-size:20px;font-weight:800;color:{C_TEXT}">'
            f'{e(fmt_money(report.total_cost, report.currency))}</div><div style="font-size:12px;color:{C_MUTED}">'
            f'{report.total_minutes} min facturables</div></td></tr></table>'
            f'<div style="font-size:12px;color:{C_MUTED};margin-top:8px;line-height:17px">'
            f'{"* En curso: cuenta lo que lleva hasta el envío del email. " if any(c.in_progress for c in report.recent) else ""}'
            f'{e(_cost_note(report))}</div>'
        )
    return (f'<tr><td style="padding:0 24px 28px"><table role="presentation" width="100%" cellpadding="0" '
            f'cellspacing="0" style="background:#f5f3ff;border:1px solid #ddd6fe;border-radius:12px"><tr>'
            f'<td style="padding:16px">{head}{body}</td></tr></table></td></tr>')


def _sources_html(ctx) -> str:
    e = html.escape
    run = ctx["run"]
    # primero las que fallan; después, de más a menos carreras
    items = sorted(_source_items(run.get("fuentes", {})), key=lambda i: (i["status"] == "ok", -i["count"]))
    ok, total = _sources_ok(ctx)
    top = max((i["count"] for i in items), default=0) or 1
    all_ok = ok == total
    summary_fg, summary_bg = ("#166534", "#dcfce7") if all_ok else ("#991b1b", "#fee2e2")
    summary = "Todas funcionan" if all_ok else f"{total - ok} con problemas"

    def row(i: dict[str, Any]) -> str:
        label, fg, bg = STATE_STYLE.get(i["status"], (i["status"], C_MUTED, C_BG))
        kind = (f'<div style="font-size:11px;color:{C_MUTED};margin:1px 0 0 18px">{e(i["kind"]).capitalize()}</div>'
                if i["kind"] else "")
        if i["status"] == "ok":
            pct = max(2, round(100 * i["count"] / top))
            bar = (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-top:6px">'
                   f'<tr><td width="{pct}%" style="height:6px;background:{C_BRAND};border-radius:3px;font-size:0;'
                   f'line-height:0">&nbsp;</td><td width="{100 - pct}%" style="height:6px;font-size:0;line-height:0">'
                   f'&nbsp;</td></tr></table>')
            right = (f'<div style="font-size:18px;font-weight:800;color:{C_TEXT};line-height:20px">{i["count"]}</div>'
                     f'<div style="font-size:11px;color:{C_MUTED}">carreras</div>')
        else:
            bar = (f'<div style="font-size:12px;color:{fg};margin-top:4px;line-height:16px">{e(i["error"])}</div>'
                   if i["error"] else "")
            right = (f'<span style="display:inline-block;padding:2px 8px;border-radius:999px;background:{bg};'
                     f'color:{fg};font-size:11px;font-weight:700;white-space:nowrap">{e(label)}</span>')
        dot = f'<span style="color:{"#16a34a" if i["status"] == "ok" else fg};font-size:14px">●</span>'
        return (
            f'<tr><td valign="top" style="padding:10px 0;border-top:1px solid {C_LINE}">'
            f'<div style="font-size:14px;font-weight:700;color:{C_TEXT}">{dot} {e(i["name"])}</div>{kind}{bar}</td>'
            f'<td width="76" align="right" valign="top" style="padding:10px 0 10px 12px;border-top:1px solid {C_LINE}">'
            f'{right}</td></tr>'
        )

    def tile(value: Any, label: str) -> str:
        return (f'<td width="33%" align="center" style="background:{C_BG};border-radius:8px;padding:10px 4px">'
                f'<div style="font-size:18px;font-weight:800;color:{C_TEXT}">{value}</div>'
                f'<div style="font-size:11px;color:{C_MUTED};line-height:14px">{label}</div></td>')

    found = sum(i["count"] for i in items)
    return (
        f'<tr><td style="padding:24px 24px 20px"><table role="presentation" width="100%" cellpadding="0" '
        f'cellspacing="0" style="border:1px solid {C_LINE};border-radius:12px;background:#ffffff"><tr>'
        f'<td style="padding:16px">'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>'
        f'<td style="font-size:16px;font-weight:700;color:{C_TEXT}">📡 Fuentes</td>'
        f'<td align="right"><span style="display:inline-block;padding:3px 10px;border-radius:999px;'
        f'background:{summary_bg};color:{summary_fg};font-size:12px;font-weight:700">{ok}/{total} · {summary}'
        f'</span></td></tr></table>'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-top:8px">'
        f'{"".join(row(i) for i in items)}</table>'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="6" style="margin-top:8px"><tr>'
        f'{tile(found, "encontradas en las fuentes")}{tile(run.get("tras_deduplicar", 0), "tras quitar duplicados")}'
        f'{tile(run.get("publicadas", 0), "publicadas en la web")}</tr></table>'
        f'<div style="font-size:11px;color:{C_MUTED};margin-top:6px;line-height:15px">Las fuentes se solapan y '
        f'algunas traen carreras de fuera de la región: por eso «encontradas» es mayor que el resultado. '
        f'Total en el dato maestro: {run.get("total_maestro", 0)}.</div>'
        f'</td></tr></table></td></tr>'
    )


def _button(url: str, label: str) -> str:
    return (f'<a href="{html.escape(url, quote=True)}" style="display:inline-block;padding:12px 22px;'
            f'background:{C_ACCENT};color:#ffffff;border-radius:8px;font-weight:700;font-size:15px;'
            f'text-decoration:none">{html.escape(label)}</a>')


def _html(ctx) -> str:
    e = html.escape
    run, site_url = ctx["run"], ctx["site_url"]
    ok, total = _sources_ok(ctx)
    n_new, n_chg, n_up = ctx["new_total"], ctx["changes_total"], ctx["upcoming_total"]
    preheader = (f"{n_new} nuevas, {n_chg} cambios y {n_up} carreras en los próximos {UPCOMING_DAYS} días"
                 f" en {ctx['region']}.")

    def kpi(value: Any, label: str, color: str = C_TEXT) -> str:
        return (f'<td align="center" width="25%" style="padding:12px 4px;background:#ffffff;border-radius:10px">'
                f'<div style="font-size:26px;font-weight:800;color:{color};line-height:30px">{value}</div>'
                f'<div style="font-size:11px;color:{C_MUTED};text-transform:uppercase;letter-spacing:.4px">'
                f'{label}</div></td>')

    src_color = "#166534" if ok == total else "#b91c1c"
    rows: list[str] = [
        # Cabecera
        f'<tr><td style="background:{C_BRAND};background-image:linear-gradient(135deg,{C_BRAND},{C_BRAND_DARK});'
        f'padding:28px 24px 20px;border-radius:14px 14px 0 0">'
        f'<div style="font-size:12px;color:#99f6e4;font-weight:700;letter-spacing:1px;text-transform:uppercase">'
        f'🏃 Resumen semanal</div>'
        f'<div style="font-size:26px;font-weight:800;color:#ffffff;margin-top:4px">'
        f'Carreras en {e(ctx["region"])}</div>'
        f'<div style="font-size:14px;color:#ccfbf1;margin-top:4px">Semana {e(_week_label(ctx["run_date"]))}</div>'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="6" style="margin-top:16px"><tr>'
        f'{kpi(n_new, "nuevas", C_ACCENT)}{kpi(n_chg, "cambios")}{kpi(n_up, f"próx. {UPCOMING_DAYS} días")}'
        f'{kpi(f"{ok}/{total}", "fuentes ok", src_color)}</tr></table></td></tr>'
    ]

    # Nuevas, agrupadas por mes
    rows.append(_section_title("Carreras nuevas", n_new, "Han aparecido esta semana en alguna fuente."))
    if ctx["new"]:
        month = None
        for r in ctx["new"]:
            if r["mes_largo"] != month:
                month = r["mes_largo"]
                rows.append(f'<tr><td style="padding:14px 24px 2px;font-size:12px;font-weight:700;color:{C_BRAND};'
                            f'text-transform:uppercase;letter-spacing:.8px">{e(month)}</td></tr>')
            rows.append(_race_row(r))
        hidden = n_new - len(ctx["new"])
        if hidden:
            more = f"… y {hidden} más"
            if site_url:
                more += f' en <a href="{e(site_url, quote=True)}" style="color:{C_BRAND}">la web</a>'
            rows.append(f'<tr><td style="padding:8px 24px;color:{C_MUTED};font-size:13px">{more}</td></tr>')
    else:
        rows.append(f'<tr><td style="padding:4px 24px;color:{C_MUTED}">Esta semana no hay carreras nuevas.</td></tr>')

    # Cambios
    rows.append(_section_title("Cambios", n_chg))
    if ctx["groups"]:
        for g in ctx["groups"]:
            items = "".join(
                f'<tr><td style="padding:5px 0;border-top:1px solid {C_LINE};font-size:14px">'
                f'{_change_name(c, ctx["by_id"])}'
                + (f'<span style="color:{C_MUTED};font-size:13px"> · {e(_change_text(c, ctx["by_id"]))}</span>'
                   if _change_text(c, ctx["by_id"]) else "")
                + "</td></tr>"
                for c in g["items"]
            )
            rows.append(
                f'<tr><td style="padding:6px 24px"><table role="presentation" width="100%" cellpadding="0" '
                f'cellspacing="0" style="background:{C_BG};border-radius:10px"><tr><td style="padding:10px 14px">'
                f'<div style="font-weight:700;font-size:14px;margin-bottom:4px">{g["icon"]} {e(g["title"])} '
                f'<span style="color:{C_MUTED};font-weight:400">({_group_count(g)})</span></div>'
                f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0">{items}</table>'
                f'</td></tr></table></td></tr>'
            )
        if ctx["changes_total"] > ctx["changes_shown"]:
            rows.append(f'<tr><td style="padding:8px 24px;color:{C_MUTED};font-size:13px">'
                        f'… y {ctx["changes_total"] - ctx["changes_shown"]} cambios más en la web</td></tr>')
    else:
        rows.append(f'<tr><td style="padding:4px 24px;color:{C_MUTED}">Sin cambios relevantes.</td></tr>')

    # Próximos días (compacto)
    rows.append(_section_title(f"Próximos {UPCOMING_DAYS} días", n_up, "Las que se corren esta semana."))
    if ctx["upcoming"]:
        rows.append('<tr><td style="padding:4px 24px"><table role="presentation" width="100%" cellpadding="0" '
                    'cellspacing="0">' + "".join(_upcoming_row(r) for r in ctx["upcoming"]) + "</table></td></tr>")
        if n_up > len(ctx["upcoming"]):
            rows.append(f'<tr><td style="padding:8px 24px;color:{C_MUTED};font-size:13px">'
                        f'… y {n_up - len(ctx["upcoming"])} más en la web. {UPCOMING_PRIORITY_NOTE[0].upper() + UPCOMING_PRIORITY_NOTE[1:]}.'
                        f'</td></tr>')
    else:
        rows.append(f'<tr><td style="padding:4px 24px;color:{C_MUTED}">No hay carreras en los próximos días.</td></tr>')

    # Botón
    if site_url:
        rows.append(f'<tr><td align="center" style="padding:28px 24px 8px">'
                    f'{_button(site_url, "Ver todas las carreras y el Excel")}</td></tr>')

    # Pie: fuentes y cifras
    rows.append(_sources_html(ctx))

    # Solo para el propietario: coste de las ejecuciones
    report = ctx["costs"]
    if report is not None:
        rows.append(_costs_html(report))

    return (
        '<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="color-scheme" content="light"><meta name="supported-color-schemes" content="light">'
        f'<title>{e(ctx["region"])}</title></head>'
        f'<body style="margin:0;padding:0;background:{C_BG}">'
        f'<div style="display:none;max-height:0;overflow:hidden;opacity:0">{e(preheader)}</div>'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{C_BG}">'
        f'<tr><td align="center" style="padding:20px 8px">'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:640px;'
        f'background:{C_CARD};border-radius:14px;font-family:{FONT};color:{C_TEXT};font-size:14px">'
        + "\n".join(rows)
        + '</table></td></tr></table></body></html>'
    )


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
    parser.add_argument("--no-costs", action="store_true", help="Sin el apartado de costes de GitHub Actions")
    parser.add_argument("--preview-dir", type=Path, default=Path("email-preview"))
    parser.add_argument(
        "--require-date", help="Falla si la última ejecución no es de esta fecha (YYYY-MM-DD)", default=None
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    try:
        region = load_region(args.region, args.config)
        runs_path = args.data_dir / "runs.json"
        run = last_run(runs_path, args.region)
        if args.require_date and run["fecha"] != args.require_date:
            raise NotifyError(f"La última ejecución es del {run['fecha']}, no del {args.require_date}")
        races = [s.race for s in read_master(args.data_dir / "races.csv")]
        all_runs = json.loads(runs_path.read_text(encoding="utf-8"))
        changes = week_changes(all_runs, args.region)
        report = None if args.no_costs else costs_mod.from_env()
        email = build_email(
            run, races, region.name, region_site_url(args.site_url, region.region_id), changes=changes, costs=report
        )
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
