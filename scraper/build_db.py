"""
Procesa data/raw/ (salida de scrape_atc.py) y genera:
  data/padel_amba.sqlite      base con tablas clubes, canchas, turnos
  data/clubes_padel_amba.csv  una fila por club (lo que usa el mapa)
  docs/data/clubes.geojson    puntos para el mapa
  docs/data/zonas.geojson     partidos + comunas con estadísticas (coropletas)
"""
import json
import sqlite3
import statistics
from datetime import datetime
from pathlib import Path

import pandas as pd
from shapely.geometry import shape, Point, mapping
from shapely.prepared import prep

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
GEO = ROOT / "data" / "geo" / "departamentos_amba.geojson"
PADEL = "7"
HORA_PICO = 17   # desde esta hora, de lunes a viernes, es "pico" (ver README: el salto de precio empieza 16-17 h)

CONURBANO_24 = {
    "Almirante Brown", "Avellaneda", "Berazategui", "Esteban Echeverría", "Ezeiza",
    "Florencio Varela", "General San Martín", "Hurlingham", "Ituzaingó", "José C. Paz",
    "La Matanza", "Lanús", "Lomas de Zamora", "Malvinas Argentinas", "Merlo", "Moreno",
    "Morón", "Quilmes", "San Fernando", "San Isidro", "San Miguel", "Tigre",
    "Tres de Febrero", "Vicente López",
}
CORDONES = {  # INDEC: cordones del conurbano
    1: {"Avellaneda", "General San Martín", "Lanús", "Morón", "San Isidro", "Tres de Febrero",
        "Vicente López", "Hurlingham", "Ituzaingó"},
    2: {"Almirante Brown", "Berazategui", "Esteban Echeverría", "Ezeiza", "Florencio Varela",
        "José C. Paz", "La Matanza", "Lomas de Zamora", "Malvinas Argentinas", "Merlo",
        "Moreno", "Quilmes", "San Fernando", "San Miguel", "Tigre"},
}
CORREDOR = {
    "Norte": {"Vicente López", "San Isidro", "San Fernando", "Tigre", "General San Martín",
              "San Miguel", "José C. Paz", "Malvinas Argentinas"},
    "Oeste": {"Tres de Febrero", "Morón", "Hurlingham", "Ituzaingó", "La Matanza", "Merlo", "Moreno"},
    "Sur": {"Avellaneda", "Lanús", "Lomas de Zamora", "Quilmes", "Berazategui", "Florencio Varela",
            "Almirante Brown", "Esteban Echeverría", "Ezeiza"},
}


def corredor(partido):
    for k, v in CORREDOR.items():
        if partido in v:
            return k
    return None


def cargar_zonas(geo=GEO):
    fc = json.loads(Path(geo).read_text())
    zonas = []
    for f in fc["features"]:
        p = f["properties"]
        g = shape(f["geometry"])
        zonas.append({"codigo": p["in1"], "nombre": p["nam"], "tipo": p["gna"],
                      "geom": g, "prep": prep(g)})
    return zonas


def ubicar(lat, lng, zonas):
    pt = Point(lng, lat)
    for z in zonas:
        if z["prep"].contains(pt):
            return z
    return None


def q(vals, fn):
    return round(fn(vals)) if vals else None


def asignar_franjas(t):
    """Agrega las columnas hora y franja (valle / pico / finde) a un DataFrame de turnos.

    La franja depende del día consultado: un turno que empieza a las 00:30 pertenece a la
    noche del día consultado (de lunes a viernes, pico).
    """
    t = t.copy()
    t["inicio_dt"] = pd.to_datetime(t["inicio"].str[:16])
    t["hora"] = t["inicio_dt"].dt.strftime("%H:%M")
    hora_num = t["inicio_dt"].dt.hour + t["inicio_dt"].dt.minute / 60
    hora_num = hora_num.where(hora_num >= 6, hora_num + 24)      # madrugada = noche anterior
    finde = pd.to_datetime(t["fecha_consulta"]).dt.day_of_week >= 5
    t["franja"] = "valle"
    t.loc[(~finde) & (hora_num >= HORA_PICO), "franja"] = "pico"
    t.loc[finde, "franja"] = "finde"
    return t


def main(root=ROOT, geo=GEO):
    """Procesa data/raw/ dentro de `root` y escribe la base, los CSV y los archivos del mapa."""
    root = Path(root)
    raw = root / "data" / "raw"
    meta = json.loads((raw / "clubes.json").read_text())
    clubes_raw = meta["clubes"]
    turnos = [json.loads(l) for l in (raw / "turnos.jsonl").open() if l.strip()]
    if not turnos:
        raise SystemExit("turnos.jsonl está vacío: no hay datos para procesar")
    zonas = cargar_zonas(geo)

    # ---------------- turnos (solo canchas de pádel) ----------------
    t = pd.DataFrame(turnos)
    t = t[t["sport_ids"].map(lambda s: PADEL in s)]
    t = asignar_franjas(t)
    t = t[(t["precio"] > 1000) & (t["precio"] < 1_000_000)]       # descarta valores absurdos

    # ---------------- clubes ----------------
    filas = []
    for cid, c in clubes_raw.items():
        loc = c.get("location") or {}
        lat, lng = loc.get("lat"), loc.get("lng")
        if lat is None or lng is None:
            continue
        z = ubicar(lat, lng, zonas)
        if z is None:
            continue   # fuera del área cubierta por los polígonos
        es_caba = z["tipo"] == "Comuna"
        partido = "CABA" if es_caba else z["nombre"]
        if not es_caba and partido not in CONURBANO_24:
            area = "Periurbano"
        else:
            area = "CABA" if es_caba else "Conurbano"
        tc = t[t["club_id"] == cid]
        canchas_padel = tc.drop_duplicates("court_id")
        p60 = tc.loc[tc["duracion"] == 60, "precio"].tolist()
        p90 = tc.loc[tc["duracion"] == 90, "precio"].tolist()
        p90_pico = tc.loc[(tc["duracion"] == 90) & (tc["franja"] == "pico"), "precio"].tolist()
        p90_valle = tc.loc[(tc["duracion"] == 90) & (tc["franja"] == "valle"), "precio"].tolist()
        p90_finde = tc.loc[(tc["duracion"] == 90) & (tc["franja"] == "finde"), "precio"].tolist()
        fr = {(d, f): tc.loc[(tc["duracion"] == d) & (tc["franja"] == f), "precio"].tolist()
              for d in (60, 90) for f in ("valle", "pico", "finde")}
        filas.append({
            "club_id": cid,
            "nombre": " ".join(c["name"].split()),
            "direccion": " ".join((loc.get("name") or "").split()),
            "localidad_atc": " ".join(((loc.get("zone") or {}).get("name") or "").split()),
            "partido": partido,
            "comuna": z["nombre"] if es_caba else None,
            "area": area,
            "cordon": next((k for k, v in CORDONES.items() if partido in v), None),
            "corredor": "CABA" if es_caba else corredor(partido),
            "lat": round(lat, 6), "lng": round(lng, 6),
            "precio_60": q(p60, statistics.median),
            "precio_60_min": q(p60, min), "precio_60_max": q(p60, max),
            "precio_90": q(p90, statistics.median),
            "precio_90_min": q(p90, min), "precio_90_max": q(p90, max),
            "precio_90_pico": q(p90_pico, statistics.median),
            "precio_90_valle": q(p90_valle, statistics.median),
            "precio_90_finde": q(p90_finde, statistics.median),
            "precio_60_valle": q(fr[(60, "valle")], statistics.median),
            "precio_60_pico": q(fr[(60, "pico")], statistics.median),
            "precio_60_finde": q(fr[(60, "finde")], statistics.median),
            "canchas_con_turnos": int(canchas_padel.shape[0]),
            "canchas_cubiertas": int(canchas_padel["cubierta"].sum()) if len(canchas_padel) else 0,
            "turnos_muestra": int(len(tc)),
            "rating": (c.get("rating") or {}).get("stars"),
            "telefono": c.get("phone"),
            "url_atc": f"https://atcsports.com.ar/venues/{c.get('permalink')}" if c.get("permalink") else None,
            "logo_url": c.get("logo_url"),
        })
    clubes = pd.DataFrame(filas).sort_values(["area", "partido", "nombre"]).reset_index(drop=True)
    for col in ["precio_60", "precio_60_min", "precio_60_max", "precio_90", "precio_90_min",
                "precio_90_max", "precio_90_pico", "precio_90_valle", "precio_90_finde",
                "precio_60_valle", "precio_60_pico", "precio_60_finde", "cordon"]:
        clubes[col] = clubes[col].astype("Int64")

    # canchas
    canchas = (t.sort_values("inicio").drop_duplicates("court_id")
                [["court_id", "club_id", "cancha", "cubierta", "superficie", "iluminacion"]]
                .merge(clubes[["club_id"]], on="club_id"))
    turnos_out = (t[["club_id", "court_id", "fecha_consulta", "inicio", "hora", "duracion",
                     "precio", "franja"]].merge(clubes[["club_id"]], on="club_id"))

    # ---------------- histórico: una foto por relevamiento ----------------
    data = root / "data"
    fecha_rel = meta["scraped_at"][:10]
    hist_dir = data / "historico"
    hist_dir.mkdir(parents=True, exist_ok=True)
    foto = clubes[["club_id", "nombre", "partido", "comuna", "area", "precio_60", "precio_90",
                   "precio_90_valle", "precio_90_pico", "precio_90_finde", "turnos_muestra"]].copy()
    foto.insert(0, "fecha_relevamiento", fecha_rel)
    foto.to_csv(hist_dir / f"clubes_{fecha_rel}.csv", index=False, encoding="utf-8-sig")
    historico = pd.concat([pd.read_csv(f, dtype={"club_id": str}) for f in sorted(hist_dir.glob("clubes_*.csv"))],
                          ignore_index=True)
    serie = (historico[historico["area"].isin(["CABA", "Conurbano"])]
             .groupby(["fecha_relevamiento", "area"])["precio_90"].median().round().unstack())

    # ---------------- salidas ----------------
    db = data / "padel_amba.sqlite"
    if db.exists():
        db.unlink()
    with sqlite3.connect(db) as con:
        clubes.to_sql("clubes", con, index=False)
        canchas.to_sql("canchas", con, index=False)
        turnos_out.to_sql("turnos", con, index=False)
        pd.DataFrame([{"fuente": "ATC Sports (atcsports.com.ar), API pública v3",
                       "scraped_at": meta["scraped_at"],
                       "fechas_muestreadas": ", ".join(sorted(t["fecha_consulta"].unique())),
                       "nota": ("Precios = mediana de los turnos libres publicados en las fechas muestreadas. "
                                f"Valle: lun-vie antes de las {HORA_PICO} h. Pico: lun-vie desde las {HORA_PICO} h. "
                                "Finde: sábado y domingo.")}]
                     ).to_sql("metadata", con, index=False)
        historico.to_sql("historico", con, index=False)
        con.execute("CREATE INDEX ix_turnos_club ON turnos(club_id)")
        con.execute("CREATE INDEX ix_canchas_club ON canchas(club_id)")
    clubes.drop(columns=["logo_url"]).to_csv(data / "clubes_padel_amba.csv", index=False, encoding="utf-8-sig")
    (root / "docs" / "data").mkdir(parents=True, exist_ok=True)
    clubes.drop(columns=["logo_url"]).to_csv(root / "docs" / "data" / "clubes_padel_amba.csv", index=False, encoding="utf-8-sig")

    # GeoJSON para el mapa: CABA + conurbano (24 partidos)
    web = clubes[clubes["area"].isin(["CABA", "Conurbano"])]
    docs = root / "docs" / "data"
    docs.mkdir(parents=True, exist_ok=True)
    feats = []
    for r in web.to_dict("records"):
        props = {k: (None if pd.isna(v) else (v.item() if hasattr(v, "item") else v))
                 for k, v in r.items() if k not in ("lat", "lng", "logo_url", "telefono")}
        feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [r["lng"], r["lat"]]},
                      "properties": props})
    (docs / "clubes.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": feats},
                                                    ensure_ascii=False, separators=(",", ":")))

    zfeats = []
    for z in zonas:
        es_caba = z["tipo"] == "Comuna"
        if not es_caba and z["nombre"] not in CONURBANO_24:
            continue
        sub = web[(web["comuna"] == z["nombre"])] if es_caba else web[web["partido"] == z["nombre"]]
        g = z["geom"].simplify(0.0006, preserve_topology=True)
        gj = json.loads(json.dumps(mapping(g)), parse_float=lambda x: round(float(x), 5))
        med = lambda s: (int(s.dropna().median()) if s.dropna().size else None)
        zfeats.append({"type": "Feature", "geometry": gj, "properties": {
            "codigo": z["codigo"], "nombre": z["nombre"] if not es_caba else f"CABA · {z['nombre']}",
            "tipo": z["tipo"], "clubes": int(len(sub)),
            "precio_60": med(sub["precio_60"]), "precio_90": med(sub["precio_90"]),
            "con_precio_60": int(sub["precio_60"].notna().sum()),
            "con_precio_90": int(sub["precio_90"].notna().sum()),
        }})
    (docs / "zonas.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": zfeats},
                                                   ensure_ascii=False, separators=(",", ":")))
    (docs / "meta.json").write_text(json.dumps({
        "scraped_at": meta["scraped_at"],
        "fechas": sorted(t["fecha_consulta"].unique().tolist()),
        "clubes": int(len(web)),
        "hora_pico": HORA_PICO,
        "relevamientos": [{"fecha": f, **{k: (None if pd.isna(v) else int(v)) for k, v in r.items()}}
                          for f, r in serie.iterrows()],
    }, ensure_ascii=False))

    print(clubes["area"].value_counts().to_string())
    print("Con precio 60:", clubes["precio_60"].notna().sum(), "| con precio 90:", clubes["precio_90"].notna().sum())
    print(f"SQLite: {db}  ({db.stat().st_size/1e6:.1f} MB)")


if __name__ == "__main__":
    main()
