"""
almacenamiento_oci.cliente_storage_local

Backend de almacenamiento local para desarrollo/demo sin credenciales de
OCI. Implementa la misma interfaz que `ClienteStorageOCI`
(existe_objeto, subir_json, subir_texto, descargar_texto,
descargar_json, listar_objetos) pero guardando archivos en disco en vez
de en un bucket de Object Storage.

Se activa poniendo STORAGE_BACKEND=local en el .env (ver
api/dependencias.py:obtener_cliente_storage).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


class ErrorClienteStorageLocal(Exception):
    """Traduce errores de filesystem a un error propio del proyecto."""


class ClienteStorageLocal:
    def __init__(self, base_dir: str | None = None):
        self.base_dir = Path(base_dir or os.getenv("LOCAL_STORAGE_DIR", "./almacenamiento_local"))
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.bucket_name = "local"

    def _ruta_completa(self, ruta: str) -> Path:
        return self.base_dir / ruta

    def existe_objeto(self, ruta: str) -> bool:
        return self._ruta_completa(ruta).exists()

    def subir_json(self, ruta: str, datos: dict[str, Any]) -> None:
        self.subir_texto(ruta, json.dumps(datos, ensure_ascii=False, indent=2))

    def subir_texto(self, ruta: str, contenido: str) -> None:
        p = self._ruta_completa(ruta)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(contenido, encoding="utf-8")

    def descargar_texto(self, ruta: str) -> str:
        p = self._ruta_completa(ruta)
        if not p.exists():
            raise ErrorClienteStorageLocal(f"No existe: {ruta}")
        return p.read_text(encoding="utf-8")

    def descargar_json(self, ruta: str) -> dict[str, Any]:
        return json.loads(self.descargar_texto(ruta))

    def listar_objetos(self, prefijo: str) -> list[str]:
        base_prefijo = self._ruta_completa(prefijo)
        if not base_prefijo.is_dir():
            return []
        resultado = []
        for root, _dirs, files in os.walk(base_prefijo):
            for f in files:
                completa = Path(root) / f
                relativa = completa.relative_to(self.base_dir)
                resultado.append(str(relativa).replace("\\", "/"))
        return resultado
