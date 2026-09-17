"""
api.rutas_documentos

`POST /documentos`: punto de entrada único del pipeline completo.

    DocumentoRecibido (payload)
        -> ingesta.convertir_a_markdown()
        -> ingesta.normalizar_markdown()
        -> ingesta.calcular_hash() / ingesta.ya_procesado()
        -> [si no procesado] agente.ejecutar_grafo()
        -> RespuestaDocumento (síncrona)

El endpoint es síncrono a propósito (no encola un job en background): el
volumen esperado en el hackathon es bajo y el equipo prioriza simplicidad
sobre throughput. Si el documento ya fue procesado antes (idempotencia por
hash del markdown normalizado, ver `ingesta/idempotencia.py`), el endpoint
devuelve la decisión ya registrada sin re-ejecutar el grafo ni volver a
gastar tokens de LLM.
"""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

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


def _recuperar_decision_previa(
    cliente_storage: ClienteStorageOCI, hash_documento: str
) -> DecisionEnrutamiento:
    """
    Reconstruye la `DecisionEnrutamiento` de un documento ya procesado a
    partir de su reporte de métricas (`/metricas/{hash}.json`), que es la
    misma fuente de verdad que usa `ingesta.idempotencia.ya_procesado()`.
    """
    datos = cliente_storage.descargar_json(RutasBucket.metricas(hash_documento))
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

    try:
        cliente_storage.subir_json(
            RutasBucket.recibido(documento.documento_id),
            documento.model_dump(mode="json"),
        )
    except Exception as exc:  # pragma: no cover - depende de infraestructura OCI real
        logger.warning("No se pudo respaldar el documento recibido en OCI: %s", exc)

    try:
        documento_convertido = convertir_a_markdown(documento)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Fallo al convertir el documento a Markdown: {exc}",
        ) from exc

    markdown_normalizado = normalizar_markdown(documento_convertido)
    hash_documento = calcular_hash(markdown_normalizado)

    if ya_procesado(hash_documento, verificador=cliente_storage):
        logger.info(
            "Documento %s (hash=%s) ya procesado previamente, se omite el grafo.",
            documento.documento_id,
            hash_documento[:12],
        )
        decision_previa = _recuperar_decision_previa(cliente_storage, hash_documento)
        return RespuestaDocumento(
            documento_id=documento.documento_id,
            hash_documento=hash_documento,
            ya_procesado_previamente=True,
            decision=decision_previa,
        )

    documento_normalizado = DocumentoNormalizado(
        documento_id=documento.documento_id,
        markdown_normalizado=markdown_normalizado,
        metadata=documento_convertido.metadata,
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

    return RespuestaDocumento(
        documento_id=documento.documento_id,
        hash_documento=hash_documento,
        ya_procesado_previamente=False,
        decision=estado_final["decision_enrutamiento"],
        clasificacion=estado_final.get("resultado_clasificacion"),
        datos_extraidos=estado_final.get("datos_extraidos"),
        almacenamiento_oci=AlmacenamientoOCI(
            bucket=cliente_storage.bucket_name,
            ruta_objeto=RutasBucket.procesado(hash_documento),
            status_backup=status_backup,
        ),
    )
