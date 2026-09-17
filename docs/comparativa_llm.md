# Comparativa de proveedores LLM — MediFlow

## Resumen de roles

| Proveedor | Rol en el pipeline | Módulo | Configuración |
|---|---|---|---|
| **OpenAI (GPT-4o)** | Proveedor principal del grafo de agentes (clasificación y extracción clínica) | `agente/llm_provider.py` | `LLM_PROVIDER=openai` (default), `OPENAI_API_KEY` / `LLM_API_KEY` |
| **Gemini** | Proveedor de respaldo automático si OpenAI falla o agota reintentos | `agente/llm_provider.py` | `GEMINI_API_KEY` / `LLM_API_KEY` |
| **Cohere** | Proveedor alternativo (`LLM_PROVIDER=gemini` usa Gemini de principal con Cohere de respaldo; `LLM_PROVIDER=cohere` lo usa sin fallback) | `agente/llm_provider.py` | `COHERE_API_KEY` / `LLM_API_KEY` |
| **OpenAI (GPT-4o Vision)** | OCR acotado a páginas escaneadas/baja calidad durante la conversión a Markdown (uso independiente del rol anterior) | `ingesta/conversion_markdown.py` | `OPENAI_API_KEY` |

## Por qué esta combinación

- **OpenAI como principal**: se prioriza el uso de la API key de OpenAI
  (GPT-4o) también para clasificación y extracción estructurada con
  salida JSON, reutilizando la misma cuenta ya necesaria para el OCR de
  páginas escaneadas.
- **Gemini como respaldo**: el `ProveedorConFallback` en
  `agente/llm_provider.py` reintenta automáticamente contra Gemini si
  OpenAI lanza `ErrorProveedorLLM` (error de red, cuota agotada, etc.),
  sin que los nodos del grafo (`clasificador.py`, `extractor.py`) tengan
  que saber que ocurrió el cambio de proveedor. Esto evita que una caída
  puntual de un solo proveedor tumbe el pipeline completo.
- **Cohere queda disponible como alternativa** vía `LLM_PROVIDER=gemini`
  (Gemini principal + Cohere de respaldo) o `LLM_PROVIDER=cohere`
  (Cohere sin fallback), para equipos que prefieran no depender de
  OpenAI para esta parte del pipeline.
- **OpenAI también para OCR de páginas escaneadas**: GPT-4o Vision se
  usa dentro de `ingesta/conversion_markdown.py`, solo para las páginas
  que MinerU marca como escaneadas o de baja calidad -- normalmente una
  fracción pequeña del total de páginas por documento. Es un uso de
  código independiente del proveedor principal de clasificación/
  extracción, aunque puede compartir la misma cuenta/API key.

## Qué NO hace cada proveedor

- Gemini/Cohere **nunca** hacen OCR de imágenes: reciben siempre el
  Markdown ya ensamblado y normalizado.
- Ningún proveedor LLM participa en `agente/nodos/score_confianza.py`:
  ese nodo es puramente por reglas (ver su docstring), precisamente para
  que la decisión de enrutamiento final no dependa de un LLM adicional.

## Reintentos y degradación

Tanto `clasificador.py` como `extractor.py` reintentan hasta 3 veces ante
una respuesta no parseable como JSON válido (ver `MAX_INTENTOS_*` en cada
módulo). Si se agotan los reintentos:

- El Clasificador degrada a `OTRO` / `PRIORITARIO` con confianza `0.0`.
- El Extractor degrada a una extracción vacía con todos los campos
  mínimos esperados marcados como faltantes.

En ambos casos, `score_confianza.py` detecta la baja confianza o la
incompletitud y enruta el documento a auditoría humana en vez de dejarlo
avanzar por el camino automático con datos degradados.
