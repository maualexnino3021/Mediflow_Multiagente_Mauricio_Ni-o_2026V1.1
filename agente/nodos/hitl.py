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
estos items); solo dejar la cola lista. El propio `EstadoAgente` sigue su
curso hacia `agente/nodos/enrutador.py`, que es quien registra la
decisión `AUDITORIA_HUMANA` con la que el documento queda enrutado.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Protocol, runtime_checkable

from agente.estado import EstadoAgente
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


def construir_nodo_hitl(cliente_storage: ClienteStorageHITL):
    """
    Factory que cierra sobre `cliente_storage` (inyectado desde
    `api/dependencias.py` al construir el grafo, ver `agente/grafo.py`) y
    devuelve la función de nodo que LangGraph invoca.

    Se usa una factory en vez de una función de módulo con import directo
    del cliente OCI para mantener el mismo patrón de inyección de
    dependencias que el resto del proyecto (ver `metricas/registro.py`,
    `ingesta/idempotencia.py`) y permitir mockear en
    `tests/test_grafo_e2e.py`.
    """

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
        # Este nodo no modifica el resultado de enrutamiento: solo dejar
        # constancia de que la cola ya se actualizó, vía `errores` no
        # aplica aquí (no es un error) -- el estado del grafo no necesita
        # una clave nueva, `enrutador.py` ya sabe encaminar a
        # AUDITORIA_HUMANA por `resultado_score.requiere_auditoria_humana`.
        return {}

    return nodo_hitl
