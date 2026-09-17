"""
agente.llm_provider

Envoltura multiproveedor usada por los nodos del grafo que sí llaman a un
LLM (``agente/nodos/clasificador.py`` y ``agente/nodos/extractor.py``).
``agente/nodos/score_confianza.py`` NO usa este módulo: es puramente por
reglas (ver su docstring).

Diseño (ver ``docs/comparativa_llm.md`` para la comparativa completa):

    LLM_PROVIDER=openai (default)
        -> OpenAI (GPT-4o) es el proveedor principal.
        -> Si OpenAI falla (error de red/API) o agota sus reintentos,
           se hace *fallback* automático a Gemini, sin que el nodo
           llamante tenga que saber que ocurrió el cambio.
    LLM_PROVIDER=gemini
        -> Gemini como principal, con fallback automático a Cohere.
    LLM_PROVIDER=cohere
        -> Cohere como principal (sin fallback adicional).

OpenAI también sigue usándose para OCR de páginas escaneadas dentro de
``ingesta/conversion_markdown.py`` (GPT-4o Vision); ese uso es
independiente de este módulo y no comparte código con
``ProveedorOpenAI``.

Los nodos consumen este módulo a través de ``ProveedorLLM`` (un
``Protocol`` estructural), nunca importan ``google.generativeai`` o
``cohere`` directamente -- esto permite mockear el proveedor en
``tests/test_agentes.py`` sin credenciales reales (ver variables dummy en
``ci.yml``).
"""

from __future__ import annotations

import logging
import os
from typing import Protocol, runtime_checkable

logger = logging.getLogger("mediflow.agente.llm_provider")

LLM_PROVIDER = os.getenv("LLM_PROVIDER", "openai").strip().lower()
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-1.5-flash")
COHERE_MODEL = os.getenv("COHERE_MODEL", "command-r")
OPENAI_MODEL = os.getenv("OPENAI_MODEL_CLASIFICACION", "gpt-4o")
COHERE_API_KEY = os.getenv("COHERE_API_KEY", LLM_API_KEY)
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", LLM_API_KEY)
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", LLM_API_KEY)


class ErrorProveedorLLM(Exception):
    """
    Todos los proveedores concretos (Gemini, Cohere) traducen sus
    excepciones nativas a esta clase, para que los nodos del grafo
    (``clasificador.py``, ``extractor.py``) capturen un único tipo de
    error sin acoplarse a los SDKs específicos.
    """


@runtime_checkable
class ProveedorLLM(Protocol):
    """
    Contrato mínimo que necesitan los nodos del grafo: generar texto a
    partir de un prompt de sistema + uno de usuario, con la temperatura
    fija en 0 (los nodos necesitan salidas deterministas y parseables
    como JSON, no creatividad).
    """

    nombre: str

    def generar(self, prompt_sistema: str, prompt_usuario: str) -> str:
        """Devuelve la respuesta cruda del modelo como texto."""
        ...


class ProveedorGemini:
    """
    Proveedor de fallback por defecto (LLM_PROVIDER=openai, el default,
    usa ProveedorConFallback(OpenAI, Gemini)); también puede ser el
    proveedor principal si se configura LLM_PROVIDER=gemini explícitamente
    (ver `obtener_proveedor_llm`, que es la fuente de verdad de esta
    combinatoria -- este docstring antes decía incorrectamente que Gemini
    era "el default").
    """

    nombre = "gemini"

    def __init__(self, api_key: str | None = None, modelo: str = GEMINI_MODEL):
        self.api_key = api_key or GEMINI_API_KEY
        self.modelo = modelo
        self._cliente = None  # lazy init: evita importar el SDK en tests que mockean

    def _obtener_cliente(self):
        if self._cliente is None:
            import google.generativeai as genai

            genai.configure(api_key=self.api_key)
            self._cliente = genai.GenerativeModel(self.modelo)
        return self._cliente

    def generar(self, prompt_sistema: str, prompt_usuario: str) -> str:
        try:
            cliente = self._obtener_cliente()
            respuesta = cliente.generate_content(
                f"{prompt_sistema}\n\n{prompt_usuario}",
                generation_config={"temperature": 0},
            )
            texto = getattr(respuesta, "text", None)
            if not texto:
                raise ErrorProveedorLLM("Gemini devolvió una respuesta vacía.")
            return texto
        except ErrorProveedorLLM:
            raise
        except Exception as exc:
            raise ErrorProveedorLLM(f"Gemini falló: {exc}") from exc


class ProveedorCohere:
    """Proveedor de respaldo (fallback automático si Gemini falla)."""

    nombre = "cohere"

    def __init__(self, api_key: str | None = None, modelo: str = COHERE_MODEL):
        self.api_key = api_key or COHERE_API_KEY
        self.modelo = modelo
        self._cliente = None

    def _obtener_cliente(self):
        if self._cliente is None:
            import cohere

            self._cliente = cohere.Client(self.api_key)
        return self._cliente

    def generar(self, prompt_sistema: str, prompt_usuario: str) -> str:
        try:
            cliente = self._obtener_cliente()
            respuesta = cliente.chat(
                model=self.modelo,
                preamble=prompt_sistema,
                message=prompt_usuario,
                temperature=0,
            )
            texto = getattr(respuesta, "text", None)
            if not texto:
                raise ErrorProveedorLLM("Cohere devolvió una respuesta vacía.")
            return texto
        except ErrorProveedorLLM:
            raise
        except Exception as exc:
            raise ErrorProveedorLLM(f"Cohere falló: {exc}") from exc


class ProveedorOpenAI:
    """Proveedor principal por defecto (ver LLM_PROVIDER=openai)."""

    nombre = "openai"

    def __init__(self, api_key: str | None = None, modelo: str = OPENAI_MODEL):
        self.api_key = api_key or OPENAI_API_KEY
        self.modelo = modelo
        self._cliente = None  # lazy init: evita importar el SDK en tests que mockean

    def _obtener_cliente(self):
        if self._cliente is None:
            import openai

            self._cliente = openai.OpenAI(api_key=self.api_key)
        return self._cliente

    def generar(self, prompt_sistema: str, prompt_usuario: str) -> str:
        try:
            cliente = self._obtener_cliente()
            respuesta = cliente.chat.completions.create(
                model=self.modelo,
                temperature=0,
                messages=[
                    {"role": "system", "content": prompt_sistema},
                    {"role": "user", "content": prompt_usuario},
                ],
            )
            texto = respuesta.choices[0].message.content if respuesta.choices else None
            if not texto:
                raise ErrorProveedorLLM("OpenAI devolvió una respuesta vacía.")
            return texto
        except ErrorProveedorLLM:
            raise
        except Exception as exc:
            raise ErrorProveedorLLM(f"OpenAI falló: {exc}") from exc


class ProveedorConFallback:
    """
    Combina un proveedor ``principal`` con uno ``respaldo``: si
    ``principal.generar()`` lanza ``ErrorProveedorLLM``, reintenta una
    única vez contra ``respaldo`` antes de propagar el error hacia el
    nodo llamante (que decide cómo reintentar, ver
    ``agente/nodos/clasificador.py``).

    Expone ``nombre_usado`` después de cada llamada para que los nodos
    puedan registrar en métricas (``metricas/registro.py``) qué
    proveedor terminó respondiendo -- relevante para el costo estimado y
    para detectar degradación silenciosa del proveedor principal.
    """

    def __init__(self, principal: ProveedorLLM, respaldo: ProveedorLLM):
        self.principal = principal
        self.respaldo = respaldo
        # Nombre compuesto calculado a partir de los proveedores reales
        # recibidos (antes era un string fijo "gemini+cohere", incorrecto
        # para cualquier otra combinación, p. ej. openai+gemini).
        self.nombre: str = f"{principal.nombre}+{respaldo.nombre}"
        self.nombre_usado: str = principal.nombre

    def generar(self, prompt_sistema: str, prompt_usuario: str) -> str:
        try:
            texto = self.principal.generar(prompt_sistema, prompt_usuario)
            self.nombre_usado = self.principal.nombre
            return texto
        except ErrorProveedorLLM as exc:
            logger.warning(
                "Proveedor principal (%s) falló, haciendo fallback a %s: %s",
                self.principal.nombre,
                self.respaldo.nombre,
                exc,
            )
            texto = self.respaldo.generar(prompt_sistema, prompt_usuario)
            self.nombre_usado = self.respaldo.nombre
            return texto


def obtener_proveedor_llm() -> ProveedorLLM:
    """
    Factory principal: construye el ``ProveedorLLM`` según
    ``LLM_PROVIDER`` (env var, ver ``.env.example`` y ``ci.yml``).

        LLM_PROVIDER=openai (default) -> ProveedorConFallback(OpenAI, Gemini)
        LLM_PROVIDER=gemini            -> ProveedorConFallback(Gemini, Cohere)
        LLM_PROVIDER=cohere            -> ProveedorCohere (sin fallback)

    Los nodos del grafo llaman a esta función una vez por invocación
    (no la cachean a nivel de módulo) para que el mock de
    ``tests/test_agentes.py`` -- que reemplaza esta función directamente
    -- funcione sin depender de import order.
    """
    if LLM_PROVIDER == "cohere":
        return ProveedorCohere()
    if LLM_PROVIDER == "gemini":
        return ProveedorConFallback(principal=ProveedorGemini(), respaldo=ProveedorCohere())
    return ProveedorConFallback(principal=ProveedorOpenAI(), respaldo=ProveedorGemini())
