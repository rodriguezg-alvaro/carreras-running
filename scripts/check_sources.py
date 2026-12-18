"""Comprueba si cada fuente es accesible desde la máquina donde se ejecuta.

Pensado para lanzarse a mano en GitHub Actions (workflow check-sources.yml),
porque algunas webs bloquean las IPs de centros de datos. Usa el mismo cliente
que el scraper: User-Agent identificable, robots.txt y ~1 petición/s.

    python scripts/check_sources.py            # tabla en Markdown por stdout
"""

from __future__ import annotations

import os
import sys

from carreras.fetching import BlockedBySite, PoliteClient, RobotsDisallowed

CHECKS: list[tuple[str, str]] = [
    ("sportmaniacs", "https://sportmaniacs.com/es/races"),
    ("running_life", "https://running.life/calendario-carreras/espana/madrid"),
    ("gotrail", "https://gotrail.run/calendario-montana/espana/madrid"),
    ("correrjuntos", "https://www.correrjuntos.com/carreras"),
    ("ayto_madrid_pdf", "https://www.madrid.es/portal/site/munimadrid"),
    ("datos_madrid", "https://datos.madrid.es/"),
    ("ahotu", "https://www.ahotu.com/es/calendario/espana/madrid-esp"),
    ("deporticket", "https://www.deporticket.com/"),
    ("eventsthinker", "https://eventsthinker.com/"),
    ("carrerasdemontana", "https://carrerasdemontana.com/feed/"),
    ("rfea", "https://atletismorfea.es/calendario"),
    ("finishers", "https://www.finishers.com/es/d/europa/espana/comunidad-autonoma-de-madrid"),
    ("rockthesport", "https://web.rockthesport.com/es/allEvents"),
]


def main() -> int:
    client = PoliteClient(cache_dir=None, retries=1, timeout_s=25)
    rows = ["| Fuente | Resultado | Detalle |", "|---|---|---|"]
    for source_id, url in CHECKS:
        try:
            r = client.get(url)
            result, detail = "OK", f"{r.status_code}, {len(r.content)} bytes"
        except RobotsDisallowed:
            result, detail = "robots.txt lo prohíbe", url
        except BlockedBySite as exc:
            result, detail = "BLOQUEADO", str(exc)
        except Exception as exc:  # noqa: BLE001 - queremos el resumen completo
            result, detail = "ERROR", f"{type(exc).__name__}: {str(exc)[:120]}"
        rows.append(f"| {source_id} | {result} | {detail} |")
        print(rows[-1], file=sys.stderr)
    table = "\n".join(rows)
    print(table)
    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_file:
        with open(summary_file, "a", encoding="utf-8") as f:
            f.write("## Accesibilidad de las fuentes\n\n" + table + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
