"""
agente.estado

Estado compartido del ``StateGraph`` de LangGraph (ver ``agente/grafo.py``)
que fluye entre todos los nodos de ``agente/nodos/``.

Cada nodo del grafo recibe el ``EstadoAgente`` completo y devuelve solo las
claves que modifica -- es el patrón estándar de LangGraph para actualizar
estado de forma incremental sin que cada nodo necesite conocer la forma
completa del estado ni los nodos anteriores/siguientes.

Progresión esperada de las claves a lo largo del grafo (ver
``docs/diagrama_arquitectura.md``):

    documento_normalizado          <- ya viene lleno desde ingesta/api
    resultado_clasificacion        <- lo llena agente/nodos/clasificador.py
    datos_extraidos                <- lo llena agente/nodos/extractor.py
    resultado_score                <- lo llena agente/nodos/score_confianza.py
    notificacion_urgente_enviada   <- lo llena agente/nodos/alertas_urgentes.py
    decision_enrutamiento          <- lo llena agente/nodos/enrutador.py
"""

from __future__ import annotations

from typing_extensions import TypedDict

from ingesta import DocumentoNormalizado

from .esquemas_clinicos import (
    DatosExtraidos,
    DecisionEnrutamiento,
    ResultadoClasificacion,
    ResultadoScore,
)


class EstadoAgente(TypedDict, total=False):
    """
    Estado compartido del grafo.

    ``total=False`` porque el grafo se va llenando de forma incremental:
    solo ``documento_normalizado`` está garantizado desde el arranque
    (ver ``estado_inicial()``); el resto de las claves no existen todavía
    hasta que el nodo correspondiente corre. Los nodos deben usar
    ``estado.get(...)`` en vez de indexación directa al leer claves que
    todavía no sean obligatorias en su punto del grafo.
    """

    documento_normalizado: DocumentoNormalizado
    resultado_clasificacion: ResultadoClasificacion | None
    datos_extraidos: DatosExtraidos | None
    resultado_score: ResultadoScore | None
    decision_enrutamiento: DecisionEnrutamiento | None

    proveedor_llm_clasificador: str | None
    """
    Nombre del proveedor LLM que efectivamente respondió en
    agente/nodos/clasificador.py (ver ProveedorLLM.nombre /
    ProveedorConFallback.nombre_usado en agente/llm_provider.py). None si
    el clasificador agotó reintentos sin ninguna respuesta utilizable.
    """

    proveedor_llm_extractor: str | None
    """Igual que proveedor_llm_clasificador, pero para agente/nodos/extractor.py."""

    notificacion_urgente_enviada: bool
    """
    Guard de idempotencia para agente/nodos/alertas_urgentes.py: evita
    reenviar la notificación urgente si el grafo re-visita ese nodo (por
    ejemplo, tras un reintento de un nodo posterior que fuerza volver a
    pasar por una rama condicional ya recorrida).
    """

    resultado_notificaciones: dict[str, str]
    """
    Resultado REAL del envío por canal (`email`/`slack`) de la última
    notificación despachada (alerta urgente o aviso de auditoría humana):
    `"enviado"`, `"omitido: sin destino configurado"`, `"solo log (...)"` o
    `"fallo: <detalle>"`. Lo llenan `alertas_urgentes.py` y `hitl.py`; llega
    a la respuesta de `POST /documentos` y a las métricas del documento.
    """

    errores: list[str]
    """
    Errores no fatales acumulados durante la ejecución (p. ej. un nodo
    agotó sus reintentos pero el grafo decide continuar en modo
    degradado en vez de abortar). Errores fatales deben propagarse como
    excepción, no acumularse aquí; esta lista es para trazabilidad y para
    que ``metricas/registro.py`` la incluya en el reporte del documento.
    """


def estado_inicial(documento_normalizado: DocumentoNormalizado) -> EstadoAgente:
    """
    Construye el ``EstadoAgente`` con el que arranca el grafo para un
    documento dado, con los valores por defecto de las claves de guard
    (``notificacion_urgente_enviada``) y acumulación (``errores``) ya
    inicializadas, para que los nodos no tengan que manejar su ausencia.
    """
    return EstadoAgente(
        documento_normalizado=documento_normalizado,
        resultado_clasificacion=None,
        datos_extraidos=None,
        resultado_score=None,
        decision_enrutamiento=None,
        proveedor_llm_clasificador=None,
        proveedor_llm_extractor=None,
        notificacion_urgente_enviada=False,
        resultado_notificaciones={},
        errores=[],
    )
