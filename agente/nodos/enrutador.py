"""
agente.nodos.enrutador

Último nodo del grafo (ver `docs/diagrama_arquitectura.md`): convierte
`resultado_score` + `resultado_clasificacion` en la `DecisionEnrutamiento`
final que se persiste como evento de métricas
(`metricas/registro.RegistradorMetricas`, invocado desde
`agente/grafo.ejecutar_grafo`, no desde este nodo).

Prioridad de las tres salidas posibles (ver
`agente.esquemas_clinicos.TipoDecisionEnrutamiento`):

    1. ALERTA_URGENTE     si `resultado_score.requiere_alerta_urgente`
    2. AUDITORIA_HUMANA   si `resultado_score.requiere_auditoria_humana`
    3. AUTOMATICO         en cualquier otro caso

ALERTA_URGENTE tiene prioridad sobre AUDITORIA_HUMANA porque un documento
urgente con datos incompletos sigue siendo, ante todo, urgente: el
enrutador no debe "ocultar" la urgencia detrás de una cola de revisión
diferida -- ambas ramas ya corrieron en paralelo lógico antes de llegar
aquí (ver edges condicionales en `agente/grafo.py`), este nodo solo decide
qué se registra como la decisión canónica del documento.
"""

from __future__ import annotations

from typing import Any

from agente.esquemas_clinicos import DecisionEnrutamiento, TipoDecisionEnrutamiento
from agente.estado import EstadoAgente


def nodo_enrutador(estado: EstadoAgente) -> dict[str, Any]:
    """
    Nodo de LangGraph: produce `{"decision_enrutamiento": DecisionEnrutamiento}`,
    la salida final del grafo.
    """
    documento = estado["documento_normalizado"]
    clasificacion = estado.get("resultado_clasificacion")
    score = estado.get("resultado_score")

    if clasificacion is None or score is None:
        raise RuntimeError(
            "nodo_enrutador requiere 'resultado_clasificacion' y "
            "'resultado_score' en el estado; verifica los edges en "
            "agente/grafo.py."
        )

    if score.requiere_alerta_urgente:
        tipo = TipoDecisionEnrutamiento.ALERTA_URGENTE
        justificacion = (
            "Documento clasificado con nivel de urgencia URGENTE: se "
            "disparó notificación urgente y el documento queda enrutado "
            "para atención inmediata."
        )
    elif score.requiere_auditoria_humana:
        tipo = TipoDecisionEnrutamiento.AUDITORIA_HUMANA
        justificacion = (
            "El score de confianza global o la completitud de campos "
            "críticos no superan el umbral configurado: se encoló para "
            "revisión humana. " + " ".join(score.razones)
        )
    else:
        tipo = TipoDecisionEnrutamiento.AUTOMATICO
        justificacion = (
            "Score de confianza global y completitud de campos críticos "
            "superan el umbral configurado: el documento sigue el camino "
            "automático sin intervención humana."
        )

    decision = DecisionEnrutamiento(
        tipo=tipo,
        documento_id=documento.documento_id,
        justificacion=justificacion,
        nivel_urgencia=clasificacion.nivel_urgencia,
        score_confianza_global=score.score_confianza_global,
    )
    return {"decision_enrutamiento": decision}
