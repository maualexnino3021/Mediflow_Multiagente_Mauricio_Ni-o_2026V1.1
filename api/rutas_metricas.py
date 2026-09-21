"""
api.rutas_metricas

`GET /metricas`: expone el `ResumenMetricas` agregado
(`metricas/agregador.py`) para el panel de Streamlit
(`frontend/triaje.py`) y para cualquier consumo externo (dashboards,
reportes del hackathon).

Ambos `GET /metricas` y `GET /metricas/documentos` aceptan `desde`/`hasta`
(ISO 8601, p. ej. `2026-09-19T05:00:00Z`) para filtrar por período sobre la
fecha de registro de cada documento; sin ellos se agregan todos. Nota: si se
escribe la URL a mano, el `+` de una zona horaria debe ir como `%2B` (o usar
`Z`).

`GET /metricas/documentos`: métricas POR DOCUMENTO del período.

`GET /metricas/auditoria-humana`: expone los items pendientes en la cola
de auditoría humana (`/auditoria_humana/*.json` en OCI, ver
`agente/nodos/hitl.py`), consumido por `frontend/panel_hitl.py`.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query

from almacenamiento_oci.cliente_storage import ClienteStorageOCI
from almacenamiento_oci.rutas_bucket import RutasBucket
from metricas.agregador import AgregadorMetricas, ResumenMetricas

from .dependencias import obtener_agregador_metricas, obtener_cliente_storage

router = APIRouter(prefix="/metricas", tags=["metricas"])


@router.get("", response_model=ResumenMetricas)
def obtener_metricas(
    agregador: Annotated[AgregadorMetricas, Depends(obtener_agregador_metricas)],
    desde: Annotated[datetime | None, Query(description="Inicio del período (inclusive).")] = None,
    hasta: Annotated[datetime | None, Query(description="Fin del período (inclusive).")] = None,
) -> ResumenMetricas:
    """Resumen agregado de los documentos procesados en el período (todos si no se indica)."""
    return agregador.calcular_resumen(desde, hasta)


@router.get("/documentos", response_model=list[dict[str, Any]])
def obtener_metricas_por_documento(
    agregador: Annotated[AgregadorMetricas, Depends(obtener_agregador_metricas)],
    desde: Annotated[datetime | None, Query(description="Inicio del período (inclusive).")] = None,
    hasta: Annotated[datetime | None, Query(description="Fin del período (inclusive).")] = None,
) -> list[dict[str, Any]]:
    """
    Métricas por documento (una entrada por documento procesado: decisión,
    urgencia, score, latencia, páginas, OCR, notificaciones, resumen y
    detalle) del período pedido, del más reciente al más antiguo.
    """
    return agregador.listar_eventos(desde, hasta)


@router.get("/auditoria-humana", response_model=list[dict[str, Any]])
def obtener_cola_auditoria_humana(
    cliente_storage: Annotated[ClienteStorageOCI, Depends(obtener_cliente_storage)],
) -> list[dict[str, Any]]:
    """
    Devuelve todos los items actualmente en la cola de auditoría humana,
    sin importar su `estado_revision` (el panel de Streamlit filtra los
    ya resueltos).
    """
    rutas = cliente_storage.listar_objetos("auditoria_humana/")
    items: list[dict[str, Any]] = []
    for ruta in rutas:
        try:
            items.append(cliente_storage.descargar_json(ruta))
        except Exception:
            continue
    return items


@router.post("/auditoria-humana/{documento_id}/resolver")
def resolver_item_auditoria_humana(
    documento_id: str,
    resolucion: dict[str, Any],
    cliente_storage: Annotated[ClienteStorageOCI, Depends(obtener_cliente_storage)],
) -> dict[str, Any]:
    """
    Marca un item de la cola como resuelto por un auditor humano.

    `resolucion` se espera con al menos `{"estado_revision": "APROBADO" |
    "RECHAZADO" | "CORREGIDO", "notas": "..."}`, tal como lo envía
    `frontend/panel_hitl.py`. No se valida con un modelo Pydantic estricto
    a propósito: el panel HITL es el único cliente esperado y el equipo
    puede necesitar agregar campos libres de notas sin tener que tocar
    este endpoint cada vez.
    """
    ruta = RutasBucket.auditoria_humana(documento_id)
    item = cliente_storage.descargar_json(ruta)
    item.update(resolucion)
    cliente_storage.subir_json(ruta, item)
    return item
