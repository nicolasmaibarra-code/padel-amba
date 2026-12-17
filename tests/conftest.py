"""Fixtures compartidas.

Los tests nunca llaman a la API de ATC: las respuestas se simulan. Los datos sintéticos se
arman en un directorio temporal con la misma estructura que el repo (data/raw/...), así el
pipeline real corre de punta a punta sin tocar los archivos publicados.
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scraper"))

GEO = ROOT / "data" / "geo" / "departamentos_amba.geojson"

# Puntos de referencia (lat, lng) verificados contra los polígonos del IGN
PALERMO = (-34.5806, -58.4250)      # CABA, Comuna 14
CABALLITO = (-34.6186, -58.4425)    # CABA, Comuna 6
MORON = (-34.6534, -58.6198)        # Conurbano
QUILMES = (-34.7206, -58.2546)      # Conurbano
CANUELAS = (-35.0518, -58.7608)     # Periurbano (fuera de los 24 partidos)
MAR_DEL_PLATA = (-38.0, -57.55)     # fuera de todos los polígonos

# Fechas de diciembre de 2026: 19 sábado, 20 domingo, 21 lunes
SABADO, DOMINGO, LUNES = "2026-12-19", "2026-12-20", "2026-12-21"


def club(cid, nombre, punto=None, **extra):
    c = {"id": cid, "name": nombre, "permalink": f"club-{cid}", "phone": "1100000000",
         "rating": {"stars": 4.5}, "logo_url": None}
    if punto:
        c["location"] = {"lat": punto[0], "lng": punto[1], "name": f"Calle {cid} 123",
                         "zone": {"name": "Localidad"}}
    c.update(extra)
    return c


def turno(club_id, fecha, hora, duracion, precio, *, court="1", deporte="7", cubierta=True, dia=None):
    """Un turno libre tal como lo guarda scrape_atc.turnos_club()."""
    return {"club_id": club_id, "fecha_consulta": fecha, "court_id": f"{club_id}-{court}",
            "cancha": f"Cancha {court}", "sport_ids": [deporte], "cubierta": cubierta,
            "superficie": "synthetic", "iluminacion": True,
            "inicio": f"{dia or fecha}T{hora}-03:00", "duracion": duracion,
            "precio": float(precio), "moneda": "ARS"}


def escribir_raw(root, clubes, turnos, scraped_at="2026-12-17T13:00:00+00:00"):
    raw = Path(root) / "data" / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    fechas = sorted({t["fecha_consulta"] for t in turnos})
    (raw / "clubes.json").write_text(json.dumps(
        {"scraped_at": scraped_at, "fechas": fechas, "clubes": {c["id"]: c for c in clubes}},
        ensure_ascii=False))
    (raw / "turnos.jsonl").write_text("".join(json.dumps(t, ensure_ascii=False) + "\n" for t in turnos))


NOMBRE_XSS = '<img src=x onerror="window.__xss=1">Zzxss'


def escenario():
    """Siete clubes que cubren los casos borde del pipeline."""
    clubes = [
        club("1", "  Club   Palermo  Pádel ", PALERMO),
        club("2", 'Pádel "El Ñandú" & Cía', MORON),
        club("3", "Cañuelas Pádel", CANUELAS),
        club("4", "Club de la Costa", MAR_DEL_PLATA),
        club("5", "Club sin ubicación"),
        club("6", "Club sin turnos", QUILMES),
        club("7", NOMBRE_XSS, CABALLITO),
    ]
    turnos = [
        # Club 1: valle, pico, pico de madrugada, finde y 60 min
        turno("1", LUNES, "10:00", 90, 60000),
        turno("1", LUNES, "11:00", 90, 64000),
        turno("1", LUNES, "19:00", 90, 80000),
        turno("1", LUNES, "00:30", 90, 90000, dia="2026-12-22"),   # después de medianoche
        turno("1", SABADO, "10:00", 90, 70000),
        turno("1", LUNES, "10:00", 60, 40000),
        # Club 1: valores que se descartan
        turno("1", LUNES, "12:00", 90, 0),
        turno("1", LUNES, "13:00", 90, 5_000_000),
        turno("1", LUNES, "14:00", 90, 200000, court="9", deporte="1"),   # cancha de tenis
        # Club 2: sólo 90 min
        turno("2", DOMINGO, "18:00", 90, 50000),
        turno("2", LUNES, "18:00", 90, 55000, cubierta=False),
        # Club 3: periurbano
        turno("3", SABADO, "09:00", 90, 30000),
        # Club 4: fuera del área
        turno("4", SABADO, "09:00", 90, 99000),
        # Club 7: nombre con HTML
        turno("7", LUNES, "20:00", 60, 45000),
        turno("7", LUNES, "20:00", 90, 66000),
    ]
    return clubes, turnos


@pytest.fixture(scope="session")
def salida_sintetica(tmp_path_factory):
    """Corre build_db.main() sobre el escenario sintético y devuelve todo lo que escribió."""
    import sqlite3

    import pandas as pd

    import build_db

    root = tmp_path_factory.mktemp("proyecto")
    escribir_raw(root, *escenario())
    build_db.main(root, geo=GEO)
    docs = root / "docs" / "data"
    with sqlite3.connect(root / "data" / "padel_amba.sqlite") as con:
        tablas = {t: pd.read_sql(f"SELECT * FROM {t}", con)
                  for t in ("clubes", "canchas", "turnos", "metadata", "historico")}
    return {
        "root": root,
        **tablas,
        "clubes_por_id": tablas["clubes"].set_index("club_id"),
        "geojson": json.loads((docs / "clubes.geojson").read_text()),
        "zonas": json.loads((docs / "zonas.geojson").read_text()),
        "meta": json.loads((docs / "meta.json").read_text()),
    }
