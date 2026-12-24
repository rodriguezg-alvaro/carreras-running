"""Dato maestro (data/races.csv) y exportaciones a Excel y JSON (docs/SPEC.md §5, §6 y §11).

- El CSV es la fuente de verdad: una carrera = una fila, listas separadas por ";".
- Las carreras nunca se borran: pasan a `celebrada`, `no_verificada` o `cancelada`.
- Una carrera se reconoce entre ejecuciones aunque cambie de nombre: por URL de
  fuente (con fechas cercanas), por `race_id` o por las reglas de deduplicación.
- El Excel y el JSON de la web se generan siempre a partir del CSV.
"""

from __future__ import annotations

import csv
import json
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from carreras.dedupe import same_race
from carreras.models import Race, RaceStatus, RegistrationStatus
from carreras.normalize import is_running_name

log = logging.getLogger(__name__)

# Orden de columnas del CSV (SPEC §5). `es_nueva` se deriva al escribir;
# `ejecuciones_sin_ver` es interna (regla de vigencia de §6).
COLUMNS = [
    "race_id", "nombre", "fecha_inicio", "fecha_fin", "hora_salida", "municipio", "distrito_zona",
    "provincia", "region_id", "pais", "lat", "lon", "tipo", "distancias_km", "categorias",
    "desnivel_positivo_m", "precio_min", "precio_max", "moneda", "inscripcion_estado", "url_oficial",
    "url_inscripcion", "fecha_confirmada", "fecha_precision", "fuentes", "urls_fuente", "primera_vez_visto",
    "ultima_vez_visto", "estado", "es_nueva", "notas", "ejecuciones_sin_ver",
]
LIST_FIELDS = {"distancias_km", "categorias", "fuentes", "urls_fuente"}
MISSES_TO_UNVERIFIED = 3
NEW_DAYS = 7
URL_MATCH_MAX_DAYS = 120  # running.life reutiliza la URL para cada edición


@dataclass
class StoredRace:
    race: Race
    misses: int = 0  # ejecuciones seguidas sin aparecer en ninguna fuente que funcionó


@dataclass
class Change:
    race_id: str
    nombre: str
    kind: str  # nueva | fecha_cambiada | inscripcion_abierta | no_verificada | reaparece | cancelada
    detail: str = ""


@dataclass
class UpdateReport:
    run_date: date
    region_id: str
    seen: int = 0
    new: int = 0
    updated: int = 0
    changes: list[Change] = field(default_factory=list)


# --------------------------------------------------------------------------- formato CSV


def _fmt_num(value: float, decimals: int = 4) -> str:
    return f"{value:.{decimals}f}".rstrip("0").rstrip(".")


def to_row(stored: StoredRace, today: date) -> dict[str, str]:
    r = stored.race
    data = r.model_dump(mode="json")
    row: dict[str, str] = {}
    for col in COLUMNS:
        if col == "es_nueva":
            value: Any = is_new(r, today)
        elif col == "ejecuciones_sin_ver":
            value = stored.misses
        elif col == "distancias_km":
            value = ";".join(_fmt_num(d) for d in r.distancias_km)
        elif col == "desnivel_positivo_m":
            value = ";".join(f"{_fmt_num(k)}:{v}" for k, v in sorted(r.desnivel_positivo_m.items()))
        elif col in LIST_FIELDS:
            value = ";".join(data[col])
        else:
            value = data[col]
        if isinstance(value, bool):
            value = "true" if value else "false"
        elif isinstance(value, float):
            value = _fmt_num(value, 6 if col in ("lat", "lon") else 4)
        row[col] = "" if value is None else str(value)
    return row


def from_row(row: dict[str, str]) -> StoredRace:
    def opt(key: str) -> str | None:
        v = row.get(key, "")
        return v if v != "" else None

    def split(key: str) -> list[str]:
        v = row.get(key, "")
        return [x for x in v.split(";") if x] if v else []

    desnivel = {}
    for pair in split("desnivel_positivo_m"):
        k, _, v = pair.partition(":")
        desnivel[float(k)] = int(v)
    race = Race(
        race_id=row["race_id"],
        nombre=row["nombre"],
        fecha_inicio=row["fecha_inicio"],
        fecha_fin=opt("fecha_fin"),
        hora_salida=opt("hora_salida"),
        municipio=row["municipio"],
        distrito_zona=opt("distrito_zona"),
        provincia=row["provincia"],
        region_id=row["region_id"],
        pais=row["pais"],
        lat=opt("lat"),
        lon=opt("lon"),
        tipo=row["tipo"],
        distancias_km=[float(x) for x in split("distancias_km")],
        categorias=split("categorias"),
        desnivel_positivo_m=desnivel,
        precio_min=opt("precio_min"),
        precio_max=opt("precio_max"),
        moneda=row.get("moneda") or "EUR",
        inscripcion_estado=row.get("inscripcion_estado") or "desconocido",
        url_oficial=opt("url_oficial"),
        url_inscripcion=opt("url_inscripcion"),
        fecha_confirmada=row.get("fecha_confirmada", "true") == "true",
        fecha_precision=row.get("fecha_precision") or "dia",
        fuentes=split("fuentes"),
        urls_fuente=split("urls_fuente"),
        primera_vez_visto=row["primera_vez_visto"],
        ultima_vez_visto=row["ultima_vez_visto"],
        estado=row.get("estado") or "activa",
        notas=opt("notas"),
    )
    return StoredRace(race, int(row.get("ejecuciones_sin_ver") or 0))


def read_master(path: Path) -> list[StoredRace]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as f:
        return [from_row(row) for row in csv.DictReader(f)]


def write_master(path: Path, races: list[StoredRace], today: date) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(races, key=lambda s: (s.race.region_id, s.race.fecha_inicio, s.race.municipio, s.race.race_id))
    # En un temporal que luego sustituye al bueno: si algo se corta a medias, no lo estropea.
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        for s in ordered:
            writer.writerow(to_row(s, today))
    tmp.replace(path)


# --------------------------------------------------------------------------- reglas


def is_new(race: Race, today: date) -> bool:
    """SPEC §5: vista por primera vez en los últimos 7 días."""
    return 0 <= (today - race.primera_vez_visto).days < NEW_DAYS


def is_past(race: Race, today: date) -> bool:
    return race.ultimo_dia() < today


def _find_match(new: Race, candidates: list[StoredRace], taken: set[int]) -> StoredRace | None:
    pool = [
        s for s in candidates
        if id(s) not in taken and s.race.region_id == new.region_id and s.race.estado != RaceStatus.CELEBRADA
    ]
    # Una fila excluida (a mano o por ser un duplicado) solo se usa si no hay otra.
    pool.sort(key=lambda s: s.race.estado == RaceStatus.EXCLUIDA)
    urls = set(new.urls_fuente)
    for s in pool:  # 1) misma ficha en alguna fuente y fechas cercanas
        if urls & set(s.race.urls_fuente) and abs((s.race.fecha_inicio - new.fecha_inicio).days) <= URL_MATCH_MAX_DAYS:
            return s
    for s in pool:  # 2) mismo identificador
        if s.race.race_id == new.race_id:
            return s
    for s in pool:  # 3) misma carrera según las reglas de deduplicación
        if same_race(s.race, new):
            return s
    return None


def _merge_into(old: Race, new: Race, today: date) -> Race:
    """La versión de esta semana manda, pero se conserva la identidad y la historia."""
    data = new.model_dump()
    data["race_id"] = old.race_id
    data["primera_vez_visto"] = old.primera_vez_visto
    data["ultima_vez_visto"] = today
    data["fuentes"] = new.fuentes + [s for s in old.fuentes if s not in new.fuentes]
    data["urls_fuente"] = new.urls_fuente + [u for u in old.urls_fuente if u not in new.urls_fuente]
    for key in ("lat", "lon", "url_oficial", "url_inscripcion", "precio_min", "precio_max", "hora_salida"):
        if data[key] is None:
            data[key] = getattr(old, key)
    if old.estado == RaceStatus.EXCLUIDA and "excluida a mano" in (old.notas or ""):
        data["estado"], data["notas"] = old.estado, old.notas  # una exclusión manual no caduca
    # Un duplicado retirado que vuelve a llegar solo (la fusión ya no se da) se reactiva.
    elif new.estado != RaceStatus.CANCELADA:
        data["estado"] = RaceStatus.ACTIVA
    return Race(**data)


def _unique_id(race_id: str, used: set[str]) -> str:
    if race_id not in used:
        return race_id
    n = 2
    while f"{race_id}-{n}" in used:
        n += 1
    return f"{race_id}-{n}"


def update_master(
    stored: list[StoredRace],
    found: list[Race],
    region_id: str,
    sources_ok: set[str],
    today: date,
    count_misses: bool = True,
    excluded: dict[str, str] | None = None,
) -> tuple[list[StoredRace], UpdateReport]:
    """Incorpora las carreras de esta ejecución al dato maestro.

    `sources_ok`: fuentes que han funcionado en esta ejecución. Una carrera que
    no aparece solo cuenta como ausente si alguna de sus fuentes ha funcionado.
    `count_misses=False` en una segunda ejecución del mismo día, para no contar
    dos veces la misma ausencia.
    `excluded`: URL de fuente -> motivo (correcciones manuales). Las carreras con
    alguna de esas URLs pasan a `excluida`: no se borran, pero dejan de publicarse.
    """
    report = UpdateReport(today, region_id, seen=len(found))
    taken: set[int] = set()
    matched: list[tuple[Race, StoredRace]] = []
    used_ids = {s.race.race_id for s in stored}

    for new in found:
        match = _find_match(new, stored, taken)
        if match is None:
            new = new.model_copy(update={"race_id": _unique_id(new.race_id, used_ids)})
            used_ids.add(new.race_id)
            entry = StoredRace(new, 0)
            stored.append(entry)
            taken.add(id(entry))
            report.new += 1
            report.changes.append(Change(new.race_id, new.nombre, "nueva"))
            continue
        taken.add(id(match))
        matched.append((new, match))
        old = match.race
        merged = _merge_into(old, new, today)
        if old.estado != RaceStatus.EXCLUIDA:
            _record_changes(old, merged, match.misses, report)
        match.race, match.misses = merged, 0
        report.updated += 1

    # Filas que eran la misma carrera y esta semana llegan fusionadas (por las reglas
    # o por una corrección manual): la sobrante no se borra, pasa a excluida.
    for new, match in matched:
        urls = set(new.urls_fuente)
        for s in stored:
            r = s.race
            if (
                id(s) in taken or r.region_id != region_id
                or r.estado in (RaceStatus.EXCLUIDA, RaceStatus.CELEBRADA)
                or not urls & set(r.urls_fuente)
                or abs((r.fecha_inicio - new.fecha_inicio).days) > URL_MATCH_MAX_DAYS
            ):
                continue
            taken.add(id(s))
            note = f"duplicado: fusionada con {match.race.race_id}"
            s.race = r.model_copy(update={
                "estado": RaceStatus.EXCLUIDA, "notas": "; ".join(filter(None, [r.notas, note])),
            })
            match.race = match.race.model_copy(
                update={"primera_vez_visto": min(match.race.primera_vez_visto, r.primera_vez_visto)}
            )
            report.changes.append(Change(r.race_id, r.nombre, "fusionada", match.race.race_id))

    for s in stored:
        r = s.race
        if not count_misses or r.region_id != region_id or id(s) in taken:
            continue
        if is_past(r, today):
            continue  # se marca como celebrada abajo
        if r.estado in (RaceStatus.CANCELADA,):
            continue
        if not set(r.fuentes) & sources_ok:
            continue  # sus fuentes han fallado: no sabemos nada nuevo
        s.misses += 1
        if s.misses >= MISSES_TO_UNVERIFIED and r.estado == RaceStatus.ACTIVA:
            s.race = r.model_copy(update={"estado": RaceStatus.NO_VERIFICADA})
            report.changes.append(
                Change(r.race_id, r.nombre, "no_verificada", f"{s.misses} ejecuciones sin aparecer")
            )

    for s in stored:
        r = s.race
        reason = next((excluded[u] for u in r.urls_fuente if u in excluded), None) if excluded else None
        note = f"excluida a mano: {reason}"
        if not reason and not is_running_name(r.nombre):
            # Entró antes de que las reglas reconocieran ese deporte.
            reason = note = "no es una carrera a pie"
        if r.region_id == region_id and reason and r.estado != RaceStatus.EXCLUIDA:
            s.race = r.model_copy(update={
                "estado": RaceStatus.EXCLUIDA, "notas": "; ".join(filter(None, [r.notas, note])),
            })
            report.changes.append(Change(r.race_id, r.nombre, "excluida", reason))

    for s in stored:
        if s.race.estado == RaceStatus.EXCLUIDA:
            continue
        if s.race.region_id == region_id and is_past(s.race, today) and s.race.estado != RaceStatus.CELEBRADA:
            s.race = s.race.model_copy(update={"estado": RaceStatus.CELEBRADA})
    return stored, report


def _record_changes(old: Race, new: Race, old_misses: int, report: UpdateReport) -> None:
    if old.fecha_precision == "mes" and new.fecha_precision == "dia":
        report.changes.append(Change(new.race_id, new.nombre, "fecha_concretada", new.fecha_inicio.isoformat()))
    elif new.fecha_inicio != old.fecha_inicio:
        detail = f"{old.fecha_inicio.isoformat()} → {new.fecha_inicio.isoformat()}"
        if new.fecha_confirmada and not old.fecha_confirmada:
            detail += " (confirmada)"
        report.changes.append(Change(new.race_id, new.nombre, "fecha_cambiada", detail))
    elif new.fecha_confirmada and not old.fecha_confirmada:
        report.changes.append(Change(new.race_id, new.nombre, "fecha_confirmada", new.fecha_inicio.isoformat()))
    if (
        new.inscripcion_estado == RegistrationStatus.ABIERTA
        and old.inscripcion_estado != RegistrationStatus.ABIERTA
    ):
        report.changes.append(Change(new.race_id, new.nombre, "inscripcion_abierta"))
    if old.estado == RaceStatus.NO_VERIFICADA:
        report.changes.append(Change(new.race_id, new.nombre, "reaparece"))
    if new.estado == RaceStatus.CANCELADA and old.estado != RaceStatus.CANCELADA:
        report.changes.append(Change(new.race_id, new.nombre, "cancelada"))


# --------------------------------------------------------------------------- exportaciones

VISIBLE_STATES = {RaceStatus.ACTIVA, RaceStatus.NO_VERIFICADA, RaceStatus.CANCELADA}


def upcoming(races: list[StoredRace], today: date) -> list[Race]:
    """Lo que se publica: carreras futuras (también no verificadas y canceladas, marcadas)."""
    out = [s.race for s in races if s.race.estado in VISIBLE_STATES and not is_past(s.race, today)]
    return sorted(out, key=lambda r: (r.fecha_inicio, r.municipio, r.nombre))


def race_to_json(race: Race, today: date) -> dict[str, Any]:
    data = race.model_dump(mode="json")
    data["desnivel_positivo_m"] = {_fmt_num(k): v for k, v in race.desnivel_positivo_m.items()}
    data["es_nueva"] = is_new(race, today)
    return data


def write_json(path: Path, races: list[StoredRace], today: date) -> int:
    items = [race_to_json(r, today) for r in upcoming(races, today)]
    payload = {
        "generado": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "fecha_datos": today.isoformat(),
        "total": len(items),
        "nuevas": sum(1 for i in items if i["es_nueva"]),
        "carreras": items,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return len(items)


EXCEL_COLUMNS = [
    ("Nueva", 8), ("Fecha", 11), ("Fecha fin", 11), ("Confirmada", 11), ("Hora", 7), ("Carrera", 45),
    ("Municipio", 22), ("Distrito/zona", 16), ("Provincia", 12), ("Tipo", 10), ("Distancias (km)", 18), ("Categorías", 22),
    ("Desnivel+ (m)", 14), ("Precio mín.", 10), ("Precio máx.", 10), ("Moneda", 8), ("Inscripción", 13),
    ("Web oficial", 30), ("Inscripción (enlace)", 30), ("Estado", 13), ("Fuentes", 22), ("Notas", 30),
]


def _excel_row(race: Race, today: date) -> list[Any]:
    return [
        "NUEVA" if is_new(race, today) else "",
        race.fecha_inicio,
        race.fecha_fin,
        "solo mes" if race.fecha_precision == "mes" else ("sí" if race.fecha_confirmada else "no"),
        race.hora_salida,
        race.nombre,
        race.municipio,
        race.distrito_zona,
        race.provincia,
        race.tipo.value,
        ", ".join(_fmt_num(d) for d in race.distancias_km),
        ", ".join(race.categorias),
        ", ".join(f"{_fmt_num(k)} km: {v}" for k, v in sorted(race.desnivel_positivo_m.items())),
        race.precio_min,
        race.precio_max,
        race.moneda if race.precio_min is not None else None,
        race.inscripcion_estado.value,
        race.url_oficial,
        race.url_inscripcion,
        race.estado.value,
        ", ".join(race.fuentes),
        race.notas,
    ]


def write_excel(path: Path, master_csv: Path, races: list[StoredRace], today: date) -> None:
    """Hoja "Próximas" para consultar y hoja "Dato maestro" con el CSV tal cual."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "Próximas"
    ws.append([name for name, _ in EXCEL_COLUMNS])
    for race in upcoming(races, today):
        ws.append(_excel_row(race, today))

    bold = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="1F4E78")
    new_fill = PatternFill("solid", fgColor="FFF2CC")
    link = Font(color="0563C1", underline="single")
    for cell in ws[1]:
        cell.font, cell.fill = bold, header_fill
    url_cols = [i + 1 for i, (n, _) in enumerate(EXCEL_COLUMNS) if n in ("Web oficial", "Inscripción (enlace)")]
    date_cols = [i + 1 for i, (n, _) in enumerate(EXCEL_COLUMNS) if n in ("Fecha", "Fecha fin")]
    for row in ws.iter_rows(min_row=2):
        if row[0].value == "NUEVA":
            for cell in row:
                cell.fill = new_fill
        for c in url_cols:
            cell = row[c - 1]
            if cell.value:
                cell.hyperlink, cell.font = cell.value, link
        month_only = row[3].value == "solo mes"  # columna «Confirmada»
        for c in date_cols:
            row[c - 1].number_format = "MM/YYYY" if month_only else "DD/MM/YYYY"
    for i, (_, width) in enumerate(EXCEL_COLUMNS, start=1):
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions

    raw = wb.create_sheet("Dato maestro")
    with master_csv.open(encoding="utf-8", newline="") as f:
        for row in csv.reader(f):
            raw.append(row)
    raw.freeze_panes = "A2"

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def append_run_log(path: Path, entry: dict[str, Any]) -> None:
    """data/runs.json: una entrada por ejecución (estado de fuentes, cifras y cambios)."""
    runs = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    runs.append(entry)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(runs, ensure_ascii=False, indent=1), encoding="utf-8")
