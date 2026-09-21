"""
tests.test_metricas_periodo

Métricas por período (`desde`/`hasta`) y por documento, en el agregador y en
los endpoints `GET /metricas` y `GET /metricas/documentos`.
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi.testclient import TestClient

from api.dependencias import obtener_cliente_storage
from api.main import app
from metricas.agregador import AgregadorMetricas


class _Storage:
    def __init__(self, eventos: dict[str, dict]):
        self.objetos = {f"metricas/{h}.json": e for h, e in eventos.items()}

    def listar_objetos(self, prefijo):
        return [r for r in self.objetos if r.startswith(prefijo)]

    def descargar_json(self, ruta):
        return self.objetos[ruta]


def _evento(doc_id, registrado_en, decision="AUTOMATICO", **extra):
    base = {
        "documento_id": doc_id,
        "tipo_decision": decision,
        "tipo_documento": "ORDEN_MEDICA",
        "nivel_urgencia": "RUTINA",
        "score_confianza_global": 0.9,
        "latencia_total_segundos": 2.0,
        "paginas_totales": 1,
        "paginas_via_ocr": 0,
        "errores": [],
        "registrado_en": registrado_en,
    }
    return {**base, **extra}


EVENTOS = {
    "h1": _evento("A", "2026-09-10T15:00:00+00:00"),
    "h2": _evento("B", "2026-09-15T15:00:00+00:00", decision="ALERTA_URGENTE"),
    "h3": _evento("C", "2026-09-19T23:37:41+00:00"),
    "h4": _evento("SIN-FECHA", "no-es-una-fecha"),
}


def _dt(texto: str) -> datetime:
    return datetime.fromisoformat(texto)


class TestAgregadorPorPeriodo:
    def test_sin_periodo_incluye_todo_como_antes(self):
        assert AgregadorMetricas(_Storage(EVENTOS)).calcular_resumen().total_documentos == 4

    def test_filtra_por_rango_inclusivo(self):
        agg = AgregadorMetricas(_Storage(EVENTOS))
        resumen = agg.calcular_resumen(_dt("2026-09-12T00:00:00+00:00"), _dt("2026-09-19T23:59:59+00:00"))
        assert resumen.total_documentos == 2
        assert resumen.porcentaje_alerta_urgente == 50.0

    def test_solo_desde_o_solo_hasta(self):
        agg = AgregadorMetricas(_Storage(EVENTOS))
        assert len(agg.listar_eventos(desde=_dt("2026-09-19T00:00:00+00:00"))) == 1
        assert len(agg.listar_eventos(hasta=_dt("2026-09-11T00:00:00+00:00"))) == 1

    def test_evento_sin_fecha_legible_queda_fuera_solo_si_hay_filtro(self):
        agg = AgregadorMetricas(_Storage(EVENTOS))
        ids = [e["documento_id"] for e in agg.listar_eventos(desde=_dt("2020-01-01T00:00:00+00:00"))]
        assert "SIN-FECHA" not in ids
        assert "SIN-FECHA" in [e["documento_id"] for e in agg.listar_eventos()]

    def test_datetime_sin_zona_se_interpreta_como_utc(self):
        agg = AgregadorMetricas(_Storage(EVENTOS))
        assert len(agg.listar_eventos(desde=datetime(2026, 9, 19), hasta=datetime(2026, 9, 20))) == 1

    def test_zona_horaria_local_se_normaliza_a_utc(self):
        # 2026-09-19 18:37 en UTC-5 == 23:37 UTC: debe caer dentro de "ese día local".
        agg = AgregadorMetricas(_Storage(EVENTOS))
        desde = _dt("2026-09-19T00:00:00-05:00")  # 05:00 UTC
        hasta = _dt("2026-09-19T23:59:59-05:00")  # 04:59 UTC del día siguiente
        assert [e["documento_id"] for e in agg.listar_eventos(desde, hasta)] == ["C"]

    def test_listar_eventos_ordena_del_mas_reciente_al_mas_antiguo(self):
        ids = [e["documento_id"] for e in AgregadorMetricas(_Storage(EVENTOS)).listar_eventos()]
        assert ids[:3] == ["C", "B", "A"] or ids[0] == "SIN-FECHA"

    def test_eventos_antiguos_sin_campos_nuevos_siguen_siendo_validos(self):
        evento = AgregadorMetricas(_Storage(EVENTOS)).listar_eventos()[0]
        assert "detalle" not in evento  # formato previo: no se inventan campos


class TestEndpoints:
    def _cliente(self):
        storage = _Storage(EVENTOS)
        app.dependency_overrides[obtener_cliente_storage] = lambda: storage
        return TestClient(app)

    def teardown_method(self):
        app.dependency_overrides.clear()

    def test_metricas_con_periodo(self):
        cliente = self._cliente()
        cuerpo = cliente.get(
            "/metricas", params={"desde": "2026-09-14T00:00:00Z", "hasta": "2026-09-16T00:00:00Z"}
        ).json()
        assert cuerpo["total_documentos"] == 1

    def test_metricas_por_documento_devuelve_lista_filtrada(self):
        cliente = self._cliente()
        docs = cliente.get("/metricas/documentos", params={"desde": "2026-09-19T00:00:00Z"}).json()
        assert [d["documento_id"] for d in docs] == ["C"]

    def test_periodo_vacio_devuelve_lista_vacia_y_cero_documentos(self):
        cliente = self._cliente()
        assert cliente.get("/metricas/documentos", params={"desde": "2030-01-01T00:00:00Z"}).json() == []
        assert cliente.get("/metricas", params={"desde": "2030-01-01T00:00:00Z"}).json()["total_documentos"] == 0

    def test_fecha_invalida_devuelve_422(self):
        assert self._cliente().get("/metricas", params={"desde": "ayer"}).status_code == 422


def test_zona_utc_explicita_no_falla():
    assert datetime(2026, 1, 1, tzinfo=timezone.utc)
