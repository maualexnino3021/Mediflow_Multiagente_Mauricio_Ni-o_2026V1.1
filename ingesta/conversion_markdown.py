"""
ingesta.conversion_markdown

Primer nodo del pipeline (ver README, sección "Módulo de Conversión a Markdown").

1. Se extrae, por cada página del PDF (o la imagen suelta), el texto nativo
   y una bandera de si requiere OCR (ver `_extraer_local` / `UMBRAL_TEXTO_
   NATIVO_MINIMO`).
2. Por cada página que requiere OCR (escaneada / baja calidad / solo
   imagen), esa página específica se delega a OpenAI GPT-4o Vision para
   transcribirla a texto.
3. El resultado se ensambla en un único Markdown crudo + metadata.

Este módulo NO normaliza (eso es `normalizador.py`) ni calcula el hash
(eso es `idempotencia.py`) — solo convierte. Mantenerlo separado permite
reintentar la conversión sin repetir normalización ni idempotencia.

NOTA HISTÓRICA (corrección de revisión): la versión anterior de este
módulo intentaba usar MinerU (paquete `magic-pdf`, clase `UNIPipe`) con
una llamada marcada `# TODO(equipo): adaptar a la API real`, que no
correspondía a ninguna versión publicada conocida del paquete -- es decir,
la ingesta de PDF/imagen nunca funcionó, ni siquiera localmente. Se
reemplazó por **PyMuPDF** (`pip install pymupdf`, se importa como
`pymupdf`), que hace ambas cosas que este módulo necesita sin depender de
binarios del sistema (no requiere Poppler ni Tesseract):

  - Extracción de texto nativo por página (`pagina.get_text()`).
  - Renderizado de una página a imagen PNG (`pagina.get_pixmap()`) para
    las páginas que se enrutan a OpenAI Vision.

`MINERU_MODE`/`MINERU_API_URL` se conservan como nombres de variable de
entorno (ver `.env.example`) para no romper configuración existente del
equipo, aunque ya no invocan MinerU específicamente: `MINERU_MODE=local`
ahora usa PyMuPDF, y `MINERU_MODE=api` sigue delegando a un servicio HTTP
propio del equipo con el mismo contrato de antes (útil si el equipo
prefiere correr MinerU real como microservicio en vez de la extracción
local con PyMuPDF).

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
MINERU_MODE = os.getenv("MINERU_MODE", "local")  # local (PyMuPDF) | api
MINERU_API_URL = os.getenv("MINERU_API_URL", "")
UMBRAL_TEXTO_NATIVO_MINIMO = int(os.getenv("UMBRAL_TEXTO_NATIVO_MINIMO", "20"))
"""
Cantidad mínima de caracteres de texto nativo (tras `strip()`) para que una
página de PDF se considere "con texto" y NO se enrute a OCR. Páginas
escaneadas o de solo-imagen típicamente extraen 0 caracteres con PyMuPDF;
el umbral bajo (no 0) también cubre páginas con una capa de texto nativo
espuria/residual (p. ej. un encabezado impreso) que no alcanza para
considerarse contenido real.
"""

DPI_RENDER_OCR = int(os.getenv("DPI_RENDER_OCR", "200"))
"""DPI usado al renderizar una página a PNG para enviarla a OpenAI Vision."""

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


class ClienteExtractorPDF:
    """
    Extrae texto nativo y detecta páginas que requieren OCR.

    Se abstrae detrás de esta clase a propósito: el equipo puede correr la
    extracción local con PyMuPDF (`MINERU_MODE=local`, el default) o
    delegarla a un servicio HTTP propio (`MINERU_MODE=api`, p. ej. un
    microservicio de MinerU real) sin que el resto del pipeline cambie una
    sola línea. Ver la nota histórica en el docstring del módulo sobre por
    qué esta clase ya no envuelve MinerU/`magic-pdf` directamente.
    """

    def __init__(self, modo: str = MINERU_MODE, api_url: str = MINERU_API_URL):
        self.modo = modo
        self.api_url = api_url
        if modo == "api" and not api_url:
            raise ValueError("MINERU_API_URL es obligatorio cuando MINERU_MODE=api")

    def extraer_paginas(self, contenido_bytes: bytes, tipo_archivo: TipoArchivo) -> list[PaginaExtraida]:
        """
        Devuelve una página extraída por cada página del PDF (o una sola
        "página" para imágenes sueltas).
        """
        if self.modo == "local":
            return self._extraer_local(contenido_bytes, tipo_archivo)
        return self._extraer_via_api(contenido_bytes, tipo_archivo)

    def _extraer_local(self, contenido_bytes: bytes, tipo_archivo: TipoArchivo) -> list[PaginaExtraida]:
        if tipo_archivo == TipoArchivo.IMAGEN:
            # Una imagen suelta (foto de una receta, de un estudio, etc.) no
            # tiene "texto nativo" que extraer: es directamente una única
            # página que requiere OCR vía OpenAI Vision.
            return [
                PaginaExtraida(
                    numero=1,
                    texto_nativo="",
                    requiere_ocr=True,
                    imagen_base64=base64.b64encode(contenido_bytes).decode("utf-8"),
                )
            ]

        try:
            import pymupdf  # type: ignore
        except ImportError as exc:  # pragma: no cover - depende del entorno del equipo
            raise ErrorConversionMarkdown(
                "PyMuPDF (paquete `pymupdf`) no está instalado. "
                "Instálalo (`pip install pymupdf`) o usa MINERU_MODE=api."
            ) from exc

        try:
            documento_pdf = pymupdf.open(stream=contenido_bytes, filetype="pdf")
        except Exception as exc:
            raise ErrorConversionMarkdown(f"No se pudo abrir el PDF: {exc}") from exc

        try:
            if documento_pdf.page_count == 0:
                raise ErrorConversionMarkdown("El PDF no contiene páginas.")

            paginas: list[PaginaExtraida] = []
            for idx, pagina_pdf in enumerate(documento_pdf, start=1):
                texto_nativo = pagina_pdf.get_text().strip()
                requiere_ocr = len(texto_nativo) < UMBRAL_TEXTO_NATIVO_MINIMO

                imagen_base64 = None
                if requiere_ocr:
                    pixmap = pagina_pdf.get_pixmap(dpi=DPI_RENDER_OCR)
                    imagen_base64 = base64.b64encode(pixmap.tobytes("png")).decode("utf-8")

                paginas.append(
                    PaginaExtraida(
                        numero=idx,
                        texto_nativo=texto_nativo,
                        requiere_ocr=requiere_ocr,
                        imagen_base64=imagen_base64,
                    )
                )
            return paginas
        finally:
            documento_pdf.close()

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


# Alias retrocompatible: código o notebooks del equipo que todavía
# importen `ClienteMinerU` (el nombre anterior a esta corrección) siguen
# funcionando sin cambios.
ClienteMinerU = ClienteExtractorPDF


def _detectar_mime_imagen(imagen_base64: str) -> str:
    """
    Detecta el tipo MIME real (png/jpeg/gif/webp) a partir de los primeros
    bytes de la imagen. Antes se declaraba siempre `image/png`, lo que era
    incorrecto para fotos JPEG subidas directamente como IMAGEN (las páginas
    de PDF renderizadas por PyMuPDF sí son PNG).
    """
    try:
        cabecera = base64.b64decode(imagen_base64[:32] + "=" * (-len(imagen_base64[:32]) % 4))
    except Exception:
        return "image/png"
    if cabecera.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if cabecera.startswith(b"GIF8"):
        return "image/gif"
    if cabecera[:4] == b"RIFF" and cabecera[8:12] == b"WEBP":
        return "image/webp"
    return "image/png"


class ClienteVisionOCR:
    """Envoltura sobre OpenAI GPT-4o Vision, usada solo para páginas escaneadas."""

    def __init__(self, api_key: str | None = None, modelo: str = "gpt-4o"):
        self._cliente = OpenAI(api_key=api_key or os.getenv("OPENAI_API_KEY"))
        self.modelo = modelo

    def transcribir_pagina(self, imagen_base64: str) -> str:
        ultimo_error: Exception | None = None
        mime = _detectar_mime_imagen(imagen_base64)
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
                                        "url": f"data:{mime};base64,{imagen_base64}"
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
    cliente_mineru: ClienteExtractorPDF | None = None,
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
            nombre_archivo_original=documento.nombre_archivo_original,
            paginas_totales=1,
            paginas_via_ocr=0,
        )
        return DocumentoConvertido(markdown_crudo=markdown_crudo, metadata=metadata)

    if not documento.contenido_base64:
        raise ValueError(
            f"DocumentoRecibido {documento.documento_id} es {documento.tipo_archivo} "
            "pero no trae contenido_base64."
        )

    mineru = cliente_mineru or ClienteExtractorPDF()
    # `vision` se instancia de forma perezosa (ver el `for` de abajo): crear
    # `ClienteVisionOCR()` exige `OPENAI_API_KEY`, y un PDF de texto nativo
    # (o un documento TEXTO/JSON, que ni siquiera entra a esta función) no
    # debería depender de esa credencial si ninguna página requiere OCR.
    vision = cliente_vision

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
            if vision is None:
                vision = ClienteVisionOCR()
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
        nombre_archivo_original=documento.nombre_archivo_original,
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
