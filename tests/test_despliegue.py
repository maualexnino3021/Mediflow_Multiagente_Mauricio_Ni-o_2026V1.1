"""
tests.test_despliegue

El kit de despliegue (deploy/, workflow, guía) debe mantenerse coherente con el
resto del proyecto: si alguien agrega una variable a `.env.example` y olvida la
plantilla de producción, el servidor arrancaría sin ella.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

RAIZ = Path(__file__).resolve().parent.parent
DEPLOY = RAIZ / "deploy"


def _claves(ruta: Path) -> set[str]:
    return {
        m.group(1)
        for linea in ruta.read_text(encoding="utf-8").splitlines()
        if (m := re.match(r"^([A-Z][A-Z0-9_]*)=", linea))
    }


def test_plantilla_de_produccion_cubre_todas_las_variables_de_env_example():
    faltan = _claves(RAIZ / ".env.example") - _claves(DEPLOY / "env.produccion.ejemplo")
    assert not faltan, f"Faltan en deploy/env.produccion.ejemplo: {sorted(faltan)}"


def test_plantilla_de_produccion_usa_oci_y_api_local():
    contenido = (DEPLOY / "env.produccion.ejemplo").read_text(encoding="utf-8")
    assert "STORAGE_BACKEND=oci" in contenido
    assert "MEDIFLOW_API_URL=http://127.0.0.1:8000" in contenido
    assert "OCI_PRIVATE_KEY_PATH=__HOME__/.oci/oci_api_key.pem" in contenido


def test_plantilla_de_produccion_no_lleva_secretos_ni_comentarios_al_final():
    for linea in (DEPLOY / "env.produccion.ejemplo").read_text(encoding="utf-8").splitlines():
        if re.match(r"^[A-Z_]+=", linea):
            assert " #" not in linea, f"Comentario al final de línea: {linea}"
    assert "sk-" not in (DEPLOY / "env.produccion.ejemplo").read_text(encoding="utf-8")


@pytest.mark.parametrize("unidad", ["mediflow-api", "mediflow-frontend"])
def test_unidades_systemd_tienen_marcadores_y_reinicio(unidad):
    texto = (DEPLOY / f"{unidad}.service").read_text(encoding="utf-8")
    assert "__USUARIO__" in texto and "__DIR__" in texto
    assert "Restart=always" in texto and "WantedBy=multi-user.target" in texto


def test_api_solo_escucha_en_localhost_y_frontend_es_app_unica():
    api = (DEPLOY / "mediflow-api.service").read_text(encoding="utf-8")
    ui = (DEPLOY / "mediflow-frontend.service").read_text(encoding="utf-8")
    assert "--host 127.0.0.1 --port 8000" in api
    assert "frontend/app.py" in ui and "--server.address 0.0.0.0" in ui


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash no disponible")
def test_instalador_tiene_sintaxis_valida():
    resultado = subprocess.run(
        ["bash", "-n", str(DEPLOY / "instalar.sh")], capture_output=True, text=True
    )
    assert resultado.returncode == 0, resultado.stderr


def test_workflow_de_despliegue_es_yaml_valido_y_no_pisa_el_env_con_vacio():
    texto = (RAIZ / ".github/workflows/despliegue.yml").read_text(encoding="utf-8")
    flujo = yaml.safe_load(texto)
    assert "desplegar" in flujo["jobs"]
    assert 'if [ -z "$ENV_FILE_CONTENT" ]' in texto  # conserva el .env si no hay secret
    assert ":8501/_stcore/health" in texto  # ya no comprueba el 8000 público
