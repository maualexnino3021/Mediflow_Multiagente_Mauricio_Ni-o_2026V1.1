"""
tests.conftest

Aísla los tests del entorno de quien los corre. `api/main.py` ejecuta
`load_dotenv()` al importarse, así que en una máquina de desarrollo con un
`.env` real (SMTP_HOST, destinos de alerta, webhooks) esas variables se
filtraban a los tests: `test_notificador_email.py` fallaba en local pero
pasaba en CI (donde no hay `.env`). Este fixture las quita en cada test y
además desactiva `load_dotenv()` para que no las vuelva a cargar.
"""

from __future__ import annotations

import pytest

VARIABLES_AISLADAS = (
    "SMTP_HOST",
    "SMTP_PORT",
    "SMTP_USER",
    "SMTP_PASSWORD",
    "SMTP_USE_TLS",
    "ALERTA_EMAIL_REMITENTE",
    "ALERTA_EMAIL_DESTINO_DEFAULT",
    "ALERTA_SLACK_WEBHOOK_URL_DEFAULT",
    "ACCESO_PASSWORD",
    "ADMIN_PASSWORD",
)


@pytest.fixture(autouse=True)
def _aislar_entorno_de_notificaciones(monkeypatch: pytest.MonkeyPatch) -> None:
    for variable in VARIABLES_AISLADAS:
        monkeypatch.delenv(variable, raising=False)
    # `frontend/app.py` vuelve a llamar `load_dotenv()` en cada ejecución del
    # script (también bajo `streamlit.testing.AppTest`), lo que re-inyectaba
    # ACCESO_PASSWORD/ADMIN_PASSWORD del .env real justo después de borrarlas
    # arriba y dejaba la interfaz bloqueada en la pantalla de acceso. Los
    # tests no deben depender del .env de quien los corre.
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **k: False)
