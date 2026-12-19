"""Adaptadores de fuentes. Un fichero por fuente; se registran con @register."""

from carreras.sources.base import REGISTRY, SourceAdapter, register

# Importar los módulos registra sus adaptadores.
from carreras.sources import correrjuntos, dorsal_pro, running_life, sportmaniacs, youevent  # noqa: E402,F401

__all__ = ["REGISTRY", "SourceAdapter", "register"]
