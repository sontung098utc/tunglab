#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

cd "${PROJECT_DIR}"

WORKFLOWS=(
  "01_trend_scout_and_planner.json"
  "02_content_script_factory.json"
  "03_media_production_and_telegram_approval.json"
  "04_multiplatform_publisher.json"
  "05_analytics_and_optimization_loop.json"
)

echo "============================================================"
echo " GUSTONN AI — Importing 5 n8n Workflows via n8n CLI"
echo "============================================================"

for wf in "${WORKFLOWS[@]}"; do
  if [ ! -f "${PROJECT_DIR}/n8n_workflows/${wf}" ]; then
    echo "[ERROR] Missing workflow file: n8n_workflows/${wf}" >&2
    exit 1
  fi
  echo "[INFO] Importing /workflows/${wf} ..."
  docker compose exec -T n8n n8n import:workflow --input="/workflows/${wf}"
done

echo "[DONE] Successfully imported all 5 GUSTONN AI workflows into n8n."
