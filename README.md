# ¿Cuánto sale una cancha de pádel en el AMBA?

[![Tests](https://github.com/nicolasmaibarra-code/padel-amba/actions/workflows/tests.yml/badge.svg)](https://github.com/nicolasmaibarra-code/padel-amba/actions/workflows/tests.yml)
[![Actualizar datos](https://github.com/nicolasmaibarra-code/padel-amba/actions/workflows/actualizar-datos.yml/badge.svg)](https://github.com/nicolasmaibarra-code/padel-amba/actions/workflows/actualizar-datos.yml)

Relevamiento de precios de canchas de pádel en **CABA y los 24 partidos del conurbano bonaerense**, a partir de los turnos que los clubes publican en [ATC Sports](https://atcsports.com.ar), con un mapa interactivo para explorarlos. El mapa también marca, sin precio, las canchas que figuran en [OpenStreetMap](https://www.openstreetmap.org) y no usan ATC.

**[Ver el mapa →](https://nicolasmaibarra-code.github.io/padel-amba/)**

![Vista del mapa](docs/preview.png)

## Qué hay en el repo

```
data/
  historico/                 una foto por relevamiento (CSV)
  clubes_padel_amba.csv      una fila por club, lista para analizar
  geo/departamentos_amba.geojson   límites de partidos y comunas (IGN)
docs/                         sitio estático del mapa (GitHub Pages)
  index.html
  data/                       GeoJSON y CSV que consume el mapa
scraper/
  scrape_atc.py               descarga clubes y turnos desde la API de ATC
  build_db.py                 limpia, ubica cada club en su partido y arma las salidas
  osm_canchas.py              canchas fuera de ATC desde OpenStreetMap (sin precio)
tests/                        125 tests: scraper, pipeline, calidad de datos y mapa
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
| `precio_60_valle`, `precio_90_valle` | Mediana en **valle**: lunes a viernes, turnos que empiezan antes de las 17 h |
| `precio_60_pico`, `precio_90_pico` | Mediana en **pico**: lunes a viernes, turnos que empiezan desde las 17 h (incluye los de después de medianoche) |
| `precio_60_finde`, `precio_90_finde` | Mediana en **finde**: sábado y domingo, a cualquier hora |
| `canchas_con_turnos`, `canchas_cubiertas` | Canchas de pádel con al menos un turno libre en la muestra |
| `turnos_muestra` | Cantidad de turnos libres relevados |
| `rating`, `telefono`, `url_atc` | Datos públicos del club en ATC |

### `canchas`
Una fila por cancha de pádel: `court_id`, `club_id`, `cancha`, `cubierta`, `superficie`, `iluminacion`.

### `historico`
Una foto por relevamiento (`fecha_relevamiento`) con los precios de cada club. También está en `data/historico/clubes_AAAA-MM-DD.csv`. Es la base para analizar la evolución de precios.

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
2. **Turnos.** Para cada club se descargó la disponibilidad completa de varios días (`/availability/sportclubs/{id}?date=`): el sábado, el domingo y dos días hábiles (lunes a jueves) dentro de los 6 días que muestra ATC. Cada turno libre viene con cancha, inicio, duración y precio.
3. **Ubicación.** Cada club se asignó a su partido o comuna por punto en polígono, con los límites oficiales del [IGN](https://www.ign.gob.ar/). No se usa la localidad que declara el club porque es texto libre e inconsistente.
4. **Precio.** Mediana de los turnos de pádel de cada duración. Se descartan valores menores a $1.000 o mayores a $1.000.000.
5. **Franjas.** *Valle*, *pico* y *finde* son una definición propia, ATC no las usa. El corte de las 17 h sale de los datos. Se comparó cada turno de día hábil con el precio habitual de su club:

   | Hora de inicio (lun a vie, 90 min) | Clubes que cobran más que su precio habitual | Recargo típico |
   |---|---|---|
   | 8 a 15 h | 1–9% | 0% |
   | 16 h | 37% | 0% |
   | 17 h | 55% | 11% |
   | 18 a 22 h | 55–62% | 11–20% |

   Cada club tiene su propio horario, así que el corte fijo es una aproximación.
6. **Canchas fuera de ATC.** Se consulta [Overpass](https://wiki.openstreetmap.org/wiki/Overpass_API) por todo lo etiquetado `sport=padel` en el AMBA. Las canchas a menos de 120 m se agrupan en un sitio. Se descartan los sitios a menos de 250 m de un club de ATC, o con el mismo nombre a menos de 1,5 km, y las canchas sueltas sin nombre (suelen ser de casas o countries). Quedan en `docs/data/otras_canchas.geojson`, sin precio, con un link para buscarlas en Google Maps.

### Limitaciones
- Los precios son solo de clubes que publican en ATC. Las canchas de OpenStreetMap completan el mapa pero dependen de lo que cargan voluntarios: faltan muchas y puede haber alguna que ya cerró.
- El precio se observa en los turnos **libres**. Un club totalmente reservado en las fechas relevadas queda sin precio, y si los turnos caros se agotan primero, la mediana puede quedar sesgada hacia abajo.
- Algunos clubes ofrecen ciertas duraciones solo en algunos horarios (por ejemplo, 60 y 120 pero no 90 a las 19 h).
- Los precios son en pesos corrientes a la fecha del relevamiento (ver tabla `metadata`).

## Reproducir

Requiere Python 3.10 o superior.

```bash
pip install -r requirements.txt
```

```bash
python scraper/scrape_atc.py --limpiar
```

```bash
python scraper/build_db.py
```

```bash
python scraper/osm_canchas.py
```

Sin `--fechas`, el scraper elige solo las fechas dentro de la ventana de 6 días que muestra ATC. Hace requests secuenciales con pausa y, sin `--limpiar`, retoma donde quedó si se corta. Una corrida completa tarda alrededor de 30 minutos.

## Tests

```bash
pip install -r requirements-dev.txt
```

```bash
python -m playwright install chromium
```

```bash
python -m pytest
```

Corren en GitHub Actions en cada push. Ninguno llama a la API de ATC: las respuestas se simulan.

| Archivo | Qué controla |
|---|---|
| `test_scraper.py` | geohash contra valores de referencia (incluido el que devuelve ATC), fechas elegidas para cada día de la semana, reintentos ante 429/5xx y cortes de red, parseo de la respuesta de la API |
| `test_build_db.py` | corre el pipeline completo sobre 7 clubes sintéticos con casos borde: corte de las 17 h, turnos después de medianoche, fin de semana, precios absurdos, canchas de tenis, clubes sin turnos, fuera del AMBA o sin coordenadas, nombres con acentos y HTML, histórico acumulado |
| `test_osm_canchas.py` | canchas de OpenStreetMap con respuestas de Overpass simuladas: agrupar canchas vecinas, descartar las que ya están en ATC (por distancia o por nombre), fuera del área o sueltas sin nombre, y mantener el archivo anterior si Overpass no responde |
| `test_datos_publicados.py` | calidad de los datos reales: esquema, ids únicos, coordenadas, precios en rango, 90 min ≥ 60 min, franjas bien asignadas, consistencia entre CSV, GeoJSON, SQLite y `meta.json`, y que las canchas de OSM caigan en CABA o el conurbano sin repetir clubes de ATC |
| `test_mapa_web.py` | el mapa en Chromium: carga sin errores de JavaScript, controles, buscador, filtro por partido, comuna o barrio, ficha del club, tabla ordenable, canchas fuera de ATC (leyenda, ficha, lista por zona), vista en celular sin scroll horizontal y con la ficha entera en pantalla, aviso si fallan los datos y que un nombre con HTML no ejecute código |

`test_datos_publicados.py` además funciona como control de calidad del workflow diario: si el relevamiento viene incompleto, no se publica.

Para correr solo lo rápido, sin navegador: `python -m pytest -m "not web"`.

## Actualización automática

`.github/workflows/actualizar-datos.yml` repite el relevamiento **todos los días a las 6:17 (hora argentina)**, rearma la base, actualiza las canchas de OpenStreetMap, guarda la foto en `data/historico/` y hace commit. GitHub Pages republica el mapa solo.

La base SQLite completa (clubes, canchas, turnos, metadata e histórico, ~7 MB) no se guarda en git para no inflar el repo: se publica como archivo del release [`datos`](https://github.com/nicolasmaibarra-code/padel-amba/releases/tag/datos) y se reemplaza en cada corrida. Descarga directa: [padel_amba.sqlite](https://github.com/nicolasmaibarra-code/padel-amba/releases/download/datos/padel_amba.sqlite). Si corrés el pipeline localmente, `build_db.py` la genera en `data/`.

También se puede correr a mano desde **Actions → Actualizar datos → Run workflow**.

Si una corrida falla en más del 20% de las consultas, o si los datos nuevos no pasan `tests/test_datos_publicados.py`, no se actualiza nada y el workflow queda en rojo. GitHub avisa por mail.

## Publicar el mapa

En GitHub: **Settings → Pages → Build and deployment → Source: Deploy from a branch**, rama `main`, carpeta `/docs`. Para verlo localmente:

```bash
python -m http.server -d docs 8000
```

## Créditos y aviso

- Datos de clubes y precios: [ATC Sports](https://atcsports.com.ar), información pública de su plataforma. Este proyecto no está afiliado a ATC.
- Límites de partidos y comunas: Instituto Geográfico Nacional.
- Canchas fuera de ATC: © colaboradores de [OpenStreetMap](https://www.openstreetmap.org/copyright), licencia ODbL.
- Mapa base: © [CARTO](https://carto.com/attributions), © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors. Librería: [MapLibre GL JS](https://maplibre.org/).
- Proyecto de investigación sin fines comerciales de [nicolasmaibarra-code](https://github.com/nicolasmaibarra-code). El código se publica bajo licencia MIT.
