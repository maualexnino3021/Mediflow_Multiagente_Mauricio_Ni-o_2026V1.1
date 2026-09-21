"""
scripts.probar_oci

Prueba de humo del almacenamiento configurado en `.env` (STORAGE_BACKEND=oci
u otro valor = local). Comprueba, en orden, lo que el pipeline necesita de
OCI Object Storage y explica en español qué corregir si algo falla:

  1. Variables OCI_* presentes y archivo de clave privada existente.
  2. Configuración válida según el SDK de OCI.
  3. Credenciales aceptadas (obtención del namespace de la tenancy).
  4. Escritura, existencia, lectura y listado sobre el bucket.

Uso (desde la raíz del proyecto, con el entorno virtual activado):

    python scripts/probar_oci.py

No borra nada: deja un objeto diminuto en `prueba_humo/` que puedes eliminar
desde la consola de OCI. Sin emojis a propósito: la consola de PowerShell 5
con la página de códigos por defecto falla al imprimirlos.
"""

from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(RAIZ / ".env")


def ok(texto: str) -> None:
    print(f"[OK] {texto}")


def fallo(texto: str, ayuda: str = "") -> None:
    print(f"[X]  {texto}")
    if ayuda:
        print(f"     -> {ayuda}")
    sys.exit(1)


def _enmascarar(valor: str) -> str:
    return f"{valor[:14]}...{valor[-4:]}" if len(valor) > 24 else valor


def _explicar(error: str) -> str:
    e = error.lower()
    if "notauthenticated" in e or "401" in e or "signature" in e:
        return (
            "OCI no acepta las credenciales: revisa que OCI_FINGERPRINT coincida con la "
            "llave publica cargada en tu usuario (Perfil > Claves de API), que OCI_USER_OCID "
            "y OCI_TENANCY_OCID sean los tuyos y que la llave privada (.pem) sea la del par."
        )
    if "bucketnotfound" in e or "namespacenotfound" in e:
        return (
            "El bucket no existe con ese nombre en esa region. Creelo en la consola de OCI "
            "(Almacenamiento > Buckets) o corrige OCI_BUCKET_NAME / OCI_REGION."
        )
    if "notauthorizedornotfound" in e or "403" in e or "404" in e:
        return (
            "Bucket inexistente o SIN PERMISOS (OCI responde igual en ambos casos). Confirma el "
            "nombre/region del bucket y que tu usuario pueda gestionar objetos en el "
            "compartimento del bucket (politica IAM)."
        )
    if "timed out" in e or "connection" in e or "max retries" in e:
        return "No hay conexion con OCI: revisa internet/proxy/VPN y que OCI_REGION sea correcta."
    return "Revisa el mensaje anterior y las variables OCI_* de tu .env."


def main() -> None:
    backend = os.getenv("STORAGE_BACKEND", "oci").lower()
    print(f"Backend configurado: {backend}")

    if backend != "local":
        faltantes = [
            v
            for v in ("OCI_TENANCY_OCID", "OCI_USER_OCID", "OCI_FINGERPRINT", "OCI_PRIVATE_KEY_PATH")
            if not os.getenv(v)
        ]
        if faltantes:
            fallo(
                f"Faltan variables en .env: {', '.join(faltantes)}",
                "Complétalas con los datos de Perfil > Claves de API en la consola de OCI.",
            )
        ok(
            f"Variables OCI presentes (tenancy={_enmascarar(os.environ['OCI_TENANCY_OCID'])}, "
            f"region={os.getenv('OCI_REGION', 'sa-saopaulo-1')}, "
            f"bucket={os.getenv('OCI_BUCKET_NAME', 'mediflow-documentos-clinicos')})"
        )

        clave = Path(os.environ["OCI_PRIVATE_KEY_PATH"]).expanduser()
        if not clave.is_file():
            fallo(
                f"No existe el archivo de llave privada: {clave}",
                "Usa la ruta completa al .pem; en .env escríbela con / (C:/Users/tu_usuario/.oci/llave.pem).",
            )
        ok(f"Llave privada encontrada: {clave}")

    from api.dependencias import obtener_cliente_storage

    cliente = obtener_cliente_storage()

    if backend != "local":
        import oci

        try:
            oci.config.validate_config(cliente._config)
        except Exception as exc:  # oci.exceptions.InvalidConfig
            fallo(f"Configuración OCI inválida: {exc}", "Corrige las variables OCI_* indicadas arriba.")
        ok("Configuración válida según el SDK de OCI.")

        try:
            namespace = cliente._namespace()
        except Exception as exc:
            fallo(f"No se pudo autenticar contra OCI: {exc}", _explicar(str(exc)))
        ok(f"Credenciales aceptadas (namespace de la tenancy: {namespace}).")

    ruta = f"prueba_humo/{uuid.uuid4().hex[:8]}.json"
    try:
        cliente.subir_json(ruta, {"mensaje": "prueba de humo de MediFlow", "acentos": "ñ á é í ó ú"})
        ok(f"Escritura en el bucket: {ruta}")
        if not cliente.existe_objeto(ruta):
            fallo("El objeto se subió pero existe_objeto() devuelve False.", _explicar("404"))
        ok("existe_objeto() lo encuentra.")
        leido = cliente.descargar_json(ruta)
        if leido.get("acentos") != "ñ á é í ó ú":
            fallo("El contenido leído no coincide con el escrito (problema de codificación).")
        ok("Lectura correcta (incluye acentos y ñ).")
        if ruta not in cliente.listar_objetos("prueba_humo/"):
            fallo("El objeto no aparece al listar el prefijo prueba_humo/.")
        ok("Listado por prefijo correcto.")
    except SystemExit:
        raise
    except Exception as exc:
        fallo(f"Fallo operando sobre el almacenamiento: {exc}", _explicar(str(exc)))

    print("\nAlmacenamiento listo: el pipeline puede guardar recibidos, procesados, métricas y auditoría.")
    print(f"(Puedes borrar la carpeta prueba_humo/ del bucket; quedó {ruta})")


if __name__ == "__main__":
    main()
