"""
Paquete `tests`.

    test_ingesta.py     -> unitarios de ingesta/ (conversión, normalización, idempotencia)
    test_agentes.py      -> unitarios de agente/nodos/ (mockeando LLM y storage)
    test_grafo_e2e.py    -> integración del StateGraph completo sobre tests/dataset_dorado/
    test_api.py           -> integración del API FastAPI con dependency_overrides

Ninguna prueba llama a un proveedor LLM real ni al bucket OCI real (ver
`ci.yml`, que corre con variables de entorno dummy): todo se mockea con
`unittest.mock` o dobles de prueba que cumplen los protocolos
estructurales del proyecto (`VerificadorIdempotencia`, `ProveedorLLM`,
`ClienteStorageMetricas`, etc.).
"""
