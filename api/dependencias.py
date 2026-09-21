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


_VARIABLES_OCI_REQUERIDAS = (
    "OCI_TENANCY_OCID",
    "OCI_USER_OCID",
    "OCI_FINGERPRINT",
    "OCI_PRIVATE_KEY_PATH",
    "OCI_REGION",
    "OCI_BUCKET_NAME",
)


def _credenciales_oci_completas() -> bool:
    """
    True si las variables OCI_* mínimas están presentes y la llave privada
    referenciada existe en disco. No valida que las credenciales sean
    correctas (eso lo hace `scripts/probar_oci.py`), solo que hay lo
    mínimo para intentar usarlas.
    """
    if not all(os.getenv(v, "").strip() for v in _VARIABLES_OCI_REQUERIDAS):
        return False
    return os.path.isfile(os.getenv("OCI_PRIVATE_KEY_PATH", ""))


@lru_cache
def obtener_cliente_storage():
    """
    Cliente de storage único por proceso.

    `STORAGE_BACKEND` explícito (`local` u `oci` en el .env) siempre manda,
    igual que antes. Si se deja vacío/sin definir, se autodetecta: si las
    variables OCI_* mínimas están completas y la llave privada existe,
    usa OCI Object Storage; si no, cae a almacenamiento local en disco --
    así el mismo .env sirve para local y para OCI sin editar nada a mano
    (ver `.env.example`).
    """
    backend = os.getenv("STORAGE_BACKEND", "").strip().lower()

    if backend == "local":
        from almacenamiento_oci.cliente_storage_local import ClienteStorageLocal
        logger.info("STORAGE_BACKEND=local: usando almacenamiento local en disco.")
        return ClienteStorageLocal()

    if backend == "oci":
        logger.info("STORAGE_BACKEND=oci: usando OCI Object Storage.")
        return ClienteStorageOCI()

    if _credenciales_oci_completas():
        logger.info(
            "STORAGE_BACKEND no definido: credenciales OCI completas detectadas, "
            "usando OCI Object Storage automáticamente."
        )
        return ClienteStorageOCI()

    from almacenamiento_oci.cliente_storage_local import ClienteStorageLocal
    logger.info(
        "STORAGE_BACKEND no definido: credenciales OCI incompletas, usando "
        "almacenamiento local en disco automáticamente."
    )
    return ClienteStorageLocal()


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
