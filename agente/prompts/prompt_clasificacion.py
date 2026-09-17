"""
agente.prompts.prompt_clasificacion

Prompt usado por el Agente Clasificador (`agente/nodos/clasificador.py`).

El prompt exige explícitamente salida JSON pura (sin fences de Markdown,
sin preámbulo) porque el nodo parsea la respuesta directo con
`json.loads()` y reintenta hasta 3 veces si falla el parseo (ver
docstring de `clasificador.py`).
"""

from __future__ import annotations

from agente.esquemas_clinicos import NivelUrgencia, TipoDocumentoClinico

PROMPT_SISTEMA_CLASIFICACION = """\
Eres un asistente clínico experto en triaje documental para un hospital.
Tu única tarea es clasificar un documento clínico en UNA categoría de tipo
de documento y UN nivel de urgencia, a partir de su contenido en Markdown.

Categorías válidas de tipo_documento (usa exactamente uno de estos valores):
{tipos_documento}

Niveles válidos de nivel_urgencia (usa exactamente uno de estos valores):
{niveles_urgencia}

Reglas:
- Si el documento no encaja claramente en ninguna categoría clínica, usa OTRO.
- URGENTE es solo para documentos que indiquen riesgo vital inminente,
  deterioro agudo, o requieran atención inmediata (p. ej. códigos de alerta,
  signos vitales críticos, diagnóstico de emergencia).
- PRIORITARIO es para documentos que requieren atención pronta pero no
  inmediata. RUTINA es el caso por defecto.
- `confianza` es un número entre 0.0 y 1.0 que refleja qué tan seguro estás
  de la clasificación, no la gravedad clínica.
- `justificacion` debe ser una o dos frases en español, concretas, citando
  evidencia textual del documento (sin inventar contenido que no esté).

Responde EXCLUSIVAMENTE con un objeto JSON válido, sin texto adicional,
sin comentarios y sin bloques de código Markdown (nada de ```), con
exactamente estas claves:

{{
  "tipo_documento": "<una de las categorías>",
  "nivel_urgencia": "<uno de los niveles>",
  "confianza": <float entre 0.0 y 1.0>,
  "justificacion": "<texto breve>"
}}
"""

PROMPT_USUARIO_CLASIFICACION = """\
Documento clínico a clasificar (Markdown normalizado):

---
{markdown_normalizado}
---

Devuelve solo el JSON de clasificación, según el formato indicado.
"""


def construir_prompt_clasificacion(markdown_normalizado: str) -> tuple[str, str]:
    """
    Construye el par (prompt_sistema, prompt_usuario) para el Agente
    Clasificador, interpolando las categorías válidas directamente desde
    los enums de `agente.esquemas_clinicos` -- así el prompt nunca queda
    desincronizado si se agrega/quita una categoría en el futuro.
    """
    tipos_documento = ", ".join(t.value for t in TipoDocumentoClinico)
    niveles_urgencia = ", ".join(n.value for n in NivelUrgencia)

    prompt_sistema = PROMPT_SISTEMA_CLASIFICACION.format(
        tipos_documento=tipos_documento,
        niveles_urgencia=niveles_urgencia,
    )
    prompt_usuario = PROMPT_USUARIO_CLASIFICACION.format(
        markdown_normalizado=markdown_normalizado
    )
    return prompt_sistema, prompt_usuario
