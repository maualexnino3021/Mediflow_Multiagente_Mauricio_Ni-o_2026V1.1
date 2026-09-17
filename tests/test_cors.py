"""
tests.test_cors

Regresión para el hallazgo de la revisión previa: `api/main.py` tenía
`allow_origins=["*"]` fijo junto con `allow_credentials=True`, una
combinación técnicamente inválida/riesgosa (varios navegadores rechazan
credenciales con origen comodín; en los que no, es mala práctica de
seguridad, más aún con datos clínicos).

Estos tests recargan `api.main` con distintos valores de `ALLOWED_ORIGINS`
para verificar la configuración de CORS resultante, sin depender de que
el módulo ya esté importado en otro orden por otro test file.
"""

from __future__ import annotations

import importlib

import api.main as api_main


def _recargar_con_env(monkeypatch, valor: str | None) -> api_main.FastAPI:
    if valor is None:
        monkeypatch.delenv("ALLOWED_ORIGINS", raising=False)
    else:
        monkeypatch.setenv("ALLOWED_ORIGINS", valor)
    importlib.reload(api_main)
    return api_main.app


class TestConfiguracionCORS:
    def test_default_no_usa_wildcard_y_permite_credenciales(self, monkeypatch):
        _recargar_con_env(monkeypatch, None)
        assert api_main._allowed_origins != ["*"]
        assert "http://localhost:8501" in api_main._allowed_origins
        assert api_main._wildcard is False

    def test_wildcard_explicito_desactiva_credenciales(self, monkeypatch):
        _recargar_con_env(monkeypatch, "*")
        assert api_main._allowed_origins == ["*"]
        assert api_main._wildcard is True
        middleware_cors = next(
            m for m in api_main.app.user_middleware if m.cls.__name__ == "CORSMiddleware"
        )
        assert middleware_cors.kwargs["allow_credentials"] is False

    def test_lista_explicita_de_origenes_se_respeta_y_habilita_credenciales(self, monkeypatch):
        _recargar_con_env(monkeypatch, "https://mediflow.ejemplo.com, https://otro.ejemplo.com")
        assert api_main._allowed_origins == [
            "https://mediflow.ejemplo.com",
            "https://otro.ejemplo.com",
        ]
        middleware_cors = next(
            m for m in api_main.app.user_middleware if m.cls.__name__ == "CORSMiddleware"
        )
        assert middleware_cors.kwargs["allow_credentials"] is True

    def teardown_method(self):
        # Deja el módulo en su estado por defecto para no afectar a otros
        # tests del archivo que importan `api.main` / `api.rutas_*`.
        import os

        os.environ.pop("ALLOWED_ORIGINS", None)
        importlib.reload(api_main)
