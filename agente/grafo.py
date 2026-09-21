"""
agente.grafo

Definición del `StateGraph` (LangGraph) que orquesta todos los nodos de
`agente/nodos/` sobre `agente.estado.EstadoAgente`.

Flujo (ver `docs/diagrama_arquitectura.md` para el diagrama Mermaid
completo):

    ENTRADA
      -> clasificador
      -> extractor
      -> score_confianza
      -> [condicional] alertas_urgentes   (si requiere_alerta_urgente)
      -> [condicional] hitl                (si requiere_auditoria_humana)
      -> enrutador
      -> FIN

Ambas ramas condicionales (`alertas_urgentes`, `hitl`) NO son mutuamente
excluyentes: un documento URGENTE con datos incompletos pasa por las dos
antes de llegar a `enrutador`, que es quien decide la prioridad de la
`DecisionEnrutamiento` final (ver docstring de
`agente/nodos/enrutador.py`). Cuando ninguna de las dos condiciones se
cumple, el grafo va directo de `score_confianza` a `enrutador`.
"""

from __future__ import annotations

import logging

from langgraph.graph import END, StateGraph

from almacenamiento_oci.cliente_storage import ClienteStorageOCI
from ingesta import DocumentoNormalizado
from metricas.registro import MedidorLatencia, RegistradorMetricas

from .configuracion_alertas import RepositorioConfiguracionAlertas
from .estado import EstadoAgente, estado_inicial
from .nodos import (
    construir_nodo_alertas_urgentes,
    construir_nodo_hitl,
    nodo_clasificador,
    nodo_enrutador,
    nodo_extractor,
    nodo_score_confianza,
)
from .nodos.alertas_urgentes import NotificadorUrgencias

logger = logging.getLogger("mediflow.agente.grafo")

NOMBRE_CLASIFICADOR = "clasificador"
NOMBRE_EXTRACTOR = "extractor"
NOMBRE_SCORE = "score_confianza"
NOMBRE_ALERTAS_URGENTES = "alertas_urgentes"
NOMBRE_HITL = "hitl"
NOMBRE_ENRUTADOR = "enrutador"


def _requiere_alerta_urgente(estado: EstadoAgente) -> str:
    """
    Edge condicional tras `score_confianza`: decide si el grafo pasa por
    `alertas_urgentes` antes de evaluar la rama de auditoría humana.
    """
    score = estado.get("resultado_score")
    if score is not None and score.requiere_alerta_urgente:
        return NOMBRE_ALERTAS_URGENTES
    return _requiere_auditoria_humana(estado)


def _requiere_auditoria_humana(estado: EstadoAgente) -> str:
    """
    Edge condicional que decide si el grafo pasa por `hitl` antes del
    enrutador. Se reutiliza tanto como destino directo desde
    `score_confianza` (cuando no hay alerta urgente) como destino desde
    `alertas_urgentes` (cuando sí la hubo, ver `construir_grafo`).
    """
    score = estado.get("resultado_score")
    if score is not None and score.requiere_auditoria_humana:
        return NOMBRE_HITL
    return NOMBRE_ENRUTADOR


def construir_grafo(
    cliente_storage: ClienteStorageOCI | None = None,
    notificador_email: NotificadorUrgencias | None = None,
    notificador_slack: NotificadorUrgencias | None = None,
    repositorio_configuracion_alertas: RepositorioConfiguracionAlertas | None = None,
):
    """
    Construye y compila el `StateGraph` completo.

    `cliente_storage` se inyecta hacia `agente/nodos/hitl.py` (cola de
    auditoría humana en OCI) y hacia `RepositorioConfiguracionAlertas`
    (configuración administrable de destinos de alertas, ver
    `agente/configuracion_alertas.py`) si no se pasa uno explícito.
    `notificador_email`/`notificador_slack` se inyectan hacia
    `agente/nodos/alertas_urgentes.py`. Todos son opcionales para que el
    grafo se pueda construir en tests sin credenciales OCI reales (usando
    dobles/mocks, ver `tests/test_grafo_e2e.py`); en producción,
    `api/dependencias.py` siempre los provee.
    """
    cliente_storage_efectivo = cliente_storage or ClienteStorageOCI()
    repositorio_configuracion_efectivo = repositorio_configuracion_alertas or (
        RepositorioConfiguracionAlertas(cliente_storage_efectivo)
    )

    grafo = StateGraph(EstadoAgente)

    grafo.add_node(NOMBRE_CLASIFICADOR, nodo_clasificador)
    grafo.add_node(NOMBRE_EXTRACTOR, nodo_extractor)
    grafo.add_node(NOMBRE_SCORE, nodo_score_confianza)
    grafo.add_node(
        NOMBRE_ALERTAS_URGENTES,
        construir_nodo_alertas_urgentes(
            repositorio_configuracion_efectivo, notificador_email, notificador_slack
        ),
    )
    grafo.add_node(
        NOMBRE_HITL,
        construir_nodo_hitl(
            cliente_storage_efectivo,
            repositorio_configuracion_efectivo,
            notificador_email,
            notificador_slack,
        ),
    )
    grafo.add_node(NOMBRE_ENRUTADOR, nodo_enrutador)

    grafo.set_entry_point(NOMBRE_CLASIFICADOR)
    grafo.add_edge(NOMBRE_CLASIFICADOR, NOMBRE_EXTRACTOR)
    grafo.add_edge(NOMBRE_EXTRACTOR, NOMBRE_SCORE)

    # Desde score_confianza: si es urgente, pasa primero por alertas_urgentes
    # (que a su vez reevalúa la necesidad de auditoría humana); si no,
    # evalúa auditoría humana directamente.
    grafo.add_conditional_edges(
        NOMBRE_SCORE,
        _requiere_alerta_urgente,
        {
            NOMBRE_ALERTAS_URGENTES: NOMBRE_ALERTAS_URGENTES,
            NOMBRE_HITL: NOMBRE_HITL,
            NOMBRE_ENRUTADOR: NOMBRE_ENRUTADOR,
        },
    )
    # Desde alertas_urgentes: siempre reevalúa si también requiere auditoría
    # humana (un documento puede ser urgente Y tener datos incompletos).
    grafo.add_conditional_edges(
        NOMBRE_ALERTAS_URGENTES,
        _requiere_auditoria_humana,
        {
            NOMBRE_HITL: NOMBRE_HITL,
            NOMBRE_ENRUTADOR: NOMBRE_ENRUTADOR,
        },
    )
    grafo.add_edge(NOMBRE_HITL, NOMBRE_ENRUTADOR)
    grafo.add_edge(NOMBRE_ENRUTADOR, END)

    return grafo.compile()


def _proveedor_llm_usado_combinado(estado_final: EstadoAgente) -> str | None:
    """
    Combina `proveedor_llm_clasificador` y `proveedor_llm_extractor` en un
    único string para `EventoMetricas.proveedor_llm_usado`: ambos nodos
    llaman a `agente.llm_provider.obtener_proveedor_llm()` por separado
    (ver docstring de esa función), así que pueden terminar usando
    proveedores distintos si uno hizo fallback y el otro no.

    Si ambos coinciden (el caso normal), se reporta un solo nombre. Si
    difieren, se reportan ambos con su nodo de origen para no perder la
    información de que hubo una degradación parcial. None solo si ninguno
    de los dos nodos obtuvo respuesta utilizable de un LLM.
    """
    nombre_clasificador = estado_final.get("proveedor_llm_clasificador")
    nombre_extractor = estado_final.get("proveedor_llm_extractor")

    if nombre_clasificador == nombre_extractor:
        return nombre_clasificador
    if nombre_clasificador is None:
        return f"extractor={nombre_extractor}"
    if nombre_extractor is None:
        return f"clasificador={nombre_clasificador}"
    return f"clasificador={nombre_clasificador},extractor={nombre_extractor}"


def ejecutar_grafo(
    documento_normalizado: DocumentoNormalizado,
    cliente_storage: ClienteStorageOCI | None = None,
    notificador_email: NotificadorUrgencias | None = None,
    notificador_slack: NotificadorUrgencias | None = None,
    repositorio_configuracion_alertas: RepositorioConfiguracionAlertas | None = None,
    registrar_metricas: bool = True,
) -> EstadoAgente:
    """
    Punto de entrada de alto nivel: construye el grafo, lo ejecuta sobre
    `documento_normalizado` y, si `registrar_metricas=True` (default),
    persiste el `EventoMetricas` resultante en OCI vía
    `metricas.registro.RegistradorMetricas` -- el paso que, indirectamente,
    marca el documento como procesado para
    `ingesta.idempotencia.ya_procesado()`.

    Se expone `registrar_metricas=False` para que `tests/test_grafo_e2e.py`
    pueda ejercitar el grafo sin depender de un cliente OCI mockeado con
    todos los métodos de storage, solo con los que `hitl.py` necesita.
    """
    cliente_storage_efectivo = cliente_storage or ClienteStorageOCI()
    grafo_compilado = construir_grafo(
        cliente_storage_efectivo,
        notificador_email,
        notificador_slack,
        repositorio_configuracion_alertas,
    )

    entrada = estado_inicial(documento_normalizado)

    medidor = MedidorLatencia()
    with medidor:
        estado_final = grafo_compilado.invoke(entrada)

    logger.info(
        "Grafo ejecutado para %s en %.3fs -> decisión=%s",
        documento_normalizado.documento_id,
        medidor.segundos_transcurridos,
        estado_final["decision_enrutamiento"].tipo.value,
    )

    if registrar_metricas:
        registrador = RegistradorMetricas(cliente_storage_efectivo)
        metadata = documento_normalizado.metadata
        datos_extraidos = estado_final.get("datos_extraidos")
        evento = registrador.construir_evento(
            documento_id=documento_normalizado.documento_id,
            hash_documento=documento_normalizado.hash_documento,
            clasificacion=estado_final["resultado_clasificacion"],
            score=estado_final["resultado_score"],
            decision=estado_final["decision_enrutamiento"],
            errores=estado_final.get("errores", []),
            latencia_total_segundos=medidor.segundos_transcurridos,
            paginas_totales=documento_normalizado.metadata.paginas_totales,
            paginas_via_ocr=documento_normalizado.metadata.paginas_via_ocr,
            proveedor_llm_usado=_proveedor_llm_usado_combinado(estado_final),
            tipo_archivo=metadata.tipo_archivo.value,
            nombre_archivo=metadata.nombre_archivo_original,
            canal_origen=metadata.canal_origen,
            resumen=datos_extraidos.resumen if datos_extraidos else None,
            notificaciones=estado_final.get("resultado_notificaciones") or {},
            detalle={
                "clasificacion": estado_final["resultado_clasificacion"].model_dump(mode="json"),
                "datos_extraidos": (
                    datos_extraidos.model_dump(mode="json") if datos_extraidos else None
                ),
            },
        )
        registrador.registrar_evento(evento)

    return estado_final
