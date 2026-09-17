"""
agente.nodos.alertas_urgentes

Nodo condicional del grafo (rama "Alerta Urgente", ver
`docs/diagrama_arquitectura.md`): se ejecuta cuando
`estado["resultado_score"].requiere_alerta_urgente` es True (es decir,
`resultado_clasificacion.nivel_urgencia == URGENTE`).

Guard de idempotencia: usa
`estado["notificacion_urgente_enviada"]` (ver `agente/estado.py`) para
garantizar que, si el grafo re-visita este nodo -- por ejemplo porque un
nodo posterior fuerza volver a pasar por la misma rama condicional tras un
reintento -- la notificación real (canal externo) se dispare como máximo
una vez por ejecución. Sin este guard, un reintento en `enrutador.py`
podría duplicar alertas hacia el personal clínico, lo cual es peor que no
reintentar en absoluto.

Envía la alerta a DOS canales en paralelo (hilos, ver
`concurrent.futures.ThreadPoolExecutor`): email (`NotificadorEmail`, SMTP)
y Slack (`NotificadorSlack`, Incoming Webhook). El destino de cada canal
NO viene del documento ni de la interfaz de envío: se resuelve en cada
invocación desde `agente.configuracion_alertas.RepositorioConfiguracionAlertas`,
una configuración administrable que un administrador actualiza una sola
vez (`frontend/panel_admin.py` / `PUT /configuracion/alertas`) y que se
sigue usando para todos los documentos urgentes hasta que alguien vuelva a
cambiarla -- no hay que reintroducir nada por cada documento procesado.

El canal real se abstrae detrás de `NotificadorUrgencias` (protocolo
estructural) para no acoplar este nodo a un proveedor concreto y para
poder mockearlo en `tests/test_agentes.py`.
"""

from __future__ import annotations

import logging
import os
import smtplib
from concurrent.futures import ThreadPoolExecutor
from email.message import EmailMessage
from typing import Any, Protocol, runtime_checkable

import requests

from agente.configuracion_alertas import RepositorioConfiguracionAlertas
from agente.estado import EstadoAgente

logger = logging.getLogger("mediflow.agente.nodos.alertas_urgentes")


@runtime_checkable
class NotificadorUrgencias(Protocol):
    """
    Contrato mínimo para enviar una alerta urgente por un canal concreto.
    `destino` es lo que cada canal necesita para saber "a dónde" (una
    dirección de email para `NotificadorEmail`, una URL de webhook para
    `NotificadorSlack`); si es None, la implementación debe omitir el
    envío sin lanzar excepción (ver `NotificadorEmail`/`NotificadorSlack`
    para el porqué: la ausencia de destino no es un fallo del canal en sí).
    """

    def notificar(self, documento_id: str, mensaje: str, destino: str | None = None) -> None: ...


class NotificadorConsola:
    """
    Implementación de respaldo: registra la alerta en el logger en vez de
    enviarla por un canal externo real. Se usa cuando no hay credenciales
    SMTP configuradas (ver `api/dependencias.py`) para que el nodo tenga
    un comportamiento determinista sin necesitar mocks explícitos.
    """

    def notificar(self, documento_id: str, mensaje: str, destino: str | None = None) -> None:
        logger.critical("ALERTA URGENTE [%s]: %s", documento_id, mensaje)


class NotificadorEmail:
    """
    Envía la alerta urgente por correo electrónico vía SMTP.

    Las credenciales del servidor SMTP (host/usuario/password) son
    configuración de infraestructura fija (env, ver `.env.example`); el
    destino (`destino`, la dirección de correo) NO se fija aquí -- se
    resuelve por invocación desde `ConfiguracionAlertas.email_destino`
    (ver `agente/configuracion_alertas.py`), así un administrador puede
    cambiarlo sin reiniciar el servicio.
    """

    def __init__(
        self,
        smtp_host: str | None = None,
        smtp_port: int | None = None,
        usuario: str | None = None,
        password: str | None = None,
        usar_tls: bool | None = None,
        remitente: str | None = None,
    ):
        self.smtp_host = smtp_host or os.getenv("SMTP_HOST", "")
        if not self.smtp_host:
            raise ValueError(
                "SMTP_HOST es obligatorio para instanciar NotificadorEmail "
                "(ver .env.example, sección SMTP)."
            )
        self.smtp_port = smtp_port if smtp_port is not None else int(os.getenv("SMTP_PORT", "587"))
        self.usuario = usuario if usuario is not None else os.getenv("SMTP_USER", "")
        self.password = password if password is not None else os.getenv("SMTP_PASSWORD", "")
        self.usar_tls = (
            usar_tls
            if usar_tls is not None
            else os.getenv("SMTP_USE_TLS", "true").strip().lower() != "false"
        )
        self.remitente = remitente or os.getenv("ALERTA_EMAIL_REMITENTE", self.usuario)

    def notificar(self, documento_id: str, mensaje: str, destino: str | None = None) -> None:
        if not destino:
            logger.warning(
                "Alerta urgente para %s sin email de destino configurado "
                "(ver ConfiguracionAlertas.email_destino); no se envía correo.",
                documento_id,
            )
            return

        correo = EmailMessage()
        correo["Subject"] = f"[MediFlow] Alerta urgente - Documento {documento_id}"
        correo["From"] = self.remitente
        correo["To"] = destino
        correo.set_content(mensaje)

        with smtplib.SMTP(self.smtp_host, self.smtp_port, timeout=10) as servidor:
            if self.usar_tls:
                servidor.starttls()
            if self.usuario and self.password:
                servidor.login(self.usuario, self.password)
            servidor.send_message(correo)

        logger.info(
            "Alerta urgente enviada por email a %s para documento %s.", destino, documento_id
        )


class NotificadorSlack:
    """
    Envía la alerta urgente a Slack vía un Incoming Webhook.

    A diferencia de `NotificadorEmail`, aquí no hay "credencial de
    transporte" separada del destino: la propia URL del webhook (`destino`)
    ya apunta al canal de Slack configurado del lado de Slack, y es en sí
    misma un secreto. Por eso no requiere nada en el constructor -- el
    destino se resuelve igual que el de `NotificadorEmail`, por invocación,
    desde `ConfiguracionAlertas.slack_webhook_url`.
    """

    def __init__(self, timeout_segundos: float = 10.0):
        self.timeout_segundos = timeout_segundos

    def notificar(self, documento_id: str, mensaje: str, destino: str | None = None) -> None:
        if not destino:
            logger.warning(
                "Alerta urgente para %s sin webhook de Slack configurado "
                "(ver ConfiguracionAlertas.slack_webhook_url); no se envía a Slack.",
                documento_id,
            )
            return

        respuesta = requests.post(destino, json={"text": mensaje}, timeout=self.timeout_segundos)
        respuesta.raise_for_status()
        logger.info("Alerta urgente enviada a Slack para documento %s.", documento_id)


def _construir_mensaje(estado: EstadoAgente) -> str:
    documento = estado["documento_normalizado"]
    clasificacion = estado.get("resultado_clasificacion")
    tipo = clasificacion.tipo_documento.value if clasificacion else "DESCONOCIDO"
    justificacion = clasificacion.justificacion if clasificacion else ""
    return (
        f"Documento {documento.documento_id} clasificado como {tipo} con "
        f"nivel de urgencia URGENTE. Justificación: {justificacion}"
    )


def construir_nodo_alertas_urgentes(
    repositorio_configuracion: RepositorioConfiguracionAlertas,
    notificador_email: NotificadorUrgencias | None = None,
    notificador_slack: NotificadorUrgencias | None = None,
):
    """
    Factory que cierra sobre `repositorio_configuracion` (obligatorio,
    inyectado desde `agente/grafo.py`) y los dos notificadores de canal
    (por defecto, `NotificadorConsola` para ambos si no se inyecta nada
    explícito -- placeholder funcional sin credenciales reales, mismo
    patrón de `agente/nodos/hitl.py`).
    """
    notificador_email_efectivo = notificador_email or NotificadorConsola()
    notificador_slack_efectivo = notificador_slack or NotificadorConsola()

    def nodo_alertas_urgentes(estado: EstadoAgente) -> dict[str, Any]:
        if estado.get("notificacion_urgente_enviada"):
            logger.debug(
                "Notificación urgente ya enviada para %s, se omite (guard de idempotencia).",
                estado["documento_normalizado"].documento_id,
            )
            return {}

        documento = estado["documento_normalizado"]
        mensaje = _construir_mensaje(estado)
        configuracion = repositorio_configuracion.obtener()

        errores_canales: dict[str, str] = {}

        def _intentar(nombre_canal: str, notificador: NotificadorUrgencias, destino: str | None) -> None:
            try:
                notificador.notificar(documento.documento_id, mensaje, destino=destino)
            except Exception as exc:
                errores_canales[nombre_canal] = str(exc)

        # Dos llamadas de red independientes (SMTP y HTTP a Slack): se
        # despachan en paralelo con hilos en vez de secuencialmente para
        # no duplicar la latencia de una por la otra.
        with ThreadPoolExecutor(max_workers=2) as ejecutor:
            futuro_email = ejecutor.submit(
                _intentar, "email", notificador_email_efectivo, configuracion.email_destino
            )
            futuro_slack = ejecutor.submit(
                _intentar,
                "slack",
                notificador_slack_efectivo,
                str(configuracion.slack_webhook_url) if configuracion.slack_webhook_url else None,
            )
            futuro_email.result()
            futuro_slack.result()

        if not errores_canales:
            return {"notificacion_urgente_enviada": True}

        errores = list(estado.get("errores", []))
        for canal, detalle in errores_canales.items():
            mensaje_error = f"Notificación urgente ({canal}) falló: {detalle}"
            logger.error("%s [documento=%s]", mensaje_error, documento.documento_id)
            errores.append(mensaje_error)

        if len(errores_canales) == 2:
            # Fallaron ambos canales: no se marca notificacion_urgente_enviada,
            # para que un futuro reintento del grafo pueda intentarlo de
            # nuevo en vez de quedar bloqueado por el guard.
            return {"errores": errores}

        # Al menos un canal SÍ tuvo éxito: la alerta llegó por algún medio,
        # así que se marca como enviada (evita reintentos que duplicarían
        # ese canal exitoso) y se deja constancia del canal que falló en
        # `errores` para auditoría.
        return {"notificacion_urgente_enviada": True, "errores": errores}

    return nodo_alertas_urgentes
