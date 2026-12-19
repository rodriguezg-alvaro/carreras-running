from datetime import date
from pathlib import Path

from carreras.audit import Candidate, classify
from carreras.geo import Municipalities

ROOT = Path(__file__).resolve().parents[1]
MUNIS = Municipalities(ROOT / "config/municipios/es-madrid.csv", ROOT / "config/municipios/es-madrid-alias.csv")

MASTER = [
    Candidate("San Silvestre Cosladeña", date(2026, 12, 31), "Coslada", "maestro"),
    Candidate("Carrera la Cabrereña", date(2026, 12, 20), "La Cabrera", "maestro", urls=("https://youevent.es/x?id=1",)),
    Candidate("Media Maratón de Getafe", date(2027, 1, 31), "Getafe", "maestro"),
]
RAW = [Candidate("Cross de Sanse", date(2027, 2, 21), "San Sebastián de los Reyes", "gotrail", distancias="4 km")]


def row(nombre, municipio, fecha="", url=""):
    return {"nombre": nombre, "municipio": municipio, "fecha": fecha, "url": url}


def test_classify():
    assert classify(row("XXII San Silvestre Cosladeña 2026", "Coslada", "2026-12-31"), MASTER, RAW, MUNIS)[0] == "encontrada"
    assert classify(row("III Carrera de Navidad", "La Cabrera", url="https://youevent.es/x?id=1"), MASTER, RAW, MUNIS)[0] == "encontrada"
    assert classify(row("Media Maratón Getafe", "Getafe", "2028-01-30"), MASTER, RAW, MUNIS)[0] == "otra edición"
    result, detail = classify(row("Cross de Sanse", "San Sebastián de los Reyes"), MASTER, RAW, MUNIS)
    assert result == "descartada" and "4 km" in detail
    assert classify(row("Medio Maratón Las Rozas", "Las Rozas", "2027-03-07"), MASTER, RAW, MUNIS)[0] == "falta"
    assert classify(row("Trail Laxe Dos Bolos", "Caldas de Reyes"), MASTER, RAW, MUNIS)[0] == "fuera"
    assert classify(row("Cross Cosladeño", "Coslada", "2026-12-30"), MASTER, RAW, MUNIS)[0] == "dudosa"
