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
    assert page.locator("#z-list li").count() == len(esperados)
    precios = [precio(t) for t in page.locator("#z-list .v").all_inner_texts()]
    con = [v for v in precios if v is not None]
    assert con == sorted(con), "ordenados del más barato al más caro"
    assert errores == []


def test_buscar_un_barrio_encuentra_su_comuna(abrir, sitio):
    page, _ = abrir(sitio)
    page.fill("#q", "belgrano")
    page.locator("#q-list li.z").first.click()
    assert page.inner_text("#z-nom") == "Comuna 13"
    assert page.locator("#z-list li").count() == max(1, len(clubes_de("CABA · Comuna 13")))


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
    nombre = page.locator("#z-list .nm").first.evaluate("n => n.firstChild.textContent")
    page.locator("#z-list button").first.click()
    ficha = page.locator(".maplibregl-popup .pop")
    ficha.wait_for()
    assert ficha.locator("h3").inner_text() == nombre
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

    page.click("#open-table")
    page.fill("#t-q", "zzxss")
    assert page.locator('#tbl td[data-l="Club"]').inner_text() == NOMBRE_XSS
    assert page.locator("#tbl img, #tbl script").count() == 0

    assert page.evaluate("window.__xss") is None, "se ejecutó código inyectado"
    assert errores == []
