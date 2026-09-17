"""
api.rutas_metricas

`GET /metricas`: expone el `ResumenMetricas` agregado
(`metricas/agregador.py`) para el panel de Streamlit
(`frontend/triaje.py`) y para cualquier consumo externo (dashboards,
reportes del hackathon).

`GET /metricas/auditoria-humana`: expone los items pendientes en la cola
de auditoría humana (`/auditoria_humana/*.json` en OCI, ver
`agente/nodos/hitl.py`), consumido por `frontend/panel_hitl.py`.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends

from almacenamiento_oci.cliente_storage import ClienteStorageOCI
from almacenamiento_oci.rutas_bucket import RutasBucket
from metricas.agregador import AgregadorMetricas, ResumenMetricas

from .dependencias import obtener_agregador_metricas, obtener_cliente_storage

router = APIRouter(prefix="/metricas", tags=["metricas"])


@router.get("", response_model=ResumenMetricas)
def obtener_metricas(
    agregador: Annotated[AgregadorMetricas, Depends(obtener_agregador_metricas)],
) -> ResumenMetricas:
    """Devuelve el resumen agregado sobre todos los documentos procesados."""
    return agregador.calcular_resumen()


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
