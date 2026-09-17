"""
frontend.panel_hitl

Panel Streamlit de auditoría humana (HITL): lista los documentos
encolados en `/auditoria_humana/*.json` (ver `agente/nodos/hitl.py`,
expuestos vía `GET /metricas/auditoria-humana`) y permite a un auditor
aprobar, rechazar o marcar como corregido cada item
(`POST /metricas/auditoria-humana/{id}/resolver`).

Arranque local:

    streamlit run frontend/panel_hitl.py --server.port 8502

(puerto distinto al de `triaje.py` si se corren ambos localmente a la vez).
"""

from __future__ import annotations

import streamlit as st
from utils_frontend import (
    obtener_cola_auditoria_humana,
    resolver_item_auditoria_humana,
)

st.set_page_config(page_title="MediFlow - Auditoría Humana", page_icon="🧑‍⚕️", layout="wide")

st.title("🧑‍⚕️ MediFlow — Auditoría Humana (HITL)")
st.caption(
    "Documentos que el Agente de Score marcó con completitud o confianza "
    "insuficiente para el camino automático."
)

if st.button("🔄 Actualizar cola"):
    st.rerun()

try:
    items = obtener_cola_auditoria_humana()
except Exception as exc:
    st.error(f"No se pudo obtener la cola de auditoría humana ({exc}).")
    items = []

pendientes = [i for i in items if i.get("estado_revision") == "PENDIENTE"]
resueltos = [i for i in items if i.get("estado_revision") != "PENDIENTE"]

st.metric("Pendientes de revisión", len(pendientes))

if not pendientes:
    st.success("No hay documentos pendientes de auditoría humana. 🎉")

for item in pendientes:
    clasificacion = item.get("clasificacion") or {}
    datos_extraidos = item.get("datos_extraidos") or {}
    score = item.get("score") or {}
    paciente = datos_extraidos.get("paciente") or {}

    nivel_urgencia = clasificacion.get("nivel_urgencia", "DESCONOCIDO")
    color = "#dc2626" if nivel_urgencia == "URGENTE" else "#d97706"

    with st.expander(
        f"📄 {item['documento_id']} — {clasificacion.get('tipo_documento', 'OTRO')} "
        f"({nivel_urgencia})"
    ):
        col_a, col_b = st.columns(2)

        with col_a:
            st.markdown(f"**Nivel de urgencia:** :{'red' if nivel_urgencia == 'URGENTE' else 'orange'}[{nivel_urgencia}]")
            st.markdown(f"**Confianza clasificador:** {clasificacion.get('confianza', 0):.2f}")
            st.markdown(f"**Score global:** {score.get('score_confianza_global', 0):.2f}")
            st.markdown(f"**Campos críticos completos:** {score.get('campos_criticos_completos')}")
            st.markdown("**Razones del score:**")
            for razon in score.get("razones", []):
                st.markdown(f"- {razon}")

        with col_b:
            st.markdown(f"**Paciente:** {paciente.get('nombre_completo') or '_(sin identificar)_'}")
            st.markdown(f"**Documento:** {paciente.get('numero_documento') or '_(faltante)_'}")
            st.markdown("**Campos faltantes:**")
            faltantes = datos_extraidos.get("campos_faltantes") or []
            if faltantes:
                for campo in faltantes:
                    st.markdown(f"- {campo}")
            else:
                st.markdown("_(ninguno)_")

        with st.expander("Ver Markdown normalizado completo"):
            st.text(item.get("markdown_normalizado", ""))

        notas = st.text_area("Notas del auditor", key=f"notas_{item['documento_id']}")
        c1, c2, c3 = st.columns(3)
        if c1.button("✅ Aprobar", key=f"aprobar_{item['documento_id']}"):
            resolver_item_auditoria_humana(item["documento_id"], "APROBADO", notas)
            st.rerun()
        if c2.button("✏️ Marcar corregido", key=f"corregido_{item['documento_id']}"):
            resolver_item_auditoria_humana(item["documento_id"], "CORREGIDO", notas)
            st.rerun()
        if c3.button("❌ Rechazar", key=f"rechazar_{item['documento_id']}"):
            resolver_item_auditoria_humana(item["documento_id"], "RECHAZADO", notas)
            st.rerun()

if resueltos:
    st.subheader(f"Resueltos recientemente ({len(resueltos)})")
    st.dataframe(
        [
            {
                "documento_id": i["documento_id"],
                "estado": i.get("estado_revision"),
                "tipo_documento": (i.get("clasificacion") or {}).get("tipo_documento"),
            }
            for i in resueltos
        ]
    )
