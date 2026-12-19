from datetime import date

from carreras.config import load_region
from carreras.geo import Municipalities
from carreras.models import RawRace, SourceKind
from carreras.process import format_stats, process

TODAY = date(2026, 12, 19)


def raw(source, name, municipality, day="2027-03-14", distances=("10 km",), **kw) -> RawRace:
    return RawRace(source=source, source_url=f"https://{source}/{name}", name=name,
                   municipality=municipality, date_text=day, distances_text=list(distances), **kw)


def test_process_end_to_end():
    region = load_region("comunidad-de-madrid")
    munis = Municipalities(region.municipalities_file, region.municipality_aliases_file)
    raws = {
        "sportmaniacs": [
            raw("sportmaniacs", "XLII CARRERA POPULAR - VILLA DE ARANJUEZ 2027", "Aranjuez",
                registration_status_text="abierta"),
            raw("sportmaniacs", "100X100 OPEN SWIM ALCORCÓN", "Alcorcón"),
        ],
        "running_life": [
            raw("running_life", "Carrera Popular Villa de Aranjuez", "Aranjuez", distances=("5 km", "10 km")),
            raw("running_life", "Maratón de Almagro", "Almagro", distances=("Maratón",)),  # Ciudad Real
            raw("running_life", "Carrera Popular Villa de Cerceda", "Cerceda"),            # alias de El Boalo
            raw("running_life", "Cross de Leganés", "Leganés", day="2026-01-25"),          # ya celebrada
            raw("running_life", "Milla Urbana de Tres Cantos", "Tres Cantos", distances=()),  # 1,6 km
            raw("running_life", "Wings for Life", "Madrid", distances=()),                # sin distancia
        ],
    }
    kinds = {"sportmaniacs": SourceKind.INSCRIPCION, "running_life": SourceKind.AGREGADOR}
    races, stats = process(raws, region, munis, kinds, today=TODAY)

    by_name = {r.nombre: r for r in races}
    assert set(by_name) == {"Carrera Popular Villa de Aranjuez", "Carrera Popular Villa de Cerceda", "Wings for Life"}
    aranjuez = by_name["Carrera Popular Villa de Aranjuez"]
    assert aranjuez.fuentes == ["sportmaniacs", "running_life"]
    assert aranjuez.distancias_km == [5.0, 10.0]
    assert aranjuez.inscripcion_estado.value == "abierta"
    assert by_name["Carrera Popular Villa de Cerceda"].municipio == "El Boalo"
    assert by_name["Wings for Life"].notas == "sin distancia: revisar"

    assert stats.discarded == {
        "municipio fuera de la región": 1,
        "no es carrera a pie": 1,
        "ya celebrada": 1,
        "ninguna distancia entre 4.5 y 42.5 km": 1,
    }
    assert (stats.final, stats.multi_source, stats.without_distance) == (3, 1, 1)
    assert "Tras deduplicar: 3 carreras" in format_stats(stats)
