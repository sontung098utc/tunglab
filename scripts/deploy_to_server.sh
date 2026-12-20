#!/usr/bin/env bash
set -euo pipefail

SERVER="${1:-}"
REMOTE_DIR="${2:-/opt/tunglab}"
SSH_PORT="${3:-22}"

if [ -z "${SERVER}" ]; then
  read -r -p "Enter target Linux server (user@host): " SERVER
fi

if [ -z "${SERVER}" ]; then
  echo "[ERROR] SERVER (user@host) is required." >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

echo "[1/5] Normalizing LF line endings for .sh and .sql files..."
find "${PROJECT_DIR}" -type f \( -name "*.sh" -o -name "*.sql" \) -exec sed -i.bak 's/\r$//' {} +
find "${PROJECT_DIR}" -type f \( -name "*.sh.bak" -o -name "*.sql.bak" \) -delete

echo "[2/5] Preparing remote directory ${REMOTE_DIR} on ${SERVER}..."
ssh -p "${SSH_PORT}" "${SERVER}" "mkdir -p '${REMOTE_DIR}'"

echo "[3/5] Syncing tunglab stack to ${SERVER}:${REMOTE_DIR}..."
if command -v rsync >/dev/null 2>&1; then
  rsync -avz --delete \
    -e "ssh -p ${SSH_PORT}" \
    --exclude ".git" \
    --exclude ".venv" \
    --exclude "__pycache__" \
    --exclude ".env" \
    --exclude "data/media/tmp" \
    "${PROJECT_DIR}/" "${SERVER}:${REMOTE_DIR}/"
else
  scp -P "${SSH_PORT}" -r \
    "${PROJECT_DIR}/docker-compose.yml" \
    "${PROJECT_DIR}/.env.example" \
    "${PROJECT_DIR}/init_db.sql" \
    "${PROJECT_DIR}/README.md" \
    "${PROJECT_DIR}/media_worker" \
    "${PROJECT_DIR}/n8n_workflows" \
    "${PROJECT_DIR}/scripts" \
    "${PROJECT_DIR}/tests" \
    "${SERVER}:${REMOTE_DIR}/"
fi

echo "[4/5] Checking RAM/Swap (create 4GB swap if RAM <= 8GB) & starting Docker stack..."
ssh -p "${SSH_PORT}" "${SERVER}" bash -s -- "${REMOTE_DIR}" <<'REMOTE_EOF'
set -euo pipefail
REMOTE_DIR="$1"
cd "${REMOTE_DIR}"

TOTAL_MEM_MB=$(awk '/MemTotal/ {printf "%d", $2/1024}' /proc/meminfo)
SWAP_MB=$(awk '/SwapTotal/ {printf "%d", $2/1024}' /proc/meminfo)
echo "[REMOTE] Detected RAM: ${TOTAL_MEM_MB} MB | Swap: ${SWAP_MB} MB"

if [ "${TOTAL_MEM_MB}" -le 8500 ] && [ "${SWAP_MB}" -lt 2048 ]; then
  if [ ! -f /swapfile ]; then
    echo "[REMOTE] RAM <= 8GB and Swap < 2GB. Creating 4GB /swapfile..."
    sudo fallocate -l 4G /swapfile || sudo dd if=/dev/zero of=/swapfile bs=1M count=4096
    sudo chmod 600 /swapfile
    sudo mkswap /swapfile
    sudo swapon /swapfile
    if ! grep -q '/swapfile' /etc/fstab; then
      echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
    fi
  fi
fi

if [ ! -f .env ]; then
  cp .env.example .env
  echo "[REMOTE] Created .env from .env.example (remember to update secrets)."
fi

chmod +x scripts/*.sh
mkdir -p data/media/output data/media/music data/media/tmp

docker compose up -d --build
REMOTE_EOF

echo "[5/5] Verifying media-worker /health endpoint..."
ssh -p "${SSH_PORT}" "${SERVER}" "sleep 5 && curl -fsS http://127.0.0.1:8000/health && echo ''"
echo "[DONE] GUSTONN AI stack deployed to ${SERVER}:${REMOTE_DIR}"
