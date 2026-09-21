"""
tests.test_autodeteccion_storage_backend

Cubre la autodetección de `api.dependencias.obtener_cliente_storage()`
cuando `STORAGE_BACKEND` se deja vacío en el .env: debe elegir OCI si las
variables OCI_* mínimas están completas y la llave privada existe en
disco, y caer a almacenamiento local en cualquier otro caso. El override
explícito (`STORAGE_BACKEND=local` u `oci`) sigue teniendo prioridad y no
se toca en este archivo -- ya está cubierto por el resto de la suite vía
`app.dependency_overrides`.
"""

from __future__ import annotations

import os

import pytest

from almacenamiento_oci.cliente_storage import ClienteStorageOCI
from almacenamiento_oci.cliente_storage_local import ClienteStorageLocal
from api import dependencias

VARIABLES_OCI = (
    "STORAGE_BACKEND",
    "OCI_TENANCY_OCID",
    "OCI_USER_OCID",
    "OCI_FINGERPRINT",
    "OCI_PRIVATE_KEY_PATH",
    "OCI_REGION",
    "OCI_BUCKET_NAME",
)


@pytest.fixture(autouse=True)
def _limpiar_entorno_y_cache(monkeypatch: pytest.MonkeyPatch):
    for variable in VARIABLES_OCI:
        monkeypatch.delenv(variable, raising=False)
    dependencias.obtener_cliente_storage.cache_clear()
    yield
    dependencias.obtener_cliente_storage.cache_clear()


def test_sin_storage_backend_y_sin_credenciales_oci_usa_local(monkeypatch):
    cliente = dependencias.obtener_cliente_storage()
    assert isinstance(cliente, ClienteStorageLocal)


def test_sin_storage_backend_con_credenciales_oci_incompletas_usa_local(monkeypatch, tmp_path):
    llave = tmp_path / "oci_api_key.pem"
    llave.write_text("dummy")
    monkeypatch.setenv("OCI_TENANCY_OCID", "dummy")
    monkeypatch.setenv("OCI_USER_OCID", "dummy")
    monkeypatch.setenv("OCI_PRIVATE_KEY_PATH", str(llave))
    # Faltan OCI_FINGERPRINT, OCI_REGION, OCI_BUCKET_NAME a propósito.

    cliente = dependencias.obtener_cliente_storage()
    assert isinstance(cliente, ClienteStorageLocal)


def test_sin_storage_backend_con_credenciales_oci_completas_usa_oci(monkeypatch, tmp_path):
    llave = tmp_path / "oci_api_key.pem"
    llave.write_text("dummy")
    monkeypatch.setenv("OCI_TENANCY_OCID", "dummy")
    monkeypatch.setenv("OCI_USER_OCID", "dummy")
    monkeypatch.setenv("OCI_FINGERPRINT", "dummy")
    monkeypatch.setenv("OCI_PRIVATE_KEY_PATH", str(llave))
    monkeypatch.setenv("OCI_REGION", "sa-saopaulo-1")
    monkeypatch.setenv("OCI_BUCKET_NAME", "mediflow-test")

    cliente = dependencias.obtener_cliente_storage()
    assert isinstance(cliente, ClienteStorageOCI)


def test_credenciales_oci_completas_pero_llave_inexistente_usa_local(monkeypatch, tmp_path):
    llave_inexistente = tmp_path / "no_existe.pem"
    monkeypatch.setenv("OCI_TENANCY_OCID", "dummy")
    monkeypatch.setenv("OCI_USER_OCID", "dummy")
    monkeypatch.setenv("OCI_FINGERPRINT", "dummy")
    monkeypatch.setenv("OCI_PRIVATE_KEY_PATH", str(llave_inexistente))
    monkeypatch.setenv("OCI_REGION", "sa-saopaulo-1")
    monkeypatch.setenv("OCI_BUCKET_NAME", "mediflow-test")

    cliente = dependencias.obtener_cliente_storage()
    assert isinstance(cliente, ClienteStorageLocal)


def test_storage_backend_explicito_local_ignora_credenciales_oci_completas(monkeypatch, tmp_path):
    llave = tmp_path / "oci_api_key.pem"
    llave.write_text("dummy")
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("OCI_TENANCY_OCID", "dummy")
    monkeypatch.setenv("OCI_USER_OCID", "dummy")
    monkeypatch.setenv("OCI_FINGERPRINT", "dummy")
    monkeypatch.setenv("OCI_PRIVATE_KEY_PATH", str(llave))
    monkeypatch.setenv("OCI_REGION", "sa-saopaulo-1")
    monkeypatch.setenv("OCI_BUCKET_NAME", "mediflow-test")

    cliente = dependencias.obtener_cliente_storage()
    assert isinstance(cliente, ClienteStorageLocal)


def test_storage_backend_explicito_oci_se_usa_aunque_falten_credenciales(monkeypatch):
    monkeypatch.setenv("STORAGE_BACKEND", "oci")
    cliente = dependencias.obtener_cliente_storage()
    assert isinstance(cliente, ClienteStorageOCI)
