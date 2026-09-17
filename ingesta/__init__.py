"""
Paquete `ingesta`.

Cubre el primer tramo del pipeline de MediFlow, ANTES de que el documento
entre al grafo de agentes (`agente/`):

    Documento crudo (PDF/imagen/texto)
        -> conversion_markdown.convertir_a_markdown()   [MinerU + OpenAI Vision]
        -> normalizador.normalizar_markdown()
        -> idempotencia.calcular_hash() / ya_procesado()
        -> DocumentoNormalizado listo para el Agente Clasificador

Este paquete NO toma decisiones clínicas ni llama a Gemini/Cohere: solo deja
el documento en un Markdown normalizado, con su hash, listo para el grafo.
"""

from .conversion_markdown import convertir_a_markdown
from .esquemas_ingesta import (
    DocumentoConvertido,
    DocumentoNormalizado,
    DocumentoRecibido,
)
from .idempotencia import calcular_hash, ya_procesado
from .normalizador import normalizar_markdown

__all__ = [
    "DocumentoConvertido",
    "DocumentoNormalizado",
    "DocumentoRecibido",
    "calcular_hash",
    "convertir_a_markdown",
    "normalizar_markdown",
    "ya_procesado",
]
