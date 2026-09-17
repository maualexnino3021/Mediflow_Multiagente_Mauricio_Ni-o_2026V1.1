"""
ingesta.normalizador

Segundo paso del tramo de ingesta (ver README, nodo "Ingesta y Preprocesamiento":
in: markdown_normalizado -> out: documento_normalizado).

Toma el `markdown_crudo` de `conversion_markdown.convertir_a_markdown()` -que
puede traer artefactos de ensamblado (marcadores de página, espacios/saltos de
línea inconsistentes entre lo que viene de MinerU y lo que devuelve OpenAI
Vision, encabezados mal jerarquizados)- y lo deja en una forma canónica y
estable.

"Estable" es la palabra clave: dos conversiones del mismo documento físico
deben producir el mismo `markdown_normalizado` byte a byte, porque
`idempotencia.calcular_hash()` se calcula sobre este texto, no sobre el PDF
original. Si la normalización no fuera determinista, la deduplicación por
hash fallaría de forma silenciosa.
"""

from __future__ import annotations

import re

from .esquemas_ingesta import DocumentoConvertido

# Comentarios de página inyectados por conversion_markdown.py -- se conservan
# como referencia de auditoría pero se normalizan a un formato único.
_PATRON_MARCADOR_PAGINA = re.compile(r"<!--\s*página\s+(\d+)\s*-->", re.IGNORECASE)

# 3+ saltos de línea consecutivos -> exactamente 2 (un párrafo en blanco).
_PATRON_LINEAS_EN_BLANCO_EXCESIVAS = re.compile(r"\n{3,}")

# Espacios/tabs al final de línea, típico de OCR.
_PATRON_ESPACIOS_FINALES = re.compile(r"[ \t]+(?=\n)")

# Encabezados sin espacio después de los '#' (ej. "##Diagnóstico" -> "## Diagnóstico")
_PATRON_ENCABEZADO_SIN_ESPACIO = re.compile(r"^(#{1,6})([^#\s])", re.MULTILINE)


def normalizar_markdown(documento_convertido: DocumentoConvertido) -> str:
    """
    Normaliza `documento_convertido.markdown_crudo` a una forma canónica.

    Reglas aplicadas, en orden (el orden importa: cada regex asume que la
    anterior ya limpió el texto):
      1. Unificar el formato de los marcadores de página.
      2. Normalizar terminadores de línea (CRLF/CR -> LF).
      3. Quitar espacios/tabs al final de cada línea.
      4. Separar '#' pegado al texto del encabezado.
      5. Colapsar 3+ líneas en blanco consecutivas a máximo 2.
      6. Recortar espacio en blanco al inicio/fin del documento completo.

    No reescribe el contenido clínico en sí (eso sería alterar la fuente de
    verdad del documento): solo normaliza forma, nunca fondo.
    """
    texto = documento_convertido.markdown_crudo

    texto = texto.replace("\r\n", "\n").replace("\r", "\n")

    texto = _PATRON_MARCADOR_PAGINA.sub(
        lambda m: f"<!-- página {int(m.group(1))} -->", texto
    )

    texto = _PATRON_ESPACIOS_FINALES.sub("", texto)

    texto = _PATRON_ENCABEZADO_SIN_ESPACIO.sub(r"\1 \2", texto)

    texto = _PATRON_LINEAS_EN_BLANCO_EXCESIVAS.sub("\n\n", texto)

    return texto.strip()
