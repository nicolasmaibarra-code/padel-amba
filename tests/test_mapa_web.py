"""El mapa en un navegador real (Chromium headless con Playwright).

Se sirve docs/ con un servidor local. El mapa base de CARTO se reemplaza por un estilo vacío
para que los tests no dependan de un servicio externo; MapLibre sí se baja de unpkg.

Requiere:  pip install -r requirements-dev.txt && python -m playwright install chromium
"""
import functools
import json
import os
import re
import shutil
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest

from conftest import NOMBRE_XSS, ROOT

sync_api = pytest.importorskip("playwright.sync_api", reason="Playwright no está instalado")
pytestmark = pytest.mark.web

DOCS = ROOT / "docs"
ESTILO_VACIO = json.dumps({"version": 8, "sources": {}, "layers": [
    {"id": "background", "type": "background", "paint": {"background-color": "#0c1424"}}]})


class _Silencioso(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def servir():
    servidores = []

    def _servir(carpeta):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Silencioso, directory=str(carpeta)))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servidores.append(srv)
        return f"http://127.0.0.1:{srv.server_port}/"

    yield _servir
    for s in servidores:
        s.shutdown()


@pytest.fixture(scope="module")
def sitio(servir):
    return servir(DOCS)


@pytest.fixture(scope="module")
def sitio_con_nombre_malicioso(servir, tmp_path_factory):
    """Copia del sitio con un club extra cuyo nombre trae HTML ejecutable."""
    destino = tmp_path_factory.mktemp("sitio") / "docs"
    shutil.copytree(DOCS, destino)
    geo = json.loads((destino / "data" / "clubes.geojson").read_text())
    falso = json.loads(json.dumps(geo["features"][0]))
    falso["properties"].update(club_id="xss", nombre=NOMBRE_XSS, localidad_atc='"><script>window.__xss=2</script>')
    geo["features"].append(falso)
    (destino / "data" / "clubes.geojson").write_text(json.dumps(geo, ensure_ascii=False))
    otras = json.loads((destino / "data" / "otras_canchas.geojson").read_text())
    otra = json.loads(json.dumps(otras["features"][0]))
    otra["properties"].update(id="way/1", nombre=NOMBRE_XSS.replace("Zzxss", "Yyxss"), osm_url='javascript:window.__xss=3')
    otras["features"].append(otra)
    (destino / "data" / "otras_canchas.geojson").write_text(json.dumps(otras, ensure_ascii=False))
    return servir(destino)


@pytest.fixture(scope="module")
def navegador():
    # CHROMIUM_PATH permite usar un Chromium ya instalado en vez del que baja Playwright
    with sync_api.sync_playwright() as p:
        b = p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH") or None,
                              args=["--enable-unsafe-swiftshader"])
        yield b
        b.close()


@pytest.fixture
def abrir(navegador):
    """Abre el mapa y devuelve (page, errores). Falla si la página tira errores de JavaScript."""
    contextos = []

    def _abrir(url, ancho=1366, alto=900, esperar=True):
        ctx = navegador.new_context(viewport={"width": ancho, "height": alto}, locale="es-AR")
        contextos.append(ctx)
        ctx.route("https://basemaps.cartocdn.com/**",
                  lambda r: r.fulfill(status=200, content_type="application/json", body=ESTILO_VACIO))
        page = ctx.new_page()
        errores = []
        page.on("pageerror", lambda e: errores.append(str(e)))
        page.on("console", lambda m: m.type == "error" and errores.append(m.text))
        page.goto(url)
        if esperar:
            page.wait_for_selector("#loading", state="detached", timeout=30_000)
        return page, errores

    yield _abrir
    for c in contextos:
        c.close()


def ver_estadisticas(page):
    """Las estadísticas arrancan plegadas: se abren como lo haría alguien."""
    page.click("#mas summary")


def precio(texto):
    """'$ 56.000' -> 56000; '–' -> None"""
    digitos = re.sub(r"\D", "", texto)
    return int(digitos) if digitos else None


# ---------------------------------------------------------------- carga

def test_carga_sin_errores_y_muestra_los_datos(abrir, sitio):
    page, errores = abrir(sitio)
    meta = json.loads((DOCS / "data" / "meta.json").read_text())
    assert not page.locator("#mas").evaluate("d => d.open"), "las estadísticas arrancan plegadas"
    assert page.locator("#hist").is_hidden()
    ver_estadisticas(page)
    assert int(page.inner_text("#k-n")) > 100
    assert page.inner_text("#stamp").startswith("Relevado el")
    assert "más" in page.inner_text("#lede"), "el resumen muestra las diferencias CABA/conurbano y pico/valle"
    assert page.locator("#legend i").count() == 5
    assert page.locator("#rank-top button").count() == 5
    assert meta["fechas"][0][:4] in page.inner_text("#a-fechas")
    assert errores == []


def test_si_no_cargan_los_datos_avisa(abrir, sitio, navegador):
    ctx = navegador.new_context()
    ctx.route("**/data/meta.json", lambda r: r.fulfill(status=404, body="no existe"))
    page = ctx.new_page()
    page.goto(sitio)
    page.wait_for_function("document.querySelector('#loading').textContent.includes('No se pudieron')")
    ctx.close()


# ---------------------------------------------------------------- controles

def test_cambiar_duracion(abrir, sitio):
    page, errores = abrir(sitio)
    ver_estadisticas(page)
    med_90 = precio(page.inner_text("#k-med"))
    page.click('#dur button[data-v="60"]')
    assert page.get_attribute('#dur button[data-v="60"]', "aria-pressed") == "true"
    assert page.get_attribute('#dur button[data-v="90"]', "aria-pressed") == "false"
    assert "60 minutos" in page.inner_text("#lede")
    assert precio(page.inner_text("#k-med")) < med_90, "un turno de 60 min sale menos que uno de 90"
    assert errores == []


@pytest.mark.parametrize("franja, palabra", [("valle", "antes de las 17"), ("pico", "desde las 17"),
                                             ("finde", "sábado")])
def test_cada_franja_explica_que_significa(abrir, sitio, franja, palabra):
    page, errores = abrir(sitio)
    ver_estadisticas(page)
    page.click(f'#franja button[data-v="{franja}"]')
    assert page.get_attribute(f'#franja button[data-v="{franja}"]', "aria-pressed") == "true"
    assert palabra in page.inner_text("#fdesc").lower()
    assert int(page.inner_text("#k-n")) > 50
    assert errores == []


def test_pico_mas_caro_que_valle_en_los_kpi(abrir, sitio):
    page, _ = abrir(sitio)
    ver_estadisticas(page)
    page.click('#franja button[data-v="valle"]')
    valle = precio(page.inner_text("#k-med"))
    page.click('#franja button[data-v="pico"]')
    assert precio(page.inner_text("#k-med")) >= valle


def test_vista_por_partidos_y_comunas(abrir, sitio):
    page, errores = abrir(sitio)
    ver_estadisticas(page)
    page.click('#view button[data-v="zonas"]')
    assert page.get_attribute('#view button[data-v="zonas"]', "aria-pressed") == "true"
    caros = [precio(t) for t in page.locator("#rank-top .v").all_inner_texts()]
    baratos = [precio(t) for t in page.locator("#rank-low .v").all_inner_texts()]
    assert caros == sorted(caros, reverse=True) and min(caros) >= max(baratos)
    zona = page.locator("#rank-top button").first.get_attribute("data-z")
    page.locator("#rank-top button").first.click()          # filtra y centra el mapa en esa zona
    assert page.inner_text("#z-nom") == zona.replace("CABA · ", "")
    assert errores == []


# ---------------------------------------------------------------- buscador y popup

def test_buscar_un_club_abre_su_ficha(abrir, sitio):
    page, errores = abrir(sitio)
    page.fill("#q", "padel")
    opciones = page.locator("#q-list li[data-i]")
    assert 1 <= opciones.count() <= 12
    primero = opciones.first.evaluate("li => li.firstChild.textContent")
    page.press("#q", "Enter")
    ficha = page.locator(".maplibregl-popup .pop")
    ficha.wait_for()
    assert ficha.locator("h3").inner_text() == primero
    assert "Valle · 90 min" in ficha.inner_text()
    assert ficha.locator("a.go").get_attribute("href").startswith("https://atcsports.com.ar/venues/")
    assert errores == []


def test_buscar_ignora_acentos_y_mayusculas(abrir, sitio):
    page, _ = abrir(sitio)
    page.fill("#q", "MORON")
    con = page.locator("#q-list li[data-i]").count()
    page.fill("#q", "morón")
    assert con > 0 and page.locator("#q-list li[data-i]").count() == con


def test_busqueda_sin_resultados(abrir, sitio):
    page, errores = abrir(sitio)
    page.fill("#q", "xyzxyz no existe")
    assert page.locator("#q-list").is_hidden()
    page.press("#q", "Enter")
    assert page.locator(".maplibregl-popup").count() == 0
    assert errores == []


# ---------------------------------------------------------------- filtro por partido o comuna

def clubes_de(zona):
    geo = json.loads((DOCS / "data" / "clubes.geojson").read_text())
    return [f["properties"] for f in geo["features"]
            if (f"CABA · {f['properties']['comuna']}" if f["properties"]["comuna"] else f["properties"]["partido"]) == zona]


def test_buscar_un_partido_lista_todos_sus_clubes(abrir, sitio):
    page, errores = abrir(sitio)
    esperados = clubes_de("Moreno")
    page.fill("#q", "moreno")
    primera = page.locator("#q-list li[data-i]").first
    assert "Partido" in primera.inner_text() and f"{len(esperados)} clubes" in primera.inner_text()
    page.press("#q", "Enter")
    assert page.locator("#zona").is_visible()
    assert page.inner_text("#z-nom") == "Moreno"
    assert page.locator("#z-list button[data-i]").count() == len(esperados)
    precios = [precio(t) for t in page.locator("#z-list button[data-i] .v").all_inner_texts()]
    con = [v for v in precios if v is not None]
    assert con == sorted(con), "ordenados del más barato al más caro"
    assert errores == []


def test_buscar_un_barrio_encuentra_su_comuna(abrir, sitio):
    page, _ = abrir(sitio)
    page.fill("#q", "belgrano")
    page.locator("#q-list li.z").first.click()
    assert page.inner_text("#z-nom") == "Comuna 13"
    assert page.locator("#z-list button[data-i]").count() == len(clubes_de("CABA · Comuna 13"))


def test_la_zona_se_ve_en_la_tabla_y_se_puede_quitar(abrir, sitio):
    page, errores = abrir(sitio)
    page.fill("#q", "moreno")
    page.press("#q", "Enter")
    page.click("#z-table")
    zonas_tabla = set(page.locator('#tbl td[data-l="Partido / comuna"]').all_inner_texts())
    assert zonas_tabla == {"Moreno"}, "filtro exacto: no mezcla localidades de otros partidos"
    assert page.locator("#tbl tbody tr").count() == len(clubes_de("Moreno"))
    page.click("#t-close")
    page.click("#z-clear")
    assert page.locator("#zona").is_hidden() and page.input_value("#q") == ""
    assert errores == []


def test_tocar_un_club_de_la_lista_abre_su_ficha(abrir, sitio):
    page, errores = abrir(sitio)
    page.fill("#q", "moreno")
    page.press("#q", "Enter")
    nombre = page.locator("#z-list button[data-i] .nm").first.evaluate("n => n.firstChild.textContent")
    page.locator("#z-list button[data-i]").first.click()
    ficha = page.locator(".maplibregl-popup .pop")
    ficha.wait_for()
    assert ficha.locator("h3").inner_text() == nombre
    assert errores == []


# ---------------------------------------------------------------- canchas fuera de ATC (OpenStreetMap)

def otras_canchas():
    return [f["properties"] for f in json.loads((DOCS / "data" / "otras_canchas.geojson").read_text())["features"]]


def test_canchas_fuera_de_atc_en_la_leyenda_con_atribucion(abrir, sitio):
    page, errores = abrir(sitio)
    assert page.locator("#l-otras").is_visible() and page.is_checked("#ver-otras")
    assert int(page.inner_text("#n-otras")) == len(otras_canchas())
    assert "OpenStreetMap" in page.inner_text("#foot"), "atribución de OSM (ODbL)"
    assert errores == []


def test_sin_archivo_de_osm_el_mapa_funciona_igual(abrir, sitio, navegador):
    page, errores = abrir(sitio, esperar=False)
    page.context.route("**/data/otras_canchas.geojson", lambda r: r.fulfill(status=404, body="no"))
    page.reload()
    page.wait_for_selector("#loading", state="detached", timeout=30_000)
    assert page.locator("#l-otras").is_hidden()
    page.fill("#q", "moreno")
    page.press("#q", "Enter")
    assert page.locator("#z-list button[data-o]").count() == 0
    assert [e for e in errores if "404" not in e] == []


def test_buscar_una_cancha_fuera_de_atc_abre_su_ficha(abrir, sitio):
    page, errores = abrir(sitio)
    otra = next(p for p in otras_canchas() if p["nombre"])
    page.fill("#q", otra["nombre"])
    opcion = page.locator("#q-list li[data-i]", has_text="fuera de ATC").first
    opcion.click()
    ficha = page.locator(".maplibregl-popup .pop")
    ficha.wait_for()
    assert ficha.locator("h3").inner_text() == otra["nombre"]
    assert "no hay precio" in ficha.inner_text()
    assert ficha.locator("a.go").count() == 0, "no tiene link a ATC"
    links = ficha.locator(".dos a").evaluate_all("as => as.map(a => a.href)")
    assert links[0].startswith("https://www.google.com/maps/search/?api=1&query=")
    assert links[1] == otra["osm_url"]
    page.uncheck("#ver-otras")
    page.fill("#q", otra["nombre"])
    assert page.locator("#q-list li[data-i]", has_text="fuera de ATC").count() == 0, "oculta también en el buscador"
    assert errores == []


def test_la_zona_lista_tambien_las_canchas_fuera_de_atc(abrir, sitio):
    page, errores = abrir(sitio)
    zona = "General San Martín"
    fuera = [p for p in otras_canchas() if p["partido"] == zona]
    assert fuera, "el escenario necesita canchas fuera de ATC en la zona"
    page.fill("#q", zona)
    page.locator("#q-list li.z").first.click()
    assert page.locator("#z-list button[data-o]").count() == len(fuera)
    assert f"y {len(fuera)} fuera" in page.inner_text("#z-sub")
    page.locator("#z-list button[data-o]").first.click()
    page.locator(".maplibregl-popup .pop .osm").wait_for()
    page.uncheck("#ver-otras")
    assert page.locator("#z-list button[data-o]").count() == 0
    assert errores == []


# ---------------------------------------------------------------- tabla

def test_tabla_lista_todos_los_clubes_y_ordena(abrir, sitio):
    page, errores = abrir(sitio)
    meta = json.loads((DOCS / "data" / "meta.json").read_text())
    page.click("#open-table")
    assert page.locator("#dlg-table").evaluate("d => d.open")
    assert page.locator("#tbl tbody tr").count() == meta["clubes"]

    page.click('#tbl th[data-k="precio_60"]')
    valores = [precio(t) for t in page.locator('#tbl tbody td[data-l="60 min"]').all_inner_texts()]
    con_precio = [v for v in valores if v is not None]
    assert con_precio == sorted(con_precio, reverse=True)
    assert valores[: len(con_precio)] == con_precio, "los clubes sin precio van al final"

    page.click('#tbl th[data-k="precio_60"]')
    valores = [precio(t) for t in page.locator('#tbl tbody td[data-l="60 min"]').all_inner_texts()]
    con_precio = [v for v in valores if v is not None]
    assert con_precio == sorted(con_precio)

    page.fill("#t-q", "comuna 14")
    filas = page.locator("#tbl tbody tr")
    assert filas.count() >= 1
    assert all("Comuna 14" in t for t in page.locator('#tbl td[data-l="Partido / comuna"]').all_inner_texts())
    page.click("#t-close")
    assert not page.locator("#dlg-table").evaluate("d => d.open")
    assert errores == []


# ---------------------------------------------------------------- celular

def test_en_celular_no_hay_scroll_horizontal(abrir, sitio):
    page, errores = abrir(sitio, ancho=390, alto=844)
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    alto_hoja = page.locator("#panel").bounding_box()["height"]
    assert alto_hoja <= 160, "al abrir se ve el mapa y solo el título y el buscador"
    assert page.locator("#q").is_visible()
    page.click("#handle")
    assert "open" in page.get_attribute("#panel", "class")
    page.click("#open-table")
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    assert errores == []


@pytest.mark.parametrize("alto", [568, 844])
@pytest.mark.parametrize("boton", ["data-i", "data-o"])
def test_en_celular_la_ficha_entra_entera(abrir, sitio, alto, boton):
    page, errores = abrir(sitio, ancho=320 if alto < 600 else 390, alto=alto)
    page.fill("#q", "General San Martín")
    page.locator("#q-list li.z").first.click()
    page.locator(f"#z-list button[{boton}]").first.click()
    ficha = page.locator(".maplibregl-popup")
    ficha.wait_for()
    caja = None
    for _ in range(40):   # espera a que termine el vuelo del mapa: la ficha deja de moverse
        page.wait_for_timeout(150)
        caja, antes = ficha.bounding_box(), caja
        if caja == antes:
            break
    hoja = page.locator("#panel").bounding_box()
    assert caja["y"] >= 0, "la ficha se corta arriba"
    assert caja["y"] + caja["height"] <= hoja["y"], "el panel tapa la ficha"
    assert errores == []


# ---------------------------------------------------------------- seguridad

def test_nombres_con_html_se_muestran_como_texto(abrir, sitio_con_nombre_malicioso):
    page, errores = abrir(sitio_con_nombre_malicioso)
    page.fill("#q", "zzxss")
    assert page.locator("#q-list li[data-i]").count() == 1
    page.press("#q", "Enter")
    ficha = page.locator(".maplibregl-popup .pop")
    ficha.wait_for()
    assert ficha.locator("h3").inner_text() == NOMBRE_XSS
    assert ficha.locator("img, script").count() == 0

    page.fill("#q", "yyxss")
    page.locator("#q-list li[data-i]").first.click()
    ficha.locator(".osm").wait_for()
    assert ficha.locator("h3").inner_text() == NOMBRE_XSS.replace("Zzxss", "Yyxss")
    assert ficha.locator("img, script").count() == 0
    assert ficha.locator('a[href^="javascript"]').count() == 0, "solo links a openstreetmap.org"

    page.click("#open-table")
    page.fill("#t-q", "zzxss")
    assert page.locator('#tbl td[data-l="Club"]').inner_text() == NOMBRE_XSS
    assert page.locator("#tbl img, #tbl script").count() == 0

    assert page.evaluate("window.__xss") is None, "se ejecutó código inyectado"
    assert errores == []
