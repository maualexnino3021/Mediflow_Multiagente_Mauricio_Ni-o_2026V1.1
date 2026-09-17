"""
ingesta.idempotencia

Último paso del tramo de ingesta (ver README, nodo "Ingesta y Preprocesamiento"
e ``ingesta/__init__.py``):

    markdown_normalizado -> calcular_hash() -> hash_documento
                          -> ya_procesado(hash_documento) -> bool

``calcular_hash`` produce el SHA-256 de ``markdown_normalizado`` (no del
PDF/imagen original -- ver ``esquemas_ingesta.DocumentoNormalizado``), que es
la clave con la que se detectan duplicados y con la que se nombra el objeto
de métricas en OCI (``/metricas/{hash_documento}.json``, ver
``almacenamiento_oci/rutas_bucket.py``).

Este módulo se abstrae detrás de un protocolo estructural
(``VerificadorIdempotencia``) en vez de importar directamente
``almacenamiento_oci.cliente_storage``, por dos razones:

  - Evita un acoplamiento circular entre ``ingesta`` y ``almacenamiento_oci``.
  - Permite que ``tests/test_ingesta.py`` mockee la verificación sin
    credenciales OCI reales (ver ``ci.yml``, que corre con variables OCI
    dummy y nunca llama al bucket real).
"""

from __future__ import annotations

import hashlib
import logging
from typing import Protocol, runtime_checkable

logger = logging.getLogger("mediflow.ingesta.idempotencia")


def calcular_hash(markdown_normalizado: str) -> str:
    """
    Calcula el SHA-256 hexdigest de ``markdown_normalizado``.

    Se calcula sobre el texto ya normalizado (no sobre el PDF/imagen
    original) para que dos conversiones del mismo documento físico
    produzcan el mismo hash, siempre que
    ``normalizador.normalizar_markdown()`` sea determinista (ver docstring
    de ese módulo: es un requisito explícito del diseño).

    Se codifica explícitamente a UTF-8 antes de hashear, para que el
    resultado no dependa de la codificación por defecto del sistema
    operativo donde corre el proceso (evita hashes distintos entre el
    entorno local del equipo y el runner de CI).
    """
    return hashlib.sha256(markdown_normalizado.encode("utf-8")).hexdigest()


@runtime_checkable
class VerificadorIdempotencia(Protocol):
    """
    Contrato mínimo que necesita ``ya_procesado()`` para consultar si un
    hash ya fue procesado.

    ``almacenamiento_oci.cliente_storage.ClienteStorageOCI`` implementa este protocolo de
    forma estructural (duck typing): basta con que exponga
    ``existe_objeto(ruta) -> bool``, sin que ``ingesta`` importe ``almacenamiento_oci``
    directamente. Cualquier doble/mock en los tests también sirve, mientras
    cumpla esta firma.
    """

    def existe_objeto(self, ruta: str) -> bool:
        """True si el objeto en ``ruta`` ya existe en el bucket."""
        ...


def ya_procesado(
    hash_documento: str,
    verificador: VerificadorIdempotencia | None = None,
) -> bool:
    """
    Verifica si ``hash_documento`` ya fue procesado antes.

    La fuente de verdad es la existencia de
    ``/metricas/{hash_documento}.json`` en el bucket de OCI (ver
    ``almacenamiento_oci/rutas_bucket.py`` y ``esquemas_ingesta.DocumentoNormalizado.
    hash_documento``): si ya existe un reporte de métricas para ese hash,
    el documento ya pasó por el grafo de agentes completo.

    Si no se provee ``verificador`` (por ejemplo en tests unitarios de
    ``ingesta``, o si el equipo todavía no configuró credenciales OCI),
    se asume que el documento NO fue procesado. La función también falla
    "abierto" ante cualquier error de red/credenciales al consultar OCI:
    es preferible reprocesar un documento clínico por error transitorio
    de infraestructura que perderlo silenciosamente por creer que ya fue
    atendido.
    """
    if verificador is None:
        logger.debug(
            "ya_procesado(%s) llamado sin verificador: se asume no procesado.",
            hash_documento,
        )
        return False

    ruta = f"metricas/{hash_documento}.json"
    try:
        return verificador.existe_objeto(ruta)
    except Exception as exc:  # pragma: no cover - depende del cliente OCI real
        logger.warning(
            "No se pudo verificar idempotencia de %s vía OCI (%s); "
            "se asume no procesado para no perder el documento.",
            hash_documento,
            exc,
        )
        return False
