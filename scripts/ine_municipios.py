"""Genera config/municipios/es-<provincia>.csv con la relación oficial del INE.

El INE publica cada año un Excel con una hoja por provincia (columnas CPRO, CMUN, DC, NOMBRE):
https://www.ine.es/daco/daco42/codmun/26codmun.xlsx (a 1 de enero de 2026).

    python scripts/ine_municipios.py 26codmun.xlsx 29 Málaga config/municipios/es-malaga.csv

`nombre` lleva el artículo delante («Las Rozas de Madrid»); `nombre_ine`, el literal del INE.
Los nombres bilingües se dejan completos («Donostia/San Sebastián»): la validación geográfica
reconoce cada mitad por separado (ver carreras.geo).
"""

from __future__ import annotations

import csv
import re
import sys
from pathlib import Path


def article_first(name: str) -> str:
    """«Coruña, A» -> «A Coruña»; «Orxa, l'/Lorcha» -> «L'Orxa/Lorcha»."""
    parts = []
    for part in name.split("/"):
        m = re.fullmatch(r"(.+), ?(\S+)", part.strip())
        if m:
            article = m[2][0].upper() + m[2][1:]
            part = f"{article}{'' if article.endswith(chr(39)) else ' '}{m[1]}"
        parts.append(part.strip())
    return "/".join(parts)


def rows(workbook: Path, province_code: str) -> list[tuple[str, str]]:
    from openpyxl import load_workbook

    ws = load_workbook(workbook, read_only=True)[province_code]
    out = []
    for cpro, cmun, _dc, name in (r[:4] for r in ws.iter_rows(values_only=True)):
        if str(cpro) == province_code and name:
            out.append((f"{province_code}{int(cmun):03d}", str(name).strip()))
    return sorted(out)


def write(workbook: Path, province_code: str, province: str, dest: Path) -> int:
    data = rows(workbook, province_code)
    with dest.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["ine_code", "nombre", "nombre_ine", "provincia", "pais"])
        w.writerows([code, article_first(name), name, province, "ES"] for code, name in data)
    return len(data)


if __name__ == "__main__":
    if len(sys.argv) != 5:
        sys.exit(__doc__)
    print(write(Path(sys.argv[1]), sys.argv[2], sys.argv[3], Path(sys.argv[4])), "municipios")
