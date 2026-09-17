"""
agente.configuracion_alertas

Configuración administrable (NO por documento) de los destinos de las
alertas urgentes: un email y un webhook de Slack.

A diferencia de una variable de entorno, esto se persiste como un único
objeto JSON en OCI Object Storage
(`almacenamiento_oci.rutas_bucket.RutasBucket.configuracion_alertas()`), para que un
administrador pueda cambiarlo en caliente desde `frontend/panel_admin.py`
(o `PUT /configuracion/alertas`, ver `api/rutas_configuracion.py`) sin
reiniciar el proceso ni tocar `.env`. Mientras nadie lo cambie, el mismo
destino se sigue usando para todos los documentos que resulten URGENTE --
no hay que reintroducirlo por cada documento (eso es justamente lo que
reemplaza este módulo: antes el email se pedía por formulario en cada
envío, ver el historial de `frontend/triaje.py`).

`ALERTA_EMAIL_DESTINO_DEFAULT` / `ALERTA_SLACK_WEBHOOK_URL_DEFAULT` (env,
ver `.env.example`) solo sirven como valor inicial de arranque, para el
primer despliegue antes de que un administrador guarde nada en OCI.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone

from pydantic import BaseModel, EmailStr, Field, HttpUrl

from almacenamiento_oci.cliente_storage import ClienteStorageOCI, ErrorClienteStorage
from almacenamiento_oci.rutas_bucket import RutasBucket

logger = logging.getLogger("mediflow.agente.configuracion_alertas")


class ConfiguracionAlertas(BaseModel):
    """
    `email_destino`/`slack_webhook_url` en None significa "ese canal no
    está configurado": `agente/nodos/alertas_urgentes.py` simplemente no
    envía nada por ese canal (no es un error).
    """

    email_destino: EmailStr | None = None
    slack_webhook_url: HttpUrl | None = None
    actualizado_por: str | None = Field(
        default=None,
        description="Identificador libre de quién hizo el último cambio (auditoría).",
    )
    actualizado_en: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class RepositorioConfiguracionAlertas:
    """
    Lee/escribe el objeto único `ConfiguracionAlertas` en OCI Object
    Storage. Mismo patrón de envoltura delgada que
    `metricas/registro.RegistradorMetricas` sobre `ClienteStorageOCI`.
    """

    def __init__(self, cliente_storage: ClienteStorageOCI):
        self._storage = cliente_storage
        self._ruta = RutasBucket.configuracion_alertas()

    def obtener(self) -> ConfiguracionAlertas:
        """
        Si todavía no se guardó ninguna configuración en OCI (primer
        despliegue), cae a los valores de entorno
        `ALERTA_EMAIL_DESTINO_DEFAULT` / `ALERTA_SLACK_WEBHOOK_URL_DEFAULT`
        en vez de dejar las alertas completamente mudas.
        """
        try:
            if self._storage.existe_objeto(self._ruta):
                return ConfiguracionAlertas.model_validate(
                    self._storage.descargar_json(self._ruta)
                )
        except ErrorClienteStorage as exc:
            logger.warning(
                "No se pudo leer la configuración de alertas desde OCI (%s); "
                "se usan los valores por defecto de entorno mientras tanto.",
                exc,
            )

        return ConfiguracionAlertas(
            email_destino=os.getenv("ALERTA_EMAIL_DESTINO_DEFAULT") or None,
            slack_webhook_url=os.getenv("ALERTA_SLACK_WEBHOOK_URL_DEFAULT") or None,
        )

    def guardar(self, config: ConfiguracionAlertas) -> ConfiguracionAlertas:
        """Persiste `config` tal cual (sobrescribe el objeto único)."""
        self._storage.subir_json(self._ruta, config.model_dump(mode="json"))
        logger.info(
            "Configuración de alertas urgentes actualizada por %s.",
            config.actualizado_por or "(sin identificar)",
        )
        return config
