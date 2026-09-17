"""
tests.test_ingesta

Unitarios de `ingesta/`: normalización determinista, cálculo de hash e
idempotencia, y conversión a Markdown para el camino directo de TEXTO/JSON
y para el camino de PDF/IMAGEN (extracción local con PyMuPDF + OpenAI
Vision mockeado -- el flujo completo con LLM real de clasificación/
extracción se verifica por separado en `test_grafo_e2e.py` vía el dataset
dorado, que usa documentos de tipo TEXTO).
"""

from __future__ import annotations

import base64

import pytest

from ingesta.conversion_markdown import (
    ClienteExtractorPDF,
    ErrorConversionMarkdown,
    convertir_a_markdown,
)
from ingesta.esquemas_ingesta import (
    DocumentoConvertido,
    DocumentoRecibido,
    MetadataDocumento,
    TipoArchivo,
)
from ingesta.idempotencia import calcular_hash, ya_procesado
from ingesta.normalizador import normalizar_markdown

pymupdf = pytest.importorskip(
    "pymupdf", reason="pymupdf es una dependencia de requirements.txt para ingesta de PDF"
)


def _pdf_con_texto_nativo(texto: str) -> bytes:
    """Construye un PDF real de una página con texto nativo seleccionable."""
    documento = pymupdf.open()
    pagina = documento.new_page()
    pagina.insert_text((72, 72), texto, fontsize=11)
    pdf_bytes = documento.tobytes()
    documento.close()
    return pdf_bytes


def _pdf_de_pagina_escaneada() -> bytes:
    """
    Construye un PDF real de una página SIN texto nativo (simula una
    página escaneada / solo imagen): PyMuPDF extraerá texto vacío y debe
    marcarla como `requiere_ocr=True`.
    """
    documento = pymupdf.open()
    documento.new_page()  # página en blanco, sin insert_text: 0 caracteres de texto nativo
    pdf_bytes = documento.tobytes()
    documento.close()
    return pdf_bytes


class _ClienteVisionDoble:
    """Doble de `ClienteVisionOCR` para no llamar a la API real de OpenAI."""

    def __init__(self, texto_transcrito: str = "Texto transcrito por OCR"):
        self.texto_transcrito = texto_transcrito
        self.llamadas: list[str] = []

    def transcribir_pagina(self, imagen_base64: str) -> str:
        self.llamadas.append(imagen_base64)
        return self.texto_transcrito


def _documento_texto(documento_id: str = "DOC-TEST-0001", texto: str = "## Título\nContenido") -> DocumentoRecibido:
    return DocumentoRecibido(
        documento_id=documento_id,
        tipo_archivo=TipoArchivo.TEXTO,
        documento_texto=texto,
        canal_origen="Consulta_Externa",
    )


class TestConversionMarkdown:
    def test_texto_plano_se_convierte_directo_sin_mineru_ni_vision(self):
        documento = _documento_texto(texto="## Diagnóstico\nHipertensión")
        resultado = convertir_a_markdown(documento)

        assert resultado.markdown_crudo == "## Diagnóstico\nHipertensión"
        assert resultado.metadata.paginas_totales == 1
        assert resultado.metadata.paginas_via_ocr == 0

    def test_documento_sin_contenido_lanza_valueerror(self):
        documento = DocumentoRecibido(
            documento_id="DOC-VACIO",
            tipo_archivo=TipoArchivo.TEXTO,
            canal_origen="Consulta_Externa",
        )
        try:
            convertir_a_markdown(documento)
            assert False, "Se esperaba ValueError"
        except ValueError:
            pass


class TestConversionPDFConPyMuPDF:
    """
    Regresión funcional del bug encontrado en la revisión previa: la
    ingesta de PDF/imagen era un stub roto (`magic_pdf.pipe.UNIPipe`, con
    un TODO explícito y sin cobertura real). Estos tests ejercitan el
    camino de PDF end-to-end contra un PDF real generado en memoria, sin
    mockear `ClienteExtractorPDF` -- solo se mockea `ClienteVisionOCR`
    (el cliente de OpenAI) para no depender de credenciales/red reales.
    """

    def test_pdf_con_texto_nativo_no_llama_a_vision(self):
        pdf_bytes = _pdf_con_texto_nativo("Paciente: Juan Perez. Diagnostico: Hipertension.")
        documento = DocumentoRecibido(
            documento_id="DOC-PDF-0001",
            tipo_archivo=TipoArchivo.PDF,
            contenido_base64=base64.b64encode(pdf_bytes).decode("utf-8"),
            canal_origen="Consulta_Externa",
        )
        vision_doble = _ClienteVisionDoble()

        resultado = convertir_a_markdown(documento, cliente_vision=vision_doble)

        assert "Juan Perez" in resultado.markdown_crudo
        assert "Hipertension" in resultado.markdown_crudo
        assert resultado.metadata.paginas_totales == 1
        assert resultado.metadata.paginas_via_ocr == 0
        assert vision_doble.llamadas == []  # no debió invocar OCR: había texto nativo

    def test_pdf_de_pagina_escaneada_enruta_a_vision(self):
        pdf_bytes = _pdf_de_pagina_escaneada()
        documento = DocumentoRecibido(
            documento_id="DOC-PDF-ESCANEADO",
            tipo_archivo=TipoArchivo.PDF,
            contenido_base64=base64.b64encode(pdf_bytes).decode("utf-8"),
            canal_origen="Guardia_Emergencias",
        )
        vision_doble = _ClienteVisionDoble(texto_transcrito="Contenido transcrito de la página escaneada")

        resultado = convertir_a_markdown(documento, cliente_vision=vision_doble)

        assert "Contenido transcrito de la página escaneada" in resultado.markdown_crudo
        assert resultado.metadata.paginas_totales == 1
        assert resultado.metadata.paginas_via_ocr == 1
        assert len(vision_doble.llamadas) == 1

    def test_pdf_multipagina_mezcla_texto_nativo_y_ocr(self):
        documento_pdf = pymupdf.open()
        pagina_1 = documento_pdf.new_page()
        pagina_1.insert_text((72, 72), "Pagina uno con texto nativo suficiente.", fontsize=11)
        documento_pdf.new_page()  # página dos: en blanco, requiere OCR
        pdf_bytes = documento_pdf.tobytes()
        documento_pdf.close()

        documento = DocumentoRecibido(
            documento_id="DOC-PDF-MIXTO",
            tipo_archivo=TipoArchivo.PDF,
            contenido_base64=base64.b64encode(pdf_bytes).decode("utf-8"),
            canal_origen="Consulta_Externa",
        )
        vision_doble = _ClienteVisionDoble(texto_transcrito="Texto OCR de la pagina dos")

        resultado = convertir_a_markdown(documento, cliente_vision=vision_doble)

        assert "Pagina uno con texto nativo" in resultado.markdown_crudo
        assert "Texto OCR de la pagina dos" in resultado.markdown_crudo
        assert resultado.metadata.paginas_totales == 2
        assert resultado.metadata.paginas_via_ocr == 1
        assert len(vision_doble.llamadas) == 1

    def test_imagen_suelta_va_directo_a_ocr_sin_abrir_como_pdf(self):
        contenido_falso = b"contenido-binario-de-una-foto-no-es-un-pdf-valido"
        documento = DocumentoRecibido(
            documento_id="DOC-IMG-0001",
            tipo_archivo=TipoArchivo.IMAGEN,
            contenido_base64=base64.b64encode(contenido_falso).decode("utf-8"),
            canal_origen="Farmacia_Hospitalaria",
        )
        vision_doble = _ClienteVisionDoble(texto_transcrito="Receta transcrita desde la foto")

        resultado = convertir_a_markdown(documento, cliente_vision=vision_doble)

        assert "Receta transcrita desde la foto" in resultado.markdown_crudo
        assert resultado.metadata.paginas_totales == 1
        assert resultado.metadata.paginas_via_ocr == 1
        assert len(vision_doble.llamadas) == 1
        # La imagen se pasó a Vision tal cual (no se intentó parsear como PDF).
        assert base64.b64decode(vision_doble.llamadas[0]) == contenido_falso

    def test_pdf_invalido_lanza_errorconversionmarkdown(self):
        documento = DocumentoRecibido(
            documento_id="DOC-PDF-INVALIDO",
            tipo_archivo=TipoArchivo.PDF,
            contenido_base64=base64.b64encode(b"esto no es un PDF valido").decode("utf-8"),
            canal_origen="Consulta_Externa",
        )
        with pytest.raises(ErrorConversionMarkdown):
            convertir_a_markdown(documento, cliente_vision=_ClienteVisionDoble())

    def test_extractor_pdf_se_puede_instanciar_e_inspeccionar_directamente(self):
        """Guard de API pública: `ClienteExtractorPDF` es el nombre correcto (ver rename)."""
        cliente = ClienteExtractorPDF(modo="local")
        pdf_bytes = _pdf_con_texto_nativo("Texto de prueba directo del extractor.")
        paginas = cliente.extraer_paginas(pdf_bytes, TipoArchivo.PDF)
        assert len(paginas) == 1
        assert paginas[0].requiere_ocr is False
        assert "Texto de prueba directo" in paginas[0].texto_nativo


class TestNormalizador:
    def _convertido(self, markdown_crudo: str) -> DocumentoConvertido:
        return DocumentoConvertido(
            markdown_crudo=markdown_crudo,
            metadata=MetadataDocumento(
                documento_id="DOC-TEST", tipo_archivo=TipoArchivo.TEXTO, canal_origen="Test"
            ),
        )

    def test_colapsa_lineas_en_blanco_excesivas(self):
        crudo = "Línea 1\n\n\n\n\nLínea 2"
        resultado = normalizar_markdown(self._convertido(crudo))
        assert resultado == "Línea 1\n\nLínea 2"

    def test_normaliza_crlf_a_lf(self):
        crudo = "Línea 1\r\nLínea 2\r\n"
        resultado = normalizar_markdown(self._convertido(crudo))
        assert "\r" not in resultado

    def test_separa_encabezado_pegado(self):
        crudo = "##Diagnóstico\nTexto"
        resultado = normalizar_markdown(self._convertido(crudo))
        assert resultado.startswith("## Diagnóstico")

    def test_es_determinista(self):
        crudo = "##Título\n\n\n\nTexto con espacios   \nMás texto"
        resultado_1 = normalizar_markdown(self._convertido(crudo))
        resultado_2 = normalizar_markdown(self._convertido(crudo))
        assert resultado_1 == resultado_2


class TestIdempotencia:
    def test_mismo_texto_produce_mismo_hash(self):
        assert calcular_hash("mismo contenido") == calcular_hash("mismo contenido")

    def test_textos_distintos_producen_hashes_distintos(self):
        assert calcular_hash("contenido A") != calcular_hash("contenido B")

    def test_hash_es_sha256_hexdigest_de_64_caracteres(self):
        resultado = calcular_hash("cualquier texto")
        assert len(resultado) == 64
        int(resultado, 16)  # no debe lanzar: es hexadecimal válido

    def test_ya_procesado_sin_verificador_devuelve_false(self):
        assert ya_procesado("hash-cualquiera", verificador=None) is False

    def test_ya_procesado_usa_verificador_inyectado(self):
        class VerificadorDobleExistente:
            def existe_objeto(self, ruta: str) -> bool:
                return True

        assert ya_procesado("hash-existente", verificador=VerificadorDobleExistente()) is True

    def test_ya_procesado_falla_abierto_ante_error_del_verificador(self):
        class VerificadorDobleQueFalla:
            def existe_objeto(self, ruta: str) -> bool:
                raise ConnectionError("sin red")

        assert ya_procesado("hash-cualquiera", verificador=VerificadorDobleQueFalla()) is False
