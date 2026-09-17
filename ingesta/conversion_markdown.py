"""
ingesta.conversion_markdown

Primer nodo del pipeline (ver README, sección "Módulo de Conversión a Markdown").

1. MinerU extrae layout, texto nativo y tablas del PDF/imagen.
2. Por cada página, si MinerU la marca como escaneada / baja calidad / solo
   imagen, esa página específica se delega a OpenAI GPT-4o Vision para
   transcribirla a texto.
3. El resultado se ensambla en un único Markdown crudo + metadata.

Este módulo NO normaliza (eso es `normalizador.py`) ni calcula el hash
(eso es `idempotencia.py`) — solo convierte. Mantenerlo separado permite
reintentar la conversión sin repetir normalización ni idempotencia.

Nota de costo/arquitectura (ver README, "Comparativa de proveedores LLM"):
Aquí OpenAI se usa de forma acotada, solo para las páginas que realmente
requieren OCR -- normalmente pocas por documento --, un uso independiente
del rol de OpenAI como proveedor principal de clasificación/extracción en
`agente/llm_provider.py` (no comparten cliente ni cuota lógica en este
código, aunque sí la misma cuenta/API key si se configura así).
"""

from __future__ import annotations

import base64
import logging
import os
from dataclasses import dataclass

from openai import OpenAI, OpenAIError

from .esquemas_ingesta import (
    DocumentoConvertido,
    DocumentoRecibido,
    MetadataDocumento,
    TipoArchivo,
)

logger = logging.getLogger("mediflow.ingesta.conversion_markdown")

MAX_RETRIES = int(os.getenv("MAX_RETRIES", "3"))
MINERU_MODE = os.getenv("MINERU_MODE", "local")  # local | api
MINERU_API_URL = os.getenv("MINERU_API_URL", "")
PROMPT_OCR_VISION = (
    "Transcribe fielmente el contenido de esta página de un documento clínico "
    "u administrativo a texto plano en Markdown. Conserva tablas, encabezados "
    "y saltos de línea relevantes. No agregues interpretación, resumen ni "
    "información que no esté visible en la imagen. Si hay texto ilegible, "
    "márcalo como [ILEGIBLE] en vez de inventarlo."
)


class ErrorConversionMarkdown(Exception):
    """Se agotaron los reintentos de conversión (MinerU y/o OpenAI Vision)."""


@dataclass
class PaginaExtraida:
    """Resultado de MinerU para una página individual del documento."""

    numero: int
    texto_nativo: str
    requiere_ocr: bool  # True si está escaneada / baja calidad / solo imagen
    imagen_base64: str | None = None  # bytes de la página, solo si requiere_ocr


class ClienteMinerU:
    """
    Envoltura delgada sobre MinerU.

    Se abstrae detrás de esta clase a propósito: el equipo puede correr MinerU
    local (paquete `magic-pdf` / CLI de MinerU) o como servicio HTTP propio
    (MINERU_MODE=api) sin que el resto del pipeline cambie una sola línea.
    """

    def __init__(self, modo: str = MINERU_MODE, api_url: str = MINERU_API_URL):
        self.modo = modo
        self.api_url = api_url
        if modo == "api" and not api_url:
            raise ValueError("MINERU_API_URL es obligatorio cuando MINERU_MODE=api")

    def extraer_paginas(self, contenido_bytes: bytes, tipo_archivo: TipoArchivo) -> list[PaginaExtraida]:
        """
        Corre MinerU sobre el documento y devuelve una página extraída por
        cada página del PDF (o una sola "página" para imágenes sueltas).

        La implementación real de parsing queda marcada con TODO porque
        depende de la versión de MinerU instalada por el equipo; esta
        envoltura ya deja resuelto el contrato de entrada/salida para que
        el resto del pipeline (y los tests) no dependan de esos detalles.
        """
        if self.modo == "local":
            return self._extraer_local(contenido_bytes, tipo_archivo)
        return self._extraer_via_api(contenido_bytes, tipo_archivo)

    def _extraer_local(self, contenido_bytes: bytes, tipo_archivo: TipoArchivo) -> list[PaginaExtraida]:
        try:
            from magic_pdf.pipe.UNIPipe import UNIPipe  # type: ignore
        except ImportError as exc:  # pragma: no cover - depende del entorno del equipo
            raise ErrorConversionMarkdown(
                "MinerU (paquete magic-pdf) no está instalado. "
                "Instálalo o usa MINERU_MODE=api."
            ) from exc

        # TODO(equipo): adaptar a la API real de la versión de MinerU instalada.
        # Contrato esperado: por cada página, texto nativo extraído y una bandera
        # de "requiere_ocr" cuando MinerU detecta que la página es imagen pura
        # o su capa de texto nativo viene vacía/de muy baja confianza.
        pipe = UNIPipe(contenido_bytes, {"is_ocr": False}, "")  # type: ignore
        resultado_mineru = pipe.pipe_parse()  # type: ignore

        paginas: list[PaginaExtraida] = []
        for idx, pagina in enumerate(resultado_mineru.get("pages", []), start=1):
            texto_nativo = pagina.get("texto", "") or ""
            requiere_ocr = pagina.get("es_escaneada", False) or len(texto_nativo.strip()) < 20
            paginas.append(
                PaginaExtraida(
                    numero=idx,
                    texto_nativo=texto_nativo,
                    requiere_ocr=requiere_ocr,
                    imagen_base64=pagina.get("imagen_base64") if requiere_ocr else None,
                )
            )
        if not paginas:
            # Documento de una sola imagen (tipo_archivo=IMAGEN): una única "página".
            paginas.append(
                PaginaExtraida(
                    numero=1,
                    texto_nativo="",
                    requiere_ocr=True,
                    imagen_base64=base64.b64encode(contenido_bytes).decode("utf-8"),
                )
            )
        return paginas

    def _extraer_via_api(self, contenido_bytes: bytes, tipo_archivo: TipoArchivo) -> list[PaginaExtraida]:
        import requests

        respuesta = requests.post(
            self.api_url,
            files={"documento": contenido_bytes},
            data={"tipo_archivo": tipo_archivo.value},
            timeout=60,
        )
        respuesta.raise_for_status()
        datos = respuesta.json()
        return [
            PaginaExtraida(
                numero=p["numero"],
                texto_nativo=p.get("texto_nativo", ""),
                requiere_ocr=p.get("requiere_ocr", False),
                imagen_base64=p.get("imagen_base64"),
            )
            for p in datos.get("paginas", [])
        ]


class ClienteVisionOCR:
    """Envoltura sobre OpenAI GPT-4o Vision, usada solo para páginas escaneadas."""

    def __init__(self, api_key: str | None = None, modelo: str = "gpt-4o"):
        self._cliente = OpenAI(api_key=api_key or os.getenv("OPENAI_API_KEY"))
        self.modelo = modelo

    def transcribir_pagina(self, imagen_base64: str) -> str:
        ultimo_error: Exception | None = None
        for intento in range(1, MAX_RETRIES + 1):
            try:
                respuesta = self._cliente.chat.completions.create(
                    model=self.modelo,
                    messages=[
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": PROMPT_OCR_VISION},
                                {
                                    "type": "image_url",
                                    "image_url": {
                                        "url": f"data:image/png;base64,{imagen_base64}"
                                    },
                                },
                            ],
                        }
                    ],
                    max_tokens=2000,
                    temperature=0,
                )
                return respuesta.choices[0].message.content or ""
            except OpenAIError as exc:
                ultimo_error = exc
                logger.warning(
                    "OpenAI Vision falló (intento %s/%s): %s", intento, MAX_RETRIES, exc
                )
        raise ErrorConversionMarkdown(
            f"OpenAI Vision agotó {MAX_RETRIES} reintentos: {ultimo_error}"
        )


def convertir_a_markdown(
    documento: DocumentoRecibido,
    cliente_mineru: ClienteMinerU | None = None,
    cliente_vision: ClienteVisionOCR | None = None,
) -> DocumentoConvertido:
    """
    Punto de entrada del módulo. Orquesta MinerU + OpenAI Vision según el
    flujograma "Módulo de Conversión a Markdown" del README.

    Para documentos de tipo TEXTO/JSON no se invoca ni MinerU ni Vision:
    el texto ya viene plano y se ensambla directo (evita costo y latencia
    innecesarios en la mayoría de los casos de prueba del hackathon).
    """
    if not documento.tiene_contenido():
        raise ValueError(
            f"DocumentoRecibido {documento.documento_id} no trae texto ni contenido_base64."
        )

    if documento.tipo_archivo in (TipoArchivo.TEXTO, TipoArchivo.JSON):
        markdown_crudo = documento.documento_texto or ""
        metadata = MetadataDocumento(
            documento_id=documento.documento_id,
            tipo_archivo=documento.tipo_archivo,
            canal_origen=documento.canal_origen,
            paginas_totales=1,
            paginas_via_ocr=0,
        )
        return DocumentoConvertido(markdown_crudo=markdown_crudo, metadata=metadata)

    if not documento.contenido_base64:
        raise ValueError(
            f"DocumentoRecibido {documento.documento_id} es {documento.tipo_archivo} "
            "pero no trae contenido_base64."
        )

    mineru = cliente_mineru or ClienteMinerU()
    vision = cliente_vision or ClienteVisionOCR()

    contenido_bytes = base64.b64decode(documento.contenido_base64)
    paginas = mineru.extraer_paginas(contenido_bytes, documento.tipo_archivo)

    partes_markdown: list[str] = []
    paginas_via_ocr = 0
    for pagina in paginas:
        if pagina.requiere_ocr:
            if not pagina.imagen_base64:
                raise ErrorConversionMarkdown(
                    f"Página {pagina.numero} de {documento.documento_id} requiere OCR "
                    "pero MinerU no entregó imagen_base64."
                )
            texto_pagina = vision.transcribir_pagina(pagina.imagen_base64)
            paginas_via_ocr += 1
        else:
            texto_pagina = pagina.texto_nativo

        partes_markdown.append(f"<!-- página {pagina.numero} -->\n{texto_pagina.strip()}")

    markdown_crudo = "\n\n".join(partes_markdown)
    metadata = MetadataDocumento(
        documento_id=documento.documento_id,
        tipo_archivo=documento.tipo_archivo,
        canal_origen=documento.canal_origen,
        paginas_totales=len(paginas),
        paginas_via_ocr=paginas_via_ocr,
    )
    logger.info(
        "Documento %s convertido: %s páginas, %s vía OpenAI Vision",
        documento.documento_id,
        len(paginas),
        paginas_via_ocr,
    )
    return DocumentoConvertido(markdown_crudo=markdown_crudo, metadata=metadata)
