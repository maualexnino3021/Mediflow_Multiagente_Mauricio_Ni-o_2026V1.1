"""
api.rutas_configuracion

`GET /configuracion/alertas`: devuelve la `ConfiguracionAlertas` vigente
(email + webhook de Slack) para que `frontend/panel_admin.py` precargue el
formulario con los valores actuales.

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

from .dependencias import obtener_repositorio_configuracion_alertas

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
