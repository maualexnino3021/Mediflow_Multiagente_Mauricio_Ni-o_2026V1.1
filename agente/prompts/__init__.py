"""
Paquete `agente.prompts`.

Plantillas de prompt usadas por los nodos que llaman a un LLM
(`agente/nodos/clasificador.py` y `agente/nodos/extractor.py`). Separarlas
en su propio paquete permite iterar el texto del prompt sin tocar la
lógica de orquestación/reintentos de los nodos.
"""

from .prompt_clasificacion import construir_prompt_clasificacion
from .prompt_extraccion import construir_prompt_extraccion

__all__ = [
    "construir_prompt_clasificacion",
    "construir_prompt_extraccion",
]
