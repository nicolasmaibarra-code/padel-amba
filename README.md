# ¿Cuánto sale una cancha de pádel en el AMBA?

Relevamiento de precios de canchas de pádel en **CABA y los 24 partidos del conurbano bonaerense**, a partir de los turnos que los clubes publican en [ATC Sports](https://atcsports.com.ar), con un mapa interactivo para explorarlos.

**Mapa:** se publica con GitHub Pages desde la carpeta `docs/` (ver [Publicar el mapa](#publicar-el-mapa)).

![Vista del mapa](docs/preview.png)

## Qué hay en el repo

```
data/
  padel_amba.sqlite          base completa (clubes, canchas, turnos, metadata)
  clubes_padel_amba.csv      una fila por club, lista para analizar
  geo/departamentos_amba.geojson   límites de partidos y comunas (IGN)
docs/                         sitio estático del mapa (GitHub Pages)
  index.html
  data/                       GeoJSON y CSV que consume el mapa
scraper/
  scrape_atc.py               descarga clubes y turnos desde la API de ATC
  build_db.py                 limpia, ubica cada club en su partido y arma las salidas
```

## Diccionario de datos

### `clubes` (SQLite) / `clubes_padel_amba.csv`

| Columna | Descripción |
|---|---|
| `club_id` | Id del club en ATC |
| `nombre`, `direccion` | Como figuran en ATC |
| `localidad_atc` | Localidad que declara el club en ATC (texto libre, no normalizado) |
| `partido` | Partido del conurbano, o `CABA` |
| `comuna` | Comuna, solo para CABA |
| `area` | `CABA`, `Conurbano` (24 partidos INDEC) o `Periurbano` (Pilar, Escobar, La Plata, etc.) |
| `cordon` | Cordón del conurbano (1 o 2) |
| `corredor` | `Norte`, `Oeste`, `Sur` o `CABA` |
| `lat`, `lng` | Coordenadas publicadas por el club |
| `precio_60`, `precio_90` | **Mediana** del precio de los turnos libres de 60 y 90 min (ARS, por turno) |
| `precio_60_min/max`, `precio_90_min/max` | Mínimo y máximo observados |
| `precio_90_valle` | Mediana 90 min, lunes a viernes antes de las 18 h |
| `precio_90_pico` | Mediana 90 min, lunes a viernes desde las 18 h |
| `precio_90_finde` | Mediana 90 min, sábado |
| `canchas_con_turnos`, `canchas_cubiertas` | Canchas de pádel con al menos un turno libre en la muestra |
| `turnos_muestra` | Cantidad de turnos libres relevados |
| `rating`, `telefono`, `url_atc` | Datos públicos del club en ATC |

### `canchas`
Una fila por cancha de pádel: `court_id`, `club_id`, `cancha`, `cubierta`, `superficie`, `iluminacion`.

### `turnos`
Cada turno libre relevado: `club_id`, `court_id`, `fecha_consulta`, `inicio`, `hora`, `duracion`, `precio`, `franja` (`valle` / `pico` / `finde`).

Ejemplo:

```sql
SELECT partido, COUNT(*) AS clubes, ROUND(AVG(precio_90)) AS promedio_90
FROM clubes
WHERE area IN ('CABA', 'Conurbano') AND precio_90 IS NOT NULL
GROUP BY partido ORDER BY promedio_90 DESC;
```

## Metodología

1. **Descubrimiento.** La web de ATC consume una API JSON pública (`https://atcsports.io/api/v3`). El buscador (`/availability/sportclubs`) devuelve los ~125 clubes más cercanos a un punto. Se lo consultó desde una grilla de puntos cada ~5 km entre (-35,05; -59,10) y (-34,30; -58,10) y se unieron los resultados.
2. **Turnos.** Para cada club se descargó la disponibilidad completa de varios días (`/availability/sportclubs/{id}?date=`): un sábado y dos días hábiles. Cada turno libre viene con cancha, inicio, duración y precio.
3. **Ubicación.** Cada club se asignó a su partido o comuna por punto en polígono, con los límites oficiales del [IGN](https://www.ign.gob.ar/). No se usa la localidad que declara el club porque es texto libre e inconsistente.
4. **Precio.** Mediana de los turnos de pádel de cada duración. Se descartan valores menores a $1.000 o mayores a $1.000.000.

### Limitaciones
- Solo incluye clubes que publican en ATC. Hay canchas que se reservan por WhatsApp u otras plataformas y no aparecen.
- El precio se observa en los turnos **libres**. Un club totalmente reservado en las fechas relevadas queda sin precio, y si los turnos caros se agotan primero, la mediana puede quedar sesgada hacia abajo.
- Algunos clubes ofrecen ciertas duraciones solo en algunos horarios (por ejemplo, 60 y 120 pero no 90 a las 19 h).
- Los precios son en pesos corrientes a la fecha del relevamiento (ver tabla `metadata`).

## Reproducir

Requiere Python 3.10 o superior.

```bash
pip install -r requirements.txt
```

```bash
python scraper/scrape_atc.py --fechas 2026-12-19 2026-12-21 2026-12-22
```

```bash
python scraper/build_db.py
```

ATC solo muestra turnos hasta 6 días hacia adelante, así que las fechas tienen que caer en esa ventana. El scraper hace requests secuenciales con pausa y se puede cortar y retomar. Una corrida completa tarda alrededor de 30 minutos.

## Publicar el mapa

En GitHub: **Settings → Pages → Build and deployment → Source: Deploy from a branch**, rama `main`, carpeta `/docs`. Para verlo localmente:

```bash
python -m http.server -d docs 8000
```

## Créditos y aviso

- Datos de clubes y precios: [ATC Sports](https://atcsports.com.ar), información pública de su plataforma. Este proyecto no está afiliado a ATC.
- Límites de partidos y comunas: Instituto Geográfico Nacional.
- Mapa base: © [CARTO](https://carto.com/attributions), © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors. Librería: [MapLibre GL JS](https://maplibre.org/).
- Proyecto de investigación sin fines comerciales. El código se publica bajo licencia MIT.
