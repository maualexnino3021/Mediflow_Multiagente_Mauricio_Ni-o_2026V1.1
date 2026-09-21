"""
frontend.utils_frontend

Utilidades compartidas entre `app.py` (interfaz única), y los paneles
antiguos `triaje.py` / `panel_hitl.py` / `panel_admin.py`: un cliente HTTP
delgado hacia el API de MediFlow (`api/main.py`) y helpers de formato.

Todos hablan con el API por HTTP (no importan `agente`/`ingesta`
directamente) para poder correr en un proceso Streamlit separado del
proceso `uvicorn` (ver `despliegue.yml`, que los corre como dos servicios
systemd distintos: `mediflow-api` y `mediflow-frontend`).

Conexión persistente (corrección de revisión): antes cada llamada hacía un
`requests.get/post` suelto, es decir, abría una conexión TCP nueva cada vez y
fallaba al primer corte (p. ej. el API reiniciándose por `--reload` justo
entre dos envíos). Ahora todas las llamadas comparten una `requests.Session`
por hilo, con keep-alive y reintentos con espera SOLO ante errores de
conexión (el request no llegó al servidor, así que reintentar es seguro y no
duplica alertas ni gasto de LLM) y ante 502/503/504 en los métodos idempotentes.
"""

from __future__ import annotations

import os
import threading
import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

API_BASE_URL = os.getenv("MEDIFLOW_API_URL", "http://localhost:8000")

# Procesar un PDF de varias páginas con OCR + 2 llamadas al LLM puede tardar
# bastante más que 2 minutos: el tiempo de lectura es configurable.
TIMEOUT_CONEXION = 10
TIMEOUT_ENVIO = int(os.getenv("MEDIFLOW_TIMEOUT_ENVIO", "300"))
TIMEOUT_CONSULTA = 15

# Colores por tipo de decisión, reutilizados en ambos paneles para que el
# código de colores sea consistente entre el panel de triaje y el de HITL.
COLOR_POR_DECISION = {
    "AUTOMATICO": "#16a34a",
    "AUDITORIA_HUMANA": "#d97706",
    "ALERTA_URGENTE": "#dc2626",
}

PERIODOS = ["Hoy", "Últimos 7 días", "Últimos 30 días", "Todo el histórico", "Rango personalizado"]


class ErrorClienteAPI(Exception):
    """Se lanza cuando una llamada al API de MediFlow falla."""


# --------------------------------------------------------------------------
# Sesión HTTP persistente (una por hilo: Streamlit atiende cada sesión de
# navegador en su propio hilo y `requests.Session` no es thread-safe).
# --------------------------------------------------------------------------
_local = threading.local()


def _crear_sesion(reintentos: bool = True) -> requests.Session:
    sesion = requests.Session()
    if reintentos:
        politica = Retry(
            total=4,
            connect=4,  # el request no llegó al servidor: reintentar es seguro en cualquier método
            read=2,  # solo aplica a métodos idempotentes (GET/PUT/...), nunca a POST
            status=2,
            backoff_factor=0.7,  # 0.7s, 1.4s, 2.8s...: cubre un reinicio rápido del API
            status_forcelist=(502, 503, 504),
            allowed_methods=frozenset({"GET", "HEAD", "OPTIONS", "PUT"}),
            raise_on_status=False,
        )
        sesion.mount("http://", HTTPAdapter(max_retries=politica, pool_maxsize=4))
        sesion.mount("https://", HTTPAdapter(max_retries=politica, pool_maxsize=4))
    return sesion


def obtener_sesion() -> requests.Session:
    """Sesión (keep-alive + reintentos) del hilo actual, creada una sola vez."""
    if getattr(_local, "sesion", None) is None:
        _local.sesion = _crear_sesion()
    return _local.sesion


def _mensaje_error(respuesta: requests.Response) -> str:
    """Extrae el `detail` que devuelve FastAPI en vez del mensaje genérico de requests."""
    try:
        detalle = respuesta.json().get("detail")
        if detalle:
            return f"{respuesta.status_code}: {detalle}"
    except Exception:
        pass
    return f"{respuesta.status_code} {respuesta.reason}"


def _solicitar(metodo: str, ruta: str, *, timeout: Any = None, **kwargs: Any) -> Any:
    try:
        respuesta = obtener_sesion().request(
            metodo,
            f"{API_BASE_URL}{ruta}",
            timeout=timeout or (TIMEOUT_CONEXION, TIMEOUT_CONSULTA),
            **kwargs,
        )
    except requests.exceptions.ConnectionError as exc:
        raise ErrorClienteAPI(
            f"No hay conexión con el API en {API_BASE_URL} (¿está corriendo "
            "`uvicorn api.main:app`?). Sus datos siguen en el formulario: "
            "puede reintentar."
        ) from exc
    except requests.exceptions.Timeout as exc:
        raise ErrorClienteAPI(
            "El API tardó demasiado en responder. El documento pudo haberse "
            "procesado igualmente: revise las métricas antes de reenviarlo."
        ) from exc
    if not respuesta.ok:
        raise ErrorClienteAPI(_mensaje_error(respuesta))
    return respuesta.json()


def api_disponible() -> bool:
    """Chequeo rápido (sin reintentos) de `/health`, para el indicador de conexión."""
    try:
        r = requests.get(f"{API_BASE_URL}/health", timeout=3)
        return r.ok
    except requests.exceptions.RequestException:
        return False


# --------------------------------------------------------------------------
# Períodos de tiempo para las métricas
# --------------------------------------------------------------------------
def _a_iso_utc(valor: datetime) -> str:
    return valor.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def rango_periodo(
    periodo: str,
    ahora: datetime | None = None,
    personalizado: tuple[date, date] | None = None,
) -> tuple[str | None, str | None]:
    """
    Convierte el período elegido en `(desde, hasta)` ISO 8601 en UTC (o None
    para "sin límite"). Los días se cuentan en la hora LOCAL de quien usa el
    panel (medianoche local, no UTC) para que "Hoy" signifique su hoy.
    """
    ahora_local = ahora if ahora is not None else datetime.now().astimezone()
    zona = ahora_local.tzinfo

    def inicio(dia: date) -> datetime:
        return datetime.combine(dia, time.min, tzinfo=zona)

    def fin(dia: date) -> datetime:
        return datetime.combine(dia, time.max, tzinfo=zona)

    hoy = ahora_local.date()
    if periodo == "Hoy":
        return _a_iso_utc(inicio(hoy)), _a_iso_utc(fin(hoy))
    if periodo == "Últimos 7 días":
        return _a_iso_utc(inicio(hoy - timedelta(days=6))), _a_iso_utc(fin(hoy))
    if periodo == "Últimos 30 días":
        return _a_iso_utc(inicio(hoy - timedelta(days=29))), _a_iso_utc(fin(hoy))
    if periodo == "Rango personalizado" and personalizado:
        d1, d2 = sorted(personalizado)
        return _a_iso_utc(inicio(d1)), _a_iso_utc(fin(d2))
    return None, None  # "Todo el histórico"


def a_hora_local(iso_utc: str | None) -> datetime | None:
    """`registrado_en` (UTC, ISO) -> datetime en la zona horaria local; None si no se puede leer."""
    if not iso_utc:
        return None
    try:
        return datetime.fromisoformat(iso_utc).astimezone()
    except ValueError:
        return None


def generar_id_documento() -> str:
    """
    ID único por documento (fecha-hora local + sufijo aleatorio). Antes el
    formulario traía siempre `DOC-CLIN-2026-0001`, así que todos los
    documentos se llamaban igual y se pisaban entre sí en recibidos/ y en la
    cola de auditoría humana.
    """
    return f"DOC-CLIN-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8].upper()}"


# --------------------------------------------------------------------------
# Llamadas al API
# --------------------------------------------------------------------------
def _params_periodo(desde: str | None, hasta: str | None) -> dict[str, str]:
    params: dict[str, str] = {}
    if desde:
        params["desde"] = desde
    if hasta:
        params["hasta"] = hasta
    return params


def obtener_metricas(desde: str | None = None, hasta: str | None = None) -> dict[str, Any]:
    return _solicitar("GET", "/metricas", params=_params_periodo(desde, hasta))


def obtener_metricas_por_documento(
    desde: str | None = None, hasta: str | None = None
) -> list[dict[str, Any]]:
    return _solicitar("GET", "/metricas/documentos", params=_params_periodo(desde, hasta))


def obtener_cola_auditoria_humana() -> list[dict[str, Any]]:
    return _solicitar("GET", "/metricas/auditoria-humana")


def resolver_item_auditoria_humana(
    documento_id: str, estado_revision: str, notas: str | None = None
) -> dict[str, Any]:
    return _solicitar(
        "POST",
        f"/metricas/auditoria-humana/{documento_id}/resolver",
        json={"estado_revision": estado_revision, "notas": notas or ""},
    )


def enviar_documento(payload: dict[str, Any]) -> dict[str, Any]:
    return _solicitar(
        "POST", "/documentos", json=payload, timeout=(TIMEOUT_CONEXION, TIMEOUT_ENVIO)
    )


def obtener_configuracion_alertas() -> dict[str, Any]:
    return _solicitar("GET", "/configuracion/alertas")


def actualizar_configuracion_alertas(
    email_destino: str | None, slack_webhook_url: str | None, actualizado_por: str
) -> dict[str, Any]:
    return _solicitar(
        "PUT",
        "/configuracion/alertas",
        json={
            "email_destino": email_destino or None,
            "slack_webhook_url": slack_webhook_url or None,
            "actualizado_por": actualizado_por,
        },
    )


def obtener_estado_alertas() -> dict[str, Any]:
    return _solicitar("GET", "/configuracion/alertas/estado")


def probar_alertas() -> dict[str, str]:
    return _solicitar(
        "POST", "/configuracion/alertas/probar", timeout=(TIMEOUT_CONEXION, 45)
    )


def formatear_porcentaje(valor: float) -> str:
    return f"{valor:.1f}%"
