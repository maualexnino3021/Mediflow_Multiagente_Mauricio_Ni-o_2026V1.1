"""
api.rutas_configuracion

`GET /configuracion/alertas`: devuelve la `ConfiguracionAlertas` vigente
(email + webhook de Slack) para que `frontend/panel_admin.py` precargue el
formulario con los valores actuales.

`GET /configuracion/alertas/estado`: diagnóstico rápido de qué canales pueden
enviar de verdad (¿hay SMTP? ¿hay email/webhook de destino?).

`POST /configuracion/alertas/probar`: envía un mensaje de prueba por email y
Slack con la configuración vigente y devuelve el resultado por canal, para
verificar la entrega sin necesidad de procesar un documento urgente real.

`PUT /configuracion/alertas`: reemplaza la configuración vigente. La
persiste `RepositorioConfiguracionAlertas` en OCI Object Storage (ver
`agente/configuracion_alertas.py`) y a partir de ahí todas las alertas
urgentes usan estos destinos hasta que alguien vuelva a llamar a este
endpoint -- no hace falta reiniciar el servicio.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, EmailStr, HttpUrl

from agente.configuracion_alertas import ConfiguracionAlertas, RepositorioConfiguracionAlertas
from agente.nodos.alertas_urgentes import (
    NotificadorConsola,
    NotificadorUrgencias,
    enviar_notificacion_de_prueba,
)

from .dependencias import (
    obtener_notificador_email_urgencias,
    obtener_notificador_slack_urgencias,
    obtener_repositorio_configuracion_alertas,
)

router = APIRouter(prefix="/configuracion", tags=["configuracion"])


class ActualizarConfiguracionAlertas(BaseModel):
    """
    Payload de `PUT /configuracion/alertas`. Deliberadamente NO reutiliza
    `ConfiguracionAlertas` directamente como modelo de request: esta no
    trae `actualizado_en` (lo genera el servidor) y sí exige
    `actualizado_por`, para que quede registrado en OCI quién hizo el
    cambio (auditoría mínima, ver `agente/configuracion_alertas.py`).
    """

    email_destino: EmailStr | None = None
    slack_webhook_url: HttpUrl | None = None
    actualizado_por: str


@router.get("/alertas", response_model=ConfiguracionAlertas)
def obtener_configuracion_alertas(
    repositorio: Annotated[
        RepositorioConfiguracionAlertas, Depends(obtener_repositorio_configuracion_alertas)
    ],
) -> ConfiguracionAlertas:
    return repositorio.obtener()


@router.put("/alertas", response_model=ConfiguracionAlertas)
def actualizar_configuracion_alertas(
    cambios: ActualizarConfiguracionAlertas,
    repositorio: Annotated[
        RepositorioConfiguracionAlertas, Depends(obtener_repositorio_configuracion_alertas)
    ],
) -> ConfiguracionAlertas:
    nueva_configuracion = ConfiguracionAlertas(
        email_destino=cambios.email_destino,
        slack_webhook_url=cambios.slack_webhook_url,
        actualizado_por=cambios.actualizado_por,
    )
    return repositorio.guardar(nueva_configuracion)


@router.get("/alertas/estado")
def estado_configuracion_alertas(
    repositorio: Annotated[
        RepositorioConfiguracionAlertas, Depends(obtener_repositorio_configuracion_alertas)
    ],
    notificador_email: Annotated[NotificadorUrgencias, Depends(obtener_notificador_email_urgencias)],
) -> dict[str, bool]:
    """Qué canales tienen todo lo necesario para enviar de verdad (sin enviar nada)."""
    configuracion = repositorio.obtener()
    return {
        "smtp_configurado": not isinstance(notificador_email, NotificadorConsola),
        "email_destino_configurado": bool(configuracion.email_destino),
        "slack_configurado": bool(configuracion.slack_webhook_url),
    }


@router.post("/alertas/probar")
def probar_alertas(
    repositorio: Annotated[
        RepositorioConfiguracionAlertas, Depends(obtener_repositorio_configuracion_alertas)
    ],
    notificador_email: Annotated[NotificadorUrgencias, Depends(obtener_notificador_email_urgencias)],
    notificador_slack: Annotated[NotificadorUrgencias, Depends(obtener_notificador_slack_urgencias)],
) -> dict[str, str]:
    """
    Envía un mensaje de prueba por email y Slack con la configuración vigente.
    Devuelve, por canal: `enviado`, `omitido: sin destino configurado`,
    `solo log (canal real no configurado)` o `fallo: <detalle del error real>`.
    """
    return enviar_notificacion_de_prueba(
        repositorio.obtener(), notificador_email, notificador_slack
    )
