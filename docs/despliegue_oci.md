# Despliegue en OCI (Compute + Object Storage) — guía paso a paso

Resultado final: MediFlow corriendo en una máquina virtual **Always Free** de
OCI, con una URL pública `http://IP:8501`, guardando todo en un bucket de
Object Storage. Tiempo estimado: 40–60 minutos la primera vez.

> Todo lo que se crea aquí debe ser **Always Free** (busca la etiqueta
> "Always Free eligible"). No agregues balanceadores, volúmenes extra ni nada
> que no la tenga.

Lo que necesitas tener a mano: cuenta OCI, tu clave de OpenAI y este proyecto
(repositorio o zip).

## Paso 1 — Crear el bucket

Consola OCI → **Almacenamiento → Buckets → Crear bucket**.

- Nombre: `mediflow-documentos-clinicos` (si usas otro, cámbialo en `OCI_BUCKET_NAME`).
- Nivel: **Standard**. Visibilidad: **Privado**.
- Anota el **compartimento** y la **región** (arriba a la derecha, p. ej. `sa-saopaulo-1`).

El proyecto **no crea** el bucket: debe existir antes.

## Paso 2 — Crear la llave de API (credenciales del proyecto)

Consola → icono de perfil → **Mi perfil → Claves de API → Agregar clave de API →
Generar par de claves**.

1. **Descarga la clave privada** (archivo `.pem`). Guárdala; no se puede volver a bajar.
2. Pulsa **Agregar**. La consola muestra un *archivo de configuración*: copia
   `tenancy`, `user`, `fingerprint` y `region`. Los usarás en el paso 7.

Si tu usuario no es administrador, necesita permiso sobre el bucket. Pídele a
quien administre la tenancy una política como:

```
Allow group <TU_GRUPO> to manage objects in compartment <TU_COMPARTIMENTO> where target.bucket.name='mediflow-documentos-clinicos'
Allow group <TU_GRUPO> to read buckets in compartment <TU_COMPARTIMENTO>
```

## Paso 3 — Crear la máquina virtual

Consola → **Compute → Instancias → Crear instancia**.

- **Imagen:** Canonical **Ubuntu 24.04** (o 22.04). Otras imágenes no las soporta el instalador.
- **Forma:** una marcada *Always Free eligible*:
  - `VM.Standard.E2.1.Micro` (1 GB RAM): funciona, el instalador crea 2 GB de swap.
  - `VM.Standard.A1.Flex` (ARM, hasta 4 OCPU / 24 GB): mejor, si hay cupo. Si dice
    "Out of host capacity", prueba otro dominio de disponibilidad o usa la Micro.
- **Red:** deja la VCN y subred públicas, con **IP pública asignada**.
- **Claves SSH:** *Generar par de claves* y **descarga la privada**.

Cuando esté en estado *En ejecución*, anota su **IP pública**.

**Abrir el puerto 8501** (imprescindible): Consola → **Red → Redes virtuales en la
nube →** tu VCN → tu subred → **Lista de seguridad → Agregar reglas de entrada**:
CIDR de origen `0.0.0.0/0` (o tu IP con `/32`), protocolo **TCP**, puerto de
destino **8501**. No abras el 8000: la API queda solo interna, a propósito.

## Paso 4 — Conectarte por SSH (desde PowerShell)

Windows exige permisos estrictos sobre la llave. Ajusta la ruta a tu archivo:

```powershell
$k = "C:\Users\TU_USUARIO\Downloads\ssh-key.key"
icacls $k /inheritance:r
icacls $k /grant:r "$($env:USERNAME):R"
ssh -i $k ubuntu@IP_PUBLICA
```

(Es `ubuntu` en imágenes Ubuntu.) La primera vez responde `yes`.

## Paso 5 — Llevar el proyecto a la máquina

Ya dentro de la máquina (`ubuntu@...`), elige una opción.

**A. Repositorio público en GitHub**

```bash
git clone https://github.com/maualexnino3021/Mediflow_Multiagente_Mauricio_Ni-o_2026.git mediflow
```

**B. Repositorio privado, o versión aún no subida** — desde PowerShell, en tu PC:

```powershell
scp -i $k "C:\ruta\mediflow-corregido-ONE-G10_F20092026V4.zip" ubuntu@IP_PUBLICA:~/mediflow.zip
```

y en la máquina:

```bash
sudo apt-get install -y unzip && unzip -q mediflow.zip && ls mediflow
```

## Paso 6 — Copiar la llave privada de OCI

En PowerShell (tu PC):

```powershell
ssh -i $k ubuntu@IP_PUBLICA "mkdir -p ~/.oci && chmod 700 ~/.oci"
scp -i $k "C:\ruta\a\tu\oci_api_key.pem" ubuntu@IP_PUBLICA:.oci/oci_api_key.pem
ssh -i $k ubuntu@IP_PUBLICA "chmod 600 ~/.oci/oci_api_key.pem"
```

## Paso 7 — Instalar y configurar (un solo comando, repetible)

En la máquina:

```bash
cd ~/mediflow
bash deploy/instalar.sh
```

La primera ejecución instala todo (unos minutos), crea `.env` y **te lista
exactamente qué falta**. Complétalo:

```bash
nano .env
```

| Variable | Qué poner |
|---|---|
| `OPENAI_API_KEY` | tu clave de OpenAI |
| `OCI_TENANCY_OCID`, `OCI_USER_OCID`, `OCI_FINGERPRINT` | del paso 2 |
| `OCI_REGION` | la región del bucket (paso 1) |
| `OCI_BUCKET_NAME` | solo si no usaste el nombre por defecto |
| `ADMIN_PASSWORD` | clave de la sección Administración |
| `ACCESO_PASSWORD` | clave para entrar a la interfaz (**recomendada**) |

Guarda (`Ctrl+O`, Enter, `Ctrl+X`) y **vuelve a ejecutar**:

```bash
bash deploy/instalar.sh
```

Esta vez: prueba el bucket (`[OK]` en cada capa), arranca los servicios y
termina mostrando `URL: http://IP:8501`. Si algo falla, el mensaje dice qué
corregir; corrígelo y ejecuta el mismo comando otra vez.

## Paso 8 — Verificar

1. Abre la URL, entra con `ACCESO_PASSWORD`.
2. **Administración → Enviar alerta de prueba**: debe llegar a Slack y al correo.
3. Sube archivos de `documentos_prueba/` (PDF nativo, escaneado, fotos).
4. En la consola de OCI abre el bucket: deben aparecer `recibidos/`, `procesados/`,
   `metricas/` y `auditoria_humana/`. Esa captura es tu evidencia de OCI.

## Actualizar después

Manual, en la máquina:

```bash
cd ~/mediflow && git pull && .venv/bin/pip install -r requirements.txt && sudo systemctl restart mediflow-api mediflow-frontend
```

Automático: el workflow **Despliegue - MediFlow** (Actions → *Run workflow*,
escribe `desplegar`). Secrets: `OCI_HOST`, `OCI_SSH_USER`, `OCI_SSH_PRIVATE_KEY`;
opcionales `ENV_FILE_CONTENT` y `OCI_API_KEY_PEM` (si están vacíos no se toca lo
que ya hay en la máquina).

## Si algo falla

| Síntoma | Qué hacer |
|---|---|
| La URL no abre | Revisa la regla de entrada del puerto 8501 (paso 3). En la máquina: `sudo iptables -L INPUT -n | grep 8501`; si no aparece, ejecuta de nuevo `bash deploy/instalar.sh`. |
| `[X] No se pudo autenticar contra OCI` | `OCI_FINGERPRINT` debe coincidir con la clave cargada en tu usuario; revisa OCIDs y que el `.pem` sea el de esa clave. |
| `Bucket inexistente o sin permisos` | Nombre/región del bucket, o falta la política IAM (paso 2). |
| `pip` termina con `Killed` | Poca memoria: `free -m`; confirma que hay swap (el instalador lo crea) y repite. |
| `$'\r': command not found` al ejecutar el instalador | Los archivos se guardaron con saltos de línea de Windows. Ejecuta `sed -i 's/\r$//' deploy/*.sh deploy/*.service deploy/env.produccion.ejemplo` y repite. |
| Un servicio no arranca | `sudo journalctl -u mediflow-api -n 50` (o `mediflow-frontend`). |
| Todo dejó de responder días después | Oracle puede reclamar instancias Always Free inactivas. Enciéndela y verifica antes de una demo. |

## Seguridad (léelo antes de compartir la URL)

- La interfaz va por **HTTP sin cifrar**: úsala solo con **datos ficticios**. Para datos reales hace falta un proxy con HTTPS.
- Define siempre `ACCESO_PASSWORD`: sin ella, cualquiera con la URL puede procesar documentos con **tu** crédito de OpenAI.
- La API solo escucha dentro de la máquina; no se expone a internet.
- Nunca subas `.env` ni el `.pem` a GitHub (ya están en `.gitignore`).
