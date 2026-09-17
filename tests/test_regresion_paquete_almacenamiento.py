"""
tests.test_regresion_paquete_almacenamiento

Regresión para el bug crítico encontrado en la revisión previa del
proyecto: un paquete propio llamado `oci/` colisionaba con el SDK real
de Oracle Cloud Infrastructure (`pip install oci`) cuando el proyecto
corría con su directorio raíz en `sys.path` (exactamente como arranca
`uvicorn api.main:app` o `pytest` con `pythonpath=["."]`, ver
`pyproject.toml`). `import oci` dentro de
`almacenamiento_oci/cliente_storage.py` resolvía entonces al paquete
local en vez del SDK de PyPI, y `ClienteStorageOCI._obtener_cliente()`
fallaba en producción con `AttributeError: module 'oci' has no attribute
'object_storage'` -- de forma invisible para la suite de tests, porque
todos mockean el storage y nunca ejercitan ese import.

La corrección fue renombrar el paquete propio a `almacenamiento_oci`.
Este test no depende de esa corrección específica por nombre: verifica
directamente la propiedad que realmente importa (que el módulo `oci`
importable en este proceso ES el SDK real, con `object_storage`
disponible), para que cualquier regresión futura -- un nuevo paquete
local que vuelva a llamarse `oci`, o cualquier otra causa de sombreado
del import -- se detecte aquí en vez de solo en un despliegue real
contra un bucket de OCI.
"""

from __future__ import annotations

import pytest


class TestElModuloOciEsElSDKReal:
    def test_import_oci_expone_object_storage(self):
        """
        Si esto falla, algo en sys.path está haciendo sombra al SDK real
        de Oracle Cloud Infrastructure (por ejemplo, un paquete local
        llamado `oci`) -- exactamente el bug histórico que rompía
        `ClienteStorageOCI._obtener_cliente()` en producción.
        """
        import oci  # type: ignore

        assert hasattr(oci, "object_storage"), (
            f"'oci' se importó desde {getattr(oci, '__file__', '<desconocido>')} "
            "y no expone 'object_storage': no es el SDK real de Oracle Cloud "
            "Infrastructure. Verifica que no exista un paquete/carpeta local "
            "llamado 'oci' compitiendo en sys.path."
        )

    def test_cliente_storage_ocio_construye_cliente_real_sin_credenciales_validas(self):
        """
        `_obtener_cliente()` debe llegar a instanciar
        `oci.object_storage.ObjectStorageClient` (y fallar, si acaso, por
        credenciales inválidas -- no por `AttributeError` de un `oci`
        equivocado). Con las credenciales dummy de `ci.yml` el SDK real
        puede o no lanzar al construir el cliente según la versión
        instalada; lo único que este test exige es que, si lanza, NO sea
        el `AttributeError` del bug histórico.
        """
        from almacenamiento_oci.cliente_storage import ClienteStorageOCI

        cliente_storage = ClienteStorageOCI(
            bucket_name="mediflow-test",
            config={
                "tenancy": "dummy",
                "user": "dummy",
                "fingerprint": "dummy",
                "key_file": "dummy",
                "region": "sa-saopaulo-1",
            },
        )
        try:
            cliente_storage._obtener_cliente()
        except AttributeError as exc:  # pragma: no cover - justo el bug histórico
            pytest.fail(
                f"_obtener_cliente() falló con AttributeError, señal del bug "
                f"histórico de colisión de paquete 'oci': {exc}"
            )
        except Exception:
            # Cualquier otra excepción (credenciales inválidas, archivo de
            # llave inexistente, etc.) es esperable con config dummy y no es
            # lo que este test regresivo verifica.
            pass
