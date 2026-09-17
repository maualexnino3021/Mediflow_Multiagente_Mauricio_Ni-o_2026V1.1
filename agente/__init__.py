"""
Paquete `agente`.

Cubre el grafo de agentes de MediFlow (LangGraph), que recibe el
`DocumentoNormalizado` producido por `ingesta/` (ver `ingesta/__init__.py`)
y termina en una decisión enrutada:

    DocumentoNormalizado (ingesta)
        -> Agente Clasificador       (agente/nodos/clasificador.py)
        -> Agente Extractor          (agente/nodos/extractor.py)
        -> Agente de Score           (agente/nodos/score_confianza.py, sin LLM)
        -> [condicional] Alertas urgentes (agente/nodos/alertas_urgentes.py)
        -> [condicional] Auditoría humana / HITL (agente/nodos/hitl.py)
        -> Enrutador                 (agente/nodos/enrutador.py)

Ver `docs/diagrama_arquitectura.md` para el flujograma completo con los
edges condicionales del `StateGraph`.

Este paquete SÍ toma decisiones clínicas (clasificación, extracción, score
de confianza) apoyado en LLMs -- Gemini como proveedor principal, Cohere
como respaldo si Gemini falla o no cumple el umbral de confianza, ver
`llm_provider.py`. OpenAI NO se usa aquí: su único rol en el sistema es
OCR de páginas escaneadas dentro de `ingesta/conversion_markdown.py`.

Este paquete NO hace conversión de formato de documento ni idempotencia:
eso ya viene resuelto desde `ingesta/` antes de llegar aquí.
"""

from __future__ import annotations

from .esquemas_clinicos import (
    DatosExtraidos,
    DecisionEnrutamiento,
    Diagnostico,
    Medico,
    NivelUrgencia,
    Paciente,
    ResultadoClasificacion,
    ResultadoScore,
    TipoDocumentoClinico,
)
from .estado import EstadoAgente
from .grafo import construir_grafo, ejecutar_grafo
from .llm_provider import ProveedorLLM, obtener_proveedor_llm

__all__ = [
    "DatosExtraidos",
    "DecisionEnrutamiento",
    "Diagnostico",
    "EstadoAgente",
    "Medico",
    "NivelUrgencia",
    "Paciente",
    "ProveedorLLM",
    "ResultadoClasificacion",
    "ResultadoScore",
    "TipoDocumentoClinico",
    "construir_grafo",
    "ejecutar_grafo",
    "obtener_proveedor_llm",
]
