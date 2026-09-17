# Diagrama de arquitectura — MediFlow

Este documento describe el flujograma completo del pipeline, desde que un
documento clínico llega a la API hasta que queda enrutado.

## Flujo de extremo a extremo

```mermaid
flowchart TD
    A[POST /documentos] --> B[ingesta.convertir_a_markdown]
    B -->|PyMuPDF + OpenAI Vision si hay páginas escaneadas| C[ingesta.normalizar_markdown]
    C --> D[ingesta.calcular_hash]
    D --> E{ingesta.ya_procesado?}
    E -->|Sí| F[Devolver decisión previa desde /metricas]
    E -->|No| G[agente.ejecutar_grafo]

    subgraph Grafo de Agentes - LangGraph StateGraph
        G --> H[Agente Clasificador]
        H --> I[Agente Extractor]
        I --> J[Agente de Score]
        J -->|requiere_alerta_urgente| K[Alertas Urgentes]
        J -->|no urgente| L{requiere_auditoria_humana?}
        K --> L
        L -->|Sí| M[HITL: encolar auditoría humana]
        L -->|No| N[Enrutador]
        M --> N
        N --> O[DecisionEnrutamiento]
    end

    O --> P[metricas.RegistradorMetricas]
    P --> Q[/metricas/{hash}.json en OCI/]
    G --> Respuesta[RespuestaDocumento]
```

## Nodos del grafo y lo que producen

| Nodo | Módulo | Llama LLM | Produce |
|---|---|---|---|
| Clasificador | `agente/nodos/clasificador.py` | Sí (OpenAI, con fallback a Gemini) | `ResultadoClasificacion` |
| Extractor | `agente/nodos/extractor.py` | Sí (OpenAI, con fallback a Gemini) | `DatosExtraidos` |
| Score de Confianza | `agente/nodos/score_confianza.py` | No (reglas) | `ResultadoScore` |
| Alertas Urgentes | `agente/nodos/alertas_urgentes.py` | No | guard `notificacion_urgente_enviada` |
| HITL | `agente/nodos/hitl.py` | No | item en `/auditoria_humana/{id}.json` |
| Enrutador | `agente/nodos/enrutador.py` | No | `DecisionEnrutamiento` |

## Prioridad de las ramas condicionales

`ALERTA_URGENTE` tiene prioridad sobre `AUDITORIA_HUMANA` en la decisión
final: un documento puede pasar por **ambas** ramas (es urgente y además
tiene datos incompletos), pero el `Enrutador` siempre reporta
`ALERTA_URGENTE` como la decisión canónica en ese caso, porque ocultar la
urgencia detrás de una cola de revisión diferida sería peor que generar
una auditoría humana adicional sobre un caso ya notificado.

## Convención de rutas en OCI Object Storage

Ver `almacenamiento_oci/rutas_bucket.py` para el código; el resumen es:

```
/recibidos/{documento_id}.json
/procesados/{hash_documento}.md
/auditoria_humana/{documento_id}.json
/metricas/{hash_documento}.json
```

`hash_documento` (SHA-256 de `markdown_normalizado`) es también la clave
de idempotencia: si `/metricas/{hash_documento}.json` ya existe, el
documento no se reprocesa (ver `ingesta/idempotencia.py`).
