"""
frontend.app

MediFlow — interfaz única. Reemplaza los tres paneles separados
(triaje.py, panel_hitl.py, panel_admin.py) por una sola app Streamlit,
con navegación interna, para no depender de 3 puertos/servicios
distintos. Conserva toda la funcionalidad de los tres:

  - Triaje: cargar un documento (TEXTO/JSON pegado, o PDF/IMAGEN real
    vía carga de archivo) y ver el resultado del pipeline + métricas.
  - Auditoría Humana (HITL): cola de documentos con confianza
    insuficiente, con acciones de aprobar/corregir/rechazar.
  - Administración: destino de alertas urgentes (email/Slack),
    protegido con contraseña de administrador (ADMIN_PASSWORD en .env).

Arranque local (un solo puerto, un solo proceso):

    streamlit run frontend/app.py
"""

from __future__ import annotations

import base64
import hmac
import json
import os
from datetime import date, timedelta

import streamlit as st
from dotenv import load_dotenv

# python-dotenv está en requirements.txt pero el resto del proyecto nunca
# lo invoca (uvicorn necesita `--env-file .env` a mano por la misma
# razón). Lo cargamos aquí explícitamente para que ADMIN_PASSWORD y
# MEDIFLOW_API_URL se lean del .env sin pasos extra al arrancar streamlit.
load_dotenv()

from utils_frontend import (  # noqa: E402
    COLOR_POR_DECISION,
    PERIODOS,
    a_hora_local,
    actualizar_configuracion_alertas,
    api_disponible,
    enviar_documento,
    formatear_porcentaje,
    generar_id_documento,
    obtener_cola_auditoria_humana,
    obtener_configuracion_alertas,
    obtener_estado_alertas,
    obtener_metricas,
    obtener_metricas_por_documento,
    probar_alertas,
    rango_periodo,
    resolver_item_auditoria_humana,
)

ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")

st.set_page_config(
    page_title="MediFlow",
    page_icon="🩺",
    layout="wide",
    initial_sidebar_state="expanded",
)

# --------------------------------------------------------------------------
# Estilo: panel de instrumentos clínico — azul eléctrico / plateado / dorado
# --------------------------------------------------------------------------
st.markdown(
    """
<style>
@import url('https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@500;600;700&family=Inter:wght@400;500;600&display=swap');

:root {
  --mf-fondo: #0A0F24;
  --mf-superficie: #121B3E;
  --mf-superficie-alta: #182552;
  --mf-azul: #2F6BFF;
  --mf-azul-claro: #6E97FF;
  --mf-plateado: #C7CEE0;
  --mf-plateado-tenue: #8C96B4;
  --mf-dorado: #D4AF6A;
  --mf-dorado-claro: #E8C989;
  --mf-urgente: #E5484D;
  --mf-borde: rgba(199, 206, 224, 0.18);
}

html, body, [class*="css"] { font-family: 'Inter', sans-serif; }

.stApp {
  background:
    radial-gradient(1200px 600px at 85% -10%, rgba(47,107,255,0.16), transparent 60%),
    radial-gradient(900px 500px at -10% 110%, rgba(212,175,106,0.10), transparent 55%),
    var(--mf-fondo);
  color: var(--mf-plateado);
}

h1, h2, h3, h4 {
  font-family: 'Space Grotesk', sans-serif;
  color: #F2F4FA;
  letter-spacing: -0.01em;
}

p, span, label, li, .stMarkdown, .stCaption, div[data-testid="stMetricLabel"] {
  color: var(--mf-plateado) !important;
}

/* Cabecera de marca */
.mf-encabezado {
  display: flex;
  align-items: center;
  gap: 0.9rem;
  padding: 1.1rem 1.4rem;
  margin-bottom: 1.6rem;
  background: linear-gradient(120deg, var(--mf-superficie) 0%, var(--mf-superficie-alta) 100%);
  border: 1px solid var(--mf-borde);
  border-left: 3px solid var(--mf-dorado);
  border-radius: 6px;
}
.mf-encabezado .mf-icono {
  font-size: 2rem;
  filter: drop-shadow(0 0 10px rgba(47,107,255,0.55));
}
.mf-encabezado .mf-titulo {
  font-family: 'Space Grotesk', sans-serif;
  font-size: 1.5rem;
  font-weight: 700;
  color: #F2F4FA;
  line-height: 1.15;
}
.mf-encabezado .mf-subtitulo {
  font-size: 0.92rem;
  color: var(--mf-plateado-tenue);
}

/* Tarjetas de contenido */
.mf-tarjeta {
  background: var(--mf-superficie);
  border: 1px solid var(--mf-borde);
  border-radius: 6px;
  padding: 1.25rem 1.35rem;
  margin-bottom: 1rem;
}
.mf-tarjeta-urgente { border-left: 3px solid var(--mf-urgente); }
.mf-tarjeta-oro { border-left: 3px solid var(--mf-dorado); }
.mf-tarjeta-azul { border-left: 3px solid var(--mf-azul); }

/* Sidebar */
section[data-testid="stSidebar"] {
  background: #080C1C;
  border-right: 1px solid var(--mf-borde);
}
section[data-testid="stSidebar"] * { color: var(--mf-plateado) !important; }

/* Inputs: texto legible sobre fondo oscuro, ancho contenido en su caja */
div[data-baseweb="input"] input,
div[data-baseweb="textarea"] textarea,
div[data-baseweb="select"] > div {
  background-color: var(--mf-superficie-alta) !important;
  color: #F2F4FA !important;
  border: 1px solid var(--mf-borde) !important;
  border-radius: 4px !important;
}
div[data-testid="stFileUploaderDropzone"] {
  background-color: var(--mf-superficie-alta) !important;
  border: 1.5px dashed var(--mf-azul-claro) !important;
  border-radius: 6px !important;
}
div[data-testid="stFileUploaderDropzone"] * { color: var(--mf-plateado) !important; }

/* Botones */
button[kind="primary"], .stFormSubmitButton button {
  background: linear-gradient(120deg, var(--mf-azul) 0%, #1E4FCC 100%) !important;
  color: #F2F4FA !important;
  border: none !important;
  border-radius: 4px !important;
  font-weight: 600 !important;
}
button[kind="secondary"] {
  background: transparent !important;
  color: var(--mf-plateado) !important;
  border: 1px solid var(--mf-borde) !important;
  border-radius: 4px !important;
}

/* Contenedores nativos de Streamlit (st.container(border=True)) */
div[data-testid="stVerticalBlockBorderWrapper"] {
  background: var(--mf-superficie) !important;
  border: 1px solid var(--mf-borde) !important;
  border-left: 3px solid var(--mf-azul-claro) !important;
  border-radius: 6px !important;
}

/* Métricas */
div[data-testid="stMetric"] {
  background: var(--mf-superficie);
  border: 1px solid var(--mf-borde);
  border-radius: 6px;
  padding: 0.75rem 0.9rem;
}
div[data-testid="stMetricValue"] { color: var(--mf-dorado-claro) !important; }

/* Contenido respeta el ancho de su caja: nada se desborda */
.stApp, .block-container, .mf-tarjeta, .stMarkdown, div[data-testid="stVerticalBlock"] {
  max-width: 100%;
  overflow-wrap: break-word;
}
.block-container { padding-top: 1.4rem; }

/* Responsividad: de pantalla de celular a monitores grandes */
@media (max-width: 640px) {
  .mf-encabezado { flex-direction: column; align-items: flex-start; gap: 0.4rem; }
  .mf-encabezado .mf-titulo { font-size: 1.2rem; }
  .block-container { padding-left: 0.8rem; padding-right: 0.8rem; }
}
@media (min-width: 1600px) {
  .block-container { max-width: 1400px; margin: 0 auto; }
}
</style>
""",
    unsafe_allow_html=True,
)


def encabezado(icono: str, titulo: str, subtitulo: str) -> None:
    st.markdown(
        f"""
        <div class="mf-encabezado">
            <div class="mf-icono">{icono}</div>
            <div>
                <div class="mf-titulo">{titulo}</div>
                <div class="mf-subtitulo">{subtitulo}</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _texto_canal(resultado: str) -> str:
    """Traduce el resultado técnico de un canal de notificación a algo legible."""
    if resultado == "enviado":
        return "✅ Enviado"
    if resultado.startswith("omitido"):
        return "⚠️ No enviado: no hay destino configurado (ver Administración)"
    if resultado.startswith("solo log"):
        return "⚠️ Solo registrado en el log: el canal real no está configurado (SMTP_HOST)"
    if resultado.startswith("fallo"):
        return f"❌ Falló — {resultado.removeprefix('fallo: ')}"
    return resultado


def mostrar_notificaciones(notificaciones: dict | None) -> None:
    if not notificaciones:
        return
    with st.container(border=True):
        st.markdown("#### 📣 Notificaciones")
        nombres = {"email": "Email", "slack": "Slack"}
        for canal, resultado in notificaciones.items():
            st.markdown(f"- **{nombres.get(canal, canal)}:** {_texto_canal(resultado)}")


def mostrar_resumen(resumen: str | None, tipo_archivo: str | None) -> None:
    """El resumen solo se genera para PDF e IMAGEN."""
    if tipo_archivo not in ("PDF", "IMAGEN"):
        return
    with st.container(border=True):
        st.markdown("#### 📝 Resumen del documento")
        st.markdown(resumen or "_(el modelo no devolvió un resumen para este documento)_")


def mostrar_clasificacion(clasificacion: dict | None) -> None:
    if not clasificacion:
        return
    with st.container(border=True):
        st.markdown("#### Clasificación")
        cc1, cc2, cc3 = st.columns(3)
        cc1.markdown(f"**Tipo de documento:** {clasificacion.get('tipo_documento', '—')}")
        cc2.markdown(f"**Confianza:** {clasificacion.get('confianza', 0):.2f}")
        cc3.markdown(f"**Intentos del LLM:** {clasificacion.get('intentos_realizados', 1)}")
        st.markdown(f"**Justificación del clasificador:** {clasificacion.get('justificacion', '—')}")


def mostrar_datos_extraidos(datos_extraidos: dict | None) -> None:
    if not datos_extraidos:
        return
    with st.container(border=True):
        st.markdown("#### Datos extraídos")
        paciente = datos_extraidos.get("paciente") or {}
        medico = datos_extraidos.get("medico") or {}
        ce1, ce2 = st.columns(2)
        with ce1:
            st.markdown("**Paciente**")
            st.markdown(f"- Nombre: {paciente.get('nombre_completo') or '_(sin identificar)_'}")
            st.markdown(
                f"- Documento: {paciente.get('tipo_documento', '')} "
                f"{paciente.get('numero_documento') or '_(faltante)_'}"
            )
            st.markdown(f"- Fecha nacimiento: {paciente.get('fecha_nacimiento') or '—'}")
            st.markdown(f"- Sexo: {paciente.get('sexo') or '—'}")
        with ce2:
            st.markdown("**Médico**")
            st.markdown(f"- Nombre: {medico.get('nombre_completo') or '_(sin identificar)_'}")
            st.markdown(f"- Registro médico: {medico.get('numero_registro_medico') or '—'}")
            st.markdown(f"- Especialidad: {medico.get('especialidad') or '—'}")

        diagnosticos = datos_extraidos.get("diagnosticos") or []
        st.markdown("**Diagnósticos**")
        if diagnosticos:
            for d in diagnosticos:
                marca = "⭐ " if d.get("es_principal") else ""
                codigo = f" ({d['codigo_cie10']})" if d.get("codigo_cie10") else ""
                st.markdown(f"- {marca}{d.get('descripcion', '')}{codigo}")
        else:
            st.markdown("_(ninguno)_")

        medicamentos = datos_extraidos.get("medicamentos") or []
        st.markdown("**Medicamentos**")
        if medicamentos:
            for m in medicamentos:
                st.markdown(f"- {m}")
        else:
            st.markdown("_(ninguno)_")

        faltantes = datos_extraidos.get("campos_faltantes") or []
        if faltantes:
            st.markdown("**Campos faltantes (por eso bajó la confianza):**")
            for campo in faltantes:
                st.markdown(f"- {campo}")

        if datos_extraidos.get("observaciones"):
            st.markdown(f"**Observaciones:** {datos_extraidos['observaciones']}")


def mostrar_resultado(resultado: dict) -> None:
    """Resultado completo de `POST /documentos` (se conserva entre reruns)."""
    decision = resultado["decision"]
    tipo_decision = decision["tipo"]
    color = COLOR_POR_DECISION.get(tipo_decision, "#6b7280")

    st.markdown(
        f"### Decisión: <span style='color:{color}'>{tipo_decision}</span>",
        unsafe_allow_html=True,
    )
    origen = resultado.get("nombre_archivo_original") or resultado.get("tipo_archivo") or ""
    st.caption(f"Documento **{resultado['documento_id']}** {('— ' + origen) if origen else ''}")
    if resultado.get("aviso"):
        st.warning(resultado["aviso"])
    if resultado["ya_procesado_previamente"]:
        st.info(
            "Este documento (mismo contenido) ya había sido procesado antes: se muestra el "
            "resultado guardado y NO se reenviaron notificaciones. Para procesarlo de nuevo, "
            "marca «Forzar reprocesamiento»."
        )

    with st.container(border=True):
        c1, c2, c3 = st.columns(3)
        c1.metric("Nivel de urgencia", decision.get("nivel_urgencia", "—"))
        c2.metric("Score de confianza", f"{decision.get('score_confianza_global', 0):.2f}")
        c3.metric("Documento ID", decision.get("documento_id", "—"))
        st.markdown(f"**Justificación:** {decision.get('justificacion', '—')}")

    mostrar_notificaciones(resultado.get("notificaciones"))
    mostrar_resumen(resultado.get("resumen"), resultado.get("tipo_archivo"))
    mostrar_clasificacion(resultado.get("clasificacion"))
    mostrar_datos_extraidos(resultado.get("datos_extraidos"))

    with st.expander("Ver respuesta JSON completa"):
        st.json(resultado)


def mostrar_detalle_documento(evento: dict) -> None:
    """Detalle de un documento a partir de su evento de métricas (`/metricas/documentos`)."""
    d1, d2, d3, d4 = st.columns(4)
    d1.metric("Decisión", evento.get("tipo_decision", "—"))
    d2.metric("Urgencia", evento.get("nivel_urgencia", "—"))
    d3.metric("Score", f"{float(evento.get('score_confianza_global', 0)):.2f}")
    d4.metric("Latencia", f"{float(evento.get('latencia_total_segundos', 0)):.2f}s")
    st.caption(
        f"Páginas: {evento.get('paginas_totales', 1)} (vía OCR: {evento.get('paginas_via_ocr', 0)}) · "
        f"Proveedor LLM: {evento.get('proveedor_llm_usado') or '—'} · "
        f"Canal de origen: {evento.get('canal_origen') or '—'}"
    )
    mostrar_notificaciones(evento.get("notificaciones"))
    mostrar_resumen(evento.get("resumen"), evento.get("tipo_archivo"))
    detalle = evento.get("detalle") or {}
    mostrar_clasificacion(detalle.get("clasificacion"))
    mostrar_datos_extraidos(detalle.get("datos_extraidos"))
    if not detalle:
        st.caption(
            "Este documento se procesó antes de que se guardara el detalle completo; "
            "reenvíalo con «Forzar reprocesamiento» para regenerarlo."
        )
    for error in evento.get("errores") or []:
        st.warning(error)


# --------------------------------------------------------------------------
# Acceso protegido (opcional, pensado para el despliegue público en OCI)
# --------------------------------------------------------------------------
# Si ACCESO_PASSWORD está definida en el .env, nada de la interfaz se muestra
# hasta ingresarla. Evita que cualquiera con la URL procese documentos y gaste
# el crédito del proveedor LLM, o vea datos. Si NO está definida (uso local),
# esta sección no hace nada. La contraseña de Administración es aparte.
ACCESO_PASSWORD = os.getenv("ACCESO_PASSWORD", "")
if ACCESO_PASSWORD and not st.session_state.get("acceso_ok"):
    st.markdown("### 🩺 MediFlow")
    st.caption("Acceso restringido. Ingresa la clave de acceso para continuar.")
    with st.form("form_acceso"):
        clave_ingresada = st.text_input("Clave de acceso", type="password")
        entrar = st.form_submit_button("Entrar", type="primary")
    if entrar:
        if hmac.compare_digest(clave_ingresada.encode(), ACCESO_PASSWORD.encode()):
            st.session_state["acceso_ok"] = True
            st.rerun()
        else:
            st.error("Clave incorrecta.")
    st.stop()

# --------------------------------------------------------------------------
# Navegación (sidebar) — una sola app, tres secciones
# --------------------------------------------------------------------------
with st.sidebar:
    st.markdown(
        "<div style='font-family:Space Grotesk,sans-serif;font-size:1.15rem;"
        "font-weight:700;color:#F2F4FA;margin-bottom:0.3rem;'>🩺 MediFlow</div>",
        unsafe_allow_html=True,
    )
    st.caption("Triaje documental clínico")
    st.markdown("---")
    seccion = st.radio(
        "Navegación",
        ["Triaje", "Auditoría Humana", "Administración"],
        label_visibility="collapsed",
    )
    st.markdown("---")
    if api_disponible():
        st.caption("🟢 API conectada")
    else:
        st.caption("🔴 API sin conexión")
        st.button("Reintentar conexión")  # cualquier clic re-ejecuta y vuelve a comprobar

# ==========================================================================
# SECCIÓN 1 — TRIAJE (métricas por período/documento + carga real de documento)
# ==========================================================================
if seccion == "Triaje":
    encabezado(
        "🩺",
        "Panel de Triaje",
        "Ingesta multimodal, clasificación/extracción vía LLM y "
        "enrutamiento automático o hacia auditoría humana.",
    )

    ss = st.session_state
    # `mf_ver` es la "versión" del formulario: todos sus widgets llevan la
    # versión en su `key`, así que subirla los recrea vacíos (única forma
    # confiable de limpiar un st.file_uploader sin recargar la página).
    ss.setdefault("mf_ver", 0)
    ss.setdefault("mf_resultado", None)  # último resultado; sobrevive a los reruns
    ver = ss["mf_ver"]

    col_izquierda, col_derecha = st.columns([2, 1])

    # ------------------------------------------------------------------
    # Métricas: por período elegido y por documento
    # ------------------------------------------------------------------
    with col_izquierda:
        with st.container(border=True):
            st.subheader("Métricas")
            periodo = st.selectbox("Período", PERIODOS, index=1, key="mf_periodo")

            personalizado = None
            if periodo == "Rango personalizado":
                hoy = date.today()
                rango = st.date_input(
                    "Rango de fechas (inicio y fin)",
                    value=(hoy - timedelta(days=7), hoy),
                    key="mf_rango",
                )
                if isinstance(rango, (tuple, list)) and len(rango) == 2:
                    personalizado = (rango[0], rango[1])
                else:
                    st.info("Selecciona la fecha inicial y la final del rango.")

            if st.button("🔄 Actualizar métricas"):
                st.rerun()

            resumen = None
            documentos: list[dict] = []
            if periodo != "Rango personalizado" or personalizado:
                desde, hasta = rango_periodo(periodo, personalizado=personalizado)
                try:
                    resumen = obtener_metricas(desde, hasta)
                    documentos = obtener_metricas_por_documento(desde, hasta)
                except Exception as exc:
                    st.error(f"No se pudieron obtener las métricas del API ({exc}).")

            if resumen:
                if resumen["total_documentos"] == 0:
                    st.info("No hay documentos procesados en el período seleccionado.")
                else:
                    tab_resumen, tab_docs = st.tabs(["📊 Resumen del período", "📄 Por documento"])

                    with tab_resumen:
                        m1, m2, m3, m4 = st.columns(4)
                        m1.metric("Documentos procesados", resumen["total_documentos"])
                        m2.metric(
                            "% Automático", formatear_porcentaje(resumen["porcentaje_automatico"])
                        )
                        m3.metric(
                            "% Auditoría humana",
                            formatear_porcentaje(resumen["porcentaje_auditoria_humana"]),
                        )
                        m4.metric(
                            "% Alerta urgente",
                            formatear_porcentaje(resumen["porcentaje_alerta_urgente"]),
                        )

                        m5, m6, m7 = st.columns(3)
                        m5.metric("Latencia p50", f"{resumen['latencia_p50_segundos']:.2f}s")
                        m6.metric("Latencia p95", f"{resumen['latencia_p95_segundos']:.2f}s")
                        m7.metric(
                            "Tasa de acuerdo entre agentes",
                            formatear_porcentaje(resumen["tasa_acuerdo_agentes"]),
                        )

                        if resumen["por_tipo_documento"]:
                            st.markdown("**Distribución por tipo de documento**")
                            st.bar_chart(resumen["por_tipo_documento"])

                        por_dia: dict[str, int] = {}
                        for d in documentos:
                            momento = a_hora_local(d.get("registrado_en"))
                            if momento:
                                clave = momento.strftime("%Y-%m-%d")
                                por_dia[clave] = por_dia.get(clave, 0) + 1
                        if por_dia:
                            st.markdown("**Documentos procesados por día**")
                            st.bar_chart(dict(sorted(por_dia.items())))

                    with tab_docs:
                        filas = []
                        for d in documentos:
                            momento = a_hora_local(d.get("registrado_en"))
                            filas.append(
                                {
                                    "Fecha": momento.strftime("%Y-%m-%d %H:%M") if momento else "—",
                                    "Documento": d.get("documento_id"),
                                    "Archivo": d.get("nombre_archivo") or "—",
                                    "Tipo archivo": d.get("tipo_archivo") or "—",
                                    "Tipo documento": d.get("tipo_documento"),
                                    "Urgencia": d.get("nivel_urgencia"),
                                    "Decisión": d.get("tipo_decision"),
                                    "Score": round(float(d.get("score_confianza_global", 0)), 2),
                                    "Latencia (s)": round(float(d.get("latencia_total_segundos", 0)), 2),
                                    "Págs.": d.get("paginas_totales"),
                                    "Págs. OCR": d.get("paginas_via_ocr"),
                                    "Errores": len(d.get("errores") or []),
                                }
                            )
                        st.dataframe(filas, hide_index=True)

                        st.markdown("**Detalle de un documento**")
                        indice = st.selectbox(
                            "Documento",
                            range(len(documentos)),
                            format_func=lambda i: (
                                f"{documentos[i].get('documento_id')} — "
                                f"{documentos[i].get('nombre_archivo') or documentos[i].get('tipo_archivo') or 'texto'}"
                            ),
                            key="mf_doc_detalle",
                        )
                        mostrar_detalle_documento(documentos[indice])

    # ------------------------------------------------------------------
    # Formulario de envío
    # ------------------------------------------------------------------
    with col_derecha:
        with st.container(border=True):
            st.subheader("Enviar documento")

            # El selector de tipo de archivo vive FUERA del st.form: los
            # widgets dentro de un form no disparan un re-render hasta que
            # se envía, así que si estuviera adentro, cambiar PDF/IMAGEN no
            # haría aparecer el cargador de archivo hasta después de enviar.
            tipo_archivo = st.selectbox(
                "Tipo de archivo", ["TEXTO", "JSON", "PDF", "IMAGEN"], key="mf_tipo"
            )

            clave_id = f"mf_id_defecto_{ver}"
            if clave_id not in ss:
                ss[clave_id] = generar_id_documento()

            with st.form(f"form_envio_documento_{ver}"):
                documento_id = st.text_input(
                    "ID del documento",
                    value=ss[clave_id],
                    key=f"mf_id_{ver}",
                    help="Se genera uno único para cada documento; puedes cambiarlo.",
                )
                canal_origen = st.text_input(
                    "Canal de origen", value="Guardia_Emergencias", key=f"mf_canal_{ver}"
                )

                texto = None
                if tipo_archivo in ("TEXTO", "JSON"):
                    archivo_cargado = st.file_uploader(
                        "Cargar archivo (opcional)",
                        type=["txt", "md"] if tipo_archivo == "TEXTO" else ["json"],
                        accept_multiple_files=False,
                        key=f"mf_archivo_{ver}",
                    )
                    texto = st.text_area(
                        "…o pegue el contenido del documento",
                        height=150,
                        placeholder="Pegue aquí el contenido del documento clínico...",
                        key=f"mf_texto_{ver}",
                    )
                else:
                    archivo_cargado = st.file_uploader(
                        "Cargar archivo",
                        type=["pdf"] if tipo_archivo == "PDF" else ["png", "jpg", "jpeg"],
                        accept_multiple_files=False,
                        key=f"mf_archivo_{ver}",
                    )

                forzar = st.checkbox(
                    "Forzar reprocesamiento (ignorar duplicados)",
                    key=f"mf_forzar_{ver}",
                    help=(
                        "Si este mismo contenido ya se procesó, normalmente se devuelve el "
                        "resultado guardado sin volver a correr el pipeline (ni reenviar "
                        "alertas). Márcalo para procesarlo de nuevo."
                    ),
                )
                enviado = st.form_submit_button("Enviar al pipeline", type="primary")

            if ss["mf_resultado"] is not None:
                if st.button("🆕 Limpiar resultado y empezar otro documento"):
                    ss["mf_resultado"] = None
                    ss["mf_ver"] += 1
                    st.rerun()

    if enviado:
        payload = {
            "documento_id": documento_id.strip() or generar_id_documento(),
            "tipo_archivo": tipo_archivo,
            "canal_origen": canal_origen.strip() or "Guardia_Emergencias",
        }
        if forzar:
            payload["forzar_reprocesamiento"] = True

        error_formulario = None
        if tipo_archivo in ("TEXTO", "JSON"):
            contenido = texto or ""
            if archivo_cargado is not None:
                crudo = archivo_cargado.read()
                try:
                    contenido = crudo.decode("utf-8-sig")
                except UnicodeDecodeError:
                    contenido = crudo.decode("latin-1")
                payload["nombre_archivo_original"] = archivo_cargado.name
            if not contenido.strip():
                error_formulario = "Pega el contenido del documento o carga un archivo."
            elif tipo_archivo == "JSON":
                try:
                    json.loads(contenido)
                except ValueError as exc:
                    error_formulario = f"El contenido no es un JSON válido ({exc})."
            payload["documento_texto"] = contenido
        else:
            if archivo_cargado is None:
                error_formulario = "Selecciona un archivo antes de enviar."
            else:
                payload["contenido_base64"] = base64.b64encode(archivo_cargado.read()).decode(
                    "ascii"
                )
                payload["nombre_archivo_original"] = archivo_cargado.name

        if error_formulario:
            st.error(error_formulario)
        else:
            try:
                with st.spinner("Procesando documento a través del grafo de agentes..."):
                    resultado = enviar_documento(payload)
            except Exception as exc:
                # El formulario NO se limpia: los datos siguen ahí para reintentar.
                st.error(f"Falló el envío: {exc}")
            else:
                ss["mf_resultado"] = resultado
                # Formulario nuevo y vacío, listo para el siguiente documento,
                # sin recargar la página ni perder la conexión con el API.
                ss["mf_ver"] += 1
                st.rerun()

    if ss["mf_resultado"] is not None:
        mostrar_resultado(ss["mf_resultado"])

# ==========================================================================
# SECCIÓN 2 — AUDITORÍA HUMANA (HITL)
# ==========================================================================
elif seccion == "Auditoría Humana":
    encabezado(
        "🧑‍⚕️",
        "Auditoría Humana (HITL)",
        "Documentos que el Agente de Score marcó con completitud o "
        "confianza insuficiente para el camino automático.",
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

        with st.container(border=True):
            with st.expander(
                f"📄 {item['documento_id']} — {clasificacion.get('tipo_documento', 'OTRO')} "
                f"({nivel_urgencia})"
            ):
                col_a, col_b = st.columns(2)
                with col_a:
                    st.markdown(
                        f"**Nivel de urgencia:** "
                        f":{'red' if nivel_urgencia == 'URGENTE' else 'orange'}[{nivel_urgencia}]"
                    )
                    st.markdown(
                        f"**Confianza clasificador:** {clasificacion.get('confianza', 0):.2f}"
                    )
                    st.markdown(f"**Score global:** {score.get('score_confianza_global', 0):.2f}")
                    st.markdown(
                        f"**Campos críticos completos:** {score.get('campos_criticos_completos')}"
                    )
                    st.markdown("**Razones del score:**")
                    for razon in score.get("razones", []):
                        st.markdown(f"- {razon}")

                with col_b:
                    st.markdown(
                        f"**Paciente:** {paciente.get('nombre_completo') or '_(sin identificar)_'}"
                    )
                    st.markdown(f"**Documento:** {paciente.get('numero_documento') or '_(faltante)_'}")
                    if datos_extraidos.get("resumen"):
                        st.markdown(f"**Resumen:** {datos_extraidos['resumen']}")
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

# ==========================================================================
# SECCIÓN 3 — ADMINISTRACIÓN (protegida con contraseña)
# ==========================================================================
else:
    encabezado(
        "⚙️",
        "Administración de Alertas Urgentes",
        "Destinos de la alerta urgente (email + Slack, en paralelo). "
        "Acceso restringido a administradores.",
    )

    if "mf_admin_autenticado" not in st.session_state:
        st.session_state["mf_admin_autenticado"] = False

    if not ADMIN_PASSWORD:
        st.warning(
            "No hay `ADMIN_PASSWORD` configurada en el `.env`. Por seguridad, "
            "esta sección queda bloqueada hasta que la definas (ver README)."
        )
    elif not st.session_state["mf_admin_autenticado"]:
        with st.container(border=True):
            with st.form("form_login_admin"):
                clave_ingresada = st.text_input("Contraseña de administrador", type="password")
                entrar = st.form_submit_button("Ingresar")
        if entrar:
            if clave_ingresada == ADMIN_PASSWORD:
                st.session_state["mf_admin_autenticado"] = True
                st.rerun()
            else:
                st.error("Contraseña incorrecta.")
    else:
        col_salir, _ = st.columns([1, 4])
        with col_salir:
            if st.button("Cerrar sesión de administrador"):
                st.session_state["mf_admin_autenticado"] = False
                st.rerun()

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
                "Todavía no se guardó ninguna configuración en OCI; se usan (si "
                "existen) los valores por defecto de entorno "
                "`ALERTA_EMAIL_DESTINO_DEFAULT` / `ALERTA_SLACK_WEBHOOK_URL_DEFAULT`."
            )

        with st.container(border=True):
            with st.form("form_configuracion_alertas"):
                email_destino = st.text_input(
                    "Email de destino para alertas urgentes",
                    value=email_actual,
                    placeholder="auditor@hospital.com",
                    help="Se envía por SMTP (ver SMTP_HOST en el servidor). Vacío desactiva este canal.",
                )
                slack_webhook_url = st.text_input(
                    "Webhook de Slack para alertas urgentes",
                    value=slack_actual,
                    placeholder="https://hooks.slack.com/services/...",
                    help="Vacío desactiva este canal.",
                )
                actualizado_por = st.text_input(
                    "Tu nombre o usuario (queda registrado en el cambio)",
                    placeholder="ej. mauricio.nino",
                )
                guardar = st.form_submit_button("💾 Guardar configuración")

        if guardar:
            if not actualizado_por.strip():
                st.error("Indica tu nombre o usuario antes de guardar.")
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
                    st.success("Configuración guardada. Se aplica a todos los documentos URGENTE.")
                    st.json(nueva_configuracion)

        # ------------------------------------------------------------------
        # Diagnóstico: ¿realmente van a salir las notificaciones?
        # ------------------------------------------------------------------
        with st.container(border=True):
            st.markdown("#### 🔔 Diagnóstico de notificaciones")
            try:
                estado_alertas = obtener_estado_alertas()
            except Exception as exc:
                estado_alertas = None
                st.error(f"No se pudo consultar el estado de los canales ({exc}).")

            if estado_alertas:
                if not estado_alertas["smtp_configurado"]:
                    st.warning(
                        "SMTP_HOST no está configurado en el servidor: el email solo se "
                        "registrará en el log, no se enviará."
                    )
                if not estado_alertas["email_destino_configurado"]:
                    st.warning("No hay email de destino: el canal de email no enviará nada.")
                if not estado_alertas["slack_configurado"]:
                    st.warning("No hay webhook de Slack: el canal de Slack no enviará nada.")
                if (
                    estado_alertas["smtp_configurado"]
                    and estado_alertas["email_destino_configurado"]
                    and estado_alertas["slack_configurado"]
                ):
                    st.success("Ambos canales tienen todo lo necesario para enviar.")

            st.caption(
                "Envía un mensaje de prueba con la configuración GUARDADA (guarda los cambios "
                "antes de probar). Muestra el resultado real de cada canal, incluido el error "
                "exacto si falla (p. ej. contraseña de aplicación de Gmail rechazada)."
            )
            if st.button("📨 Enviar alerta de prueba"):
                try:
                    with st.spinner("Enviando por email y Slack..."):
                        resultados_prueba = probar_alertas()
                except Exception as exc:
                    st.error(f"No se pudo ejecutar la prueba ({exc}).")
                else:
                    mostrar_notificaciones(resultados_prueba)
