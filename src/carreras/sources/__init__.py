"""Adaptadores de fuentes. Un fichero por fuente; se registran con @register."""

from carreras.sources.base import REGISTRY, SourceAdapter, register

__all__ = ["REGISTRY", "SourceAdapter", "register"]
