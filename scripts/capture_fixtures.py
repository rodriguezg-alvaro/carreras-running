"""Descarga páginas reales para usarlas como fixtures de los tests.

Se recortan <script> (salvo JSON-LD), <style> y <svg> para que pesen menos;
los parsers no dependen de ellos.

    python scripts/capture_fixtures.py running_life listado_p1.html https://running.life/...
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from carreras.fetching import PoliteClient

FIXTURES = Path("tests/fixtures")


def trim(html: str) -> str:
    html = re.sub(r"<svg\b.*?</svg>", "<svg/>", html, flags=re.S | re.I)
    html = re.sub(r"<script[^>]*/>", "", html, flags=re.I)
    html = re.sub(r"<script(?![^>]*ld\+json)[^>]*>.*?</script>", "", html, flags=re.S | re.I)
    html = re.sub(r"<style[^>]*>.*?</style>", "", html, flags=re.S | re.I)
    return re.sub(r"\n\s*\n+", "\n", html)


def main(argv: list[str]) -> int:
    if len(argv) < 3 or len(argv) % 2 == 0:
        print(__doc__)
        return 2
    source, pairs = argv[0], argv[1:]
    client = PoliteClient(cache_dir=None)
    out_dir = FIXTURES / source
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, url in zip(pairs[::2], pairs[1::2]):
        r = client.get(url)
        (out_dir / name).write_text(
            f"<!-- fuente: {url} (url final: {r.url}) -->\n" + trim(r.text), encoding="utf-8"
        )
        print(f"{out_dir / name}: {r.status_code}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
