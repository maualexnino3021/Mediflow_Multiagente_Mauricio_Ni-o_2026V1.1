"""
frontend.triaje

Panel Streamlit de triaje: muestra el resumen de métricas agregadas
(`GET /metricas`, ver `metricas/agregador.py`) y permite enviar un
documento de prueba al pipeline (`POST /documentos`) sin usar curl/Postman,
útil para la demo del hackathon.

Arranque local:

    streamlit run frontend/triaje.py

En producción corre como el servicio systemd `mediflow-frontend` (ver
`despliegue.yml`).
"""

from __future__ import annotations

import streamlit as st
from utils_frontend import (
    COLOR_POR_DECISION,
    enviar_documento,
    formatear_porcentaje,
    obtener_metricas,
)

st.set_page_config(page_title="MediFlow - Triaje", page_icon="🩺", layout="wide")

st.title("🩺 MediFlow — Panel de Triaje")
st.caption(
    "Pipeline de triaje documental clínico: ingesta multimodal, "
    "clasificación/extracción vía LLM y enrutamiento automático o "
    "hacia auditoría humana."
)

col_izquierda, col_derecha = st.columns([2, 1])

with col_izquierda:
    st.subheader("Métricas agregadas")
    if st.button("🔄 Actualizar métricas"):
        st.rerun()

    try:
        resumen = obtener_metricas()
    except Exception as exc:
        st.error(f"No se pudo obtener métricas del API ({exc}). ¿Está corriendo `uvicorn api.main:app`?")
        resumen = None

    if resumen:
        if resumen["total_documentos"] == 0:
            st.info("Todavía no se ha procesado ningún documento.")
        else:
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Documentos procesados", resumen["total_documentos"])
            m2.metric("% Automático", formatear_porcentaje(resumen["porcentaje_automatico"]))
            m3.metric(
                "% Auditoría humana", formatear_porcentaje(resumen["porcentaje_auditoria_humana"])
            )
            m4.metric(
                "% Alerta urgente", formatear_porcentaje(resumen["porcentaje_alerta_urgente"])
            )

            m5, m6, m7 = st.columns(3)
            m5.metric("Latencia p50", f"{resumen['latencia_p50_segundos']:.2f}s")
            m6.metric("Latencia p95", f"{resumen['latencia_p95_segundos']:.2f}s")
            m7.metric(
                "Tasa de acuerdo entre agentes",
                formatear_porcentaje(resumen["tasa_acuerdo_agentes"]),
            )

            st.subheader("Distribución por tipo de documento")
            if resumen["por_tipo_documento"]:
                st.bar_chart(resumen["por_tipo_documento"])
            else:
                st.caption("Sin datos suficientes todavía.")

with col_derecha:
    st.subheader("Enviar documento de prueba")
    with st.form("form_envio_documento"):
        documento_id = st.text_input("ID del documento", value="DOC-CLIN-2026-0001")
        canal_origen = st.text_input("Canal de origen", value="Guardia_Emergencias")
        tipo_archivo = st.selectbox("Tipo de archivo", ["TEXTO", "JSON", "PDF", "IMAGEN"])
        texto = st.text_area(
            "Texto del documento (para TEXTO/JSON)",
            height=200,
            placeholder="Pegue aquí el contenido del documento clínico...",
        )
        enviado = st.form_submit_button("Enviar al pipeline")

    if enviado:
        payload = {
            "documento_id": documento_id,
            "tipo_archivo": tipo_archivo,
            "documento_texto": texto or None,
            "canal_origen": canal_origen,
        }
        try:
            with st.spinner("Procesando documento a través del grafo de agentes..."):
                resultado = enviar_documento(payload)
        except Exception as exc:
            st.error(f"Falló el envío: {exc}")
        else:
            tipo_decision = resultado["decision"]["tipo"]
            color = COLOR_POR_DECISION.get(tipo_decision, "#6b7280")
            st.markdown(
                f"### Decisión: <span style='color:{color}'>{tipo_decision}</span>",
                unsafe_allow_html=True,
            )
            if resultado["ya_procesado_previamente"]:
                st.info("Este documento (mismo contenido) ya había sido procesado antes.")
            st.json(resultado)
