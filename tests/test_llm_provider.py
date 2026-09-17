"""
tests.test_llm_provider

Unitarios de `agente/llm_provider.ProveedorConFallback`, sin tocar SDKs
reales (Gemini/Cohere/OpenAI): usa proveedores de prueba que cumplen el
protocolo `ProveedorLLM`.

Cubre específicamente:
  - Que `nombre` se calcule a partir de los proveedores reales recibidos
    (antes era el string fijo "gemini+cohere", incorrecto para cualquier
    otra combinación, p. ej. openai+gemini).
  - Que `nombre_usado` refleje cuál de los dos respondió efectivamente.
"""

from __future__ import annotations

from agente.llm_provider import ErrorProveedorLLM, ProveedorConFallback


class _ProveedorFalso:
    """Proveedor de prueba: responde con `respuesta` o lanza si `falla`."""

    def __init__(self, nombre: str, respuesta: str = "ok", falla: bool = False):
        self.nombre = nombre
        self._respuesta = respuesta
        self._falla = falla
        self.llamadas = 0

    def generar(self, prompt_sistema: str, prompt_usuario: str) -> str:
        self.llamadas += 1
        if self._falla:
            raise ErrorProveedorLLM(f"{self.nombre} falló a propósito")
        return self._respuesta


class TestProveedorConFallback:
    def test_nombre_compuesto_refleja_los_proveedores_reales(self):
        combinado = ProveedorConFallback(
            principal=_ProveedorFalso("openai"),
            respaldo=_ProveedorFalso("gemini"),
        )
        assert combinado.nombre == "openai+gemini"

        combinado_otra_combinacion = ProveedorConFallback(
            principal=_ProveedorFalso("gemini"),
            respaldo=_ProveedorFalso("cohere"),
        )
        assert combinado_otra_combinacion.nombre == "gemini+cohere"

    def test_nombre_usado_es_principal_cuando_no_hay_fallo(self):
        principal = _ProveedorFalso("openai", respuesta="respuesta-principal")
        respaldo = _ProveedorFalso("gemini")
        combinado = ProveedorConFallback(principal=principal, respaldo=respaldo)

        texto = combinado.generar("sistema", "usuario")

        assert texto == "respuesta-principal"
        assert combinado.nombre_usado == "openai"
        assert respaldo.llamadas == 0

    def test_nombre_usado_cambia_a_respaldo_tras_fallback(self):
        principal = _ProveedorFalso("openai", falla=True)
        respaldo = _ProveedorFalso("gemini", respuesta="respuesta-respaldo")
        combinado = ProveedorConFallback(principal=principal, respaldo=respaldo)

        texto = combinado.generar("sistema", "usuario")

        assert texto == "respuesta-respaldo"
        assert combinado.nombre_usado == "gemini"
        assert principal.llamadas == 1
        assert respaldo.llamadas == 1
