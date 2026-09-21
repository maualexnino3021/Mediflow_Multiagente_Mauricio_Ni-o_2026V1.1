"""
tests.test_frontend

Utilidades del frontend (períodos, IDs únicos, sesión con reintentos) y el
flujo de la interfaz Streamlit: el formulario se reinicia solo tras cada
resultado (sin recargar la página) y un fallo NO borra lo escrito.
"""

from __future__ import annotations

import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

RUTA_FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
sys.path.insert(0, str(RUTA_FRONTEND))

import utils_frontend as uf  # noqa: E402

BUCARAMANGA = timezone(timedelta(hours=-5))


class TestPeriodos:
    def test_hoy_usa_el_dia_local_no_el_utc(self):
        ahora = datetime(2026, 9, 20, 10, 30, tzinfo=BUCARAMANGA)
        assert uf.rango_periodo("Hoy", ahora) == ("2026-09-20T05:00:00Z", "2026-09-21T04:59:59.999999Z")

    def test_ultimos_7_y_30_dias(self):
        ahora = datetime(2026, 9, 20, 10, 30, tzinfo=BUCARAMANGA)
        assert uf.rango_periodo("Últimos 7 días", ahora)[0] == "2026-09-14T05:00:00Z"
        assert uf.rango_periodo("Últimos 30 días", ahora)[0] == "2026-08-22T05:00:00Z"

    def test_todo_el_historico_no_limita(self):
        assert uf.rango_periodo("Todo el histórico") == (None, None)

    def test_rango_personalizado_acepta_fechas_invertidas(self):
        ahora = datetime(2026, 9, 20, tzinfo=BUCARAMANGA)
        a = uf.rango_periodo("Rango personalizado", ahora, (date(2026, 9, 12), date(2026, 9, 10)))
        assert a == ("2026-09-10T05:00:00Z", "2026-09-13T04:59:59.999999Z")

    def test_personalizado_sin_fechas_no_limita(self):
        assert uf.rango_periodo("Rango personalizado") == (None, None)


def test_ids_de_documento_son_unicos():
    assert len({uf.generar_id_documento() for _ in range(200)}) == 200


class TestConexion:
    def test_politica_de_reintentos_no_reintenta_post_tras_enviar(self):
        adaptador = uf._crear_sesion().get_adapter("http://api")
        politica = adaptador.max_retries
        assert politica.connect >= 3  # cubre un reinicio rápido del API
        assert "POST" not in politica.allowed_methods  # evita duplicar alertas/gasto de LLM
        assert 503 in politica.status_forcelist

    def test_sesion_se_reutiliza_dentro_del_hilo(self):
        assert uf.obtener_sesion() is uf.obtener_sesion()

    def test_api_caida_da_mensaje_claro_que_menciona_que_no_se_pierden_datos(self, monkeypatch):
        monkeypatch.setattr(uf, "API_BASE_URL", "http://127.0.0.1:9")  # puerto cerrado
        uf._local.sesion = uf._crear_sesion(reintentos=False)
        try:
            with pytest.raises(uf.ErrorClienteAPI, match="No hay conexión"):
                uf.obtener_metricas()
        finally:
            uf._local.sesion = None
        assert uf.api_disponible() is False


# --------------------------------------------------------------------------
# Flujo de la interfaz (Streamlit AppTest, sin API real)
# --------------------------------------------------------------------------
RESULTADO = {
    "documento_id": "DOC-X",
    "hash_documento": "h",
    "ya_procesado_previamente": False,
    "decision": {
        "tipo": "ALERTA_URGENTE",
        "documento_id": "DOC-X",
        "justificacion": "Urgente.",
        "nivel_urgencia": "URGENTE",
        "score_confianza_global": 0.9,
    },
    "tipo_archivo": "TEXTO",
    "notificaciones": {"email": "enviado", "slack": "omitido: sin destino configurado"},
}
RESUMEN_VACIO = {
    "total_documentos": 0, "porcentaje_automatico": 0, "porcentaje_auditoria_humana": 0,
    "porcentaje_alerta_urgente": 0, "latencia_p50_segundos": 0, "latencia_p95_segundos": 0,
    "tasa_acuerdo_agentes": 0, "por_tipo_documento": {}, "errores_totales": 0,
}


@pytest.fixture
def app_test(monkeypatch):
    pytest.importorskip("streamlit.testing.v1")
    from streamlit.testing.v1 import AppTest

    enviados: list[dict] = []
    comportamiento = {"falla": False}

    def enviar(payload):
        enviados.append(payload)
        if comportamiento["falla"]:
            raise uf.ErrorClienteAPI("No hay conexión con el API.")
        return RESULTADO

    monkeypatch.setattr(uf, "enviar_documento", enviar)
    monkeypatch.setattr(uf, "obtener_metricas", lambda desde=None, hasta=None: RESUMEN_VACIO)
    monkeypatch.setattr(uf, "obtener_metricas_por_documento", lambda desde=None, hasta=None: [])
    monkeypatch.setattr(uf, "api_disponible", lambda: True)
    monkeypatch.setenv("MEDIFLOW_API_URL", "http://localhost:8000")

    at = AppTest.from_file(str(RUTA_FRONTEND / "app.py"), default_timeout=30).run()
    assert not at.exception
    return at, enviados, comportamiento


def _enviar(at):
    next(b for b in at.button if b.label == "Enviar al pipeline").click()
    return at.run()


def test_formulario_se_reinicia_tras_el_resultado_sin_recargar(app_test):
    at, enviados, _ = app_test
    id_inicial = at.session_state["mf_id_defecto_0"]
    at.text_area(key="mf_texto_0").set_value("Paciente con dolor abdominal agudo.")
    at = _enviar(at)

    assert not at.exception and not at.error
    assert len(enviados) == 1 and enviados[0]["documento_texto"].startswith("Paciente con dolor")
    assert at.session_state["mf_resultado"] == RESULTADO  # el resultado sigue visible
    assert at.session_state["mf_ver"] == 1  # formulario nuevo
    assert at.text_area(key="mf_texto_1").value == ""
    assert at.session_state["mf_id_defecto_1"] != id_inicial  # ID nuevo y único


def test_segundo_envio_funciona_sin_refrescar(app_test):
    at, enviados, _ = app_test
    at.text_area(key="mf_texto_0").set_value("Primer documento clínico.")
    at = _enviar(at)
    at.text_area(key="mf_texto_1").set_value("Segundo documento clínico.")
    at = _enviar(at)
    assert [e["documento_texto"] for e in enviados] == ["Primer documento clínico.", "Segundo documento clínico."]
    assert enviados[0]["documento_id"] != enviados[1]["documento_id"]


def test_fallo_de_conexion_conserva_lo_escrito_para_reintentar(app_test):
    at, enviados, comportamiento = app_test
    comportamiento["falla"] = True
    at.text_area(key="mf_texto_0").set_value("Texto que no debe perderse.")
    at = _enviar(at)
    assert any("Falló el envío" in e.value for e in at.error)
    assert at.session_state["mf_ver"] == 0  # NO se reinició
    assert at.text_area(key="mf_texto_0").value == "Texto que no debe perderse."

    comportamiento["falla"] = False  # el API vuelve: mismo formulario, segundo intento
    at = _enviar(at)
    assert not at.error and at.session_state["mf_ver"] == 1 and len(enviados) == 2


def test_envio_vacio_y_json_invalido_se_rechazan_sin_llamar_al_api(app_test):
    at, enviados, _ = app_test
    at = _enviar(at)
    assert any("Pega el contenido" in e.value for e in at.error)
    at.selectbox(key="mf_tipo").select("JSON").run()
    at.text_area(key="mf_texto_0").set_value("{no es json")
    at = _enviar(at)
    assert any("no es un JSON válido" in e.value for e in at.error)
    assert enviados == []


def test_notificaciones_del_resultado_se_muestran(app_test):
    at, _, _ = app_test
    at.text_area(key="mf_texto_0").set_value("Documento urgente.")
    at = _enviar(at)
    texto = " ".join(m.value for m in at.markdown)
    assert "✅ Enviado" in texto and "no hay destino configurado" in texto


def test_boton_limpiar_borra_el_resultado(app_test):
    at, _, _ = app_test
    at.text_area(key="mf_texto_0").set_value("Documento.")
    at = _enviar(at)
    next(b for b in at.button if "Limpiar resultado" in b.label).click()
    at.run()
    assert at.session_state["mf_resultado"] is None


class TestAccesoProtegido:
    """ACCESO_PASSWORD (opcional) bloquea toda la interfaz hasta ingresar la clave."""

    def _abrir(self, monkeypatch, clave: str | None):
        pytest.importorskip("streamlit.testing.v1")
        from streamlit.testing.v1 import AppTest

        if clave is not None:
            monkeypatch.setenv("ACCESO_PASSWORD", clave)
        monkeypatch.setattr(uf, "api_disponible", lambda: True)
        monkeypatch.setattr(uf, "obtener_metricas", lambda desde=None, hasta=None: RESUMEN_VACIO)
        monkeypatch.setattr(uf, "obtener_metricas_por_documento", lambda desde=None, hasta=None: [])
        return AppTest.from_file(str(RUTA_FRONTEND / "app.py"), default_timeout=30).run()

    def test_sin_clave_configurada_no_hay_bloqueo(self, monkeypatch):
        at = self._abrir(monkeypatch, None)
        assert not at.exception and len(at.sidebar.radio) == 1  # navegación visible

    def test_con_clave_configurada_oculta_la_interfaz(self, monkeypatch):
        at = self._abrir(monkeypatch, "secreta-123")
        assert not at.exception
        assert len(at.sidebar.radio) == 0  # sin navegación
        assert not any(b.label == "Enviar al pipeline" for b in at.button)

    def test_clave_incorrecta_se_rechaza(self, monkeypatch):
        at = self._abrir(monkeypatch, "secreta-123")
        at.text_input[0].set_value("otra-clave")
        at.button[0].click()
        at.run()
        assert any("incorrecta" in e.value for e in at.error)
        assert len(at.sidebar.radio) == 0

    def test_clave_correcta_da_acceso(self, monkeypatch):
        at = self._abrir(monkeypatch, "secreta-123")
        at.text_input[0].set_value("secreta-123")
        at.button[0].click()
        at.run()
        assert not at.exception and len(at.sidebar.radio) == 1
        assert at.session_state["acceso_ok"] is True
