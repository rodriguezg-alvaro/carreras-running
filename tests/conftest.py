from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


@dataclass
class FakeResponse:
    text: str
    url: str


class FakeClient:
    """Doble del cliente HTTP: sirve fixtures según la URL (expresión regular)."""

    def __init__(self, routes: list[tuple[str, str]]) -> None:
        self.routes = routes
        self.requested: list[str] = []

    def get(self, url: str) -> FakeResponse:
        self.requested.append(url)
        for pattern, name in self.routes:
            if re.search(pattern, url):
                return FakeResponse(fixture(name), url)
        raise LookupError(f"sin fixture para {url}")
