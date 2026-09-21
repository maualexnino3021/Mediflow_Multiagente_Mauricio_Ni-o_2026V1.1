"""
api.rutas_documentos

`POST /documentos`: punto de entrada único del pipeline completo.

    DocumentoRecibido (payload)
        -> ingesta.convertir_a_markdown()
        -> ingesta.normalizar_markdown()
        -> ingesta.calcular_hash() / ingesta.ya_procesado()
        -> [si no procesado] agente.ejecutar_grafo()
        -> RespuestaDocumento (síncrona)

Un mismo `documento_id` NO puede pisar a otro documento distinto: si el ID
ya está en uso (`/recibidos/{id}.json` existe) y el contenido es nuevo, el
documento se registra con un sufijo único (`{id}-XXXXXX`) y la respuesta lo
avisa en `aviso`. Antes, reutilizar el mismo ID (p. ej. el valor por defecto
del formulario) sobrescribía el respaldo recibido y podía pisar un item
pendiente de la cola de auditoría humana.

El endpoint es síncrono a propósito (no encola un job en background): el
volumen esperado en el hackathon es bajo y el equipo prioriza simplicidad
sobre throughput. Si el documento ya fue procesado antes (idempotencia por
hash del markdown normalizado, ver `ingesta/idempotencia.py`), el endpoint
devuelve la decisión ya registrada sin re-ejecutar el grafo ni volver a
gastar tokens de LLM.
"""

from __future__ import annotations

import logging
from typing import Annotated, Any, TypeVar
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, ValidationError

from agente import ejecutar_grafo
from agente.configuracion_alertas import RepositorioConfiguracionAlertas
from agente.esquemas_clinicos import DatosExtraidos, DecisionEnrutamiento, ResultadoClasificacion
from agente.nodos.alertas_urgentes import NotificadorUrgencias
from almacenamiento_oci.cliente_storage import ClienteStorageOCI
from almacenamiento_oci.rutas_bucket import RutasBucket
from ingesta import (
    calcular_hash,
    convertir_a_markdown,
    normalizar_markdown,
    ya_procesado,
)
from ingesta.esquemas_ingesta import DocumentoNormalizado, DocumentoRecibido

from .dependencias import (
    obtener_cliente_storage,
    obtener_notificador_email_urgencias,
    obtener_notificador_slack_urgencias,
    obtener_repositorio_configuracion_alertas,
)

logger = logging.getLogger("mediflow.api.rutas_documentos")

router = APIRouter(prefix="/documentos", tags=["documentos"])


class AlmacenamientoOCI(BaseModel):
    """
    Refleja el bloque `almacenamiento_oci` del ejemplo de respuesta del
    enunciado del hackathon (PDF, sección "Ejemplo de Respuesta (Salida
    Estructurada)"). `status_backup` es `"exito"` solo si el respaldo del
    markdown procesado en OCI Object Storage efectivamente se subió sin
    excepciones (ver `recibir_documento`); antes esta información se
    perdía en un simple log de warning si `subir_texto` fallaba.
    """

    bucket: str
    ruta_objeto: str
    status_backup: str  # "exito" | "fallo"


class RespuestaDocumento(BaseModel):
    """
    Respuesta de `POST /documentos`.

    `clasificacion` y `datos_extraidos` se agregaron para acercar la forma
    de esta respuesta al ejemplo del PDF del hackathon (antes solo se
    devolvía la decisión de enrutamiento, sin los datos extraídos ni la
    clasificación completa inline -- estaban disponibles solo indirectamente
    vía `/metricas` o la cola de HITL). Ambos quedan en `None` cuando
    `ya_procesado_previamente=True`: el reporte de métricas guardado no
    conserva el objeto completo de clasificación/extracción (solo campos
    agregados), así que no hay forma de reconstruirlos sin volver a correr
    el grafo -- lo que anularía el propósito de la idempotencia.
    """

    documento_id: str
    hash_documento: str
    ya_procesado_previamente: bool
    decision: DecisionEnrutamiento
    clasificacion: ResultadoClasificacion | None = None
    datos_extraidos: DatosExtraidos | None = None
    almacenamiento_oci: AlmacenamientoOCI | None = None
    tipo_archivo: str | None = None
    nombre_archivo_original: str | None = None
    resumen: str | None = Field(
        default=None,
        description="Resumen del documento; solo se genera para archivos PDF e IMAGEN.",
    )
    notificaciones: dict[str, str] = Field(
        default_factory=dict,
        description=(
            "Resultado real del envío por canal (email/slack) de la alerta urgente o del "
            "aviso de auditoría humana: enviado / omitido: sin destino configurado / "
            "solo log / fallo: <detalle>. Vacío si el documento no disparó ningún aviso."
        ),
    )
    aviso: str | None = Field(
        default=None, description="Aviso informativo (p. ej. el documento_id fue renombrado)."
    )


_M = TypeVar("_M", bound=BaseModel)


def _modelo_o_none(modelo: type[_M], datos: Any) -> _M | None:
    """Reconstruye `modelo` desde un dict guardado; None si no hay datos o ya no validan."""
    if not datos:
        return None
    try:
        return modelo.model_validate(datos)
    except ValidationError:
        return None


def _id_ya_usado(cliente_storage: ClienteStorageOCI, documento_id: str) -> bool:
    """True si ya existe un respaldo recibido bajo ese `documento_id` (otro documento lo usó)."""
    try:
        return cliente_storage.existe_objeto(RutasBucket.recibido(documento_id))
    except Exception:  # pragma: no cover - depende de infraestructura OCI real
        return False


def _respaldar_recibido(cliente_storage: ClienteStorageOCI, documento: DocumentoRecibido) -> None:
    try:
        cliente_storage.subir_json(
            RutasBucket.recibido(documento.documento_id),
            documento.model_dump(mode="json"),
        )
    except Exception as exc:  # pragma: no cover - depende de infraestructura OCI real
        logger.warning("No se pudo respaldar el documento recibido en OCI: %s", exc)


def _recuperar_decision_previa(
    cliente_storage: ClienteStorageOCI, hash_documento: str
) -> DecisionEnrutamiento:
    """
    Reconstruye la `DecisionEnrutamiento` de un documento ya procesado a
    partir de su reporte de métricas (`/metricas/{hash}.json`), que es la
    misma fuente de verdad que usa `ingesta.idempotencia.ya_procesado()`.
    """
    return _decision_desde_evento(_cargar_evento_previo(cliente_storage, hash_documento))


def _cargar_evento_previo(cliente_storage: ClienteStorageOCI, hash_documento: str) -> dict[str, Any]:
    return cliente_storage.descargar_json(RutasBucket.metricas(hash_documento))


def _decision_desde_evento(datos: dict[str, Any]) -> DecisionEnrutamiento:
    return DecisionEnrutamiento(
        tipo=datos["tipo_decision"],
        documento_id=datos["documento_id"],
        justificacion="Documento ya procesado previamente; decisión recuperada de métricas.",
        nivel_urgencia=datos["nivel_urgencia"],
        score_confianza_global=datos["score_confianza_global"],
    )


@router.post("", response_model=RespuestaDocumento, status_code=status.HTTP_200_OK)
def recibir_documento(
    documento: DocumentoRecibido,
    cliente_storage: Annotated[ClienteStorageOCI, Depends(obtener_cliente_storage)],
    notificador_email: Annotated[NotificadorUrgencias, Depends(obtener_notificador_email_urgencias)],
    notificador_slack: Annotated[NotificadorUrgencias, Depends(obtener_notificador_slack_urgencias)],
    repositorio_configuracion_alertas: Annotated[
        RepositorioConfiguracionAlertas, Depends(obtener_repositorio_configuracion_alertas)
    ],
) -> RespuestaDocumento:
    """
    Recibe un `DocumentoRecibido`, lo hace pasar por ingesta y, si aplica,
    por el grafo de agentes completo.
    """
    if not documento.tiene_contenido():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"El documento {documento.documento_id} no trae texto ni contenido_base64.",
        )

    # Si el ID ya lo usó otro documento NO se sobrescribe su respaldo: el
    # respaldo de este se difiere hasta saber si es un duplicado exacto (no
    # hace falta guardarlo) o contenido nuevo (se guarda con ID único).
    id_en_uso = _id_ya_usado(cliente_storage, documento.documento_id)
    if not id_en_uso:
        _respaldar_recibido(cliente_storage, documento)

    try:
        documento_convertido = convertir_a_markdown(documento)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Fallo al convertir el documento a Markdown: {exc}",
        ) from exc

    markdown_normalizado = normalizar_markdown(documento_convertido)
    hash_documento = calcular_hash(markdown_normalizado)

    if not documento.forzar_reprocesamiento and ya_procesado(
        hash_documento, verificador=cliente_storage
    ):
        logger.info(
            "Documento %s (hash=%s) ya procesado previamente, se omite el grafo.",
            documento.documento_id,
            hash_documento[:12],
        )
        evento_previo = _cargar_evento_previo(cliente_storage, hash_documento)
        detalle = evento_previo.get("detalle") or {}
        return RespuestaDocumento(
            documento_id=documento.documento_id,
            hash_documento=hash_documento,
            ya_procesado_previamente=True,
            decision=_decision_desde_evento(evento_previo),
            # Los eventos guardados desde esta versión conservan el detalle
            # completo; los anteriores solo traen campos agregados (None).
            clasificacion=_modelo_o_none(ResultadoClasificacion, detalle.get("clasificacion")),
            datos_extraidos=_modelo_o_none(DatosExtraidos, detalle.get("datos_extraidos")),
            tipo_archivo=evento_previo.get("tipo_archivo") or documento.tipo_archivo.value,
            nombre_archivo_original=evento_previo.get("nombre_archivo"),
            resumen=evento_previo.get("resumen"),
            notificaciones=evento_previo.get("notificaciones") or {},
        )

    aviso: str | None = None
    if id_en_uso:
        id_original = documento.documento_id
        documento = documento.model_copy(
            update={"documento_id": f"{id_original}-{uuid4().hex[:6].upper()}"}
        )
        aviso = (
            f"El ID '{id_original}' ya estaba en uso por otro documento; este se "
            f"registró como '{documento.documento_id}' para no sobrescribirlo."
        )
        logger.warning(aviso)
        _respaldar_recibido(cliente_storage, documento)

    documento_normalizado = DocumentoNormalizado(
        documento_id=documento.documento_id,
        markdown_normalizado=markdown_normalizado,
        metadata=documento_convertido.metadata.model_copy(
            update={"documento_id": documento.documento_id}
        ),
        hash_documento=hash_documento,
    )

    try:
        cliente_storage.subir_texto(
            RutasBucket.procesado(hash_documento), markdown_normalizado
        )
        status_backup = "exito"
    except Exception as exc:  # pragma: no cover - depende de infraestructura OCI real
        logger.warning("No se pudo respaldar el markdown procesado en OCI: %s", exc)
        status_backup = "fallo"

    try:
        estado_final = ejecutar_grafo(
            documento_normalizado,
            cliente_storage=cliente_storage,
            notificador_email=notificador_email,
            notificador_slack=notificador_slack,
            repositorio_configuracion_alertas=repositorio_configuracion_alertas,
        )
    except Exception as exc:
        logger.exception("El grafo de agentes falló para %s", documento.documento_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"El grafo de agentes falló: {exc}",
        ) from exc

    datos_extraidos = estado_final.get("datos_extraidos")
    return RespuestaDocumento(
        documento_id=documento.documento_id,
        hash_documento=hash_documento,
        ya_procesado_previamente=False,
        decision=estado_final["decision_enrutamiento"],
        clasificacion=estado_final.get("resultado_clasificacion"),
        datos_extraidos=datos_extraidos,
        almacenamiento_oci=AlmacenamientoOCI(
            bucket=cliente_storage.bucket_name,
            ruta_objeto=RutasBucket.procesado(hash_documento),
            status_backup=status_backup,
        ),
        tipo_archivo=documento.tipo_archivo.value,
        nombre_archivo_original=documento.nombre_archivo_original,
        resumen=datos_extraidos.resumen if datos_extraidos else None,
        notificaciones=estado_final.get("resultado_notificaciones") or {},
        aviso=aviso,
    )
