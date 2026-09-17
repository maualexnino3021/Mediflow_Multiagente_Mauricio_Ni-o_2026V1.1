"""
almacenamiento_oci.rutas_bucket

Convención única de rutas dentro del bucket de OCI Object Storage
(`OCI_BUCKET_NAME`, ver `.env.example`), para que ningún módulo construya
rutas "a mano" con f-strings dispersas por el código.

Estructura del bucket:

    /recibidos/{documento_id}.json            -> DocumentoRecibido crudo, tal como llegó a la API
    /procesados/{hash_documento}.md           -> markdown_normalizado ya procesado
    /auditoria_humana/{documento_id}.json     -> item de cola HITL (agente/nodos/hitl.py)
    /metricas/{hash_documento}.json           -> reporte de métricas por documento
                                                  (también es la fuente de verdad de
                                                  idempotencia, ver ingesta/idempotencia.py)
    /configuracion/alertas_urgentes.json       -> destinos (email/Slack) de las alertas
                                                  urgentes, administrables en caliente
                                                  (ver agente/configuracion_alertas.py,
                                                  frontend/panel_admin.py)

`hash_documento` se usa como clave para /procesados y /metricas porque es
estable frente a duplicados del mismo contenido; `documento_id` se usa para
/recibidos y /auditoria_humana porque ahí el objeto de interés es la
solicitud/caso individual, no el contenido deduplicado.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RutasBucket:
    """Constructor de rutas canónicas dentro del bucket OCI."""

    @staticmethod
    def recibido(documento_id: str) -> str:
        return f"recibidos/{documento_id}.json"

    @staticmethod
    def procesado(hash_documento: str) -> str:
        return f"procesados/{hash_documento}.md"

    @staticmethod
    def auditoria_humana(documento_id: str) -> str:
        return f"auditoria_humana/{documento_id}.json"

    @staticmethod
    def metricas(hash_documento: str) -> str:
        return f"metricas/{hash_documento}.json"

    @staticmethod
    def configuracion_alertas() -> str:
        """
        Ruta única (singleton, sin parámetros) de la configuración
        administrable de destinos de alertas urgentes. No hay una versión
        por documento_id/hash: es un único objeto que un administrador
        actualiza desde `frontend/panel_admin.py` y que aplica a todos los
        documentos urgentes hasta que alguien vuelva a cambiarlo.
        """
        return "configuracion/alertas_urgentes.json"
