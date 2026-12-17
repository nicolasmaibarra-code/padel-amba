"""Scraper: geohash, elección de fechas, reintentos y parseo de la API (simulada)."""
from datetime import date, timedelta

import pytest
import requests

import scrape_atc


# ---------------------------------------------------------------- geohash

def test_geohash_coincide_con_el_ejemplo_de_referencia():
    # Ejemplo clásico de la especificación (https://en.wikipedia.org/wiki/Geohash)
    assert scrape_atc.geohash(57.64911, 10.40744, precision=11) == "u4pruydqqvj"


def test_geohash_coincide_con_el_que_devuelve_atc():
    # La Catedral Pádel (Cañuelas): ATC publica geohash 69y0x2skf para estas coordenadas
    assert scrape_atc.geohash(-35.0647686, -58.7379667) == "69y0x2skf"


@pytest.mark.parametrize("precision", [1, 5, 9, 12])
def test_geohash_respeta_la_precision(precision):
    assert len(scrape_atc.geohash(-34.6, -58.4, precision)) == precision


def test_geohash_puntos_cercanos_comparten_prefijo():
    a = scrape_atc.geohash(-34.6037, -58.3816)
    b = scrape_atc.geohash(-34.6040, -58.3820)
    assert a[:6] == b[:6]


# ---------------------------------------------------------------- fechas

SEMANA = [date(2026, 12, 14) + timedelta(days=i) for i in range(7)]   # lunes 14 a domingo 20


@pytest.mark.parametrize("hoy", SEMANA, ids=lambda d: d.strftime("%A"))
def test_fechas_automaticas_quedan_dentro_de_la_ventana_de_atc(hoy):
    fechas = [date.fromisoformat(f) for f in scrape_atc.fechas_automaticas(hoy)]
    assert fechas == sorted(set(fechas)), "ordenadas y sin repetidos"
    assert all(hoy < f <= hoy + timedelta(days=6) for f in fechas)
    assert any(f.weekday() >= 5 for f in fechas), "al menos un día de fin de semana"
    assert sum(f.weekday() <= 3 for f in fechas) == 2, "dos días de lunes a jueves"
    assert not any(f.weekday() == 4 for f in fechas), "el viernes no es representativo"


def test_el_miercoles_del_cron_toma_sabado_domingo_y_dos_habiles():
    miercoles = date(2026, 12, 16)
    assert scrape_atc.fechas_automaticas(miercoles) == [
        "2026-12-17", "2026-12-19", "2026-12-20", "2026-12-21"]


# ---------------------------------------------------------------- get(): reintentos

class RespuestaFalsa:
    def __init__(self, status=200, payload=None):
        self.status_code, self._payload = status, payload or {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")


@pytest.fixture
def api(monkeypatch):
    """Reemplaza la sesión HTTP por una cola de respuestas y anula las esperas."""
    cola, llamadas = [], []
    monkeypatch.setattr(scrape_atc.time, "sleep", lambda s: None)

    def falso_get(url, params=None, timeout=None):
        llamadas.append((url, params))
        r = cola.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(scrape_atc.S, "get", falso_get)
    return cola, llamadas


def test_get_devuelve_el_json(api):
    cola, llamadas = api
    cola.append(RespuestaFalsa(200, {"ok": True}))
    assert scrape_atc.get("algo", {"a": 1}) == {"ok": True}
    assert llamadas == [(f"{scrape_atc.API}/algo", {"a": 1})]


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
def test_get_reintenta_ante_rate_limit_y_errores_del_servidor(api, status):
    cola, llamadas = api
    cola += [RespuestaFalsa(status), RespuestaFalsa(200, {"ok": True})]
    assert scrape_atc.get("algo", {}) == {"ok": True}
    assert len(llamadas) == 2


def test_get_reintenta_ante_cortes_de_red(api):
    cola, llamadas = api
    cola += [requests.ConnectionError("sin red"), requests.Timeout("lento"), RespuestaFalsa(200, {})]
    assert scrape_atc.get("algo", {}) == {}
    assert len(llamadas) == 3


def test_get_se_rinde_despues_de_cuatro_intentos(api):
    cola, llamadas = api
    cola += [RespuestaFalsa(503)] * 4
    with pytest.raises(requests.HTTPError):
        scrape_atc.get("algo", {})
    assert len(llamadas) == 4


# ---------------------------------------------------------------- turnos_club(): parseo

def test_turnos_club_aplana_canchas_y_turnos(monkeypatch):
    respuesta = {"available_courts": [
        {"id": 10, "name": "  Cancha 1 ", "sport_ids": [7], "is_roofed": True,
         "surface_type": "synthetic", "has_lighting": True,
         "available_slots": [
             {"start": "2026-12-21T19:00-03:00", "duration": 90, "price": {"cents": 6500000, "currency": "ARS"}},
             {"start": "2026-12-21T20:30-03:00", "duration": "60", "price": None},
         ]},
        {"id": 11, "name": None, "sport_ids": [1], "is_roofed": False, "available_slots": None},
    ]}
    monkeypatch.setattr(scrape_atc, "get", lambda path, params: respuesta)
    turnos = list(scrape_atc.turnos_club(123, "2026-12-21"))

    assert len(turnos) == 2
    t = turnos[0]
    assert t["club_id"] == "123" and t["court_id"] == "10", "los ids se guardan como texto"
    assert t["cancha"] == "Cancha 1"
    assert t["sport_ids"] == ["7"]
    assert t["precio"] == 65000.0, "la API informa centavos"
    assert t["cubierta"] is True and t["fecha_consulta"] == "2026-12-21"
    assert turnos[1]["duracion"] == 60 and turnos[1]["precio"] == 0, "turno sin precio no rompe"


def test_turnos_club_sin_canchas_disponibles(monkeypatch):
    monkeypatch.setattr(scrape_atc, "get", lambda path, params: {"available_courts": None})
    assert list(scrape_atc.turnos_club(1, "2026-12-21")) == []


# ---------------------------------------------------------------- descubrir(): grilla

def test_descubrir_une_clubes_sin_duplicar_y_tolera_puntos_caidos(monkeypatch):
    vistos = []

    def falso_get(path, params):
        vistos.append(params["geohash_9"])
        if len(vistos) == 3:
            raise requests.HTTPError("HTTP 503")
        return {"sportclubs": [{"id": 1, "name": "A", "available_slots": [1]},
                               {"id": len(vistos) % 2 + 2, "name": "B o C"}]}

    monkeypatch.setattr(scrape_atc, "get", falso_get)
    clubes = scrape_atc.descubrir("2026-12-21")

    assert len(vistos) == 323, "grilla de ~5 km sobre el AMBA"
    assert set(clubes) == {"1", "2", "3"}
    assert "available_slots" not in clubes["1"], "no se guardan turnos en el catálogo"
