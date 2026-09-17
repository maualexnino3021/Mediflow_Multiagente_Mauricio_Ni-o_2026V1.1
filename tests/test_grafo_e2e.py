"""
tests.test_grafo_e2e

Integración del `StateGraph` completo (`agente/grafo.py`) sobre los 3
casos del dataset dorado (`tests/dataset_dorado/casos_prueba.json`):
rutina, urgencia y ambigüedad (ver docstring de
`agente.esquemas_clinicos.NivelUrgencia`).

El proveedor LLM se mockea con un doble que devuelve, para cada caso, la
clasificación/extracción que el caso espera -- este test verifica el
*enrutamiento* del grafo (edges condicionales, orden de nodos, guard de
idempotencia), no la calidad del LLM en sí (eso es responsabilidad de una
evaluación aparte, fuera del alcance de pytest).
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from agente.configuracion_alertas import RepositorioConfiguracionAlertas
from agente.grafo import ejecutar_grafo
from ingesta import calcular_hash, convertir_a_markdown, normalizar_markdown
from ingesta.esquemas_ingesta import DocumentoNormalizado, DocumentoRecibido

RUTA_DATASET_DORADO = Path(__file__).parent / "dataset_dorado" / "casos_prueba.json"


def _cargar_casos() -> list[dict]:
    with open(RUTA_DATASET_DORADO, encoding="utf-8") as f:
        return json.load(f)["casos"]


def _construir_documento_normalizado(datos_caso: dict) -> DocumentoNormalizado:
    recibido = DocumentoRecibido(**datos_caso["documento"])
    convertido = convertir_a_markdown(recibido)
    markdown_normalizado = normalizar_markdown(convertido)
    hash_documento = calcular_hash(markdown_normalizado)
    return DocumentoNormalizado(
        documento_id=recibido.documento_id,
        markdown_normalizado=markdown_normalizado,
        metadata=convertido.metadata,
        hash_documento=hash_documento,
    )


class _ProveedorLLMSegunCaso:
    """
    Doble de prueba que responde de forma determinista según el
    `esperado` del caso dorado: a la clasificación responde con
    `esperado.tipo_documento`/`esperado.nivel_urgencia`; a la extracción,
    con una extracción mínima pero válida.
    """

    def __init__(self, esperado: dict):
        self.nombre = "doble_e2e"
        self._esperado = esperado
        self._siguiente_es_clasificacion = True

    def generar(self, prompt_sistema: str, prompt_usuario: str) -> str:
        if self._siguiente_es_clasificacion:
            self._siguiente_es_clasificacion = False
            return json.dumps(
                {
                    "tipo_documento": self._esperado["tipo_documento"],
                    "nivel_urgencia": self._esperado["nivel_urgencia"],
                    "confianza": 0.95 if self._esperado["tipo_decision"] != "AUDITORIA_HUMANA" else 0.4,
                    "justificacion": "Clasificación determinista del doble de prueba.",
                }
            )
        # Extracción: para el caso de ambigüedad, se omiten campos críticos
        # a propósito para forzar AUDITORIA_HUMANA vía score_confianza.
        if self._esperado["tipo_decision"] == "AUDITORIA_HUMANA":
            return json.dumps(
                {
                    "paciente": {"nombre_completo": None, "numero_documento": None},
                    "medico": None,
                    "diagnosticos": [],
                    "medicamentos": [],
                    "fecha_documento": None,
                    "campos_faltantes": ["paciente.numero_documento"],
                    "observaciones": "Datos insuficientes.",
                }
            )
        return json.dumps(
            {
                "paciente": {"nombre_completo": "Paciente de Prueba", "numero_documento": "123456"},
                "medico": {"nombre_completo": "Dr. Prueba", "numero_registro_medico": "RM-1"},
                "diagnosticos": [],
                "medicamentos": [],
                "fecha_documento": None,
                "campos_faltantes": [],
                "observaciones": None,
            }
        )


class _ClienteStorageDoble:
    """Cumple los protocolos que necesitan `hitl.py`, `registro.py`."""

    def __init__(self):
        self.objetos: dict[str, dict] = {}

    def subir_json(self, ruta: str, datos: dict) -> None:
        self.objetos[ruta] = datos

    def existe_objeto(self, ruta: str) -> bool:
        return ruta in self.objetos


class _NotificadorDoble:
    def __init__(self):
        self.notificaciones: list[tuple[str, str]] = []

    def notificar(self, documento_id: str, mensaje: str, destino: str | None = None) -> None:
        self.notificaciones.append((documento_id, mensaje))


@pytest.mark.parametrize("datos_caso", _cargar_casos(), ids=lambda c: c["nombre"])
def test_dataset_dorado_produce_la_decision_esperada(datos_caso: dict):
    documento_normalizado = _construir_documento_normalizado(datos_caso)
    doble_llm = _ProveedorLLMSegunCaso(datos_caso["esperado"])
    cliente_storage = _ClienteStorageDoble()
    notificador = _NotificadorDoble()

    with patch("agente.nodos.clasificador.obtener_proveedor_llm", return_value=doble_llm), patch(
        "agente.nodos.extractor.obtener_proveedor_llm", return_value=doble_llm
    ):
        estado_final = ejecutar_grafo(
            documento_normalizado,
            cliente_storage=cliente_storage,
            notificador_email=notificador,
            notificador_slack=notificador,
            repositorio_configuracion_alertas=RepositorioConfiguracionAlertas(cliente_storage),
            registrar_metricas=True,
        )

    decision = estado_final["decision_enrutamiento"]
    assert decision.tipo.value == datos_caso["esperado"]["tipo_decision"]

    if datos_caso["esperado"]["tipo_decision"] == "ALERTA_URGENTE":
        # El mismo doble se usó para ambos canales (email y Slack), así que
        # recibe una llamada por cada uno -- ver
        # agente/nodos/alertas_urgentes.construir_nodo_alertas_urgentes.
        assert len(notificador.notificaciones) == 2
    if datos_caso["esperado"]["tipo_decision"] == "AUDITORIA_HUMANA":
        rutas_auditoria = [r for r in cliente_storage.objetos if r.startswith("auditoria_humana/")]
        assert len(rutas_auditoria) == 1

    # El evento de métricas siempre queda registrado (marca el documento
    # como procesado para ingesta.idempotencia.ya_procesado()).
    ruta_metricas = f"metricas/{documento_normalizado.hash_documento}.json"
    assert ruta_metricas in cliente_storage.objetos
    # Ambos nodos usaron el mismo doble, así que se reporta un solo nombre
    # (ver agente.grafo._proveedor_llm_usado_combinado).
    assert cliente_storage.objetos[ruta_metricas]["proveedor_llm_usado"] == "doble_e2e"


def test_proveedor_llm_usado_combinado_reporta_ambos_nodos_si_difieren():
    """
    Si clasificador y extractor terminan usando proveedores distintos
    (cada uno llama a `obtener_proveedor_llm()` por separado, ver
    docstring de esa función), el evento de métricas debe reportar ambos
    en vez de perder la información de la degradación parcial.
    """
    from agente.grafo import _proveedor_llm_usado_combinado

    assert _proveedor_llm_usado_combinado(
        {"proveedor_llm_clasificador": "openai", "proveedor_llm_extractor": "openai"}
    ) == "openai"
    assert _proveedor_llm_usado_combinado(
        {"proveedor_llm_clasificador": "openai", "proveedor_llm_extractor": "gemini"}
    ) == "clasificador=openai,extractor=gemini"
    assert _proveedor_llm_usado_combinado(
        {"proveedor_llm_clasificador": None, "proveedor_llm_extractor": "gemini"}
    ) == "extractor=gemini"
    assert _proveedor_llm_usado_combinado(
        {"proveedor_llm_clasificador": None, "proveedor_llm_extractor": None}
    ) is None


def test_guard_de_idempotencia_no_reenvia_alerta_en_segunda_pasada_del_grafo():
    """
    Verifica que, si `notificacion_urgente_enviada` ya viene en True en el
    estado de entrada (simulando una re-invocación del grafo), el nodo de
    alertas urgentes no vuelve a notificar.
    """
    from agente.esquemas_clinicos import (
        NivelUrgencia,
        ResultadoClasificacion,
        TipoDocumentoClinico,
    )
    from agente.estado import estado_inicial
    from agente.nodos.alertas_urgentes import construir_nodo_alertas_urgentes

    datos_caso = _cargar_casos()[1]  # caso_urgencia
    documento_normalizado = _construir_documento_normalizado(datos_caso)

    estado = estado_inicial(documento_normalizado)
    estado["resultado_clasificacion"] = ResultadoClasificacion(
        tipo_documento=TipoDocumentoClinico.NOTA_ENFERMERIA,
        nivel_urgencia=NivelUrgencia.URGENTE,
        confianza=0.95,
        justificacion="riesgo vital",
    )
    estado["notificacion_urgente_enviada"] = True

    notificador = _NotificadorDoble()
    repositorio_configuracion = RepositorioConfiguracionAlertas(_ClienteStorageDoble())
    nodo = construir_nodo_alertas_urgentes(repositorio_configuracion, notificador, notificador)
    resultado = nodo(estado)

    assert resultado == {}
    assert len(notificador.notificaciones) == 0
