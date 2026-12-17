"""
Canchas de pádel que figuran en OpenStreetMap pero no publican turnos en ATC.

No traen precio: sirven para que el mapa muestre dónde hay canchas aunque el club no use ATC.
Datos © colaboradores de OpenStreetMap, licencia ODbL (https://www.openstreetmap.org/copyright).

Pasos
1. Consulta Overpass: todo lo etiquetado sport=padel (o con "pádel" en el nombre) en el AMBA.
2. Agrupa en sitios: OSM suele cargar cada cancha por separado, así que se unen los elementos
   a menos de 120 m.
3. Descarta los sitios a menos de 250 m de un club de ATC (ya están en el mapa), o con el mismo
   nombre a menos de 1,5 km (OSM a veces ubica el club en otra parte del predio).
4. Se queda con CABA y los 24 partidos, y con los sitios que tienen nombre o al menos 2 canchas
   (una cancha suelta sin nombre suele ser de una casa o un country).

Salida: docs/data/otras_canchas.geojson
Uso:    python scraper/osm_canchas.py      (después de build_db.py)
Si Overpass no responde, deja el archivo anterior y sale sin error.
"""
import json
import logging
import math
import re
import sys
import unicodedata
from pathlib import Path

import requests

import build_db

ROOT = Path(__file__).resolve().parents[1]
BBOX = (-35.05, -59.10, -34.30, -58.10)          # sur, oeste, norte, este
SERVIDORES = [
    "https://overpass-api.de/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
CONSULTA = ('[out:json][timeout:120][bbox:{},{},{},{}];'
            '(nwr[sport~"padel"];nwr[name~"p[aá]del",i];);out center tags;').format(*BBOX)
UA = "padel-amba (https://github.com/nicolasmaibarra-code/padel-amba)"
RADIO_SITIO_M = 120
RADIO_ATC_M = 250
RADIO_MISMO_NOMBRE_M = 1500                      # mismo nombre y cerca: es el club de ATC mal ubicado en OSM
GENERICAS = {"club", "padel", "de", "del", "la", "el", "los", "las", "y", "center", "centro", "cancha", "canchas"}

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("osm")


def distancia_m(a, b):
    """Distancia aproximada en metros entre dos puntos (lat, lng); alcanza para cientos de metros."""
    dx = math.radians(b[1] - a[1]) * math.cos(math.radians((a[0] + b[0]) / 2))
    dy = math.radians(b[0] - a[0])
    return 6_371_000 * math.hypot(dx, dy)


def descargar():
    for url in SERVIDORES:
        try:
            r = requests.post(url, data={"data": CONSULTA}, timeout=200, headers={"User-Agent": UA})
            if r.ok and "json" in r.headers.get("content-type", ""):
                return r.json()["elements"]
            log.warning("%s respondió %s %s", url, r.status_code, r.headers.get("content-type"))
        except (requests.RequestException, ValueError) as e:
            log.warning("%s falló: %s", url, e)
    return None


def es_padel(tags):
    return "padel" in tags.get("sport", "") or "padel" in tags.get("name", "").lower().replace("á", "a")


def agrupar(elementos):
    """Une elementos cercanos en sitios. Devuelve [{lat, lng, nombre, canchas, osm}]."""
    sitios = []
    for e in elementos:
        tags = e.get("tags") or {}
        if not es_padel(tags):
            continue
        punto = (e["lat"], e["lon"]) if "lat" in e else (e["center"]["lat"], e["center"]["lon"])
        cerca = next((s for s in sitios if distancia_m((s["lat"], s["lng"]), punto) < RADIO_SITIO_M), None)
        if cerca is None:
            cerca = {"lat": punto[0], "lng": punto[1], "nombre": None, "canchas": 0, "osm": f"{e['type']}/{e['id']}"}
            sitios.append(cerca)
        if tags.get("leisure") == "pitch":
            cerca["canchas"] += 1
        nombre = " ".join(tags.get("name", "").split())
        if nombre and not cerca["nombre"]:
            cerca["nombre"] = nombre
            cerca["osm"] = f"{e['type']}/{e['id']}"
    return sitios


def palabras(nombre):
    """Palabras distintivas de un nombre, sin tildes ni genéricas ("club", "pádel"...)."""
    t = unicodedata.normalize("NFKD", nombre or "").encode("ascii", "ignore").decode().lower()
    return set(re.sub(r"[^a-z0-9]+", " ", t).split()) - GENERICAS


def es_de_atc(s, clubes_atc):
    """clubes_atc: lista de (lat, lng, nombre). Cerca de un club, o mismo nombre a poca distancia."""
    p = palabras(s["nombre"])
    for lat, lng, nombre in clubes_atc:
        d = distancia_m((s["lat"], s["lng"]), (lat, lng))
        if d < RADIO_ATC_M:
            return True
        q = palabras(nombre)
        if p and q and (p <= q or q <= p) and d < RADIO_MISMO_NOMBRE_M:
            return True
    return False


def filtrar(sitios, clubes_atc, zonas):
    """Saca lo que ya está en ATC y lo que cae fuera de CABA y el conurbano."""
    afuera = []
    for s in sitios:
        if es_de_atc(s, clubes_atc):
            continue
        if not s["nombre"] and s["canchas"] < 2:
            continue
        z = build_db.ubicar(s["lat"], s["lng"], zonas)
        if z is None:
            continue
        es_caba = z["tipo"] == "Comuna"
        if not es_caba and z["nombre"] not in build_db.CONURBANO_24:
            continue
        afuera.append({**s, "partido": "CABA" if es_caba else z["nombre"],
                       "comuna": z["nombre"] if es_caba else None})
    return afuera


def geojson(sitios):
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature",
         "geometry": {"type": "Point", "coordinates": [round(s["lng"], 6), round(s["lat"], 6)]},
         "properties": {"id": s["osm"], "nombre": s["nombre"], "partido": s["partido"], "comuna": s["comuna"],
                        "canchas": s["canchas"] or None, "osm_url": f"https://www.openstreetmap.org/{s['osm']}"}}
        for s in sorted(sitios, key=lambda s: (s["partido"], s["comuna"] or "", s["nombre"] or "~"))]}


def main(root=ROOT, geo=build_db.GEO, elementos=None):
    root = Path(root)
    salida = root / "docs" / "data" / "otras_canchas.geojson"
    elementos = descargar() if elementos is None else elementos
    if elementos is None:
        log.warning("Overpass no respondió: se mantiene %s", salida.name)
        return None
    clubes = json.loads((root / "docs" / "data" / "clubes.geojson").read_text())["features"]
    coords = [(f["geometry"]["coordinates"][1], f["geometry"]["coordinates"][0], f["properties"]["nombre"])
              for f in clubes]
    sitios = filtrar(agrupar(elementos), coords, build_db.cargar_zonas(geo))
    salida.write_text(json.dumps(geojson(sitios), ensure_ascii=False, separators=(",", ":")))
    log.info("%d canchas fuera de ATC (%d con nombre)", len(sitios), sum(1 for s in sitios if s["nombre"]))
    return sitios


if __name__ == "__main__":
    main()
    sys.exit(0)
