"""
tests.test_api

Integración del API FastAPI (`api/main.py`) usando `TestClient` de
Starlette y `app.dependency_overrides` para sustituir
`obtener_cliente_storage` / `obtener_notificador_urgencias`
(`api/dependencias.py`) por dobles de prueba, sin credenciales OCI reales.

El grafo de agentes en sí se ejercita mockeando
`agente.nodos.clasificador.obtener_proveedor_llm` /
`agente.nodos.extractor.obtener_proveedor_llm`, igual que en
`test_grafo_e2e.py`.
"""

from __future__ import annotations

import json
from unittest.mock import patch

from fastapi.testclient import TestClient

from agente.configuracion_alertas import RepositorioConfiguracionAlertas
from api.dependencias import (
    obtener_cliente_storage,
    obtener_notificador_email_urgencias,
    obtener_notificador_slack_urgencias,
    obtener_repositorio_configuracion_alertas,
)
from api.main import app


class _ClienteStorageDoble:
    def __init__(self):
        self.bucket_name = "mediflow-test-bucket"
        self.objetos: dict[str, dict] = {}
        self.textos: dict[str, str] = {}

    def subir_json(self, ruta: str, datos: dict) -> None:
        self.objetos[ruta] = datos

    def subir_texto(self, ruta: str, contenido: str) -> None:
        self.textos[ruta] = contenido

    def descargar_json(self, ruta: str) -> dict:
        return self.objetos[ruta]

    def existe_objeto(self, ruta: str) -> bool:
        return ruta in self.objetos

    def listar_objetos(self, prefijo: str) -> list[str]:
        return [r for r in self.objetos if r.startswith(prefijo)]


class _NotificadorDoble:
    def __init__(self):
        self.notificaciones: list[tuple[str, str]] = []

    def notificar(self, documento_id: str, mensaje: str, destino: str | None = None) -> None:
        self.notificaciones.append((documento_id, mensaje))


def _respuesta_clasificacion_llm() -> str:
    return json.dumps(
        {
            "tipo_documento": "ORDEN_MEDICA",
            "nivel_urgencia": "RUTINA",
            "confianza": 0.9,
            "justificacion": "Documento de prueba.",
        }
    )


def _respuesta_extraccion_llm() -> str:
    return json.dumps(
        {
            "paciente": {"nombre_completo": "Paciente Prueba", "numero_documento": "999"},
            "medico": None,
            "diagnosticos": [],
            "medicamentos": [],
            "fecha_documento": None,
            "campos_faltantes": [],
            "observaciones": None,
        }
    )


class _ProveedorLLMDoble:
    def __init__(self):
        self.nombre = "doble_api"
        self._primera = True

    def generar(self, prompt_sistema: str, prompt_usuario: str) -> str:
        if self._primera:
            self._primera = False
            return _respuesta_clasificacion_llm()
        return _respuesta_extraccion_llm()


def _crear_cliente_de_prueba() -> tuple[TestClient, _ClienteStorageDoble, _NotificadorDoble]:
    cliente_storage_doble = _ClienteStorageDoble()
    notificador_doble = _NotificadorDoble()

    app.dependency_overrides[obtener_cliente_storage] = lambda: cliente_storage_doble
    app.dependency_overrides[obtener_notificador_email_urgencias] = lambda: notificador_doble
    app.dependency_overrides[obtener_notificador_slack_urgencias] = lambda: notificador_doble
    app.dependency_overrides[obtener_repositorio_configuracion_alertas] = (
        lambda: RepositorioConfiguracionAlertas(cliente_storage_doble)
    )

    return TestClient(app), cliente_storage_doble, notificador_doble


class TestHealth:
    def test_health_responde_ok(self):
        cliente, _, _ = _crear_cliente_de_prueba()
        respuesta = cliente.get("/health")
        assert respuesta.status_code == 200
        assert respuesta.json()["estado"] == "ok"


class TestPostDocumentos:
    def test_documento_completo_procesa_y_devuelve_decision(self):
        cliente, _, _ = _crear_cliente_de_prueba()
        payload = {
            "documento_id": "DOC-API-0001",
            "tipo_archivo": "TEXTO",
            "documento_texto": "## Orden médica\nPaciente de prueba, todo en orden.",
            "canal_origen": "Consulta_Externa",
        }

        with patch("agente.nodos.clasificador.obtener_proveedor_llm", return_value=_ProveedorLLMDoble()), patch(
            "agente.nodos.extractor.obtener_proveedor_llm", return_value=_ProveedorLLMDoble()
        ):
            respuesta = cliente.post("/documentos", json=payload)

        assert respuesta.status_code == 200
        cuerpo = respuesta.json()
        assert cuerpo["documento_id"] == "DOC-API-0001"
        assert cuerpo["ya_procesado_previamente"] is False
        assert cuerpo["decision"]["tipo"] == "AUTOMATICO"
        # Campos agregados en la revisión para acercar la respuesta al
        # ejemplo del PDF del hackathon (antes solo se devolvía `decision`).
        assert cuerpo["clasificacion"] is not None
        assert cuerpo["datos_extraidos"] is not None
        assert cuerpo["almacenamiento_oci"] == {
            "bucket": "mediflow-test-bucket",
            "ruta_objeto": f"procesados/{cuerpo['hash_documento']}.md",
            "status_backup": "exito",
        }

    def test_documento_sin_contenido_devuelve_422(self):
        cliente, _, _ = _crear_cliente_de_prueba()
        payload = {
            "documento_id": "DOC-API-VACIO",
            "tipo_archivo": "TEXTO",
            "canal_origen": "Consulta_Externa",
        }
        respuesta = cliente.post("/documentos", json=payload)
        assert respuesta.status_code == 422

    def test_documento_duplicado_no_reejecuta_el_grafo(self):
        cliente, _cliente_storage, _ = _crear_cliente_de_prueba()
        payload = {
            "documento_id": "DOC-API-DUP",
            "tipo_archivo": "TEXTO",
            "documento_texto": "## Nota\nContenido idéntico para duplicar.",
            "canal_origen": "Consulta_Externa",
        }

        with patch("agente.nodos.clasificador.obtener_proveedor_llm", return_value=_ProveedorLLMDoble()), patch(
            "agente.nodos.extractor.obtener_proveedor_llm", return_value=_ProveedorLLMDoble()
        ):
            primera = cliente.post("/documentos", json=payload)
            segunda_payload = dict(payload, documento_id="DOC-API-DUP-2")
            segunda = cliente.post("/documentos", json=segunda_payload)

        assert primera.json()["ya_procesado_previamente"] is False
        assert segunda.json()["ya_procesado_previamente"] is True
        assert segunda.json()["hash_documento"] == primera.json()["hash_documento"]


class TestMetricas:
    def test_metricas_vacias_al_inicio(self):
        cliente, _, _ = _crear_cliente_de_prueba()
        respuesta = cliente.get("/metricas")
        assert respuesta.status_code == 200
        assert respuesta.json()["total_documentos"] == 0

    def test_cola_auditoria_humana_vacia_al_inicio(self):
        cliente, _, _ = _crear_cliente_de_prueba()
        respuesta = cliente.get("/metricas/auditoria-humana")
        assert respuesta.status_code == 200
        assert respuesta.json() == []
