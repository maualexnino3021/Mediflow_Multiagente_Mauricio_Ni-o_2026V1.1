"""
tests.test_api_resumen_y_reenvios

Resumen solo para PDF/IMAGEN, resultado completo en reenvíos duplicados,
reprocesamiento forzado, IDs repetidos y prueba de alertas, usando el API
real con dobles de storage/notificadores/LLM (mismo patrón que `test_api.py`).
"""

from __future__ import annotations

import base64
import json
from unittest.mock import patch

import pymupdf

from agente.esquemas_clinicos import TipoDocumentoClinico
from agente.prompts import construir_prompt_extraccion
from api.main import app
from tests.test_api import _crear_cliente_de_prueba


class _LLM:
    """Clasifica y extrae; devuelve `resumen` solo si el prompt lo pidió; registra prompts."""

    nombre = "llm_doble"

    def __init__(self):
        self.prompts_extraccion: list[str] = []

    def generar(self, sistema: str, usuario: str) -> str:
        if "paciente" not in sistema.lower() or "confianza" in sistema.lower() and "campos_faltantes" not in sistema:
            return json.dumps(
                {"tipo_documento": "ORDEN_MEDICA", "nivel_urgencia": "RUTINA", "confianza": 0.9, "justificacion": "ok"}
            )
        self.prompts_extraccion.append(sistema)
        datos = {
            "paciente": {"nombre_completo": "Paciente Prueba", "numero_documento": "999"},
            "medico": None, "diagnosticos": [], "medicamentos": [], "fecha_documento": None,
            "campos_faltantes": [], "observaciones": None,
        }
        if '"resumen"' in sistema:
            datos["resumen"] = "Resumen de prueba."
        return json.dumps(datos)


def _pdf_b64(texto: str) -> str:
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), texto)
    datos = doc.tobytes()
    doc.close()
    return base64.b64encode(datos).decode()


def _post(cliente, **kwargs):
    payload = {"documento_id": "D-1", "tipo_archivo": "TEXTO", "canal_origen": "Consulta", **kwargs}
    with patch("agente.nodos.clasificador.obtener_proveedor_llm", lambda: _LLM_ACTUAL), patch(
        "agente.nodos.extractor.obtener_proveedor_llm", lambda: _LLM_ACTUAL
    ):
        return cliente.post("/documentos", json=payload)


_LLM_ACTUAL = _LLM()


class TestPrompt:
    def test_resumen_solo_si_se_solicita(self):
        sin, _ = construir_prompt_extraccion("x", TipoDocumentoClinico.ORDEN_MEDICA)
        con, _ = construir_prompt_extraccion("x", TipoDocumentoClinico.ORDEN_MEDICA, solicitar_resumen=True)
        assert '"resumen"' not in sin
        assert '"resumen"' in con and "3 a 5 frases" in con

    def test_json_de_salida_del_prompt_sigue_siendo_valido_con_resumen(self):
        con, _ = construir_prompt_extraccion("x", TipoDocumentoClinico.ORDEN_MEDICA, solicitar_resumen=True)
        bloque = con[con.index('"campos_faltantes"'):]
        assert '"observaciones": <string o null>,\n  "resumen"' in bloque


class TestResumenPorTipoDeArchivo:
    def teardown_method(self):
        app.dependency_overrides.clear()

    def test_pdf_devuelve_resumen(self):
        global _LLM_ACTUAL
        _LLM_ACTUAL = _LLM()
        cliente, _, _ = _crear_cliente_de_prueba()
        r = _post(cliente, tipo_archivo="PDF", contenido_base64=_pdf_b64("Orden medica de control con texto nativo suficiente para no usar OCR."),
                  nombre_archivo_original="orden.pdf").json()
        assert r["resumen"] == "Resumen de prueba."
        assert r["tipo_archivo"] == "PDF" and r["nombre_archivo_original"] == "orden.pdf"

    def test_texto_no_pide_ni_devuelve_resumen(self):
        global _LLM_ACTUAL
        _LLM_ACTUAL = _LLM()
        cliente, _, _ = _crear_cliente_de_prueba()
        r = _post(cliente, documento_texto="Control de rutina.").json()
        assert r["resumen"] is None
        assert all('"resumen"' not in p for p in _LLM_ACTUAL.prompts_extraccion)


class TestReenvios:
    def teardown_method(self):
        app.dependency_overrides.clear()

    def test_duplicado_devuelve_resultado_completo(self):
        global _LLM_ACTUAL
        _LLM_ACTUAL = _LLM()
        cliente, _, _ = _crear_cliente_de_prueba()
        pdf = _pdf_b64("Documento clinico repetido para la prueba de idempotencia.")
        _post(cliente, documento_id="D-A", tipo_archivo="PDF", contenido_base64=pdf)
        r = _post(cliente, documento_id="D-B", tipo_archivo="PDF", contenido_base64=pdf).json()
        assert r["ya_procesado_previamente"] is True
        assert r["resumen"] == "Resumen de prueba."
        assert r["clasificacion"]["tipo_documento"] == "ORDEN_MEDICA"
        assert r["datos_extraidos"]["paciente"]["nombre_completo"] == "Paciente Prueba"

    def test_forzar_reprocesamiento_vuelve_a_correr_el_grafo(self):
        global _LLM_ACTUAL
        _LLM_ACTUAL = _LLM()
        cliente, _, _ = _crear_cliente_de_prueba()
        _post(cliente, documento_id="F-1", documento_texto="mismo contenido")
        r = _post(cliente, documento_id="F-2", documento_texto="mismo contenido", forzar_reprocesamiento=True).json()
        assert r["ya_procesado_previamente"] is False
        assert len(_LLM_ACTUAL.prompts_extraccion) == 2

    def test_id_repetido_con_contenido_nuevo_no_pisa_el_anterior(self):
        global _LLM_ACTUAL
        _LLM_ACTUAL = _LLM()
        cliente, storage, _ = _crear_cliente_de_prueba()
        r1 = _post(cliente, documento_id="MISMO", documento_texto="contenido uno").json()
        r2 = _post(cliente, documento_id="MISMO", documento_texto="contenido dos").json()
        assert r1["documento_id"] == "MISMO" and r1["aviso"] is None
        assert r2["documento_id"].startswith("MISMO-") and "MISMO" in r2["aviso"]
        assert "recibidos/MISMO.json" in storage.objetos
        assert f"recibidos/{r2['documento_id']}.json" in storage.objetos
        assert storage.objetos["recibidos/MISMO.json"]["documento_texto"] == "contenido uno"

    def test_reenvio_identico_con_mismo_id_no_crea_copias_ni_renombra(self):
        global _LLM_ACTUAL
        _LLM_ACTUAL = _LLM()
        cliente, storage, _ = _crear_cliente_de_prueba()
        _post(cliente, documento_id="X", documento_texto="igual")
        r = _post(cliente, documento_id="X", documento_texto="igual").json()
        assert r["ya_procesado_previamente"] is True and r["documento_id"] == "X" and r["aviso"] is None
        assert [k for k in storage.objetos if k.startswith("recibidos/")] == ["recibidos/X.json"]

    def test_evento_de_metricas_guarda_datos_por_documento(self):
        global _LLM_ACTUAL
        _LLM_ACTUAL = _LLM()
        cliente, storage, _ = _crear_cliente_de_prueba()
        _post(cliente, documento_id="M-1", tipo_archivo="PDF", contenido_base64=_pdf_b64("Nota clinica de prueba con texto nativo suficiente para no usar OCR."),
              nombre_archivo_original="nota.pdf", canal_origen="Guardia")
        evento = next(v for k, v in storage.objetos.items() if k.startswith("metricas/"))
        assert evento["nombre_archivo"] == "nota.pdf" and evento["tipo_archivo"] == "PDF"
        assert evento["canal_origen"] == "Guardia" and evento["resumen"] == "Resumen de prueba."
        assert evento["detalle"]["clasificacion"]["tipo_documento"] == "ORDEN_MEDICA"


class TestProbarAlertas:
    def teardown_method(self):
        app.dependency_overrides.clear()

    def test_estado_y_prueba_de_alertas(self):
        cliente, _, notificador = _crear_cliente_de_prueba()
        estado = cliente.get("/configuracion/alertas/estado").json()
        assert estado["email_destino_configurado"] is False and estado["slack_configurado"] is False
        cliente.put(
            "/configuracion/alertas",
            json={"email_destino": "a@hospital-demo.com", "slack_webhook_url": "https://hooks.slack.com/services/T/B/X", "actualizado_por": "test"},
        )
        resultado = cliente.post("/configuracion/alertas/probar").json()
        assert resultado == {"email": "enviado", "slack": "enviado"}
        assert notificador.notificaciones and notificador.notificaciones[0][1].startswith("PRUEBA:")

    def test_sin_destinos_informa_omitido(self):
        cliente, _, _ = _crear_cliente_de_prueba()
        resultado = cliente.post("/configuracion/alertas/probar").json()
        assert all(v.startswith("omitido") for v in resultado.values())
