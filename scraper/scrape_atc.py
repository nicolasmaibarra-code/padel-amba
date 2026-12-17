"""
Scraper de canchas de pádel publicadas en ATC Sports (atcsports.com.ar) para CABA + conurbano.

Etapas
1. Descubrimiento: recorre una grilla de puntos sobre el AMBA y consulta el buscador
   de ATC (GET /availability/sportclubs) desde cada uno. Une los resultados por id.
2. Turnos: para cada club consulta la disponibilidad completa de varios días
   (GET /availability/sportclubs/{id}?date=...) y guarda cada turno libre con su precio.

Salida (data/raw/): clubes.json y turnos.jsonl
Uso:
  python scraper/scrape_atc.py                 # fechas automáticas (sábado, domingo y 2 días hábiles próximos)
  python scraper/scrape_atc.py --fechas 2026-12-19 2026-12-20 2026-12-21 2026-12-22
  python scraper/scrape_atc.py --limpiar       # borra data/raw antes de empezar
"""
import argparse
import json
import logging
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

API = "https://atcsports.io/api/v3"
PADEL = 7
DELAY_S = 0.6
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

# Caja que cubre CABA + 24 partidos del conurbano + periurbano cercano
LAT_MIN, LAT_MAX = -35.05, -34.30
LNG_MIN, LNG_MAX = -59.10, -58.10
PASO_LAT, PASO_LNG = 0.045, 0.055   # ~5 km

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("scraper")

S = requests.Session()
S.headers.update({"User-Agent": UA, "Accept": "application/json",
                  "Origin": "https://atcsports.com.ar", "Referer": "https://atcsports.com.ar/"})

_B32 = "0123456789bcdefghjkmnpqrstuvwxyz"
def geohash(lat, lng, precision=9):
    la, lo, out, bit, ch, even = [-90.0, 90.0], [-180.0, 180.0], "", 0, 0, True
    while len(out) < precision:
        r, v = (lo, lng) if even else (la, lat)
        mid = (r[0] + r[1]) / 2
        if v >= mid:
            ch = ch * 2 + 1; r[0] = mid
        else:
            ch = ch * 2; r[1] = mid
        even = not even; bit += 1
        if bit == 5:
            out += _B32[ch]; bit = ch = 0
    return out


def get(path, params, reintentos=4):
    for i in range(reintentos):
        time.sleep(DELAY_S)
        try:
            r = S.get(f"{API}/{path}", params=params, timeout=25)
            if r.status_code in (429, 500, 502, 503, 504):
                raise requests.HTTPError(f"HTTP {r.status_code}")
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError) as e:
            if i == reintentos - 1:
                raise
            espera = 3 * 2 ** i
            log.warning("%s %s -> %s; reintento en %ss", path, params, e, espera)
            time.sleep(espera)


def descubrir(fecha_ref):
    clubes = {}
    puntos = []
    lat = LAT_MIN
    while lat <= LAT_MAX + 1e-9:
        lng = LNG_MIN
        while lng <= LNG_MAX + 1e-9:
            puntos.append((round(lat, 4), round(lng, 4)))
            lng += PASO_LNG
        lat += PASO_LAT
    log.info("Grilla: %d puntos", len(puntos))
    for i, (lat, lng) in enumerate(puntos, 1):
        try:
            d = get("availability/sportclubs", {"date_time": f"{fecha_ref}T19:00",
                                                "geohash_9": geohash(lat, lng),
                                                "sport_id": str(PADEL)})
        except Exception as e:
            log.error("Punto %s,%s falló: %s", lat, lng, e)
            continue
        nuevos = 0
        for c in d.get("sportclubs", []):
            if str(c["id"]) not in clubes:
                nuevos += 1
            c.pop("available_slots", None)
            clubes[str(c["id"])] = c
        if i % 20 == 0 or nuevos:
            log.info("[%d/%d] (%s,%s) +%d -> %d clubes", i, len(puntos), lat, lng, nuevos, len(clubes))
    return clubes


def turnos_club(club_id, fecha):
    d = get(f"availability/sportclubs/{club_id}", {"date": fecha})
    for court in d.get("available_courts") or []:
        for s in court.get("available_slots") or []:
            yield {
                "club_id": str(club_id), "fecha_consulta": fecha,
                "court_id": str(court["id"]), "cancha": (court.get("name") or "").strip(),
                "sport_ids": [str(x) for x in court.get("sport_ids", [])],
                "cubierta": bool(court.get("is_roofed")), "superficie": court.get("surface_type"),
                "iluminacion": bool(court.get("has_lighting")),
                "inicio": s["start"], "duracion": int(s["duration"]),
                "precio": (s.get("price") or {}).get("cents", 0) / 100,
                "moneda": (s.get("price") or {}).get("currency"),
            }


def fechas_automaticas(hoy=None):
    """ATC muestra turnos hasta 6 días adelante. Toma, dentro de esa ventana, el sábado,
    el domingo y los dos primeros días de lunes a jueves."""
    hoy = hoy or datetime.now(ZoneInfo("America/Argentina/Buenos_Aires")).date()
    ventana = [hoy + timedelta(days=i) for i in range(1, 7)]
    finde = [d for d in ventana if d.weekday() >= 5]
    habiles = [d for d in ventana if d.weekday() <= 3][:2]
    return sorted(d.isoformat() for d in finde + habiles)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fechas", nargs="+", help="AAAA-MM-DD; por defecto, automáticas")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parents[1] / "data" / "raw"))
    ap.add_argument("--skip-discovery", action="store_true")
    ap.add_argument("--limpiar", action="store_true", help="borra la salida anterior antes de empezar")
    a = ap.parse_args()
    a.fechas = a.fechas or fechas_automaticas()
    log.info("Fechas a relevar: %s", ", ".join(a.fechas))
    out = Path(a.out)
    if a.limpiar and out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)

    f_clubes = out / "clubes.json"
    if a.skip_discovery and f_clubes.exists():
        clubes = json.loads(f_clubes.read_text())
    else:
        clubes = descubrir(a.fechas[0])
        clubes = {k: v for k, v in clubes.items() if str(PADEL) in [str(s) for s in v.get("sport_ids", [])]}
        f_clubes.write_text(json.dumps({"scraped_at": datetime.now(ZoneInfo("America/Argentina/Buenos_Aires")).isoformat(timespec="seconds"),
                                        "fechas": a.fechas, "clubes": clubes}, ensure_ascii=False, indent=1))
    if "clubes" in clubes:
        clubes = clubes["clubes"]
    log.info("Clubes con pádel: %d", len(clubes))

    f_turnos = out / "turnos.jsonl"
    hechos = set()
    if f_turnos.exists():   # permite retomar
        for line in f_turnos.open():
            r = json.loads(line); hechos.add((r["club_id"], r["fecha_consulta"]))
    f_done = out / "consultas_ok.txt"
    if f_done.exists():
        hechos |= {tuple(l.split()) for l in f_done.read_text().splitlines() if l.strip()}

    errores = 0
    with f_turnos.open("a") as ft, f_done.open("a") as fd:
        tareas = [(cid, f) for cid in clubes for f in a.fechas if (cid, f) not in hechos]
        log.info("Consultas de turnos pendientes: %d", len(tareas))
        for i, (cid, f) in enumerate(tareas, 1):
            try:
                for t in turnos_club(cid, f):
                    ft.write(json.dumps(t, ensure_ascii=False) + "\n")
                fd.write(f"{cid} {f}\n"); fd.flush(); ft.flush()
            except Exception as e:
                errores += 1
                log.error("Club %s %s: %s", cid, f, e)
            if i % 50 == 0:
                log.info("Turnos: %d/%d", i, len(tareas))
    log.info("Listo. Errores: %d", errores)
    if errores > len(tareas) * 0.2:
        raise SystemExit(f"Demasiados errores ({errores}/{len(tareas)}): no se actualizan los datos")


if __name__ == "__main__":
    main()
