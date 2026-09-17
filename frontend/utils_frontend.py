"""
frontend.utils_frontend

Utilidades compartidas entre `triaje.py` (panel de triaje/métricas) y
`panel_hitl.py` (panel de auditoría humana): un cliente HTTP delgado hacia
el API de MediFlow (`api/main.py`) y helpers de formato.

Ambos paneles hablan con el API por HTTP (no importan `agente`/`ingesta`
directamente) para poder correr en un proceso Streamlit separado del
proceso `uvicorn` (ver `despliegue.yml`, que los corre como dos servicios
systemd distintos: `mediflow-api` y `mediflow-frontend`).
"""

from __future__ import annotations

import os
from typing import Any

import requests

API_BASE_URL = os.getenv("MEDIFLOW_API_URL", "http://localhost:8000")

# Colores por tipo de decisión, reutilizados en ambos paneles para que el
# código de colores sea consistente entre el panel de triaje y el de HITL.
COLOR_POR_DECISION = {
    "AUTOMATICO": "#16a34a",
    "AUDITORIA_HUMANA": "#d97706",
    "ALERTA_URGENTE": "#dc2626",
}


class ErrorClienteAPI(Exception):
    """Se lanza cuando una llamada al API de MediFlow falla."""


def obtener_metricas() -> dict[str, Any]:
    respuesta = requests.get(f"{API_BASE_URL}/metricas", timeout=10)
    respuesta.raise_for_status()
    return respuesta.json()


def obtener_cola_auditoria_humana() -> list[dict[str, Any]]:
    respuesta = requests.get(f"{API_BASE_URL}/metricas/auditoria-humana", timeout=10)
    respuesta.raise_for_status()
    return respuesta.json()


def resolver_item_auditoria_humana(
    documento_id: str, estado_revision: str, notas: str | None = None
) -> dict[str, Any]:
    respuesta = requests.post(
        f"{API_BASE_URL}/metricas/auditoria-humana/{documento_id}/resolver",
        json={"estado_revision": estado_revision, "notas": notas or ""},
        timeout=10,
    )
    respuesta.raise_for_status()
    return respuesta.json()


def enviar_documento(payload: dict[str, Any]) -> dict[str, Any]:
    respuesta = requests.post(f"{API_BASE_URL}/documentos", json=payload, timeout=120)
    respuesta.raise_for_status()
    return respuesta.json()


def obtener_configuracion_alertas() -> dict[str, Any]:
    respuesta = requests.get(f"{API_BASE_URL}/configuracion/alertas", timeout=10)
    respuesta.raise_for_status()
    return respuesta.json()


def actualizar_configuracion_alertas(
    email_destino: str | None, slack_webhook_url: str | None, actualizado_por: str
) -> dict[str, Any]:
    respuesta = requests.put(
        f"{API_BASE_URL}/configuracion/alertas",
        json={
            "email_destino": email_destino or None,
            "slack_webhook_url": slack_webhook_url or None,
            "actualizado_por": actualizado_por,
        },
        timeout=10,
    )
    respuesta.raise_for_status()
    return respuesta.json()


def formatear_porcentaje(valor: float) -> str:
    return f"{valor:.1f}%"
