"""
metricas.registro

Instrumentación por documento individual: se construye un `EventoMetricas`
al final de cada ejecución del grafo (ver `agente/grafo.ejecutar_grafo`) y
se persiste en OCI bajo `/metricas/{hash_documento}.json` (ver
`almacenamiento_oci/rutas_bucket.RutasBucket.metricas`).

Este archivo cumple doble función en el diseño:
  1. Observabilidad: latencia, proveedor LLM usado, costo estimado.
  2. Idempotencia: `ingesta.idempotencia.ya_procesado()` verifica
     justamente la existencia de este objeto para decidir si un
     documento ya fue procesado (ver docstring de ese módulo).

Por eso `RegistradorMetricas.registrar_evento()` debe ser el último paso
de una ejecución exitosa del grafo: escribirlo antes de tiempo marcaría un
documento como "procesado" sin que realmente lo esté.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol, runtime_checkable

from agente.esquemas_clinicos import (
    DecisionEnrutamiento,
    ResultadoClasificacion,
    ResultadoScore,
)
from almacenamiento_oci.rutas_bucket import RutasBucket

logger = logging.getLogger("mediflow.metricas.registro")


@runtime_checkable
class ClienteStorageMetricas(Protocol):
    """
    Subconjunto de `almacenamiento_oci.cliente_storage.ClienteStorageOCI` que necesita
    este módulo -- protocolo estructural para que `tests/test_agentes.py`
    y `tests/test_grafo_e2e.py` puedan mockear el storage sin credenciales
    reales.
    """

    def subir_json(self, ruta: str, datos: dict[str, Any]) -> None: ...


@dataclass
class EventoMetricas:
    """
    Registro completo de una ejecución del grafo para un documento.

    Se serializa tal cual a `/metricas/{hash_documento}.json`; los campos
    siguen deliberadamente nombres planos (no anidan los modelos Pydantic
    completos) para que `agregador.py` y el panel de Streamlit puedan
    leerlos sin reconstruir los modelos de dominio.
    """

    documento_id: str
    hash_documento: str
    tipo_documento: str
    nivel_urgencia: str
    confianza_clasificacion: float
    score_confianza_global: float
    tipo_decision: str
    requiere_auditoria_humana: bool
    requiere_alerta_urgente: bool
    intentos_clasificacion: int
    latencia_total_segundos: float
    paginas_totales: int
    paginas_via_ocr: int
    errores: list[str] = field(default_factory=list)
    proveedor_llm_usado: str | None = None
    registrado_en: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    # --- Campos agregados para métricas POR DOCUMENTO (todos opcionales: los
    # eventos ya guardados sin estos campos siguen siendo válidos y
    # `metricas/agregador.py` los lee con `.get`). ---
    tipo_archivo: str | None = None
    nombre_archivo: str | None = None
    canal_origen: str | None = None
    resumen: str | None = None
    notificaciones: dict[str, str] = field(default_factory=dict)
    detalle: dict[str, Any] = field(default_factory=dict)
    """
    `{"clasificacion": {...}, "datos_extraidos": {...}}` serializados: permiten
    que un reenvío del mismo documento (idempotencia) devuelva el resultado
    completo en vez de solo la decisión, y que el panel muestre el detalle de
    cada documento sin volver a correr el grafo.
    """

    def a_dict(self) -> dict[str, Any]:
        return {
            "documento_id": self.documento_id,
            "hash_documento": self.hash_documento,
            "tipo_documento": self.tipo_documento,
            "nivel_urgencia": self.nivel_urgencia,
            "confianza_clasificacion": self.confianza_clasificacion,
            "score_confianza_global": self.score_confianza_global,
            "tipo_decision": self.tipo_decision,
            "requiere_auditoria_humana": self.requiere_auditoria_humana,
            "requiere_alerta_urgente": self.requiere_alerta_urgente,
            "intentos_clasificacion": self.intentos_clasificacion,
            "latencia_total_segundos": self.latencia_total_segundos,
            "paginas_totales": self.paginas_totales,
            "paginas_via_ocr": self.paginas_via_ocr,
            "errores": self.errores,
            "proveedor_llm_usado": self.proveedor_llm_usado,
            "registrado_en": self.registrado_en,
            "tipo_archivo": self.tipo_archivo,
            "nombre_archivo": self.nombre_archivo,
            "canal_origen": self.canal_origen,
            "resumen": self.resumen,
            "notificaciones": self.notificaciones,
            "detalle": self.detalle,
        }


class RegistradorMetricas:
    """
    Construye y persiste `EventoMetricas` para cada documento procesado
    por el grafo.

    Recibe el `ClienteStorageMetricas` por inyección de dependencias
    (nunca lo instancia internamente) siguiendo el mismo patrón que
    `ingesta.idempotencia.ya_procesado()`: permite mockear en tests y
    reutilizar el mismo cliente OCI construido en `api/dependencias.py`.
    """

    def __init__(self, cliente_storage: ClienteStorageMetricas):
        self.cliente_storage = cliente_storage

    def construir_evento(
        self,
        *,
        documento_id: str,
        hash_documento: str,
        clasificacion: ResultadoClasificacion,
        score: ResultadoScore,
        decision: DecisionEnrutamiento,
        errores: list[str],
        latencia_total_segundos: float,
        paginas_totales: int,
        paginas_via_ocr: int,
        proveedor_llm_usado: str | None = None,
        tipo_archivo: str | None = None,
        nombre_archivo: str | None = None,
        canal_origen: str | None = None,
        resumen: str | None = None,
        notificaciones: dict[str, str] | None = None,
        detalle: dict[str, Any] | None = None,
    ) -> EventoMetricas:
        return EventoMetricas(
            documento_id=documento_id,
            hash_documento=hash_documento,
            tipo_documento=clasificacion.tipo_documento.value,
            nivel_urgencia=clasificacion.nivel_urgencia.value,
            confianza_clasificacion=clasificacion.confianza,
            score_confianza_global=score.score_confianza_global,
            tipo_decision=decision.tipo.value,
            requiere_auditoria_humana=score.requiere_auditoria_humana,
            requiere_alerta_urgente=score.requiere_alerta_urgente,
            intentos_clasificacion=clasificacion.intentos_realizados,
            latencia_total_segundos=round(latencia_total_segundos, 3),
            paginas_totales=paginas_totales,
            paginas_via_ocr=paginas_via_ocr,
            errores=errores,
            proveedor_llm_usado=proveedor_llm_usado,
            tipo_archivo=tipo_archivo,
            nombre_archivo=nombre_archivo,
            canal_origen=canal_origen,
            resumen=resumen,
            notificaciones=notificaciones or {},
            detalle=detalle or {},
        )

    def registrar_evento(self, evento: EventoMetricas) -> None:
        """
        Persiste `evento` en `/metricas/{hash_documento}.json`.

        Este es el paso que, indirectamente, marca al documento como
        procesado para `ingesta.idempotencia.ya_procesado()`: debe
        llamarse solo cuando el grafo terminó exitosamente (ver
        docstring del módulo).
        """
        ruta = RutasBucket.metricas(evento.hash_documento)
        self.cliente_storage.subir_json(ruta, evento.a_dict())
        logger.info(
            "Métricas registradas para documento %s (hash=%s, decisión=%s)",
            evento.documento_id,
            evento.hash_documento[:12],
            evento.tipo_decision,
        )


class MedidorLatencia:
    """
    Cronómetro simple de contexto usado para medir
    `latencia_total_segundos` alrededor de `agente.grafo.ejecutar_grafo()`.

    Uso:
        medidor = MedidorLatencia()
        with medidor:
            ejecutar_grafo(...)
        print(medidor.segundos_transcurridos)
    """

    def __init__(self) -> None:
        self.segundos_transcurridos: float = 0.0
        self._inicio: float = 0.0

    def __enter__(self) -> MedidorLatencia:
        self._inicio = time.perf_counter()
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.segundos_transcurridos = time.perf_counter() - self._inicio
