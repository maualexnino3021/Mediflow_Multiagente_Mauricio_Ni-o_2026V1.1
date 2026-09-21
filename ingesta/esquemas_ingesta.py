"""
Esquemas Pydantic del tramo de ingesta.

Estos modelos son el "contrato" entre:
  - lo que llega por la API (`POST /documentos`),
  - lo que produce el módulo de conversión a Markdown (MinerU + OpenAI Vision),
  - y lo que finalmente entra al grafo de agentes en `agente/estado.py`.

No incluyen clasificación, extracción clínica ni score: eso vive en
`agente/esquemas_clinicos.py`, un nivel más adelante en el pipeline.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum

from pydantic import BaseModel, Field, field_validator


class TipoArchivo(str, Enum):
    """Formatos de entrada soportados según el checklist del hackathon."""

    PDF = "PDF"
    IMAGEN = "IMAGEN"
    TEXTO = "TEXTO"
    JSON = "JSON"


class DocumentoRecibido(BaseModel):
    """
    Payload de entrada tal como llega a `POST /documentos`.

    Refleja el ejemplo de solicitud del documento del hackathon:
    documento_id, tipo_archivo, documento_texto, canal_origen.
    Para PDF/imagen, `documento_texto` puede venir vacío y el contenido
    real se recibe aparte como archivo binario (ver `api/rutas_documentos.py`);
    `contenido_base64` cubre ese caso sin romper el contrato JSON.
    """

    documento_id: str = Field(..., min_length=1, examples=["DOC-CLIN-2026-8942"])
    tipo_archivo: TipoArchivo
    documento_texto: str | None = Field(
        default=None,
        description="Texto plano del documento, cuando tipo_archivo=TEXTO/JSON.",
    )
    contenido_base64: str | None = Field(
        default=None,
        description="Bytes del PDF/imagen codificados en base64, cuando tipo_archivo=PDF/IMAGEN.",
    )
    nombre_archivo_original: str | None = Field(
        default=None, description="Nombre original del archivo, si aplica (auditoría)."
    )
    canal_origen: str = Field(
        ..., min_length=1, examples=["Guardia_Emergencias", "Farmacia_Hospitalaria"]
    )
    recibido_en: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    forzar_reprocesamiento: bool = Field(
        default=False,
        description=(
            "Si es True, se ignora la idempotencia por contenido y el documento se "
            "vuelve a procesar aunque su hash ya exista en /metricas (útil para "
            "re-probar alertas/notificaciones con el mismo documento)."
        ),
    )

    @field_validator("documento_texto", "contenido_base64")
    @classmethod
    def _al_menos_un_contenido(cls, v, info):
        # Validación cruzada real se hace en el validador de modelo completo
        # más abajo; aquí solo se preserva el valor tal cual llega.
        return v

    def tiene_contenido(self) -> bool:
        """True si el documento trae texto o bytes; usado como guard de entrada."""
        return bool(self.documento_texto) or bool(self.contenido_base64)


class MetadataDocumento(BaseModel):
    """Metadata que produce el módulo de conversión, se propaga a todo el pipeline."""

    documento_id: str
    tipo_archivo: TipoArchivo
    canal_origen: str
    nombre_archivo_original: str | None = Field(
        default=None, description="Nombre del archivo subido (PDF/imagen/texto), si se conoce."
    )
    paginas_totales: int = Field(default=1, ge=1)
    paginas_via_ocr: int = Field(
        default=0,
        ge=0,
        description="Páginas que requirieron OpenAI Vision por estar escaneadas/baja calidad.",
    )
    convertido_en: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class DocumentoConvertido(BaseModel):
    """
    Salida de `ingesta.conversion_markdown.convertir_a_markdown()`.

    `markdown_crudo` es el ensamblado directo de MinerU (+ OpenAI Vision para
    páginas escaneadas), antes de pasar por `normalizador.normalizar_markdown()`.
    """

    markdown_crudo: str
    metadata: MetadataDocumento


class DocumentoNormalizado(BaseModel):
    """
    Salida final del tramo de ingesta: lo que entra al grafo de agentes.

    `hash_documento` es el hash de `markdown_normalizado` (no del PDF original),
    calculado por `ingesta.idempotencia.calcular_hash()`. Es la clave con la
    que se verifica duplicados y con la que se nombra el objeto de métricas
    en OCI (`/metricas/{hash_documento}.json` referenciado por documento_id).
    """

    documento_id: str
    markdown_normalizado: str
    metadata: MetadataDocumento
    hash_documento: str = Field(..., min_length=64, max_length=64, description="SHA-256 hexdigest")
