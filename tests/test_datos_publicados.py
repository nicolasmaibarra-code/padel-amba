"""Controles de calidad sobre los datos que están publicados en el repo.

El workflow diario corre este archivo después de cada relevamiento y antes de commitear:
si ATC cambia su API o el scraping vuelve incompleto, el mapa no se actualiza con datos rotos.
"""
import json
import os
import re
import sqlite3
from datetime import date, datetime

import pandas as pd
import pytest

from conftest import ROOT

DOCS = ROOT / "docs"
DB = ROOT / "data" / "padel_amba.sqlite"

PRECIOS = ["precio_60", "precio_60_min", "precio_60_max", "precio_90", "precio_90_min", "precio_90_max",
           "precio_90_valle", "precio_90_pico", "precio_90_finde",
           "precio_60_valle", "precio_60_pico", "precio_60_finde"]
COLUMNAS = {"club_id", "nombre", "direccion", "localidad_atc", "partido", "comuna", "area", "cordon",
            "corredor", "lat", "lng", "canchas_con_turnos", "canchas_cubiertas", "turnos_muestra",
            "rating", "telefono", "url_atc", *PRECIOS}


def ninguno(filas, motivo):
    """Falla mostrando las filas que no cumplen, en vez del volcado de pandas."""
    if len(filas):
        if isinstance(filas, pd.DataFrame):
            muestra = filas.head(10).to_string(max_colwidth=90)
        else:
            muestra = "\n".join(map(str, list(filas)[:10]))
        pytest.fail(f"{len(filas)} {motivo}:\n{muestra}")


@pytest.fixture(scope="module")
def csv():
    return pd.read_csv(DOCS / "data" / "clubes_padel_amba.csv", dtype={"club_id": str})


@pytest.fixture(scope="module")
def geo():
    return json.loads((DOCS / "data" / "clubes.geojson").read_text())


@pytest.fixture(scope="module")
def zonas():
    return json.loads((DOCS / "data" / "zonas.geojson").read_text())


@pytest.fixture(scope="module")
def meta():
    return json.loads((DOCS / "data" / "meta.json").read_text())


# ---------------------------------------------------------------- esquema y volumen

def test_csv_tiene_todas_las_columnas(csv):
    assert set(csv.columns) == COLUMNAS


def test_club_id_es_unico(csv):
    ninguno(csv.loc[csv["club_id"].duplicated(keep=False), ["club_id", "nombre"]], "ids repetidos")


def test_volumen_razonable(csv, geo):
    # Un relevamiento normal trae más de 200 clubes. Si cae a la mitad, algo se rompió.
    assert len(csv) >= 150
    assert len(geo["features"]) >= 120
    assert csv["precio_90"].notna().mean() >= 0.8, "la mayoría de los clubes tiene precio de 90 min"


def test_areas_y_comunas_son_consistentes(csv):
    assert set(csv["area"]) <= {"CABA", "Conurbano", "Periurbano"}
    caba = csv["area"] == "CABA"
    ninguno(csv.loc[caba & ~csv["comuna"].fillna("").str.fullmatch(r"Comuna \d{1,2}"), ["nombre", "comuna"]],
            "clubes de CABA sin comuna válida")
    ninguno(csv.loc[~caba & csv["comuna"].notna(), ["nombre", "partido", "comuna"]],
            "clubes fuera de CABA con comuna")
    ninguno(csv.loc[caba & (csv["partido"] != "CABA"), ["nombre", "partido"]], "clubes de CABA con partido")


def test_coordenadas_dentro_del_amba(csv):
    fuera = ~(csv["lat"].between(-35.4, -34.0) & csv["lng"].between(-59.4, -57.8))
    ninguno(csv.loc[fuera, ["nombre", "lat", "lng"]], "clubes fuera del AMBA")


def test_links_a_atc(csv):
    # Los permalinks pueden traer caracteres como "@" (p. ej. "amig@s"), válidos en una URL
    urls = csv["url_atc"].dropna()
    ninguno(urls[~urls.str.fullmatch(r"https://atcsports\.com\.ar/venues/[^\s/?#]+")], "links mal formados")


# ---------------------------------------------------------------- precios

@pytest.mark.parametrize("col", PRECIOS)
def test_precios_en_rango(csv, col):
    fuera = ~csv[col].between(1000, 1_000_000, inclusive="neither") & csv[col].notna()
    ninguno(csv.loc[fuera, ["nombre", col]], f"valores de {col} fuera de rango")


@pytest.mark.parametrize("dur", [60, 90])
def test_mediana_entre_minimo_y_maximo(csv, dur):
    d = csv.dropna(subset=[f"precio_{dur}"])
    mal = (d[f"precio_{dur}_min"] > d[f"precio_{dur}"]) | (d[f"precio_{dur}"] > d[f"precio_{dur}_max"])
    ninguno(d.loc[mal, ["nombre", f"precio_{dur}_min", f"precio_{dur}", f"precio_{dur}_max"]],
            "medianas fuera del rango mínimo-máximo")


def test_noventa_minutos_cuesta_mas_que_sesenta(csv):
    # Puede haber excepciones (promos, muestras chicas), pero deben ser pocas.
    d = csv.dropna(subset=["precio_60", "precio_90"])
    assert (d["precio_90"] >= d["precio_60"]).mean() >= 0.9


def test_el_pico_no_es_mas_barato_que_el_valle(csv):
    assert csv["precio_90_pico"].median() >= csv["precio_90_valle"].median()


# ---------------------------------------------------------------- archivos del mapa

def test_geojson_coincide_con_el_csv(csv, geo):
    ids_mapa = {f["properties"]["club_id"] for f in geo["features"]}
    ids_csv = set(csv.loc[csv["area"].isin(["CABA", "Conurbano"]), "club_id"])
    ninguno(sorted(ids_mapa ^ ids_csv), "clubes que están en el mapa o en el CSV pero no en ambos")


def test_geojson_tiene_lo_que_usa_el_mapa(geo):
    requeridas = {"club_id", "nombre", "partido", "comuna", "area", "precio_60", "precio_90",
                  "precio_90_valle", "precio_90_pico", "precio_90_finde", "url_atc"}
    for f in geo["features"]:
        assert f["geometry"]["type"] == "Point"
        assert requeridas <= set(f["properties"])
        assert "telefono" not in f["properties"]


def test_cada_club_del_mapa_cae_en_una_zona(geo, zonas):
    assert len(zonas["features"]) == 39
    assert sum(z["properties"]["clubes"] for z in zonas["features"]) == len(geo["features"])
    codigos = [z["properties"]["codigo"] for z in zonas["features"]]
    assert len(codigos) == len(set(codigos)), "el mapa usa el código como id de la zona"


def test_meta_es_consistente(meta, geo):
    assert meta["clubes"] == len(geo["features"])
    assert meta["hora_pico"] == 17
    fechas = [date.fromisoformat(f) for f in meta["fechas"]]
    assert fechas == sorted(fechas)
    assert any(f.weekday() >= 5 for f in fechas) and any(f.weekday() < 5 for f in fechas)
    relevado = datetime.fromisoformat(meta["scraped_at"]).date()
    assert all(relevado <= f for f in fechas), "se muestrean turnos futuros"
    assert meta["relevamientos"][-1]["fecha"] == relevado.isoformat()


@pytest.fixture(scope="module")
def otras():
    return json.loads((DOCS / "data" / "otras_canchas.geojson").read_text())


def test_canchas_fuera_de_atc_tienen_lo_que_usa_el_mapa(otras):
    assert 10 <= len(otras["features"]) <= 1000
    ids = [f["properties"]["id"] for f in otras["features"]]
    ninguno(sorted({i for i in ids if ids.count(i) > 1}), "ids de OSM repetidos")
    for f in otras["features"]:
        p = f["properties"]
        assert f["geometry"]["type"] == "Point"
        assert re.fullmatch(r"(node|way|relation)/\d+", p["id"])
        assert p["osm_url"] == f"https://www.openstreetmap.org/{p['id']}"
        assert p["nombre"] or (p["canchas"] or 0) >= 2
        assert "precio_90" not in p


def test_canchas_fuera_de_atc_caen_en_caba_o_el_conurbano(otras, zonas):
    nombres = {z["properties"]["nombre"] for z in zonas["features"]}
    malos = [f["properties"] for f in otras["features"]
             if (f"CABA · {f['properties']['comuna']}" if f["properties"]["comuna"] else f["properties"]["partido"])
             not in nombres
             or (f["properties"]["partido"] == "CABA") != bool(f["properties"]["comuna"])]
    ninguno(malos, "canchas fuera de ATC con zona inválida")


def test_canchas_fuera_de_atc_no_repiten_clubes_de_atc(otras, geo):
    import osm_canchas
    clubes = [(*f["geometry"]["coordinates"][::-1], f["properties"]["nombre"]) for f in geo["features"]]
    repetidas = [f["properties"] for f in otras["features"]
                 if osm_canchas.es_de_atc({"lat": f["geometry"]["coordinates"][1], "lng": f["geometry"]["coordinates"][0],
                                           "nombre": f["properties"]["nombre"]}, clubes)]
    ninguno(repetidas, "canchas de OSM que ya están en ATC")


def test_existe_la_foto_historica_del_relevamiento(meta):
    fecha = meta["scraped_at"][:10]
    assert (ROOT / "data" / "historico" / f"clubes_{fecha}.csv").exists()


# ---------------------------------------------------------------- base SQLite

@pytest.fixture(scope="module")
def db():
    # La base no está en git (se publica en el release "datos"). En el workflow diario se acaba
    # de generar y estos tests son obligatorios; en un clon nuevo se saltean.
    if not DB.exists():
        if os.environ.get("PADEL_EXIGIR_SQLITE"):
            pytest.fail(f"no se generó {DB}")
        pytest.skip("la base SQLite se genera con build_db.py o se descarga del release 'datos'")
    with sqlite3.connect(DB) as con:
        yield con


def test_sqlite_coincide_con_el_csv(db, csv):
    assert db.execute("SELECT COUNT(*) FROM clubes").fetchone()[0] == len(csv)
    huerfanos = db.execute("SELECT COUNT(*) FROM turnos WHERE club_id NOT IN (SELECT club_id FROM clubes)")
    assert huerfanos.fetchone()[0] == 0


def test_franjas_de_los_turnos_guardados(db):
    t = pd.read_sql("SELECT fecha_consulta, hora, franja FROM turnos", db)
    finde = pd.to_datetime(t["fecha_consulta"]).dt.day_of_week >= 5
    ninguno(t[finde & (t["franja"] != "finde")], "turnos de fin de semana mal clasificados")
    valle = t[~finde & (t["franja"] == "valle")]
    ninguno(valle[~valle["hora"].between("06:00", "16:59")], "turnos de valle fuera de horario")
    pico = t[~finde & (t["franja"] == "pico")]
    ninguno(pico[pico["hora"].between("06:00", "16:59")], "turnos de pico antes de las 17")


# ---------------------------------------------------------------- página

def test_la_pagina_referencia_archivos_que_existen():
    html = (DOCS / "index.html").read_text()
    for ruta in re.findall(r"['\"](data/[\w.]+)['\"]", html):
        assert (DOCS / ruta).exists(), ruta
    assert (DOCS / "og.jpg").exists() and 'property="og:image"' in html


def test_librerias_externas_con_version_fija():
    html = (DOCS / "index.html").read_text()
    externos = re.findall(r'(?:src|href)="(https://unpkg\.com/[^"]+)"', html)
    assert externos, "el mapa usa MapLibre desde unpkg"
    for url in externos:
        assert re.search(r"@\d+\.\d+\.\d+/", url), f"sin versión fija: {url}"
