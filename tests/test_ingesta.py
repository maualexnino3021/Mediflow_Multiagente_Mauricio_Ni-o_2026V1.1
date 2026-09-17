"""
tests.test_ingesta

Unitarios de `ingesta/`: normalización determinista, cálculo de hash e
idempotencia, y conversión a Markdown para el camino directo de
TEXTO/JSON (el camino con MinerU/OpenAI Vision requiere mocks más
elaborados y solo se verifica en `test_grafo_e2e.py` de forma indirecta
vía el dataset dorado, que usa documentos de tipo TEXTO).
"""

from __future__ import annotations

from ingesta.conversion_markdown import convertir_a_markdown
from ingesta.esquemas_ingesta import (
    DocumentoConvertido,
    DocumentoRecibido,
    MetadataDocumento,
    TipoArchivo,
)
from ingesta.idempotencia import calcular_hash, ya_procesado
from ingesta.normalizador import normalizar_markdown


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
