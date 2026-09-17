"""
tests.test_agentes

Unitarios de `agente/nodos/`, mockeando el proveedor LLM
(`agente.llm_provider.obtener_proveedor_llm`) y el cliente de storage —
ningún test aquí llama a Gemini/Cohere/OCI reales.
"""

from __future__ import annotations

import json
from unittest.mock import patch

from agente.configuracion_alertas import ConfiguracionAlertas
from agente.esquemas_clinicos import (
    DatosExtraidos,
    NivelUrgencia,
    Paciente,
    ResultadoClasificacion,
    ResultadoScore,
    TipoDocumentoClinico,
)
from agente.estado import estado_inicial
from agente.nodos.alertas_urgentes import construir_nodo_alertas_urgentes
from agente.nodos.clasificador import MAX_INTENTOS_CLASIFICACION, nodo_clasificador
from agente.nodos.enrutador import nodo_enrutador
from agente.nodos.extractor import nodo_extractor
from agente.nodos.hitl import construir_nodo_hitl
from agente.nodos.score_confianza import nodo_score_confianza
from ingesta.esquemas_ingesta import (
    DocumentoNormalizado,
    MetadataDocumento,
    TipoArchivo,
)


def _documento_normalizado(documento_id: str = "DOC-TEST-0001") -> DocumentoNormalizado:
    return DocumentoNormalizado(
        documento_id=documento_id,
        markdown_normalizado="## Orden médica\nPaciente: Juan Pérez",
        metadata=MetadataDocumento(
            documento_id=documento_id, tipo_archivo=TipoArchivo.TEXTO, canal_origen="Test"
        ),
        hash_documento="a" * 64,
    )


class _RepositorioConfiguracionDoble:
    """
    Doble en memoria de `RepositorioConfiguracionAlertas` -- evita tener
    que armar un `ClienteStorageOCI` falso solo para estos tests del nodo
    (ver `tests/test_configuracion_alertas.py` para el repositorio real
    contra un storage doble).
    """

    def __init__(self, configuracion: ConfiguracionAlertas | None = None):
        self._configuracion = configuracion or ConfiguracionAlertas()

    def obtener(self) -> ConfiguracionAlertas:
        return self._configuracion


class _ProveedorLLMDoble:
    """Doble de prueba que cumple el protocolo `ProveedorLLM`."""

    def __init__(self, respuestas: list[str]):
        self.nombre = "doble"
        self._respuestas = list(respuestas)
        self.llamadas = 0

    def generar(self, prompt_sistema: str, prompt_usuario: str) -> str:
        self.llamadas += 1
        return self._respuestas.pop(0)


class TestNodoClasificador:
    def test_clasificacion_exitosa_al_primer_intento(self):
        respuesta_json = json.dumps(
            {
                "tipo_documento": "ORDEN_MEDICA",
                "nivel_urgencia": "RUTINA",
                "confianza": 0.92,
                "justificacion": "Documento claro y completo.",
            }
        )
        doble = _ProveedorLLMDoble([respuesta_json])
        estado = estado_inicial(_documento_normalizado())

        with patch("agente.nodos.clasificador.obtener_proveedor_llm", return_value=doble):
            resultado = nodo_clasificador(estado)

        clasificacion: ResultadoClasificacion = resultado["resultado_clasificacion"]
        assert clasificacion.tipo_documento == TipoDocumentoClinico.ORDEN_MEDICA
        assert clasificacion.nivel_urgencia == NivelUrgencia.RUTINA
        assert clasificacion.intentos_realizados == 1
        assert doble.llamadas == 1
        assert resultado["proveedor_llm_clasificador"] == "doble"

    def test_reintenta_ante_json_invalido_y_luego_tiene_exito(self):
        respuesta_valida = json.dumps(
            {
                "tipo_documento": "RECETA_MEDICA",
                "nivel_urgencia": "RUTINA",
                "confianza": 0.8,
                "justificacion": "ok",
            }
        )
        doble = _ProveedorLLMDoble(["esto no es json", respuesta_valida])
        estado = estado_inicial(_documento_normalizado())

        with patch("agente.nodos.clasificador.obtener_proveedor_llm", return_value=doble):
            resultado = nodo_clasificador(estado)

        assert resultado["resultado_clasificacion"].intentos_realizados == 2
        assert doble.llamadas == 2

    def test_degrada_tras_agotar_reintentos(self):
        doble = _ProveedorLLMDoble(["json inválido"] * MAX_INTENTOS_CLASIFICACION)
        estado = estado_inicial(_documento_normalizado())

        with patch("agente.nodos.clasificador.obtener_proveedor_llm", return_value=doble):
            resultado = nodo_clasificador(estado)

        clasificacion = resultado["resultado_clasificacion"]
        assert clasificacion.tipo_documento == TipoDocumentoClinico.OTRO
        assert clasificacion.confianza == 0.0
        assert len(resultado["errores"]) == MAX_INTENTOS_CLASIFICACION
        assert resultado["proveedor_llm_clasificador"] is None

    def test_reporta_nombre_usado_cuando_hay_fallback(self):
        """
        Si `proveedor` expone `nombre_usado` (caso de `ProveedorConFallback`
        en `agente/llm_provider.py`), el nodo debe reportar ese nombre en
        vez de `proveedor.nombre` (que sería el nombre compuesto).
        """
        respuesta_json = json.dumps(
            {
                "tipo_documento": "ORDEN_MEDICA",
                "nivel_urgencia": "RUTINA",
                "confianza": 0.9,
                "justificacion": "ok",
            }
        )
        doble = _ProveedorLLMDoble([respuesta_json])
        doble.nombre = "openai+gemini"
        doble.nombre_usado = "gemini"  # simula que hubo fallback a Gemini
        estado = estado_inicial(_documento_normalizado())

        with patch("agente.nodos.clasificador.obtener_proveedor_llm", return_value=doble):
            resultado = nodo_clasificador(estado)

        assert resultado["proveedor_llm_clasificador"] == "gemini"

    def test_tolera_respuesta_envuelta_en_fence_markdown(self):
        respuesta = "```json\n" + json.dumps(
            {
                "tipo_documento": "EPICRISIS",
                "nivel_urgencia": "PRIORITARIO",
                "confianza": 0.7,
                "justificacion": "ok",
            }
        ) + "\n```"
        doble = _ProveedorLLMDoble([respuesta])
        estado = estado_inicial(_documento_normalizado())

        with patch("agente.nodos.clasificador.obtener_proveedor_llm", return_value=doble):
            resultado = nodo_clasificador(estado)

        assert resultado["resultado_clasificacion"].tipo_documento == TipoDocumentoClinico.EPICRISIS


class TestNodoExtractor:
    def test_extraccion_exitosa(self):
        respuesta_json = json.dumps(
            {
                "paciente": {"nombre_completo": "Juan Pérez", "numero_documento": "123"},
                "medico": None,
                "diagnosticos": [],
                "medicamentos": [],
                "fecha_documento": None,
                "campos_faltantes": [],
                "observaciones": None,
            }
        )
        doble = _ProveedorLLMDoble([respuesta_json])
        estado = estado_inicial(_documento_normalizado())
        estado["resultado_clasificacion"] = ResultadoClasificacion(
            tipo_documento=TipoDocumentoClinico.ORDEN_MEDICA,
            nivel_urgencia=NivelUrgencia.RUTINA,
            confianza=0.9,
            justificacion="ok",
        )

        with patch("agente.nodos.extractor.obtener_proveedor_llm", return_value=doble):
            resultado = nodo_extractor(estado)

        datos: DatosExtraidos = resultado["datos_extraidos"]
        assert datos.paciente.nombre_completo == "Juan Pérez"
        assert resultado["proveedor_llm_extractor"] == "doble"

    def test_falla_si_no_hay_clasificacion_previa(self):
        estado = estado_inicial(_documento_normalizado())
        try:
            nodo_extractor(estado)
            assert False, "Se esperaba RuntimeError"
        except RuntimeError:
            pass


class TestNodoScoreConfianza:
    def _estado_con(self, confianza: float, campos_faltantes: list[str], nivel_urgencia=NivelUrgencia.RUTINA):
        estado = estado_inicial(_documento_normalizado())
        estado["resultado_clasificacion"] = ResultadoClasificacion(
            tipo_documento=TipoDocumentoClinico.ORDEN_MEDICA,
            nivel_urgencia=nivel_urgencia,
            confianza=confianza,
            justificacion="ok",
        )
        estado["datos_extraidos"] = DatosExtraidos(
            paciente=Paciente(numero_documento=None if "paciente.numero_documento" in campos_faltantes else "123"),
            campos_faltantes=campos_faltantes,
        )
        return estado

    def test_documento_completo_y_confiable_no_requiere_auditoria(self):
        estado = self._estado_con(confianza=0.95, campos_faltantes=[])
        resultado: ResultadoScore = nodo_score_confianza(estado)["resultado_score"]
        assert resultado.requiere_auditoria_humana is False
        assert resultado.campos_criticos_completos is True

    def test_campo_critico_faltante_fuerza_auditoria_humana(self):
        estado = self._estado_con(confianza=0.95, campos_faltantes=["paciente.numero_documento"])
        resultado: ResultadoScore = nodo_score_confianza(estado)["resultado_score"]
        assert resultado.campos_criticos_completos is False
        assert resultado.requiere_auditoria_humana is True

    def test_nivel_urgente_marca_requiere_alerta(self):
        estado = self._estado_con(confianza=0.95, campos_faltantes=[], nivel_urgencia=NivelUrgencia.URGENTE)
        resultado: ResultadoScore = nodo_score_confianza(estado)["resultado_score"]
        assert resultado.requiere_alerta_urgente is True


class TestNodoEnrutador:
    def _estado_base(self, nivel_urgencia, requiere_auditoria, requiere_alerta):
        estado = estado_inicial(_documento_normalizado())
        estado["resultado_clasificacion"] = ResultadoClasificacion(
            tipo_documento=TipoDocumentoClinico.ORDEN_MEDICA,
            nivel_urgencia=nivel_urgencia,
            confianza=0.9,
            justificacion="ok",
        )
        estado["resultado_score"] = ResultadoScore(
            score_confianza_global=0.9,
            campos_criticos_completos=True,
            supera_umbral=True,
            requiere_auditoria_humana=requiere_auditoria,
            requiere_alerta_urgente=requiere_alerta,
        )
        return estado

    def test_alerta_urgente_tiene_prioridad_sobre_auditoria(self):
        estado = self._estado_base(NivelUrgencia.URGENTE, requiere_auditoria=True, requiere_alerta=True)
        decision = nodo_enrutador(estado)["decision_enrutamiento"]
        assert decision.tipo.value == "ALERTA_URGENTE"

    def test_automatico_cuando_no_hay_banderas(self):
        estado = self._estado_base(NivelUrgencia.RUTINA, requiere_auditoria=False, requiere_alerta=False)
        decision = nodo_enrutador(estado)["decision_enrutamiento"]
        assert decision.tipo.value == "AUTOMATICO"


class TestNodoHITL:
    def test_sube_item_a_la_ruta_correcta(self):
        subidos: dict[str, dict] = {}

        class ClienteStorageDoble:
            def subir_json(self, ruta: str, datos: dict) -> None:
                subidos[ruta] = datos

        estado = estado_inicial(_documento_normalizado("DOC-HITL-001"))
        nodo = construir_nodo_hitl(ClienteStorageDoble())
        nodo(estado)

        assert "auditoria_humana/DOC-HITL-001.json" in subidos
        assert subidos["auditoria_humana/DOC-HITL-001.json"]["estado_revision"] == "PENDIENTE"


class TestNodoAlertasUrgentes:
    def test_notifica_por_ambos_canales_y_marca_guard_de_idempotencia(self):
        notificaciones_email: list[tuple[str, str, str | None]] = []
        notificaciones_slack: list[tuple[str, str, str | None]] = []

        class NotificadorEmailDoble:
            def notificar(self, documento_id: str, mensaje: str, destino: str | None = None) -> None:
                notificaciones_email.append((documento_id, mensaje, destino))

        class NotificadorSlackDoble:
            def notificar(self, documento_id: str, mensaje: str, destino: str | None = None) -> None:
                notificaciones_slack.append((documento_id, mensaje, destino))

        estado = estado_inicial(_documento_normalizado("DOC-URG-001"))
        estado["resultado_clasificacion"] = ResultadoClasificacion(
            tipo_documento=TipoDocumentoClinico.NOTA_ENFERMERIA,
            nivel_urgencia=NivelUrgencia.URGENTE,
            confianza=0.9,
            justificacion="riesgo vital",
        )

        repositorio = _RepositorioConfiguracionDoble(
            ConfiguracionAlertas(
                email_destino="auditor@hospital.com",
                slack_webhook_url="https://hooks.slack.com/services/T00/B00/XXX",
            )
        )
        nodo = construir_nodo_alertas_urgentes(
            repositorio, NotificadorEmailDoble(), NotificadorSlackDoble()
        )
        resultado = nodo(estado)

        assert resultado["notificacion_urgente_enviada"] is True
        assert len(notificaciones_email) == 1
        assert len(notificaciones_slack) == 1
        # El destino de cada canal viene de la configuración administrable,
        # no del documento ni de una interfaz por-envío.
        assert notificaciones_email[0][2] == "auditor@hospital.com"
        assert notificaciones_slack[0][2] == "https://hooks.slack.com/services/T00/B00/XXX"

    def test_usa_notificadorconsola_por_defecto_si_no_se_inyecta_nada(self):
        estado = estado_inicial(_documento_normalizado("DOC-URG-DEFAULT"))
        estado["resultado_clasificacion"] = ResultadoClasificacion(
            tipo_documento=TipoDocumentoClinico.NOTA_ENFERMERIA,
            nivel_urgencia=NivelUrgencia.URGENTE,
            confianza=0.9,
            justificacion="riesgo vital",
        )

        repositorio = _RepositorioConfiguracionDoble()
        nodo = construir_nodo_alertas_urgentes(repositorio)
        resultado = nodo(estado)

        # NotificadorConsola nunca lanza, así que igual se marca enviada.
        assert resultado["notificacion_urgente_enviada"] is True

    def test_si_un_solo_canal_falla_igual_marca_enviada_y_deja_constancia(self):
        class NotificadorEmailQueFalla:
            def notificar(self, documento_id: str, mensaje: str, destino: str | None = None) -> None:
                raise RuntimeError("SMTP caído")

        notificaciones_slack: list[tuple[str, str, str | None]] = []

        class NotificadorSlackDoble:
            def notificar(self, documento_id: str, mensaje: str, destino: str | None = None) -> None:
                notificaciones_slack.append((documento_id, mensaje, destino))

        estado = estado_inicial(_documento_normalizado("DOC-URG-PARCIAL"))
        estado["resultado_clasificacion"] = ResultadoClasificacion(
            tipo_documento=TipoDocumentoClinico.NOTA_ENFERMERIA,
            nivel_urgencia=NivelUrgencia.URGENTE,
            confianza=0.9,
            justificacion="riesgo vital",
        )

        repositorio = _RepositorioConfiguracionDoble(
            ConfiguracionAlertas(
                email_destino="auditor@hospital.com",
                slack_webhook_url="https://hooks.slack.com/services/T00/B00/XXX",
            )
        )
        nodo = construir_nodo_alertas_urgentes(
            repositorio, NotificadorEmailQueFalla(), NotificadorSlackDoble()
        )
        resultado = nodo(estado)

        # Slack sí llegó: se marca como enviada (evita reenviar Slack de
        # nuevo en un reintento) pero queda el error de email en errores.
        assert resultado["notificacion_urgente_enviada"] is True
        assert any("email" in e and "SMTP caído" in e for e in resultado["errores"])
        assert len(notificaciones_slack) == 1

    def test_si_fallan_ambos_canales_no_marca_enviada(self):
        class NotificadorQueFalla:
            def notificar(self, documento_id: str, mensaje: str, destino: str | None = None) -> None:
                raise RuntimeError("canal caído")

        estado = estado_inicial(_documento_normalizado("DOC-URG-FALLO-TOTAL"))
        estado["resultado_clasificacion"] = ResultadoClasificacion(
            tipo_documento=TipoDocumentoClinico.NOTA_ENFERMERIA,
            nivel_urgencia=NivelUrgencia.URGENTE,
            confianza=0.9,
            justificacion="riesgo vital",
        )

        repositorio = _RepositorioConfiguracionDoble(
            ConfiguracionAlertas(email_destino="auditor@hospital.com")
        )
        nodo = construir_nodo_alertas_urgentes(
            repositorio, NotificadorQueFalla(), NotificadorQueFalla()
        )
        resultado = nodo(estado)

        assert "notificacion_urgente_enviada" not in resultado
        assert len(resultado["errores"]) == 2

    def test_guard_evita_reenvio_si_ya_fue_enviada(self):
        notificaciones: list[tuple[str, str, str | None]] = []

        class NotificadorDoble:
            def notificar(self, documento_id: str, mensaje: str, destino: str | None = None) -> None:
                notificaciones.append((documento_id, mensaje, destino))

        estado = estado_inicial(_documento_normalizado("DOC-URG-002"))
        estado["notificacion_urgente_enviada"] = True

        repositorio = _RepositorioConfiguracionDoble()
        nodo = construir_nodo_alertas_urgentes(repositorio, NotificadorDoble(), NotificadorDoble())
        resultado = nodo(estado)

        assert resultado == {}
        assert len(notificaciones) == 0
