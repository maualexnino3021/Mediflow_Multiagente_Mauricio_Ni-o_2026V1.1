"""
agente.prompts.prompt_extraccion

Prompt usado por el Agente Extractor (`agente/nodos/extractor.py`).

A diferencia del prompt de clasificación, este SÍ varía según
`tipo_documento` (ver docstring de `agente.esquemas_clinicos.DatosExtraidos`):
la sección "campos esperados" cambia el énfasis de la plantilla, pero el
esquema de salida JSON es siempre el mismo `DatosExtraidos`, para que el
nodo pueda parsear con un único `model_validate_json()` sin importar el
tipo de documento.
"""

from __future__ import annotations

from agente.esquemas_clinicos import TipoDocumentoClinico

# Campos clínicamente relevantes a priorizar por tipo de documento. No son
# una lista exhaustiva ni obligatoria -- son una guía de énfasis para el
# LLM; los campos realmente obligatorios por tipo de documento los valida
# `agente/nodos/score_confianza.py`, no este prompt.
_CAMPOS_POR_TIPO: dict[TipoDocumentoClinico, str] = {
    TipoDocumentoClinico.ORDEN_MEDICA: (
        "paciente, médico ordenante, diagnósticos que motivan la orden, "
        "medicamentos/procedimientos ordenados, fecha de la orden."
    ),
    TipoDocumentoClinico.RESULTADO_LABORATORIO: (
        "paciente, médico solicitante (si aparece), fecha del resultado, "
        "observaciones con valores fuera de rango relevantes."
    ),
    TipoDocumentoClinico.RECETA_MEDICA: (
        "paciente, médico prescriptor y su registro médico, lista completa "
        "de medicamentos con dosis si están explícitas, fecha de emisión."
    ),
    TipoDocumentoClinico.EPICRISIS: (
        "paciente, médico responsable, diagnósticos (marcando el principal), "
        "medicamentos de egreso, fecha del documento."
    ),
    TipoDocumentoClinico.NOTA_ENFERMERIA: (
        "paciente, observaciones de enfermería relevantes, fecha/hora de la nota."
    ),
    TipoDocumentoClinico.CONSENTIMIENTO_INFORMADO: (
        "paciente, médico que informa, diagnóstico/procedimiento para el cual "
        "se consiente, fecha de firma."
    ),
    TipoDocumentoClinico.IMAGEN_DIAGNOSTICA: (
        "paciente, médico solicitante/radiólogo, hallazgos descritos como "
        "diagnósticos, fecha del estudio."
    ),
    TipoDocumentoClinico.REMISION: (
        "paciente, médico remitente, diagnósticos que motivan la remisión, "
        "especialidad/servicio de destino, fecha."
    ),
    TipoDocumentoClinico.OTRO: (
        "cualquier dato de paciente, médico, diagnóstico, medicamento o "
        "fecha que sea identificable en el documento."
    ),
}

PROMPT_SISTEMA_EXTRACCION = """\
Eres un asistente clínico experto en extracción estructurada de datos desde
documentos hospitalarios en Markdown. El documento fue clasificado como
tipo_documento="{tipo_documento}". Para este tipo de documento, presta
especial atención a: {campos_prioritarios}

Reglas estrictas:
- NUNCA inventes datos que no estén explícitamente en el documento. Si un
  campo no aparece, déjalo vacío (null, lista vacía, o string vacío según
  corresponda) y agrégalo a "campos_faltantes" usando el nombre del campo
  en snake_case (p. ej. "paciente.numero_documento").
- Fechas en formato ISO 8601 (YYYY-MM-DD o YYYY-MM-DDTHH:MM:SS). Si el
  documento trae una fecha ambigua o incompleta, no la incluyas y repórtala
  en "campos_faltantes".
- `tipo_documento` para el campo `tipo_documento` de `paciente` no aplica:
  usa exactamente el schema indicado abajo.
- `sexo` de paciente: usa "F" o "M" solo si el documento lo indica de forma
  explícita e inequívoca.{regla_resumen}

Responde EXCLUSIVAMENTE con un objeto JSON válido, sin texto adicional, sin
comentarios y sin bloques de código Markdown, con exactamente este schema:

{{
  "paciente": {{
    "nombre_completo": <string o null>,
    "tipo_documento": <"CC"|"TI"|"RC"|"CE"|"PASAPORTE"|"NO_INFORMADO">,
    "numero_documento": <string o null>,
    "fecha_nacimiento": <"YYYY-MM-DD" o null>,
    "sexo": <"F"|"M" o null>,
    "numero_historia_clinica": <string o null>
  }},
  "medico": {{
    "nombre_completo": <string o null>,
    "numero_registro_medico": <string o null>,
    "especialidad": <string o null>
  }} ó null si el documento no menciona ningún médico,
  "diagnosticos": [
    {{"descripcion": <string>, "codigo_cie10": <string o null>, "es_principal": <bool>}}
  ],
  "medicamentos": [<string>, ...],
  "fecha_documento": <"YYYY-MM-DDTHH:MM:SS" o null>,
  "campos_faltantes": [<string>, ...],
  "observaciones": <string o null>{campo_resumen}
}}
"""

# Solo se agrega cuando el archivo de origen es PDF o IMAGEN (ver
# `construir_prompt_extraccion(..., solicitar_resumen=True)` y
# `agente/nodos/extractor.py`): en TEXTO/JSON el prompt queda idéntico al
# original, sin costo extra de tokens.
_REGLA_RESUMEN = """
- `resumen`: redacta en español un resumen claro de 3 a 5 frases del documento
  completo (qué tipo de documento es, quién es el paciente, motivo/diagnóstico
  principal, indicaciones o medicamentos relevantes y, si aplica, la urgencia).
  Usa SOLO información presente en el documento; no inventes ni completes datos."""
_CAMPO_RESUMEN = """,
  "resumen": <string con el resumen del documento>"""

PROMPT_USUARIO_EXTRACCION = """\
Documento clínico (Markdown normalizado, ya clasificado como
"{tipo_documento}"):

---
{markdown_normalizado}
---

Devuelve solo el JSON de extracción, según el formato indicado.
"""


def construir_prompt_extraccion(
    markdown_normalizado: str,
    tipo_documento: TipoDocumentoClinico,
    solicitar_resumen: bool = False,
) -> tuple[str, str]:
    """
    Construye el par (prompt_sistema, prompt_usuario) para el Agente
    Extractor, adaptando los "campos prioritarios" según
    ``tipo_documento`` (salida del Agente Clasificador, ver
    ``agente/nodos/clasificador.py``).

    Si ``solicitar_resumen`` es True (archivos PDF/IMAGEN), el prompt exige
    además el campo ``resumen`` en el JSON de salida.
    """
    campos_prioritarios = _CAMPOS_POR_TIPO.get(
        tipo_documento, _CAMPOS_POR_TIPO[TipoDocumentoClinico.OTRO]
    )
    prompt_sistema = PROMPT_SISTEMA_EXTRACCION.format(
        tipo_documento=tipo_documento.value,
        campos_prioritarios=campos_prioritarios,
        regla_resumen=_REGLA_RESUMEN if solicitar_resumen else "",
        campo_resumen=_CAMPO_RESUMEN if solicitar_resumen else "",
    )
    prompt_usuario = PROMPT_USUARIO_EXTRACCION.format(
        tipo_documento=tipo_documento.value,
        markdown_normalizado=markdown_normalizado,
    )
    return prompt_sistema, prompt_usuario
