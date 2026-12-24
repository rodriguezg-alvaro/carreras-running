"""Ficheros generados a partir del dato maestro: Excel y JSON de la web.

- `data/races.xlsx`: todas las regiones.
- `site/data/regiones.json`: índice de regiones para el selector de la web (sale de
  config/regions.yaml, así que añadir una región no exige tocar la web).
- `site/data/regiones/<id>.json`: las carreras de cada región. Van por separado para que
  la web solo descargue la que se está viendo.

Nada de esto se versiona: se regenera en cada publicación.

    python -m carreras.export
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from carreras.config import DEFAULT_CONFIG, RegionConfig, load_regions
from carreras.geo import Municipalities
from carreras.store import StoredRace, read_master, write_excel, write_json


def export_site(site_data_dir: Path, regions: dict[str, RegionConfig], stored: list[StoredRace], today: date) -> int:
    by_region: dict[str, list[StoredRace]] = {region_id: [] for region_id in regions}
    for s in stored:
        by_region.setdefault(s.race.region_id, []).append(s)
    index, total = [], 0
    for region_id, region in regions.items():
        races = by_region[region_id]
        count = write_json(site_data_dir / "regiones" / f"{region_id}.json", races, today)
        total += count
        index.append({
            "id": region_id,
            "nombre": region.name,
            "corto": region.short,
            "lugar": region.place,
            "grupo": region.group,
            "municipios": len(Municipalities(region.municipalities_file, region.municipality_aliases_file)),
            "carreras": count,
            "actualizada": max((s.race.ultima_vez_visto for s in races), default=None),
        })
    (site_data_dir / "regiones.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=1, default=str), encoding="utf-8"
    )
    return total


def export_all(data_dir: Path, site_data_dir: Path, config: Path, today: date | None = None) -> int:
    today = today or date.today()
    master = data_dir / "races.csv"
    stored = read_master(master)
    write_excel(data_dir / "races.xlsx", master, stored, today)
    return export_site(site_data_dir, load_regions(config), stored, today)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Genera el Excel y los JSON de la web a partir del CSV.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--site-data-dir", type=Path, default=Path("site/data"))
    args = parser.parse_args(argv)
    print(f"{export_all(args.data_dir, args.site_data_dir, args.config)} carreras publicadas")
    return 0


if __name__ == "__main__":
    sys.exit(main())
