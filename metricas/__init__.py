"""
Paquete `metricas`.

Instrumentación de observabilidad del pipeline completo (ingesta + grafo
de agentes), consumida por `api/rutas_metricas.py` (GET /metricas) y por
`frontend/triaje.py` (panel Streamlit).

    registro.py    -> instrumentación por documento individual (latencia,
                       tokens, costo estimado, proveedor usado); también
                       es la fuente de verdad de idempotencia
                       (/metricas/{hash_documento}.json en OCI, ver
                       ingesta/idempotencia.py y almacenamiento_oci/rutas_bucket.py).
    agregador.py   -> agregados sobre todos los reportes: %automático /
                       %HITL / %error, p50/p95 de latencia, tasa de
                       acuerdo entre agentes.
"""

from .agregador import AgregadorMetricas, ResumenMetricas
from .registro import EventoMetricas, RegistradorMetricas

__all__ = [
    "AgregadorMetricas",
    "EventoMetricas",
    "RegistradorMetricas",
    "ResumenMetricas",
]
