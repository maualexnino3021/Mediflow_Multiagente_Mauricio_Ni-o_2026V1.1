"""
tests.test_notificador_email

Unitarios de `agente.nodos.alertas_urgentes.NotificadorEmail`, mockeando
`smtplib.SMTP` -- ningún test aquí abre una conexión SMTP real.

El destino (`destino`) ya no tiene fallback propio dentro de esta clase:
se resuelve fuera, en `agente.configuracion_alertas.RepositorioConfiguracionAlertas`
(ver `tests/test_configuracion_alertas.py`), así que aquí solo se prueba
que la clase use el `destino` que recibe tal cual, y que se abstenga de
enviar si es None.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from agente.nodos.alertas_urgentes import NotificadorEmail


class TestNotificadorEmail:
    def test_requiere_smtp_host(self):
        with pytest.raises(ValueError):
            NotificadorEmail(smtp_host=None)

    def test_usa_el_destino_recibido_en_notificar(self):
        notificador = NotificadorEmail(
            smtp_host="smtp.ejemplo.com",
            smtp_port=587,
            usuario="bot@mediflow.com",
            password="secreto",
        )

        with patch("smtplib.SMTP") as smtp_mock:
            servidor = MagicMock()
            smtp_mock.return_value.__enter__.return_value = servidor

            notificador.notificar("DOC-1", "mensaje de prueba", destino="auditor@hospital.com")

        smtp_mock.assert_called_once_with("smtp.ejemplo.com", 587, timeout=10)
        servidor.starttls.assert_called_once()
        servidor.login.assert_called_once_with("bot@mediflow.com", "secreto")
        correo_enviado = servidor.send_message.call_args[0][0]
        assert correo_enviado["To"] == "auditor@hospital.com"
        assert correo_enviado["Subject"] == "[MediFlow] Alerta urgente - Documento DOC-1"

    def test_no_envia_ni_lanza_si_no_hay_destino(self):
        notificador = NotificadorEmail(smtp_host="smtp.ejemplo.com")

        with patch("smtplib.SMTP") as smtp_mock:
            notificador.notificar("DOC-3", "mensaje", destino=None)

        smtp_mock.assert_not_called()

    def test_no_usa_tls_ni_login_si_no_estan_configurados(self):
        notificador = NotificadorEmail(
            smtp_host="smtp.ejemplo.com", usar_tls=False, usuario=None, password=None
        )

        with patch("smtplib.SMTP") as smtp_mock:
            servidor = MagicMock()
            smtp_mock.return_value.__enter__.return_value = servidor

            notificador.notificar("DOC-4", "mensaje", destino="x@y.com")

        servidor.starttls.assert_not_called()
        servidor.login.assert_not_called()
