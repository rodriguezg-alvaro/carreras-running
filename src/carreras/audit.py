"""Auditoría de cobertura (paso 8 de SPEC §13).

Compara listas de referencia hechas a mano o sacadas de otras webs con el dato maestro
y con lo que devolvieron las fuentes en la última ejecución (`data/raw/<región>/`), para saber
qué carreras faltan y por qué.

Las listas de referencia son CSV en `data/audit/` con las columnas:

    nombre, fecha (YYYY-MM-DD, opcional), municipio, url (opcional), nota (opcional)

Uso:
    python -m carreras.audit --region comunidad-de-madrid data/audit/*.csv

Resultado por carrera:
    encontrada       está en el dato maestro (mismo municipio, fecha ±3 días y nombre parecido)
    otra edición     está en el dato maestro con otra fecha (nombre parecido, mismo municipio)
    dudosa           hay carreras ese fin de semana en el municipio, pero con otro nombre
    descartada       la devolvió alguna fuente, pero el proceso la descartó
    falta            ninguna fuente la tiene
    fuera            el municipio no es de la región
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from rapidfuzz import fuzz

from carreras.config import DEFAULT_CONFIG, load_region
from carreras.geo import Municipalities
from carreras.normalize import name_key, parse_date
from carreras.store import read_master

DATE_WINDOW_DAYS = 3
NAME_MATCH = 70  # más laxo que la deduplicación: aquí solo se busca si existe
NAME_DOUBT = 50


@dataclass
class Candidate:
    nombre: str
    fecha: date | None
    municipio: str | None
    origen: str  # "maestro" o el id de la fuente
    urls: tuple[str, ...] = ()
    distancias: str = ""


def similarity(a: str, b: str) -> int:
    ka, kb = name_key(a), name_key(b)
    if not ka or not kb:
        return 0
    return int(fuzz.token_set_ratio(ka, kb))


def load_raw(raw_dir: Path, municipalities: Municipalities) -> list[Candidate]:
    out: list[Candidate] = []
    for source_dir in sorted(p for p in raw_dir.iterdir() if p.is_dir()):
        files = sorted(source_dir.glob("*.json"))
        if not files:
            continue
        for item in json.loads(files[-1].read_text(encoding="utf-8")):
            match = municipalities.match(item.get("municipality") or "")
            out.append(Candidate(
                nombre=item.get("name") or "",
                fecha=parse_date(item.get("date_text")),
                municipio=match["nombre"] if match else None,
                origen=source_dir.name,
                distancias=", ".join(item.get("distances_text") or []) or "sin distancia",
            ))
    return out


def best(row_name: str, cands: list[Candidate]) -> tuple[int, Candidate | None]:
    scored = [(similarity(row_name, c.nombre), c) for c in cands]
    return max(scored, key=lambda x: x[0], default=(0, None))


def classify(row: dict[str, str], master: list[Candidate], raw: list[Candidate], municipalities: Municipalities):
    match = municipalities.match(row["municipio"])
    if not match:
        return "fuera", ""
    muni = match["nombre"]
    when = parse_date(row.get("fecha") or "")
    name = row["nombre"]
    url = (row.get("url") or "").strip()
    if url:
        for c in master:
            if url in c.urls:
                return "encontrada", f"{c.nombre} ({c.fecha}), por URL"

    def near(c: Candidate) -> bool:
        return when is None or (c.fecha is not None and abs((c.fecha - when).days) <= DATE_WINDOW_DAYS)

    same_muni = [c for c in master if c.municipio == muni]
    score, cand = best(name, [c for c in same_muni if near(c)])
    if cand and score >= NAME_MATCH:
        return "encontrada", f"{cand.nombre} ({cand.fecha})"
    score2, cand2 = best(name, same_muni)
    if cand2 and score2 >= NAME_MATCH + 10:
        return "otra edición", f"{cand2.nombre} ({cand2.fecha})"

    raw_muni = [c for c in raw if c.municipio == muni]
    score3, cand3 = best(name, [c for c in raw_muni if near(c)])
    if cand3 and score3 >= NAME_MATCH:
        return "descartada", f"{cand3.origen}: {cand3.nombre} ({cand3.fecha}; {cand3.distancias})"

    if cand and score >= NAME_DOUBT:
        return "dudosa", f"{cand.nombre} ({cand.fecha}), parecido {score}"
    return "falta", ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--region", required=True)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    args = parser.parse_args(argv)

    region = load_region(args.region, args.config)
    municipalities = Municipalities(region.municipalities_file, region.municipality_aliases_file)
    master = [
        Candidate(
            s.race.nombre, s.race.fecha_inicio, s.race.municipio, "maestro",
            urls=tuple(u for u in (s.race.url_oficial, s.race.url_inscripcion, *s.race.urls_fuente) if u),
        )
        for s in read_master(args.data_dir / "races.csv")
        if s.race.region_id == region.region_id
    ]
    raw = load_raw(args.data_dir / "raw" / region.region_id, municipalities)

    totals: Counter[str] = Counter()
    for path in args.files:
        rows = list(csv.DictReader(path.open(encoding="utf-8")))
        counts: Counter[str] = Counter()
        lines = ["| Carrera | Fecha | Municipio | Resultado | Detalle | Nota |", "|---|---|---|---|---|---|"]
        for row in rows:
            result, detail = classify(row, master, raw, municipalities)
            counts[result] += 1
            lines.append(
                f"| {row['nombre']} | {row.get('fecha') or ''} | {row['municipio']} | {result} | {detail} "
                f"| {row.get('nota') or ''} |"
            )
        totals.update(counts)
        print(f"## {path.stem} ({len(rows)} carreras)\n")
        print(", ".join(f"{k}: {v}" for k, v in counts.most_common()) + "\n")
        print("\n".join(lines) + "\n")
    print("## Total\n")
    print(", ".join(f"{k}: {v}" for k, v in totals.most_common()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
