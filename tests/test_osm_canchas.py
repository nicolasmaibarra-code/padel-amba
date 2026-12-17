"""Canchas fuera de ATC desde OpenStreetMap. Las respuestas de Overpass se simulan."""
import json

import pytest
import requests

import osm_canchas
from conftest import CABALLITO, CANUELAS, GEO, MAR_DEL_PLATA, MORON, PALERMO, QUILMES


def cancha(eid, punto, nombre=None, tipo="way", **tags):
    """Un elemento de Overpass con sport=padel, como lo devuelve `out center tags`."""
    e = {"type": tipo, "id": eid, "tags": {"sport": "padel", "leisure": "pitch", **tags}}
    if nombre:
        e["tags"]["name"] = nombre
    if tipo == "node":
        e["lat"], e["lon"] = punto
    else:
        e["center"] = {"lat": punto[0], "lon": punto[1]}
    return e


def corrido(punto, metros):
    """El punto desplazado hacia el norte (1 grado de latitud ~ 111 km)."""
    return (punto[0] + metros / 111_195, punto[1])


@pytest.fixture(scope="module")
def zonas():
    return osm_canchas.build_db.cargar_zonas(GEO)


def test_distancia_aproximada():
    assert osm_canchas.distancia_m(PALERMO, corrido(PALERMO, 500)) == pytest.approx(500, rel=0.01)


def test_agrupa_canchas_vecinas_en_un_sitio():
    sitios = osm_canchas.agrupar([
        cancha(1, MORON), cancha(2, corrido(MORON, 40)), cancha(3, corrido(MORON, 80), "Morón Pádel"),
        cancha(4, corrido(MORON, 2000)),
    ])
    assert len(sitios) == 2
    grande = next(s for s in sitios if s["canchas"] == 3)
    assert grande["nombre"] == "Morón Pádel"
    assert grande["osm"] == "way/3", "el link apunta al elemento que tiene el nombre"


def test_el_club_cuenta_como_sitio_pero_no_como_cancha():
    sitios = osm_canchas.agrupar([
        {"type": "node", "id": 9, "lat": QUILMES[0], "lon": QUILMES[1],
         "tags": {"leisure": "sports_centre", "name": "Quilmes  Padel  Club"}},
        cancha(10, corrido(QUILMES, 30)),
    ])
    assert sitios == [{"lat": QUILMES[0], "lng": QUILMES[1], "nombre": "Quilmes Padel Club",
                       "canchas": 1, "osm": "node/9"}]


def test_ignora_lo_que_no_es_padel():
    assert osm_canchas.agrupar([{"type": "way", "id": 1, "center": {"lat": MORON[0], "lon": MORON[1]},
                                 "tags": {"sport": "tennis", "leisure": "pitch"}}]) == []
    assert osm_canchas.es_padel({"name": "Club de Pádel Norte"})
    assert osm_canchas.es_padel({"sport": "tennis;padel"})


def test_palabras_ignora_tildes_y_genericas():
    assert osm_canchas.palabras("Club de Pádel Ñandú") == {"nandu"}
    assert osm_canchas.palabras(None) == set()


def test_descarta_lo_que_ya_esta_en_atc(zonas):
    atc = [(*PALERMO, "Palermo Padel"), (*MORON, "Club Ferrocarril Oeste")]
    sitios = [
        {"lat": corrido(PALERMO, 200)[0], "lng": PALERMO[1], "nombre": "Otro nombre", "canchas": 2, "osm": "way/1"},
        {"lat": corrido(MORON, 900)[0], "lng": MORON[1], "nombre": "Club Ferrocarril Oeste", "canchas": 1,
         "osm": "way/2"},
        {"lat": corrido(MORON, 3000)[0], "lng": MORON[1], "nombre": "Ferrocarril Oeste", "canchas": 1,
         "osm": "way/3"},
        {"lat": corrido(PALERMO, 600)[0], "lng": PALERMO[1], "nombre": "Padel Lab", "canchas": 1, "osm": "way/4"},
    ]
    quedan = [s["osm"] for s in osm_canchas.filtrar(sitios, atc, zonas)]
    assert quedan == ["way/3", "way/4"], "cerca o con el mismo nombre a menos de 1,5 km es el club de ATC"


def test_filtra_area_y_canchas_sueltas_sin_nombre(zonas):
    def sitio(osm, punto, nombre=None, canchas=1):
        return {"lat": punto[0], "lng": punto[1], "nombre": nombre, "canchas": canchas, "osm": osm}

    sitios = [sitio("way/1", CABALLITO, canchas=2), sitio("way/2", QUILMES, "Quilmes Pádel"),
              sitio("way/3", MORON), sitio("way/4", CANUELAS, "Cañuelas Pádel"),
              sitio("way/5", MAR_DEL_PLATA, "Mar del Plata Pádel")]
    quedan = {s["osm"]: (s["partido"], s["comuna"]) for s in osm_canchas.filtrar(sitios, [], zonas)}
    assert quedan == {"way/1": ("CABA", "Comuna 6"), "way/2": ("Quilmes", None)}


def test_main_escribe_el_geojson(tmp_path):
    (tmp_path / "docs" / "data").mkdir(parents=True)
    (tmp_path / "docs" / "data" / "clubes.geojson").write_text(json.dumps({"features": [
        {"geometry": {"coordinates": [PALERMO[1], PALERMO[0]]}, "properties": {"nombre": "Palermo Padel"}}]}))
    elementos = [cancha(1, PALERMO, "Palermo Padel"), cancha(2, CABALLITO, "Caballito Pádel"),
                 cancha(3, corrido(CABALLITO, 50))]
    osm_canchas.main(root=tmp_path, geo=GEO, elementos=elementos)
    gj = json.loads((tmp_path / "docs" / "data" / "otras_canchas.geojson").read_text())
    assert [f["properties"] for f in gj["features"]] == [
        {"id": "way/2", "nombre": "Caballito Pádel", "partido": "CABA", "comuna": "Comuna 6", "canchas": 2,
         "osm_url": "https://www.openstreetmap.org/way/2"}]
    lng, lat = gj["features"][0]["geometry"]["coordinates"]
    assert (lat, lng) == pytest.approx(CABALLITO)


def test_si_overpass_falla_se_mantiene_el_archivo(tmp_path, monkeypatch):
    def caido(*a, **k):
        raise requests.ConnectionError("sin red")

    monkeypatch.setattr(osm_canchas.requests, "post", caido)
    salida = tmp_path / "docs" / "data" / "otras_canchas.geojson"
    salida.parent.mkdir(parents=True)
    salida.write_text('{"type":"FeatureCollection","features":[]}')
    assert osm_canchas.main(root=tmp_path, geo=GEO) is None
    assert salida.read_text() == '{"type":"FeatureCollection","features":[]}'


def test_descargar_prueba_el_siguiente_servidor(monkeypatch):
    llamados = []

    class Resp:
        def __init__(self, ok, tipo, datos=None):
            self.ok, self.status_code, self.headers, self._d = ok, 200 if ok else 502, {"content-type": tipo}, datos

        def json(self):
            return self._d

    respuestas = [Resp(False, "text/html"), Resp(True, "text/html"), Resp(True, "application/json", {"elements": [1]})]

    def post(url, **k):
        llamados.append(url)
        return respuestas[len(llamados) - 1]

    monkeypatch.setattr(osm_canchas.requests, "post", post)
    monkeypatch.setattr(osm_canchas, "SERVIDORES", ["a", "b", "c"])
    assert osm_canchas.descargar() == [1]
    assert llamados == ["a", "b", "c"]
