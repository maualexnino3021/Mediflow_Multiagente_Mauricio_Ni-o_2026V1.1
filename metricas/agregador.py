"""
metricas.agregador

Agregados sobre todos los `EventoMetricas` guardados en
`/metricas/*.json` (ver `registro.py`), consumidos por
`api/rutas_metricas.py` (GET /metricas) y `frontend/triaje.py`.

Todos los cálculos aceptan un período opcional (`desde`/`hasta`, sobre el
`registrado_en` de cada evento, en UTC): sin período se agregan todos los
documentos, como antes. `listar_eventos()` devuelve las métricas POR
DOCUMENTO del mismo período.

Calcula:
  - % de documentos que siguieron cada `tipo_decision`
    (AUTOMATICO / AUDITORIA_HUMANA / ALERTA_URGENTE).
  - Percentiles de latencia (p50 / p95).
  - Tasa de acuerdo entre agentes: fracción de documentos donde
    `campos_criticos_completos=True` Y `supera_umbral=True` a la vez que
    la clasificación tuvo alta confianza -- es decir, donde Clasificador
    y Extractor "coincidieron" en que el documento estaba listo para el
    camino automático sin intervención humana.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol, runtime_checkable

logger = logging.getLogger("mediflow.metricas.agregador")


@runtime_checkable
class ClienteStorageAgregador(Protocol):
    """Subconjunto de `ClienteStorageOCI` que necesita el agregador."""

    def listar_objetos(self, prefijo: str) -> list[str]: ...
    def descargar_json(self, ruta: str) -> dict[str, Any]: ...


@dataclass
class ResumenMetricas:
    """Salida de `AgregadorMetricas.calcular_resumen()`."""

    total_documentos: int
    porcentaje_automatico: float
    porcentaje_auditoria_humana: float
    porcentaje_alerta_urgente: float
    latencia_p50_segundos: float
    latencia_p95_segundos: float
    tasa_acuerdo_agentes: float
    total_paginas_via_ocr: int
    errores_totales: int
    por_tipo_documento: dict[str, int] = field(default_factory=dict)

    def a_dict(self) -> dict[str, Any]:
        return {
            "total_documentos": self.total_documentos,
            "porcentaje_automatico": self.porcentaje_automatico,
            "porcentaje_auditoria_humana": self.porcentaje_auditoria_humana,
            "porcentaje_alerta_urgente": self.porcentaje_alerta_urgente,
            "latencia_p50_segundos": self.latencia_p50_segundos,
            "latencia_p95_segundos": self.latencia_p95_segundos,
            "tasa_acuerdo_agentes": self.tasa_acuerdo_agentes,
            "total_paginas_via_ocr": self.total_paginas_via_ocr,
            "errores_totales": self.errores_totales,
            "por_tipo_documento": self.por_tipo_documento,
        }


def _percentil(valores_ordenados: list[float], p: float) -> float:
    """
    Percentil por interpolación lineal (método "nearest-rank" simplificado,
    suficiente para el volumen de documentos del hackathon: no se justifica
    una librería de estadística extra solo para esto).
    """
    if not valores_ordenados:
        return 0.0
    if len(valores_ordenados) == 1:
        return valores_ordenados[0]
    indice = (len(valores_ordenados) - 1) * p
    piso = math.floor(indice)
    techo = math.ceil(indice)
    if piso == techo:
        return valores_ordenados[int(indice)]
    fraccion = indice - piso
    return valores_ordenados[piso] + (valores_ordenados[techo] - valores_ordenados[piso]) * fraccion


def _a_utc(valor: datetime) -> datetime:
    """Un datetime sin zona horaria se interpreta como UTC (así se guardan los eventos)."""
    return valor.replace(tzinfo=timezone.utc) if valor.tzinfo is None else valor.astimezone(timezone.utc)


def _en_periodo(evento: dict[str, Any], desde: datetime | None, hasta: datetime | None) -> bool:
    """
    True si `evento["registrado_en"]` cae dentro de [desde, hasta] (ambos
    extremos opcionales e inclusivos). Sin filtro (ambos None) todo evento
    pasa; con filtro, un evento sin fecha legible queda fuera.
    """
    if desde is None and hasta is None:
        return True
    try:
        registrado = _a_utc(datetime.fromisoformat(str(evento["registrado_en"])))
    except (KeyError, ValueError):
        return False
    if desde is not None and registrado < _a_utc(desde):
        return False
    if hasta is not None and registrado > _a_utc(hasta):
        return False
    return True


class AgregadorMetricas:
    """
    Lee todos los objetos bajo `metricas/` en OCI y calcula un
    `ResumenMetricas` sobre ellos.

    Recibe el cliente de storage por inyección de dependencias, igual que
    `RegistradorMetricas` (ver `registro.py`), por las mismas razones de
    testabilidad.
    """

    def __init__(self, cliente_storage: ClienteStorageAgregador):
        self.cliente_storage = cliente_storage

    def _cargar_eventos(
        self, desde: datetime | None = None, hasta: datetime | None = None
    ) -> list[dict[str, Any]]:
        try:
            rutas = self.cliente_storage.listar_objetos("metricas/")
        except Exception as exc:
            # Mismo criterio de "fallar abierto" que
            # `ingesta.idempotencia.ya_procesado`: si OCI todavía no está
            # configurado o está caído, `/metricas` debe responder un
            # resumen vacío en vez de tumbar el endpoint con un 500.
            logger.warning(
                "No se pudo listar objetos de métricas en OCI (%s); "
                "se devuelve un resumen vacío.",
                exc,
            )
            return []
        eventos: list[dict[str, Any]] = []
        for ruta in rutas:
            try:
                evento = self.cliente_storage.descargar_json(ruta)
            except Exception:
                # Un objeto corrupto/parcial no debe tumbar el resumen completo.
                continue
            if _en_periodo(evento, desde, hasta):
                eventos.append(evento)
        return eventos

    def listar_eventos(
        self, desde: datetime | None = None, hasta: datetime | None = None
    ) -> list[dict[str, Any]]:
        """
        Métricas POR DOCUMENTO (un evento por documento procesado) del período
        pedido, del más reciente al más antiguo.
        """
        eventos = self._cargar_eventos(desde, hasta)
        eventos.sort(key=lambda e: str(e.get("registrado_en", "")), reverse=True)
        return eventos

    def calcular_resumen(
        self, desde: datetime | None = None, hasta: datetime | None = None
    ) -> ResumenMetricas:
        eventos = self._cargar_eventos(desde, hasta)
        total = len(eventos)

        if total == 0:
            return ResumenMetricas(
                total_documentos=0,
                porcentaje_automatico=0.0,
                porcentaje_auditoria_humana=0.0,
                porcentaje_alerta_urgente=0.0,
                latencia_p50_segundos=0.0,
                latencia_p95_segundos=0.0,
                tasa_acuerdo_agentes=0.0,
                total_paginas_via_ocr=0,
                errores_totales=0,
                por_tipo_documento={},
            )

        conteo_automatico = sum(1 for e in eventos if e.get("tipo_decision") == "AUTOMATICO")
        conteo_auditoria = sum(
            1 for e in eventos if e.get("tipo_decision") == "AUDITORIA_HUMANA"
        )
        conteo_alerta = sum(1 for e in eventos if e.get("tipo_decision") == "ALERTA_URGENTE")

        latencias = sorted(float(e.get("latencia_total_segundos", 0.0)) for e in eventos)

        acuerdos = sum(
            1
            for e in eventos
            if e.get("requiere_auditoria_humana") is False
            and e.get("requiere_alerta_urgente") is False
            and float(e.get("confianza_clasificacion", 0.0)) >= 0.75
        )

        por_tipo: dict[str, int] = {}
        for e in eventos:
            tipo = e.get("tipo_documento", "DESCONOCIDO")
            por_tipo[tipo] = por_tipo.get(tipo, 0) + 1

        return ResumenMetricas(
            total_documentos=total,
            porcentaje_automatico=round(100 * conteo_automatico / total, 2),
            porcentaje_auditoria_humana=round(100 * conteo_auditoria / total, 2),
            porcentaje_alerta_urgente=round(100 * conteo_alerta / total, 2),
            latencia_p50_segundos=round(_percentil(latencias, 0.50), 3),
            latencia_p95_segundos=round(_percentil(latencias, 0.95), 3),
            tasa_acuerdo_agentes=round(100 * acuerdos / total, 2),
            total_paginas_via_ocr=sum(int(e.get("paginas_via_ocr", 0)) for e in eventos),
            errores_totales=sum(len(e.get("errores", [])) for e in eventos),
            por_tipo_documento=por_tipo,
        )
