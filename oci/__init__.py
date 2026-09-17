"""
Paquete `oci` (namespace propio del proyecto -- no confundir con el SDK
`oci` de Oracle Cloud Infrastructure, que es una dependencia de
`cliente_storage.py`, no este paquete).

Capa Always Free de Oracle Cloud Infrastructure Object Storage, usada como
almacenamiento persistente de todo el pipeline: documentos recibidos,
markdown procesado, cola de auditoría humana y reportes de métricas (ver
`rutas_bucket.py` para la convención completa de rutas).

Ningún otro paquete (`ingesta`, `agente`, `api`) importa el SDK de OCI
directamente: todos pasan por `ClienteStorageOCI`, que además implementa
el protocolo estructural `ingesta.idempotencia.VerificadorIdempotencia`.
"""

from .cliente_storage import ClienteStorageOCI
from .rutas_bucket import RutasBucket

__all__ = ["ClienteStorageOCI", "RutasBucket"]
