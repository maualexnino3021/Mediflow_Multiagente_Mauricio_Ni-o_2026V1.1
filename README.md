# MediFlow

Pipeline de triaje documental clínico: ingesta multimodal de documentos
hospitalarios (PDF, imagen, texto, JSON), clasificación y extracción
estructurada mediante agentes LLM orquestados con LangGraph, y
enrutamiento automático o hacia auditoría humana según un score de
confianza calculado por reglas.

## Arquitectura en un vistazo

```
Documento (PDF/imagen/texto)
    -> ingesta/           conversión a Markdown (PyMuPDF + OpenAI Vision) + normalización + hash
    -> agente/             grafo de agentes (LangGraph): clasificador -> extractor -> score
                            -> [alertas urgentes] -> [auditoría humana] -> enrutador
    -> almacenamiento_oci/   persistencia en OCI Object Storage (Always Free)
    -> metricas/            instrumentación por documento + agregados
    -> api/                  FastAPI: POST /documentos, GET /metricas, GET/PUT /configuracion/alertas
    -> frontend/             paneles Streamlit: triaje, auditoría humana (HITL) y administración de alertas
```

Ver `docs/diagrama_arquitectura.md` para el flujograma completo (Mermaid)
y `docs/comparativa_llm.md` para el detalle de por qué OpenAI es el
proveedor principal (clasificación/extracción y OCR), con Gemini como
respaldo automático y Cohere disponible como alternativa.

## Estructura del repositorio

```
mediflow/
├── .github/workflows/      # CI (lint + tests) y despliegue manual a OCI Compute
├── ingesta/                  # Conversión a Markdown, normalización, idempotencia
├── agente/                    # Grafo de agentes (LangGraph), nodos, prompts
│   ├── nodos/
│   └── prompts/
├── almacenamiento_oci/         # Cliente de OCI Object Storage y convención de rutas (nombre elegido para no colisionar con el SDK `oci` de PyPI)
├── metricas/                   # Registro por documento y agregados
├── api/                          # FastAPI
├── frontend/                     # Paneles Streamlit (triaje, HITL, administración de alertas)
├── tests/                         # Unitarios + integración + dataset dorado
├── docs/                           # Diagramas y comparativas
├── .env.example
├── requirements.txt
└── README.md
```

## Requisitos

- Python 3.11+
- Credenciales de OpenAI (`OPENAI_API_KEY`): proveedor principal de
  clasificación/extracción y, además, OCR de PDFs/imágenes escaneadas
- Opcional: credenciales de Gemini y/o Cohere si se quiere cambiar
  `LLM_PROVIDER` para no depender de OpenAI en clasificación/extracción
- Cuenta de Oracle Cloud Infrastructure con un bucket de Object Storage
  (capa Always Free es suficiente)

## Instalación

```bash
git clone <url-del-repositorio>
cd mediflow
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Editar .env con las credenciales reales
```

## Ejecución local

Terminal 1 — API:

```bash
uvicorn api.main:app --reload --port 8000
```

Terminal 2 — Panel de triaje:

```bash
streamlit run frontend/triaje.py
```

Terminal 3 — Panel de auditoría humana:

```bash
streamlit run frontend/panel_hitl.py --server.port 8502
```

Terminal 4 — Panel de administración (destinos de alertas urgentes):

```bash
streamlit run frontend/panel_admin.py --server.port 8503
```

## Enviar un documento de prueba

```bash
curl -X POST http://localhost:8000/documentos \
  -H "Content-Type: application/json" \
  -d '{
    "documento_id": "DOC-CLIN-2026-8942",
    "tipo_archivo": "TEXTO",
    "documento_texto": "## Orden Médica\nPaciente: Ana Restrepo\nDocumento: CC 1098765432\n...",
    "canal_origen": "Consulta_Externa"
  }'
```

## Pruebas

```bash
pytest --cov=agente --cov=ingesta --cov=api --cov=metricas --cov-report=term-missing tests/
```

El dataset dorado (`tests/dataset_dorado/casos_prueba.json`) contiene los
3 casos mínimos de validación end-to-end: rutina, urgencia y ambigüedad
(ver `tests/test_grafo_e2e.py`).

## CI/CD

- `.github/workflows/ci.yml`: lint (`ruff`) + suite de pruebas en cada
  push/PR a `main`/`develop`. Corre con variables de entorno dummy — no
  requiere credenciales reales ni llama a proveedores/bucket reales.
- `.github/workflows/despliegue.yml`: despliegue manual
  (`workflow_dispatch`) a una instancia OCI Compute Always Free vía SSH.
  Requiere los secrets `OCI_HOST`, `OCI_SSH_USER`, `OCI_SSH_PRIVATE_KEY`
  y `ENV_FILE_CONTENT` configurados en el repositorio.

## Diseño y decisiones clave

- **Idempotencia por contenido, no por documento_id**: el hash se calcula
  sobre el Markdown ya normalizado (`ingesta/idempotencia.py`), así dos
  solicitudes del mismo contenido físico no se reprocesan ni gastan
  tokens de LLM de nuevo.
- **Score de confianza sin LLM**: `agente/nodos/score_confianza.py`
  decide el enrutamiento por reglas explícitas, no con un LLM adicional,
  para que la decisión final sea auditable y determinista.
- **Alerta urgente con prioridad sobre auditoría humana**: un documento
  puede requerir ambas ramas a la vez; el enrutador siempre reporta
  `ALERTA_URGENTE` como decisión canónica en ese caso (ver
  `agente/nodos/enrutador.py`).
- **Guard de idempotencia en alertas urgentes**: evita reenviar una
  notificación urgente si el grafo se re-invoca (`notificacion_urgente_enviada`
  en `agente/estado.py`).
- **Fallback automático de LLM**: si OpenAI falla, `agente/llm_provider.py`
  reintenta contra Gemini sin que los nodos del grafo lo sepan (ver
  `docs/comparativa_llm.md` para las demás combinaciones de `LLM_PROVIDER`).
- **Alertas urgentes por email + Slack, en paralelo**:
  `agente/nodos/alertas_urgentes.py` envía cada alerta urgente por ambos
  canales a la vez (hilos, sin que uno espere al otro). El destino
  (dirección de email, webhook de Slack) NO se pide por documento ni por
  formulario de envío: lo fija un administrador una sola vez desde
  `frontend/panel_admin.py` (`GET`/`PUT /configuracion/alertas`,
  persistido en OCI vía `agente/configuracion_alertas.py`) y se sigue
  usando para todos los documentos urgentes hasta que alguien vuelva a
  cambiarlo. Si falla un solo canal, la alerta igual se marca como
  enviada (llegó por el otro) y el fallo queda registrado en las métricas
  del documento para auditoría; si fallan los dos, no se marca enviada,
  para que un reintento del grafo pueda intentarlo de nuevo. Sin
  `SMTP_HOST` configurado, el canal de email cae a `NotificadorConsola`
  (solo log) sin romper el pipeline -- ver `.env.example`.

## Correcciones aplicadas en esta revisión

Antes de la entrega se corrigieron los siguientes hallazgos de una revisión
técnica previa (ver también el checklist de evaluación más abajo):

1. **Bug crítico de OCI Object Storage (bloqueaba el requisito obligatorio
   #1):** el paquete propio `oci/` colisionaba en `sys.path` con el SDK
   real de Oracle (`pip install oci`), por lo que `import oci` dentro del
   cliente de storage resolvía al paquete local en vez del SDK y toda
   persistencia en OCI fallaba en producción con
   `AttributeError: module 'oci' has no attribute 'object_storage'` --
   invisible para los tests porque todos mockean el storage. Se renombró
   el paquete a `almacenamiento_oci/`, se agregó una guardia que falla
   explícito si esto volviera a ocurrir, y un test de regresión dedicado
   (`tests/test_regresion_paquete_almacenamiento.py`).
2. **Ingesta de PDF/imagen no funcional:** el módulo dependía de una API
   de MinerU/`magic-pdf` que no correspondía a ninguna versión publicada
   (`# TODO(equipo): adaptar a la API real`, 0% de cobertura real). Se
   reemplazó por **PyMuPDF** (sin dependencias del sistema) para extraer
   texto nativo por página y renderizar a imagen las páginas que
   requieren OCR vía OpenAI Vision; ver `ingesta/conversion_markdown.py`
   y los tests nuevos en `tests/test_ingesta.py` que ejercitan PDFs reales
   generados en memoria (texto nativo, página escaneada, multipágina
   mixta, imagen suelta y PDF corrupto).
3. **Inconsistencia de documentación sobre el proveedor LLM por
   defecto:** dos docstrings (`agente/__init__.py`, `ProveedorGemini` en
   `agente/llm_provider.py`) decían que Gemini era el proveedor principal
   por defecto; el código real siempre usó `LLM_PROVIDER=openai` como
   default. Corregidas para que coincidan con `obtener_proveedor_llm()`.
4. **Respuesta de `POST /documentos` más pobre que el ejemplo del
   enunciado:** se agregaron `clasificacion`, `datos_extraidos` y
   `almacenamiento_oci` a `RespuestaDocumento` (antes solo se devolvía
   `decision`), acercándola al ejemplo del PDF del hackathon. El estado
   del respaldo en OCI (`status_backup`) ahora se refleja en la respuesta
   en vez de perderse en un log de warning si la subida falla.
5. **CORS abierto con credenciales:** `allow_origins=["*"]` combinado con
   `allow_credentials=True` es una combinación inválida/riesgosa en
   contexto de datos clínicos. Ahora los orígenes permitidos se configuran
   vía `ALLOWED_ORIGINS` (lista separada por comas, ver `.env.example`);
   si se deja en `*` explícitamente, `allow_credentials` se desactiva
   automáticamente en vez de quedar en una combinación insegura.

Los 5 puntos están cubiertos por la suite de tests (`pytest tests/`, ver
sección "Pruebas") y `ruff check .` pasa sin errores.



MIT — ver [LICENSE](LICENSE).
