"""
agente.nodos.score_confianza

Tercer nodo del grafo, y el único que NO llama a ningún LLM (ver
`agente/esquemas_clinicos.ResultadoScore`):

    EstadoAgente.resultado_clasificacion
    EstadoAgente.datos_extraidos          -> nodo_score_confianza() -> {"resultado_score": ...}

Combina por reglas:
  1. La confianza reportada por el Agente Clasificador.
  2. La completitud de `DatosExtraidos` (campos_faltantes vs. campos
     críticos esperados para ese `tipo_documento`).
  3. El nivel de urgencia detectado (URGENTE siempre exige más
     completitud/confianza para ir por el camino automático).

Compara el score combinado contra `CONFIDENCE_THRESHOLD` (env var, ver
`ci.yml`, default 0.75) para decidir `supera_umbral`.
"""

from __future__ import annotations

import os
from typing import Any

from agente.esquemas_clinicos import (
    DatosExtraidos,
    NivelUrgencia,
    ResultadoClasificacion,
    ResultadoScore,
    TipoDocumentoClinico,
)
from agente.estado import EstadoAgente

CONFIDENCE_THRESHOLD = float(os.getenv("CONFIDENCE_THRESHOLD", "0.75"))

# Campos críticos por tipo de documento (subconjunto de los campos que
# agente/prompts/prompt_extraccion.py pide priorizar): si alguno de estos
# aparece en `campos_faltantes`, `campos_criticos_completos` es False.
_CAMPOS_CRITICOS_POR_TIPO: dict[TipoDocumentoClinico, list[str]] = {
    TipoDocumentoClinico.ORDEN_MEDICA: [
        "paciente.numero_documento",
        "medico.nombre_completo",
    ],
    TipoDocumentoClinico.RESULTADO_LABORATORIO: ["paciente.numero_documento"],
    TipoDocumentoClinico.RECETA_MEDICA: [
        "paciente.numero_documento",
        "medico.numero_registro_medico",
    ],
    TipoDocumentoClinico.EPICRISIS: [
        "paciente.numero_documento",
        "medico.nombre_completo",
    ],
    TipoDocumentoClinico.NOTA_ENFERMERIA: ["paciente.numero_documento"],
    TipoDocumentoClinico.CONSENTIMIENTO_INFORMADO: [
        "paciente.numero_documento",
        "medico.nombre_completo",
    ],
    TipoDocumentoClinico.IMAGEN_DIAGNOSTICA: ["paciente.numero_documento"],
    TipoDocumentoClinico.REMISION: [
        "paciente.numero_documento",
        "medico.nombre_completo",
    ],
    TipoDocumentoClinico.OTRO: [],
}

# Peso relativo de cada componente en el score combinado.
_PESO_CONFIANZA_CLASIFICACION = 0.5
_PESO_COMPLETITUD_EXTRACCION = 0.5


def _calcular_completitud(
    datos_extraidos: DatosExtraidos, campos_criticos: list[str]
) -> tuple[float, bool]:
    """
    Devuelve (fraccion_completitud, campos_criticos_completos).

    `fraccion_completitud` es 1.0 si no faltó ningún campo esperado en
    absoluto (no solo críticos), penalizando linealmente por cada campo en
    `campos_faltantes`. `campos_criticos_completos` es estrictamente sobre
    los campos críticos del tipo de documento.
    """
    campos_criticos_completos = not any(
        c in datos_extraidos.campos_faltantes for c in campos_criticos
    )

    total_campos_relevantes = max(len(campos_criticos), 1) + 3  # + diagnósticos/fecha/medicamentos
    penalizacion = len(datos_extraidos.campos_faltantes)
    fraccion = max(0.0, 1.0 - (penalizacion / total_campos_relevantes))
    return fraccion, campos_criticos_completos


def _razones(
    clasificacion: ResultadoClasificacion,
    campos_criticos_completos: bool,
    score_global: float,
    supera_umbral: bool,
) -> list[str]:
    razones: list[str] = [
        f"Confianza del clasificador: {clasificacion.confianza:.2f}.",
        f"Completitud de campos críticos: {'sí' if campos_criticos_completos else 'no'}.",
        f"Score de confianza global: {score_global:.2f} (umbral configurado: {CONFIDENCE_THRESHOLD:.2f}).",
    ]
    if not supera_umbral:
        razones.append("El score global no alcanza el umbral configurado.")
    if clasificacion.nivel_urgencia == NivelUrgencia.URGENTE:
        razones.append("Nivel de urgencia URGENTE: se exige mayor completitud/confianza.")
    return razones


def nodo_score_confianza(estado: EstadoAgente) -> dict[str, Any]:
    """
    Nodo de LangGraph: calcula `ResultadoScore` combinando
    `resultado_clasificacion` y `datos_extraidos` por reglas (sin LLM).
    """
    clasificacion: ResultadoClasificacion | None = estado.get("resultado_clasificacion")
    datos_extraidos: DatosExtraidos | None = estado.get("datos_extraidos")
    if clasificacion is None or datos_extraidos is None:
        raise RuntimeError(
            "nodo_score_confianza requiere 'resultado_clasificacion' y "
            "'datos_extraidos' en el estado; verifica el orden de los "
            "edges en agente/grafo.py."
        )

    campos_criticos = _CAMPOS_CRITICOS_POR_TIPO.get(clasificacion.tipo_documento, [])
    fraccion_completitud, campos_criticos_completos = _calcular_completitud(
        datos_extraidos, campos_criticos
    )

    score_global = round(
        clasificacion.confianza * _PESO_CONFIANZA_CLASIFICACION
        + fraccion_completitud * _PESO_COMPLETITUD_EXTRACCION,
        4,
    )

    # URGENTE exige un umbral más estricto: preferimos falsos positivos de
    # auditoría humana en casos urgentes que falsos negativos automáticos.
    umbral_efectivo = CONFIDENCE_THRESHOLD
    if clasificacion.nivel_urgencia == NivelUrgencia.URGENTE:
        umbral_efectivo = min(1.0, CONFIDENCE_THRESHOLD + 0.15)

    supera_umbral = score_global >= umbral_efectivo and campos_criticos_completos

    requiere_alerta_urgente = clasificacion.nivel_urgencia == NivelUrgencia.URGENTE
    requiere_auditoria_humana = (not supera_umbral) or not campos_criticos_completos

    resultado = ResultadoScore(
        score_confianza_global=score_global,
        campos_criticos_completos=campos_criticos_completos,
        supera_umbral=supera_umbral,
        requiere_auditoria_humana=requiere_auditoria_humana,
        requiere_alerta_urgente=requiere_alerta_urgente,
        razones=_razones(clasificacion, campos_criticos_completos, score_global, supera_umbral),
    )
    return {"resultado_score": resultado}
