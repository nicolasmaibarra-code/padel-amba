# padel-amba

Relevamiento diario de precios de canchas de pádel en CABA y el conurbano (ATC Sports), base SQLite y mapa en GitHub Pages. El mapa suma, sin precio, las canchas de OpenStreetMap que no están en ATC (`scraper/osm_canchas.py`).

- Ficha del proyecto en Notion: base "Proyectos" > padel-amba. Leela al empezar y actualizá Estado, Qué aprendí (con fecha) y Próximo paso al terminar.
- Tests: `python -m pytest` (con navegador) o `python -m pytest -m "not web"`. Correrlos antes de cada commit.
- `tests/test_datos_publicados.py` es el control de calidad del workflow diario: si se cambia el esquema de los datos, actualizarlo.
- No llamar a la API de ATC ni a Overpass en los tests; simular las respuestas.

## Segundo cerebro (Notion)
Al empezar, buscá en Notion la página "Segundo cerebro" y seguí sus reglas.
Antes de cualquier tarea, leé la base "Mi forma de trabajar" y aplicá las reglas confirmadas; si te corrijo, guardá la corrección como regla.
Usá la Skill de Notion que corresponda a la tarea (SAP FICA, Facultad, Proyectos, Cambio de trabajo).
Antes de buscar una solución de cero, consultá las bases Conocimiento SAP FICA y Proyectos.
Guardá sin preguntar lo aprendido, lo decidido y lo descartado (con el motivo).
Nunca guardes datos de clientes finales, contraseñas ni montos reales de facturación.
