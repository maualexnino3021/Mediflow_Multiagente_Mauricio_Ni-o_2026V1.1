"""
almacenamiento_oci.cliente_storage

Envoltura delgada sobre el SDK oficial de Oracle Cloud Infrastructure
(paquete `oci` en PyPI, importado más abajo como `oci_sdk` -- ver
`_obtener_cliente` y la nota histórica en `almacenamiento_oci/__init__.py`
sobre por qué este paquete propio no puede llamarse `oci`) para la capa
Always Free de Object Storage.

Expone exactamente los métodos que el resto del pipeline necesita
(`existe_objeto`, `subir_json`, `subir_texto`, `descargar_texto`,
`listar_objetos`), nunca el cliente crudo del SDK, para que:

  - `ingesta/idempotencia.py` pueda usar este cliente como implementación
    de su protocolo estructural `VerificadorIdempotencia` sin que
    `ingesta` importe este paquete en tiempo de ejecución salvo en el
    punto de composición (`api/dependencias.py`).
  - `tests/` puedan mockear el storage completo sin credenciales OCI
    reales (ver variables OCI dummy en `ci.yml`).

Autenticación: usa el flujo estándar de "config file" del SDK de OCI
(`~/.oci/config` o las variables `OCI_*` de `.env.example`, ver
`_config_desde_entorno`). No soporta Instance Principal en esta versión
-- el diferencial del hackathon usa una instancia Compute Always Free con
credenciales de usuario, no un recurso con identidad de instancia.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

logger = logging.getLogger("mediflow.oci.cliente_storage")


class ErrorClienteStorage(Exception):
    """Traduce cualquier excepción del SDK de OCI a un error propio del proyecto."""


def _config_desde_entorno() -> dict[str, str]:
    """
    Construye el diccionario de configuración que espera
    `oci.config` a partir de las variables de entorno del proyecto (ver
    `.env.example`), en vez de depender de que exista `~/.oci/config` en
    la máquina donde corre el proceso -- más simple de reproducir en CI
    y en la instancia Compute Always Free vía `despliegue.yml`.
    """
    return {
        "tenancy": os.getenv("OCI_TENANCY_OCID", ""),
        "user": os.getenv("OCI_USER_OCID", ""),
        "fingerprint": os.getenv("OCI_FINGERPRINT", ""),
        "key_file": os.getenv("OCI_PRIVATE_KEY_PATH", ""),
        "region": os.getenv("OCI_REGION", "sa-saopaulo-1"),
    }


class ClienteStorageOCI:
    """
    Cliente de Object Storage para el bucket único del proyecto
    (`OCI_BUCKET_NAME`).

    El cliente real del SDK (`oci.object_storage.ObjectStorageClient`) se
    inicializa de forma perezosa (`_obtener_cliente`) para que instanciar
    `ClienteStorageOCI` en `api/dependencias.py` no falle en entornos sin
    credenciales (p. ej. al importar el módulo en `tests/` antes de
    mockear), y para que las credenciales dummy de `ci.yml` nunca
    disparen una llamada de red real durante los tests.
    """

    def __init__(
        self,
        bucket_name: str | None = None,
        namespace: str | None = None,
        config: dict[str, str] | None = None,
    ):
        self.bucket_name = bucket_name or os.getenv(
            "OCI_BUCKET_NAME", "mediflow-documentos-clinicos"
        )
        self._namespace_configurado = namespace
        self._config = config or _config_desde_entorno()
        self._cliente = None

    def _obtener_cliente(self):
        if self._cliente is None:
            import oci as oci_sdk  # type: ignore

            if not hasattr(oci_sdk, "object_storage"):
                # Guardia de regresión: si algún día vuelve a existir un
                # paquete local llamado `oci` en sys.path (el bug histórico
                # que motivó el rename a `almacenamiento_oci`, ver
                # `almacenamiento_oci/__init__.py`), `import oci` resolvería
                # a ese paquete local en vez del SDK real y fallaría aquí de
                # forma silenciosa (AttributeError más adelante, no en este
                # punto). Fallar explícito y ruidoso apenas se detecta.
                raise ErrorClienteStorage(
                    "El módulo 'oci' importado no es el SDK de Oracle Cloud "
                    f"Infrastructure (le falta 'object_storage'; se importó desde "
                    f"{getattr(oci_sdk, '__file__', '<desconocido>')}). "
                    "Probablemente hay un paquete local llamado 'oci' en "
                    "sys.path colisionando con el SDK de PyPI -- no debería "
                    "ocurrir tras el rename a 'almacenamiento_oci', revisa si "
                    "se agregó un nuevo paquete/carpeta llamado 'oci'."
                )

            self._cliente = oci_sdk.object_storage.ObjectStorageClient(self._config)
        return self._cliente

    def _namespace(self) -> str:
        if self._namespace_configurado:
            return self._namespace_configurado
        cliente = self._obtener_cliente()
        self._namespace_configurado = cliente.get_namespace().data
        return self._namespace_configurado

    def existe_objeto(self, ruta: str) -> bool:
        """
        True si `ruta` existe en el bucket. Implementa el protocolo
        `ingesta.idempotencia.VerificadorIdempotencia`.

        Usa `head_object` (no `get_object`) para evitar descargar el
        contenido completo solo para verificar existencia.
        """
        try:

            cliente = self._obtener_cliente()
            cliente.head_object(self._namespace(), self.bucket_name, ruta)
            return True
        except Exception as exc:  # incluye oci_sdk.exceptions.ServiceError (404)
            codigo = getattr(exc, "status", None)
            if codigo == 404:
                return False
            logger.warning("existe_objeto(%s) falló de forma inesperada: %s", ruta, exc)
            raise ErrorClienteStorage(str(exc)) from exc

    def subir_json(self, ruta: str, datos: dict[str, Any]) -> None:
        """Serializa `datos` como JSON (UTF-8) y lo sube a `ruta`."""
        self.subir_texto(ruta, json.dumps(datos, ensure_ascii=False, indent=2))

    def subir_texto(self, ruta: str, contenido: str) -> None:
        try:
            cliente = self._obtener_cliente()
            cliente.put_object(
                self._namespace(),
                self.bucket_name,
                ruta,
                contenido.encode("utf-8"),
            )
            logger.info("Objeto subido a OCI: %s/%s", self.bucket_name, ruta)
        except Exception as exc:
            raise ErrorClienteStorage(f"No se pudo subir {ruta}: {exc}") from exc

    def descargar_texto(self, ruta: str) -> str:
        try:
            cliente = self._obtener_cliente()
            respuesta = cliente.get_object(self._namespace(), self.bucket_name, ruta)
            return respuesta.data.content.decode("utf-8")
        except Exception as exc:
            raise ErrorClienteStorage(f"No se pudo descargar {ruta}: {exc}") from exc

    def descargar_json(self, ruta: str) -> dict[str, Any]:
        return json.loads(self.descargar_texto(ruta))

    def listar_objetos(self, prefijo: str) -> list[str]:
        """Devuelve los nombres de objeto bajo `prefijo` (p. ej. 'auditoria_humana/')."""
        try:
            cliente = self._obtener_cliente()
            respuesta = cliente.list_objects(
                self._namespace(), self.bucket_name, prefix=prefijo
            )
            return [obj.name for obj in respuesta.data.objects]
        except Exception as exc:
            raise ErrorClienteStorage(f"No se pudo listar {prefijo}: {exc}") from exc
