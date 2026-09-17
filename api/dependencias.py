"""
api.dependencias

Punto único de composición de dependencias del API FastAPI: aquí se
construyen (una sola vez, reutilizadas vía `functools.lru_cache`) el
cliente de OCI Object Storage, el registrador/agregador de métricas, el
repositorio de configuración de alertas y los notificadores de urgencias
que el resto del sistema recibe por inyección de dependencias (ver
`agente/grafo.construir_grafo`, `metricas/registro.RegistradorMetricas`,
`metricas/agregador.AgregadorMetricas`).

Centralizarlo aquí -- en vez de instanciar `ClienteStorageOCI()` disperso
en cada ruta -- es lo que permite que `tests/test_api.py` sobreescriba
estas dependencias con `app.dependency_overrides` sin credenciales OCI
reales.
"""

from __future__ import annotations

import logging
import os
from functools import lru_cache
from typing import Annotated

from fastapi import Depends

from agente.configuracion_alertas import RepositorioConfiguracionAlertas
from agente.nodos.alertas_urgentes import (
    NotificadorConsola,
    NotificadorEmail,
    NotificadorSlack,
    NotificadorUrgencias,
)
from almacenamiento_oci.cliente_storage import ClienteStorageOCI
from metricas.agregador import AgregadorMetricas
from metricas.registro import RegistradorMetricas

logger = logging.getLogger("mediflow.api.dependencias")


@lru_cache
def obtener_cliente_storage() -> ClienteStorageOCI:
    """Cliente OCI único por proceso (el SDK maneja su propio pool de conexiones)."""
    return ClienteStorageOCI()


def obtener_repositorio_configuracion_alertas(
    cliente_storage: Annotated[ClienteStorageOCI, Depends(obtener_cliente_storage)],
) -> RepositorioConfiguracionAlertas:
    """
    Repositorio de la configuración administrable de destinos de alertas
    urgentes (ver `agente/configuracion_alertas.py`). Se usa tanto desde
    `agente/grafo.py` (para resolver a quién avisar) como desde
    `api/rutas_configuracion.py` (para que un administrador la lea/escriba
    desde `frontend/panel_admin.py`).
    """
    return RepositorioConfiguracionAlertas(cliente_storage)


@lru_cache
def obtener_notificador_email_urgencias() -> NotificadorUrgencias:
    """
    Canal de email de las alertas urgentes.

    Si `SMTP_HOST` está configurado (ver `.env.example`), usa
    `NotificadorEmail` (envío real por SMTP). El destino (a quién
    escribirle) NO se decide aquí: se resuelve en cada alerta desde
    `RepositorioConfiguracionAlertas` (configuración administrable, ver
    `agente/nodos/alertas_urgentes.py`). Si no hay SMTP configurado, cae a
    `NotificadorConsola` (registra en logs) -- el default funcional para
    correr el hackathon sin credenciales de correo.
    """
    if os.getenv("SMTP_HOST"):
        return NotificadorEmail()
    logger.info(
        "SMTP_HOST no configurado: el canal de email de alertas urgentes "
        "solo registra en el log (NotificadorConsola)."
    )
    return NotificadorConsola()


@lru_cache
def obtener_notificador_slack_urgencias() -> NotificadorUrgencias:
    """
    Canal de Slack de las alertas urgentes, en paralelo al de email (ver
    `agente/nodos/alertas_urgentes.py`). A diferencia del email,
    `NotificadorSlack` no requiere ninguna credencial de infraestructura
    para construirse -- el webhook (que es a la vez destino y credencial)
    se resuelve por invocación desde `RepositorioConfiguracionAlertas`, así
    que siempre se usa la implementación real; si el administrador todavía
    no configuró un webhook, simplemente no se envía nada por este canal
    (sin error, ver `NotificadorSlack.notificar`).
    """
    return NotificadorSlack()


def obtener_registrador_metricas(
    cliente_storage: Annotated[ClienteStorageOCI, Depends(obtener_cliente_storage)],
) -> RegistradorMetricas:
    return RegistradorMetricas(cliente_storage)


def obtener_agregador_metricas(
    cliente_storage: Annotated[ClienteStorageOCI, Depends(obtener_cliente_storage)],
) -> AgregadorMetricas:
    return AgregadorMetricas(cliente_storage)
