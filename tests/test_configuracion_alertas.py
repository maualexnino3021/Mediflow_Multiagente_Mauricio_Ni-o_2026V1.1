"""
tests.test_configuracion_alertas

Unitarios de `agente.configuracion_alertas.RepositorioConfiguracionAlertas`
contra un doble en memoria de `ClienteStorageOCI` -- sin credenciales OCI
reales.
"""

from __future__ import annotations

import os
from unittest.mock import patch

from agente.configuracion_alertas import ConfiguracionAlertas, RepositorioConfiguracionAlertas


class _ClienteStorageDoble:
    def __init__(self):
        self.objetos: dict[str, dict] = {}

    def existe_objeto(self, ruta: str) -> bool:
        return ruta in self.objetos

    def subir_json(self, ruta: str, datos: dict) -> None:
        self.objetos[ruta] = datos

    def descargar_json(self, ruta: str) -> dict:
        return self.objetos[ruta]


class TestRepositorioConfiguracionAlertas:
    def test_obtener_sin_configuracion_guardada_devuelve_valores_por_defecto_de_env(self):
        storage = _ClienteStorageDoble()
        repositorio = RepositorioConfiguracionAlertas(storage)

        with patch.dict(
            os.environ,
            {
                "ALERTA_EMAIL_DESTINO_DEFAULT": "default@hospital.com",
                "ALERTA_SLACK_WEBHOOK_URL_DEFAULT": "https://hooks.slack.com/services/DEF",
            },
        ):
            configuracion = repositorio.obtener()

        assert configuracion.email_destino == "default@hospital.com"
        assert str(configuracion.slack_webhook_url) == "https://hooks.slack.com/services/DEF"

    def test_guardar_y_luego_obtener_devuelve_lo_guardado_no_el_default_de_env(self):
        storage = _ClienteStorageDoble()
        repositorio = RepositorioConfiguracionAlertas(storage)

        repositorio.guardar(
            ConfiguracionAlertas(
                email_destino="admin@hospital.com",
                slack_webhook_url="https://hooks.slack.com/services/ADMIN",
                actualizado_por="mauricio",
            )
        )

        with patch.dict(os.environ, {"ALERTA_EMAIL_DESTINO_DEFAULT": "no-debe-usarse@x.com"}):
            configuracion = repositorio.obtener()

        assert configuracion.email_destino == "admin@hospital.com"
        assert configuracion.actualizado_por == "mauricio"

    def test_solo_un_objeto_persiste_configuraciones_sucesivas_se_sobrescriben(self):
        storage = _ClienteStorageDoble()
        repositorio = RepositorioConfiguracionAlertas(storage)

        repositorio.guardar(ConfiguracionAlertas(email_destino="uno@hospital.com"))
        repositorio.guardar(ConfiguracionAlertas(email_destino="dos@hospital.com"))

        assert len(storage.objetos) == 1
        assert repositorio.obtener().email_destino == "dos@hospital.com"
