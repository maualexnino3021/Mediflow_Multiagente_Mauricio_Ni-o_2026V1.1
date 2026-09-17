"""
Paquete `almacenamiento_oci` (namespace propio del proyecto).

NOTA HISTÓRICA / POR QUÉ ESTE PAQUETE NO SE LLAMA `oci`: en una versión
anterior este paquete vivía en `oci/`, el mismo nombre que el SDK real de
Oracle Cloud Infrastructure (`pip install oci`). Con el directorio del
proyecto en `sys.path` (como arranca `uvicorn api.main:app` o `pytest`
con `pythonpath=["."]`), `import oci` dentro de `cliente_storage.py`
resolvía al paquete local, no al SDK de PyPI, porque Python ya tenía
`sys.modules["oci"]` apuntando al paquete del proyecto. Esto rompía
`_obtener_cliente()` en producción (`AttributeError: module 'oci' has no
attribute 'object_storage'`) de forma invisible para los tests, que
mockean el storage y nunca llegan a ese import. Se renombró el paquete a
`almacenamiento_oci` para eliminar la colisión de raíz -- ver
`cliente_storage.py` para el import real del SDK.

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
