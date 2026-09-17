"""
api.main

App FastAPI de MediFlow. Expone:

    POST /documentos                              -> api/rutas_documentos.py
    GET  /metricas                                -> api/rutas_metricas.py
    GET  /metricas/auditoria-humana                -> api/rutas_metricas.py
    POST /metricas/auditoria-humana/{id}/resolver  -> api/rutas_metricas.py
    GET  /configuracion/alertas                    -> api/rutas_configuracion.py
    PUT  /configuracion/alertas                    -> api/rutas_configuracion.py
    GET  /health                                   -> chequeo de salud (usado por despliegue.yml)

Arranque local:

    uvicorn api.main:app --reload --port 8000

En producción (ver `despliegue.yml`), corre como servicio systemd
`mediflow-api` en la instancia OCI Compute Always Free.
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import rutas_configuracion, rutas_documentos, rutas_metricas

app = FastAPI(
    title="MediFlow API",
    description=(
        "Pipeline de triaje documental clínico: ingesta multimodal, "
        "clasificación/extracción vía LLM y enrutamiento automático o "
        "hacia auditoría humana."
    ),
    version="0.1.0",
)

# CORS abierto a propósito para el hackathon: el frontend Streamlit
# (`frontend/triaje.py`, `frontend/panel_hitl.py`) puede correr en un
# puerto/host distinto al del API sin configuración adicional. Restringir
# `allow_origins` es la primera tarea de endurecimiento antes de un
# despliegue real fuera del hackathon.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(rutas_documentos.router)
app.include_router(rutas_metricas.router)
app.include_router(rutas_configuracion.router)


@app.get("/health", tags=["salud"])
def salud() -> dict[str, str]:
    """Usado por `despliegue.yml` para verificar que el servicio levantó correctamente."""
    return {"estado": "ok", "servicio": "mediflow-api"}
