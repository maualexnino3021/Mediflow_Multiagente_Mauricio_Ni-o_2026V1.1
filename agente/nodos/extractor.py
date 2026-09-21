"""
agente.nodos.extractor

Segundo nodo del grafo que llama a un LLM (ver `docs/diagrama_arquitectura.md`):

    EstadoAgente.resultado_clasificacion -> nodo_extractor() -> {"datos_extraidos": ...}

Depende de `resultado_clasificacion` (debe correr después del Agente
Clasificador en el grafo, ver `agente/grafo.py`): la plantilla de
extracción varía según `tipo_documento` (ver
`agente/prompts/prompt_extraccion.py`).

Misma política de reintento que `clasificador.py` (hasta
MAX_INTENTOS_EXTRACCION intentos ante JSON inválido/no conforme al
schema), pero la degradación ante agotamiento de intentos es distinta:
aquí no hay una "extracción conservadora" razonable, así que se devuelve
un `DatosExtraidos` vacío con todos los campos relevantes listados en
`campos_faltantes` -- es tarea de `score_confianza.py` decidir que eso
amerita auditoría humana (con campos_criticos_completos=False).
"""

from __future__ import annotations

import json
import logging
from typing import Any

from pydantic import ValidationError

from agente.esquemas_clinicos import DatosExtraidos, Paciente, ResultadoClasificacion
from agente.estado import EstadoAgente
from agente.llm_provider import ErrorProveedorLLM, obtener_proveedor_llm
from agente.prompts import construir_prompt_extraccion
from ingesta.esquemas_ingesta import TipoArchivo

logger = logging.getLogger("mediflow.agente.nodos.extractor")

MAX_INTENTOS_EXTRACCION = 3

_CAMPOS_MINIMOS_ESPERADOS = [
    "paciente.nombre_completo",
    "paciente.numero_documento",
    "medico.nombre_completo",
    "diagnosticos",
    "fecha_documento",
]


def _extraer_json(texto: str) -> dict[str, Any]:
    """Igual que `clasificador._extraer_json`: tolera fences de Markdown."""
    texto = texto.strip()
    if texto.startswith("```"):
        texto = texto.strip("`")
        if texto.lower().startswith("json"):
            texto = texto[4:]
        texto = texto.strip()
    return json.loads(texto)


def _extraccion_vacia() -> DatosExtraidos:
    """
    Salida degradada cuando se agotan los reintentos: un `DatosExtraidos`
    sin datos de paciente y con todos los campos mínimos esperados
    marcados como faltantes, para que `score_confianza.py` lo detecte
    como incompleto y enrute a auditoría humana.
    """
    return DatosExtraidos(
        paciente=Paciente(),
        medico=None,
        diagnosticos=[],
        medicamentos=[],
        fecha_documento=None,
        campos_faltantes=list(_CAMPOS_MINIMOS_ESPERADOS),
        observaciones=(
            "No fue posible obtener una extracción válida del LLM tras "
            f"{MAX_INTENTOS_EXTRACCION} intentos."
        ),
    )


def nodo_extractor(estado: EstadoAgente) -> dict[str, Any]:
    """
    Nodo de LangGraph: extrae datos clínicos estructurados a partir de
    `estado["documento_normalizado"]` y `estado["resultado_clasificacion"]`,
    devolviendo `{"datos_extraidos": DatosExtraidos}`.
    """
    documento = estado["documento_normalizado"]
    clasificacion: ResultadoClasificacion | None = estado.get("resultado_clasificacion")
    if clasificacion is None:
        raise RuntimeError(
            "nodo_extractor requiere 'resultado_clasificacion' en el estado; "
            "verifica el orden de los edges en agente/grafo.py."
        )

    # El resumen solo se pide para PDF/IMAGEN (en TEXTO/JSON el usuario ya
    # tiene el contenido a la vista); va en la misma llamada de extracción,
    # sin un segundo request al LLM.
    solicitar_resumen = documento.metadata.tipo_archivo in (TipoArchivo.PDF, TipoArchivo.IMAGEN)
    prompt_sistema, prompt_usuario = construir_prompt_extraccion(
        documento.markdown_normalizado,
        clasificacion.tipo_documento,
        solicitar_resumen=solicitar_resumen,
    )
    proveedor = obtener_proveedor_llm()

    errores_intentos: list[str] = []
    for intento in range(1, MAX_INTENTOS_EXTRACCION + 1):
        try:
            texto_respuesta = proveedor.generar(prompt_sistema, prompt_usuario)
            nombre_proveedor_usado = getattr(proveedor, "nombre_usado", proveedor.nombre)
            datos = _extraer_json(texto_respuesta)
            resultado = DatosExtraidos.model_validate(datos)
            logger.info(
                "Documento %s: extracción completada (intento %s/%s, %s campos faltantes, proveedor=%s)",
                documento.documento_id,
                intento,
                MAX_INTENTOS_EXTRACCION,
                len(resultado.campos_faltantes),
                nombre_proveedor_usado,
            )
            return {
                "datos_extraidos": resultado,
                "proveedor_llm_extractor": nombre_proveedor_usado,
            }
        except (json.JSONDecodeError, ValidationError) as exc:
            mensaje = f"Intento {intento}/{MAX_INTENTOS_EXTRACCION}: JSON inválido ({exc})"
            logger.warning("Extractor: %s", mensaje)
            errores_intentos.append(mensaje)
        except ErrorProveedorLLM as exc:
            mensaje = f"Intento {intento}/{MAX_INTENTOS_EXTRACCION}: proveedor LLM falló ({exc})"
            logger.warning("Extractor: %s", mensaje)
            errores_intentos.append(mensaje)

    logger.error(
        "Documento %s: extractor agotó %s intentos, devolviendo extracción vacía.",
        documento.documento_id,
        MAX_INTENTOS_EXTRACCION,
    )
    errores_previos = list(estado.get("errores", []))
    errores_previos.extend(errores_intentos)
    return {
        "datos_extraidos": _extraccion_vacia(),
        "proveedor_llm_extractor": None,
        "errores": errores_previos,
    }
