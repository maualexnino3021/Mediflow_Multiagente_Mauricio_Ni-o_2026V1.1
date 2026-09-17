"""
Paquete `agente.nodos`.

Cada módulo es un nodo (o una factory de nodo, cuando necesita una
dependencia inyectada como el cliente de storage) del `StateGraph`
construido en `agente/grafo.py`:

    clasificador.py        -> nodo_clasificador            (LLM, reintento x3)
    extractor.py            -> nodo_extractor                (LLM, reintento x3)
    score_confianza.py      -> nodo_score_confianza          (reglas, sin LLM)
    hitl.py                  -> construir_nodo_hitl(cliente)  (factory)
    alertas_urgentes.py      -> construir_nodo_alertas_urgentes(notificador)  (factory)
    enrutador.py             -> nodo_enrutador

Ver `docs/diagrama_arquitectura.md` para el flujograma completo con los
edges condicionales entre estos nodos.
"""

from .alertas_urgentes import construir_nodo_alertas_urgentes
from .clasificador import nodo_clasificador
from .enrutador import nodo_enrutador
from .extractor import nodo_extractor
from .hitl import construir_nodo_hitl
from .score_confianza import nodo_score_confianza

__all__ = [
    "construir_nodo_alertas_urgentes",
    "construir_nodo_hitl",
    "nodo_clasificador",
    "nodo_enrutador",
    "nodo_extractor",
    "nodo_score_confianza",
]
