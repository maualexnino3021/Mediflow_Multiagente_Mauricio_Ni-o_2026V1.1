#!/usr/bin/env bash
# ==========================================================================
# MediFlow - instalador para OCI Compute (Ubuntu 22.04 / 24.04, x86 o ARM)
#
#   cd ~/mediflow && bash deploy/instalar.sh
#
# Es REPETIBLE: puedes ejecutarlo las veces que quieras.
#   1a vez  -> instala todo, crea .env desde la plantilla y te dice que falta.
#   siguientes -> cuando .env y la llave estan completos, prueba OCI, arranca
#                 los servicios y te muestra la URL publica.
# ==========================================================================
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
USUARIO="$(id -un)"
PUERTO_UI=8501
# Solo para pruebas del propio script: MEDIFLOW_OMITIR="apt,swap,firewall,systemd"
OMITIR="${MEDIFLOW_OMITIR:-}"

paso()  { echo; echo "==> $*"; }
ok()    { echo "[OK] $*"; }
aviso() { echo "[!]  $*"; }
falla() { echo "[X]  $*" >&2; exit 1; }
omitido() { [[ ",$OMITIR," == *",$1,"* ]]; }

SUDO=""
[[ $EUID -ne 0 ]] && SUDO="sudo"

[[ -f "$DIR/requirements.txt" && -f "$DIR/api/main.py" ]] \
  || falla "Ejecuta este script desde la carpeta del proyecto (la que contiene api/ y requirements.txt)."
cd "$DIR"

# ---------------------------------------------------------------- 1. paquetes
paso "1/8 Paquetes del sistema"
if omitido apt; then
  aviso "omitido (modo prueba)"
else
  command -v apt-get >/dev/null 2>&1 \
    || falla "Este instalador es para Ubuntu/Debian (apt). Crea la instancia con imagen Ubuntu 22.04 o 24.04."
  export DEBIAN_FRONTEND=noninteractive
  $SUDO apt-get update -y -qq
  $SUDO apt-get install -y -qq git curl ca-certificates python3-venv python3-pip
  ok "git, curl, python3-venv instalados"
fi

# ---------------------------------------------------------------- 2. python
paso "2/8 Python 3.11 o superior"
elegir_python() {
  for candidato in python3.12 python3.11 python3; do
    if command -v "$candidato" >/dev/null 2>&1 \
       && "$candidato" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
      echo "$candidato"; return 0
    fi
  done
  return 1
}
PY="$(elegir_python || true)"
if [[ -z "$PY" ]]; then
  omitido apt && falla "No hay Python 3.11+ y la instalacion de paquetes esta omitida."
  aviso "Ubuntu 22.04 trae Python 3.10: instalando 3.11 desde deadsnakes..."
  export DEBIAN_FRONTEND=noninteractive
  $SUDO apt-get install -y -qq software-properties-common
  $SUDO add-apt-repository -y ppa:deadsnakes/ppa
  $SUDO apt-get update -y -qq
  $SUDO apt-get install -y -qq python3.11 python3.11-venv
  PY="python3.11"
fi
ok "Usando $($PY --version)"

# ---------------------------------------------------------------- 3. swap
paso "3/8 Memoria"
MEM_MB="$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)"
SWAP_MB="$(awk '/SwapTotal/ {print int($2/1024)}' /proc/meminfo)"
if omitido swap; then
  aviso "omitido (modo prueba)"
elif (( MEM_MB < 2000 && SWAP_MB < 1000 )); then
  aviso "Solo ${MEM_MB} MB de RAM: se crea un swap de 2 GB para que la instalacion y la app no se queden sin memoria."
  if [[ ! -f /swapfile ]]; then
    $SUDO fallocate -l 2G /swapfile 2>/dev/null || $SUDO dd if=/dev/zero of=/swapfile bs=1M count=2048 status=none
    $SUDO chmod 600 /swapfile
    $SUDO mkswap /swapfile >/dev/null
  fi
  $SUDO swapon /swapfile 2>/dev/null || true
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' | $SUDO tee -a /etc/fstab >/dev/null
  ok "Swap de 2 GB activo"
else
  ok "RAM ${MEM_MB} MB, swap ${SWAP_MB} MB: suficiente"
fi

# ---------------------------------------------------------------- 4. firewall
paso "4/8 Firewall de la maquina (puerto ${PUERTO_UI})"
if omitido firewall; then
  aviso "omitido (modo prueba)"
else
  if command -v ufw >/dev/null 2>&1 && $SUDO ufw status 2>/dev/null | grep -q "Status: active"; then
    $SUDO ufw allow "${PUERTO_UI}/tcp" >/dev/null
    ok "ufw: puerto ${PUERTO_UI} permitido"
  fi
  if command -v iptables >/dev/null 2>&1; then
    if ! $SUDO iptables -C INPUT -p tcp --dport "$PUERTO_UI" -j ACCEPT 2>/dev/null; then
      # Posicion 1: antes de la regla REJECT que traen las imagenes de OCI.
      $SUDO iptables -I INPUT 1 -p tcp --dport "$PUERTO_UI" -j ACCEPT
    fi
    if ! command -v netfilter-persistent >/dev/null 2>&1; then
      echo iptables-persistent iptables-persistent/autosave_v4 boolean true | $SUDO debconf-set-selections 2>/dev/null || true
      echo iptables-persistent iptables-persistent/autosave_v6 boolean true | $SUDO debconf-set-selections 2>/dev/null || true
      DEBIAN_FRONTEND=noninteractive $SUDO apt-get install -y -qq iptables-persistent
    fi
    $SUDO netfilter-persistent save >/dev/null 2>&1 || $SUDO sh -c 'iptables-save > /etc/iptables/rules.v4' || true
    ok "iptables: puerto ${PUERTO_UI} abierto y guardado"
  fi
fi
aviso "Recuerda: tambien debe estar abierto en la Lista de seguridad de OCI (guia, paso 3)."

# ---------------------------------------------------------------- 5. venv
paso "5/8 Entorno virtual y dependencias (puede tardar unos minutos)"
[[ -d .venv ]] || "$PY" -m venv .venv
.venv/bin/pip install --quiet --no-cache-dir --upgrade pip
.venv/bin/pip install --quiet --no-cache-dir -r requirements.txt
ok "Dependencias instaladas"

# ---------------------------------------------------------------- 6. .env
paso "6/8 Configuracion (.env)"
mkdir -p "$HOME/.oci" && chmod 700 "$HOME/.oci"
if [[ ! -f .env ]]; then
  cp deploy/env.produccion.ejemplo .env
  sed -i "s#__HOME__#${HOME}#g" .env
  chmod 600 .env
  ok ".env creado desde deploy/env.produccion.ejemplo"
else
  ok ".env ya existe (no se modifica)"
fi

valor() {  # valor NOMBRE -> ultimo valor de NOMBRE en .env, sin comillas ni comentario
  grep -E "^$1=" .env | tail -1 | tr -d '\r' | cut -d= -f2- | sed -E 's/[[:space:]]+#.*$//' | tr -d '"'"'" | xargs || true
}

PENDIENTE=()
[[ -n "$(valor OPENAI_API_KEY)$(valor LLM_API_KEY)" ]] || PENDIENTE+=("OPENAI_API_KEY (tu clave de OpenAI)")
[[ -n "$(valor ADMIN_PASSWORD)" ]] || PENDIENTE+=("ADMIN_PASSWORD (clave de la seccion Administracion)")
if [[ "$(valor STORAGE_BACKEND)" != "local" ]]; then
  for v in OCI_TENANCY_OCID OCI_USER_OCID OCI_FINGERPRINT; do
    [[ -n "$(valor $v)" ]] || PENDIENTE+=("$v (Perfil > Claves de API en la consola de OCI)")
  done
  RUTA_PEM="$(valor OCI_PRIVATE_KEY_PATH)"
  [[ -n "$RUTA_PEM" && -f "$RUTA_PEM" ]] \
    || PENDIENTE+=("la llave privada en ${RUTA_PEM:-OCI_PRIVATE_KEY_PATH} (copiala con scp, ver guia paso 6)")
fi

if (( ${#PENDIENTE[@]} > 0 )); then
  echo
  echo "=========================================================="
  echo " INSTALACION LISTA - FALTA COMPLETAR LA CONFIGURACION"
  echo "=========================================================="
  for p in "${PENDIENTE[@]}"; do echo "  - $p"; done
  echo
  echo "  1) Edita:     nano ${DIR}/.env"
  echo "  2) Ejecuta de nuevo:   bash deploy/instalar.sh"
  echo
  [[ -n "$(valor ACCESO_PASSWORD)" ]] || aviso "ACCESO_PASSWORD esta vacia: la URL publica quedaria sin clave (cualquiera podria gastar tu credito de OpenAI)."
  exit 0
fi
ok "Configuracion completa"
[[ -n "$(valor ACCESO_PASSWORD)" ]] || aviso "ACCESO_PASSWORD esta vacia: la URL publica NO pedira clave. Se recomienda definirla en .env."

# ---------------------------------------------------------------- 7. prueba de almacenamiento
paso "7/8 Prueba de almacenamiento (OCI Object Storage)"
.venv/bin/python scripts/probar_oci.py || falla "La prueba de almacenamiento fallo: corrige lo indicado arriba y ejecuta de nuevo este script."

# ---------------------------------------------------------------- 8. servicios
paso "8/8 Servicios (arranque automatico)"
if omitido systemd; then
  aviso "omitido (modo prueba)"
  exit 0
fi
for unidad in mediflow-api mediflow-frontend; do
  sed -e "s#__USUARIO__#${USUARIO}#g" -e "s#__DIR__#${DIR}#g" "deploy/${unidad}.service" \
    | $SUDO tee "/etc/systemd/system/${unidad}.service" >/dev/null
done
$SUDO systemctl daemon-reload
$SUDO systemctl enable mediflow-api mediflow-frontend >/dev/null 2>&1
$SUDO systemctl restart mediflow-api mediflow-frontend

esperar() {  # esperar URL NOMBRE
  for _ in $(seq 1 45); do
    curl -fsS -m 2 "$1" >/dev/null 2>&1 && { ok "$2 responde"; return 0; }
    sleep 1
  done
  echo "--- ultimas lineas del log ---"; $SUDO journalctl -u "$3" -n 25 --no-pager || true
  falla "$2 no respondio en 45 s."
}
esperar "http://127.0.0.1:8000/health" "API" mediflow-api
esperar "http://127.0.0.1:${PUERTO_UI}/_stcore/health" "Interfaz" mediflow-frontend

IP="$(curl -fsS -m 3 -H 'Authorization: Bearer Oracle' http://169.254.169.254/opc/v2/vnics/ 2>/dev/null \
      | python3 -c 'import sys,json; print(json.load(sys.stdin)[0].get("publicIp",""))' 2>/dev/null || true)"
[[ -n "$IP" ]] || IP="$(curl -fsS -m 4 https://ifconfig.me 2>/dev/null || echo '<IP-PUBLICA-DE-LA-INSTANCIA>')"

echo
echo "=========================================================="
echo " MEDIFLOW DESPLEGADO"
echo "   URL:  http://${IP}:${PUERTO_UI}"
echo "=========================================================="
echo "Si la URL no abre desde tu computador: revisa la Lista de seguridad de OCI (puerto ${PUERTO_UI}, TCP)."
echo "Logs:  sudo journalctl -u mediflow-api -f    |    sudo journalctl -u mediflow-frontend -f"
