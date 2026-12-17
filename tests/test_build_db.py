"""Pipeline de build_db sobre datos sintéticos con casos borde conocidos."""
import json
import sqlite3

import pandas as pd
import pytest

import build_db
from conftest import GEO, LUNES, NOMBRE_XSS, SABADO, club, escenario, escribir_raw, turno


# ---------------------------------------------------------------- franjas horarias

@pytest.mark.parametrize("fecha, inicio, esperada", [
    ("2026-12-21", "2026-12-21T08:00", "valle"),    # lunes temprano
    ("2026-12-21", "2026-12-21T16:30", "valle"),    # último turno antes del corte
    ("2026-12-21", "2026-12-21T17:00", "pico"),     # el corte es a las 17 en punto
    ("2026-12-25", "2026-12-25T21:00", "pico"),     # viernes a la noche
    ("2026-12-21", "2026-12-22T00:30", "pico"),     # madrugada: cuenta como la noche del lunes
    ("2026-12-25", "2026-12-26T01:00", "pico"),     # viernes después de medianoche sigue siendo viernes
    ("2026-12-19", "2026-12-19T10:00", "finde"),    # sábado a la mañana
    ("2026-12-20", "2026-12-20T23:00", "finde"),    # domingo a la noche
    ("2026-12-20", "2026-12-21T00:30", "finde"),    # domingo después de medianoche
])
def test_franja_horaria(fecha, inicio, esperada):
    t = pd.DataFrame([{"fecha_consulta": fecha, "inicio": inicio + "-03:00"}])
    assert build_db.asignar_franjas(t)["franja"].iloc[0] == esperada


def test_el_corte_de_pico_es_a_las_17():
    assert build_db.HORA_PICO == 17


# ---------------------------------------------------------------- ubicación

def test_clasifica_caba_conurbano_y_periurbano(salida_sintetica):
    c = salida_sintetica["clubes_por_id"]
    assert (c.loc["1", "area"], c.loc["1", "partido"], c.loc["1", "comuna"]) == ("CABA", "CABA", "Comuna 14")
    assert (c.loc["2", "area"], c.loc["2", "partido"]) == ("Conurbano", "Morón")
    assert (c.loc["3", "area"], c.loc["3", "partido"]) == ("Periurbano", "Cañuelas")
    assert c.loc["2", "cordon"] == 1 and c.loc["2", "corredor"] == "Oeste"


def test_descarta_clubes_fuera_del_area_o_sin_coordenadas(salida_sintetica):
    ids = set(salida_sintetica["clubes"]["club_id"])
    assert ids == {"1", "2", "3", "6", "7"}


# ---------------------------------------------------------------- precios

def test_precio_es_la_mediana_de_los_turnos(salida_sintetica):
    c = salida_sintetica["clubes_por_id"].loc["1"]
    assert c["precio_90"] == 70000          # mediana de 60, 64, 70, 80 y 90 mil
    assert (c["precio_90_min"], c["precio_90_max"]) == (60000, 90000)
    assert c["precio_60"] == 40000


def test_precio_por_franja(salida_sintetica):
    c = salida_sintetica["clubes_por_id"].loc["1"]
    assert c["precio_90_valle"] == 62000    # 60 y 64 mil
    assert c["precio_90_pico"] == 85000     # 80 mil a las 19 y 90 mil a las 00:30
    assert c["precio_90_finde"] == 70000


def test_descarta_precios_absurdos(salida_sintetica):
    turnos = salida_sintetica["turnos"]
    assert turnos["precio"].between(1000, 1_000_000, inclusive="neither").all()


def test_ignora_canchas_que_no_son_de_padel(salida_sintetica):
    c = salida_sintetica["clubes_por_id"].loc["1"]
    assert c["precio_90_max"] < 200000
    assert c["canchas_con_turnos"] == 1
    assert "1-9" not in set(salida_sintetica["canchas"]["court_id"])


def test_club_sin_turnos_queda_con_precios_vacios(salida_sintetica):
    c = salida_sintetica["clubes_por_id"].loc["6"]
    assert pd.isna(c["precio_60"]) and pd.isna(c["precio_90"])
    assert c["turnos_muestra"] == 0 and c["canchas_con_turnos"] == 0


def test_club_sin_turnos_de_60_minutos(salida_sintetica):
    c = salida_sintetica["clubes_por_id"].loc["2"]
    assert pd.isna(c["precio_60"]) and c["precio_90"] == 52500


# ---------------------------------------------------------------- textos

def test_normaliza_espacios_y_conserva_acentos(salida_sintetica):
    c = salida_sintetica["clubes_por_id"]
    assert c.loc["1", "nombre"] == "Club Palermo Pádel"
    assert c.loc["2", "nombre"] == 'Pádel "El Ñandú" & Cía'


def test_no_altera_nombres_con_html(salida_sintetica):
    # El escape es responsabilidad del mapa (ver test_mapa_web.py); los datos se guardan tal cual.
    assert salida_sintetica["clubes_por_id"].loc["7", "nombre"] == NOMBRE_XSS


# ---------------------------------------------------------------- archivos de salida

def test_sqlite_tiene_las_tablas_e_indices(salida_sintetica):
    db = salida_sintetica["root"] / "data" / "padel_amba.sqlite"
    with sqlite3.connect(db) as con:
        objetos = {r[0] for r in con.execute("SELECT name FROM sqlite_master")}
    assert {"clubes", "canchas", "turnos", "metadata", "historico",
            "ix_turnos_club", "ix_canchas_club"} <= objetos


def test_csv_publicado_es_legible_en_excel(salida_sintetica):
    csv = salida_sintetica["root"] / "docs" / "data" / "clubes_padel_amba.csv"
    assert csv.read_bytes().startswith(b"\xef\xbb\xbf"), "UTF-8 con BOM para que Excel lea los acentos"
    df = pd.read_csv(csv, dtype={"club_id": str})
    assert "logo_url" not in df.columns
    assert len(df) == 5


def test_geojson_solo_incluye_caba_y_conurbano(salida_sintetica):
    feats = salida_sintetica["geojson"]["features"]
    assert {f["properties"]["club_id"] for f in feats} == {"1", "2", "6", "7"}
    for f in feats:
        lng, lat = f["geometry"]["coordinates"]
        assert -59.2 < lng < -57.9 and -35.2 < lat < -34.2
        assert "telefono" not in f["properties"], "el teléfono no se publica en el mapa"


def test_geojson_es_json_estricto(salida_sintetica):
    texto = (salida_sintetica["root"] / "docs" / "data" / "clubes.geojson").read_text()
    json.loads(texto, parse_constant=lambda c: pytest.fail(f"valor no estándar: {c}"))


def test_zonas_cubren_24_partidos_y_15_comunas(salida_sintetica):
    props = [f["properties"] for f in salida_sintetica["zonas"]["features"]]
    assert len(props) == 39
    assert sum(p["tipo"] == "Comuna" for p in props) == 15
    por_nombre = {p["nombre"]: p for p in props}
    assert por_nombre["CABA · Comuna 14"]["clubes"] == 1
    assert por_nombre["CABA · Comuna 14"]["precio_90"] == 70000
    assert por_nombre["Morón"]["precio_90"] == 52500
    assert por_nombre["Quilmes"]["clubes"] == 1 and por_nombre["Quilmes"]["precio_90"] is None


def test_meta_resume_el_relevamiento(salida_sintetica):
    meta = salida_sintetica["meta"]
    assert meta["clubes"] == 4
    assert meta["hora_pico"] == 17
    assert meta["fechas"] == ["2026-12-19", "2026-12-20", "2026-12-21"]
    assert meta["relevamientos"] == [{"fecha": "2026-12-17", "CABA": 68000, "Conurbano": 52500}]


# ---------------------------------------------------------------- corridas sucesivas

def test_el_historico_acumula_relevamientos(tmp_path):
    clubes = [club("1", "A", (-34.5806, -58.4250)), club("2", "B", (-34.6534, -58.6198))]
    escribir_raw(tmp_path, clubes, [turno("1", LUNES, "10:00", 90, 60000), turno("2", SABADO, "10:00", 90, 40000)],
                 scraped_at="2026-12-10T13:00:00+00:00")
    build_db.main(tmp_path, geo=GEO)
    escribir_raw(tmp_path, clubes, [turno("1", LUNES, "10:00", 90, 66000), turno("2", SABADO, "10:00", 90, 44000)],
                 scraped_at="2026-12-17T13:00:00+00:00")
    build_db.main(tmp_path, geo=GEO)

    meta = json.loads((tmp_path / "docs" / "data" / "meta.json").read_text())
    assert meta["relevamientos"] == [
        {"fecha": "2026-12-10", "CABA": 60000, "Conurbano": 40000},
        {"fecha": "2026-12-17", "CABA": 66000, "Conurbano": 44000},
    ]
    assert len(list((tmp_path / "data" / "historico").glob("clubes_*.csv"))) == 2


def test_volver_a_correr_el_mismo_dia_no_duplica(tmp_path):
    escribir_raw(tmp_path, *escenario())
    build_db.main(tmp_path, geo=GEO)
    build_db.main(tmp_path, geo=GEO)
    with sqlite3.connect(tmp_path / "data" / "padel_amba.sqlite") as con:
        assert con.execute("SELECT COUNT(*) FROM clubes").fetchone()[0] == 5
        assert con.execute("SELECT COUNT(*) FROM historico").fetchone()[0] == 5


def test_sin_turnos_falla_con_un_mensaje_claro(tmp_path):
    escribir_raw(tmp_path, [club("1", "A", (-34.5806, -58.4250))], [])
    with pytest.raises(SystemExit, match="vacío"):
        build_db.main(tmp_path, geo=GEO)
