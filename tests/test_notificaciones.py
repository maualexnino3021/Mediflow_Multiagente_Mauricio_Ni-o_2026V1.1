"""
tests.test_notificaciones

Trazabilidad del envío de alertas: el resultado REAL por canal (enviado /
omitido / solo log / fallo), el aviso de auditoría humana y el endurecimiento
de la configuración por defecto.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from agente.configuracion_alertas import ConfiguracionAlertas, RepositorioConfiguracionAlertas
from agente.esquemas_clinicos import (
    DatosExtraidos,
    NivelUrgencia,
    Paciente,
    ResultadoClasificacion,
    ResultadoScore,
    TipoDocumentoClinico,
)
from agente.estado import estado_inicial
from agente.nodos.alertas_urgentes import (
    NotificadorConsola,
    construir_nodo_alertas_urgentes,
    despachar_notificaciones,
    enviar_notificacion_de_prueba,
)
from agente.nodos.hitl import construir_nodo_hitl
from ingesta import DocumentoNormalizado
from ingesta.esquemas_ingesta import MetadataDocumento, TipoArchivo


class _Registra:
    def __init__(self):
        self.llamadas: list[tuple[str, str, str | None]] = []

    def notificar(self, documento_id, mensaje, destino=None):
        self.llamadas.append((documento_id, mensaje, destino))


class _Falla:
    def notificar(self, documento_id, mensaje, destino=None):
        raise RuntimeError("SMTP rechazó la contraseña")


class _StorageDoble:
    def __init__(self):
        self.objetos: dict[str, dict] = {}

    def subir_json(self, ruta, datos):
        self.objetos[ruta] = datos

    def existe_objeto(self, ruta):
        return ruta in self.objetos

    def descargar_json(self, ruta):
        return self.objetos[ruta]


def _config(email="auditor@hospital-demo.com", webhook="https://hooks.slack.com/services/T/B/X"):
    return ConfiguracionAlertas(email_destino=email, slack_webhook_url=webhook)


def _estado(urgencia=NivelUrgencia.URGENTE, resumen=None):
    documento = DocumentoNormalizado(
        documento_id="DOC-N-1",
        markdown_normalizado="contenido",
        metadata=MetadataDocumento(
            documento_id="DOC-N-1",
            tipo_archivo=TipoArchivo.PDF,
            canal_origen="Guardia_Emergencias",
            recibido_en=datetime.now(timezone.utc),
        ),
        hash_documento="h" * 64,
    )
    estado = estado_inicial(documento)
    estado["resultado_clasificacion"] = ResultadoClasificacion(
        tipo_documento=TipoDocumentoClinico.ORDEN_MEDICA,
        nivel_urgencia=urgencia,
        confianza=0.9,
        justificacion="Prueba.",
    )
    estado["datos_extraidos"] = DatosExtraidos(
        paciente=Paciente(nombre_completo="Ana Prueba"), resumen=resumen
    )
    estado["resultado_score"] = ResultadoScore(
        score_confianza_global=0.5,
        campos_criticos_completos=False,
        supera_umbral=False,
        requiere_auditoria_humana=True,
        requiere_alerta_urgente=urgencia == NivelUrgencia.URGENTE,
        razones=["Score insuficiente."],
    )
    return estado


class TestDespacharNotificaciones:
    def test_reporta_enviado_omitido_y_fallo(self):
        resultados, errores = despachar_notificaciones(
            "D1", "msg", _config(email=None), _Falla(), _Registra()
        )
        assert resultados["email"].startswith("fallo: SMTP rechazó")
        assert resultados["slack"] == "enviado"
        assert list(errores) == ["email"]

    def test_sin_destino_se_reporta_omitido_en_vez_de_silencio(self):
        resultados, errores = despachar_notificaciones(
            "D1", "msg", _config(email=None, webhook=None), _Registra(), _Registra()
        )
        assert resultados == {
            "email": "omitido: sin destino configurado",
            "slack": "omitido: sin destino configurado",
        }
        assert errores == {}

    def test_notificador_de_consola_se_reporta_como_solo_log(self):
        resultados, _ = despachar_notificaciones(
            "D1", "msg", _config(), NotificadorConsola(), _Registra()
        )
        assert resultados["email"].startswith("solo log")
        assert resultados["slack"] == "enviado"

    def test_notificacion_de_prueba_usa_prefijo_de_prueba(self):
        email = _Registra()
        resultados = enviar_notificacion_de_prueba(_config(), email, _Registra())
        assert resultados == {"email": "enviado", "slack": "enviado"}
        assert email.llamadas[0][1].startswith("PRUEBA:")


class TestNodoAlertasUrgentes:
    def test_sin_ningun_destino_deja_error_visible(self):
        nodo = construir_nodo_alertas_urgentes(
            RepositorioConfiguracionAlertas(_StorageDoble()), _Registra(), _Registra()
        )
        salida = nodo(_estado())
        assert salida["resultado_notificaciones"]["email"].startswith("omitido")
        assert any("NO entregada" in e for e in salida["errores"])

    def test_envio_correcto_no_agrega_errores_y_publica_resultado(self):
        repo = RepositorioConfiguracionAlertas(_StorageDoble())
        repo.guardar(_config())
        nodo = construir_nodo_alertas_urgentes(repo, _Registra(), _Registra())
        salida = nodo(_estado())
        assert salida["resultado_notificaciones"] == {"email": "enviado", "slack": "enviado"}
        assert "errores" not in salida
        assert salida["notificacion_urgente_enviada"] is True

    def test_mensaje_incluye_paciente_canal_y_resumen(self):
        repo = RepositorioConfiguracionAlertas(_StorageDoble())
        repo.guardar(_config())
        email = _Registra()
        construir_nodo_alertas_urgentes(repo, email, _Registra())(
            _estado(resumen="Dolor abdominal agudo.")
        )
        mensaje = email.llamadas[0][1]
        assert mensaje.startswith("ALERTA URGENTE:")
        assert "Paciente: Ana Prueba" in mensaje
        assert "Canal de origen: Guardia_Emergencias" in mensaje
        assert "Resumen: Dolor abdominal agudo." in mensaje


class TestNodoHitlAvisa:
    def _repo(self):
        repo = RepositorioConfiguracionAlertas(_StorageDoble())
        repo.guardar(_config())
        return repo

    def test_avisa_a_auditoria_humana_por_ambos_canales(self):
        email, slack, storage = _Registra(), _Registra(), _StorageDoble()
        nodo = construir_nodo_hitl(storage, self._repo(), email, slack)
        salida = nodo(_estado(urgencia=NivelUrgencia.RUTINA))
        assert salida["resultado_notificaciones"] == {"email": "enviado", "slack": "enviado"}
        assert email.llamadas[0][1].startswith("AUDITORÍA HUMANA:")
        assert "auditoria_humana/DOC-N-1.json" in storage.objetos

    def test_no_duplica_aviso_si_ya_salio_la_alerta_urgente(self):
        email = _Registra()
        estado = _estado()
        estado["notificacion_urgente_enviada"] = True
        salida = construir_nodo_hitl(_StorageDoble(), self._repo(), email, _Registra())(estado)
        assert email.llamadas == [] and salida == {}

    def test_sin_repositorio_se_comporta_como_antes(self):
        storage = _StorageDoble()
        assert construir_nodo_hitl(storage)(_estado(urgencia=NivelUrgencia.RUTINA)) == {}
        assert storage.objetos


class TestConfiguracionPorDefectoRobusta:
    def test_email_invalido_en_entorno_desactiva_solo_ese_canal(self, monkeypatch, caplog):
        monkeypatch.setenv("ALERTA_EMAIL_DESTINO_DEFAULT", "esto-no-es-un-email")
        monkeypatch.setenv("ALERTA_SLACK_WEBHOOK_URL_DEFAULT", "https://hooks.slack.com/services/T/B/X")
        with caplog.at_level(logging.ERROR):
            config = RepositorioConfiguracionAlertas(_StorageDoble()).obtener()
        assert config.email_destino is None
        assert str(config.slack_webhook_url).startswith("https://hooks.slack.com")
        assert "inválido" in caplog.text

    def test_config_guardada_corrupta_cae_a_valores_de_entorno(self, monkeypatch):
        monkeypatch.setenv("ALERTA_EMAIL_DESTINO_DEFAULT", "respaldo@hospital-demo.com")
        storage = _StorageDoble()
        storage.objetos["configuracion/alertas_urgentes.json"] = {"email_destino": "basura"}
        config = RepositorioConfiguracionAlertas(storage).obtener()
        assert config.email_destino == "respaldo@hospital-demo.com"


def test_estado_es_serializable_a_json():
    assert json.dumps(_estado()["documento_normalizado"].metadata.model_dump(mode="json"))
