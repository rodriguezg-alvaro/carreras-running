"""Modelo de datos: RegionQuery, RawRace y Race (ver docs/SPEC.md §3 y §5)."""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class SourceKind(StrEnum):
    """Tipo de fuente. El orden de PRIORITY decide qué campo gana al fusionar."""

    OFICIAL = "oficial"
    INSCRIPCION = "inscripcion"
    AGREGADOR = "agregador"
    EDITORIAL = "editorial"


SOURCE_KIND_PRIORITY: dict[SourceKind, int] = {
    SourceKind.OFICIAL: 0,
    SourceKind.INSCRIPCION: 1,
    SourceKind.AGREGADOR: 2,
    SourceKind.EDITORIAL: 3,
}


class RaceType(StrEnum):
    ASFALTO = "asfalto"
    TRAIL = "trail"
    MIXTO = "mixto"
    DESCONOCIDO = "desconocido"


class RegistrationStatus(StrEnum):
    ABIERTA = "abierta"
    PROXIMAMENTE = "proximamente"
    CERRADA = "cerrada"
    AGOTADA = "agotada"
    DESCONOCIDO = "desconocido"


class RaceStatus(StrEnum):
    ACTIVA = "activa"
    NO_VERIFICADA = "no_verificada"
    CANCELADA = "cancelada"
    CELEBRADA = "celebrada"


class RegionQuery(BaseModel):
    """Lo que un adaptador recibe para buscar carreras de una región.

    `params` son los parámetros propios de la fuente, sacados tal cual de
    config/regions.yaml. El adaptador no debe asumir ninguna región concreta.
    """

    model_config = ConfigDict(frozen=True)

    region_id: str
    country: str = Field(min_length=2, max_length=2)  # ISO-3166-1 alfa-2
    name: str
    params: dict[str, Any] = Field(default_factory=dict)
    # Nombres de municipios de la región normalizados con geo.normalize_place.
    # Opcional: algunos adaptadores lo usan para no abrir fichas de otras regiones.
    municipalities: frozenset[str] = frozenset()

    @field_validator("country")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.upper()


class RawRace(BaseModel):
    """Una carrera tal y como la devuelve una fuente, antes de normalizar.

    Los campos son texto o valores sueltos; la normalización (fechas ISO, km,
    moneda ISO 4217, tipo) se hace después, fuera del adaptador.
    """

    source: str
    source_url: str
    name: str
    date_text: str | None = None          # tal cual viene ("20 dic 2026", "2026-12-20"...)
    end_date_text: str | None = None
    start_time: str | None = None
    municipality: str | None = None
    district: str | None = None
    province: str | None = None
    region: str | None = None
    country: str | None = None
    lat: float | None = None
    lon: float | None = None
    distances_text: list[str] = Field(default_factory=list)  # "10 km", "21.0975", "5K"...
    elevation_text: list[str] = Field(default_factory=list)
    race_type_hint: str | None = None     # "trail", "road", "montaña"...
    price_text: list[str] = Field(default_factory=list)
    currency: str | None = None
    registration_status_text: str | None = None
    official_url: str | None = None
    registration_url: str | None = None
    date_confirmed: bool | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


class Race(BaseModel):
    """Una fila de data/races.csv (una carrera = una fila)."""

    race_id: str
    nombre: str
    fecha_inicio: date
    fecha_fin: date | None = None
    hora_salida: str | None = None
    municipio: str
    distrito_zona: str | None = None
    provincia: str
    region_id: str
    pais: str
    lat: float | None = None
    lon: float | None = None
    tipo: RaceType = RaceType.DESCONOCIDO
    distancias_km: list[float] = Field(default_factory=list)
    categorias: list[str] = Field(default_factory=list)
    desnivel_positivo_m: dict[float, int] = Field(default_factory=dict)  # km -> m
    precio_min: float | None = None
    precio_max: float | None = None
    moneda: str = "EUR"
    inscripcion_estado: RegistrationStatus = RegistrationStatus.DESCONOCIDO
    url_oficial: str | None = None
    url_inscripcion: str | None = None
    fecha_confirmada: bool = True
    fuentes: list[str] = Field(default_factory=list)
    urls_fuente: list[str] = Field(default_factory=list)
    primera_vez_visto: date
    ultima_vez_visto: date
    estado: RaceStatus = RaceStatus.ACTIVA
    notas: str | None = None

    @property
    def es_nueva(self) -> bool:
        """Derivado: visto por primera vez en los últimos 7 días."""
        return (date.today() - self.primera_vez_visto).days < 7
