"""
tests.test_notificador_slack

Unitarios de `agente.nodos.alertas_urgentes.NotificadorSlack`, mockeando
`requests.post` -- ningún test aquí llama a un webhook real.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from agente.nodos.alertas_urgentes import NotificadorSlack


class TestNotificadorSlack:
    def test_envia_post_al_webhook_con_el_mensaje(self):
        notificador = NotificadorSlack()
        webhook = "https://hooks.slack.com/services/T00/B00/XXX"

        with patch("agente.nodos.alertas_urgentes.requests.post") as post_mock:
            post_mock.return_value = MagicMock(raise_for_status=MagicMock())
            notificador.notificar("DOC-1", "mensaje de prueba", destino=webhook)

        post_mock.assert_called_once_with(
            webhook, json={"text": "mensaje de prueba"}, timeout=10.0
        )

    def test_no_envia_ni_lanza_si_no_hay_destino(self):
        notificador = NotificadorSlack()

        with patch("agente.nodos.alertas_urgentes.requests.post") as post_mock:
            notificador.notificar("DOC-2", "mensaje", destino=None)

        post_mock.assert_not_called()

    def test_propaga_error_http_como_excepcion(self):
        notificador = NotificadorSlack()

        with patch("agente.nodos.alertas_urgentes.requests.post") as post_mock:
            respuesta = MagicMock()
            respuesta.raise_for_status.side_effect = RuntimeError("Slack respondió 404")
            post_mock.return_value = respuesta

            try:
                notificador.notificar(
                    "DOC-3", "mensaje", destino="https://hooks.slack.com/services/bad"
                )
                assert False, "se esperaba que notificar() propagara la excepción"
            except RuntimeError:
                pass
