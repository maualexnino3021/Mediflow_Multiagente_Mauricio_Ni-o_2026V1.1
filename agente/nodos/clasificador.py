"""
agente.nodos.clasificador

Primer nodo del grafo que llama a un LLM (ver `docs/diagrama_arquitectura.md`):

    EstadoAgente.documento_normalizado -> nodo_clasificador() -> {"resultado_clasificacion": ...}

Usa `agente/prompts/prompt_clasificacion.py` para construir el prompt y
`agente/llm_provider.py` para llamar al proveedor LLM configurado
(OpenAI con fallback a Gemini por defecto, ver `LLM_PROVIDER` en
`agente/llm_provider.py` -- este docstring antes decía incorrectamente
"Gemini con fallback a Cohere o Cohere directo", omitiendo el default
real de OpenAI).

Política de reintento: hasta 3 intentos si el LLM devuelve algo que no es
JSON válido según `ResultadoClasificacion` (ya sea JSON malformado o JSON
válido que no cumple el schema/las restricciones de Pydantic, p. ej.
`confianza` fuera de [0, 1]). Cada reintento reenvía el mismo prompt sin
modificación -- la temperatura 0 del proveedor y la naturaleza determinista
del prompt hacen que la mayoría de los fallos sean transitorios (truncado,
ruido de formato) y no requieran variar el prompt entre intentos.

Si se agotan los 3 intentos, el nodo NO lanza excepción: degrada a una
clasificación conservadora (`OTRO` / `PRIORITARIO`, confianza 0.0), deja
constancia en `errores` del estado, y dejar que
`agente/nodos/score_confianza.py` la empuje a auditoría humana en vez de
abortar el pipeline completo por un fallo de formato del LLM.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from pydantic import ValidationError

from agente.esquemas_clinicos import (
    NivelUrgencia,
    ResultadoClasificacion,
    TipoDocumentoClinico,
)
from agente.estado import EstadoAgente
from agente.llm_provider import ErrorProveedorLLM, obtener_proveedor_llm
from agente.prompts import construir_prompt_clasificacion

logger = logging.getLogger("mediflow.agente.nodos.clasificador")

MAX_INTENTOS_CLASIFICACION = 3


def _extraer_json(texto: str) -> dict[str, Any]:
    """
    Parsea `texto` como JSON, tolerando que el LLM lo haya envuelto en un
    bloque de código Markdown (```json ... ```) a pesar de que el prompt
    lo prohíbe explícitamente -- es un fallo de formato común y barato de
    tolerar antes de contarlo como intento fallido.
    """
    texto = texto.strip()
    if texto.startswith("```"):
        texto = texto.strip("`")
        if texto.lower().startswith("json"):
            texto = texto[4:]
        texto = texto.strip()
    return json.loads(texto)


def _clasificacion_degradada(intentos_realizados: int) -> ResultadoClasificacion:
    """
    Clasificación conservadora usada cuando se agotan los reintentos: no
    se asume RUTINA (podría enmascarar un documento realmente urgente),
    se marca como OTRO/PRIORITARIO con confianza 0.0 para forzar
    auditoría humana en `score_confianza.py`.
    """
    return ResultadoClasificacion(
        tipo_documento=TipoDocumentoClinico.OTRO,
        nivel_urgencia=NivelUrgencia.PRIORITARIO,
        confianza=0.0,
        justificacion=(
            "No fue posible obtener una clasificación válida del LLM tras "
            f"{intentos_realizados} intentos; se asigna clasificación "
            "conservadora para forzar auditoría humana."
        ),
        intentos_realizados=intentos_realizados,
    )


def nodo_clasificador(estado: EstadoAgente) -> dict[str, Any]:
    """
    Nodo de LangGraph: clasifica `estado["documento_normalizado"]` y
    devuelve `{"resultado_clasificacion": ResultadoClasificacion}`.

    Sigue el patrón estándar de LangGraph de devolver solo la(s) clave(s)
    que este nodo modifica, nunca el `EstadoAgente` completo.
    """
    documento = estado["documento_normalizado"]
    prompt_sistema, prompt_usuario = construir_prompt_clasificacion(
        documento.markdown_normalizado
    )
    proveedor = obtener_proveedor_llm()

    errores_intentos: list[str] = []
    for intento in range(1, MAX_INTENTOS_CLASIFICACION + 1):
        try:
            texto_respuesta = proveedor.generar(prompt_sistema, prompt_usuario)
            # `nombre_usado` refleja qué proveedor concreto respondió si
            # `proveedor` es un ProveedorConFallback (puede diferir de
            # `proveedor.nombre`, que es el nombre compuesto); para un
            # proveedor simple (o un doble de test) cae en `.nombre`.
            nombre_proveedor_usado = getattr(proveedor, "nombre_usado", proveedor.nombre)
            datos = _extraer_json(texto_respuesta)
            resultado = ResultadoClasificacion.model_validate(
                {**datos, "intentos_realizados": intento}
            )
            logger.info(
                "Documento %s clasificado como %s/%s (confianza=%.2f, intento %s/%s, proveedor=%s)",
                documento.documento_id,
                resultado.tipo_documento.value,
                resultado.nivel_urgencia.value,
                resultado.confianza,
                intento,
                MAX_INTENTOS_CLASIFICACION,
                nombre_proveedor_usado,
            )
            return {
                "resultado_clasificacion": resultado,
                "proveedor_llm_clasificador": nombre_proveedor_usado,
            }
        except (json.JSONDecodeError, ValidationError) as exc:
            mensaje = f"Intento {intento}/{MAX_INTENTOS_CLASIFICACION}: JSON inválido ({exc})"
            logger.warning("Clasificador: %s", mensaje)
            errores_intentos.append(mensaje)
        except ErrorProveedorLLM as exc:
            mensaje = f"Intento {intento}/{MAX_INTENTOS_CLASIFICACION}: proveedor LLM falló ({exc})"
            logger.warning("Clasificador: %s", mensaje)
            errores_intentos.append(mensaje)

    logger.error(
        "Documento %s: clasificador agotó %s intentos, degradando a clasificación conservadora.",
        documento.documento_id,
        MAX_INTENTOS_CLASIFICACION,
    )
    errores_previos = list(estado.get("errores", []))
    errores_previos.extend(errores_intentos)
    return {
        "resultado_clasificacion": _clasificacion_degradada(MAX_INTENTOS_CLASIFICACION),
        "proveedor_llm_clasificador": None,
        "errores": errores_previos,
    }
