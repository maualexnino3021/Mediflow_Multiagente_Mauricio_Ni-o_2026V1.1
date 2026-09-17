"""
Paquete `api`.

Capa FastAPI de MediFlow: expone el pipeline completo (ingesta + grafo de
agentes) vía HTTP.

    main.py               -> app FastAPI, monta los routers y /health
    rutas_documentos.py    -> POST /documentos
    rutas_metricas.py      -> GET /metricas, cola de auditoría humana
    dependencias.py         -> inyección de dependencias (OCI, métricas, notificador)
"""

from .main import app

__all__ = ["app"]
