"""
agente.nodos.hitl

Nodo condicional del grafo (rama "Auditoría Humana", ver
`docs/diagrama_arquitectura.md`): se ejecuta cuando
`estado["resultado_score"].requiere_auditoria_humana` es True.

Encola el documento para revisión humana subiendo un item a
`/auditoria_humana/{documento_id}.json` en OCI (ver
`almacenamiento_oci/rutas_bucket.RutasBucket.auditoria_humana`) con todo el contexto que
un auditor necesita para decidir sin releer el documento crudo: la
clasificación, los datos extraídos y las razones del score.

Este nodo NO decide el resultado de la auditoría (eso es un proceso
humano fuera del grafo, ver `frontend/panel_hitl.py`, que lee y resuelve
estos items); solo dejar la cola lista y AVISAR a los destinos de alerta
configurados (email + Slack, los mismos de la alerta urgente) para que el
auditor humano se entere de inmediato, tal como pide el enunciado del
hackathon ("alertando de inmediato a un auditor humano"). Si el documento ya
disparó la alerta urgente (`notificacion_urgente_enviada`), NO se envía un
segundo aviso por los mismos canales: ese mensaje ya llegó a las mismas
personas. El propio `EstadoAgente` sigue su
curso hacia `agente/nodos/enrutador.py`, que es quien registra la
decisión `AUDITORIA_HUMANA` con la que el documento queda enrutado.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Protocol, runtime_checkable

from agente.configuracion_alertas import RepositorioConfiguracionAlertas
from agente.estado import EstadoAgente
from agente.nodos.alertas_urgentes import (
    PREFIJO_AUDITORIA,
    RESULTADO_ENVIADO,
    NotificadorConsola,
    NotificadorUrgencias,
    despachar_notificaciones,
    detalles_documento,
)
from almacenamiento_oci.rutas_bucket import RutasBucket

logger = logging.getLogger("mediflow.agente.nodos.hitl")


@runtime_checkable
class ClienteStorageHITL(Protocol):
    """Subconjunto de `ClienteStorageOCI` que necesita este nodo."""

    def subir_json(self, ruta: str, datos: dict[str, Any]) -> None: ...


def _construir_item_cola(estado: EstadoAgente) -> dict[str, Any]:
    documento = estado["documento_normalizado"]
    clasificacion = estado.get("resultado_clasificacion")
    datos_extraidos = estado.get("datos_extraidos")
    score = estado.get("resultado_score")

    return {
        "documento_id": documento.documento_id,
        "hash_documento": documento.hash_documento,
        "markdown_normalizado": documento.markdown_normalizado,
        "clasificacion": clasificacion.model_dump(mode="json") if clasificacion else None,
        "datos_extraidos": datos_extraidos.model_dump(mode="json") if datos_extraidos else None,
        "score": score.model_dump(mode="json") if score else None,
        "estado_revision": "PENDIENTE",
        "encolado_en": datetime.now(timezone.utc).isoformat(),
    }


def _construir_mensaje_auditoria(estado: EstadoAgente) -> str:
    documento = estado["documento_normalizado"]
    clasificacion = estado.get("resultado_clasificacion")
    score = estado.get("resultado_score")
    tipo = clasificacion.tipo_documento.value if clasificacion else "DESCONOCIDO"
    urgencia = clasificacion.nivel_urgencia.value if clasificacion else "DESCONOCIDA"
    motivo = " ".join(score.razones) if score else "confianza o completitud insuficiente."
    return (
        f"{PREFIJO_AUDITORIA} el documento {documento.documento_id} ({tipo}, urgencia "
        f"{urgencia}) quedó pendiente de revisión humana. Motivo: {motivo}"
        f"{detalles_documento(estado)}"
    )


def construir_nodo_hitl(
    cliente_storage: ClienteStorageHITL,
    repositorio_configuracion: RepositorioConfiguracionAlertas | None = None,
    notificador_email: NotificadorUrgencias | None = None,
    notificador_slack: NotificadorUrgencias | None = None,
):
    """
    Factory que cierra sobre `cliente_storage` (inyectado desde
    `api/dependencias.py` al construir el grafo, ver `agente/grafo.py`) y
    devuelve la función de nodo que LangGraph invoca.

    Si se inyecta `repositorio_configuracion`, el nodo además avisa por
    email/Slack (mismos destinos y notificadores que la alerta urgente) de
    que hay un documento esperando auditoría. Sin él (p. ej. en tests que
    solo verifican la cola), el nodo se comporta exactamente como antes.

    Se usa una factory en vez de una función de módulo con import directo
    del cliente OCI para mantener el mismo patrón de inyección de
    dependencias que el resto del proyecto (ver `metricas/registro.py`,
    `ingesta/idempotencia.py`) y permitir mockear en
    `tests/test_grafo_e2e.py`.
    """

    notificador_email_efectivo = notificador_email or NotificadorConsola()
    notificador_slack_efectivo = notificador_slack or NotificadorConsola()

    def nodo_hitl(estado: EstadoAgente) -> dict[str, Any]:
        documento = estado["documento_normalizado"]
        item = _construir_item_cola(estado)
        ruta = RutasBucket.auditoria_humana(documento.documento_id)
        cliente_storage.subir_json(ruta, item)
        logger.info(
            "Documento %s encolado para auditoría humana (%s).",
            documento.documento_id,
            ruta,
        )

        # Este nodo no modifica el resultado de enrutamiento
        # (`enrutador.py` ya sabe encaminar a AUDITORIA_HUMANA por
        # `resultado_score.requiere_auditoria_humana`); solo agrega, si
        # aplica, el resultado del aviso a los destinos de alerta.
        if repositorio_configuracion is None or estado.get("notificacion_urgente_enviada"):
            return {}

        resultados, errores_canales = despachar_notificaciones(
            documento.documento_id,
            _construir_mensaje_auditoria(estado),
            repositorio_configuracion.obtener(),
            notificador_email_efectivo,
            notificador_slack_efectivo,
        )
        salida: dict[str, Any] = {"resultado_notificaciones": resultados}

        errores = list(estado.get("errores", []))
        for canal, detalle in errores_canales.items():
            mensaje_error = f"Aviso de auditoría humana ({canal}) falló: {detalle}"
            logger.error("%s [documento=%s]", mensaje_error, documento.documento_id)
            errores.append(mensaje_error)
        if not errores_canales and RESULTADO_ENVIADO not in resultados.values():
            mensaje_error = (
                "Aviso de auditoría humana NO entregado: ningún canal tiene un destino "
                "real activo. El documento sí quedó en la cola de auditoría."
            )
            logger.warning("%s [documento=%s]", mensaje_error, documento.documento_id)
            errores.append(mensaje_error)
        if errores != estado.get("errores", []):
            salida["errores"] = errores
        return salida

    return nodo_hitl
