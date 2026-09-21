"""
api.main

App FastAPI de MediFlow. Expone:

    POST /documentos                              -> api/rutas_documentos.py
    GET  /metricas?desde=&hasta=                  -> api/rutas_metricas.py
    GET  /metricas/documentos?desde=&hasta=        -> api/rutas_metricas.py
    GET  /metricas/auditoria-humana                -> api/rutas_metricas.py
    POST /metricas/auditoria-humana/{id}/resolver  -> api/rutas_metricas.py
    GET  /configuracion/alertas                    -> api/rutas_configuracion.py
    PUT  /configuracion/alertas                    -> api/rutas_configuracion.py
    GET  /configuracion/alertas/estado             -> api/rutas_configuracion.py
    POST /configuracion/alertas/probar             -> api/rutas_configuracion.py
    GET  /health                                   -> chequeo de salud (usado por despliegue.yml)

Arranque local:

    uvicorn api.main:app --reload --port 8000

En producción (ver `despliegue.yml`), corre como servicio systemd
`mediflow-api` en la instancia OCI Compute Always Free.
"""

from __future__ import annotations

import os

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

# `uvicorn api.main:app --reload --port 8000` (el comando que indica el
# propio README) NO carga `.env` a menos que se pase `--env-file .env`
# explícitamente. Sin esta línea, todo `os.getenv(...)` usado en
# `almacenamiento_oci/cliente_storage.py`, `agente/llm_provider.py`, etc.
# devuelve vacío incluso si `.env` está completo, lo que produce
# `oci.exceptions.InvalidConfig` (tenancy/user/fingerprint "malformed")
# y fallos de autenticación con el proveedor LLM configurado.
#
# IMPORTANTE: esta línea debe ir ANTES del `from . import rutas_...` de
# abajo. Ese import arrastra a `agente/llm_provider.py`, que lee
# OPENAI_API_KEY/GEMINI_API_KEY/COHERE_API_KEY como constantes de módulo
# en el instante del import -- si `load_dotenv()` corriera después, esas
# constantes quedarían vacías para siempre en este proceso, sin importar
# qué tenga el `.env`.
load_dotenv()

from . import rutas_configuracion, rutas_documentos, rutas_metricas  # noqa: E402

app = FastAPI(
    title="MediFlow API",
    description=(
        "Pipeline de triaje documental clínico: ingesta multimodal, "
        "clasificación/extracción vía LLM y enrutamiento automático o "
        "hacia auditoría humana."
    ),
    version="0.1.0",
)

# CORS configurable vía ALLOWED_ORIGINS (lista separada por comas, ver
# `.env.example`). Antes era `allow_origins=["*"]` + `allow_credentials=True`
# de forma fija: una combinación inválida/riesgosa (varios navegadores
# rechazan credenciales con origen comodín, y en los que no, es una mala
# práctica de seguridad -- más aún tratándose de datos clínicos). El
# default local sigue sin fricción para el equipo (`localhost` en los
# puertos típicos de Streamlit/desarrollo), y si se configura
# `ALLOWED_ORIGINS=*` explícitamente para seguir permitiendo cualquier
# origen (p. ej. en la demo del hackathon), `allow_credentials` se
# desactiva automáticamente en vez de quedar en la combinación insegura.
_ALLOWED_ORIGINS_RAW = os.getenv(
    "ALLOWED_ORIGINS",
    "http://localhost:8501,http://127.0.0.1:8501,http://localhost:8000,http://127.0.0.1:8000",
)
_allowed_origins = [origen.strip() for origen in _ALLOWED_ORIGINS_RAW.split(",") if origen.strip()]
_wildcard = _allowed_origins == ["*"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_credentials=not _wildcard,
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
