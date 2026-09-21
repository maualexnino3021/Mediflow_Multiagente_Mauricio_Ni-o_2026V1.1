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

Trazabilidad del envío (corrección de revisión): antes, un canal sin destino
configurado (p. ej. `ALERTA_EMAIL_DESTINO_DEFAULT` vacío y nada guardado en
Administración) se omitía en silencio -- el documento quedaba marcado como
"alerta enviada" sin que nada hubiera salido a ningún lado, y nadie podía
verlo. Ahora `despachar_notificaciones()` devuelve el resultado REAL por
canal (`enviado` / `omitido: sin destino configurado` / `fallo: ...` /
`solo log`), el nodo lo publica en `estado["resultado_notificaciones"]`
(llega a la respuesta de `POST /documentos` y a las métricas del documento)
y, si ningún canal entregó la alerta, deja constancia en `errores`.
"""

from __future__ import annotations

import logging
import os
import smtplib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.message import EmailMessage
from typing import Any, Protocol, runtime_checkable

import requests

from agente.configuracion_alertas import ConfiguracionAlertas, RepositorioConfiguracionAlertas
from agente.estado import EstadoAgente

logger = logging.getLogger("mediflow.agente.nodos.alertas_urgentes")

CANAL_EMAIL = "email"
CANAL_SLACK = "slack"

# Resultado de un canal cuando el mensaje realmente salió hacia su destino.
RESULTADO_ENVIADO = "enviado"

# Prefijos de mensaje que `NotificadorEmail` usa para rotular el asunto del
# correo sin cambiar la firma `notificar(documento_id, mensaje, destino)`
# (los dobles de tests y el protocolo `NotificadorUrgencias` dependen de ella).
PREFIJO_AUDITORIA = "AUDITORÍA HUMANA:"
PREFIJO_PRUEBA = "PRUEBA:"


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

        if mensaje.startswith(PREFIJO_AUDITORIA):
            asunto = f"[MediFlow] Revisión humana requerida - Documento {documento_id}"
        elif mensaje.startswith(PREFIJO_PRUEBA):
            asunto = "[MediFlow] Prueba de alertas"
        else:
            asunto = f"[MediFlow] Alerta urgente - Documento {documento_id}"

        correo = EmailMessage()
        correo["Subject"] = asunto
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


def detalles_documento(estado: EstadoAgente) -> str:
    """
    Líneas de contexto (paciente, canal de origen, resumen) que se agregan a
    las notificaciones para que quien las recibe entienda el caso sin abrir
    la aplicación -- mismo espíritu del `notificacion_generada.mensaje` del
    ejemplo del enunciado ("...para el paciente X en Guardia de Emergencias").
    Devuelve "" si no hay nada que agregar.
    """
    documento = estado["documento_normalizado"]
    datos = estado.get("datos_extraidos")
    lineas: list[str] = []

    paciente = datos.paciente.nombre_completo if datos and datos.paciente else None
    if paciente:
        lineas.append(f"Paciente: {paciente}")
    lineas.append(f"Canal de origen: {documento.metadata.canal_origen}")
    if datos and datos.resumen:
        lineas.append(f"Resumen: {datos.resumen}")
    return "\n" + "\n".join(lineas) if lineas else ""


def _construir_mensaje(estado: EstadoAgente) -> str:
    documento = estado["documento_normalizado"]
    clasificacion = estado.get("resultado_clasificacion")
    tipo = clasificacion.tipo_documento.value if clasificacion else "DESCONOCIDO"
    justificacion = clasificacion.justificacion if clasificacion else ""
    return (
        f"ALERTA URGENTE: Documento {documento.documento_id} clasificado como {tipo} con "
        f"nivel de urgencia URGENTE. Justificación: {justificacion}"
        f"{detalles_documento(estado)}"
    )


def despachar_notificaciones(
    documento_id: str,
    mensaje: str,
    configuracion: ConfiguracionAlertas,
    notificador_email: NotificadorUrgencias,
    notificador_slack: NotificadorUrgencias,
) -> tuple[dict[str, str], dict[str, str]]:
    """
    Envía `mensaje` por email y Slack EN PARALELO (hilos) y devuelve
    `(resultados, errores_canales)`:

      - `resultados[canal]` es siempre uno de: `"enviado"`,
        `"omitido: sin destino configurado"`, `"solo log (canal real no
        configurado)"` (notificador de consola) o `"fallo: <detalle>"`.
      - `errores_canales[canal]` solo contiene los canales que lanzaron
        excepción (el detalle crudo).

    Siempre se invoca a AMBOS notificadores, incluso si el destino es None:
    cada notificador decide por sí mismo qué hacer sin destino (ver
    `NotificadorEmail`/`NotificadorSlack`, que lo registran en el log y no
    envían). Aquí solo se interpreta el resultado para poder informarlo.
    """
    resultados: dict[str, str] = {}
    errores_canales: dict[str, str] = {}

    def _intentar(nombre_canal: str, notificador: NotificadorUrgencias, destino: str | None) -> None:
        try:
            notificador.notificar(documento_id, mensaje, destino=destino)
        except Exception as exc:
            errores_canales[nombre_canal] = str(exc)
            resultados[nombre_canal] = f"fallo: {exc}"
            return

        if isinstance(notificador, NotificadorConsola):
            resultados[nombre_canal] = "solo log (canal real no configurado)"
        elif not destino:
            resultados[nombre_canal] = "omitido: sin destino configurado"
        else:
            resultados[nombre_canal] = RESULTADO_ENVIADO

    # Dos llamadas de red independientes (SMTP y HTTP a Slack): se
    # despachan en paralelo con hilos en vez de secuencialmente para
    # no duplicar la latencia de una por la otra.
    with ThreadPoolExecutor(max_workers=2) as ejecutor:
        futuro_email = ejecutor.submit(
            _intentar, CANAL_EMAIL, notificador_email, configuracion.email_destino
        )
        futuro_slack = ejecutor.submit(
            _intentar,
            CANAL_SLACK,
            notificador_slack,
            str(configuracion.slack_webhook_url) if configuracion.slack_webhook_url else None,
        )
        futuro_email.result()
        futuro_slack.result()

    return resultados, errores_canales


def enviar_notificacion_de_prueba(
    configuracion: ConfiguracionAlertas,
    notificador_email: NotificadorUrgencias,
    notificador_slack: NotificadorUrgencias,
) -> dict[str, str]:
    """
    Envía un mensaje de prueba por ambos canales usando la configuración
    vigente y devuelve el resultado por canal (mismo formato que
    `despachar_notificaciones`). Lo usa `POST /configuracion/alertas/probar`
    para que un administrador verifique SMTP/Slack sin tener que procesar un
    documento urgente real.
    """
    ahora = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    mensaje = (
        f"{PREFIJO_PRUEBA} mensaje de prueba de MediFlow ({ahora}). "
        "Si lo recibes, este canal de alertas está bien configurado."
    )
    resultados, _ = despachar_notificaciones(
        "PRUEBA", mensaje, configuracion, notificador_email, notificador_slack
    )
    return resultados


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

        resultados, errores_canales = despachar_notificaciones(
            documento.documento_id,
            mensaje,
            configuracion,
            notificador_email_efectivo,
            notificador_slack_efectivo,
        )
        salida: dict[str, Any] = {"resultado_notificaciones": resultados}

        if not errores_canales:
            if RESULTADO_ENVIADO not in resultados.values():
                # Ningún canal falló, pero tampoco salió nada hacia nadie (sin
                # destino configurado / solo log): hay que decirlo, porque
                # antes esto pasaba en silencio y parecía un envío exitoso.
                detalle = "; ".join(f"{canal}: {res}" for canal, res in resultados.items())
                mensaje_error = (
                    "Alerta urgente NO entregada: ningún canal tiene un destino real "
                    f"activo ({detalle}). Configure el email/webhook en Administración "
                    "o en ALERTA_EMAIL_DESTINO_DEFAULT / ALERTA_SLACK_WEBHOOK_URL_DEFAULT."
                )
                logger.error("%s [documento=%s]", mensaje_error, documento.documento_id)
                salida["errores"] = [*estado.get("errores", []), mensaje_error]
            salida["notificacion_urgente_enviada"] = True
            return salida

        errores = list(estado.get("errores", []))
        for canal, detalle in errores_canales.items():
            mensaje_error = f"Notificación urgente ({canal}) falló: {detalle}"
            logger.error("%s [documento=%s]", mensaje_error, documento.documento_id)
            errores.append(mensaje_error)
        salida["errores"] = errores

        if len(errores_canales) == 2:
            # Fallaron ambos canales: no se marca notificacion_urgente_enviada,
            # para que un futuro reintento del grafo pueda intentarlo de
            # nuevo en vez de quedar bloqueado por el guard.
            return salida

        # Al menos un canal NO lanzó excepción: la alerta se despachó por
        # algún medio, así que se marca como enviada (evita reintentos que
        # duplicarían ese canal) y se deja constancia del canal que falló en
        # `errores` para auditoría.
        salida["notificacion_urgente_enviada"] = True
        return salida

    return nodo_alertas_urgentes
