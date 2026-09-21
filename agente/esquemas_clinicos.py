"""
agente.esquemas_clinicos

Modelos Pydantic que se pasan entre los nodos del grafo de agentes
(``agente/nodos/``), un nivel más adelante en el pipeline que
``ingesta.esquemas_ingesta``.

Mapeo aproximado nodo -> modelo que produce (ver
``docs/diagrama_arquitectura.md`` para el flujograma completo):

    Agente Clasificador   -> ResultadoClasificacion
    Agente Extractor      -> DatosExtraidos (usa Paciente/Medico/Diagnostico)
    Agente de Score        -> ResultadoScore   (reglas, no llama LLM)
    Enrutador               -> DecisionEnrutamiento

Estos modelos SÍ representan contenido clínico (a diferencia de
``ingesta.esquemas_ingesta``, que solo modela el documento como bytes/texto
crudo): todos los campos de identificación de paciente y médico son
``Optional`` a propósito, porque el Agente Extractor puede recibir
documentos incompletos o de baja calidad, y es tarea del Agente de Score
-- no de estos modelos -- decidir si esos vacíos son aceptables o disparan
auditoría humana.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from enum import Enum

from pydantic import BaseModel, Field


class TipoDocumentoClinico(str, Enum):
    """
    Categorías que puede asignar el Agente Clasificador.

    ``OTRO`` existe para que el clasificador nunca quede sin una opción
    válida que devolver (evita reintentos infinitos por falta de categoría
    aplicable) -- un documento clasificado como OTRO siempre baja la
    confianza y normalmente empuja a auditoría humana (ver
    ``agente/nodos/score_confianza.py``).
    """

    ORDEN_MEDICA = "ORDEN_MEDICA"
    RESULTADO_LABORATORIO = "RESULTADO_LABORATORIO"
    RECETA_MEDICA = "RECETA_MEDICA"
    EPICRISIS = "EPICRISIS"
    NOTA_ENFERMERIA = "NOTA_ENFERMERIA"
    CONSENTIMIENTO_INFORMADO = "CONSENTIMIENTO_INFORMADO"
    IMAGEN_DIAGNOSTICA = "IMAGEN_DIAGNOSTICA"
    REMISION = "REMISION"
    OTRO = "OTRO"


class NivelUrgencia(str, Enum):
    """
    Corresponde directamente a los 3 casos del dataset dorado del hackathon
    (``tests/dataset_dorado/casos_prueba.json``: rutina, urgencia,
    ambigüedad). El caso "ambigüedad" no es un nivel propio: es un
    ``RUTINA``/``URGENTE`` con baja confianza, que es justamente lo que
    ``ResultadoScore`` debe capturar para enviarlo a HITL.
    """

    RUTINA = "RUTINA"
    PRIORITARIO = "PRIORITARIO"
    URGENTE = "URGENTE"


class TipoDocumentoIdentidad(str, Enum):
    """Tipos de documento de identidad esperables en el contexto clínico local."""

    CC = "CC"  # Cédula de ciudadanía
    TI = "TI"  # Tarjeta de identidad (menores)
    RC = "RC"  # Registro civil (recién nacidos)
    CE = "CE"  # Cédula de extranjería
    PASAPORTE = "PASAPORTE"
    NO_INFORMADO = "NO_INFORMADO"


class TipoDecisionEnrutamiento(str, Enum):
    """Las tres salidas posibles del Enrutador (ver ``agente/nodos/enrutador.py``)."""

    AUTOMATICO = "AUTOMATICO"
    AUDITORIA_HUMANA = "AUDITORIA_HUMANA"
    ALERTA_URGENTE = "ALERTA_URGENTE"


class Paciente(BaseModel):
    """
    Identificación del paciente extraída del documento.

    Todos los campos son opcionales salvo el modelo en sí: un documento de
    baja calidad puede no traer número de documento legible, por ejemplo.
    Es responsabilidad de ``ResultadoScore.campos_criticos_completos``
    decidir si esa ausencia es aceptable para ese ``TipoDocumentoClinico``.
    """

    nombre_completo: str | None = None
    tipo_documento: TipoDocumentoIdentidad = TipoDocumentoIdentidad.NO_INFORMADO
    numero_documento: str | None = None
    fecha_nacimiento: date | None = None
    sexo: str | None = Field(default=None, examples=["F", "M"])
    numero_historia_clinica: str | None = None


class Medico(BaseModel):
    """Identificación del profesional de salud que firma/emite el documento."""

    nombre_completo: str | None = None
    numero_registro_medico: str | None = Field(
        default=None,
        description="Registro médico / RETHUS, según lo que traiga el documento fuente.",
    )
    especialidad: str | None = None


class Diagnostico(BaseModel):
    """Un diagnóstico individual dentro de ``DatosExtraidos.diagnosticos``."""

    descripcion: str = Field(..., min_length=1)
    codigo_cie10: str | None = Field(
        default=None, description="Código CIE-10, si el documento lo trae explícito."
    )
    es_principal: bool = Field(
        default=False, description="True si el documento lo marca como diagnóstico principal."
    )


class DatosExtraidos(BaseModel):
    """
    Salida del Agente Extractor (``agente/nodos/extractor.py``).

    La plantilla de extracción varía según ``tipo_documento`` (ver
    ``agente/prompts/prompt_extraccion.py``), pero el modelo de salida es
    uno solo: los campos que no apliquen o no se hayan podido extraer
    quedan vacíos y, si eran obligatorios para ese tipo de documento, se
    listan en ``campos_faltantes``.
    """

    paciente: Paciente
    medico: Medico | None = None
    diagnosticos: list[Diagnostico] = Field(default_factory=list)
    medicamentos: list[str] = Field(default_factory=list)
    fecha_documento: datetime | None = None
    campos_faltantes: list[str] = Field(
        default_factory=list,
        description=(
            "Nombres de campos esperados para este tipo_documento que el "
            "extractor no pudo llenar; insumo directo para "
            "agente/nodos/score_confianza.py."
        ),
    )
    observaciones: str | None = Field(
        default=None, description="Texto libre relevante que no encaja en ningún campo estructurado."
    )
    resumen: str | None = Field(
        default=None,
        description=(
            "Resumen breve (3-5 frases) del contenido del documento. Solo se solicita al "
            "LLM cuando el archivo de origen es PDF o IMAGEN (ver "
            "agente/prompts/prompt_extraccion.py); en TEXTO/JSON queda en None."
        ),
    )


class ResultadoClasificacion(BaseModel):
    """
    Salida del Agente Clasificador (``agente/nodos/clasificador.py``).

    ``intentos_realizados`` refleja la política de reintento del nodo:
    hasta 3 intentos si el LLM devuelve JSON inválido/no parseable (ver
    docstring de ese módulo), antes de escalar el error hacia el grafo.
    """

    tipo_documento: TipoDocumentoClinico
    nivel_urgencia: NivelUrgencia
    confianza: float = Field(..., ge=0.0, le=1.0)
    justificacion: str = Field(..., min_length=1)
    intentos_realizados: int = Field(default=1, ge=1, le=3)


class ResultadoScore(BaseModel):
    """
    Salida del Agente de Score (``agente/nodos/score_confianza.py``).

    A diferencia del Clasificador y el Extractor, este nodo NO llama a
    ningún LLM: combina por reglas la confianza del clasificador, la
    completitud de ``DatosExtraidos`` y el nivel de urgencia detectado,
    y compara contra ``CONFIDENCE_THRESHOLD`` (ver ``ci.yml``, default
    0.75) para decidir si el documento puede seguir el camino automático.
    """

    score_confianza_global: float = Field(..., ge=0.0, le=1.0)
    campos_criticos_completos: bool
    supera_umbral: bool = Field(
        description="score_confianza_global >= CONFIDENCE_THRESHOLD configurado en el entorno."
    )
    requiere_auditoria_humana: bool
    requiere_alerta_urgente: bool
    razones: list[str] = Field(
        default_factory=list,
        description="Explicación en lenguaje llano de por qué se activó (o no) cada bandera; se muestra en el panel HITL.",
    )


class DecisionEnrutamiento(BaseModel):
    """
    Salida final del grafo, producida por ``agente/nodos/enrutador.py``.

    Es el objeto que se persiste como evento de métricas
    (``metricas/registro.py``) y el que determina si el documento sigue el
    camino automático, se encola para auditoría humana
    (``agente/nodos/hitl.py``) o dispara una notificación urgente
    (``agente/nodos/alertas_urgentes.py``).
    """

    tipo: TipoDecisionEnrutamiento
    documento_id: str = Field(..., min_length=1)
    justificacion: str = Field(..., min_length=1)
    nivel_urgencia: NivelUrgencia
    score_confianza_global: float = Field(..., ge=0.0, le=1.0)
    decidido_en: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
