"""Cliente HTTP respetuoso para todas las fuentes (docs/SPEC.md §7).

- User-Agent identificable con URL de contacto.
- Comprueba robots.txt antes de cada petición (con comodines `*` y `$`).
- Como máximo ~1 petición por segundo y por dominio.
- Caché HTTP en disco (requests-cache) y reintentos con espera creciente.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import requests

log = logging.getLogger(__name__)

USER_AGENT = "carreras-running/0.1 (+https://github.com/rodriguezg-alvaro/carreras-running)"
ROBOTS_AGENT = "carreras-running"


class RobotsDisallowed(Exception):
    """La URL está prohibida por el robots.txt del sitio."""


class BlockedBySite(Exception):
    """El sitio devuelve un reto anti-bot o deniega el acceso (403/429...)."""


# --------------------------------------------------------------------------- robots.txt


@dataclass
class RobotsRules:
    """Reglas de un robots.txt para nuestro agente (o para `*`)."""

    allow: list[str] = field(default_factory=list)
    disallow: list[str] = field(default_factory=list)

    @classmethod
    def parse(cls, text: str, agent: str = ROBOTS_AGENT) -> RobotsRules:
        groups: list[tuple[list[str], list[tuple[str, str]]]] = []
        agents: list[str] = []
        rules: list[tuple[str, str]] = []
        last_was_agent = False
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            key, value = (p.strip() for p in line.split(":", 1))
            key = key.lower()
            if key == "user-agent":
                if not last_was_agent and (agents or rules):
                    groups.append((agents, rules))
                    agents, rules = [], []
                agents.append(value.lower())
                last_was_agent = True
            elif key in ("allow", "disallow"):
                rules.append((key, value))
                last_was_agent = False
            else:
                last_was_agent = False
        if agents or rules:
            groups.append((agents, rules))

        agent = agent.lower()
        specific = [r for a, r in groups if any(x != "*" and x in agent for x in a)]
        chosen = specific or [r for a, r in groups if "*" in a]
        out = cls()
        for group_rules in chosen:
            for key, value in group_rules:
                if not value:
                    continue  # "Disallow:" vacío = todo permitido
                (out.allow if key == "allow" else out.disallow).append(value)
        return out

    @staticmethod
    def _to_regex(pattern: str) -> re.Pattern[str]:
        anchored = pattern.endswith("$")
        body = re.escape(pattern.rstrip("$")).replace(r"\*", ".*")
        return re.compile("^" + body + ("$" if anchored else ""))

    def allowed(self, path_and_query: str) -> bool:
        """Gana la regla más larga que coincide; a igualdad, Allow (RFC 9309)."""
        best_len, best_allow = -1, True
        for allow, patterns in ((True, self.allow), (False, self.disallow)):
            for p in patterns:
                if self._to_regex(p).match(path_and_query):
                    if len(p) > best_len or (len(p) == best_len and allow):
                        best_len, best_allow = len(p), allow
        return best_allow


# --------------------------------------------------------------------------- cliente


class PoliteClient:
    def __init__(
        self,
        min_interval_s: float = 1.0,
        cache_dir: Path | None = Path(".cache/http"),
        cache_expire_s: int = 6 * 3600,
        retries: int = 3,
        timeout_s: float = 30.0,
    ) -> None:
        self.min_interval_s = min_interval_s
        self.retries = retries
        self.timeout_s = timeout_s
        self._last_request: dict[str, float] = {}
        self._robots: dict[str, RobotsRules] = {}
        if cache_dir is not None:
            import requests_cache

            cache_dir.mkdir(parents=True, exist_ok=True)
            self.session: requests.Session = requests_cache.CachedSession(
                str(cache_dir / "cache"), expire_after=cache_expire_s
            )
        else:
            self.session = requests.Session()
        self.session.headers.update(
            {"User-Agent": USER_AGENT, "Accept-Language": "es-ES,es;q=0.9,en;q=0.5"}
        )

    def _throttle(self, host: str) -> None:
        wait = self.min_interval_s - (time.monotonic() - self._last_request.get(host, 0.0))
        if wait > 0:
            time.sleep(wait)
        self._last_request[host] = time.monotonic()

    def robots_for(self, url: str) -> RobotsRules:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            text = ""
            try:
                r = self._raw_get(origin + "/robots.txt")
                if r.status_code == 200:
                    text = r.text
                elif r.status_code in (401, 403):
                    # RFC 9309: si robots.txt es inaccesible por autorización, no rastrear.
                    raise BlockedBySite(f"{origin}/robots.txt -> {r.status_code}")
            except requests.RequestException as exc:
                log.warning("robots.txt no disponible en %s: %s", origin, exc)
            self._robots[origin] = RobotsRules.parse(text)
        return self._robots[origin]

    def _raw_get(self, url: str, **kwargs) -> requests.Response:
        host = urlsplit(url).netloc
        delay = 2.0
        for attempt in range(self.retries + 1):
            from_cache = False
            try:
                cache = getattr(self.session, "cache", None)
                if cache is None or not cache.contains(url=url):
                    self._throttle(host)  # lo que sale de la caché no toca el servidor
                r = self.session.get(url, timeout=self.timeout_s, **kwargs)
                from_cache = getattr(r, "from_cache", False)
                if r.status_code in (429, 500, 502, 503, 504) and attempt < self.retries:
                    raise requests.HTTPError(f"{r.status_code}", response=r)
                return r
            except (requests.ConnectionError, requests.Timeout, requests.HTTPError) as exc:
                if attempt >= self.retries:
                    raise
                log.info("Reintento %s de %s (%s)", attempt + 1, url, exc)
                if not from_cache:
                    time.sleep(delay)
                delay *= 2
        raise RuntimeError("inalcanzable")

    def get(self, url: str, **kwargs) -> requests.Response:
        """GET que respeta robots.txt y detecta retos anti-bot."""
        parts = urlsplit(url)
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        if not self.robots_for(url).allowed(path):
            raise RobotsDisallowed(url)
        r = self._raw_get(url, **kwargs)
        if r.status_code == 403 or r.headers.get("cf-mitigated") == "challenge":
            raise BlockedBySite(f"{url} -> {r.status_code}")
        r.raise_for_status()
        return r
