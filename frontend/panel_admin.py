"""
frontend.panel_admin

Panel Streamlit de administración: permite fijar a dónde se envían las
alertas urgentes (email + Slack, en paralelo, ver
`agente/nodos/alertas_urgentes.py`) sin necesidad de reintroducirlos cada
vez que se procesa un documento. Un administrador los configura aquí una
sola vez; el valor persiste en OCI Object Storage
(`GET`/`PUT /configuracion/alertas`, ver `api/rutas_configuracion.py`,
`agente/configuracion_alertas.py`) y se sigue usando para todos los
documentos que resulten URGENTE hasta que alguien vuelva a cambiarlo desde
aquí.

Este panel NO tiene autenticación propia (fuera de alcance del hackathon,
ver README "Diseño y decisiones clave"): en un despliegue real debería
protegerse -- por ejemplo detrás del mismo mecanismo de acceso que el
resto de la instancia OCI Compute, o añadiendo un login básico antes de
exponerlo públicamente.

Arranque local:

    streamlit run frontend/panel_admin.py --server.port 8503

(puerto distinto al de `triaje.py`/`panel_hitl.py` si se corren los tres
localmente a la vez).
"""

from __future__ import annotations

import streamlit as st
from utils_frontend import actualizar_configuracion_alertas, obtener_configuracion_alertas

st.set_page_config(page_title="MediFlow - Administración", page_icon="⚙️", layout="centered")

st.title("⚙️ MediFlow — Administración de Alertas Urgentes")
st.caption(
    "Destinos de la alerta urgente (email + Slack, se envían en paralelo). "
    "Se guardan una sola vez y se usan para todos los documentos URGENTE "
    "hasta que se vuelvan a cambiar aquí -- no hace falta reintroducirlos "
    "por cada documento."
)

try:
    configuracion_actual = obtener_configuracion_alertas()
except Exception as exc:
    st.error(f"No se pudo obtener la configuración actual ({exc}).")
    configuracion_actual = {}

email_actual = configuracion_actual.get("email_destino") or ""
slack_actual = configuracion_actual.get("slack_webhook_url") or ""
actualizado_por_previo = configuracion_actual.get("actualizado_por")
actualizado_en_previo = configuracion_actual.get("actualizado_en")

if actualizado_por_previo:
    st.info(
        f"Configuración actual establecida por **{actualizado_por_previo}** "
        f"el {actualizado_en_previo}."
    )
else:
    st.info(
        "Todavía no se guardó ninguna configuración en OCI; se están "
        "usando (si existen) los valores por defecto de entorno "
        "`ALERTA_EMAIL_DESTINO_DEFAULT` / `ALERTA_SLACK_WEBHOOK_URL_DEFAULT`."
    )

with st.form("form_configuracion_alertas"):
    email_destino = st.text_input(
        "Email de destino para alertas urgentes",
        value=email_actual,
        placeholder="auditor@hospital.com",
        help="Se envía por SMTP (ver SMTP_HOST y variables relacionadas en el servidor). Dejar vacío para desactivar este canal.",
    )
    slack_webhook_url = st.text_input(
        "Webhook de Slack para alertas urgentes",
        value=slack_actual,
        placeholder="https://hooks.slack.com/services/...",
        help="Incoming Webhook del canal de Slack donde deben llegar las alertas. Dejar vacío para desactivar este canal.",
    )
    actualizado_por = st.text_input(
        "Tu nombre o usuario (queda registrado como quién hizo el cambio)",
        placeholder="ej. mauricio.nino",
    )
    guardar = st.form_submit_button("💾 Guardar configuración")

if guardar:
    if not actualizado_por.strip():
        st.error("Indica tu nombre o usuario antes de guardar (queda en el registro de auditoría).")
    else:
        try:
            nueva_configuracion = actualizar_configuracion_alertas(
                email_destino=email_destino.strip() or None,
                slack_webhook_url=slack_webhook_url.strip() or None,
                actualizado_por=actualizado_por.strip(),
            )
        except Exception as exc:
            st.error(f"No se pudo guardar la configuración ({exc}).")
        else:
            st.success("Configuración guardada. Se aplica a partir de ahora a todos los documentos URGENTE.")
            st.json(nueva_configuracion)
