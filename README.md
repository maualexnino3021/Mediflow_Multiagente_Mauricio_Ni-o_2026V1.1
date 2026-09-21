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
├── frontend/                     # app.py = interfaz única (Triaje, Auditoría humana, Administración); triaje.py/panel_*.py = versiones previas separadas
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

Terminal 1 — API (desde la raíz del proyecto, la carpeta que contiene `api/`):

```bash
uvicorn api.main:app --reload --port 8000
```

Terminal 2 — Interfaz única (Triaje, Auditoría humana y Administración):

```bash
streamlit run frontend/app.py
```

> `frontend/triaje.py`, `panel_hitl.py` y `panel_admin.py` son las versiones
> previas, una por pantalla, y siguen funcionando; `app.py` las reúne.

## Verificar el almacenamiento (local u OCI)

Antes de procesar documentos con `STORAGE_BACKEND=oci`, ejecuta la prueba de
humo (desde la raíz, con el entorno virtual activo):

```bash
python scripts/probar_oci.py
```

Comprueba variables, llave privada, credenciales, existencia/permisos del
bucket y escritura/lectura/listado, y explica en español qué corregir si algo
falla. El bucket debe existir de antemano: el proyecto no lo crea.

## Despliegue en OCI (Compute + Object Storage)

Kit listo en `deploy/`: en la máquina virtual basta `bash deploy/instalar.sh`
(instala Python y dependencias, crea los servicios, comprueba el bucket y
muestra la URL). Es repetible y te dice qué falta en cada ejecución. Guía
completa con la consola de OCI y comandos de PowerShell:
[`docs/despliegue_oci.md`](docs/despliegue_oci.md).

## Uso de la interfaz

- **Formatos:** TEXTO (pegado o archivo `.txt`/`.md`), JSON (pegado o archivo
  `.json`, se valida antes de enviar), PDF e IMAGEN (`png`/`jpg`). Los PDF con
  texto nativo se leen directo; las páginas escaneadas y las imágenes pasan
  por OCR (OpenAI Vision).
- **Resumen:** para PDF e IMAGEN el resultado incluye un resumen de 3–5 frases
  (se pide en la misma llamada de extracción: sin costo extra de requests).
- **Nuevo documento sin recargar:** al terminar de procesar, el formulario se
  vacía solo y genera un ID único; el resultado sigue visible hasta el
  siguiente envío (o hasta «Limpiar resultado»). Si el envío falla, lo
  escrito NO se pierde y puedes reintentar.
- **Conexión:** el frontend reutiliza una sesión HTTP con reintentos
  automáticos ante cortes de conexión (p. ej. reinicio del API) y muestra el
  estado del API en la barra lateral.
- **Métricas:** eliges el período (Hoy, últimos 7/30 días, todo el histórico o
  un rango de fechas; los días se cuentan en tu hora local) y ves el resumen
  agregado o la vista **por documento** (tabla + detalle con resumen,
  clasificación, datos extraídos y notificaciones).
- **Duplicados:** si el mismo contenido ya se procesó, se devuelve el
  resultado guardado y **no** se reenvían alertas. Marca «Forzar
  reprocesamiento» para volver a procesarlo (útil para re-probar alertas).

## Notificaciones (email + Slack)

Se envían en paralelo cuando un documento es **URGENTE** (alerta) o cuando
queda en la cola de **auditoría humana** (aviso; no se duplica si ya salió la
alerta urgente). La respuesta de `POST /documentos` y la pantalla muestran el
resultado real por canal: `enviado`, `omitido: sin destino configurado`,
`solo log` (SMTP sin configurar) o `fallo: <error exacto>`.

Si no llega nada, en **Administración → Diagnóstico** se ve qué falta y el botón
«Enviar alerta de prueba» muestra el error real de cada canal. Causas típicas:
falta el email de destino, `SMTP_HOST` vacío, contraseña de aplicación de
Gmail rechazada, o webhook de Slack revocado.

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

Métricas por período y por documento (fechas ISO 8601; usa `Z` o `%2B` para
la zona horaria en la URL):

```bash
curl "http://localhost:8000/metricas?desde=2026-09-14T00:00:00Z&hasta=2026-09-20T23:59:59Z"
curl "http://localhost:8000/metricas/documentos?desde=2026-09-14T00:00:00Z"
```

Probar los canales de alerta sin procesar un documento:

```bash
curl -X POST http://localhost:8000/configuracion/alertas/probar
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

### Segunda revisión (funcionalidad de la interfaz y notificaciones)

6. **Notificaciones que "no salían" sin dejar rastro:** un canal sin destino
   (p. ej. `ALERTA_EMAIL_DESTINO_DEFAULT` vacío) se omitía en silencio y el
   documento quedaba como "alerta enviada". Ahora cada canal reporta su
   resultado real, se registra un error si nada salió, la interfaz lo
   muestra, y hay «Enviar alerta de prueba» + estado de canales en
   Administración. Además se avisa a auditoría humana (lo pide el enunciado).
7. **Un email/URL inválido en `.env` tumbaba el procesamiento urgente
   (HTTP 500):** ahora solo desactiva ese canal, con un error en el log.
8. **Todos los documentos usaban el mismo `documento_id`** (valor por defecto
   del formulario), por lo que se sobrescribían `recibidos/` y la cola de
   auditoría. El formulario genera un ID único y el API renombra un ID
   repetido con contenido nuevo (`aviso` en la respuesta) en vez de pisar.
9. **Métricas por período y por documento** (`/metricas?desde&hasta`,
   `/metricas/documentos`) y evento por documento enriquecido.
10. **Resumen para PDF/imagen**, lectura de archivos `.txt`/`.json`, MIME real
    de la imagen para el OCR (antes siempre `image/png`).
11. **Formulario reiniciable sin recargar**, resultado persistente, y cliente
    HTTP con sesión y reintentos.
12. Duplicados devuelven el resultado completo (antes solo la decisión);
    `ruff` y los tests ya no dependen del `.env` local.

Los 5 primeros puntos están cubiertos por la suite de tests (`pytest tests/`, ver
sección "Pruebas") y `ruff check .` pasa sin errores.



MIT — ver [LICENSE](LICENSE).
